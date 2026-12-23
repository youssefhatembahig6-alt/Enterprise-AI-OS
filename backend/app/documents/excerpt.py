"""The part of a long passage that a question is about, still its own text.

The answer model reads at most 4,096 tokens, so a passage may have to be shortened. Keeping
its start loses whatever it says later. The part kept is the one with the question's words,
cut at sentence or line ends, and its offsets move with it, so a quote from it opens at the
same place in the stored file."""

from __future__ import annotations

import re
from collections.abc import Sequence
from itertools import pairwise
from typing import Any

from app.documents import language

_BREAK = re.compile(r"(?<=[.!?\u061f\u3002])\s+|\n+")
_SPACE = re.compile(r"\s+")


def around(text: str, start: int, end: int, size: int) -> tuple[int, int]:
    """At most ``size`` characters of ``text`` that hold ``start``..``end`` (as much of it
    as fits), from the start of a sentence or line to the end of one where there is one."""

    if len(text) <= size:
        return 0, len(text)
    end = min(end, start + size)
    spare = size - (end - start)
    low = max(0, min(start - spare // 2, len(text) - size))
    high = min(len(text), low + size)
    for pattern in (_BREAK, _SPACE):
        cuts = [m.end() for m in pattern.finditer(text, low, start + 1) if m.end() <= start]
        if low == 0 or cuts:
            low = low if low == 0 else cuts[0]
            break
    for pattern in (_BREAK, _SPACE):
        ends = [m.start() for m in pattern.finditer(text, end, high)]
        if high == len(text) or ends:
            high = high if high == len(text) else ends[-1]
            break
    return low, high


def match(text: str, terms: Sequence[language.Term]) -> tuple[int, int] | None:
    """The stretch of ``text`` that says most of the question's words: from the sentence or
    line that has the most different ones. None when it has none of them."""

    folded, place = language.folded(text)
    found = [
        (place[m.start()], place[m.end() - 1] + 1, n)
        for n, term in enumerate(terms)
        for m in term.expression.finditer(folded)
    ]
    if not found:
        return None
    cuts = [0, *(m.end() for m in _BREAK.finditer(text)), len(text)]
    best: tuple[int, int, int, int] | None = None
    for low, high in pairwise(cuts):
        inside = [(a, b, n) for a, b, n in found if low <= a < high]
        if inside and (best is None or len({n for *_, n in inside}) > best[0]):
            first, last = min(a for a, _, _ in inside), max(b for _, b, _ in inside)
            best = (len({n for *_, n in inside}), -low, first, last)
    return best[2:] if best else None


def shortened(passage: dict[str, Any], at: tuple[int, int], size: int) -> dict[str, Any]:
    """The passage with only the part around ``at``. A table keeps its header row, which is
    context when the row it heads is no longer next to it."""

    text = passage["span_text"]
    low, high = around(text, *at, size)
    if low == 0 and high == len(text):
        return passage
    prefix = passage["prefix"]
    if low > 0 and passage.get("element_type") == "table" and "\n" not in prefix[:-1]:
        prefix += text.split("\n", 1)[0] + "\n"  # not repeated there, as in later row groups
    line = passage.get("line_at_start")
    return {
        **passage,
        "prefix": prefix,
        "span_text": text[low:high],
        "char_start": passage["char_start"] + low,
        "char_end": passage["char_start"] + high,
        **({"line_at_start": line + text.count("\n", 0, low)} if line is not None else {}),
    }
