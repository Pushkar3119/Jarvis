"""Parse commands for screen interaction, browser navigation and file work."""

import re

from . import JarvisError
from .model import Action, Decision
from .spoken import spoken_number
from .web_apps import web_app


_CONTACT_NAMES = {
    "name": "name", "full name": "name", "first name": "first-name", "last name": "last-name",
    "email": "email", "email address": "email", "phone": "phone", "phone number": "phone",
    "address": "address", "street address": "address", "city": "city", "state": "state",
    "postal code": "postal-code", "zip code": "postal-code", "country": "country",
}


def _unquote(text: str) -> str:
    text = text.strip()
    if len(text) >= 2 and (text[0], text[-1]) in {('"', '"'), ("'", "'"), ("\u201c", "\u201d"), ("\u2018", "\u2019")}:
        return text[1:-1]
    return text


def _index(text: str) -> int:
    number = spoken_number(text)
    if number is None or number < 1:
        raise JarvisError("Say a positive number for that target.")
    return number


def _tab(target: str) -> Decision:
    label = re.sub(r"^the\s+", "", _unquote(target), flags=re.I).strip()
    if label.casefold() in {"", "next", "other"}:
        return Decision(Action.BROWSER, "next")
    if label.casefold() == "previous":
        return Decision(Action.BROWSER, "previous")
    rank = 0 if label.casefold() == "last" else spoken_number(label)
    if rank is not None:
        return Decision(Action.BROWSER, "tab", value=rank)
    return Decision(Action.BROWSER, "tab-name", detail=label)


