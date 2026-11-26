"""Talk to the foreground Windows app through accessibility and input APIs."""

import json
import os
import re
import subprocess
import sys
import time
from collections import deque
from contextlib import contextmanager
from dataclasses import dataclass

from . import JarvisError
from .model import Action, Decision
from .plans import Proposal
from .win_input import enable_dpi_awareness, key_names, send_key, send_text


INTERACTION_ACTIONS = frozenset({
    Action.SHOW_TARGETS, Action.POINTER, Action.SCROLL, Action.PRESS_KEY, Action.TYPE_TEXT, Action.SELECT_SENTENCE,
    Action.DICTATION, Action.CANCEL, Action.BROWSER, Action.FILL_CONTACT,
})
_POINTER_ROLES = {
    "Button", "CheckBox", "ComboBox", "Edit", "Hyperlink", "ListItem", "MenuItem", "RadioButton",
    "Slider", "SplitButton", "TabItem", "TreeItem",
}
_IMPORTANT_BUTTON = re.compile(r"^(?:send|submit|delete|remove|pay|buy|purchase|confirm purchase)(?:\s|$)", re.IGNORECASE)
_BROWSERS = {"chrome.exe", "msedge.exe", "firefox.exe", "brave.exe", "vivaldi.exe", "opera.exe", "chromium.exe"}
_BROWSER_KEYS = {
    "next": "ctrl tab", "previous": "ctrl shift tab", "new": "ctrl t", "close": "ctrl w",
    "reopen": "ctrl shift t", "back": "alt left", "forward": "alt right",
}
_FIELD_NAMES = {
    "name": "name", "full name": "name", "your name": "name", "first name": "first-name", "given name": "first-name",
    "last name": "last-name", "family name": "last-name", "surname": "last-name", "email": "email",
    "email address": "email", "your email": "email", "e mail": "email", "e mail address": "email",
    "phone": "phone", "phone number": "phone", "mobile": "phone", "mobile number": "phone",
    "address": "address", "street address": "address", "address line 1": "address", "city": "city",
    "state": "state", "province": "state", "state province": "state", "postal code": "postal-code",
    "zip": "postal-code", "zip code": "postal-code", "pin code": "postal-code", "country": "country",
}


@contextmanager
def _accessibility():
    try:
        import uiautomation as auto
        from comtypes import COMError
    except ImportError as error:
        raise JarvisError("Install uiautomation from requirements.txt to use screen controls.") from error
    try:
        with auto.UIAutomationInitializerInThread():
            yield auto
    except (COMError, OSError, RuntimeError) as error:
        raise JarvisError("Windows could not read controls in that app. Try showing the grid.") from error


def _label(text: str) -> str:
    return " ".join(re.findall(r"[^\W_]+", text.casefold()))


def _last_sentence(text: str) -> str:
    value = text.rstrip()
    breaks = list(re.finditer(r"(?<=[.!?])\s+(?=\S)|\n\s*(?=\S)", value))
    return value[breaks[-1].end():] if breaks else value.lstrip()


def _walk(control):
    from comtypes import COMError

    queue = deque([control])
    visited = 0
    deadline = time.monotonic() + 2.5
    while queue and visited < 450 and time.monotonic() < deadline:
        item = queue.popleft()
        visited += 1
        try:
            children = item.GetChildren()
        except (COMError, OSError):
            continue
        yield item
        queue.extend(children[:150])


@dataclass(frozen=True)
class _Target:
    label: str
    point: tuple[int, int]
    runtime_id: tuple[int, ...] = ()


@dataclass(frozen=True)
class _Screen:
    handle: int
    bounds: tuple[int, int, int, int]
    targets: tuple[_Target, ...]


