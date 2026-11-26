"""Run one approved action per turn and keep recent conversational context."""

import subprocess
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, replace
from secrets import token_urlsafe
from time import perf_counter
from typing import Literal

from . import JarvisError
from .automation import Servers, plan_sort
from .config import Settings
from .controls import CONTROL_ACTIONS
from .desktop import Desktop
from .desktop_requests import control_request
from .links import http_url
from .model import Action, Decision, Message, Model
from .plans import Proposal


@dataclass(frozen=True)
class Turn:
    message: str
    action: Action | None = None
    target: str = ""
    status: Literal["completed", "awaiting_approval", "declined", "error"] = "completed"
    routing_ms: float | None = None
    action_ms: float | None = None
    approval_id: str | None = None
    moves: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class _PendingTurn:
    request: str
    result: Turn
    proposal: Proposal


def _elapsed_ms(start: float) -> float:
    return round((perf_counter() - start) * 1000, 1)


_ACTION_ERRORS = (JarvisError, OSError, subprocess.SubprocessError)
try:
    from pywintypes import error as _WindowsError
except ImportError:
    pass
else:
    _ACTION_ERRORS += (_WindowsError,)


class Assistant:
    def __init__(self, model: Model, desktop: Desktop, settings: Settings, servers: Servers, *, voice_enabled: bool = False):
        self.model = model
        self.desktop = desktop
        self.controls = desktop.make_controls(settings)
        self.folders = settings.folders
        self.servers = servers
        self.voice_enabled = voice_enabled
        self.history: deque[Message] = deque(maxlen=12)
        self._pending: _PendingTurn | None = None

    def respond(self, request: str, confirm: Callable[[str], bool]) -> str:
        return self.respond_turn(request, confirm).message

    def respond_turn(self, request: str, confirm: Callable[[str], bool]) -> Turn:
        result = self.begin(request)
        if result.approval_id is None:
            return result
        try:
            approved = confirm(result.message)
        except (EOFError, KeyboardInterrupt):
            self._pending = None
            raise
        return self.confirm(result.approval_id, approved)

    @property
    def pending(self) -> Turn | None:
        return self._pending.result if self._pending is not None else None

    def begin(self, request: str) -> Turn:
        if self._pending is not None:
            raise JarvisError("Approve or decline the pending action before starting another request.")
        request = request[:2000]
        routed_at = perf_counter()
        try:
            decision = control_request(request, self.servers.projects) or self.model.decide(request, list(self.history))
        except _ACTION_ERRORS as error:
            return self._finish(request, Turn(str(error), status="error", routing_ms=_elapsed_ms(routed_at)))

        receipt = Turn("", action=decision.action, target=decision.target, routing_ms=_elapsed_ms(routed_at))
        action_started = perf_counter()
        try:
            outcome = self._dispatch(decision, request)
        except _ACTION_ERRORS as error:
            return self._finish(request, replace(
                receipt, message=str(error), status="error", action_ms=_elapsed_ms(action_started),
            ))
        if isinstance(outcome, Proposal):
            result = replace(
                receipt, message=outcome.prompt, status="awaiting_approval",
                approval_id=token_urlsafe(16), moves=outcome.moves,
            )
            self._pending = _PendingTurn(request, result, outcome)
            return result
        return self._finish(request, replace(receipt, message=outcome, action_ms=_elapsed_ms(action_started)))

    def confirm(self, approval_id: str, approved: bool) -> Turn:
        pending = self._pending
        if pending is None or pending.result.approval_id != approval_id:
            raise JarvisError("This action is no longer awaiting approval.")
        self._pending = None
        receipt = replace(pending.result, approval_id=None)
        if not approved:
            return self._finish(pending.request, replace(
                receipt, message=pending.proposal.declined_message, status="declined",
            ))

        started_at = perf_counter()
        try:
            message = pending.proposal.perform()
            status = "completed"
        except _ACTION_ERRORS as error:
            message, status = str(error), "error"
        return self._finish(pending.request, replace(
            receipt, message=message, status=status, action_ms=_elapsed_ms(started_at),
        ))

    def _finish(self, request: str, result: Turn) -> Turn:
        self.history.extend((
            {"role": "user", "content": request},
            {"role": "assistant", "content": result.message[:1200]},
        ))
        return result

    def shutdown(self) -> None:
        self.controls.shutdown()

    def dictate(self, text: str) -> str:
        return self.controls.execute(Decision(Action.TYPE_TEXT, text, detail="dictate"))

    def _dispatch(self, decision: Decision, request: str) -> str | Proposal:
        action, target = decision.action, decision.target
        if action is Action.REPLY:
            return decision.message
        if action is Action.DICTATION and not self.voice_enabled:
            return "Start Jarvis in voice mode to use hands-free dictation."
        if action is Action.CLOSE_APP:
            prompt, perform = self.controls.close_plan(target)
            return Proposal(prompt, perform, f"Kept {target} open.")
        if action is Action.OPEN_CLIPBOARD_LINK:
            url = http_url(self.desktop.clipboard_text(), allow_domain=False)
            if url is None:
                raise JarvisError("Copy an HTTP or HTTPS link to the clipboard first.")
            return self.controls.execute(replace(decision, target=url))
        if action in CONTROL_ACTIONS:
            return self.controls.execute(decision)
        if action is Action.SYSTEM_STATUS:
            return self.desktop.system_status()
        if action in (Action.CLIPBOARD, Action.SCREEN):
            if action is Action.CLIPBOARD:
                text, source = self.desktop.clipboard_text(), "clipboard"
            else:
                text, source = self.desktop.screen_text(), "screen"
            if not text:
                return f"I couldn't find readable text on the {source}."
            return self.model.explain(request, source, text[:6000])

        if action in (Action.PREVIEW_SORT, Action.SORT):
            if target not in self.folders:
                choices = ", ".join(sorted(self.folders)) or "none"
                raise JarvisError(f"Choose a configured folder. Available folders: {choices}.")
            plan = plan_sort(target, self.folders[target])
            if action is Action.PREVIEW_SORT or not plan.moves:
                return plan.describe()
            return Proposal(
                plan.describe() + " Move these files?",
                lambda: self.controls.files.organize(plan),
                "Folder sort canceled.",
                tuple((move.source.name, move.destination.parent.name) for move in plan.moves[:12]),
            )

        if action in (Action.START_SERVER, Action.STOP_SERVER):
            if target not in self.servers.projects:
                choices = ", ".join(sorted(self.servers.projects)) or "none"
                raise JarvisError(f"Choose a configured project. Available projects: {choices}.")
            if action is Action.STOP_SERVER:
                return self.servers.stop(target)
            return Proposal(
                f"Start the {target} development server?",
                lambda: self.servers.start(target),
                "Server start canceled.",
            )
        raise JarvisError("This action is unavailable.")
