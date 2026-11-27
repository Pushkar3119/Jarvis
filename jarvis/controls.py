"""Windows desktop controls and a model-free simulation for the demo."""

import asyncio
import ctypes
import json
import os
import re
import subprocess
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit
from uuid import UUID, uuid4

from . import JarvisError
from .browser_tabs import BROWSER_PROCESSES, foreground_web_host, focus_window, switch_browser_tab
from .config import Settings
from .file_work import FILE_ACTIONS, FileWork
from .interaction import INTERACTION_ACTIONS, WindowsInteraction
from .links import YOUTUBE, http_url, open_web, search_web, youtube_destination, youtube_result
from .model import Action, Decision
from .plans import Proposal
from .web_apps import WEB_APPS, app_host, installed_browser, web_app


_FOLDER_IDS = {
    "desktop": "B4BFCC3A-DB2C-424C-B029-7FE99A87C641",
    "documents": "FDD39AD0-238F-46AF-ADB4-6C85480369C7",
    "downloads": "374DE290-123F-4565-9164-39C4925E467B",
    "pictures": "33E28130-4E1E-4676-835A-98395C3BC3BB",
    "music": "4BD8D571-6D19-48D3-BE97-422220080E43",
    "videos": "18989B1D-99B5-455B-841C-AB7C74E4DDFC",
}
_BUILT_INS = {
    "calculator": "calc.exe",
    "file explorer": "explorer.exe",
    "notepad": "notepad.exe",
    "paint": "mspaint.exe",
    "task manager": "taskmgr.exe",
}
_SETTINGS_PAGES = {
    "settings": "ms-settings:",
    "display settings": "ms-settings:display",
    "sound settings": "ms-settings:sound",
    "bluetooth settings": "ms-settings:bluetooth",
    "wi fi settings": "ms-settings:network-wifi",
    "battery settings": "ms-settings:batterysaver",
}
_WEBSITES = {
    "youtube": (YOUTUBE, "YouTube"), "you tube": (YOUTUBE, "YouTube"),
    "browser": ("https://www.google.com/", "the browser"),
    "web browser": ("https://www.google.com/", "the browser"),
    "google": ("https://www.google.com/", "Google"),
    "gmail": ("https://mail.google.com/", "Gmail"),
    "github": ("https://github.com/", "GitHub"),
}
_APP_ALIASES = {
    "chrome": "google chrome", "edge": "microsoft edge", "explorer": "file explorer",
    "chrome browser": "google chrome", "edge browser": "microsoft edge",
    "brave browser": "brave", "note pad": "notepad",
    "vs code": "visual studio code", "vscode": "visual studio code", "word": "microsoft word", "excel": "microsoft excel",
}
_PROCESS_NAMES = {
    "google chrome": {"chrome"}, "microsoft edge": {"msedge"}, "visual studio code": {"code"},
    "brave": {"brave"},
    "file explorer": {"explorer"}, "calculator": {"calc", "calculatorapp"},
    "microsoft word": {"winword"}, "microsoft excel": {"excel"}, "settings": {"systemsettings"},
}
_DOCUMENTS = {
    ".txt", ".md", ".pdf", ".rtf", ".docx", ".xlsx", ".pptx", ".csv", ".tsv", ".json", ".toml",
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".mp3", ".wav", ".flac", ".mp4", ".mkv", ".webm",
}
_MEDIA_KEYS = {"next": 0xB0, "previous": 0xB1, "toggle": 0xB3}
_YOUTUBE_ACTIONS = {Action.YOUTUBE_SEARCH: "search", Action.YOUTUBE_CHANNEL: "channel", Action.YOUTUBE_VIDEO: "video"}
_WINDOW_ACTIONS = (Action.FOCUS_APP, Action.MINIMIZE_APP)
CONTROL_ACTIONS = frozenset({
    Action.OPEN_TARGET, Action.OPEN_CLIPBOARD_LINK, Action.FOCUS_APP, Action.MINIMIZE_APP, Action.CLOSE_APP,
    Action.VOLUME, Action.BRIGHTNESS, Action.MEDIA, Action.BATTERY, Action.SCREENSHOT, Action.WEB_SEARCH,
    Action.YOUTUBE_RESULT, Action.SNAP_WINDOW, Action.ARRANGE_WINDOWS, Action.AUDIO_OUTPUT,
    *_YOUTUBE_ACTIONS, *FILE_ACTIONS, *INTERACTION_ACTIONS,
})


