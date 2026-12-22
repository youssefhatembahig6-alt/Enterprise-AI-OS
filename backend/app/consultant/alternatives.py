"""Which of the costs an employee gives name alternatives to choose between.

A question that asks which plan to choose does not turn its figures into plans: "walls" and
"roof" can both be costs of the same one. So the name of a cost becomes an option only when the
employee's own words show that it competes with another, and a name that nothing is known about
stays a cost, whatever it is. What shows it:

* the words join the names as alternatives ("Delta or Orion", "our options are ...", "which of
  these");
* each name says it is one of the things to choose: an option or a plan, what the question asks
  for ("which roof": "steel roof", "tile roof"), or an offer when a supplier is chosen;
* the names are versions of the one thing asked about ("full plan" and "phased plan")."""

from __future__ import annotations

import re
from collections.abc import Callable

from app.consultant import amounts
from app.consultant.intent import main_question
from app.consultant.words import ARABIC, bare, cue, plain

# Two versions of one thing: "Full plan" and "Phased plan".
VERSION = cue(
    r"full|phased|staged|gradual|partial|complete|reduced|limited|"
    r"small(?:er)?|medium|large[r]?|basic|standard|premium|minimal|lite|pilot",
    "كامل", "كامله", "مرحلي", "مرحليه", "تدريجي", "تدريجيه", "جزئي", "جزئيه", "صغير", "كبير",
    "صغيره", "كبيره",
)  # fmt: skip
# Which figure for one thing it is: "original" and "current", "low" and "high" estimates of a
# cost are not two costs, and not two things to choose between.
_BOUND = (
    r"low(?:er|est)?|high(?:er|est)?|best|worst|case|likely|optimistic|pessimistic|maximum|max|"
    r"estimates?|estimation|figures?|"
    r"(?:first|second|third|initial)(?= (?:\w+ )*(?:estimates?|figures?|quotes?|quotations?)\b)"
)
_BOUND_AR = ("ادني", "اعلي", "اقصي", "تقدير", "تقديري", "تقديريه", "رقم", "حاله", "اسوا", "افضل")
BOUND = cue(_BOUND, *_BOUND_AR)
ESTIMATE = cue(
    r"original|current|planned|actual|previous|prior|earlier|revised|updated|latest|corrected|"
    rf"correction|final|{_BOUND}",
    "اصلي", "اصليه", "حالي", "حاليه", "مخطط", "مخططه", "فعلي", "فعليه", "سابق", "سابقه", "معدل",
    "معدله", "محدث", "محدثه", "نهائي", "نهائيه", *_BOUND_AR,
)  # fmt: skip
# One side of what a cost may be, or a figure that no longer holds: never the cost by itself.
ONE_SIDED = cue(
    r"low(?:er|est)?|high(?:er|est)?|best|worst|optimistic|pessimistic|maximum|max|previous|prior|"
    r"earlier|initial",
    "ادني", "اعلي", "اقصي", "سابق", "سابقه", "اسوا", "افضل",
)  # fmt: skip
_ENTIRE = cue(r"full|complete", "كامل", "كامله")
_NOUNS = {
    # Taking one leaves the others, whatever they are called.
    "option": r"options?|alternatives?|scenarios?|choices?|خيار(?:ات)?|بديل|بدائل|سيناريو",
    "plan": r"plans?|versions?|approach(?:es)?|خطه|خطط|نسخه",
    "place": r"sites?|locations?|موقع|مواقع",
    "offer": r"offers?|quotes?|quotations?|bids?|tenders?|proposals?|عرض|عروض|عطاء|مقترح",
}
_GIVER = re.compile(
    r"suppliers?|vendors?|providers?|contractors?|bidders?|compan(?:y|ies)|firms?|agenc(?:y|ies)|"
    r"partners?|sellers?|manufacturers?|dealers?|مورد|موردين|مقاول|شركه|مزود|شريك|بائع"
)
_PRICE_WORD = cue(
    r"the|our|total|overall|estimated|expected|costs?|prices?|amounts?|expenses?|of|is|at|"
    r"an?(?= \w\w)",
    "تكلفه", "سعر", "اجمالي", "اجماليه", "قيمه",
)  # fmt: skip
_MARK = re.compile(r"[a-z\u0621-\u064a]|\d{1,2}|one|two|three|i{2,3}|iv")  # "Plan A", "Offer 2"
_FROM = frozenset({"from", "by", "with", "without", "من", "بدون"})
_LINKS = _FROM | {"for", "in", "on", "to", "and", "or"}
_BUYS = cue(r"buy|purchase|order|acquire", "نشتري", "شراء")
_GIVEN = cue(r"offers?|bids?|tenders?", "عرض", "عطاء")


