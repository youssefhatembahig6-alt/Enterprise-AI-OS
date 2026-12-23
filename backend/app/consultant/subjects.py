"""Whose cost a figure is, settled before anything is worked out from it.

"Cairo depot" and "Aswan depot" hold the same noun and are two depots. What tells them apart is
the word that says which one is meant, so that word decides, and the noun they share does not:

* ``asked``: nothing shows that the figure is about anything but what the question asks;
* ``other``: it names another one of the same kind, so it says nothing about this one;
* ``unclear``: it may be the one asked about under another name (a near spelling, a description,
  a name in the other script) or a figure for several at once;
* ``unknown``: it names a thing of another kind, or only a name, and nothing says what it has to
  do with the question.

Only ``asked`` figures are used. The others stay visible, and what the last two are for is
asked."""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from difflib import SequenceMatcher
from typing import Literal

from app.consultant import amounts
from app.consultant.alternatives import CONTAINER, ESTIMATE, VERSION, asked_for
from app.consultant.words import ARABIC, bare, cue, plain, plain_noun, same_word

About = Literal["asked", "other", "unclear", "unknown"]

_TERM = re.compile(r"[^\W_]+(?:[-'\u2019][^\W_]+)*|[^\w\s]")
# Words that say nothing about which one is meant.
_NOTHING = cue(
    r"new|proposed|future|requested|main|own|company(?:'s)?|quoted|approved|turnkey|cost|price",
    "جديد", "جديده", "مقترح", "مقترحه", "مطلوب", "مطلوبه", "شركه", "رئيسي",
)  # fmt: skip
_TIME = re.compile(r"(?:19|20)\d\d|q[1-4]|h[12]|years?|months?|quarters?|today|now|total")
_STOPS = frozenset(
    "the a an our your their its this that these those we i you they it he she to of for in on at "  # noqa: SIM905
    "by with from near and or but as is are was were be will would should could can may might must "
    "shall do does did have has had which what who if than then both either all each every not no "
    "about into over up out only also ذي تي هل ان ام او و ثم التي الذي هذا هذه قبل بعد بدون مع "
    "عن الي علي من في قرب عند اي ايهما ايهم ايها ما ماذا كم كيف لماذا متي اين".split()
)
_AT = frozenset("in at near for with of from في قرب عند من".split())  # noqa: SIM905
_PLACE = frozenset("in at near في قرب عند".split())  # noqa: SIM905
_BUILDING = cue(
    r"depots?|warehouses?|stores?|shops?|branch(?:es)?|offices?|plants?|factor(?:y|ies)|clinics?|"
    r"hospitals?|schools?|hotels?|restaurants?|laborator(?:y|ies)|showrooms?",
    "مستودع", "مخزن", "متجر", "محل", "فرع", "مكتب", "مصنع", "عياده", "مستشفي", "مدرسه", "فندق",
    "مطعم", "مختبر", "معرض",
)  # fmt: skip
# An ordinary description ("refrigerated", "temporary"), which the same thing can have.
_DESCRIBES = re.compile(
    r"\w+(?:ed|ing|al|ic|ary|able|ible|ive|ous|ular|ern|less|est)|first|second|third|other|another|"
    # Who gives a figure does not say what it is for.
    r"contractor|vendor|supplier|builder|architect|engineer|consultant|surveyor|bank|agent|broker|"
    r"landlord|owner|manager|finance|procurement|headquarters|"
    r"old|existing|former|م\w{3,5}|\w{3,}يه?"
)
# Things that are named: each of these is one place, client or undertaking of its own.
_THING = cue(
    r"depots?|warehouses?|stores?|shops?|branch(?:es)?|offices?|sites?|plants?|factor(?:y|ies)|"
    r"clinics?|hospitals?|schools?|hotels?|restaurants?|lab(?:oratorie)?s?|laboratory|hubs?|"
    r"facilit(?:y|ies)|studios?|workshops?|projects?|initiatives?|programmes?|programs?|"
    r"campaigns?|contracts?|accounts?|subsidiar(?:y|ies)|divisions?|regions?|expansions?|"
    r"acquisitions?",
    "مستودع", "مخزن", "متجر", "محل", "فرع", "مكتب", "موقع", "مصنع", "عياده", "مستشفي", "مدرسه",
    "فندق", "مطعم", "مختبر", "مركز", "منشاه", "مشروع", "مبادره", "برنامج", "حمله", "عقد", "حساب",
    "توسع", "استحواذ",
)  # fmt: skip
# Common nouns for what is bought or built. A name on its own that is none of these may be that
# of another place or client, so what it is for is asked, never assumed.
_ORDINARY = cue(
    r"\w+(?:s|ing|ion|ment|ware|ure|age|work|ity|ance)|roof|floor|steel|concrete|cement|timber|"
    r"wood|glass|paint|fence|gate|yard|crane|van|truck|lorry|fleet|generator|server|network|"
    r"internet|stock|water|gas|fuel|solar|heat|air|lift|elevator|kitchen|laboratory|"
    + amounts.PART_WORDS,
    r"\w+ات", "جدران", "سقف", "اسقف", "ارضيه", "حوائط", "اساس", "سباكه", "كهرباء", "ارفف", "رفوف",
    "ابواب", "نوافذ", "شبابيك", "دهان", "حديد", "خرسانه", "اسمنت", "خشب", "زجاج", "سور", "بوابه",
    "طرق", "مياه", "غاز", "وقود", "طاقه", "تكييف", "تبريد", "تدفئه", "اناره", "رافعه", "رافعات",
    "شاحنات", "مركبات", "اسطول", "مولد", "خادم", "شبكه", "مخزون", "امن", "حراسه", "نظافه",
    *amounts.PART_WORDS_AR,
)  # fmt: skip
# "New Cairo" and "Old Cairo" are two places; "new depot" and "New Depot" are not a place.
_QUALIFIES = cue(r"new|old|great(?:er)?|upper|lower|north|south|east|west|central|saint|port|el|al")
# Another one of the same kind, whatever its name.
_ANOTHER = cue(
    r"old|existing|former|second|third|other|another|similar|last|competitor|neighbou?ring",
    "قديم", "قديمه", "قائم", "قائمه", "ثاني", "ثانيه", "اخر", "اخري", "مشابه", "مشابهه", "مماثل",
    "مماثله", "مجاور", "مجاوره",
)  # fmt: skip
_ONE = frozenset(("one", "ones", "ذي", "تي"))  # "الذي", "التي"
_ALIKE = 0.8  # how close two spellings are when one may be a slip for the other


