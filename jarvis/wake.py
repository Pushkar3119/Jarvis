"""Manage the spoken wake phrase and short follow-up window."""

import re


def command_text(text: str) -> str:
    return text.casefold().strip(" .!?,:;")


class WakeGate:
    def __init__(self, phrase: str):
        parts = re.findall(r"\w+", phrase)
        self.pattern = (
            re.compile(r"^\s*" + r"[\s,.:;!?-]+".join(map(re.escape, parts)) + r"\b[\s,.:;!?-]*", re.IGNORECASE)
            if parts else None
        )
        self.ready = False

    def arm(self) -> None:
        self.ready = True

    def strip_wake(self, text: str) -> str:
        return self.pattern.sub("", text, count=1) if self.pattern else text

    def receive(self, text: str) -> str:
        if self.pattern is None:
            return text
        if self.pattern.match(text):
            request = self.strip_wake(text)
            self.ready = not bool(request)
            return request
        if self.ready:
            self.ready = False
            return text
        return ""


_DICTATION_MARKS = {
    "new line": "\n", "new paragraph": "\n\n", "period": ".", "comma": ",",
    "question mark": "?", "exclamation mark": "!", "colon": ":", "semicolon": ";",
}


def dictation_text(text: str) -> str:
    return _DICTATION_MARKS.get(command_text(text), text)
