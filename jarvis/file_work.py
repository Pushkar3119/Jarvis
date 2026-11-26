"""Find files in named locations and undo approved moves during the session."""

import errno
import os
import re
import shutil
import stat
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from time import monotonic

from . import JarvisError
from .automation import FileDetails, FileMove, _category_is_available, _file_details, _move_file, apply_sort
from .model import Action, Decision
from .plans import Proposal


FILE_ACTIONS = frozenset({
    Action.FIND_FILE, Action.PICK_FILE, Action.RENAME_FILE, Action.MOVE_FILE, Action.COPY_FILE, Action.UNDO_FILE,
})
_TYPE_EXTENSIONS = {
    "pdf": {".pdf"}, "pdfs": {".pdf"}, "docx": {".docx"}, "xlsx": {".xlsx"}, "pptx": {".pptx"},
}
_IGNORED_WORDS = {
    "the", "a", "an", "my", "file", "files", "document", "documents", "named", "called", "i", "downloaded",
    "download", "downloads", "today", "yesterday", "recent", "latest", "from", "on", "in",
    "was", "were", "created", "modified", "updated",
}
_RESERVED_FILE_NAME = re.compile(r"(?:con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\.|$)", re.IGNORECASE)
_NAME_WORDS = re.compile(r"[^\W_]+")


def _folder_name(text: str) -> str:
    return re.sub(r"^(?:the|my)\s+|\s+folder$", "", text.casefold().replace("-", " ").replace("_", " ").strip())


def _rename_destination(source: Path, name: str) -> Path:
    if not name or name in (".", "..") or name[-1] in " ." or re.search(r'[<>:"/\\|?*\x00-\x1f]', name):
        raise JarvisError("Use a file name with ordinary letters, numbers and punctuation.")
    if _RESERVED_FILE_NAME.match(name):
        raise JarvisError("Choose a different file name.")
    suffix = Path(name).suffix
    return source.with_name(name if suffix else name + source.suffix)


def _copy_new(source: Path, destination: Path, details: FileDetails) -> None:
    with source.open("rb") as original:
        copy = destination.open("xb")
        try:
            with copy:
                shutil.copyfileobj(original, copy)
            if _file_details(source) != details:
                raise JarvisError("The file changed during the copy. Try again.")
            shutil.copystat(source, destination)
        except BaseException:
            destination.unlink(missing_ok=True)
            raise


def _move_new(source: Path, destination: Path, details: FileDetails) -> None:
    try:
        _move_file(source, destination)
    except OSError as error:
        if error.errno != errno.EXDEV and getattr(error, "winerror", 0) != 17:
            raise
        _copy_new(source, destination, details)
        try:
            source.unlink()
        except OSError:
            destination.unlink()
            raise


@dataclass(frozen=True)
class _UndoMove:
    original: Path
    current: Path
    details: FileDetails