def advanced_request(raw: str) -> Decision | None:
    text = raw.rstrip(" .!?")
    words = text.casefold()
    simple = {
        "show numbers": Decision(Action.SHOW_TARGETS, "numbers"),
        "number the screen": Decision(Action.SHOW_TARGETS, "numbers"),
        "show grid": Decision(Action.SHOW_TARGETS, "grid"),
        "show the grid": Decision(Action.SHOW_TARGETS, "grid"),
        "hide numbers": Decision(Action.CANCEL),
        "hide grid": Decision(Action.CANCEL),
        "cancel": Decision(Action.CANCEL),
        "cancel action": Decision(Action.CANCEL),
        "start dictation": Decision(Action.DICTATION, "start"),
        "stop dictation": Decision(Action.DICTATION, "stop"),
        "next tab": Decision(Action.BROWSER, "next"),
        "switch tabs": Decision(Action.BROWSER, "next"),
        "switch tab": Decision(Action.BROWSER, "next"),
        "previous tab": Decision(Action.BROWSER, "previous"),
        "show tabs": Decision(Action.BROWSER, "list"),
        "list tabs": Decision(Action.BROWSER, "list"),
        "open a new tab": Decision(Action.BROWSER, "new"),
        "new tab": Decision(Action.BROWSER, "new"),
        "close this tab": Decision(Action.BROWSER, "close"),
        "close tab": Decision(Action.BROWSER, "close"),
        "reopen the last tab": Decision(Action.BROWSER, "reopen"),
        "go back a page": Decision(Action.BROWSER, "back"),
        "go forward a page": Decision(Action.BROWSER, "forward"),
        "browser back": Decision(Action.BROWSER, "back"),
        "browser forward": Decision(Action.BROWSER, "forward"),
        "list audio devices": Decision(Action.AUDIO_OUTPUT, "list"),
        "list audio outputs": Decision(Action.AUDIO_OUTPUT, "list"),
    }
    if words in simple:
        return simple[words]

    if match := re.fullmatch(r"drag (?:number )?(.+?) to (?:number )?(.+)", words):
        return Decision(Action.POINTER, str(_index(match[1])), value=_index(match[2]), detail="drag")
    if match := re.fullmatch(r"(double[- ]click|right[- ]click|click) (?:the |number )?(.+)", text, re.IGNORECASE):
        mode = match[1].casefold().replace("-", " ")
        number = spoken_number(match[2])
        return Decision(Action.POINTER, str(number) if number is not None else _unquote(match[2]), detail=mode)
    if match := re.fullmatch(r"scroll (up|down)(?: (?:by )?(.+?)(?: (lines?|pages?))?)?", words):
        count = _index(match[2]) if match[2] else 3
        return Decision(Action.SCROLL, match[1], value=count, detail="page" if (match[3] or "").startswith("page") else "line")
    if match := re.fullmatch(r"press (.+)", text, re.IGNORECASE):
        return Decision(Action.PRESS_KEY, match[1])
    if match := re.fullmatch(r"wait for (?:the )?(.+?)(?: to appear)?", text, re.IGNORECASE):
        return Decision(Action.WAIT_CONTROL, _unquote(match[1]))

    if re.fullmatch(r"select (?:the )?last (?:dictated )?sentence", words):
        return Decision(Action.SELECT_SENTENCE)
    if match := re.fullmatch(r"replace (?:the )?(heading|selected text|selection) with (.+)", raw, re.IGNORECASE):
        return Decision(Action.TYPE_TEXT, _unquote(match[2]), detail="heading" if match[1].casefold() == "heading" else "replace")
    if match := re.fullmatch(r"(?:type|enter) (.+)", raw, re.IGNORECASE):
        value = _unquote(match[1])
        contact = re.fullmatch(r"my (.+)", value.rstrip(" .!?").casefold())
        if contact and contact[1] in _CONTACT_NAMES:
            return Decision(Action.TYPE_TEXT, _CONTACT_NAMES[contact[1]], detail="contact")
        return Decision(Action.TYPE_TEXT, value)

    if match := re.fullmatch(
        r"(?:switch(?: to)?|go to|move to|select|jump to|change to) (?:the )?(?:browser )?ta[bp]s?(?: (?:to )?(.+))?",
        text, re.IGNORECASE,
    ):
        return _tab(match[1] or "")
    if match := re.fullmatch(
        r"(?:switch(?: to)?|go to|move to|select|jump to|change to) (?:the )?(.+?) (?:browser )?ta[bp]",
        text, re.IGNORECASE,
    ):
        return _tab(match[1])
    if (match := re.fullmatch(r"switch to (.+)", text, re.IGNORECASE)) and web_app(match[1]):
        return _tab(match[1])
    if match := re.fullmatch(r"find (.+?) (?:on|in) (?:this|the|the current) (?:web )?page", text, re.IGNORECASE):
        return Decision(Action.BROWSER, "find", detail=_unquote(match[1]))
    if re.fullmatch(r"(?:fill|autofill) (?:in )?(?:my )?(?:saved )?contact details(?: and read (?:them|it) back)?", words):
        return Decision(Action.FILL_CONTACT, "readback" if "read" in words else "fill")

    if match := re.fullmatch(r"(open|select) (?:the )?(?:(.+?) file result|file result (.+))", words):
        return Decision(Action.PICK_FILE, match[1], value=_index(match[2] or match[3]))
    if re.fullmatch(r"open (?:it|the (?:found|selected) file)", words):
        return Decision(Action.PICK_FILE, "open")
    if match := re.fullmatch(r"(rename|move|copy) (?:it|(?:the )?(?:found|selected) file|file result (.+?)) to (.+)", text, re.IGNORECASE):
        actions = {"rename": Action.RENAME_FILE, "move": Action.MOVE_FILE, "copy": Action.COPY_FILE}
        rank = _index(match[2]) if match[2] else None
        return Decision(actions[match[1].casefold()], _unquote(match[3]), value=rank)
    if re.fullmatch(r"undo (?:the )?(?:last )?(?:file (?:move|rename|sort)|move|rename|sort)", words):
        return Decision(Action.UNDO_FILE)
    if match := re.fullmatch(r"(?:find|search for) (.+)", text, re.IGNORECASE):
        if not re.search(r"\byou\s*tube\b", match[1], re.IGNORECASE) and re.search(
            r"\b(?:files?|pdfs?|docx|xlsx|pptx|documents?|downloaded|downloads|yesterday|today)\b", match[1], re.IGNORECASE,
        ):
            return Decision(Action.FIND_FILE, _unquote(match[1]))

    if match := re.fullmatch(
        r"(?:put|place|snap) (.+?) (?:on|to) (?:the )?(left|right) and (.+?) (?:on|to) (?:the )?(left|right)",
        text, re.IGNORECASE,
    ):
        if match[2].casefold() == match[4].casefold():
            raise JarvisError("Choose a different side for each window.")
        left, right = (match[1], match[3]) if match[2].casefold() == "left" else (match[3], match[1])
        return Decision(Action.ARRANGE_WINDOWS, _unquote(left), detail=_unquote(right))
    if match := re.fullmatch(r"(?:put|place|snap) (.+?) (?:on|to) (?:the )?(left|right)(?: side)?", text, re.IGNORECASE):
        return Decision(Action.SNAP_WINDOW, _unquote(match[1]), detail=match[2].casefold())
    if match := re.fullmatch(r"(?:switch|change|set) (?:the )?(?:audio|sound|audio output|output device) to (.+)", text, re.IGNORECASE):
        return Decision(Action.AUDIO_OUTPUT, _unquote(match[1]))
    return None