class WindowsInteraction:
    def __init__(self, contact: dict[str, str]):
        self.contact = contact
        self.overlay: subprocess.Popen | None = None
        self.screen: _Screen | None = None
        self.dictation_focus = None
        self.recent_text = ""
        self.recent_focus = None
        if os.name == "nt":
            enable_dpi_awareness()

    def execute(self, decision: Decision) -> str | Proposal:
        action, target = decision.action, decision.target
        if action is Action.CANCEL:
            self.cancel()
            return "Canceled the current screen selection or dictation."
        if os.name != "nt":
            raise JarvisError("Screen controls are available in Windows or in the model-free demo.")
        if action is Action.SHOW_TARGETS:
            return self.show(target)
        if action is Action.POINTER:
            return self.pointer(decision)
        if action is Action.SCROLL:
            return self.scroll(target, decision.value or 3, decision.detail)
        if action is Action.PRESS_KEY:
            key_names(target)
            self._active()
            self.dismiss()
            self.recent_text = ""
            send_key(target)
            return f"Pressed {target}."
        if action is Action.TYPE_TEXT:
            return self.type_text(target, decision.detail)
        if action is Action.SELECT_SENTENCE:
            return self.select_sentence()
        if action is Action.DICTATION:
            return self.dictation(target)
        if action is Action.BROWSER:
            return self.browser(decision)
        if action is Action.FILL_CONTACT:
            return self.contact_plan(target == "readback")
        raise JarvisError("That screen command is unavailable.")

    def dismiss(self) -> None:
        if self.overlay is not None:
            if self.overlay.poll() is None:
                self.overlay.terminate()
                self.overlay.wait(timeout=3)
            self.overlay = None
        self.screen = None

    def cancel(self) -> None:
        self.dismiss()
        self.dictation_focus = None

    @staticmethod
    def _active() -> int:
        import win32gui

        handle = win32gui.GetForegroundWindow()
        title = win32gui.GetWindowText(handle).casefold() if handle else ""
        if not handle or title.startswith("jarvis voice mode"):
            raise JarvisError("Switch to the app you want to control first.")
        return handle

    @staticmethod
    def _bounds(handle: int) -> tuple[int, int, int, int]:
        import win32api
        import win32gui

        left, top, right, bottom = win32gui.GetWindowRect(handle)
        x, y = win32api.GetSystemMetrics(76), win32api.GetSystemMetrics(77)
        width, height = win32api.GetSystemMetrics(78), win32api.GetSystemMetrics(79)
        bounds = max(left, x), max(top, y), min(right, x + width), min(bottom, y + height)
        if bounds[2] - bounds[0] < 48 or bounds[3] - bounds[1] < 48:
            raise JarvisError("Bring the app window into view first.")
        return bounds

    @staticmethod
    def _targets(handle: int, bounds) -> list[_Target]:
        from comtypes import COMError

        left, top, right, bottom = bounds
        targets = {}
        with _accessibility() as auto:
            root = auto.ControlFromHandle(handle)
            if root is None:
                return []
            for control in _walk(root):
                try:
                    role = control.ControlTypeName.removesuffix("Control")
                    if role not in _POINTER_ROLES or control.IsOffscreen or not control.IsEnabled:
                        continue
                    rect = control.BoundingRectangle
                    x = (max(left, rect.left) + min(right, rect.right)) // 2
                    y = (max(top, rect.top) + min(bottom, rect.bottom)) // 2
                    if left <= x < right and top <= y < bottom and rect.left < x < rect.right and rect.top < y < rect.bottom:
                        label = control.Name or role
                        targets.setdefault((x // 20, y // 20), _Target(label, (x, y), tuple(control.GetRuntimeId())))
                except (COMError, OSError):
                    continue
        return sorted(targets.values(), key=lambda target: (target.point[1] // 20, target.point[0]))[:40]

    def show(self, mode: str) -> str:
        self.dismiss()
        handle = self._active()
        bounds = self._bounds(handle)
        left, top, right, bottom = bounds
        targets = self._targets(handle, bounds) if mode == "numbers" else []
        if not targets:
            mode = "grid"
            targets = [
                _Target(f"Grid point {row * 4 + column + 1}", (
                    left + (2 * column + 1) * (right - left) // 8,
                    top + (2 * row + 1) * (bottom - top) // 8,
                ))
                for row in range(4) for column in range(4)
            ]
        if self._active() != handle:
            raise JarvisError("The foreground window changed. Say show numbers again.")
        badges = [
            (number, max(left, min(right - 30, x - 15)), max(top, y - 24))
            for number, (x, y) in enumerate((target.point for target in targets), 1)
        ]
        overlay = subprocess.Popen(
            [sys.executable, "-m", "jarvis.overlay"], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW,
        )
        self.overlay = overlay
        with overlay.stdin:
            overlay.stdin.write(json.dumps(badges).encode("ascii"))
        time.sleep(0.18)
        if overlay.poll() is not None:
            self.dismiss()
            raise JarvisError("Windows could not show the numbered targets.")
        self.screen = _Screen(handle, bounds, tuple(targets))
        return f"Showing {len(targets)} {'grid points' if mode == 'grid' else 'numbered controls'}. Say click and a number."

    def _pointer_target(self, text: str) -> tuple[_Screen, _Target]:
        if text.isdigit():
            if self.screen is None or not 1 <= int(text) <= len(self.screen.targets):
                raise JarvisError("Say show numbers or show grid, then choose a displayed number.")
            return self.screen, self.screen.targets[int(text) - 1]
        handle = self._active()
        bounds = self._bounds(handle)
        targets = self._targets(handle, bounds)
        name = re.sub(r" (?:button|link)$", "", _label(text))
        matches = [target for target in targets if _label(target.label) == name]
        if len(matches) != 1:
            raise JarvisError("Say show numbers and choose the correct control by number.")
        return _Screen(handle, bounds, tuple(targets)), matches[0]

    def _verify_target(self, screen: _Screen, target: _Target) -> None:
        if self._active() != screen.handle or self._bounds(screen.handle) != screen.bounds:
            raise JarvisError("The window changed. Say show numbers again.")
        if target.runtime_id and target not in self._targets(screen.handle, screen.bounds):
            raise JarvisError("The control moved or changed. Say show numbers again.")

    def pointer(self, decision: Decision) -> str | Proposal:
        screen, target = self._pointer_target(decision.target)
        mode = decision.detail
        end = self._pointer_target(str(decision.value))[1] if mode == "drag" else None

        def perform() -> str:
            import win32api
            import win32con

            self._verify_target(screen, target)
            if end is not None:
                self._verify_target(screen, end)
            self.dismiss()
            self.recent_text = ""
            win32api.SetCursorPos(target.point)
            if end is not None:
                win32api.mouse_event(win32con.MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
                try:
                    x, y = target.point
                    for step in range(1, 13):
                        win32api.SetCursorPos((x + (end.point[0] - x) * step // 12, y + (end.point[1] - y) * step // 12))
                        time.sleep(0.015)
                finally:
                    win32api.mouse_event(win32con.MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)
                return "Dragged between the selected points."
            down, up = (
                (win32con.MOUSEEVENTF_RIGHTDOWN, win32con.MOUSEEVENTF_RIGHTUP) if mode == "right click"
                else (win32con.MOUSEEVENTF_LEFTDOWN, win32con.MOUSEEVENTF_LEFTUP)
            )
            for _ in range(2 if mode == "double click" else 1):
                win32api.mouse_event(down, 0, 0, 0, 0)
                win32api.mouse_event(up, 0, 0, 0, 0)
            return f"{'Right-clicked' if mode == 'right click' else 'Clicked'} {target.label}."

        if mode in ("click", "double click") and _IMPORTANT_BUTTON.match(target.label):
            return Proposal(f"Click {target.label}?", perform, "Canceled the click.")
        return perform()

    def scroll(self, direction: str, count: int, unit: str) -> str:
        import win32api
        import win32con

        handle = self._active()
        self.dismiss()
        self.recent_text = ""
        if unit == "page":
            send_key("pageup" if direction == "up" else "pagedown", min(count, 10))
        else:
            left, top, right, bottom = self._bounds(handle)
            win32api.SetCursorPos(((left + right) // 2, (top + bottom) // 2))
            delta = min(count, 20) * (120 if direction == "up" else -120)
            win32api.mouse_event(win32con.MOUSEEVENTF_WHEEL, 0, 0, delta, 0)
        return f"Scrolled {direction}."

    def _focus(self) -> tuple[int, tuple[int, ...]]:
        handle = self._active()
        with _accessibility() as auto:
            focused = auto.GetFocusedControl()
            return handle, tuple(focused.GetRuntimeId()) if focused is not None else ()

    def dictation(self, mode: str) -> str:
        if mode == "stop":
            self.dictation_focus = None
            return "Dictation stopped."
        self.dismiss()
        self.dictation_focus = self._focus()
        self.recent_text = ""
        return "Dictation started. Speak into the focused field. Say stop dictation when you're done."

    def type_text(self, text: str, mode: str) -> str:
        if mode == "contact":
            if text not in self.contact:
                raise JarvisError("Add that value under [contact] in your local config.toml first.")
            text = self.contact[text]
        self.dismiss()
        focus = self._focus()
        if mode == "dictate" and self.dictation_focus != focus:
            raise JarvisError("The focused field changed. Stop dictation, select the field, then start again.")
        if mode == "heading":
            self._select_heading()
        if mode == "dictate" and self.recent_text and not self.recent_text.endswith((" ", "\n")):
            if text and text[0] not in "\n,.!?;:":
                text = " " + text
        send_text(text)
        self.recent_text = (self.recent_text + text)[-1500:] if mode == "dictate" else text
        self.recent_focus = focus
        return "Typed into the focused app."

    @staticmethod
    def _text_range(auto):
        focused = auto.GetFocusedControl()
        if focused is None or focused.IsPassword:
            return None
        return focused.GetPattern(auto.PatternId.TextPattern)

    def _select_heading(self) -> None:
        with _accessibility() as auto:
            pattern = self._text_range(auto)
            if pattern is not None:
                document = pattern.DocumentRange
                lines = document.GetText(2000).splitlines()
                if lines and lines[0]:
                    start, end = auto.TextPatternRangeEndpoint.Start, auto.TextPatternRangeEndpoint.End
                    heading = document.Clone()
                    heading.MoveEndpointByRange(end, document, start, waitTime=0)
                    heading.MoveEndpointByUnit(end, auto.TextUnit.Character, len(lines[0]), waitTime=0)
                    if heading.GetText() == lines[0]:
                        heading.Select(waitTime=0)
                        return
            focused = auto.GetFocusedControl()
            if focused is None or focused.IsPassword or focused.ControlTypeName != "EditControl":
                raise JarvisError("Select a text field or document editor first.")
        send_key("ctrl home")
        send_key("shift end")

    def select_sentence(self) -> str:
        self.dismiss()
        with _accessibility() as auto:
            pattern = self._text_range(auto)
            if pattern is not None and (selection := pattern.GetSelection()):
                cursor = selection[-1]
                tail = cursor.Clone()
                start, end = auto.TextPatternRangeEndpoint.Start, auto.TextPatternRangeEndpoint.End
                tail.MoveEndpointByRange(start, cursor, end, waitTime=0)
                tail.MoveEndpointByUnit(start, auto.TextUnit.Character, -1200, waitTime=0)
                document = pattern.DocumentRange
                if tail.textRange.CompareEndpoints(start, document.textRange, start) < 0:
                    tail.MoveEndpointByRange(start, document, start, waitTime=0)
                preceding = tail.GetText()
                sentence = _last_sentence(preceding)
                if sentence:
                    padding = len(preceding) - len(preceding.rstrip())
                    match = cursor.Clone()
                    match.MoveEndpointByRange(start, cursor, end, waitTime=0)
                    match.MoveEndpointByUnit(start, auto.TextUnit.Character, -len(sentence) - padding, waitTime=0)
                    if padding:
                        match.MoveEndpointByUnit(end, auto.TextUnit.Character, -padding, waitTime=0)
                    if match.GetText() == sentence:
                        match.Select(waitTime=0)
                        return "Selected the last sentence."
        if self.recent_text and self.recent_focus == self._focus():
            sentence = _last_sentence(self.recent_text)
            if sentence and len(sentence) <= 500:
                send_key("shift left", len(sentence) + len(self.recent_text) - len(self.recent_text.rstrip()))
                return "Selected the last dictated sentence."
        raise JarvisError("Focus a text editor or dictate a sentence first.")

    def browser(self, decision: Decision) -> str:
        import psutil
        import win32process

        handle = self._active()
        _, pid = win32process.GetWindowThreadProcessId(handle)
        try:
            browser = psutil.Process(pid).name().casefold()
        except psutil.Error:
            browser = ""
        if browser not in _BROWSERS:
            raise JarvisError("Switch to your browser first.")
        self.dismiss()
        self.recent_text = ""
        mode = decision.target
        if mode == "tab":
            rank = decision.value
            if rank is None or not 0 <= rank <= 8:
                raise JarvisError("Choose browser tab one through eight, or the last tab.")
            send_key(f"ctrl {rank or 9}")
            return f"Switched to {'the last tab' if rank == 0 else f'tab {rank}'}."
        if mode == "find":
            send_key("ctrl f")
            time.sleep(0.16)
            if self._active() != handle:
                raise JarvisError("The browser is no longer in front.")
            send_key("ctrl a")
            send_text(decision.detail)
            return f"Searching this page for {decision.detail}."
        send_key(_BROWSER_KEYS[mode])
        return {"next": "Switched to the next tab.", "previous": "Switched to the previous tab.",
                "new": "Opened a new tab.", "close": "Closed the current tab.", "reopen": "Reopened the last tab.",
                "back": "Went back a page.", "forward": "Went forward a page."}[mode]

    @staticmethod
    def _form_controls(auto, handle, wanted):
        from comtypes import COMError

        root = auto.ControlFromHandle(handle)
        if root is None:
            return {}
        fields = {}
        duplicates = set()
        for control in _walk(root):
            try:
                if (
                    control.ControlTypeName not in ("EditControl", "ComboBoxControl") or control.IsPassword
                    or control.IsOffscreen or not control.IsEnabled
                ):
                    continue
                label = _label(control.Name)
                field = _FIELD_NAMES.get(label)
                if field not in wanted:
                    continue
                pattern = control.GetPattern(auto.PatternId.ValuePattern)
                if pattern is None or pattern.IsReadOnly:
                    continue
                if field in fields:
                    duplicates.add(field)
                fields[field] = (tuple(control.GetRuntimeId()), label, control, pattern)
            except (COMError, OSError):
                continue
        return {key: value for key, value in fields.items() if key not in duplicates}

    def contact_plan(self, readback: bool) -> Proposal:
        if not self.contact:
            raise JarvisError("Add your saved contact details under [contact] in your local config.toml first.")
        self.dismiss()
        handle = self._active()
        with _accessibility() as auto:
            matches = self._form_controls(auto, handle, self.contact)
            expected = {key: field[:2] for key, field in matches.items()}
        if not expected:
            raise JarvisError("I couldn't find matching editable contact fields in the foreground app.")
        labels = ", ".join(label for _, label in expected.values())

        def perform() -> str:
            from comtypes import COMError

            if self._active() != handle:
                raise JarvisError("The foreground app changed. Ask to fill the form again.")
            with _accessibility() as auto:
                current = self._form_controls(auto, handle, self.contact)
                if any(key not in current or current[key][:2] != field for key, field in expected.items()):
                    raise JarvisError("The form changed. Ask to fill it again.")
                filled = []
                for key in expected:
                    if self._active() != handle:
                        break
                    _, label, _, pattern = current[key]
                    value = self.contact[key]
                    try:
                        pattern.SetValue(value, waitTime=0.08)
                        if pattern.Value == value:
                            filled.append(f"{label}, {value}" if readback else label)
                    except (COMError, OSError):
                        continue
                if not filled:
                    raise JarvisError("Windows could not fill those fields.")
            suffix = f" Skipped {len(expected) - len(filled)} fields." if len(filled) != len(expected) else ""
            return "Filled " + ", ".join(filled) + "." + suffix

        return Proposal(f"Fill your saved details in {labels}?", perform, "Canceled filling the form.")