@dataclass(frozen=True)
class _Word:
    raw: str
    low: str
    named: bool = False  # written as a name: a capital letter, a number or a single letter
    proper: bool = False  # part of a longer name: "New" in "New Cairo"

    @property
    def word(self) -> bool:
        return self.raw[:1].isalnum()


def _common(low: str) -> bool:
    """Whether a word is an ordinary one, also when a title gives it a capital letter."""

    patterns = (_THING, _ORDINARY, CONTAINER, _NOTHING, ESTIMATE, amounts.COST_WORD)
    return low not in _STOPS and any(p.fullmatch(low) for p in patterns)


def _read(text: str) -> list[_Word]:
    out = []
    for m in _TERM.finditer(text):
        raw = m.group(0)
        low = re.sub(r"'s?$", "", plain(raw))
        out.append(_Word(raw, bare(low), raw[:1].isupper() or raw.isdigit()))
    return [
        replace(w, proper=True)
        if w.named and after.named and _QUALIFIES.fullmatch(w.low) and not _common(after.low)
        else w
        for w, after in zip(out, [*out[1:], _Word("", "")], strict=True)
    ]


def _held(name: str, names: Iterable[str]) -> bool:
    """Whether ``names`` holds a name, in this or another form of the same word ("مكتبا" and
    "المكتب"). "Northgate" and "Northfield" are two names, however they begin."""

    return any(name == n or _forms(name) & _forms(n) for n in names)


def _forms(name: str) -> set[str]:
    if not ARABIC.search(name):
        return {name}
    whole = plain_noun(name)
    whole = whole[:-1] if whole.endswith("\u0627") and len(whole) > 3 else whole
    # A first letter that can be a preposition or a part of the word ("وحدة").
    return {whole, whole[1:]} if whole[:1] in "وفبلك" and len(whole) > 3 else {whole}