def _name(text: str) -> str:
    normalized = " ".join(re.findall(r"[^\W_]+", text.casefold()))
    return re.sub(r"^(?:the|my) | (?:app|folder|window)$", "", normalized)


def _known_folder(name: str) -> Path:
    folder = (ctypes.c_ubyte * 16).from_buffer_copy(UUID(_FOLDER_IDS[name]).bytes_le)
    output = ctypes.c_void_p()
    result = ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(folder), 0, None, ctypes.byref(output))
    try:
        if result == 0 and output.value:
            return Path(ctypes.wstring_at(output))
    finally:
        if output.value:
            ctypes.windll.ole32.CoTaskMemFree(output)
    return Path.home() / name.capitalize()


def _system_program(name: str) -> str:
    return str(Path(os.environ["SystemRoot"]) / "System32" / name)


def _new_level(mode: str, current: int, value: int | None) -> int:
    if mode == "status":
        return current
    if type(value) is not int or not 0 <= value <= 100:
        raise JarvisError("Use a percentage from zero to one hundred.")
    if mode == "set":
        return value
    if mode == "increase":
        return min(current + value, 100)
    if mode == "decrease":
        return max(current - value, 0)
    raise JarvisError("That level adjustment is unavailable.")


@dataclass(frozen=True)
class _Window:
    handle: int
    pid: int
    title: str
    process: str


def _visible_windows() -> list[_Window]:
    try:
        import psutil
        import win32gui
        import win32process
    except ImportError as error:
        raise JarvisError("Install the Windows dependencies from requirements.txt to manage app windows.") from error

    windows = []

    def collect(handle, _parameter):
        if not win32gui.IsWindowVisible(handle):
            return
        title = win32gui.GetWindowText(handle).strip()
        if not title or _name(title).startswith("jarvis voice mode"):
            return
        _, pid = win32process.GetWindowThreadProcessId(handle)
        if pid == os.getpid():
            return
        try:
            process = Path(psutil.Process(pid).name()).stem.casefold()
        except (psutil.Error, OSError):
            process = ""
        if process != "explorer" or win32gui.GetClassName(handle) == "CabinetWClass":
            windows.append(_Window(handle, pid, title, process))

    win32gui.EnumWindows(collect, None)
    return windows


def _matching_windows(target: str, *, strict_app: bool = False) -> list[_Window]:
    name = _name(target)
    app = _APP_ALIASES.get(name, name)
    if not app:
        raise JarvisError("Tell me the app or the window title.")
    windows = _visible_windows()
    processes = _PROCESS_NAMES.get(app, set()) | {app.replace(" ", ""), name.replace(" ", "")}
    if app in _BUILT_INS:
        processes.add(Path(_BUILT_INS[app]).stem)
    by_process = [window for window in windows if window.process in processes]
    if by_process:
        return by_process
    if not strict_app or (app not in _BUILT_INS and app not in _PROCESS_NAMES):
        by_title = [window for window in windows if _name(window.title) == app or _name(window.title.split(" - ")[-1]) == app]
        if by_title:
            return by_title
    raise JarvisError(f"I couldn't find a window for {target}. Say the name shown in the window title.")


