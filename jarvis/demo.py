"""Model-free examples using sample desktop text and a temporary workspace."""

import re
import socket
import sys
from pathlib import Path
from typing import Sequence

from .config import Project, Settings
from .controls import DemoControls
from .desktop import Desktop
from .model import Action, Decision, Message


class DemoDesktop(Desktop):
    def make_controls(self, settings: Settings) -> DemoControls:
        return DemoControls(settings)

    def system_status(self) -> str:
        return "Sample metrics show 18% CPU usage and 5.2 of 16.0 GiB RAM in use."

    def clipboard_text(self) -> str:
        return "The sample clipboard has a release note about faster search and a fix for CSV export."

    def screen_text(self) -> str:
        return "The sample screen shows a build dashboard. The build passed and all 24 tests succeeded."


class DemoModel:
    def decide(self, request: str, history: Sequence[Message]) -> Decision:
        words = set(re.findall(r"[a-z]+", request.lower()))
        if "clipboard" in words:
            return Decision(Action.CLIPBOARD)
        if "screen" in words:
            return Decision(Action.SCREEN)
        if words & {"cpu", "ram", "memory", "system", "status"}:
            return Decision(Action.SYSTEM_STATUS)
        if "preview" in words:
            return Decision(Action.PREVIEW_SORT, "inbox")
        if words & {"sort", "organize", "organise"}:
            return Decision(Action.SORT, "inbox")
        if "server" in words and words & {"stop", "shut"}:
            return Decision(Action.STOP_SERVER, "demo")
        if "server" in words and words & {"start", "launch", "run"}:
            return Decision(Action.START_SERVER, "demo")
        return Decision(
            Action.REPLY,
            message=(
                "Try 'Explain the screen', 'What's on the clipboard?', 'Check CPU and RAM', "
                "'Preview the inbox sort', 'Organize the inbox', or 'Start the demo server'."
            ),
        )

    def explain(self, request: str, source: str, text: str) -> str:
        return text


def create_demo(root: Path) -> Settings:
    inbox = root / "inbox"
    inbox.mkdir()
    (inbox / "notes.txt").write_text("Prepare release notes.\n", encoding="utf-8")
    (inbox / "agenda.md").write_text("# Weekly planning\n", encoding="utf-8")
    (inbox / "budget.csv").write_text("item,cost\nnotebook,4\n", encoding="utf-8")

    site = root / "site"
    site.mkdir()
    (site / "index.html").write_text(
        '<!doctype html><html lang="en"><meta charset="utf-8">'
        "<title>Jarvis demo server</title><h1>Jarvis demo server is running.</h1></html>\n",
        encoding="utf-8",
    )
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    project = Project(
        directory=site,
        command=(sys.executable, "-m", "http.server", str(port), "--bind", "127.0.0.1"),
        url=f"http://127.0.0.1:{port}/",
    )
    return Settings(folders={"inbox": inbox}, projects={"demo": project})
