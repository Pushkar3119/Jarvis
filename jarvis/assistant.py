"""Run one approved action per turn and keep recent conversational context."""

import subprocess
from collections import deque
from collections.abc import Callable

from . import JarvisError
from .automation import Servers, apply_sort, plan_sort
from .config import Settings
from .desktop import Desktop
from .model import Action, Message, Model


class Assistant:
    def __init__(self, model: Model, desktop: Desktop, settings: Settings, servers: Servers):
        self.model = model
        self.desktop = desktop
        self.folders = settings.folders
        self.servers = servers
        self.history: deque[Message] = deque(maxlen=12)

    def respond(self, request: str, confirm: Callable[[str], bool]) -> str:
        request = request[:2000]
        try:
            response = self._respond(request, confirm)
        except (JarvisError, OSError, subprocess.SubprocessError) as error:
            response = str(error)
        self.history.extend((
            {"role": "user", "content": request},
            {"role": "assistant", "content": response[:1200]},
        ))
        return response

    def _respond(self, request: str, confirm: Callable[[str], bool]) -> str:
        decision = self.model.decide(request, list(self.history))
        action, target = decision.action, decision.target
        if action is Action.REPLY:
            return decision.message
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
                return f"Choose a configured folder. Available folders: {choices}."
            plan = plan_sort(target, self.folders[target])
            if action is Action.PREVIEW_SORT or not plan.moves:
                return plan.describe()
            return apply_sort(plan) if confirm(plan.describe() + " Move these files?") else "Folder sort canceled."

        if action in (Action.START_SERVER, Action.STOP_SERVER):
            if target not in self.servers.projects:
                choices = ", ".join(sorted(self.servers.projects)) or "none"
                return f"Choose a configured project. Available projects: {choices}."
            if action is Action.STOP_SERVER:
                return self.servers.stop(target)
            if confirm(f"Start the {target} development server?"):
                return self.servers.start(target)
            return "Server start canceled."
        raise JarvisError("This action is unavailable.")