def _split(label: str) -> tuple[str, list[str]]:
    """(what a name says the thing is, what tells it apart): "steel roof" is a roof, "roof
    steel" is steel, "quote for walls" is neither of two quotes for one thing."""

    words = _PRICE_WORD.sub(" ", plain(label)).split()
    if len(words) < 2:
        return "", []
    if ARABIC.search(words[0]) or _MARK.fullmatch(words[1]) or words[1] in _FROM:
        return bare(words[0]), words[1:]
    return ("", []) if _LINKS & set(words) else (words[-1], words[:-1])


_ASKED = re.compile(
    r"\bwhich (?:one )?(?:of (?:these|those|them|the)(?: following| two| three| four)? )?"
    r"(?P<np>[^?؟,:;]*?)(?= (?:should|shall|do|does|did|is|are|would|will|can|could|must|for|of|"
    r"in|to|suits?|fits?|makes?|gives?)\b|[?؟,:;]|$)"
    r"|(?<!\w)(?:اي|ايه) (?:من (?:هذه |هذين |هؤلاء )?)?(?P<ar>\w+)"
)
_POINTS = re.compile(
    r"\bwhich (?:one )?of (?:these|those|them|the (?:following|two|three|four))"
    r"(?= (?:should|shall|do|does|is|are|would|will|can|could|must)\b|\s*[?؟,:]|$)"
    r"|\bbetween (?:these|them|the (?:two|following))(?=\s*(?:[?؟.,:]|$))"
    r"|(?<!\w)(?:ايهما|ايهم|ايها|اي (?:منهما|منها|منهم)|اي مما يلي|اي من (?:التالي|الاتي))(?!\w)"
)
_LISTS = re.compile(
    r"\b(?:options|alternatives|choices|candidates|finalists|bidders)(?: (?:are|include))?\s*:?\s+"
    r"(?:either |the |an? )?$|(?<!\w)(?:ال)?(?:خيارات|بدائل)(?: (?:هي|هما))?\s*:?\s+$"
)
_GLUE = r"(?:(?:the|an?|for|at|with|by|to|in|on|take|choose|buy|either|¤)\s+)*"
_OR = re.compile(rf"[\s,;:()¤]*\s(?:or|vs\.?|versus|او|ام)\s+{_GLUE}")
_THEN = re.compile(rf"[\s:()¤]*[,،]\s*{_GLUE}")
_AND = re.compile(rf"[\s:()¤]*\s(?:and\s+|و\s*){_GLUE}")


def asked_for(question: str) -> str:
    """What a "which ..." question asks to choose ("Aswan depot plan"), or nothing."""

    m = _ASKED.search(plain(main_question(question)))
    found = (m["np"] or m["ar"] or "") if m else ""
    return "" if found in ("one", "ones") else found.strip()


def _joined(question: str, labels: list[str]) -> list[str]:
    """The names that the text joins as alternatives: "Delta or Orion", "between Delta and
    Orion", "our options are Delta and Orion"."""

    text = plain(amounts.MONEY.sub(" ¤ ", amounts.one_form(question)))
    spots: list[tuple[int, int, str]] = []
    for label in sorted(labels, key=len, reverse=True):
        for m in re.finditer(rf"(?<!\w){re.escape(plain(label))}(?!\w)", text):
            if not any(a < m.end() and m.start() < b for a, b, _ in spots):
                spots.append((m.start(), m.end(), label))
    spots.sort()
    run: list[str] = []
    competes = listed = False
    for n, (start, end, label) in enumerate(spots):
        if not run:
            before = text[:start]
            listed = bool(_LISTS.search(before) or re.search(r"\b(?:between|either)\s+$", before))
        run.append(label)
        gap = text[end : spots[n + 1][0]] if n + 1 < len(spots) else "."
        either = bool(_OR.fullmatch(gap)) or (listed and bool(_AND.fullmatch(gap)))
        competes = competes or either
        if either or _THEN.fullmatch(gap):
            continue
        if competes and len(set(run)) >= 2:
            return list(dict.fromkeys(run))
        run, competes = [], False
    return []


