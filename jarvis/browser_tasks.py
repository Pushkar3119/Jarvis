"""Browser workflows with a persistent, user-signed-in Jarvis profile."""

import json
import re
import shutil
import stat
import subprocess
import zipfile
from collections.abc import Callable
from pathlib import Path
from tempfile import TemporaryDirectory, mkdtemp
from time import monotonic, sleep
from urllib.parse import urlsplit

from . import JarvisError
from .task_requests import BrowserTask
from .web_apps import WEB_APPS, installed_browser


_PAPERS = {".pdf", ".docx", ".doc", ".txt", ".rtf", ".png", ".jpg", ".jpeg"}
_RESERVED = re.compile(r"^(?:con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\.|$)", re.I)
_MB = 1024 * 1024
_CHANNELS = (("chrome", "google chrome"), ("msedge", "microsoft edge"))


def _exact(label: str) -> re.Pattern:
    return re.compile(rf"^\s*{re.escape(label)}\s*$", re.I)


def _choose(label: str, *locators, timeout: float = 12):
    deadline = monotonic() + timeout
    while monotonic() < deadline:
        for locator in locators:
            visible = [item for item in locator.all()[:40] if item.is_visible()]
            if len(visible) == 1:
                return visible[0]
            if len(visible) > 1:
                raise JarvisError(f"I found more than one {label}. Give me a unique name or folder.")
        sleep(0.15)
    raise JarvisError(f"I couldn't find {label} on the page.")


def _origin(url: str) -> tuple[str, str | None, int | None]:
    parts = urlsplit(url)
    return parts.scheme, parts.hostname, parts.port


def _archive_members(archive: zipfile.ZipFile):
    return [
        info for info in archive.infolist()
        if not info.is_dir() and not stat.S_ISLNK(info.external_attr >> 16)
        and Path(info.filename).suffix.casefold() in _PAPERS
        and all(not part.startswith(".") for part in re.split(r"[/\\]", info.filename))
    ]


def _save_papers(download, downloads: Path) -> tuple[Path, ...]:
    with TemporaryDirectory(prefix="jarvis-download-") as directory:
        incoming = Path(directory) / "download"
        download.save_as(str(incoming))
        zipped = zipfile.is_zipfile(incoming)
        if not zipped:
            suffix = Path(download.suggested_filename).suffix.casefold()
            if suffix not in _PAPERS:
                raise JarvisError("Drive did not return a folder archive or a supported document.")
        downloads.mkdir(parents=True, exist_ok=True)
        destination = Path(mkdtemp(prefix="question-papers-", dir=downloads))
        papers = []
        try:
            if not zipped:
                name = _paper_name(download.suggested_filename, set())
                path = destination / name
                papers.append(path)
                shutil.copyfile(incoming, path)
                return tuple(papers)
            with zipfile.ZipFile(incoming) as archive:
                members = _archive_members(archive)
                if not members:
                    raise JarvisError("The downloaded folder has no supported question-paper files.")
                if len(members) > 250 or sum(info.file_size for info in members) > 1200 * _MB:
                    raise JarvisError("The folder is too large for one Jarvis download. Choose a smaller folder.")
                names = set()
                for info in members:
                    path = destination / _paper_name(info.filename, names)
                    papers.append(path)
                    with archive.open(info) as source, path.open("xb") as output:
                        shutil.copyfileobj(source, output)
                return tuple(papers)
        except (OSError, RuntimeError, zipfile.BadZipFile, JarvisError):
            for path in papers:
                path.unlink(missing_ok=True)
            destination.rmdir()
            raise


def _paper_name(member: str, names: set[str]) -> str:
    original = re.split(r"[/\\]", member)[-1]
    suffix = Path(original).suffix.casefold()
    stem = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", Path(original).stem).strip(" .")[:90] or "paper"
    if _RESERVED.match(stem):
        stem = "paper " + stem
    candidate = stem + suffix
    index = 2
    while candidate.casefold() in names:
        candidate = f"{stem} ({index}){suffix}"
        index += 1
    names.add(candidate.casefold())
    return candidate