def _generic(word: _Word) -> bool:
    if word.proper:
        return False
    patterns = (_NOTHING, VERSION, ESTIMATE, amounts.COST_WORD, amounts.PART, _TIME)
    return word.low in _STOPS or any(p.fullmatch(word.low) for p in patterns)


@dataclass
class _Which:
    """The words that say which one a noun is about."""

    before: list[_Word] = field(default_factory=list)  # "Cairo depot", "مستودع القاهرة"
    after: list[_Word] = field(default_factory=list)  # "Project Heron", "Branch 12"
    at: list[_Word] = field(default_factory=list)  # "depot in Cairo", "depot (Cairo)"
    several: bool = False  # "Cairo and Aswan depots"
    owned: bool = False  # "مستودع القاهرة", never "a refrigerated depot"

    def words(self, *, after: bool = True) -> list[_Word]:
        marks = [w for w in self.after if w.raw.isdigit() or len(w.raw) == 1]
        names = [*self.before, *(w for w in self.after if after and w not in marks), *self.at]
        return [*marks, *(w for w in names if not _generic(w))]


def _which_arabic(words: list[_Word], i: int) -> _Which:
    """In Arabic the noun comes first. "مستودع القاهرة" names one; "المستودع المبرد" describes
    it, unless a word like "في" follows."""

    out, near = _Which(), False
    names = not re.match(r"[وفبلك]{0,2}ال|لل", plain(words[i].raw))
    for w in words[i + 1 :]:
        if w.raw in ("(", "-", "\u2013") or w.low in _PLACE:
            near = True
        elif not w.word or w.low in _STOPS:
            break
        elif w.raw.startswith("و") and len(w.raw) > 3 and (out.before or out.at):
            out.several = True
            (out.at if near else out.before).append(replace(w, low=bare(plain(w.raw[1:]))))
        else:
            near = near or w.raw.startswith("ب")
            (out.at if near else out.before).append(replace(w, named=names or near))
            # "كشك المنصورة": a definite word after an indefinite noun owns or places it.
            out.owned = out.owned or (names and plain(w.raw).startswith("ال"))
    return out


def _which(words: list[_Word], i: int) -> _Which:
    if ARABIC.search(words[i].raw):
        return _which_arabic(words, i)
    out = _Which()
    j = i - 1
    while j >= 0:
        w = words[j]
        if out.before and j and (w.low == "and" or w.raw in "&/,") and words[j - 1].named:
            out.several = True
        elif w.low == "of" and out.before and out.before[-1].named and j and words[j - 1].named:
            pass  # "Port of Spain depot"
        elif not w.word or w.low in _STOPS:
            break
        else:
            out.before.append(w)
        j -= 1
    j = i + 1
    while j < len(words) and words[j].word and (words[j].named or len(words[j].raw) == 1):
        out.after.append(replace(words[j], named=True))
        j += 1
    if j < len(words) and (words[j].low in _AT or words[j].raw in "([,-\u2013"):
        place = words[j].low in _PLACE
        for w in words[j + 1 :]:
            if w.low in ("the", "a", "an", "our") or (w.low == "of" and out.at):
                continue
            if not w.word or w.low in _STOPS or not (w.named or place):
                break
            out.at.append(w)
    return out


def _arabic_verb(words: list[_Word], i: int) -> bool:
    """ "نفتح" (we open) in "هل نفتح المكتب": what follows a verb is not the name of one."""

    low = words[i].low
    after = i == 0 or words[i - 1].low in _STOPS or not words[i - 1].word
    return bool(after and re.fullmatch(r"س?[نيت]\w{3,}", low))


def identifiers(text: str) -> set[str]:
    """The words of ``text`` that only say which one it is about ("Aswan" in "open the Aswan
    depot")."""

    words = _read(text)
    return {
        w.low
        for i, noun in enumerate(words)
        if noun.word and not noun.named and noun.low not in _STOPS and not _arabic_verb(words, i)
        for w in _which(words, i).words()
        if w.named
    }


