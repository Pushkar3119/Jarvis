"""Resolve explicit desktop requests and their arguments from the user's words."""

import re
from collections.abc import Iterable

from . import JarvisError
from .model import Action, Decision


_SMALL = dict(zip(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen "
    "fifteen sixteen seventeen eighteen nineteen".split(), range(20),
))
_TENS = dict(zip("twenty thirty forty fifty sixty seventy eighty ninety".split(), range(20, 100, 10)))
_LEVELS = {**_SMALL, **_TENS, "hundred": 100, "one hundred": 100, "half": 50, "max": 100, "maximum": 100}
_UP = r"increase|raise|boost|brighten|up|louder|brighter"
_DOWN = r"decrease|reduce|lower|dim|down|quieter|dimmer"
_YT = r"you\s*tube"
_POLITE = re.compile(r"^(?:(?:please|(?:can|could|would|will) you)\s+)+", re.IGNORECASE)
_SERVER = re.compile(r"\b(?:development|dev|demo|local) server\b|\bserver\s*$", re.IGNORECASE)


def _percent(text: str) -> int:
    value = re.sub(r"\s*(?:%|per\s*cent|percentage points?|points?)$", "", text.strip().casefold())
    value = " ".join(re.sub(r"(?<=[a-z])-(?=[a-z])", " ", value).split())
    if re.fullmatch(r"\d{1,3}(?:\.0+)?", value):
        number = int(value.split(".")[0])
    elif value in _LEVELS:
        number = _LEVELS[value]
    else:
        parts = value.split()
        if len(parts) != 2 or parts[0] not in _TENS or not 0 < _SMALL.get(parts[1], 0) < 10:
            raise JarvisError("Say a percentage from zero to one hundred.")
        number = _TENS[parts[0]] + _SMALL[parts[1]]
    if not 0 <= number <= 100:
        raise JarvisError("Say a percentage from zero to one hundred.")
    return number


def _level_request(text: str) -> Decision | None:
    if re.fullmatch(r"(?:unmute|mute)(?: (?:my |the )?(?:sound|audio|speakers|volume))?", text):
        return Decision(Action.VOLUME, text.split()[0])
    if re.fullmatch(r"(?:turn|switch) (?:the )?sound (?:on|off)", text):
        return Decision(Action.VOLUME, "unmute" if text.endswith(" on") else "mute")

    if re.match(r"^how bright\b", text):
        return Decision(Action.BRIGHTNESS, "status")
    if re.match(r"^how loud\b", text):
        return Decision(Action.VOLUME, "status")
    if re.search(r"^(?:it(?:'s| is)|(?:the |my )?(?:volume|sound|audio) is) too (?:loud|quiet)$", text):
        return Decision(Action.VOLUME, "decrease" if text.endswith("loud") else "increase", value=10)
    if re.fullmatch(r"(?:the |my )?(?:screen|display) is too (?:bright|dark|dim)", text):
        return Decision(Action.BRIGHTNESS, "decrease" if text.endswith("bright") else "increase", value=10)

    if re.search(r"\b(?:brightness|brighter|brighten|dimmer|dim)\b", text):
        action = Action.BRIGHTNESS
    elif re.search(r"\b(?:volume|sound|louder|quieter)\b", text):
        action = Action.VOLUME
    else:
        return None

    if re.match(r"^(?:check|show|read|tell me|what(?:'s| is))\b", text):
        if re.search(r"\b(?:volume|brightness)(?: level)?(?: at| set to)?$", text):
            return Decision(action, "status")
    if not re.match(
        rf"^(?:set|make|turn|adjust|change|volume|brightness|{_UP}|{_DOWN})\b", text,
    ):
        return None
    if target := re.search(r"\b(?:to|at)\s+(.+)$", text):
        return Decision(action, "set", value=_percent(target[1]))
    direction = re.search(rf"\b({_UP}|{_DOWN})\b", text)
    if direction:
        amount = re.search(r"\bby\s+(.+)$", text)
        if amount is None:
            amount = re.search(r"\b(?:up|down)\s+(\d.+|\d|[a-z -]+ percent)$", text)
        value = _percent(amount[1]) if amount and amount[1] not in ("a bit", "a little", "a little bit") else 10
        mode = "decrease" if re.fullmatch(_DOWN, direction[1]) else "increase"
        return Decision(action, mode, value=value)
    if amount := re.fullmatch(r"(?:volume|brightness)\s+(.+)", text):
        return Decision(action, "set", value=_percent(amount[1]))
    if re.match(r"^(?:set|change|adjust)\b", text):
        raise JarvisError("Tell me the percentage or say how much to turn it up or down.")
    return None


def _destination(text: str) -> str:
    return text.strip().strip('"\u201c\u201d').strip("'").strip()