class TaskBrowser:
    def __init__(self, profile: Path, downloads: Path, *, sites=None):
        self.profile = profile
        self.downloads = downloads
        self.sites = WEB_APPS if sites is None else sites
        self.context = None
        self.playwright = None
        self.sign_in_process: subprocess.Popen | None = None

    def _active_context(self):
        context = self.context
        if context is None:
            return None
        from playwright.sync_api import Error

        for page in context.pages:
            try:
                page.wait_for_timeout(1)
                return self.context
            except Error:
                continue
        try:
            context.close()
        except Error:
            pass
        self.context = None
        return None

    def _context(self):
        if context := self._active_context():
            return context
        if self.sign_in_process is not None and self.sign_in_process.poll() is None:
            raise JarvisError("Finish signing in, then close the Jarvis task browser window and ask again.")
        try:
            from playwright.sync_api import Error, sync_playwright
        except ImportError as error:
            raise JarvisError("Install the browser task dependency with pip install -r requirements.txt.") from error
        if self.playwright is None:
            self.playwright = sync_playwright().start()
        for channel, _ in _CHANNELS:
            try:
                context = self.playwright.chromium.launch_persistent_context(
                    str(self.profile / channel), channel=channel, headless=False, accept_downloads=True, no_viewport=True,
                )
            except Error:
                continue
            self.context = context
            context.on("close", lambda _: setattr(self, "context", None))
            context.set_default_timeout(10_000)
            return context
        raise JarvisError("I couldn't start the task browser. Install Chrome or Edge and close any older Jarvis browser window.")

    def close(self) -> None:
        try:
            if self.context is not None:
                self.context.close()
        finally:
            if self.playwright is not None:
                self.playwright.stop()
                self.playwright = None

    def _open(self, app: str, *, fresh: bool = False):
        context = self._context()
        address, label = self.sites[app]
        page = next((page for page in context.pages if _origin(page.url) == _origin(address)), None)
        if fresh or page is None:
            idle_page = next((page for page in context.pages if page.url == "about:blank"), None)
            page = idle_page or context.new_page()
            page.goto(address, wait_until="domcontentloaded", timeout=25_000)
        page.bring_to_front()
        return page

    def _verify_origin(self, page, app: str) -> None:
        url, label = self.sites[app]
        if _origin(page.url) != _origin(url):
            raise JarvisError(f"Say sign in to the task browser for {label}, then try the task again.")

    def _sign_in(self, app: str) -> str:
        if self._active_context() is not None:
            raise JarvisError("Close the open Jarvis task browser before starting a new sign-in.")
        address, label = self.sites[app]
        for channel, browser in _CHANNELS:
            if executable := installed_browser(browser):
                args = [
                    str(executable), "--no-first-run", "--no-default-browser-check", "--disable-background-mode",
                    f"--user-data-dir={self.profile / channel}", "--new-window", address,
                ]
                process = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                if self.sign_in_process is None or self.sign_in_process.poll() is not None:
                    self.sign_in_process = process
                return f"Opened {label} for sign-in. Finish signing in and close this browser window before running the task."
        raise JarvisError("Install Chrome or Edge to open the task browser.")

    def run(self, task: BrowserTask, confirm: Callable[[str], bool], report: Callable[[str], None]) -> str:
        if task.sign_in:
            return self._sign_in(task.app)
        try:
            from playwright.sync_api import Error
        except ImportError as error:
            raise JarvisError("Install the browser task dependency with pip install -r requirements.txt.") from error
        try:
            if task.folders:
                return self._drive_to_gemini(task, confirm, report)
            if task.chat:
                return self._whatsapp(task)
            self._open(task.app)
            return f"Opened {self.sites[task.app][1]} in the Jarvis task browser."
        except Error as error:
            raise JarvisError("The task browser lost the page or timed out. Check the visible page and try again.") from error

    def _folder(self, page, name: str):
        pattern = _exact(name)
        return _choose(
            f"the {name} folder",
            page.get_by_role("row", name=re.compile(rf"^\s*folder[: ]+{re.escape(name)}(?:\s*$|[,;])", re.I)),
            page.get_by_role("row").filter(has=page.get_by_text(pattern)),
            page.get_by_role("gridcell", name=pattern),
            page.get_by_role("main").get_by_text(pattern),
        )

    def _drive_to_gemini(self, task: BrowserTask, confirm: Callable[[str], bool], report: Callable[[str], None]) -> str:
        drive = self._open("drive", fresh=True)
        self._verify_origin(drive, "drive")
        search = _choose(
            "Drive's search field. Sign in if the page is asking you to",
            drive.get_by_role("searchbox"), drive.get_by_role("textbox", name=re.compile("search.*drive", re.I)),
            drive.get_by_placeholder(re.compile("search.*drive", re.I)),
        )
        self._verify_origin(drive, "drive")
        search.fill(task.folders[0])
        search.press("Enter")
        for folder in task.folders:
            row = self._folder(drive, folder)
            self._verify_origin(drive, "drive")
            parent_url = drive.url
            row.dblclick()
            drive.wait_for_url(lambda url: url != parent_url and "/folders/" in urlsplit(url).path, timeout=12_000)
            self._verify_origin(drive, "drive")
        # Download from the verified folder's parent, where Drive exposes the folder menu.
        drive.go_back(wait_until="domcontentloaded")
        drive.wait_for_url(parent_url, timeout=12_000)
        self._verify_origin(drive, "drive")
        self._folder(drive, task.folders[-1]).click(button="right")
        download_button = _choose(
            "the Drive Download action", drive.get_by_role("menuitem", name=_exact("Download")),
            drive.get_by_role("menu").get_by_text(_exact("Download")),
        )
        report(f"I found {' then '.join(task.folders)}. Downloading the last folder.")
        self._verify_origin(drive, "drive")
        with drive.expect_download(timeout=150_000) as pending:
            download_button.click()
        files = _save_papers(pending.value, self.downloads)
        folder = files[0].parent
        if len(files) > 10 or any(file.stat().st_size > 100 * _MB for file in files):
            raise JarvisError(f"Downloaded {len(files)} files to {folder}. Gemini accepts up to ten files of up to 100 MB each per prompt.")

        gemini = self._open("gemini", fresh=True)
        self._verify_origin(gemini, "gemini")
        composer = _choose(
            "Gemini's prompt field. Sign in if the page is asking you to",
            gemini.locator("rich-textarea [contenteditable=true]"),
            gemini.get_by_role("textbox", name=re.compile("prompt|gemini", re.I)),
            gemini.locator("[contenteditable=true][data-placeholder*='prompt' i]"),
        )
        names = ", ".join(file.name for file in files)
        if not confirm(f"Downloaded {len(files)} files. Attach {names} to Gemini and draft your question?"):
            return f"Kept {len(files)} downloaded files in {folder}."
        self._verify_origin(gemini, "gemini")
        self._attach(gemini, files)
        self._verify_origin(gemini, "gemini")
        composer.fill(task.text)
        if composer.inner_text().strip() != task.text.strip():
            raise JarvisError("The attachments are in Gemini, but I couldn't verify the draft text.")
        return f"Attached {len(files)} files to Gemini and drafted your question. Downloaded copies are in {folder}."

    def _attach(self, page, files: tuple[Path, ...]) -> None:
        add = _choose(
            "Gemini's add files button",
            page.get_by_role("button", name=re.compile(r"^(?:add files|add attachments|open upload file menu|upload file menu)$", re.I)),
            page.locator("button[aria-label*='upload file menu' i]"),
        )
        add.click()
        upload = _choose(
            "the Upload files option", page.get_by_role("menuitem", name=_exact("Upload files")),
            page.get_by_role("button", name=_exact("Upload files")), page.get_by_text(_exact("Upload files")),
        )
        self._verify_origin(page, "gemini")
        with page.expect_file_chooser(timeout=10_000) as chooser:
            upload.click()
        self._verify_origin(page, "gemini")
        chooser.value.set_files([str(path) for path in files])
        for path in files:
            name = path.name
            quoted = json.dumps(name, ensure_ascii=False)
            _choose(
                f"the {name} attachment", page.get_by_text(_exact(name)),
                page.get_by_role("button", name=re.compile(re.escape(name), re.I)),
                page.locator(f"[title={quoted}]"), timeout=22,
            )

    def _whatsapp(self, task: BrowserTask) -> str:
        page = self._open("whatsapp")
        self._verify_origin(page, "whatsapp")
        search = _choose(
            "WhatsApp's chat search field. Link this browser if WhatsApp shows a QR code",
            page.get_by_role("textbox", name=re.compile("search", re.I)),
            page.get_by_role("searchbox"),
            page.locator("[contenteditable=true][aria-label*='search' i]"),
        )
        search.fill(task.chat)
        result = _choose(
            f"the {task.chat} chat",
            page.locator("#pane-side").get_by_text(_exact(task.chat)),
            page.get_by_role("gridcell", name=_exact(task.chat)),
        )
        self._verify_origin(page, "whatsapp")
        result.click()
        _choose(
            f"the {task.chat} chat header", page.locator("#main header").get_by_text(_exact(task.chat)),
            page.get_by_role("heading", name=_exact(task.chat)),
        )
        composer = _choose(
            "the active chat's composer", page.locator("#main footer [contenteditable=true]"),
            page.get_by_role("textbox", name=re.compile("type a message", re.I)),
        )
        self._verify_origin(page, "whatsapp")
        if composer.inner_text().strip():
            raise JarvisError(f"{task.chat} already has a draft. I've opened the chat so you can review it.")
        composer.fill(task.text)
        if composer.inner_text().strip() != task.text.strip():
            raise JarvisError("WhatsApp did not show the full draft text.")
        return f"Opened the {task.chat} chat and typed your draft."
