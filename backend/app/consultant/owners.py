"""Whether a translated question gives each figure to the alternative that the employee gave it to.

A translation can keep every amount and swap the names beside them, and then the cheaper option
is the wrong one. The amounts cannot show it, so each figure is placed a second time, in the
employee's own Arabic, and counts only when both readings place it with the same alternative
(``disagree``). What places it there, the strongest first:

* a word that its name and an alternative share, when both are written in one script;
* a name that sounds the same in both ("أسوان" and "Aswan");
* where the alternative stands in the question: the first or the second of "... أم ...".

Nothing is translated or repaired here: where the readings differ, the employee is asked."""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from difflib import SequenceMatcher

from app.consultant.amounts import DIGITS
from app.consultant.intent import main_question
from app.consultant.words import ARABIC, bare, plain, same_word

_WORD = re.compile(r"[^\W_]{2,}")
_JOIN = re.compile(r"\s+(?:or|vs\.?|versus|ام|أم|او|أو|ولا|والا|وإلا|ولّا)\s+", re.I)
_COMMA = re.compile(r"\s*[,،](?!\d)\s*")
_TWO = re.compile(
    r"\bbetween\s+(?P<a>[^?؟]+?)\s+and\s+(?P<b>[^.?؟]+)|"
    r"(?<!\w)بين\s+(?P<c>[^?؟]+?)\s+و(?:بين\s+)?(?P<d>[^.?؟]+)",
    re.I,
)
_SENTENCE = re.compile(r"(?<=[.!?؟;])\s+|\n")
# Consonants that Arabic and Latin letters are written for each other with. Vowels are left out:
# the two scripts write them differently.
_LATIN = (
    ("sh", "S"), ("ch", "S"), ("kh", "k"), ("gh", "k"), ("th", "t"), ("dh", "t"), ("ph", "f"),
    ("ck", "k"), ("ce", "se"), ("ci", "si"), ("x", "ks"), ("c", "k"), ("q", "k"), ("d", "t"),
    ("z", "s"), ("v", "f"), ("p", "b"),
)  # fmt: skip
_ARABIC = str.maketrans(
    {**dict.fromkeys("بپ", "b"), **dict.fromkeys("تطدضثذظ", "t"), **dict.fromkeys("جچ", "j"),
     **dict.fromkeys("كقخغگ", "k"), **dict.fromkeys("سصز", "s"), **dict.fromkeys("فڤ", "f"),
     **dict.fromkeys("حه", "h"), "ش": "S", "ل": "l", "م": "m", "ن": "n", "ر": "r", "و": "w",
     "ي": "y"}
)  # fmt: skip
_SAME_SOUND, _APART = 0.75, 0.25


# "Plan A", "the first plan" and "الخطة أ" say which one it is in the same way in both scripts.
_MARKS = {
    mark: f"#{n}"
    for n, marks in enumerate(
        (
            ("A", "\u0627", "1", "first", "اول", "اولي"),
            ("B", "ب", "2", "second", "ثاني", "ثانيه"),
            ("C", "ج", "3", "third", "ثالث", "ثالثه"),
            ("D", "د", "4", "fourth", "رابع", "رابعه"),
        ),
        1,
    )
    for mark in marks
}
# Not the article: "A" starts a sentence only when a colon or a bracket follows it.
_MARK = re.compile(
    r"(?:(?<=[\w,:(] )[A-D]|^[A-D](?=\s*(?:$|[:(]))|(?<![\w.,])[\u0627\u0623بجد1-4])(?!\w|[.,]\d)"
)


def _words(text: str) -> list[str]:
    text = text.translate(DIGITS)
    marks = [_MARKS[plain(m) if ARABIC.search(m) else m] for m in _MARK.findall(text)]
    words = [bare(w) for w in _WORD.findall(plain(text))]
    return [*marks, *(_MARKS.get(w, w) for w in words)]


def _telling(rows: Sequence[list[str]]) -> list[set[str]]:
    """The words of each row that not all of the rows hold."""

    def common(word: str) -> bool:
        return len(rows) > 1 and all(any(same_word(word, w) for w in row) for row in rows)

    return [{w for w in row if not common(w)} for row in rows]


def place(name: str, among: Sequence[str]) -> int | None:
    """Which of ``among`` a name is about, by the words that not all of them hold."""

    rows = _telling([_words(a) for a in among])
    scores = [0.0] * len(rows)
    for word in set(_words(name)):
        held = [n for n, row in enumerate(rows) if any(same_word(word, w) for w in row)]
        for n in held if len(held) < len(rows) or len(rows) == 1 else ():
            scores[n] += 1 / len(held)
    return _single(scores, 0.01)


def _single(scores: Sequence[float], apart: float) -> int | None:
    best = max(scores, default=0.0)
    near = [n for n, s in enumerate(scores) if s > best - apart]
    return near[0] if best > 0 and len(near) == 1 else None


