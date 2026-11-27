"""Observe, choose one action, execute it, then observe again."""

import re
from collections import defaultdict, deque
from collections.abc import Callable
from dataclasses import dataclass
from threading import Lock
from time import monotonic

from . import JarvisError
from .agent_model import AgentBrain, AgentStep
from .assistant import Turn, _ACTION_ERRORS
from .model import Action
from .win_input import key_names


_SENSITIVE = re.compile(
    r"^(?:send|submit|upload|publish|post|share|delete|remove|erase|empty|replace|overwrite|buy|pay|purchase|place order)\b",
    re.I,
)
_DRAFT = re.compile(r"\b(?:draft|type|write|prepare)\b", re.I)
_SHARING = re.compile(r"\b(?:send|submit|upload|publish|post|share)\b", re.I)
_REMOTE_COMPOSER = re.compile(r"\b(?:whatsapp|gmail|outlook|messenger|chatgpt|gemini|teams|slack|discord)\b", re.I)
_CLICK_ACTIONS = {"click", "double_click", "right_click"}
_MUTATIONS = _CLICK_ACTIONS | {"fill", "type", "key", "scroll", "point", "drag", "focus", "open"}
_VISIBLE_CHECK = re.compile(r"\b(?:verify|confirm|check)(?: that)? ([^.!?]+)[.!?]?\s*$", re.I)
_OPEN_GOAL = re.compile(
    r"^(?:(?:please|first|then|and|just|can you|could you)[\s,]+)*(?:open|launch|start|bring up)[\s,]+(.+)$",
    re.I | re.S,
)
_NEXT_ACTION = re.compile(
    r"(?:[.!?]\s+|[,;]\s*(?:and\s+)?(?:then\s+)?|\s+(?:and(?:\s+then)?|then)\s+)"
    r"(?=(?:open|launch|go|switch|write|draft|compose|type|create|save|close|send|upload|attach|"
    r"download|find|search|check|verify|read|copy|paste|delete|print|press|click|edit|rename)\b)",
    re.I,
)
_WRITE_GOAL = re.compile(r"^(?:write|draft|compose)\s+(.+)$", re.I | re.S)


class ScreenChanged(JarvisError):
    """The target moved before Jarvis could act on it."""


@dataclass(frozen=True)
class Control:
    role: str
    label: str
    value: str = ""
    state: str = ""
    runtime_id: tuple[int, ...] = ()
    point: tuple[int, int] | None = None

    def identity(self) -> tuple:
        return self.runtime_id or (self.role, self.label, self.point)


@dataclass(frozen=True)
class Window:
    handle: int
    title: str
    process: str


@dataclass(frozen=True)
class OpenedApp:
    name: str
    handle: int
    draft_editor: bool = False