class FileWork:
    def __init__(
        self, folders: dict[str, Path], standard_folders: Callable[[], dict[str, Path]],
        open_file: Callable[[Path], str],
    ):
        self.folders = {_folder_name(name): path for name, path in folders.items()}
        self.standard_folders = standard_folders
        self.open_file = open_file
        self.results: list[Path] = []
        self.selection: Path | None = None
        self.undo_moves: list[_UndoMove] = []

    def _locations(self) -> dict[str, Path]:
        return self.standard_folders() | self.folders

    def execute(self, decision: Decision) -> str | Proposal:
        if decision.action is Action.FIND_FILE:
            return self.search(decision.target)
        if decision.action is Action.PICK_FILE:
            path = self._selected(decision.value)
            self.selection = path
            if decision.target == "open":
                return self.open_file(path)
            return f"Selected {path.name} in {path.parent.name}."
        if decision.action is Action.UNDO_FILE:
            return self.undo_plan()
        return self.transfer_plan(decision)

    def search(self, query: str) -> str:
        locations = self._locations()
        location = None
        if match := re.search(r"\s+(?:in|under|from)\s+(.+)$", query, re.IGNORECASE):
            candidate = _folder_name(match[1])
            if candidate in locations:
                location = candidate
                query = query[:match.start()]
        words = set(_NAME_WORDS.findall(query.casefold()))
        extensions = set().union(*(_TYPE_EXTENSIONS[word] for word in words if word in _TYPE_EXTENSIONS))
        target_date = None
        if "yesterday" in words:
            target_date = date.today() - timedelta(days=1)
        elif "today" in words:
            target_date = date.today()
        if location is None and {"downloaded", "downloads"} & words and "downloads" in locations:
            location = "downloads"
        terms = words - _IGNORED_WORDS - _TYPE_EXTENSIONS.keys()
        roots = [locations[location]] if location else list(locations.values())
        use_modified_date = bool({"modified", "updated"} & words)
        ranked = self._scan(roots, terms, extensions, target_date, use_modified_date)
        self.results = [path for _, path in sorted(ranked, key=lambda item: (-item[0], str(item[1]).casefold()))[:8]]
        self.selection = self.results[0] if len(self.results) == 1 else None
        if not self.results:
            return "I couldn't find a matching file. Try its file name or a configured folder."
        if self.selection:
            return f"Found {self.selection.name} in {self.selection.parent.name}. Say 'open it' or 'rename it'."
        listing = ", ".join(f"{index}, {path.name} in {path.parent.name}" for index, path in enumerate(self.results, 1))
        return f"Found {len(self.results)} results. {listing}. Say 'open file result' and its number."

    @staticmethod
    def _scan(roots, terms, extensions, target_date, use_modified_date) -> list[tuple[float, Path]]:
        def safe_folder(path: Path) -> bool:
            try:
                return _category_is_available(path)
            except OSError:
                return False

        matches = []
        seen = set()
        deadline = monotonic() + 3
        remaining = 20000
        for root in dict.fromkeys(roots):
            if not root.is_dir():
                continue
            for directory, folders, files in os.walk(root, followlinks=False):
                if monotonic() > deadline or remaining <= 0:
                    return matches
                parent = Path(directory)
                folders[:] = [
                    item for item in folders if not item.startswith(".") and safe_folder(parent / item)
                ]
                for name in files:
                    remaining -= 1
                    if remaining <= 0 or monotonic() > deadline:
                        return matches
                    if name.startswith(".") or terms - set(_NAME_WORDS.findall(name.casefold())):
                        continue
                    path = parent / name
                    if path in seen or extensions and path.suffix.casefold() not in extensions:
                        continue
                    try:
                        info = path.lstat()
                    except OSError:
                        continue
                    if not stat.S_ISREG(info.st_mode) or getattr(info, "st_file_attributes", 0) & (
                        stat.FILE_ATTRIBUTE_HIDDEN | stat.FILE_ATTRIBUTE_SYSTEM | stat.FILE_ATTRIBUTE_REPARSE_POINT
                    ):
                        continue
                    timestamp = info.st_mtime if use_modified_date else getattr(
                        info, "st_birthtime", info.st_ctime if os.name == "nt" else info.st_mtime,
                    )
                    if target_date and datetime.fromtimestamp(timestamp).date() != target_date:
                        continue
                    seen.add(path)
                    matches.append((timestamp, path))
        return matches

    def _selected(self, rank: int | None) -> Path:
        if rank is not None:
            if not 1 <= rank <= len(self.results):
                raise JarvisError("Choose a file result from the most recent search.")
            return self.results[rank - 1]
        if self.selection is None:
            raise JarvisError("Find a file first, then choose its result number if there are several matches.")
        return self.selection

    def _destination_folder(self, target: str) -> Path:
        folder = self._locations().get(_folder_name(target))
        if folder is None:
            raise JarvisError("Choose a known folder, such as Downloads, Documents, Desktop, or a folder from config.toml.")
        return folder

    def transfer_plan(self, decision: Decision) -> Proposal:
        source = self._selected(decision.value)
        action = decision.action
        verb = {Action.RENAME_FILE: "Rename", Action.MOVE_FILE: "Move", Action.COPY_FILE: "Copy"}[action]
        if action is Action.RENAME_FILE:
            destination = _rename_destination(source, decision.target)
            label = destination.name
        else:
            destination = self._destination_folder(decision.target) / source.name
            label = destination.parent.name
        details = _file_details(source)
        if details is None:
            raise JarvisError("That file is unavailable. Search for it again.")
        if source == destination or os.path.lexists(destination):
            raise JarvisError("That destination already has a file with this name.")
        if not destination.parent.is_dir() or not _category_is_available(destination.parent):
            raise JarvisError("The destination folder is unavailable.")

        def perform() -> str:
            if _file_details(source) != details or not _category_is_available(destination.parent):
                raise JarvisError("The file or folder changed. Try the request again.")
            if action is Action.COPY_FILE:
                _copy_new(source, destination, details)
                return f"Copied {source.name} to {label}."
            _move_new(source, destination, details)
            self._remember([FileMove(source, destination, details)])
            self._replace_result(source, destination)
            return f"{'Renamed' if action is Action.RENAME_FILE else 'Moved'} {source.name} to {label}."

        return Proposal(f"{verb} {source.name} to {label}?", perform, f"Kept {source.name} in place.")

    def _replace_result(self, old: Path, new: Path) -> None:
        self.results = [new if path == old else path for path in self.results]
        if self.selection == old:
            self.selection = new

    def _remember(self, moves: list[FileMove]) -> None:
        recorded = []
        for move in moves:
            try:
                details = _file_details(move.destination)
            except OSError:
                continue
            if details is not None and details[2:] == move.details[2:]:
                recorded.append(_UndoMove(move.source, move.destination, details))
        if moves:
            self.undo_moves = recorded

    def organize(self, plan) -> str:
        completed: list[FileMove] = []
        result = apply_sort(plan, completed)
        self._remember(completed)
        for move in completed:
            self._replace_result(move.source, move.destination)
        return result

    def undo_plan(self) -> Proposal:
        if not self.undo_moves:
            raise JarvisError("Move or rename a file in this session first.")
        records = tuple(self.undo_moves)

        def perform() -> str:
            left = []
            for move in records:
                try:
                    if (
                        _file_details(move.current) != move.details or os.path.lexists(move.original)
                        or not _category_is_available(move.original.parent)
                    ):
                        left.append(move)
                        continue
                    _move_new(move.current, move.original, move.details)
                except (OSError, JarvisError):
                    left.append(move)
                    continue
                self._replace_result(move.current, move.original)
            self.undo_moves = left
            return f"Restored {len(records) - len(left)} files. Skipped {len(left)}."

        return Proposal(f"Restore {len(records)} files to their previous paths?", perform, "Kept the file changes.")
