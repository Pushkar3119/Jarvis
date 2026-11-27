"""Expose a current Windows observation and apply grounded keyboard/mouse actions."""

import base64
import io
import os
import re
from collections.abc import Callable
from time import monotonic, sleep

from . import JarvisError
from .agent import Control, Observation, OpenedApp, ScreenChanged, Window
from .agent_model import AgentStep
from .browser_tabs import BROWSER_PROCESSES, focus_window
from .controls import WindowsControls, _visible_windows
from .interaction import _POINTER_ROLES, _accessibility, _walk
from .screen_ocr import read_positions
from .win_input import click_at, drag_between, key_names, scroll_at, send_key, send_text


_INTERACTIVE = _POINTER_ROLES | {"DataItem", "Document", "HeaderItem", "Spinner", "ToggleSwitch"}
_EDITORS = {"Edit", "Document"}
_READABLE = {"Text", "Header", "HeaderItem", "Document", "StatusBar"}
_COMMAND_WINDOWS = {"cmd", "powershell", "pwsh", "windowsterminal", "regedit"}
_COMMAND_TARGET = re.compile(r"\b(?:command prompt|cmd(?:\.exe)?|powershell|pwsh|terminal|registry editor|regedit)\b", re.I)
_WORDS = re.compile(r"[^\W_]{3,}")
_COMMON_WORDS = {"the", "this", "that", "and", "for", "your", "with", "into", "will", "open", "click"}
_BROWSER_TOOLBAR = re.compile(r"\b(?:tabs?|toolbar|bookmark|browser history|address bar)\b", re.I)


def _clip(text: str, size: int = 90) -> str:
    return " ".join(text.split())[:size]


def _visible_bounds(control, bounds) -> tuple[int, int, int, int] | None:
    rect = control.BoundingRectangle
    left, top = max(rect.left, bounds[0]), max(rect.top, bounds[1])
    right, bottom = min(rect.right, bounds[2]), min(rect.bottom, bounds[3])
    if left >= right or top >= bottom:
        return None
    return left, top, right, bottom


def _point(control, bounds, *, clickable: bool = False) -> tuple[int, int] | None:
    visible = _visible_bounds(control, bounds)
    if visible is None:
        return None
    left, top, right, bottom = visible
    if clickable:
        x, y, valid = control.GetClickablePoint()
        if valid and left <= x < right and top <= y < bottom:
            return x, y
    return (left + right) // 2, (top + bottom) // 2


def _value(auto, control, role: str, browser: bool) -> tuple[str, str]:
    value = control.GetPattern(auto.PatternId.ValuePattern)
    if value is not None:
        return _clip(value.Value, 160), "" if value.IsReadOnly else "editable"
    pattern = control.GetPattern(auto.PatternId.TextPattern)
    if pattern is not None and (role == "Edit" or not browser and control.HasKeyboardFocus):
        return _clip(pattern.DocumentRange.GetText(160), 160), "editable"
    return "", "editable" if role == "Edit" and control.IsKeyboardFocusable else ""


def _read_control(auto, element, bounds, browser: bool = False) -> tuple[Control | None, str]:
    if element.IsOffscreen or not (point := _point(element, bounds)):
        return None, ""
    role = element.ControlTypeName.removesuffix("Control")
    name = _clip(element.Name)
    line = name if role in _READABLE else ""
    if role not in _INTERACTIVE or not element.IsEnabled or element.IsPassword:
        return None, line if not element.IsPassword else ""
    value, state = _value(auto, element, role, browser) if role in _EDITORS else ("", "")
    if role == "Document" and not state:
        return None, line
    if role == "TabItem":
        pattern = element.GetPattern(auto.PatternId.SelectionItemPattern)
        state = "selected" if pattern is not None and pattern.IsSelected else ""
    if role in {"CheckBox", "RadioButton", "ToggleSwitch"}:
        pattern = element.GetPattern(auto.PatternId.TogglePattern)
        state = {0: "off", 1: "on", 2: "mixed"}.get(pattern.ToggleState, "") if pattern is not None else ""
    if element.HasKeyboardFocus:
        state = f"{state}, focused" if state else "focused"
    runtime_id = tuple(element.GetRuntimeId())
    if not runtime_id:
        return None, line
    return Control(role, name or role, value, state, runtime_id, point), line


