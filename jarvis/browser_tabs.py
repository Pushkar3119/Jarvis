"""Select browser chrome tabs by name or position and check the result."""

from collections import deque
from dataclasses import dataclass
from time import monotonic, sleep
from urllib.parse import urlsplit

from . import JarvisError
from .interaction import _accessibility, _label
from .model import Decision
from .web_apps import ALIASES, app_host, web_app
from .win_input import send_key


BROWSER_PROCESSES = frozenset({"chrome", "msedge", "firefox", "brave", "vivaldi", "opera", "chromium"})
_ADDRESS_LABELS = {"address and search bar", "address and search", "address bar", "search or enter address"}


def focus_window(handle: int) -> None:
    import pywintypes
    import win32con
    import win32gui

    def activate(candidate: int) -> bool:
        try:
            win32gui.SetForegroundWindow(candidate)
        except pywintypes.error:
            return False
        for _ in range(4):
            if win32gui.GetForegroundWindow() == candidate:
                return True
            sleep(0.03)
        return False

    original = win32gui.GetForegroundWindow()
    if original == handle:
        return
    if not win32gui.IsWindow(handle):
        raise JarvisError("The target window closed before I could switch to it.")
    if win32gui.IsIconic(handle):
        win32gui.ShowWindow(handle, win32con.SW_RESTORE)
    if activate(handle):
        return
    # A spoken switch can use the same Windows focus shortcuts as a keyboard switch.
    send_key("alt")
    if activate(handle):
        return
    visited = {win32gui.GetForegroundWindow()}
    for _ in range(12):
        send_key("alt escape")
        sleep(0.12)
        foreground = win32gui.GetForegroundWindow()
        if foreground == handle:
            return
        if foreground in visited:
            break
        visited.add(foreground)
    if original and win32gui.IsWindow(original):
        activate(original)
    if win32gui.GetForegroundWindow() == handle:
        return
    raise JarvisError("Windows kept another window in front. Bring the target app forward and try again.")


def _chrome_controls(root):
    from comtypes import COMError

    pending = deque([root] if root is not None else [])
    for _ in range(180):
        if not pending:
            return
        control = pending.popleft()
        try:
            role = control.ControlTypeName
            if role == "DocumentControl":
                continue
            yield control, role
            pending.extend(control.GetChildren())
        except (COMError, OSError):
            continue


@dataclass(frozen=True)
class _Tab:
    window: int
    title: str
    control: object
    selection: object

    @property
    def selected(self) -> bool:
        return bool(self.selection.IsSelected)


def _window_tabs(auto, handle: int) -> list[_Tab]:
    tabs = []
    for control, role in _chrome_controls(auto.ControlFromHandle(handle)):
        if role != "TabItemControl":
            continue
        selection = control.GetPattern(auto.PatternId.SelectionItemPattern)
        if selection is not None and control.Name:
            tabs.append(_Tab(handle, control.Name, control, selection))
    return tabs


def _address_host(auto, handle: int) -> str:
    for control, role in _chrome_controls(auto.ControlFromHandle(handle)):
        if role == "EditControl" and _label(control.Name) in _ADDRESS_LABELS:
            value = control.GetPattern(auto.PatternId.ValuePattern)
            if value is not None and value.Value:
                address = value.Value
                return urlsplit(address if "://" in address else "https://" + address).hostname or ""
    return ""


def foreground_web_host() -> str:
    import psutil
    import win32gui
    import win32process

    handle = win32gui.GetForegroundWindow()
    if not handle:
        return ""
    _, pid = win32process.GetWindowThreadProcessId(handle)
    try:
        browser = psutil.Process(pid).name().casefold().removesuffix(".exe")
    except psutil.Error:
        return ""
    if browser not in BROWSER_PROCESSES:
        return ""
    with _accessibility() as auto:
        return _address_host(auto, handle)


def _select(tab: _Tab) -> None:
    if not tab.selected:
        tab.selection.Select(waitTime=0)
    deadline = monotonic() + 1.2
    while monotonic() < deadline:
        if tab.selected:
            return
        sleep(0.05)
    raise JarvisError(f"The browser did not select the {tab.title} tab.")


