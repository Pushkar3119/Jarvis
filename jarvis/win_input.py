"""Windows keyboard input with literal Unicode text."""

import ctypes
import re
from time import sleep

from . import JarvisError


_MODIFIERS = {"ctrl": 0x11, "shift": 0x10, "alt": 0x12, "win": 0x5B}
_KEYS = {
    **_MODIFIERS,
    "enter": 0x0D, "tab": 0x09, "escape": 0x1B, "space": 0x20, "backspace": 0x08, "delete": 0x2E,
    "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28, "home": 0x24, "end": 0x23,
    "pageup": 0x21, "pagedown": 0x22,
    **{character.lower(): ord(character) for character in "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"},
    **{f"f{number}": 0x6F + number for number in range(1, 13)},
}
_EXTENDED = {0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2E, 0x5B}


class _Keyboard(ctypes.Structure):
    _fields_ = [
        ("key", ctypes.c_uint16), ("scan", ctypes.c_uint16), ("flags", ctypes.c_uint32),
        ("time", ctypes.c_uint32), ("extra", ctypes.c_size_t),
    ]


class _Mouse(ctypes.Structure):
    _fields_ = [
        ("x", ctypes.c_int32), ("y", ctypes.c_int32), ("data", ctypes.c_uint32),
        ("flags", ctypes.c_uint32), ("time", ctypes.c_uint32), ("extra", ctypes.c_size_t),
    ]


class _InputData(ctypes.Union):
    _fields_ = [("keyboard", _Keyboard), ("mouse", _Mouse)]


class _Input(ctypes.Structure):
    _fields_ = [("kind", ctypes.c_uint32), ("data", _InputData)]


def enable_dpi_awareness() -> None:
    try:
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    except AttributeError:
        pass


def key_names(command: str) -> list[str]:
    command = command.casefold().strip().replace("+", " ")
    for source, destination in (
        ("control", "ctrl"), ("windows key", "win"), ("windows", "win"), ("escape key", "escape"),
        ("space bar", "space"), ("page up", "pageup"), ("page down", "pagedown"), ("return", "enter"),
        ("esc", "escape"),
    ):
        command = re.sub(rf"\b{source}\b", destination, command)
    names = [word for word in command.split() if word not in ("plus", "and")]
    if (
        not 1 <= len(names) <= 4 or len(names) != len(set(names)) or any(name not in _KEYS for name in names)
        or any(name not in _MODIFIERS for name in names[:-1])
    ):
        raise JarvisError("Say a key or shortcut, for example Tab, Escape, or Control plus S.")
    return names


def _event(key: int, scan: int, flags: int) -> _Input:
    return _Input(1, _InputData(keyboard=_Keyboard(key, scan, flags, 0, 0)))


def _submit(events: list[_Input]) -> None:
    if events:
        array = (_Input * len(events))(*events)
        if ctypes.windll.user32.SendInput(len(events), array, ctypes.sizeof(_Input)) != len(events):
            raise JarvisError("Windows did not accept keyboard input for that app.")


def send_key(command: str, repeat: int = 1) -> None:
    modifiers, key = (names := key_names(command))[:-1], names[-1]

    def event(name: str, released: bool = False) -> _Input:
        code = _KEYS[name]
        return _event(code, 0, (1 if code in _EXTENDED else 0) | (2 if released else 0))

    events = [event(name) for name in modifiers]
    for _ in range(repeat):
        events.extend((event(key), event(key, True)))
    events.extend(event(name, True) for name in reversed(modifiers))
    _submit(events)


def send_text(text: str) -> None:
    data = text.replace("\r\n", "\r").replace("\n", "\r").encode("utf-16-le")
    events = []
    for offset in range(0, len(data), 2):
        unit = int.from_bytes(data[offset:offset + 2], "little")
        events.extend((_event(0, unit, 4), _event(0, unit, 6)))
    _submit(events)


def click_at(point: tuple[int, int], *, right: bool = False, count: int = 1) -> None:
    import win32api
    import win32con

    win32api.SetCursorPos(point)
    down, up = (
        (win32con.MOUSEEVENTF_RIGHTDOWN, win32con.MOUSEEVENTF_RIGHTUP) if right
        else (win32con.MOUSEEVENTF_LEFTDOWN, win32con.MOUSEEVENTF_LEFTUP)
    )
    for _ in range(count):
        win32api.mouse_event(down, 0, 0, 0, 0)
        win32api.mouse_event(up, 0, 0, 0, 0)


def drag_between(start: tuple[int, int], end: tuple[int, int]) -> None:
    import win32api
    import win32con

    win32api.SetCursorPos(start)
    win32api.mouse_event(win32con.MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
    try:
        x, y = start
        for step in range(1, 13):
            win32api.SetCursorPos((x + (end[0] - x) * step // 12, y + (end[1] - y) * step // 12))
            sleep(0.015)
    finally:
        win32api.mouse_event(win32con.MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)


def scroll_at(point: tuple[int, int], direction: str, count: int) -> None:
    import win32api
    import win32con

    win32api.SetCursorPos(point)
    delta = count * (120 if direction == "up" else -120)
    win32api.mouse_event(win32con.MOUSEEVENTF_WHEEL, 0, 0, delta, 0)