def _page_root(root, bounds):
    from comtypes import COMError

    fallback = root
    for element in _walk(root):
        try:
            if element.ControlTypeName == "DocumentControl" and not element.IsOffscreen and _point(element, bounds):
                if element.AutomationId == "RootWebArea":
                    return element
                if element.ClassName == "ContentsWebView":
                    fallback = element
        except (COMError, OSError):
            continue
    return fallback


def _screen_image(bounds):
    from PIL import Image, ImageGrab

    pic = ImageGrab.grab(bbox=bounds, all_screens=True).convert("RGB")
    pic.thumbnail((1100, 840), Image.Resampling.LANCZOS)
    return pic


def _encoded_image(image) -> str:
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", quality=78)
    return base64.b64encode(buffer.getvalue()).decode("ascii")


def _process(handle: int) -> str:
    import psutil
    import win32process

    _, pid = win32process.GetWindowThreadProcessId(handle)
    try:
        return psutil.Process(pid).name().casefold().removesuffix(".exe")
    except psutil.Error:
        return ""


def _draft_editor(auto, handle: int):
    import win32gui

    if win32gui.GetForegroundWindow() != handle:
        raise ScreenChanged("The draft window lost focus.")
    editor = auto.GetFocusedControl()
    if (
        editor is None or editor.ControlTypeName.removesuffix("Control") not in _EDITORS
        or editor.IsPassword or not editor.IsEnabled
    ):
        return None
    window = editor.GetTopLevelControl()
    if window is None or window.NativeWindowHandle != handle:
        return None
    value = editor.GetPattern(auto.PatternId.ValuePattern)
    if value is None or value.IsReadOnly:
        return None
    return tuple(editor.GetRuntimeId()), value