def control_request(request: str, projects: Iterable[str] = ()) -> Decision | None:
    """Return a typed action for a clear desktop request, keeping names verbatim."""
    text = request.strip().rstrip(".!?").strip().replace("\u2019", "'")
    text = re.sub(r"^(?:hey\s+)?jarvis[\s,:]+", "", text, flags=re.IGNORECASE)
    text = _POLITE.sub("", text)
    text = re.sub(r"[ ,]+please$", "", text, flags=re.IGNORECASE)
    words = text.casefold()
    if not words:
        return None
    if re.match(r"^(?:do not|don't|never)\b", words):
        return Decision(Action.REPLY, message="Okay.")

    if re.fullmatch(r"(?:what can you do|what are your features|show (?:your )?(?:commands|features)|help)", words):
        return Decision(Action.REPLY, message=(
            "I can open, focus, minimize and close apps. I can open files and websites, find YouTube videos and "
            "channels, control playback, adjust volume and brightness, check the battery, take screenshots, "
            "read desktop text, organize folders, "
            "check CPU and RAM, and manage configured development servers."
        ))

    if re.fullmatch(r"(?:open|follow) (?:the |my )?(?:clipboard link|link (?:from|in|on) (?:my |the )?clipboard|link i (?:just )?copied)", words):
        return Decision(Action.OPEN_CLIPBOARD_LINK)
    if re.fullmatch(
        r"(?:(?:check|show|read|what(?:'s| is)) (?:my |the )?)?battery(?: level| status| percentage)?"
        r"|how much battery (?:is )?left", words,
    ):
        return Decision(Action.BATTERY)
    if re.fullmatch(r"(?:take|save|capture)(?: a| the)? screenshot|screenshot", words):
        return Decision(Action.SCREENSHOT)

    media = {
        r"(?:pause|stop) (?:the )?(?:playback|media|music|song|video)": "pause",
        r"(?:resume|continue) (?:the )?(?:playback|media|music|song|video)": "resume",
        r"(?:next|skip(?: to the next)?) (?:track|song|media)": "next",
        r"(?:previous|last|go back (?:one|a)) (?:track|song|media)": "previous",
        r"(?:toggle (?:playback|media|music)|play or pause(?: (?:media|music))?)": "toggle",
    }
    for pattern, mode in media.items():
        if re.fullmatch(pattern, words):
            return Decision(Action.MEDIA, mode)

    if result := re.fullmatch(
        r"(?:open|play|watch) (?:the )?(first|second|third|fourth|fifth|sixth) (?:youtube )?result", words,
    ):
        rank = ("first", "second", "third", "fourth", "fifth", "sixth").index(result[1]) + 1
        return Decision(Action.YOUTUBE_RESULT, value=rank)

    # A title can contain words such as "volume", "screen", or "server".
    if follow := re.match(rf"^open {_YT} (?:and(?: then)?|then) (.+)$", text, re.IGNORECASE):
        if video := re.fullmatch(r"(?:play|watch) (.+)", follow[1], re.IGNORECASE):
            title = re.sub(rf"\s+on {_YT}$", "", video[1], flags=re.IGNORECASE)
            return Decision(Action.YOUTUBE_VIDEO, _destination(title))
        if search := re.fullmatch(r"search for (.+)", follow[1], re.IGNORECASE):
            return Decision(Action.YOUTUBE_SEARCH, _destination(search[1]))
        text = follow[1]
        words = text.casefold()
    targets = (
        (rf"(?:search|find) (?:on )?{_YT}(?: for)? (.+)", Action.YOUTUBE_SEARCH),
        (rf"(?:search|look) for (.+) on {_YT}", Action.YOUTUBE_SEARCH),
        (rf"(?:open|go to|show) (?:the )?(?:{_YT} )?channel (.+?)(?: on {_YT})?", Action.YOUTUBE_CHANNEL),
        (rf"(?:open|go to|show) (.+?) (?:channel(?: on {_YT})?|{_YT} channel)", Action.YOUTUBE_CHANNEL),
        (rf"(?:open|play|watch|find) (?:the |a )?(?:{_YT} )?video (?:called )?(.+?)(?: on {_YT})?", Action.YOUTUBE_VIDEO),
        (rf"(?:play|watch|open) (.+?) on {_YT}", Action.YOUTUBE_VIDEO),
        (r"(?:search (?:the web|google)(?: for)?|google|look up) (.+)", Action.WEB_SEARCH),
        (r"(?:switch|go back) to (.+)|(?:focus|bring to the front) (.+)", Action.FOCUS_APP),
        (r"minimi[sz]e (.+)", Action.MINIMIZE_APP),
        (r"(?:close(?: down)?|quit|exit) (.+)", Action.CLOSE_APP),
    )
    for pattern, action in targets:
        match = re.fullmatch(pattern, text, re.IGNORECASE)
        if match:
            target = _destination(next(value for value in match.groups() if value))
            if action is Action.YOUTUBE_CHANNEL and target.casefold().endswith("'s"):
                target = target[:-2].rstrip()
            return Decision(action, target)

    if level := _level_request(words):
        return level

    match = re.fullmatch(r"(open(?: up)?|launch|start|run|go to) (.+)", text, re.IGNORECASE)
    if match:
        target = _destination(match[2])
        alias = target.casefold().removeprefix("the ")
        if match[1].casefold() in ("launch", "start", "run") and (_SERVER.search(target) or alias in projects):
            return None
        return Decision(Action.OPEN_TARGET, target)
    return None