def _title_score(title: str, target: str) -> int:
    name, query = _label(title), _label(target)
    if not query:
        return 0
    if name == query:
        return 3
    app = web_app(query)
    aliases = {query} | {label for label, key in ALIASES.items() if key == app}
    return max((2 if name == label else 1 for label in aliases if f" {label} " in f" {name} "), default=0)


def _find_by_host(auto, tabs: list[_Tab], target: str) -> _Tab | None:
    app = web_app(target)
    if app is None or not 1 <= len(tabs) <= 20:
        return None
    matches = []
    for window in dict.fromkeys(tab.window for tab in tabs):
        focus_window(window)
        current_tabs = _window_tabs(auto, window)
        original = next((tab for tab in current_tabs if tab.selected), None)
        if original is None:
            continue
        try:
            for tab in current_tabs:
                _select(tab)
                if _address_host(auto, window) == app_host(app):
                    matches.append(tab)
        finally:
            _select(original)
    if len(matches) > 1:
        raise JarvisError(f"I found several {target} tabs. Say the tab number or part of its title.")
    return matches[0] if matches else None


def _keyboard_tab(decision: Decision, handle: int) -> str:
    import win32gui

    mode = decision.target
    if mode in {"next", "previous"}:
        key = "ctrl tab" if mode == "next" else "ctrl shift tab"
    elif mode == "tab" and decision.value is not None and 0 <= decision.value <= 8:
        key = f"ctrl {decision.value or 9}"
    else:
        raise JarvisError("I couldn't read the browser's tabs. Try naming the tab or saying switch tabs.")
    title = win32gui.GetWindowText(handle)
    send_key(key)
    deadline = monotonic() + 1.5
    while monotonic() < deadline and win32gui.GetForegroundWindow() == handle:
        selected_title = win32gui.GetWindowText(handle)
        if selected_title and selected_title != title:
            return f"Switched to {selected_title}."
        sleep(0.05)
    raise JarvisError("The browser didn't expose a different selected tab. Open two distinct tabs and try again.")


def switch_browser_tab(decision: Decision, handles: list[int]) -> str:
    if not handles:
        raise JarvisError("Open a browser window first.")
    mode = decision.target
    if mode in {"next", "previous", "tab"}:
        focus_window(handles[0])
    with _accessibility() as auto:
        tabs = _window_tabs(auto, handles[0])
        if mode == "list":
            if not tabs:
                raise JarvisError("I couldn't read tabs in that window. Try Chrome, Edge, or Brave.")
            return "Open tabs are " + ", ".join(f"{number}, {tab.title}" for number, tab in enumerate(tabs[:12], 1)) + "."
        if mode == "tab-name":
            target = decision.detail
            all_tabs = tabs + [tab for handle in handles[1:8] for tab in _window_tabs(auto, handle)]
            scores = [(_title_score(tab.title, target), tab) for tab in all_tabs]
            best = max((score for score, _ in scores), default=0)
            matches = [tab for score, tab in scores if score == best and best]
            if len(matches) > 1:
                raise JarvisError(f"I found several tabs named {target}. Say the tab number or more of its title.")
            chosen = matches[0] if matches else _find_by_host(auto, all_tabs, target)
            if chosen is None:
                raise JarvisError(f"I couldn't find an open tab named {target}. Say show tabs to hear the available titles.")
        elif not tabs:
            return _keyboard_tab(decision, handles[0])
        elif mode == "tab":
            rank = len(tabs) if decision.value == 0 else decision.value
            if rank is None or not 1 <= rank <= len(tabs):
                raise JarvisError(f"That window has {len(tabs)} tabs. Choose one of those tab numbers.")
            chosen = tabs[rank - 1]
        else:
            current = next((index for index, tab in enumerate(tabs) if tab.selected), None)
            if current is None:
                return _keyboard_tab(decision, handles[0])
            if len(tabs) < 2:
                raise JarvisError("Open another tab first so I can switch between tabs.")
            chosen = tabs[(current + (1 if mode == "next" else -1)) % len(tabs)]
        focus_window(chosen.window)
        try:
            _select(chosen)
        except JarvisError:
            if mode not in {"next", "previous"}:
                raise
            send_key("ctrl tab" if mode == "next" else "ctrl shift tab")
            _select(chosen)
        return f"Switched to {chosen.title}."
