"""Plan and run a one-off task using Jarvis's existing desktop actions."""

import os
from collections.abc import Callable
from pathlib import Path

from . import JarvisError
from .assistant import Assistant, Turn, _ACTION_ERRORS
from .browser_tasks import TaskBrowser
from .desktop_requests import control_request
from .interaction import INTERACTION_ACTIONS
from .model import Action, Decision
from .task_requests import BrowserTask, DesktopTask, task_request


_NOT_TASK_STEPS = {Action.REPLY, Action.DICTATION, Action.CANCEL}
_WINDOW_CHANGES = {Action.OPEN_TARGET, Action.FOCUS_APP, Action.MINIMIZE_APP, Action.CLOSE_APP, Action.PICK_FILE}
_TAB_CHANGES = {"tab", "tab-name", "next", "previous", "new", "reopen", "close"}
_MAX_STEPS = 12


class TaskRunner:
    def __init__(self, assistant: Assistant, profile: Path, *, demo: bool = False):
        self.assistant = assistant
        self.profile = profile
        self.demo = demo
        self.browser: TaskBrowser | None = None

    def close(self) -> None:
        if self.browser is not None:
            self.browser.close()

    def run(
        self, request: str, confirm: Callable[[str], bool], report: Callable[[str], None], *, explicit: bool = False,
    ) -> Turn | None:
        try:
            task = task_request(request, explicit=explicit)
            if task is None:
                return None
            if isinstance(task, BrowserTask):
                if self.demo or os.name != "nt":
                    raise JarvisError("The task browser is available in Windows local mode.")
                if self.browser is None:
                    self.browser = TaskBrowser(self.profile, self.assistant.controls.task_downloads())
                return Turn(self.browser.run(task, confirm, report), Action.TASK)
            return self._desktop(task, confirm, report)
        except _ACTION_ERRORS as error:
            return Turn(str(error), Action.TASK, status="error")

    def _actions(self, commands: tuple[str, ...]) -> tuple[Decision, ...]:
        if len(commands) > _MAX_STEPS:
            raise JarvisError(f"Give me up to {_MAX_STEPS} desktop commands in one task.")
        steps = []
        for command in commands:
            try:
                action = control_request(command, self.assistant.servers.projects)
            except JarvisError:
                return ()
            if action is None or action.action in _NOT_TASK_STEPS:
                return ()
            steps.append(action)
        return tuple(steps)

    def _desktop(self, task: DesktopTask, confirm: Callable[[str], bool], report: Callable[[str], None]) -> Turn:
        commands = task.commands
        decisions = self._actions(commands)
        if not decisions:
            plan = getattr(self.assistant.model, "plan_task", None)
            if plan is None:
                raise JarvisError("Give me the task as specific desktop commands, separated by then.")
            observe = getattr(self.assistant.controls, "visible_controls", None)
            try:
                labels = observe() if observe is not None else ()
            except _ACTION_ERRORS:
                labels = ()
            commands = plan(task.request, labels)
            decisions = self._actions(commands)
            if not decisions:
                raise JarvisError("I couldn't build a complete plan from the available controls. Give me more specific steps.")
            preview = ". ".join(command.rstrip(" .") for command in commands)
            if not confirm(f"My plan is {preview}. Run it?"):
                return Turn("Task canceled before it started.", Action.TASK, status="declined")

        if len(decisions) > 1:
            report(f"I'll run {len(decisions)} steps in order.")
        completed = []
        foreground = getattr(self.assistant.controls, "foreground_window", None)
        expected = None
        for index, (command, decision) in enumerate(zip(commands, decisions), 1):
            last = decisions[index - 2] if index > 1 else None
            selects_tab = decision.action is Action.BROWSER and decision.target in _TAB_CHANGES
            try:
                if last is not None and last.action is Action.OPEN_TARGET and decision.action in INTERACTION_ACTIONS:
                    verify = getattr(self.assistant.controls, "focus_open_target", None)
                    if verify is not None:
                        verify(last.target)
                if foreground is not None and decision.action in INTERACTION_ACTIONS and not selects_tab:
                    active = foreground()
                    if expected is not None and active != expected:
                        raise JarvisError("The foreground window changed during the task.")
                    expected = active
            except _ACTION_ERRORS as error:
                return Turn(f"Stopped before step {index}. {error}", Action.TASK, status="error")
            result = self.assistant.respond_turn(command, confirm)
            if result.status != "completed":
                return Turn(f"Stopped at step {index} of {len(decisions)}. {result.message}", Action.TASK, status=result.status)
            if decision.action in _WINDOW_CHANGES:
                expected = None
            if selects_tab and foreground is not None and index < len(decisions):
                expected = foreground()
            completed.append(result.message)
        if len(completed) == 1:
            return Turn(completed[0], Action.TASK)
        return Turn(f"Completed all {len(completed)} steps. " + " ".join(completed), Action.TASK)