def reads_as_plan(label: str) -> bool:
    """Whether a name says by itself that it is one plan among others."""

    head, own = _split(label)
    known = re.fullmatch(rf"{_NOUNS['option']}|{_NOUNS['plan']}|{_NOUNS['offer']}", head)
    return bool((known and not amounts.PART.search(" ".join(own))) or VERSION.fullmatch(
        _PRICE_WORD.sub(" ", plain(label)).strip()))  # fmt: skip


def revisions(labels: list[str], *, listed: bool = False) -> bool:
    """Whether some of the names differ only in which figure for one thing they are ("original
    plan" and "current plan"). ``listed``: they were given as options, so only "low" and "high"
    or "best case" and "worst case" are still two figures for one."""

    def thing(label: str) -> str:
        low = _PRICE_WORD.sub(" ", plain(label))
        low = BOUND.sub(" ", low) if listed else _ENTIRE.sub(" ", ESTIMATE.sub(" ", low))
        return " ".join(sorted(low.split()))

    return len({thing(label) for label in labels}) < len(labels)


def _kind(label: str, asked: str, choice: bool, buys: bool) -> str | None:
    """Which kind of alternative a name says it is, in this question."""

    head, own = _split(label)
    if not head:
        return None
    kind = next((k for k, nouns in _NOUNS.items() if re.fullmatch(nouns, head)), None)
    marked = bool(_MARK.fullmatch(own[0])) and len(own) == 1
    noun = bare(asked.split()[-1]) if asked else ""
    if kind == "option":
        return kind
    if kind is not None and amounts.PART.search(" ".join(own)):
        return None  # "construction plan" and "marketing plan" are parts of one plan
    if kind == "plan":
        return "option" if choice or marked else None
    if kind == "place":
        return kind if choice else None
    if kind == "offer":
        chosen = choice and re.fullmatch(rf"{_NOUNS['offer']}|{_GIVER.pattern}", noun)
        bought = buys and (_GIVEN.search(head) or own[0] in _FROM)
        return kind if chosen or bought or marked else None
    return head if choice and noun and head[:5] == noun[:5] else None


def competing(
    question: str, operation: str, labels: list[str], covers: Callable[[str, str], bool]
) -> list[str]:
    """The names, of the costs given, that are options to choose between: at least two, or
    none. ``covers(name, whole)``: whether a name adds nothing to what ``whole`` is about."""

    labels = list({plain(label): label for label in reversed(labels)}.values())[::-1]
    main = main_question(question)
    if found := _joined(question, labels):
        return found
    choice = operation == "choice"
    asked, buys = asked_for(question), bool(_BUYS.search(plain(main)))
    kinds: dict[str, list[str]] = {}
    for label in labels:
        if kind := _kind(label, asked, choice, buys):
            kinds.setdefault(kind, []).append(label)
        low = plain(label)
        if (VERSION.search(low) or ESTIMATE.search(low)) and covers(label, main):
            thing = " ".join(ESTIMATE.sub(" ", VERSION.sub(" ", low)).split())
            kinds.setdefault(f"versions of {thing}", []).append(label)
    if choice and _POINTS.search(plain(main)):
        kinds["listed"] = [n for n in labels if not amounts.PART.search(plain(n))]
    kinds = {k: v for k, v in kinds.items() if not k.startswith("versions") or not revisions(v)}
    best = max(kinds.values(), key=len, default=[])
    return best if len(best) >= 2 else []


__all__ = [
    "ESTIMATE",
    "ONE_SIDED",
    "VERSION",
    "asked_for",
    "competing",
    "reads_as_plan",
    "revisions",
]
