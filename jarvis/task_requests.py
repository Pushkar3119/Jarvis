"""Recognize one-off desktop and browser tasks from an utterance."""

import re
from dataclasses import dataclass

from . import JarvisError
from .web_apps import web_app


@dataclass(frozen=True)
class DesktopTask:
    request: str
    commands: tuple[str, ...]


@dataclass(frozen=True)
class BrowserTask:
    app: str
    folders: tuple[str, ...] = ()
    chat: str = ""
    text: str = ""
    sign_in: bool = False


_VERB = (
    r"open|launch|start|go to|go back|switch|select|click|double.click|right.click|press|"
    r"type|enter|replace|minimi[sz]e|close|show|scroll|find|wait for|set|increase|decrease|"
    r"raise|lower|mute|unmute|copy|move|rename|undo|play|pause|resume|check|take"
)
_STEP = re.compile(rf"(?:\s*[,.;]\s*|\s+)(?:(?:and then|then|after that|and)\s+)?(?=(?:{_VERB})\b)", re.I)
_QUOTED = re.compile(r'"[^"]*"|“[^”]*”|(?<!\w)\'[^\']*\'(?!\w)')
_TASK = re.compile(r"^(?:(?:please|can you)\s+)?(?:(?:run|do|complete) (?:a |this |the )?task|task)(?:\s+to)?[\s,:]+", re.I)
_DRIVE = re.compile(r"\b(?:google drive|my drive)\b", re.I)
_WHATSAPP = re.compile(r"\bwhats\s*app(?: web)?\b", re.I)
_PROMPT = re.compile(
    r"\b(?:write|type|enter|draft|put)\s+(?:(?:this|the|a)\s+)?(?:(?:in|as|into)\s+(?:the\s+)?)?"
    r"prompt(?:\s+(?:saying|that|to))?[\s,:]+(.+)$",
    re.I | re.S,
)
_FOLDER = re.compile(
    r"\b(?:open|go\s+to|find|enter|navigate\s+to)\s+(?:(?:the|my)\s+)?(?:folder (?:named |called )?)?"
    r"(.+?)(?=\s*(?:[,.;\n]|\b(?:and then|then|in that|and (?:open|go to|find|enter))\b|$))",
    re.I | re.S,
)
_CHAT = re.compile(
    r"\b(?:open|go to|find|select|switch to)\s+(?:the\s+)?(?:chat\s+(?:with|named|called)\s+)?"
    r"(.+?)(?:['’]s)?(?:\s+chat)?[ ,.;]+(?:and\s+|then\s+|and then\s+)?"
    r"(?:type|draft|write)\s+(?:the\s+|this\s+)?(?:message[\s,:]+)?(.+)$",
    re.I | re.S,
)


def _unquote(text: str) -> str:
    text = text.strip()
    if len(text) >= 2 and (text[0], text[-1]) in {('"', '"'), ("'", "'"), ("“", "”"), ("‘", "’")}:
        return text[1:-1].strip()
    return text


def _commands(text: str) -> tuple[str, ...]:
    # Preserve separators and verbs that belong to a quoted message.
    masked = _QUOTED.sub(lambda match: "x" * len(match[0]), text)
    boundaries = []
    for match in _STEP.finditer(masked):
        separator = match[0].strip()
        if separator and (separator[0] in ",.;" or separator.casefold() in {"and", "then", "and then", "after that"}):
            boundaries.append((match.start(), match.end()))
    commands = []
    begin = 0
    for start, end in boundaries:
        commands.append(text[begin:start].strip(" ,.;\n"))
        begin = end
    commands.append(text[begin:].strip(" ,;\n"))
    return tuple(command for command in commands if command)


def task_request(request: str, *, explicit: bool = False) -> BrowserTask | DesktopTask | None:
    text = request.strip()
    if prefix := _TASK.match(text):
        explicit = True
        text = text[prefix.end():]
    if not text or re.match(r"^(?:do not|don't|never)\b", text, re.I):
        return None
    if not explicit and re.match(r"^(?:how\b|tell me how\b|what happens\b|for example\b)", text, re.I):
        return None

    if match := re.fullmatch(
        r"(open|sign in to) (?:the )?task browser(?: (?:for|to) (.+?))?[.!?]?", text, re.I,
    ):
        app = web_app(match[2] or "drive")
        if app is None:
            raise JarvisError("Choose Google Drive, Gemini, ChatGPT, or WhatsApp for the task browser.")
        return BrowserTask(app, sign_in=match[1].casefold() == "sign in to")
    drive = _DRIVE.search(text)
    download = re.search(r"\bdownload\b", text, re.I)
    if drive and download and re.search(r"\bgemini\b", text, re.I):
        folder_text = text[drive.end():download.start()] if drive.end() <= download.start() else ""
        folders = []
        for match in _FOLDER.finditer(folder_text):
            folder = _unquote(re.sub(r"\s+(?:folder|directory)$", "", match[1].strip(), flags=re.I))
            if folder:
                folders.append(folder)
        prompt = _PROMPT.search(text[download.end():])
        if not 1 <= len(folders) <= 8 or not prompt:
            raise JarvisError("Give me the Drive folder names in order and say what to write in the Gemini prompt.")
        return BrowserTask("drive", folders=tuple(folders), text=_unquote(prompt[1]))

    if match := _WHATSAPP.search(text):
        tail = text[match.end():].lstrip(" ,.;")
        tail = re.sub(r"^(?:and then|and|then)\s+", "", tail, flags=re.I)
        if draft := _CHAT.search(tail):
            chat = re.sub(r"(?:['’]s)?\s+chat$", "", _unquote(draft[1]), flags=re.I)
            return BrowserTask("whatsapp", chat=chat, text=_unquote(draft[2]))

    if not explicit and not re.match(rf"^(?:(?:please|can you)\s+)?(?:{_VERB})\b", text, re.I):
        return None
    if not explicit and re.match(r"^(?:type|enter|replace)\s", text, re.I):
        return None
    commands = _commands(text)
    if explicit or len(commands) > 1:
        return DesktopTask(text, commands)
    return None