@dataclass(frozen=True)
class Observation:
    handle: int
    title: str
    process: str
    bounds: tuple[int, int, int, int]
    controls: tuple[Control, ...] = ()
    text: tuple[str, ...] = ()
    windows: tuple[Window, ...] = ()
    focused: str = ""
    image: str | None = None
    image_bounds: tuple[int, int, int, int] | None = None

    def control(self, reference: str) -> Control:
        if match := re.fullmatch(r"c?(\d{1,2})", reference.casefold()):
            rank = int(match[1])
            if 1 <= rank <= len(self.controls):
                return self.controls[rank - 1]
        raise JarvisError("That control ID is not present on the current screen.")

    def window(self, reference: str) -> Window:
        if match := re.fullmatch(r"w(\d{1,2})", reference.casefold()):
            rank = int(match[1])
            if 1 <= rank <= len(self.windows):
                return self.windows[rank - 1]
        raise JarvisError("That window ID is not present on the current screen.")

    def brief(self) -> dict:
        editors = [f"c{index}" for index, item in enumerate(self.controls, 1) if "editable" in item.state]
        return {
            "app": self.process, "title": self.title, "focus": self.focused,
            "editable_controls": editors,
            "focused_editor": next((
                f"c{index}" for index, item in enumerate(self.controls, 1) if "editable, focused" == item.state
            ), ""),
            "controls": [
                f"c{index} {item.role}: {item.label}"
                + (f" [{item.state}]" if item.state else "")
                + (f" = {item.value}" if item.value else "")
                for index, item in enumerate(self.controls, 1)
            ],
            "visible_text": self.text,
            "windows": [f"w{index} {item.title}" for index, item in enumerate(self.windows, 1)],
        }

    def signature(self) -> tuple:
        return (
            self.handle, self.title, self.focused, self.bounds,
            tuple((item.role, item.label, item.value, item.state, item.point) for item in self.controls), self.text,
        )

    def content_signature(self) -> tuple:
        """Recognize a return to the same view even when focus or layout has shifted."""
        controls = sorted(
            (item.role, item.label, item.value, item.state.removesuffix("focused").removesuffix(", "))
            for item in self.controls
        )
        return self.handle, self.title, tuple(controls), tuple(sorted(self.text))

    def grounds(self, evidence: str) -> bool:
        if evidence.casefold() in {"image", "screenshot"}:
            return self.image is not None
        if re.fullmatch(r"c\d{1,2}", evidence, re.I):
            try:
                self.control(evidence)
            except JarvisError:
                return False
            return True
        words = " ".join(evidence.casefold().split())
        candidates = (self.title, *self.text, *(c.label for c in self.controls), *(c.value for c in self.controls))
        return bool(words) and any(
            re.search(rf"(?<!\w){re.escape(words)}(?!\w)", " ".join(candidate.casefold().split()))
            for candidate in candidates
        )

    def remember(self, reference: str) -> str:
        if re.fullmatch(r"c\d{1,2}", reference, re.I):
            item = self.control(reference)
            return item.value or item.label
        if reference.casefold() not in {"image", "screenshot"} and self.grounds(reference):
            return reference
        raise JarvisError("That text is not visible in the current observation.")

    def result_text(self) -> tuple[str, ...]:
        return (
            self.title, *self.text, *(c.value for c in self.controls if c.value),
            *(c.label for c in self.controls if c.role == "VisualText"),
        )

    def shows_result(self, evidence: str) -> bool:
        wanted = " ".join(re.findall(r"[^\W_]+", evidence.casefold())).removeprefix("the ")
        return bool(wanted) and any(
            " ".join(re.findall(r"[^\W_]+", line.casefold())).removeprefix("the ") == wanted
            for line in self.result_text()
        )


def _approval(step: AgentStep, screen: Observation, goal: str, label: str) -> str:
    if step.action in {"click", "double_click", "point"} and _SENSITIVE.match(label):
        return f"Activate {label} in {screen.title}?"
    if step.action in {"point", "drag"} and _SHARING.search(goal) and not label:
        return f"Use the visual target in {screen.title} for this sharing task?"
    if step.action != "key":
        return ""
    keys = set(key_names(step.target))
    if "delete" in keys and not screen.focused.startswith(("Edit:", "Document:")):
        return f"Delete the selected item in {screen.title}?"
    if keys == {"alt", "f4"}:
        return f"Close {screen.title}?"
    if keys in ({"enter"}, {"ctrl", "enter"}) and (
        _REMOTE_COMPOSER.search(f"{screen.title} {screen.focused}") or _SENSITIVE.match(screen.focused.partition(": ")[2])
    ) and "search" not in screen.focused.casefold() and "address" not in screen.focused.casefold():
        return f"Press Enter in {screen.title}? This may send or submit the current draft."
    return ""


