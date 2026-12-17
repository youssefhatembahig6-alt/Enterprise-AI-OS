"""What model-written text in a decision brief may say.

The decision itself (status, the option preferred, which options fit the budget, every
amount, approvals and policy outcomes) comes from typed fields set by fixed rules and is
written out by ``render``. The model only adds explanation: advantages, disadvantages,
uncertainty, risks, counterarguments and next steps. These checks are a second line behind
that structure, not the main defence:

- no figures of any kind (digits in any script, currency names or symbols, scale words),
  so a correct number can never be attributed to the wrong option or given the wrong sign;
- no decision-critical conclusions (budget fit, affordability, cost comparisons, approval,
  profitability, compliance or permission, completion, feasibility, or telling the reader
  which option to choose), because those are stated only from the typed decision;
- a statement about one option never names another option;
- a direction of change (rose, fell) on a measure the brief calculated must match the
  calculation's sign;
- a translation keeps every decision-critical concept and direction of its English text
  and adds none.

The concept lists cover English, Modern Standard Arabic and Egyptian Arabic forms.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from decimal import Decimal

# Any digit in any script (Arabic-Indic and Persian digits included), currency and scale.
_FIGURE = re.compile(
    r"\d|[$€£¥%٪]|\b(?:USD|EUR|GBP|EGP|SAR|AED|KWD|QAR|dollars?|euros?|pounds?|riyals?|"
    r"dirhams?|thousand|million|billion|percent|per cent|bn|mn)\b|"
    # Arabic amounts as whole words (with و/ب/ل and ال prefixes), so that الفرع ("the
    # branch") is not read as الف ("thousand").
    r"(?<!\w)[وبل]?(?:ال)?(?:دولار\w*|يورو|جنيه\w*|ريال\w*|درهم\w*|ألف|آلاف|الف|مليون|"
    r"ملايين|مليار\w*)(?!\w)|بالمئة|بالمائة|في المئة",
    re.I,
)

CONCEPTS: dict[str, re.Pattern[str]] = {
    "budget_fit": re.compile(
        r"\b(?:afford\w*|budget\w*|within (?:the )?(?:limit|means)|over-?spend\w*|"
        r"under-?spend\w*|exceed\w*|overrun\w*|headroom|shortfall)\b|"
        r"ميزاني|موازن|يتجاوز|تتجاوز|تجاوز|يفوق|تفوق|في حدود|ضمن حدود|مقدور|نقدر ن",
        re.I,
    ),
    "cost_comparison": re.compile(
        r"\b(?:cheaper|cheapest|less expensive|more expensive|most expensive|costs? (?:less|more)|"
        r"lower[- ]cost|higher[- ]cost|cost[- ]effective\w*|sav(?:e|es|ed|ing|ings)|"
        r"overages?|expens\w+|(?:avoid|reduc|cut|lower)\w*\s+(?:\w+\s+){0,3}(?:costs?|spend\w*)|"
        r"costs?\b[^.;]{0,40}\b(?:higher|lower|more|less|greater|smaller)\b|"
        r"(?:higher|lower|more|less|greater|smaller)\b[^.;]{0,25}\bcosts?)\b|"
        r"أرخص|ارخص|أغلى|اغلى|أقل تكلفة|أعلى تكلفة|أكثر تكلفة|وفورات|يوفر مبلغ|توفير مبلغ|"
        r"تكلف\S*\s+(?:\S+\s+){0,3}(?:أقل|أكثر|أعلى)",
        re.I,
    ),
    "approval": re.compile(
        r"\b(?:approv\w*|authori[sz]\w*|sign(?:ed)?[- ]off|sanction\w*|endorse\w*)\b|"
        r"موافق|معتمد|إقرار|أقر",
        re.I,
    ),
    "profitability": re.compile(
        r"\b(?:profit\w*|margins?|lucrative|roi|return on|break[- ]?even|loss-?making)\b|"
        r"ربح|مربح|أرباح|هامش|عائد|خسار",
        re.I,
    ),
    "compliance": re.compile(
        r"\b(?:compl(?:y|ies|ied|iant|iance)|permit\w*|allowed|prohibit\w*|forbidden|"
        r"violat\w*|breach\w*|lawful|unlawful|legal|illegal)\b|"
        r"مسموح|يسمح|تسمح|ممنوع|محظور|مخالف|امتثال|قانوني|مخالفة",
        re.I,
    ),
    "completion": re.compile(
        r"\b(?:completed?|finished|achieved|accomplished|delivered|on track)\b|"
        r"مكتمل|اكتمل|أنجز|انجز|تم تنفيذ",
        re.I,
    ),
    "feasibility": re.compile(
        r"\b(?:feasib\w*|infeasib\w*|viab\w*|realistic|achievable)\b|"
        r"ممكن التنفيذ|قابل للتنفيذ|غير ممكن|مستحيل",
        re.I,
    ),
    "directive": re.compile(
        r"\b(?:recommend\w*|advis\w*|should (?:choose|select|go|proceed|pick|adopt|open|"
        r"continue|postpone|start|stop|wait|delay|invest)|choose|select|go (?:with|for|ahead)|"
        r"opt (?:for)?|best (?:option|choice|course)|preferred|prefer\w*|the right (?:option|"
        r"choice|decision))\b|"
        r"نوصي|أوصي|ننصح|أنصح|ينصح|اختر|اختاروا|الخيار الأفضل|الأفضل|الافضل|يفضل|نفضل|"
        r"المفروض",
        re.I,
    ),
}

_UP = re.compile(
    r"\b(?:ris(?:e|es|ing)|rose|increas\w*|grow(?:s|th|ing)?|grew)\b|"
    r"ارتفع|ارتفاع|زاد|زيادة|ازداد|نما|نمو",
    re.I,
)
_DOWN = re.compile(
    r"\b(?:fall(?:s|ing)?|fell|decreas\w*|declin\w*|drop(?:s|ped|ping)?|shrank|shrink\w*)\b|"
    r"انخفض|انخفاض|تراجع|هبط|انكمش",
    re.I,
)
_WORD = re.compile(r"[A-Za-z]{4,}")


def figures(text: str) -> list[str]:
    return [m.group(0) for m in _FIGURE.finditer(text)]


def concepts(text: str) -> set[str]:
    return {name for name, pattern in CONCEPTS.items() if pattern.search(text)}


def direction(text: str) -> str | None:
    up, down = bool(_UP.search(text)), bool(_DOWN.search(text))
    if up and not down:
        return "up"
    if down and not up:
        return "down"
    return None if not (up or down) else "mixed"


def _names_in(text: str, names: Iterable[str]) -> set[str]:
    low = text.lower()
    return {n for n in names if n and n.lower() in low}


def model_text_problems(
    text: str,
    *,
    option: str | None,
    options: Iterable[str],
    measures: dict[str, Decimal] | None = None,
) -> list[str]:
    """Why a model-written sentence cannot be published (empty when it can)."""

    problems: list[str] = []
    if bad := figures(text):
        problems.append(
            f"no figures, currencies or percentages ({', '.join(bad[:3])}); the brief shows "
            "every amount from its calculations"
        )
    if found := concepts(text):
        problems.append(
            "no statements about "
            + ", ".join(sorted(found))
            + "; budget fit, costs, approvals, profitability, compliance and the choice "
            "itself are stated by the rules"
        )
    if option is not None:
        others = _names_in(text, [n for n in options if n.lower() != option.lower()])
        if others:
            problems.append(f"a point about {option} must not describe {sorted(others)[0]}")
    for measure, change in (measures or {}).items():
        words = {w.lower()[:5] for w in _WORD.findall(measure)}
        said = {w.lower()[:5] for w in _WORD.findall(text)}
        if words and words <= said:
            way = direction(text)
            actual = "up" if change > 0 else "down" if change < 0 else None
            if way in ("up", "down") and actual is not None and way != actual:
                problems.append(f"{measure} went {actual}, not {way}")
    return problems


def translation_problems(english: str, arabic: str) -> list[str]:
    """A translation must keep the decision-critical concepts and direction of change of
    its English text and add none (numbers and negation are checked by the translator)."""

    problems: list[str] = []
    added = concepts(arabic) - concepts(english)
    lost = concepts(english) - concepts(arabic)
    if added:
        problems.append("translation_added_" + sorted(added)[0])
    if lost:
        problems.append("translation_lost_" + sorted(lost)[0])
    if direction(english) != direction(arabic):
        problems.append("translation_changed_direction")
    if len(figures(arabic)) > len(figures(english)):
        problems.append("translation_added_figure")
    return problems


__all__ = [
    "CONCEPTS",
    "concepts",
    "direction",
    "figures",
    "model_text_problems",
    "translation_problems",
]
