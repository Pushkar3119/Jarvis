"""Run one microphone listener and start it at Windows sign-in."""

import hashlib
import json
import os
import socket
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path
from time import sleep

from . import JarvisError


def _windows_only() -> None:
    if os.name != "nt":
        raise JarvisError("Jarvis voice startup is available on Windows.")


def _runtime_name(config: Path) -> str:
    workspace = str(config.resolve().parent).casefold().encode("utf-8")
    return "Local\\JarvisVoice-" + hashlib.sha256(workspace).hexdigest()[:20]


def _status_path(config: Path) -> Path:
    return config.resolve().parent / "models" / "voice-status.json"


def startup_shortcut(config: Path, *, remove: bool = False) -> str:
    _windows_only()
    from win32com.client import Dispatch
    from win32com.shell import shell, shellcon

    root = Path(__file__).resolve().parents[1]
    startup = Path(shell.SHGetFolderPath(None, shellcon.CSIDL_STARTUP, None, 0))
    path = startup / "Jarvis Voice.lnk"
    shortcut = Dispatch("WScript.Shell").CreateShortcut(str(path))
    if path.exists() and Path(shortcut.WorkingDirectory).resolve() != root:
        raise JarvisError("The existing Jarvis Voice shortcut belongs to another workspace.")
    if remove:
        path.unlink(missing_ok=True)
        return "Removed Jarvis Voice from Windows sign-in."

    pythonw = Path(sys.executable).with_name("pythonw.exe")
    if not pythonw.is_file():
        raise JarvisError("Open Jarvis with a Windows Python installation that includes pythonw.exe.")
    shortcut.TargetPath = str(pythonw)
    shortcut.WorkingDirectory = str(root)
    shortcut.Arguments = subprocess.list2cmdline(["-m", "jarvis", "--voice", "--background", "--config", str(config.resolve())])
    shortcut.Description = "Start the local Jarvis voice assistant when you sign in"
    shortcut.Save()
    return "Jarvis Voice will start in the background when you sign in to Windows."


def _open_stop_event(config: Path, access: int):
    import pywintypes
    import win32event
    import winerror

    try:
        return win32event.OpenEvent(access, False, _runtime_name(config) + "-stop")
    except pywintypes.error as error:
        if error.winerror == winerror.ERROR_FILE_NOT_FOUND:
            return None
        raise JarvisError("Windows could not access the Jarvis voice session.") from error


def voice_status(config: Path) -> str:
    _windows_only()
    import win32con

    path = _status_path(config)
    status = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    handle = _open_stop_event(config, win32con.SYNCHRONIZE)
    if handle is not None:
        handle.Close()
    elif status.get("state") != "failed":
        status["state"] = "stopped"
    return json.dumps(status, indent=2)


def stop_voice(config: Path) -> str:
    _windows_only()
    import win32con
    import win32event

    handle = _open_stop_event(config, win32con.EVENT_MODIFY_STATE)
    if handle is None:
        return "Jarvis voice is already stopped."
    try:
        win32event.SetEvent(handle)
    finally:
        handle.Close()
    return "Jarvis voice will stop after the current listen or command."


class VoiceRuntime:
    def __init__(self, config: Path, background: bool):
        self.name = _runtime_name(config)
        self.path = _status_path(config)
        self.background = background
        self.status = {}

    def __enter__(self):
        _windows_only()
        import win32event

        self.events = win32event
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.mutex = win32event.CreateMutex(None, False, self.name)
        acquired = win32event.WaitForSingleObject(self.mutex, 0)
        if acquired not in (win32event.WAIT_OBJECT_0, win32event.WAIT_ABANDONED):
            self.mutex.Close()
            raise JarvisError("Jarvis voice is already running. Use --voice-status to check it.")
        try:
            self.stop_event = win32event.CreateEvent(None, True, False, self.name + "-stop")
            win32event.ResetEvent(self.stop_event)
            self.update(state="starting", pid=os.getpid(), background=self.background)
        except BaseException:
            if hasattr(self, "stop_event"):
                self.stop_event.Close()
            win32event.ReleaseMutex(self.mutex)
            self.mutex.Close()
            raise
        return self

    def should_stop(self) -> bool:
        return self.events.WaitForSingleObject(self.stop_event, 0) == self.events.WAIT_OBJECT_0

    def update(self, **fields) -> bool:
        status = self.status | fields
        if status == self.status:
            return False
        temporary = self.path.with_suffix(".tmp")
        temporary.write_text(json.dumps(status), encoding="utf-8")
        for _ in range(3):
            try:
                temporary.replace(self.path)
            except PermissionError:
                sleep(0.03)
            else:
                self.status = status
                return True
        return False

    def __exit__(self, error_type, error, _traceback) -> None:
        try:
            if error is None or isinstance(error, (EOFError, KeyboardInterrupt)):
                self.update(state="stopped", problem="")
            else:
                self.update(state="failed", problem=str(error))
        finally:
            self.stop_event.Close()
            self.events.ReleaseMutex(self.mutex)
            self.mutex.Close()


@contextmanager
def workspace_ollama(directory: Path):
    """Use an existing Ollama server or an installed workspace copy."""
    runtime = directory / "models" / "ollama-runtime" / "ollama.exe"
    store = directory / "models" / "ollama-store"
    process = None
    if runtime.is_file() and store.is_dir():
        try:
            with socket.create_connection(("127.0.0.1", 11434), timeout=0.25):
                pass
        except OSError:
            try:
                process = subprocess.Popen(
                    [str(runtime), "serve"],
                    env=os.environ | {
                        "OLLAMA_HOST": "127.0.0.1:11434",
                        "OLLAMA_MODELS": str(store),
                        "OLLAMA_NO_CLOUD": "1",
                        "OLLAMA_VULKAN": "1",
                        "OLLAMA_NUM_PARALLEL": "1",
                        "OLLAMA_CONTEXT_LENGTH": "4096",
                    },
                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    creationflags=subprocess.CREATE_NO_WINDOW,
                )
            except OSError:
                pass
    try:
        yield
    finally:
        if process is not None and process.poll() is None:
            try:
                subprocess.run(
                    ["taskkill.exe", "/PID", str(process.pid), "/T", "/F"], timeout=5,
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW,
                )
            except (OSError, subprocess.TimeoutExpired):
                pass
            finally:
                if process.poll() is None:
                    process.terminate()
                process.wait(timeout=5)