class WindowsControls:
    def __init__(self, settings: Settings):
        self.paths = {_name(name): path for name, path in (settings.folders | settings.shortcuts).items()}
        self.search_folders = list(settings.folders.values())
        self.project_urls = {
            _name(name): url for name, project in settings.projects.items() if (url := http_url(project.url))
        }
        self._installed: dict[str, tuple[str, str]] | None = None
        self.youtube_query = ""
        self.interaction = WindowsInteraction(settings.contact)
        self.files = FileWork(
            settings.folders, lambda: {name: _known_folder(name) for name in _FOLDER_IDS}, self._open_path,
        )

    def shutdown(self) -> None:
        self.interaction.cancel()

    def visible_controls(self) -> tuple[str, ...]:
        handle = self.interaction._active()
        targets = self.interaction._targets(handle, self.interaction._bounds(handle))
        return tuple(dict.fromkeys(target.label for target in targets))[:18]

    def foreground_window(self) -> int:
        return self.interaction._active()

    def task_downloads(self) -> Path:
        return _known_folder("downloads") / "Jarvis"

    def focus_open_target(self, target: str, *, native_app: bool = False) -> int:
        from time import monotonic, sleep

        import win32gui

        host = None
        if not native_app:
            name = _name(target)
            site = web_app(name)
            link = http_url(target, allow_domain=False)
            host = app_host(site) if site else urlsplit(
                link or self.project_urls.get(name) or _WEBSITES.get(name, ("", ""))[0],
            ).hostname
        deadline = monotonic() + 9
        while monotonic() < deadline:
            try:
                if host:
                    if foreground_web_host() == host:
                        return win32gui.GetForegroundWindow()
                else:
                    windows = _matching_windows(target, strict_app=native_app)
                    foreground = win32gui.GetForegroundWindow()
                    handle = next((window.handle for window in windows if window.handle == foreground), windows[0].handle)
                    focus_window(handle)
                    return handle
            except JarvisError:
                pass
            sleep(0.15)
        raise JarvisError(f"I couldn't verify that {target} is in front for the next action.")

    def execute(self, decision: Decision) -> str | Proposal:
        action, target = decision.action, decision.target
        if action is Action.BROWSER and target in {"tab", "tab-name", "next", "previous", "list"} and os.name == "nt":
            import win32gui

            self.interaction.dismiss()
            self.interaction.recent_text = ""
            foreground = win32gui.GetForegroundWindow()
            handles = [window.handle for window in _visible_windows() if window.process in BROWSER_PROCESSES]
            handles.sort(key=lambda handle: handle != foreground)
            return switch_browser_tab(decision, handles)
        if action in INTERACTION_ACTIONS:
            return self.interaction.execute(decision)
        if action in FILE_ACTIONS:
            return self.files.execute(decision)
        if action in (Action.SNAP_WINDOW, Action.ARRANGE_WINDOWS):
            self.interaction.dismiss()
            return self.arrange(decision)
        if action is Action.AUDIO_OUTPUT:
            return self.audio_output(target)
        if action in (Action.OPEN_TARGET, Action.OPEN_CLIPBOARD_LINK):
            self.interaction.dismiss()
            return self.open_target(target)
        if action in _WINDOW_ACTIONS:
            self.interaction.dismiss()
            return self.change_window(action, target)
        if action is Action.VOLUME:
            return self.volume(target, decision.value)
        if action is Action.BRIGHTNESS:
            return self.brightness(target, decision.value)
        if action is Action.MEDIA:
            return self.media(target)
        if action is Action.BATTERY:
            return self.battery()
        if action is Action.SCREENSHOT:
            return self.screenshot()
        if action is Action.WEB_SEARCH:
            return search_web(target)
        if action is Action.YOUTUBE_RESULT:
            if not self.youtube_query:
                raise JarvisError("Search YouTube first, then ask for a result by number.")
            return open_web(*youtube_result(self.youtube_query, decision.value or 0))
        if action in _YOUTUBE_ACTIONS:
            url, label = youtube_destination(target, _YOUTUBE_ACTIONS[action])
            opened = open_web(url, label)
            if urlsplit(url).path == "/results":
                self.youtube_query = target
            return opened
        raise JarvisError("That desktop control is unavailable.")

    def _app_entry(self, name: str, *, exact: bool = False) -> tuple[str, str] | None:
        if self._installed is None:
            result = subprocess.run(
                [
                    "powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
                    "[Console]::OutputEncoding = [Text.UTF8Encoding]::new(); "
                    "@(Get-StartApps | Select-Object Name, AppID) | ConvertTo-Json -Compress",
                ],
                capture_output=True, encoding="utf-8", errors="replace", timeout=8,
            )
            self._installed = {}
            if result.returncode == 0 and result.stdout.strip():
                try:
                    entries = json.loads(result.stdout)
                    if isinstance(entries, dict):
                        entries = [entries]
                    self._installed = {
                        _name(row["Name"]): (row["Name"], row["AppID"]) for row in entries if row.get("AppID")
                    }
                except (TypeError, ValueError, KeyError, AttributeError):
                    pass
        if exact or name in self._installed:
            return self._installed.get(name)
        matches = [entry for key, entry in self._installed.items() if re.search(rf"\b{re.escape(name)}\b", key)]
        if len(matches) > 1:
            names = ", ".join(item[0] for item in matches[:5])
            raise JarvisError(f"Which app do you mean? I found {names}.")
        return matches[0] if matches else None

    @staticmethod
    def _app_executable(app: str) -> str | None:
        if app in _BUILT_INS:
            return _system_program(_BUILT_INS[app])
        executable = installed_browser(app)
        return str(executable) if executable is not None else None

    def open_named_app(self, target: str) -> tuple[str, int] | None:
        """Bring an exact Windows app name or alias forward, launching it if needed."""
        name = _name(target)
        if name in self.paths or name in self.project_urls:
            return None
        app = _APP_ALIASES.get(name, name)
        if executable := self._app_executable(app):
            label = app.title()
        elif entry := self._app_entry(app, exact=True):
            label, app_id = entry
            executable = f"shell:AppsFolder\\{app_id}"
        else:
            return None
        try:
            _matching_windows(label, strict_app=True)
        except JarvisError:
            os.startfile(executable)
        return label, self.focus_open_target(label, native_app=True)

    def _find_document(self, target: str) -> Path | None:
        base = Path(target).name.casefold()
        filenames = {base, re.sub(r"^(?:the|my)\s+", "", base)}
        directories = dict.fromkeys([
            *self.search_folders, *(_known_folder(name) for name in ("desktop", "documents", "downloads")),
        ])
        found = set()
        for directory in directories:
            try:
                for file in directory.iterdir():
                    if (
                        file.suffix.casefold() in _DOCUMENTS
                        and filenames.intersection((file.name.casefold(), file.stem.casefold())) and file.is_file()
                    ):
                        found.add(file.resolve())
            except OSError:
                continue
        if len(found) > 1:
            raise JarvisError(f"I found multiple copies of {target}. Use the full path or add a shortcut in config.toml.")
        return next(iter(found), None)

    @staticmethod
    def _open_path(path: Path, *, trusted_shortcut: bool = False) -> str:
        if not path.exists():
            raise JarvisError(f"I couldn't find {path.name or path}.")
        if path.is_file() and not trusted_shortcut and path.suffix.casefold() not in _DOCUMENTS:
            raise JarvisError("Open that app by its Start menu name or add a named shortcut in config.toml.")
        os.startfile(str(path))
        return f"Opened {path.name or path}."

    def open_target(self, target: str) -> str:
        if os.name != "nt":
            raise JarvisError("Desktop launching is available in Windows or in the model-free demo.")
        path_text = re.sub(r"^(?:the )?(?:file|folder)\s+", "", target, flags=re.IGNORECASE)
        name = _name(path_text)
        if not name:
            raise JarvisError("Say the name of an app, folder, file or website to open.")
        if name in self.paths:
            return self._open_path(self.paths[name], trusted_shortcut=True)
        if name in self.project_urls:
            return open_web(self.project_urls[name], name)
        web_target = re.sub(r"^(?:the )?(?:website|site)\s+", "", path_text, flags=re.IGNORECASE)
        if url := http_url(web_target, allow_domain=web_target != path_text):
            return open_web(url, urlsplit(url).hostname)
        if re.match(r"^(?:[A-Za-z]:[\\/]|~[\\/]|\.{1,2}[\\/])", path_text):
            return self._open_path(Path(path_text).expanduser().resolve())
        if name in _FOLDER_IDS:
            return self._open_path(_known_folder(name))
        if name in _SETTINGS_PAGES:
            os.startfile(_SETTINGS_PAGES[name])
            return f"Opened {name}."
        if name in _WEBSITES:
            return open_web(*_WEBSITES[name])
        if site := web_app(name):
            return open_web(*WEB_APPS[site])
        app = _APP_ALIASES.get(name, name)
        if executable := self._app_executable(app):
            os.startfile(executable)
            return f"Opened {app}."
        if Path(path_text).suffix.casefold() in _DOCUMENTS or path_text != target:
            document = self._find_document(path_text)
            if document is not None:
                return self._open_path(document)
            raise JarvisError(f"I couldn't find {path_text}. Try its full path or a shortcut name.")
        if Path(path_text).suffix.casefold() not in {".exe", ".cmd", ".lnk", ".bat", ".msi", ".ps1"}:
            if url := http_url(path_text):
                return open_web(url, urlsplit(url).hostname)
        if entry := self._app_entry(app):
            label, app_id = entry
            os.startfile(f"shell:AppsFolder\\{app_id}")
            return f"Opened {label}."
        if document := self._find_document(path_text):
            return self._open_path(document)
        raise JarvisError(f"I couldn't find {target}. Use its Start menu name, a full path or a configured shortcut.")

    def close_plan(self, target: str):
        windows = _matching_windows(target)
        count = len(windows)
        prompt = f"Close {target}? I found {count} {'window' if count == 1 else 'windows'}."

        def perform() -> str:
            import win32con
            import win32gui
            import win32process

            sent = 0
            for window in windows:
                if not win32gui.IsWindow(window.handle):
                    continue
                _, pid = win32process.GetWindowThreadProcessId(window.handle)
                if pid == window.pid:
                    win32gui.PostMessage(window.handle, win32con.WM_CLOSE, 0, 0)
                    sent += 1
            return f"Asked {target} to close." if sent else f"The windows for {target} are already closed."

        return prompt, perform

    def change_window(self, action: Action, target: str) -> str:
        window = _matching_windows(target)[0]
        import win32con
        import win32gui

        if action is Action.MINIMIZE_APP:
            win32gui.ShowWindow(window.handle, win32con.SW_MINIMIZE)
            return f"Minimized {target}."
        focus_window(window.handle)
        return f"Switched to {target}."

    @staticmethod
    def arrange(decision: Decision) -> str:
        import win32api
        import win32con
        import win32gui

        first = _matching_windows(decision.target)[0]
        windows = [(first.handle, decision.detail)]
        if decision.action is Action.ARRANGE_WINDOWS:
            second = _matching_windows(decision.detail)[0]
            if first.handle == second.handle:
                raise JarvisError("Choose two different app windows.")
            windows = [(first.handle, "left"), (second.handle, "right")]
        monitor = win32api.MonitorFromWindow(first.handle, win32con.MONITOR_DEFAULTTONEAREST)
        left, top, right, bottom = win32api.GetMonitorInfo(monitor)["Work"]
        middle = (left + right) // 2
        for handle, side in windows:
            if not win32gui.IsWindow(handle):
                raise JarvisError("An app window closed before it could be positioned.")
            if win32gui.GetWindowPlacement(handle)[1] in (win32con.SW_SHOWMINIMIZED, win32con.SW_SHOWMAXIMIZED):
                win32gui.ShowWindow(handle, win32con.SW_RESTORE)
            x, width = (left, middle - left) if side == "left" else (middle, right - middle)
            win32gui.SetWindowPos(
                handle, 0, x, top, width, bottom - top, win32con.SWP_NOZORDER | win32con.SWP_NOACTIVATE,
            )
        if decision.action is Action.ARRANGE_WINDOWS:
            return f"Placed {decision.target} on the left and {decision.detail} on the right."
        return f"Placed {decision.target} on the {decision.detail}."

    @staticmethod
    def audio_output(target: str) -> str:
        try:
            from comtypes import COMError, CoInitialize, CoUninitialize
            from pycaw.constants import DEVICE_STATE, EDataFlow, ERole
            from pycaw.pycaw import AudioUtilities
        except ImportError as error:
            raise JarvisError("Install the Windows audio dependencies from requirements.txt.") from error

        CoInitialize()
        try:
            devices = AudioUtilities.GetAllDevices(EDataFlow.eRender.value, DEVICE_STATE.ACTIVE.value)
            if not devices:
                raise JarvisError("Windows did not report a connected audio output.")
            current = AudioUtilities.GetSpeakers().id
            if target == "list":
                names = ", ".join(device.FriendlyName + (" (default)" if device.id == current else "") for device in devices)
                return f"Audio outputs are {names}."
            name = _name(target)
            exact = [device for device in devices if _name(device.FriendlyName) == name]
            name = re.sub(r"^(?:my|the) ", "", name)
            matches = exact or [device for device in devices if name and name in _name(device.FriendlyName)]
            if len(matches) != 1:
                names = ", ".join(device.FriendlyName for device in devices)
                raise JarvisError(f"Name one of these audio outputs. {names}.")
            chosen = matches[0]
            AudioUtilities.SetDefaultDevice(chosen.id, [ERole.eConsole, ERole.eMultimedia])
            if AudioUtilities.GetSpeakers().id != chosen.id:
                raise JarvisError("Windows did not switch the default audio output.")
            return f"Default audio output is now {chosen.FriendlyName}."
        except (COMError, OSError) as error:
            raise JarvisError("Windows could not access the default audio output.") from error
        finally:
            CoUninitialize()

    @staticmethod
    def volume(mode: str, value: int | None) -> str:
        try:
            from comtypes import CoInitialize, CoUninitialize
            from pycaw.pycaw import AudioUtilities
        except ImportError as error:
            raise JarvisError("Install the Windows audio dependencies from requirements.txt.") from error

        CoInitialize()
        try:
            endpoint = AudioUtilities.GetSpeakers().EndpointVolume
            if mode in ("mute", "unmute"):
                endpoint.SetMute(mode == "mute", None)
                return "Muted the speakers." if mode == "mute" else "Unmuted the speakers."
            current = round(endpoint.GetMasterVolumeLevelScalar() * 100)
            level = _new_level(mode, current, value)
            if mode != "status":
                endpoint.SetMasterVolumeLevelScalar(level / 100, None)
                level = round(endpoint.GetMasterVolumeLevelScalar() * 100)
            suffix = " and muted" if endpoint.GetMute() else ""
            return f"Volume is at {level}%{suffix}."
        except (OSError, AttributeError) as error:
            raise JarvisError("Windows could not access the default audio output.") from error
        finally:
            CoUninitialize()

    @staticmethod
    def brightness(mode: str, value: int | None) -> str:
        try:
            import screen_brightness_control as brightness
        except ImportError as error:
            raise JarvisError("Install the brightness dependency from requirements.txt.") from error
        try:
            current = int(brightness.get_brightness(display=0)[0])
            level = _new_level(mode, current, value)
            if mode != "status":
                brightness.set_brightness(level, display=0)
                level = int(brightness.get_brightness(display=0)[0])
        except JarvisError:
            raise
        except Exception as error:
            raise JarvisError("Windows could not control this display's brightness. Try opening Display settings.") from error
        return f"Display brightness is at {level}%."

    @staticmethod
    def media(mode: str) -> str:
        if mode in ("pause", "resume"):
            try:
                from winrt.windows.media.control import GlobalSystemMediaTransportControlsSessionManager
            except ImportError as error:
                raise JarvisError("Install the Windows media dependencies from requirements.txt.") from error

            async def change_playback() -> bool | None:
                manager = await GlobalSystemMediaTransportControlsSessionManager.request_async()
                active = manager.get_current_session()
                if active is None:
                    return None
                command = active.try_pause_async if mode == "pause" else active.try_play_async
                return await command()

            try:
                changed = asyncio.run(change_playback())
            except (OSError, RuntimeError) as error:
                raise JarvisError("Windows could not change the active media session.") from error
            if changed is None:
                raise JarvisError("Start playback in a media app first.")
            if not changed:
                raise JarvisError("The active media app could not change playback.")
            return "Paused playback." if mode == "pause" else "Resumed playback."

        try:
            from win32api import keybd_event
            from win32con import KEYEVENTF_KEYUP
        except ImportError as error:
            raise JarvisError("Install pywin32 from requirements.txt to send media commands.") from error

        key = _MEDIA_KEYS[mode]
        keybd_event(key, 0, 0, 0)
        keybd_event(key, 0, KEYEVENTF_KEYUP, 0)
        return {"next": "Sent the next track command.", "previous": "Sent the previous track command.",
                "toggle": "Toggled media play or pause."}[mode]

    @staticmethod
    def battery() -> str:
        import psutil

        state = psutil.sensors_battery()
        if state is None:
            raise JarvisError("Windows did not report a laptop battery.")
        power = "plugged in" if state.power_plugged else "on battery power"
        return f"Battery is at {state.percent:.0f}% and the laptop is {power}."

    @staticmethod
    def screenshot() -> str:
        from PIL import ImageGrab

        target = _known_folder("pictures") / "Jarvis"
        target.mkdir(parents=True, exist_ok=True)
        file = target / f"screenshot-{datetime.now():%Y%m%d-%H%M%S}-{uuid4().hex[:6]}.png"
        with ImageGrab.grab() as image, file.open("xb") as output:
            image.save(output, format="PNG")
        return "Saved a screenshot in the Jarvis folder inside Pictures."