def named(label: str, whole: str) -> bool:
    """Whether what ``label`` names is what ``whole`` is about, however it is described:
    "contractor's depot cost" and "the refrigerated depot", but not "depot walls"."""

    words, held = _read(label), _read(whole)
    for i, noun in enumerate(words):
        which = _which(words, i)
        if _nouns(noun, held) and not _rest(words, i, which, held):
            return True
    return False


def _nouns(word: _Word, held: list[_Word]) -> list[int]:
    """Where the question holds the noun ``word``."""

    if not word.word or word.low in _STOPS or word.raw.isdigit() or len(word.low) < 2:
        return []
    return [j for j, h in enumerate(held) if h.word and same_word(word.low, h.low)]


def _slip(a: _Word, b: _Word) -> bool:
    close = SequenceMatcher(None, a.low, b.low).ratio() >= _ALIKE
    return close and min(len(a.low), len(b.low)) > 3 and not a.raw.isdigit()


def _rest(words: list[_Word], i: int, which: _Which, asked: Iterable[_Word] = ()) -> list[str]:
    """What a name says besides its noun, which one it is and what is ``asked``: "walls"."""

    known = {id(w) for w in (*which.before, *which.at)} | {w.raw for w in which.after}
    lows = [w.low for w in (*which.before, *which.at, *asked)]
    return [
        w.low
        for j, w in enumerate(words)
        if j != i
        and w.word
        and w.raw not in known
        and not _held(w.low, lows)
        and w.low not in _STOPS
        and not any(p.fullmatch(w.low) for p in (_NOTHING, ESTIMATE, amounts.COST_WORD))
    ]


def _beside(label: str, noun: _Word, rest: list[str], held: list[_Word], labels: list[str]) -> bool:
    """Whether another cost names the one asked about in the same words ("Aswan depot" beside
    "Cairo depot"): then the word that differs says which one each of them is."""

    for other in labels:
        if other == label:
            continue
        words = _read(other)
        for i in _nouns(noun, words):
            which = _which(words, i)
            mine = {w.low for w in which.words()}
            own = mine and all(_held(m, [h.low for h in held]) for m in mine)
            if own and _rest(words, i, which, held) == rest:
                return True
    return False


def _pronoun(words: list[_Word], held: list[_Word]) -> list[_Word]:
    """ "The one in Cairo" is another one of what the question names."""

    named = [w for i, w in enumerate(held) if w.word and _which(held, i).words() and _common(w.low)]
    if not named:
        return words
    after = [*words[1:], _Word("", "")]
    return [
        named[0] if w.low in _ONE and not _common(n.low) else w
        for w, n in zip(words, after, strict=True)
    ]


def _described(word: _Word, noun: _Word, which: _Which) -> bool:
    """Whether a word next to a noun may only describe it: "refrigerated", "مبرد"."""

    if which.owned:
        return bool(_ORDINARY.fullmatch(word.low))
    if ARABIC.search(word.raw):
        # After "في" comes a place, and an adjective takes the ending of its noun.
        agrees = word.low.endswith("\u0647") or not noun.low.endswith("\u0647")
        return agrees and word not in which.at and bool(_DESCRIBES.fullmatch(word.low))
    return bool(_DESCRIBES.fullmatch(word.low))