class WindowsAgentDesktop:
    def __init__(self, controls: WindowsControls):
        self.controls = controls

    def begin(self) -> None:
        if os.name != "nt":
            raise JarvisError("Desktop agent mode needs an unlocked Windows desktop.")
        self.controls.interaction.dismiss()

    def open_named_app(self, target: str) -> OpenedApp | None:
        if not target or _COMMAND_TARGET.search(target):
            return None
        opened = self.controls.open_named_app(target)
        if opened is None:
            return None
        name, handle = opened
        return OpenedApp(name, handle, draft_editor=_process(handle) == "notepad")

    def write_draft(self, app: OpenedApp, text: str, stopped: Callable[[], bool]) -> bool:
        import win32gui

        if not win32gui.IsWindow(app.handle) or _process(app.handle) != "notepad":
            raise ScreenChanged("Notepad closed before I could write the draft.")
        focus_window(app.handle)
        with _accessibility() as auto:
            def wait_for_editor(matches):
                deadline = monotonic() + 4
                while monotonic() < deadline and not stopped():
                    editor = _draft_editor(auto, app.handle)
                    if editor is not None and matches(*editor):
                        return editor
                    sleep(0.1)
                return None

            previous = wait_for_editor(lambda editor_id, value: True)
            if stopped():
                return False
            if previous is None:
                raise JarvisError("Notepad’s editor did not become ready.")
            title = win32gui.GetWindowText(app.handle)
            previous_id, previous_value = previous
            was_empty = previous_value.Value == ""
            send_key("ctrl+n")
            fresh = wait_for_editor(lambda editor_id, value: not value.Value and (
                editor_id != previous_id or not was_empty or win32gui.GetWindowText(app.handle) != title
            ))
            if stopped():
                return False
            current = _draft_editor(auto, app.handle)
            if fresh is None or current is None or current[0] != fresh[0] or current[1].Value:
                raise JarvisError("I couldn't verify a new blank document in Notepad.")
            expected = text.replace("\r\n", "\n").replace("\r", "\n")
            current[1].SetValue(expected.replace("\n", "\r\n"))
            if wait_for_editor(lambda editor_id, value: (
                editor_id == fresh[0] and value.Value.replace("\r\n", "\n").replace("\r", "\n") == expected
            )) is not None:
                return True
        if stopped():
            return False
        raise JarvisError("I couldn't read back the complete draft from Notepad.")

    @staticmethod
    def stop_requested() -> bool:
        import win32api
        import win32con

        return bool(win32api.GetAsyncKeyState(win32con.VK_ESCAPE) & 0x8000)

    @staticmethod
    def settle() -> None:
        sleep(0.45)

    def observe(self, goal: str, *, visual: bool = False) -> Observation:
        import win32gui
        from comtypes import COMError

        handle = win32gui.GetForegroundWindow()
        if not handle:
            raise JarvisError("Unlock Windows and bring the task window forward.")
        title, process = _clip(win32gui.GetWindowText(handle), 130), _process(handle)
        browser = process in BROWSER_PROCESSES
        bounds = self.controls.interaction._bounds(handle)
        goal_words = set(_WORDS.findall(goal.casefold())) - _COMMON_WORDS
        controls, text = [], []
        focus = ""
        image_bounds = bounds
        with _accessibility() as auto:
            active = auto.GetFocusedControl()
            if active is not None:
                try:
                    role = active.ControlTypeName.removesuffix("Control")
                    focus = "Protected field" if active.IsPassword else f"{role}: {_clip(active.Name)}"
                except (COMError, OSError):
                    pass
            root = auto.ControlFromHandle(handle)
            if root is not None:
                if browser and not _BROWSER_TOOLBAR.search(goal):
                    root = _page_root(root, bounds)
                    if root.ControlTypeName == "DocumentControl":
                        image_bounds = _visible_bounds(root, bounds) or bounds
                for element in _walk(root):
                    try:
                        control, line = _read_control(auto, element, bounds, browser)
                    except (COMError, OSError, TypeError):
                        continue
                    if control is not None:
                        controls.append(control)
                    if line:
                        text.append(line)

        def priority(item: Control) -> tuple:
            turns_up = len(goal_words.intersection(_WORDS.findall(item.label.casefold())))
            return ("focused" not in item.state, -turns_up, item.point or (0, 0))

        controls.sort(key=priority)
        lines = tuple(sorted(dict.fromkeys(text), key=lambda line: -len(goal_words.intersection(_WORDS.findall(line.casefold()))))[:12])
        windows = tuple(Window(window.handle, _clip(window.title), window.process) for window in _visible_windows()[:9])
        image = None
        if visual:
            screenshot = _screen_image(image_bounds)
            image = _encoded_image(screenshot)
            left, top, right, bottom = image_bounds
            known = {item.label.casefold() for item in controls}
            visual_items = []
            for label, x, y in read_positions(screenshot):
                label = _clip(label)
                if not label or label.casefold() in known:
                    continue
                point = (
                    left + int(x * (right - left) / screenshot.width),
                    top + int(y * (bottom - top) / screenshot.height),
                )
                visual_items.append(Control("VisualText", label, point=point))
            visual_items.sort(key=priority)
            controls = controls[:26] + visual_items[:10]
        if win32gui.GetForegroundWindow() != handle:
            raise ScreenChanged("The foreground window changed during observation.")
        return Observation(handle, title, process, bounds, tuple(controls[:36]), lines, windows, focus, image, image_bounds)

    def _check(self, screen: Observation) -> None:
        import win32gui

        if (
            win32gui.GetForegroundWindow() != screen.handle
            or self.controls.interaction._bounds(screen.handle) != screen.bounds
            or _clip(win32gui.GetWindowText(screen.handle), 130) != screen.title
        ):
            raise ScreenChanged("The window changed since I inspected it.")

    @staticmethod
    def _hit(screen: Observation, point: tuple[int, int]) -> None:
        import win32con
        import win32gui

        hit = win32gui.WindowFromPoint(point)
        top = win32gui.GetAncestor(hit, 2) if hit else 0
        if top != screen.handle and (not top or win32gui.GetWindow(top, win32con.GW_OWNER) != screen.handle):
            raise ScreenChanged("A different window covers that point.")

    @staticmethod
    def _coordinates(screen: Observation, target: str, count: int) -> list[tuple[int, int]]:
        if screen.image is None:
            raise JarvisError("Inspect the screenshot before choosing mouse coordinates.")
        parts = [part.strip(" ()[]") for part in target.split(",")]
        if len(parts) != count or any(not part.isdecimal() or not 0 <= int(part) <= 1000 for part in parts):
            raise JarvisError("Use comma-separated screenshot coordinates from zero to 1000.")
        left, top, right, bottom = screen.image_bounds or screen.bounds
        return [
            (left + int(x) * (right - left - 1) // 1000, top + int(y) * (bottom - top - 1) // 1000)
            for x, y in zip(parts[::2], parts[1::2])
        ]

    def _check_pixels(self, screen: Observation, points: list[tuple[int, int]]) -> None:
        from PIL import Image, ImageChops, ImageStat

        before = Image.open(io.BytesIO(base64.b64decode(screen.image))).convert("RGB")
        image_bounds = screen.image_bounds or screen.bounds
        after = _screen_image(image_bounds)
        left, top, right, bottom = image_bounds
        if before.size != after.size:
            raise ScreenChanged("The screenshot size changed.")
        for point in points:
            self._hit(screen, point)
            x = (point[0] - left) * before.width // (right - left)
            y = (point[1] - top) * before.height // (bottom - top)
            patch = max(0, x - 18), max(0, y - 18), min(before.width, x + 19), min(before.height, y + 19)
            difference = ImageChops.difference(before.crop(patch), after.crop(patch))
            if max(ImageStat.Stat(difference).mean) > 23:
                raise ScreenChanged("The visible target changed after the screenshot.")

    def label(self, step: AgentStep, screen: Observation) -> str:
        if step.action in {"click", "double_click", "right_click", "fill"}:
            return screen.control(step.target).label
        if step.action == "focus":
            return screen.window(step.target).title
        if step.action == "point":
            point = self._coordinates(screen, step.target, 2)[0]
            self._check(screen)
            self._hit(screen, point)
            with _accessibility() as auto:
                element = auto.ControlFromPoint(*point)
                if element is not None and element.ControlTypeName.removesuffix("Control") in _POINTER_ROLES:
                    return _clip(element.Name)
        return ""

    def _control_action(self, step: AgentStep, screen: Observation) -> None:
        from comtypes import COMError

        wanted = screen.control(step.target)
        if wanted.role == "VisualText":
            if step.action == "fill":
                raise JarvisError("Click the visible label first, then use the focused editor.")
            self._check_pixels(screen, [wanted.point])
            self._check(screen)
            click_at(wanted.point, right=step.action == "right_click", count=2 if step.action == "double_click" else 1)
            return
        with _accessibility() as auto:
            root = auto.ControlFromHandle(screen.handle)
            if root is None:
                raise ScreenChanged("The window lost its controls.")
            for element in _walk(root):
                try:
                    if tuple(element.GetRuntimeId()) != wanted.runtime_id:
                        continue
                    control, _ = _read_control(auto, element, screen.bounds, screen.process in BROWSER_PROCESSES)
                except (COMError, OSError, TypeError):
                    continue
                if (
                    control is None or control.role != wanted.role or control.label != wanted.label
                    or control.point != wanted.point or control.value != wanted.value
                ):
                    break
                self._check(screen)
                if step.action == "fill":
                    if control.role not in _EDITORS or "editable" not in control.state:
                        raise JarvisError("That control is not an editable field.")
                    value = element.GetPattern(auto.PatternId.ValuePattern)
                    if value is not None and not value.IsReadOnly:
                        value.SetValue(step.text, waitTime=0)
                    else:
                        element.SetFocus(waitTime=0)
                        focused = auto.GetFocusedControl()
                        if focused is None or tuple(focused.GetRuntimeId()) != wanted.runtime_id:
                            raise ScreenChanged("The editor did not receive keyboard focus.")
                        self._check(screen)
                        send_key("ctrl a")
                        send_text(step.text)
                else:
                    selection = element.GetPattern(auto.PatternId.SelectionItemPattern)
                    invoke = element.GetPattern(auto.PatternId.InvokePattern)
                    if step.action == "click" and control.role == "TabItem" and selection is not None:
                        selection.Select(waitTime=0)
                    elif step.action == "click" and control.role in {"Button", "Hyperlink", "MenuItem", "SplitButton"} and invoke is not None:
                        invoke.Invoke(waitTime=0)
                    else:
                        point = _point(element, screen.bounds, clickable=True)
                        if point is None:
                            raise ScreenChanged("That control is no longer visible.")
                        self._hit(screen, point)
                        click_at(point, right=step.action == "right_click", count=2 if step.action == "double_click" else 1)
                return
        raise ScreenChanged("The control moved or changed.")

    def perform(self, step: AgentStep, screen: Observation) -> None:
        import win32gui

        self._check(screen)
        action = step.action
        if action == "focus":
            target = screen.window(step.target)
            if not win32gui.IsWindow(target.handle) or _process(target.handle) != target.process:
                raise ScreenChanged("That window is no longer open.")
            focus_window(target.handle)
            return
        if action == "open":
            if not step.target or _COMMAND_TARGET.search(step.target):
                raise JarvisError("Choose an app or website for the task.")
            self.controls.open_target(step.target)
            return
        if screen.process in _COMMAND_WINDOWS:
            raise JarvisError("Choose an ordinary app window for desktop actions.")
        if action in {"click", "double_click", "right_click", "fill"}:
            self._control_action(step, screen)
        elif action in {"point", "drag"}:
            points = self._coordinates(screen, step.target, 2 if action == "point" else 4)
            self._check_pixels(screen, points)
            self._check(screen)
            if action == "point":
                click_at(points[0])
            else:
                drag_between(*points)
        elif action == "scroll":
            direction = step.target.casefold()
            if direction not in {"up", "down"}:
                raise JarvisError("Choose a scroll direction of up or down.")
            left, top, right, bottom = screen.bounds
            point = ((left + right) // 2, (top + bottom) // 2)
            self._hit(screen, point)
            scroll_at(point, direction, 4)
        else:
            with _accessibility() as auto:
                focused = auto.GetFocusedControl()
                if focused is not None and focused.IsPassword:
                    raise JarvisError("Complete the private field yourself, then resume the task.")
                current = (
                    f"{focused.ControlTypeName.removesuffix('Control')}: {_clip(focused.Name)}"
                    if focused is not None else ""
                )
                if current != screen.focused:
                    raise ScreenChanged("The focused field changed before the keyboard action.")
                if action == "type" and not any(
                    "editable, focused" == element.state for element in screen.controls
                ):
                    raise JarvisError("Choose an editable field before typing.")
            self._check(screen)
            if action == "type":
                send_text(step.text)
            elif action == "key":
                keys = key_names(step.target)
                if "win" in keys and keys[-1] in {"r", "x", "l"}:
                    raise JarvisError("Choose a keyboard shortcut inside the current app.")
                send_key(step.target)