class DemoControls:
    def __init__(self, settings: Settings):
        self.volume = 50
        self.brightness = 65
        self.muted = False
        self.youtube_query = ""
        self.files = FileWork(settings.folders, lambda: {}, lambda path: f"Demo opened {path.name}.")

    def shutdown(self) -> None:
        pass

    def execute(self, decision: Decision) -> str | Proposal:
        action, target = decision.action, decision.target
        if action in FILE_ACTIONS:
            return self.files.execute(decision)
        if action is Action.FILL_CONTACT:
            return Proposal("Fill the example contact fields?", lambda: "Demo filled the example contact fields.", "Canceled filling the form.")
        if action in INTERACTION_ACTIONS:
            reports = {
                Action.SHOW_TARGETS: "Demo displayed numbered screen targets.", Action.POINTER: "Demo selected the requested target.",
                Action.SCROLL: f"Demo scrolled {target}.", Action.PRESS_KEY: f"Demo pressed {target}.",
                Action.TYPE_TEXT: "Demo typed into the focused field.", Action.SELECT_SENTENCE: "Demo selected the last sentence.",
                Action.DICTATION: "Hands-free dictation is available in voice mode.", Action.CANCEL: "Canceled the demo screen action.",
                Action.BROWSER: "Demo sent the browser command.",
            }
            return reports[action]
        if action is Action.AUDIO_OUTPUT:
            return "Demo audio outputs are Speakers and Headphones." if target == "list" else f"Demo switched audio to {target}."
        if action is Action.SNAP_WINDOW:
            return f"Demo placed {target} on the {decision.detail}."
        if action is Action.ARRANGE_WINDOWS:
            return f"Demo placed {target} on the left and {decision.detail} on the right."
        if action is Action.VOLUME:
            if target in ("mute", "unmute"):
                self.muted = target == "mute"
            else:
                self.volume = _new_level(target, self.volume, decision.value)
            suffix = " and muted" if self.muted else ""
            return f"Demo volume is at {self.volume}%{suffix}."
        if action is Action.BRIGHTNESS:
            self.brightness = _new_level(target, self.brightness, decision.value)
            return f"Demo display brightness is at {self.brightness}%."
        if action in _YOUTUBE_ACTIONS:
            if action is Action.YOUTUBE_SEARCH:
                self.youtube_query = target
            return f"Demo YouTube {_YOUTUBE_ACTIONS[action]} request for {target}."
        if action is Action.YOUTUBE_RESULT:
            if not self.youtube_query:
                raise JarvisError("Search YouTube first, then ask for a result by number.")
            return f"Demo opened YouTube result {decision.value} for {self.youtube_query}."
        if action in (Action.OPEN_TARGET, Action.OPEN_CLIPBOARD_LINK):
            return f"Demo opened {target}."
        if action in _WINDOW_ACTIONS:
            return f"Demo {'minimized' if action is Action.MINIMIZE_APP else 'switched to'} {target}."
        if action is Action.WEB_SEARCH:
            return f"Demo web search for {target}."
        if action is Action.BATTERY:
            return "Demo battery is at 80% and the laptop is plugged in."
        if action is Action.SCREENSHOT:
            return "Demo screenshot destination is Pictures, inside the Jarvis folder."
        return f"Demo media command {target}."

    def close_plan(self, target: str):
        return f"Close {target} in the demo?", lambda: f"Demo asked {target} to close."