def about(label: str, asked: str, labels: Iterable[str] = (), text: str = "") -> About:
    """Whether the cost called ``label`` is about what ``asked`` (the question or one of its
    options) names. ``labels``: the names of the other costs given; ``text``: all that the
    employee wrote."""

    held, others = _read(asked), list(labels)
    mine = _pronoun(_read(label), held)
    known = {w.low for w in held}
    chosen = asked_for(asked).split()  # "which plan": each plan has a name of its own
    choosing = {bare(chosen[0] if ARABIC.search(chosen[0]) else chosen[-1])} if chosen else set()
    shared = doubt = False
    for i, noun in enumerate(mine):
        spots = _nouns(noun, held)
        if not spots or any(same_word(noun.low, c) for c in choosing):
            shared = shared or bool(spots)
            continue
        shared = True
        there = [_which(held, j) for j in spots]
        theirs = [w for t in there for w in t.words()]
        which = _which(mine, i)
        own = which.words(after=any(t.after for t in there))
        extra = [w for w in own if not _held(w.low, known)]
        if any(_ANOTHER.fullmatch(w.low) and not w.proper for w in extra):
            return "unclear"
        if not extra:
            if own:
                return "asked"
            continue
        if not theirs:
            # "The Cairo depot", when the question is about opening a new one.
            if any(re.search(rf"\b(?:the|our|their|its) {re.escape(w.raw)}\b", text, re.I)
                   for w in extra if w.named):  # fmt: skip
                return "other"
            # "Cairo data centre": the next word can still tell that it is another one.
            doubt = doubt or any(
                w.named and not _common(w.low) and not _described(w, noun, which) for w in extra
            )
            continue
        if all(_held(t.low, [w.low for w in own]) for t in theirs):
            # "Aswan East depot" may be another one than the depot in Aswan.
            if which.several or any(
                w.named and w is not mine[0] and not _common(w.low) for w in extra
            ):
                return "unclear"
            continue
        if which.several or any(_slip(e, t) for e in extra for t in theirs):
            return "unclear"
        rest = _rest(mine, i, which, held)
        if _beside(label, noun, rest, held, others):
            return "other"
        # "Drainage plan" may be for the depot asked about; "Project Falcon" is not "Project Heron".
        if CONTAINER.fullmatch(noun.low) and not (noun.named and which.after):
            return "unclear"
        names = [w for w in extra if w.named and (w.proper or not _described(w, noun, which))]
        if not names or not any(t.named for t in theirs):
            return "unclear"
        # A capital inside a name that is not all capitals shows a name; at its start it does so
        # only when the name says nothing else ("Cairo depot", not "Concrete depot walls").
        inside = any(w is not mine[0] and not noun.named for w in names) or any(
            re.search(rf"\b(?:the|our|their|its) {re.escape(w.raw)}\b", text) for w in names
        )
        return "other" if inside or not rest else "unclear"
    if shared and _elsewhere(mine, held):
        return "unknown"
    if doubt:
        return "unclear"
    return "asked" if shared else _unshared(mine, asked, held, others)


def _elsewhere(mine: list[_Word], held: list[_Word]) -> bool:
    """Whether a cost is for another building in the same place: the office in Aswan, when the
    question is about the depot there."""

    kinds = [w for w in held if _BUILDING.fullmatch(plain(w.raw))]
    found = [w for w in mine if _BUILDING.fullmatch(plain(w.raw))]
    return bool(kinds and found) and not any(_nouns(w, held) for w in found)


def _unshared(mine: list[_Word], asked: str, held: list[_Word], labels: list[str]) -> About:
    """A cost whose name holds no word of the question."""

    known, ids = {w.low for w in held}, identifiers(asked)
    left = [w for w in mine if w.word and not _generic(w) and not CONTAINER.fullmatch(w.low)]
    if not left or any(_held(w.low, known) for w in left) or asked_for(asked):
        return "asked"
    mixed = bool(ARABIC.search(mine[0].raw)) != bool(ARABIC.search(asked))
    for i, w in enumerate(mine):
        if not _THING.fullmatch(plain(w.raw)):
            continue
        which = _which(mine, i)
        names = [x for x in which.words() if x.named and not _held(x.low, known)]
        rest = _rest(mine, i, which, held)
        if mixed and not rest:
            return "unclear"  # "مستودع القاهرة" or "تكلفة المستودع" beside an English question
        # "Cairo branch" is a place of its own; "Sales office fit-out" does not show one.
        if ids and any(not rest or (x is not mine[0] and not w.named) for x in names):
            return "unknown"
    # "Aswan: ..., Cairo: ...": the names are those of places, not of parts.
    alone = len(left) == sum(w.word for w in mine)
    # "Cairo: EUR 900,000" says nothing about the depot in Aswan; "Roof: ..." is a part of it.
    name = left[0]
    if not alone or any(_ORDINARY.fullmatch(w.low) for w in left):
        return "asked"
    if ids and len(left) == 1 and (name.named or ARABIC.search(name.raw)):
        return "unknown"
    for other in labels:
        own = {w.low for w in _read(other) if w.word and not _generic(w)}
        if own and all(_held(o, ids) for o in own):
            return "unknown"
    return "asked"


__all__ = ["About", "about", "identifiers", "named"]
