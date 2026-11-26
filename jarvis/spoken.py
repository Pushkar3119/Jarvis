"""Small integers used in spoken commands."""

import re


_SMALL = dict(zip(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen "
    "fifteen sixteen seventeen eighteen nineteen".split(), range(20),
))
_TENS = dict(zip("twenty thirty forty fifty sixty seventy eighty ninety".split(), range(20, 100, 10)))
_ORDINALS = dict(zip(
    "first second third fourth fifth sixth seventh eighth ninth tenth eleventh twelfth thirteenth fourteenth fifteenth sixteenth".split(),
    range(1, 17),
))


def spoken_number(text: str) -> int | None:
    text = " ".join(re.sub(r"(?<=[a-z])-(?=[a-z])", " ", text.strip().casefold()).split())
    if re.fullmatch(r"\d{1,3}(?:\.0+)?(?:st|nd|rd|th)?", text):
        return int(re.match(r"\d+", text)[0])
    if text in _SMALL:
        return _SMALL[text]
    if text in _ORDINALS:
        return _ORDINALS[text]
    if text in _TENS:
        return _TENS[text]
    if text in ("one hundred", "hundred"):
        return 100
    parts = text.split()
    if len(parts) == 2 and parts[0] in _TENS and 0 < _SMALL.get(parts[1], 0) < 10:
        return _TENS[parts[0]] + _SMALL[parts[1]]
    return None