class DesktopAgent:
    def __init__(self, brain: AgentBrain, desktop, max_steps: int = 24):
        self.brain = brain
        self.desktop = desktop
        self.max_steps = max_steps
        self.lock = Lock()

    @staticmethod
    def _result(message: str, status="completed") -> Turn:
        return Turn(message, Action.DESKTOP_AGENT, status=status)

    def _observe(self, goal: str, *, visual: bool = False) -> Observation:
        for _ in range(2):
            try:
                return self.desktop.observe(goal, visual=visual)
            except ScreenChanged:
                self.desktop.settle()
        return self.desktop.observe(goal, visual=visual)

    def run(
        self, goal: str, confirm: Callable[[str], bool], ask: Callable[[str], str],
        report: Callable[[str], None], cancel: Callable[[], bool],
    ) -> Turn:
        goal = goal.strip()
        if not goal or len(goal) > 2400:
            return self._result("Give me a desktop goal of up to 2,400 characters.", "error")
        if not self.lock.acquire(blocking=False):
            return self._result("The previous desktop task is finishing. Try again in a moment.", "error")
        try:
            return self._work(goal, confirm, ask, report, cancel)
        except _ACTION_ERRORS as error:
            return self._result(str(error), "error")
        finally:
            self.lock.release()

    def _work(self, goal, confirm, ask, report, cancel) -> Turn:
        self.desktop.begin()

        def stopped():
            return cancel() or self.desktop.stop_requested()

        if stopped():
            return self._result("Stopped the desktop task.", "declined")
        app = None
        if opening := _OPEN_GOAL.fullmatch(goal):
            target, *remaining = _NEXT_ACTION.split(opening[1], maxsplit=1)
            app = self.desktop.open_named_app(target.strip(" .,!?"))
            if stopped():
                return self._result("Stopped the desktop task.", "declined")
            if app is not None:
                if not remaining:
                    return self._result(f"Opened {app.name}.")
                goal = remaining[0]
                report(f"Opened {app.name}. Say cancel task to stop me.")
        if app is None:
            report("I’ll inspect the desktop and work through the goal. Say cancel task to stop me.")

        self.brain.start()
        if app is not None and app.draft_editor and not _NEXT_ACTION.search(goal) and (draft := _WRITE_GOAL.fullmatch(goal)):
            text = self.brain.compose(draft[1])
            if stopped() or not self.desktop.write_draft(app, text, stopped):
                return self._result("Stopped the desktop task.", "declined")
            return self._result(f"I wrote and verified your draft in {app.name}.")

        screen = self._observe(goal)
        recent = deque(maxlen=5)
        remembered = deque(maxlen=4)
        failed = set()
        corrected = set()
        clicks_by_view = defaultdict(set)
        questions = 0
        actions = 0
        show_pixels = False
        explicit_check = _VISIBLE_CHECK.search(goal)
        evidence = explicit_check[1].strip() if explicit_check else ""
        if len(evidence.split()) < 3:
            evidence = ""
        deadline = monotonic() + 300
        for _ in range(self.max_steps + 6):
            if cancel() or self.desktop.stop_requested():
                return self._result("Stopped the desktop task.", "declined")
            if monotonic() >= deadline:
                break
            picture = screen.image if self.brain.vision and (
                show_pixels or not any(control.role == "VisualText" for control in screen.controls)
            ) else None
            signature = screen.signature()
            frame = screen.brief()
            view = screen.content_signature()
            previous_clicks = clicks_by_view[view]
            blocked_clicks = {
                (action, f"c{index}")
                for index, item in enumerate(screen.controls, 1)
                for action in _CLICK_ACTIONS
                if (action, item.identity()) in previous_clicks
            }
            frame["failed_actions"] = sorted(blocked_clicks | {
                (attempt.action, attempt.target) for attempt, view in failed if view == signature
            })
            step = self.brain.step(
                goal, frame, tuple(recent) + tuple(f"Remembered on screen: {value}" for value in remembered), picture,
            )
            if cancel() or self.desktop.stop_requested():
                return self._result("Stopped the desktop task.", "declined")
            if step.action == "finish":
                if screen.grounds(step.target):
                    current = self._observe(goal, visual=screen.image is not None)
                    if current.signature() == screen.signature() and current.grounds(step.target):
                        return self._result(step.text or "The requested result is visible on screen.")
                    screen = current
                if recent and recent[-1].startswith("The finish evidence"):
                    return self._result("I could not verify the result on screen.", "error")
                recent.append("The finish evidence was not visible. Use the current controls or inspect again.")
                continue
            if step.action in {"look", "blocked", "point", "drag"} and screen.image is None:
                screen = self._observe(goal, visual=True)
                recent.append("A screenshot was inspected. VisualText IDs are clickable text positions.")
                continue
            if step.action in {"look", "blocked"} and picture is None and screen.image is not None and self.brain.vision:
                show_pixels = True
                recent.append("The full screenshot is attached to inspect non-text controls.")
                continue
            if step.action == "blocked":
                return self._result(step.text or "I couldn’t identify the next control.", "error")
            if step.action == "look":
                return self._result("The current model couldn't read that screen. Select a visible control or configure the vision model.", "error")
            if step.action == "ask":
                if questions >= 2 or not step.text.strip():
                    return self._result("I need a more specific target to continue.", "error")
                answer = ask(step.text)
                if not answer:
                    return self._result("Stopped the desktop task while waiting for your answer.", "declined")
                questions += 1
                recent.append(f"User answered: {answer[:300]}")
                screen = self._observe(goal, visual=screen.image is not None)
                continue
            if step.action == "remember":
                try:
                    value = screen.remember(step.target)[:180]
                except JarvisError as error:
                    recent.append(str(error))
                else:
                    if value and value not in remembered:
                        remembered.append(value)
                    recent.append("The visible text is available in the remembered observations.")
                continue
            if step.action == "wait":
                self.desktop.settle()
                screen = self._observe(goal, visual=screen.image is not None)
                recent.append("Waited and checked the current screen.")
                continue
            if step.action not in _MUTATIONS or actions >= self.max_steps:
                break
            key = (step, signature)
            repeated_click = (step.action, step.target.casefold()) in blocked_clicks
            if key in failed or repeated_click:
                retry_key = (step.action, step.target.casefold(), view if repeated_click else signature)
                if retry_key not in corrected:
                    corrected.add(retry_key)
                    recent.append(
                        f"Do not repeat {step.action} {step.target} on this screen. "
                        "Choose a different control or enter the requested data in the editable field."
                    )
                    continue
                return self._result(
                    "I stopped because the same action kept returning to a screen I’d already seen.",
                    "error",
                )
            try:
                label = self.desktop.label(step, screen)
                if step.action in _CLICK_ACTIONS and step.text.strip():
                    hint = re.sub(r"^[\w ]{1,22}:\s*", "", step.text.strip()).casefold().rstrip(".")
                    grounded_label = label.casefold().rstrip(".")
                    if hint and hint not in grounded_label and grounded_label not in hint:
                        raise JarvisError(f"Control {step.target} is labeled {label}. Check the current control IDs.")
                if step.action == "fill" and " ".join(step.text.split()) == screen.control(step.target).value:
                    raise JarvisError("The field already contains that value. Continue to the next required control.")
                if step.action == "type" and any(
                    "focused" in control.state and control.value and " ".join(step.text.split()) == control.value
                    for control in screen.controls
                ):
                    raise JarvisError("The focused editor already contains that text.")
                prompt = _approval(step, screen, goal, label)
                if prompt:
                    if _DRAFT.search(goal) and not _SHARING.search(goal) and (
                        _SHARING.match(label) or _REMOTE_COMPOSER.search(f"{screen.title} {screen.focused}")
                    ):
                        return self._result("Stopped at the send control. You can review the current draft.", "declined")
                    if not confirm(prompt):
                        return self._result("Stopped before the requested confirmation.", "declined")
                if cancel() or self.desktop.stop_requested():
                    return self._result("Stopped the desktop task.", "declined")
                self.desktop.perform(step, screen)
            except ScreenChanged:
                recent.append("The screen changed before that action. No input was sent. Check the new target.")
                screen = self._observe(goal, visual=screen.image is not None)
                continue
            except _ACTION_ERRORS as error:
                failed.add(key)
                recent.append(f"{step.action} {step.target}: {str(error)[:170]}")
                screen = self._observe(goal, visual=screen.image is not None)
                continue
            if step.action in _CLICK_ACTIONS:
                previous_clicks.add((step.action, screen.control(step.target).identity()))
            actions += 1
            self.desktop.settle()
            fresh = self._observe(goal, visual=screen.image is not None)
            changed = screen.signature() != fresh.signature() or screen.image != fresh.image
            if not changed:
                failed.add(key)
            recent.append(
                f"{step.action} {step.target} {label}: "
                + ("screen changed" if changed else "no visible change. Choose a different action.")
            )
            if evidence and fresh.shows_result(evidence) and not screen.shows_result(evidence):
                if cancel() or self.desktop.stop_requested():
                    return self._result("Stopped the desktop task.", "declined")
                return self._result(f"Verified on screen that {evidence[:1].lower() + evidence[1:]}.")
            if fresh.result_text() != screen.result_text() and not cancel() and not self.desktop.stop_requested():
                try:
                    verified = self.brain.verify(goal, fresh.brief())
                except JarvisError:
                    verified = None
                if (
                    verified is not None and not re.fullmatch(r"[cw]\d+", verified.target, re.I)
                    and fresh.grounds(verified.target) and not screen.grounds(verified.target)
                ):
                    if cancel() or self.desktop.stop_requested():
                        return self._result("Stopped the desktop task.", "declined")
                    current = self._observe(goal, visual=fresh.image is not None)
                    if current.signature() == fresh.signature():
                        return self._result(verified.text)
            screen = fresh
        return self._result("I couldn’t verify that the whole desktop task was complete.", "error")
