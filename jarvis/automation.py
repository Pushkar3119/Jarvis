"""File organization and development project lifecycle."""

import os
import signal
import stat
import subprocess
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from . import JarvisError
from .config import Project


FILE_TYPES = {
    "Documents": {".doc", ".docx", ".md", ".odp", ".odt", ".pdf", ".ppt", ".pptx", ".rtf", ".txt"},
    "Spreadsheets": {".csv", ".ods", ".tsv", ".xls", ".xlsx"},
    "Images": {".bmp", ".gif", ".jpeg", ".jpg", ".png", ".svg", ".webp"},
    "Audio": {".aac", ".flac", ".m4a", ".mp3", ".ogg", ".wav"},
    "Video": {".avi", ".mkv", ".mov", ".mp4", ".webm"},
    "Archives": {".7z", ".bz2", ".gz", ".rar", ".tar", ".xz", ".zip"},
    "Code": {".css", ".html", ".js", ".json", ".py", ".toml", ".ts", ".yaml", ".yml"},
}
CATEGORIES = {suffix: category for category, suffixes in FILE_TYPES.items() for suffix in suffixes}
FileDetails = tuple[int, int, int, int]


def _file_details(path: Path) -> FileDetails | None:
    try:
        details = path.lstat()
    except FileNotFoundError:
        return None
    ignored_attributes = stat.FILE_ATTRIBUTE_HIDDEN | stat.FILE_ATTRIBUTE_SYSTEM | stat.FILE_ATTRIBUTE_REPARSE_POINT
    if not stat.S_ISREG(details.st_mode) or getattr(details, "st_file_attributes", 0) & ignored_attributes:
        return None
    return details.st_dev, details.st_ino, details.st_size, details.st_mtime_ns


def _category_is_available(path: Path) -> bool:
    if not os.path.lexists(path):
        return True
    details = path.lstat()
    return stat.S_ISDIR(details.st_mode) and not (
        getattr(details, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


@dataclass(frozen=True)
class FileMove:
    source: Path
    destination: Path
    details: FileDetails


@dataclass(frozen=True)
class SortPlan:
    name: str
    root: Path
    moves: tuple[FileMove, ...]
    skipped: int

    def describe(self) -> str:
        if self.moves:
            groups = Counter(move.destination.parent.name for move in self.moves)
            categories = ", ".join(f"{name} ({count})" for name, count in sorted(groups.items()))
            count = len(self.moves)
            unit = "file" if count == 1 else "files"
            description = f"Would organize {count} {unit} in {self.name} into {categories}."
        else:
            description = f"No files are ready to organize in {self.name}."
        if self.skipped:
            description += f" Existing destinations would block {self.skipped}."
        return description


def plan_sort(name: str, root: Path) -> SortPlan:
    if not root.is_dir() or root.resolve() != root:
        raise JarvisError(f"The configured folder {name!r} is unavailable.")
    moves = []
    skipped = 0
    for source in sorted(root.iterdir()):
        if source.name.startswith(".") or (details := _file_details(source)) is None:
            continue
        category = root / CATEGORIES.get(source.suffix.lower(), "Other")
        destination = category / source.name
        if _category_is_available(category) and not os.path.lexists(destination):
            moves.append(FileMove(source, destination, details))
        else:
            skipped += 1
    return SortPlan(name, root, tuple(moves), skipped)


def _move_file(source: Path, destination: Path) -> None:
    if os.name == "nt":
        source.rename(destination)
        return
    # On POSIX, rename can replace the destination. A hard link requires a free name.
    os.link(source, destination, follow_symlinks=False)
    try:
        source.unlink()
    except OSError:
        destination.unlink()
        raise


def apply_sort(plan: SortPlan, completed: list[FileMove] | None = None) -> str:
    if not plan.root.is_dir() or plan.root.resolve() != plan.root:
        raise JarvisError(f"The configured folder {plan.name!r} changed before sorting.")
    moved = 0
    for move in plan.moves:
        try:
            if _file_details(move.source) != move.details or not _category_is_available(move.destination.parent):
                continue
            move.destination.parent.mkdir(exist_ok=True)
            if _category_is_available(move.destination.parent):
                _move_file(move.source, move.destination)
                moved += 1
                if completed is not None:
                    completed.append(move)
        except OSError:
            # A file can disappear, become locked or collide after the preview.
            continue
    skipped = plan.skipped + len(plan.moves) - moved
    unit = "file" if moved == 1 else "files"
    return f"Organized {moved} {unit} in {plan.name}. Skipped {skipped}."


class Servers:
    def __init__(self, projects: dict[str, Project], log_dir: Path):
        self.projects = projects
        self.log_dir = log_dir
        self.processes: dict[str, subprocess.Popen] = {}

    def start(self, name: str) -> str:
        previous = self.processes.get(name)
        if previous is not None and previous.poll() is None:
            return f"{name} is already running with process ID {previous.pid}."

        project = self.projects[name]
        if not project.directory.is_dir():
            raise JarvisError(f"The working directory for {name!r} does not exist.")
        log_path = self.log_dir / f"{name}.log"
        process_options = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt" else {
            "start_new_session": True,
        }
        with log_path.open("wb") as log:
            process = subprocess.Popen(
                project.command,
                cwd=project.directory,
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=subprocess.STDOUT,
                **process_options,
            )
        self.processes[name] = process
        try:
            exit_code = process.wait(timeout=0.6)
        except subprocess.TimeoutExpired:
            address = f" {project.url}" if project.url else ""
            return f"Started {name} with process ID {process.pid}.{address}\nLog file: {log_path}"
        raise JarvisError(f"{name} exited during startup with code {exit_code}.\nLog file: {log_path}")

    def stop(self, name: str) -> str:
        process = self.processes.get(name)
        if process is None or process.poll() is not None:
            return f"{name} has no running server in this Jarvis session."
        if os.name == "nt":
            subprocess.run(
                ["taskkill.exe", "/PID", str(process.pid), "/T", "/F"],
                capture_output=True,
                timeout=5,
            )
        else:
            try:
                os.killpg(process.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
        try:
            process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=2)
        return f"Stopped {name}."

    def close(self) -> None:
        failures = []
        for name in self.processes:
            try:
                self.stop(name)
            except (OSError, subprocess.SubprocessError) as error:
                failures.append(f"{name}: {error}")
        if failures:
            raise JarvisError("Could not stop some development servers. " + "; ".join(failures))