def _sounds(word: str) -> set[str]:
    """The consonants of a word; "g" is written for two Arabic letters."""

    if ARABIC.search(word):
        return {re.sub(r"[^a-zS]", "", word.removesuffix("\u0647").translate(_ARABIC))}
    low = word.lower()
    for letters, sound in _LATIN:
        low = low.replace(letters, sound)
    low = re.sub(r"[aeiou]|h$", "", low)
    return {low.replace("g", "j"), low.replace("g", "k")}


def _alike(a: str, b: str) -> float:
    return max(
        SequenceMatcher(None, x, y).ratio() if min(len(x), len(y)) > 1 else 0.0
        for x in _sounds(a)
        for y in _sounds(b)
    )


def _heard(rows: Sequence[Iterable[str]], among: Sequence[str]) -> list[int | None]:
    """For each row of Arabic words, which of ``among``, written in Latin letters, holds a name
    that sounds like one of them. "جدة" is "Jeddah", so "الجديدة" beside it is not."""

    names = []
    for row in _telling([[w.lower() for w in re.findall(r"\b[A-Z][a-z]+", a)] for a in among]):
        names.append({*row, "".join(sorted(row, key=" ".join(among).lower().find))})
    scores = [
        [max((_alike(w, n) for w in words if ARABIC.search(w) for n in row), default=0.0)
         for row in names]
        for words in rows
    ]  # fmt: skip
    found = [_single(s, _APART) if max(s, default=0.0) >= _SAME_SOUND else None for s in scores]
    return [
        n if n is None or scores[i][n] >= max(row[n] for row in scores) else None
        for i, n in enumerate(found)
    ]


def listed(text: str, count: int) -> list[str]:
    """The ``count`` alternatives in the order that the question names them, or none."""

    if count < 2:
        return []
    main = main_question(text)
    for sentence in (main, *_SENTENCE.split(text)):
        joins = list(_JOIN.finditer(sentence))
        if joins:
            before = _JOIN.sub("،", sentence[: joins[-1].start()])
            parts = [*_COMMA.split(before), _COMMA.split(sentence[joins[-1].end() :])[0]]
            parts = [p for p in parts if _words(p)]
            return parts[-count:] if len(parts) >= count else []
        if count == 2 and (m := _TWO.search(sentence)):
            return [g for g in m.groups() if g]
    return []


def recognised(own: str, name: str, others: Sequence[str]) -> bool:
    """Whether the employee's ``own`` name for an alternative can be told to be its English
    ``name``, and not one of the ``others``. "الصقر" says nothing about "Falcon"."""

    names = [name, *others]
    return place(own, names) == 0 or _heard([_words(own)], names) == [0]


def same_name(arabic: str, own: str, others: Sequence[str]) -> bool:
    """Whether a name translated back into Arabic still holds a word that tells ``own`` from the
    ``others`` the employee wrote."""

    telling = _telling([_words(own), *map(_words, others)])[0]
    held = _words(arabic)
    return not telling or any(same_word(t, w) for t in telling for w in held)


@dataclass(frozen=True)
class Figure:
    """One amount: its name in the English reading and as the employee wrote it, and the
    alternative that the English reading gives it to."""

    id: str
    amount: tuple[object, ...]
    english: str
    own: str
    home: int | None
    foreign: bool = False  # the English name is that of something else than what is asked


def disagree(
    figures: Sequence[Figure], names: Sequence[str], question: str, typed: str, *, costs: bool
) -> list[str]:
    """The figures whose alternative the two readings do not agree on. ``names``: the
    alternatives; ``costs``: they are only named by the figures themselves."""

    if len(names) < 2:
        return []
    here, there = listed(question, len(names)), listed(typed, len(names))
    seats = [place(n, here) for n in names] if here else []
    telling = _telling([_words(f.own) for f in figures])

    heard = dict(zip((f.id for f in figures), _heard(telling, names), strict=True))

    def own_place(f: Figure) -> int | None:
        """The alternative that the employee's words give a figure to."""

        found = place(f.own, names)
        if found is None:
            found = heard[f.id]
        if found is None and there:
            seat = place(f.own, there)
            found = seats.index(seat) if seat is not None and seat in seats else None
        return found

    given = {f.id: own_place(f) for f in figures}
    apart, open_ = [], []
    for f in figures:
        mine = given[f.id]
        if mine is None:
            if f.home is not None and not (costs and f.own):
                open_.append(f)
        elif mine != f.home and (f.home is not None or f.foreign):
            apart.append(f)
    # The last figure left belongs to the last alternative left.
    settled = {f.home for f in figures if f not in open_ and f not in apart}
    left = set(range(len(names))) - settled
    if not (settled - {None} and {f.home for f in open_} == left and len(left) == 1
            and all(f.own for f in open_)):  # fmt: skip
        apart += open_
    # Two equal amounts that changed places are still what each alternative costs.
    read = Counter((f.home, f.amount) for f in apart)
    wrote = Counter((given[f.id], f.amount) for f in apart)
    return [] if read == wrote else [f.id for f in apart]


__all__ = ["Figure", "disagree", "listed", "place", "recognised", "same_name"]
