"""Reading English and Arabic words by fixed rules: one spelling, and cues in both scripts."""

from __future__ import annotations

import re

# The alef forms, alef maksura, teh marbuta and the typographic apostrophe.
_ONE_SPELLING = str.maketrans(
    {**dict.fromkeys("\u0623\u0625\u0622\u0671", "\u0627"), "\u0649": "\u064a",
     "\u0629": "\u0647", "\u2019": "'"}
)  # fmt: skip
_MARKS = re.compile("[\u064b-\u0652\u0640]")
_WORD = re.compile(r"[^\W\d_]{2,}")
# Any letter of the Arabic script.
ARABIC = re.compile("[\u0600-\u06ff]")
_ARABIC_PREFIX = re.compile(r"^(?:[وف]?(?:بال|كال|ال|لل)|[وفبلك](?=\w{3}))(?=\w{2})")


def plain(text: str) -> str:
    """Lower case, one space, and one spelling of the Arabic letters written several ways."""

    text = _MARKS.sub("", text).translate(_ONE_SPELLING)
    return " ".join(text.lower().split())


def arabic(*words: str) -> str:
    """Arabic words, with the prefixes that are written joined to them (و ف ب ل ك ال)."""

    return r"(?<!\w)[وفبلك]{0,2}(?:ال|لل)?(?:" + "|".join(words) + r")(?!\w)"


def cue(english: str, *words: str) -> re.Pattern[str]:
    return re.compile(rf"\b(?:{english})\b" + (f"|{arabic(*words)}" if words else ""), re.I)


def bare(word: str) -> str:
    """An Arabic word without its joined prefixes; an English word as it is."""

    return _ARABIC_PREFIX.sub("", word)


def leftover(text: str, known: frozenset[str]) -> set[str]:
    """The words of ``text`` (already ``plain``) that ``known`` does not hold."""

    return {w for w in _WORD.findall(text) if w not in known and bare(w) not in known}


__all__ = ["ARABIC", "arabic", "bare", "cue", "leftover", "plain"]
