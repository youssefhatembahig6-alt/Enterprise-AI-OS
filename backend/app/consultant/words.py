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


# -- one word in two forms

_ENDING = re.compile(r"(?<=\w{3})(?:ings?|ed|es|s|e|ment|al|\u0627)$")
# Two words for one thing to do, so that "Building" is the cost of "build a depot".
_SAME = (
    frozenset(("construction", "building", "build")), frozenset(("rent", "rental", "lease")),
    frozenset(("staff", "recruitment", "recruiting", "hire", "salaries")),
    frozenset(("نفتح", "نفتتح", "افتتاح", "فتح")),
    frozenset(("بناء", "نبني", "انشاء")), frozenset(("ايجار", "نستاجر", "استئجار")),
)  # fmt: skip

# "تشغيل" (running) is the noun of "نشغل" (we run), and so for every verb of this form.
_DOING = re.compile(r"ت(\w\w)ي(\w)|[ني](\w{3})")


def _root(word: str) -> str:
    found = _DOING.fullmatch(word)
    return "".join(filter(None, found.groups())).replace("ؤ", "\u0627") if found else ""


# "عيادتنا" (our clinic) is a "عيادة"; "مستودعنا" is a "مستودع".
_OURS = re.compile(r"(?<=\w{3})ت(?:نا|كم|هم|\u0647\u0627)$|(?<=\w{4})(?:نا|كم|هم|\u0647\u0627)$")


def plain_noun(word: str) -> str:
    """An Arabic noun without the ending that says whose it is."""

    if not (found := _OURS.search(word)):
        return word
    return word[: found.start()] + ("\u0647" if found.group()[0] == "\u062a" else "")


def same_word(a: str, b: str) -> bool:
    a, b = plain_noun(a), plain_noun(b)
    if a == b or (len(a) > 4 and a[:5] == b[:5]) or _ENDING.sub("", a) == _ENDING.sub("", b):
        return True
    # A first letter that is a preposition in one form and part of the word in the other.
    if a and b and ((a[0] in "وفبلك" and a[1:] == b) or (b[0] in "وفبلك" and b[1:] == a)):
        return True
    if (root := _root(a)) and root == _root(b):
        return True
    return any({_ENDING.sub("", w) for w in group} >= {_ENDING.sub("", a), _ENDING.sub("", b)}
               for group in _SAME)  # fmt: skip


__all__ = ["ARABIC", "arabic", "bare", "cue", "leftover", "plain", "plain_noun", "same_word"]
