"""What a sales question asks for, read by rules, and whether a plan answers all of it.

The model plans an analysis and a second model call reviews it, but neither decides on its
own that an answer is complete. ``read_needs`` reads the parts a question names in so many
words: the products, tiers, regions and countries it is about, the periods, the figures
(units, orders, customers, an average, a cancellation rate, invoice amounts), and the
calculations (a share, a change in percentage points, a difference, an overlap, a total of
the whole period, a rank that depends on another rank). ``unmet`` lists what a plan leaves
out; a plan is published as the answer only when that list is empty, and otherwise the
reply says which part was answered and which part was not.

``rule_plan`` writes a plan from those parts alone. It is used when no model plan passed,
so a question the data can answer is not replaced by a different, simpler one (the company
total of the quarter), and it is checked by the same rules as a model plan.
"""

from __future__ import annotations

import calendar
import json
import re
from dataclasses import dataclass, field, replace
from datetime import date
from typing import Literal

from app.reporting import analysis as an
from app.reporting.contracts import Period
from app.reporting.router import (
    _extract_periods_and_mask,
    has_undated_days,
    has_unsupported_relative,
    natural_relative_period,
    span,
)

_NUMBERS = {
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
}
_COUNT = r"(\d{1,2}|one|two|three|four|five|six|seven|eight|nine|ten)"

_NOT_BEFORE = re.compile(
    r"\b(?:exclud\w*|except|without|not|other\s+than|apart\s+from|but\s+not|ignor\w*)\b"
    r"[^.;?!]{0,60}$",
    re.I,
)

_AR_PLACES = {
    ("region", "GULF"): ("الخليج",),
    ("region", "EUROPE"): ("أوروبا", "اوروبا"),
    ("region", "NORTH_AFRICA"): ("شمال أفريقيا", "شمال افريقيا"),
    ("country", "AE"): ("الإمارات", "الامارات"),
    ("country", "EG"): ("مصر",),
}

_UNITS = re.compile(r"\bunits?\b|\bquantit(?:y|ies)\b|الوحدات", re.I)
_ORDER_COUNT = re.compile(
    r"\b(?:how\s+many|number\s+of|count\s+of|counts?\s+of)\s+(?:\w+[\s-]+){0,3}?orders\b"
    r"|\bcount\s+(?:the\s+|all\s+)?(?:\w+[\s-]+){0,2}?orders\b"
    r"|\border[\s-]+counts?\b|\b(?:orders|invoices)\s+(?:count|counts)\b"
    r"|عدد\s+(?:ال)?طلبات|عدد\s+الطلبات",
    re.I,
)
_INVOICE_COUNT = re.compile(
    r"\b(?:how\s+many|number\s+of|count\s+of)\s+(?:\w+\s+){0,2}?invoices\b", re.I
)
_CUSTOMER_COUNT = re.compile(
    r"\b(?:how\s+many|number\s+of|count\s+of)\s+(?:\w+\s+){0,3}?customers\b"
    r"|\b(?:distinct|unique)\s+customers\b|عملائها\s+الفريدين|العملاء\s+الفريدين|عدد\s+العملاء",
    re.I,
)
_AVERAGE = re.compile(r"\baverage\s+order\s+values?\b|\baov\b|متوسط\s+قيمة\s+الطلب", re.I)
_RATE = re.compile(
    r"\bcancell?ation\s+(?:rate|percentage|ratio)s?\b"
    r"|\bcancell?ed\s+(?:orders\s+)?(?:rate|percentage|ratio)\b|\brate\s+of\s+cancell?ation",
    re.I,
)
_LARGEST_ORDER = re.compile(
    r"\b(?:single\s+)?(?:largest|biggest)\s+(?:single\s+)?orders?\b|\bmax(?:imum)?\s+order\b"
    r"|أكبر\s+طلب",
    re.I,
)
_ORDER_VALUE = re.compile(
    r"\b(?:entire|whole|full|total)\s+(?:net\s+)?value\s+of\s+(?:the\s+)?(?:matching\s+)?orders\b"
    r"|\bbasket\s+(?:value|revenue|sales)\b|\bwhole[- ]order\s+(?:value|revenue|sales)\b",
    re.I,
)
_INVOICE_AMOUNT = re.compile(
    r"\binvoice\s+(?:amounts?|totals?|values?)\b|\binvoiced\s+amounts?\b|\btotal\s+invoice",
    re.I,
)
_NET = re.compile(r"\bnet\s+sales\b|\bsales\b|\brevenue\b|صافي\s+المبيعات|المبيعات", re.I)
_POINTS = re.compile(
    r"\bpercentage[- ]points?\b|\bpp\b|\bpoints?\s+(?:gap|difference|change)\b"
    r"|نقاط?\s+مئوية|نقطة\s+مئوية",
    re.I,
)
_DIFFERENCE = re.compile(r"\bdifference\b|\bgap\b|\bminus\b|الفرق", re.I)
# "by how much did the highest beat the lowest?"
_SPREAD = re.compile(
    r"\bby\s+how\s+much\b.*\b(?:beat|lead|exceed|ahead|above|more|higher|lowest)\b"
    r"|\bhow\s+(?:far|much)\s+(?:ahead|above|higher)\b"
    r"|\b(?:gap|difference)\s+between\s+the\s+(?:highest|top|best)\s+and\s+the\s+(?:lowest|bottom|worst)\b",
    re.I | re.S,
)
_OVERLAP = re.compile(
    r"\bin\s+both\b|\bboth\s+(?:months|periods|quarters|years)\b|\boverlap\w*\b"
    r"|\brepeat\s+customers\b|\bordered\s+in\s+both\b|في\s+كلا",
    re.I,
)
_OVERALL = re.compile(
    r"\bsingle\s+(?:\w+\s+){0,2}(?:average|total|figure|number)\b|\boverall\b"
    r"|\b(?:two|both|the)\s+(?:months|quarters|periods)\s+combined\b|\bcombined\s+total\b"
    r"|\bunion\b|\bin\s+either\b|\bacross\s+the\s+two\b|\bwhole\s+(?:period|half)\b"
    r"|\baltogether\b"
    # "by day, including the total": a total that ends the clause, not "total sales". In
    # Arabic "مع الإجمالي", "والإجمالي", "بما في ذلك الإجمالي", or "الإجمالي الكلي".
    r"|\b(?:including|with|plus|and)\s+(?:the\s+|a\s+)?(?:grand\s+|overall\s+)?totals?"
    r"(?:\s+for\s+the\s+(?:whole\s+)?(?:period|week|span|range))?(?=\s*(?:[.,?!;)]|$))"
    r"|(?:مع|بما\s+في\s+ذلك|\bو)\s*(?:ال)?[إا]جمالي(?:\s+(?:الكلي|للفترة))?(?=\s*(?:[.,؟?!;،)]|$))"
    r"|(?:ال)?[إا]جمالي\s+(?:الكلي|للفترة\s+كلها)",
    re.I,
)
_DEPENDENT = re.compile(
    r"\b(?:then|and)\s+(?:give|find|show|tell)?\s*(?:me\s+)?its\s+rank\b"
    r"|\bits\s+rank(?:ing)?\s+by\b|\brank(?:s|ed)?\s+by\s+[\w\s]+\s+among\b"
    # "give its net sales rank among all products", "their sales ranking among every product"
    r"|\b(?:its|their)\s+(?:[\w-]+\s+){0,3}rank(?:s|ing)?\s+(?:among|of|out\s+of)\b"
    r"|\brank(?:s|ed|ing)?\s+among\s+(?:all|every)\b"
    # "the biggest gap between its units rank and its sales rank"
    r"|\bgap\s+between\s+(?:its|their|the)\s+(?:[\w-]+\s+){0,3}rank",
    re.I,
)
_NAMES = re.compile(
    r"\bnamed\s+customers?\b|\bcustomer\s+names?\b|\bactual\s+(?:customer\s+)?names\b"
    r"|\bunknown\s+customers?\b",
    re.I,
)
# Two things set side by side: each one's figure is part of the answer, not only the gap.
_COMPARE = re.compile(
    r"\bcompar(?:e|ed|ing|ison)\b|\bversus\b|\bvs\.?(?=\s)"
    r"|\bwhich\b[^.?!]*\b(?:higher|lower|more|less|bigger|smaller|larger)\b",
    re.I,
)
_GROWTH_MOST = re.compile(
    r"\b(?:grew|growth|grown|increased?|rose|risen)\b[^.?!]*\b(?:most|largest|biggest|fastest)\b"
    r"|\b(?:most|largest|biggest|fastest)\b[^.?!]*\b(?:growth|increase|rise)\b",
    re.I,
)
_TOP = re.compile(
    rf"\b(?:top|best|bottom|worst|first)\s+{_COUNT}\b|\b{_COUNT}\s+(?:best|top|worst)[- ]selling\b"
    rf"|\brank\s+the\s+{_COUNT}\b",
    re.I,
)
_RANKING = re.compile(
    r"\brank\w*\b|\bbest[- ]selling\b|\btop\b|\bhighest\b|\bmost\b|\blargest\b|\bleading\b",
    re.I,
)
_SALES_REP = re.compile(
    r"\bsales\s*reps?\b|\bsales\s+representatives?\b|\bsalespe(?:rson|ople)\b"
    r"|\baccount\s+executives?\b|\breps?\b",
    re.I,
)
_BARE_QUARTER = re.compile(r"\bQ([1-4])\b(?!\s*(?:of\s+)?\d{4})", re.I)
_BARE_MONTH = re.compile(
    r"\b(" + "|".join(calendar.month_name[i] for i in range(1, 13)) + r")\b(?!\s+\d{4})",
    re.I,
)
_YEARS = re.compile(r"(?<!\d)(?:19|20)\d{2}(?!\d)")
_SPLIT_WORDS = {
    "day": re.compile(
        r"\b(?:by|per|each|every|which)\s+day\b(?!['\u2019])|\bdaily\b|\bday[- ]by[- ]day\b"
        r"|\bday\s+had\b|\bfor\s+each\s+day\b|يوميا|يومياً|لكل يوم|حسب اليوم|كل يوم",
        re.I,
    ),
    "month": re.compile(
        r"\b(?:by|per|each|every|which)\s+month\b|\bmonthly\b|\bmonth[- ]by[- ]month\b"
        r"|\bmonth\s+had\b|\b(?:in\s+)?each\s+month\b",
        re.I,
    ),
    "quarter": re.compile(
        r"\b(?:by|per|each|every|which)\s+quarter\b|\bquarterly\b|\bquarter\s+had\b", re.I
    ),
}
_CATEGORY_WORDS = {
    "product": re.compile(
        r"\bproducts?\b[^.?!]{0,40}\b(?:most|best|rank|top|highest|lowest)\b"
        r"|\b(?:most|best|rank|top|highest|lowest)\b[^.?!]{0,40}\bproducts?\b"
        r"|\b(?:by|per|each|every|which)\s+product\b|\bamong\s+all\s+products\b",
        re.I,
    ),
    "region": re.compile(r"\b(?:by|per|each|every|which)\s+region\b|\bregions\b", re.I),
    "country": re.compile(r"\b(?:by|per|each|every|which)\s+country\b|\bcountries\b", re.I),
    "tier": re.compile(r"\b(?:by|per|each|every|which)\s+tier\b|\btiers\b", re.I),
    "customer": re.compile(r"\b(?:by|per|each|every|which)\s+customer\b|\btop\s+customers\b", re.I),
}


@dataclass(frozen=True, slots=True)
class Needs:
    """The parts of a question a complete answer must cover."""

    entities: tuple[tuple[str, str], ...] = ()  # (dimension, stored value)
    measures: tuple[str, ...] = ()  # in the order the question names them
    periods: tuple[Period, ...] = ()  # named in the question, in order
    share: bool = False
    points: bool = False
    difference: bool = False
    overlap: bool = False
    overall: bool = False
    dependent_rank: bool = False
    issue_date: bool = False
    customer_names: bool = False
    most_growth: bool = False
    compare: bool = False  # "compare Q1 and Q2": each side's figure, not only the gap
    spread: bool = False  # how far the highest is above the lowest
    ranked_by: str | None = None  # "the month with the highest cancellation rate"
    top: int | None = None
    splits: tuple[str, ...] = field(default=())  # dimensions the question splits by
    tier_named: bool = False  # "give the tier": products named with their tier
    # Order statuses the question names ("including pending orders"): () means the default.
    statuses: tuple[str, ...] = ()
    status_breakdown: bool = False  # asks both total/listed orders and a specific status count
    order_identity: bool = False  # asks for an individual order/invoice ID or order date
    department_filter: bool = False  # asks to filter/split by department (not in sales SQL)

    @property
    def beyond_totals(self) -> bool:
        """Whether a plain company total of one period could not answer this."""

        return bool(
            self.entities
            or set(self.measures) - {"net_sales", "orders", "average_order"}
            or self.share
            or self.points
            or self.difference
            or self.overlap
            or self.dependent_rank
            or self.issue_date
            or self.customer_names
            or self.top
            or self.splits
            or self.statuses
            or self.status_breakdown
            or self.order_identity
            or self.department_filter
            or len(self.periods) > 1
        )


def _positions(pattern: re.Pattern[str], text: str) -> int | None:
    found = pattern.search(text)
    return found.start() if found else None


def _entities(question: str, vocab: an.Vocab) -> list[tuple[str, str]]:
    """Products, tiers, regions and countries the question names (not ones it excludes);
    "Platform 2" inside "Platform 2 Pro" is the longer name only."""

    out: list[tuple[int, str, str]] = []
    masked = question
    names: list[tuple[str, str, str]] = []
    for dim in ("product", "region", "country", "tier", "customer"):
        for value in vocab.values.get(dim, ()):
            candidates = {an.show_value(dim, value), value.replace("_", " ")}
            if dim == "customer":
                stripped = re.sub(r"\s*\([^)]+\)\s*$", "", value).strip()
                if stripped:
                    candidates.add(stripped)
                for code in re.findall(r"\(([A-Z]{2,5}-\d{2,6})\)", value):
                    candidates.add(code)
            for name in candidates:
                names.append((dim, value, name))
            for name in _AR_PLACES.get((dim, value), ()):
                names.append((dim, value, name))
    for word, code in an.COUNTRY_WORDS.items():
        if code in vocab.values.get("country", ()) and code != "ZZ" and len(word) > 2:
            names.append(("country", code, word))
    tiers_named = re.search(r"\btiers?\b|الفئة", question, re.I) is not None
    for dim, value, name in sorted(names, key=lambda n: -len(n[2])):
        if dim == "tier" and not tiers_named:
            continue
        if len(name) < 3:
            continue
        pattern = re.compile(rf"(?<![\w-]){re.escape(name)}(?![\w])", re.I)
        for match in pattern.finditer(masked):
            before = masked[: match.start()]
            masked = masked[: match.start()] + "\0" * len(match.group()) + masked[match.end() :]
            if _NOT_BEFORE.search(before):
                continue
            out.append((match.start(), dim, value))
    seen: dict[tuple[str, str], int] = {}
    for at, dim, value in sorted(out):
        seen.setdefault((dim, value), at)
    return list(seen)


def _named_periods(question: str) -> list[Period]:
    """Periods named in the question, with a lone year lent to "Q1 and Q2" or "January"."""

    extracted, masked = _extract_periods_and_mask(question)
    found = {(p.start, p.end): p for p in extracted}
    years = sorted({int(y) for y in _YEARS.findall(question)})
    if len(years) == 1:
        year = years[0]
        for match in _BARE_QUARTER.finditer(masked):
            q = int(match.group(1))
            period = span((year, 3 * q - 2), (year, 3 * q))
            if period is not None:
                found.setdefault((period.start, period.end), period)
        for match in _BARE_MONTH.finditer(masked):
            month = list(calendar.month_name).index(match.group(1).capitalize())
            period = span((year, month), (year, month))
            if period is not None:
                found.setdefault((period.start, period.end), period)
    halves = re.finditer(r"\bH([12])\b(?:\s+(\d{4}))?", masked, re.I)
    for match in halves:
        year_text = match.group(2) or (str(years[0]) if len(years) == 1 else None)
        if year_text is None:
            continue
        half = an.read_period(f"H{match.group(1)} {year_text}")
        if half is not None:
            found.setdefault((half.start, half.end), half)
    days = [p for p in found.values() if p.kind == "days"]
    kept = [
        p
        for p in found.values()
        if p.kind == "days" or not any(d.start <= p.end and p.start <= d.end for d in days)
    ]
    return sorted(kept, key=lambda p: (p.start, p.end))


def read_needs(question: str, vocab: an.Vocab) -> Needs:
    text = " ".join(question.split())
    measures: list[tuple[int, str]] = []
    for key, pattern in (
        ("units", _UNITS),
        ("customers", _CUSTOMER_COUNT),
        ("average_order", _AVERAGE),
        ("cancellation_rate", _RATE),
        ("order_value", _ORDER_VALUE),
        ("invoiced", _INVOICE_AMOUNT),
        ("largest_order", _LARGEST_ORDER),
    ):
        if (at := _positions(pattern, text)) is not None:
            measures.append((at, key))
    if (at := _positions(_ORDER_COUNT, text)) is not None or (
        at := _positions(_INVOICE_COUNT, text)
    ) is not None:
        measures.append((at, "orders"))
    keys = [k for _at, k in sorted(measures)]
    ranked_by = _ranked_by(text)
    top_match = _TOP.search(text)
    top = None
    if top_match:
        word = next(g for g in top_match.groups() if g)
        top = int(word) if word.isdigit() else _NUMBERS[word.lower()]

    def asked(pattern: re.Pattern[str]) -> bool:
        # "do not sum the monthly numbers", "count each customer once": not a split
        return any(
            not _NOT_BEFORE.search(text[: m.start()][-40:])
            and not re.match(r"\s+once\b", text[m.end() :])
            for m in pattern.finditer(text)
        )

    splits = [d for d, pattern in _SPLIT_WORDS.items() if asked(pattern)]
    splits += [d for d, pattern in _CATEGORY_WORDS.items() if asked(pattern)]
    status_breakdown = bool(_TOTAL_AND_STATUS.search(text))
    if status_breakdown and "order_status" not in splits:
        splits.append("order_status")
    return Needs(
        entities=tuple(_entities(text, vocab)),
        measures=tuple(dict.fromkeys(keys)),
        periods=tuple(_named_periods(text)),
        share=bool(an._SHARE_ASK.search(text)),
        points=bool(_POINTS.search(text)),
        difference=bool(_DIFFERENCE.search(text)) and len(set(keys)) >= 2,
        overlap=bool(_OVERLAP.search(text)) and "customers" in keys,
        overall=bool(_OVERALL.search(text)) or status_breakdown,
        dependent_rank=bool(_DEPENDENT.search(text)),
        issue_date=bool(an._ISSUED.search(text)),
        customer_names=bool(_NAMES.search(text)),
        most_growth=bool(_GROWTH_MOST.search(text)),
        compare=bool(_COMPARE.search(text)),
        spread=bool(_SPREAD.search(text)),
        ranked_by=ranked_by,
        top=top,
        splits=tuple(dict.fromkeys(splits)),
        tier_named=bool(_TIER_WORD.search(text)),
        statuses=asked_statuses(text),
        status_breakdown=status_breakdown,
        order_identity=is_order_identity_question(text),
        department_filter=bool(_DEPARTMENT.search(text)),
    )


_TIER_WORD = re.compile(r"\btiers?\b|\bفئ[ةه]\b", re.I)
_DEPARTMENT = re.compile(
    r"\b(?:departments?|divisions?)\b|(?<!\w)(?:ال)?(?:قسم|أقسام|اقسام|إدار[ةه]|ادار[ةه])(?!\w)",
    re.I,
)

# Order statuses named in the question. "including pending orders" adds them to the
# fulfilled orders; "pending orders" alone means those orders only; "all orders" or
# "every status" means every status. A cancellation *rate* is a measure, not a filter.
_STATUS_WORDS = {
    "PENDING": re.compile(r"\bpending\b|\bمعلق[ةه]?\b", re.I),
    "CANCELLED": re.compile(r"\bcancell?ed\b|\bملغا[ةه]\b|\bملغي[ةه]?\b", re.I),  # noqa: RUF001
    "FULFILLED": re.compile(r"\bfulfill?ed\b|\bcompleted\b|\bمنفذ[ةه]?\b", re.I),
}
_STATUS_ADD = re.compile(
    r"\b(?:includ(?:e|es|ing)|plus|as well as|together with|along with|and)\s+(?:the\s+)?$",
    re.I,
)
_EVERY_STATUS = re.compile(
    r"\b(?:all|every|any)\s+(?:order\s+)?status(?:es)?\b|\bregardless of (?:order )?status\b",
    re.I,
)
# Asks for both total/listed/placed orders and a subset status count ("how many orders are
# listed ... and how many were fulfilled?"): must count all statuses and break down by status.
_TOTAL_AND_STATUS = re.compile(
    r"\b(?:how\s+many|total|all|number\s+of)\s+(?:total\s+)?orders\b[^?]{0,100}"
    r"\b(?:and\s+how\s+many|of\s+(?:them|which))\b[^?]{0,40}"
    r"\b(?:fulfill?ed|cancell?ed|pending|completed)\b|"
    r"\b(?:total|all)\s+orders\b[^?]{0,40}\b(?:vs\.?|versus|and|compared\s+(?:to|with))\b"
    r"[^?]{0,30}\b(?:fulfill?ed|cancell?ed|pending)\b",
    re.I,
)
# References and attributes identify a record even when its amount is also requested.
_ORDER_ID_CODE = re.compile(r"\b(?:INV|SO|ORD|PO)-\d{3,}\b|\b(?:order|invoice)\s+#\d+\b", re.I)
_RECORD = r"(?:order|invoice)"
_RANKED = (
    r"(?:largest|biggest|highest|smallest|lowest|latest|last|first|most recent)"
    r"(?:[- ](?:value|valued|single|sales|purchase|fulfilled|paid|unpaid|open|overdue)){0,3} "
    + _RECORD
)
_DIMENSION = (
    r"(?:status(?:es)?|counts?|types?|categories|months?|years?|dates?|volumes?|values?|amounts?)"
)
_METRIC_OF = r"(?:value|amount|size|total|share|percentage|revenue|sales|average|count) of"
_RECORD_DETAIL = re.compile(
    rf"\bwhich {_RECORD}\b(?! {_DIMENSION}\b)|"
    r"\b(?:(?:which|what) (?:is|was)|identify|find|show|name|give me|list) "
    rf"(?![^?]{{0,65}}\b{_METRIC_OF}\b)[^?]{{0,65}}?\b{_RANKED}\b"
    rf"(?! (?:{_DIMENSION}|worth|as a|size|share|total|revenue)\b)|"
    rf"\b{_RECORD}'s (?:status|date|customer|payment|due date)\b|"
    rf"\b(?:when|what (?:day|date)|who|which (?:customer|client))\b"
    rf"[^?]{{0,85}}\b{_RECORD}\b(?! {_DIMENSION}\b)|"
    rf"\b{_RECORD}\b(?:'s)? (?:id|number|reference|placed by|belongs to|for which customer)\b|"
    # "Do not substitute the order date for the invoice issue date" names two fields.
    r"\b(?:id|number|date(?! for (?:the )?(?:invoice issue|order) date\b)|"
    r"customer|client|buyer|status) (?:of|for|on) "
    rf"(?:its|that|this|our|the|their) (?:\w+ ){{0,4}}{_RECORD}\b|"
    rf"\b(?:its|this|that|the|their|our) (?:\w+ ){{0,4}}{_RECORD}\b(?:'s)? "
    r"(?:payment status|due date|placement date|customer|paid|unpaid|settled|overdue|open|due|"
    r"placed|issued)\b|"
    rf"\b{_RANKED}\b(?:'s)? (?:status|date|invoice|customer|payment|due|paid|settled|placed)\b|"
    r"\b(?:is|was|has) [^?]{0,60}\binvoice\b[^?]{0,80}\b(?:paid|overdue|unpaid|open|settled|due)\b|"
    r"\b(?:تاريخ|رقم|موعد|من صاحب|متى) (?:\w+ ){0,3}(?:ال)?(?:طلب|فاتورة)\b",
    re.I,
)
_RELATED_DETAIL = re.compile(
    r"\b(?:who placed it|when was it (?:placed|issued|paid)|was it (?:paid|settled)|"
    r"its (?:id|number|status|due date|payment status|customer)|which one was it)\b",
    re.I,
)
_RANKED_VALUE = re.compile(
    rf"\b{_METRIC_OF} [^?]{{0,40}}\b{_RANKED}\b|"
    rf"\b{_RANKED}\b (?:value|amount|size|worth|as a percentage|share)\b|"
    rf"\b(?:share|percentage) of [^?]{{0,60}}\b{_RANKED}\b",
    re.I,
)
_ORDER_METRIC = re.compile(
    r"\b(?:how many|count|number of|most|fewest|total|average) (?:\w+ ){0,3}(?:orders|invoices)\b|"
    r"\b(?:order|invoice) (?:counts?|status(?:es)?|volumes?)\b|"
    r"\b(?:orders|invoices) (?:by|per|grouped|placed|fulfilled)\b|"
    r"\b(?:إجمالي|عدد) .*?(?:الطلب|الطلبات|الفواتير)\b",
    re.I,
)
# Split only independent clauses. A qualifier on either side may apply to both:
# never silently expand a customer's or period's scope by dropping it.
_JOIN = re.compile(r"\s*(?:[,;?] ?(?:and )?|\band\b)\s*", re.I)
_TOTAL = re.compile(r"\b(?:total|net|gross|overall) (?:revenue|sales|orders|invoices)\b", re.I)
_SIMPLE_TOTAL = re.compile(
    r"(?:(?:show|give me|what is|what was) )?(?:the )?"
    r"(?:total|net|gross|overall) (?:revenue|sales|orders|invoices)[?.]?",
    re.I,
)
_SIMPLE_RECORD = re.compile(
    rf"(?:identify|find|show|name|which was|what was) (?:the |our )?{_RANKED}[?.]?", re.I
)


@dataclass(frozen=True, slots=True)
class OrderRequest:
    kind: Literal["record", "aggregate", "mixed", "other"]
    parts: tuple[str, ...] = ()


def classify_order(question: str) -> OrderRequest:
    text = " ".join(question.replace("\u2019", "'").split())
    clauses = [part for part in _JOIN.split(text) if part]
    records = {
        i for i, c in enumerate(clauses) if _ORDER_ID_CODE.search(c) or _RECORD_DETAIL.search(c)
    }
    if not records:
        if _RANKED_VALUE.search(text):
            return OrderRequest("record" if _RELATED_DETAIL.search(text) else "aggregate")
        return OrderRequest("aggregate" if _ORDER_METRIC.search(text) else "other")
    for i, clause in enumerate(clauses):
        if i in records or not (_TOTAL.search(clause) or _ORDER_METRIC.search(clause)):
            continue
        if (
            len(clauses) == 2
            and _SIMPLE_TOTAL.fullmatch(clause)
            and _SIMPLE_RECORD.fullmatch(clauses[1 - i])
        ):
            return OrderRequest("mixed", tuple(clauses))
        return OrderRequest("mixed")
    return OrderRequest("record")


def is_order_identity_question(question: str) -> bool:
    return classify_order(question).kind in ("record", "mixed")


_STATUS_NOT = re.compile(r"\b(?:exclud(?:e|es|ing)|without|not|except|no)\s+(?:the\s+)?$", re.I)


def asked_statuses(text: str, default: tuple[str, ...] = ("FULFILLED",)) -> tuple[str, ...]:
    """The order statuses the question asks to count, or () when it names none."""

    if _EVERY_STATUS.search(text) or _TOTAL_AND_STATUS.search(text):
        return ("CANCELLED", "FULFILLED", "PENDING")
    named, added = set(), False
    for status, pattern in _STATUS_WORDS.items():
        for m in pattern.finditer(text):
            if re.match(r"\s+rates?\b", text[m.end() :]):
                continue  # "cancellation rate" style wording is a measure
            before = text[: m.start()][-30:]
            if _STATUS_NOT.search(before):
                continue  # "excluding pending orders": the default already does
            named.add(status)
            added = added or bool(_STATUS_ADD.search(before))
    if not named:
        return ()
    if added:
        named |= set(default)
    found = tuple(sorted(named))
    return () if found == tuple(sorted(default)) else found  # "fulfilled sales": the default


_RANK_WORD = re.compile(
    r"\b(?:highest|lowest|most|least|largest|smallest|biggest|best|worst|maximum|minimum)\b",
    re.I,
)


def _ranked_by(text: str) -> str | None:
    """The figure the question ranks by: the first one named right after its first ranking
    word ("the highest cancellation rate", "the most fulfilled units")."""

    for word in _RANK_WORD.finditer(text):
        after = text[word.end() : word.end() + 45]
        found = [
            (m.start(), key)
            for key, pattern in (
                ("cancellation_rate", _RATE),
                ("average_order", _AVERAGE),
                ("units", _UNITS),
                ("customers", _CUSTOMER_COUNT),
                ("invoiced", _INVOICE_AMOUNT),
                ("net_sales", _NET),
            )
            if (m := pattern.search(after)) is not None
        ]
        if found:
            return min(found)[1]
    return None


# What the sales data does not hold: a model's "unsupported" stands for these.
_NOT_IN_DATA = re.compile(
    r"\b(?:profit\w*|margins?|costs?|cogs|expenses?|forecast\w*|predict\w*|projections?|"
    r"targets?|quotas?|budgets?|refunds?|returns?|exchange\s+rates?|currenc\w*|"
    r"pounds|euros?|commissions?|churn|satisfaction|discounts?|salaries|salary|payroll|"
    r"sales\s*reps?|salespe\w+|inventory|stock|departments?|divisions?)\b"
    r"|الربح|الهامش|التكلفة|توقع|(?:ال)?قسم|(?:ال)?إدار[ةه]",
    re.I,
)


def outside_the_data(question: str) -> bool:
    """Whether the question names something the sales data does not hold."""

    return bool(_NOT_IN_DATA.search(question))


# A margin, profit or cost figure ("our gross margin on X in 2025"): the data has no costs.
_MARGIN = re.compile(
    r"\b(?:gross|net|operating|contribution|profit)\s+margins?\b|\bmargins?\s+(?:on|for|of|in)\b"
    r"|\bprofit(?:s|ability|able)?\b|\bcogs\b|\bcost\s+of\s+(?:goods|sales)\b|\bmark-?ups?\b"
    r"|هامش\s+الربح|الربحية|الأرباح|الربح",
    re.I,
)
_MARGIN_FIGURE = re.compile(
    r"\b(?:what|how\s+much|how\s+high|which|show|give|calculate|compute|total|by|per|each|"
    r"in\s+(?:q[1-4]|h[12]|20\d\d|19\d\d)|20\d\d)\b|ما|كم|احسب",
    re.I,
)
_MARGIN_POLICY = re.compile(
    r"\b(?:polic(?:y|ies)|target(?:s|ed)?|guideline\w*|rules?|approv\w*|minimum|floor|"
    r"discount\w*|why|explain\w*|memo\w*|handbook)\b",
    re.I,
)


def asks_margin(question: str) -> bool:
    """ "What was our gross margin on X in 2025?": a figure the sales data cannot give (it
    holds prices, not costs). Not a question about a margin policy or a target."""

    return (
        bool(_MARGIN.search(question))
        and bool(_MARGIN_FIGURE.search(question))
        and not _MARGIN_POLICY.search(question)
    )


def asks_sales_reps(question: str) -> bool:
    """ "Which sales rep closed the most deals?": the data records no sales reps."""

    return bool(_SALES_REP.search(question)) and bool(
        re.search(
            r"\b(?:most|top|best|highest|leading|rank\w*|closed|sold|sells|how\s+many|which|"
            r"who|revenue|sales\s+by|deals?)\b",
            question,
            re.I,
        )
    )


def complete(plan: an.Plan, needs: Needs) -> an.Plan:
    """The plan with the calculations the question names attached where the plan's shape
    allows them (the rules add these; the model is not asked to)."""

    if (
        needs.share
        and "largest_order" in needs.measures
        and "largest_order" in plan.measures
        and an.LARGEST_SHARE.key not in plan.measures
    ):
        # "What share of their total came from their largest order": the order's share of
        # the group's own net sales (worked out here), not a share of the company total.
        measures = [an.LARGEST_SHARE.key if m == "largest_order" else m for m in plan.measures]
        if "net_sales" not in measures and len(measures) < an.MAX_MEASURES:
            measures.insert(0, "net_sales")
        plan = replace(plan, measures=tuple(measures), shares=False)
    if (
        needs.share
        and "tax" in plan.measures
        and an.TAX_RATE.key not in plan.measures
        and not plan.group_dims
        and len(plan.measures) < an.MAX_MEASURES
    ):
        # "Tax, and what percentage of net sales it is": a ratio of two figures, not a
        # share of a total split into groups.
        plan = replace(plan, measures=(*plan.measures, an.TAX_RATE.key), shares=False)
    extras = list(plan.extras)
    timed = bool(plan.time_dim) or plan.compared

    def add(name: str, ok: bool) -> None:
        if ok and name not in extras:
            extras.append(name)

    add("total_row", needs.overall and timed)
    add(
        "overlap",
        needs.overlap and "customers" in plan.measures and len(plan.group_dims) == 1 and timed,
    )
    add(
        "difference",
        needs.difference and an.difference_pair(plan) is not None and not plan.group_dims,
    )
    plan_with_shares = plan if plan.shares or not needs.points else replace(plan, shares=True)
    add(
        "share_change",
        needs.points and bool(plan_with_shares.share_keys()) and plan_with_shares.per_period_shares,
    )
    add(
        "share_gap",
        needs.points and len(plan_with_shares.share_keys()) >= 2 and len(plan.group_dims) == 1,
    )
    add(
        "dependent_rank",
        needs.dependent_rank
        and len(plan.measures) >= 2
        and len(plan.group_dims) == 1
        and plan.group_dims[0] in an.CATEGORY_DIMS,
    )
    add("customer_names", needs.customer_names)
    add(
        "product_tier",
        needs.tier_named
        and "product" in plan.group_dims
        and "tier" not in plan.dims
        # one tier filtered: every row has that tier, so the label would only repeat it
        and len(dict(plan.filters).get("tier", ())) != 1,
    )
    ranked = needs.ranked_by
    if (
        ranked
        and (plan.order or plan.top)
        and ranked in plan.measures
        and plan.measures[0] != ranked
    ):
        # The plan ranks by the figure the question ranks by (the rate, not the count).
        plan = replace(plan, measures=(ranked, *[m for m in plan.measures if m != ranked]))
    add("together", needs.share and bool(needs.top) and bool(plan.top) and (plan.top or 0) >= 2)
    add("spread", needs.spread and bool(plan.group_dims) and not (plan.top and plan.top < 2))
    focus = list(plan.focus)
    for dim, value in needs.entities:
        if dim in plan.dims and an.show_value(dim, value) not in focus:
            focus.append(an.show_value(dim, value))
    shares = plan_with_shares.shares if {"share_change", "share_gap"} & set(extras) else plan.shares
    statuses = plan.statuses
    dims = plan.dims
    if needs.status_breakdown and plan.source != "invoices":
        if "order_status" not in dims and len(dims) < 2:
            dims = ("order_status", *dims)
        if "order_status" in dims:
            statuses = ()
        add("total_row", True)
    elif (
        needs.statuses
        and plan.statuses  # () already counts every status (split by status, a rate)
        and plan.source != "invoices"
        and "order_status" not in dims
    ):
        statuses = needs.statuses  # "including pending orders": the rules set it
    return replace(
        plan, dims=dims, extras=tuple(extras), focus=tuple(focus), shares=shares, statuses=statuses
    )


def _covers_period(plan: an.Plan, period: Period) -> bool:
    if plan.uncovered and any(
        p.start <= period.end and period.start <= p.end for p in plan.uncovered
    ):
        return True  # partly after the data: the covered part is answered and labelled
    if any(p.start == period.start and p.end == period.end for p in plan.periods):
        return True
    whole = plan.whole
    inside = whole.start <= period.start and period.end <= whole.end
    if not inside:
        return False
    if (period.start, period.end) == (whole.start, whole.end):
        return True
    # A quarter or a month inside a span split by that step is one of its groups.
    grain = plan.time_dim
    if grain == "day" and period.start == period.end:
        return True
    if grain == "quarter" and period.kind in ("quarter", "month"):
        return True
    if grain == "month" and period.kind == "month":
        return True
    # The whole of the compared periods is the total row.
    return "total_row" in plan.extras and plan.compared


def unmet(plan: an.Plan, needs: Needs) -> list[str]:
    """The parts of the question this plan does not answer, in words (empty: all of it)."""

    out: list[str] = []
    filters = dict(plan.filters)
    for dim, value in needs.entities:
        if value in filters.get(dim, ()) or dim in plan.dims:
            continue
        out.append(f"the {an.CATEGORY_DIMS[dim].words} {an.show_value(dim, value)}")
    shown = set(plan.shown())
    for key in needs.measures:
        if key not in shown:
            out.append(an.measure(key).words)
    for period in needs.periods:
        inner = [
            q
            for q in needs.periods
            if q != period and period.start <= q.start and q.end <= period.end
        ]
        if inner and all(_covers_period(plan, q) for q in inner):
            continue  # "In Q1 2026, ... in January and in February": Q1 2026 sets the year
        if not _covers_period(plan, period):
            out.append(f"the period {period.label}")
    if (
        needs.share
        and not plan.share_keys()
        and not {an.LARGEST_SHARE.key, an.TAX_RATE.key} & set(plan.measures)
    ):
        out.append("each one's share of the total")
    if needs.points and not {"share_change", "share_gap"} & set(plan.extras):
        out.append("the change or gap in percentage points")
    if needs.difference and "difference" not in plan.extras:
        out.append("the difference between the two figures")
    if needs.overlap and "overlap" not in plan.extras:
        out.append("the customers who ordered in both periods")
    if needs.overall and (plan.time_dim or plan.compared) and "total_row" not in plan.extras:
        out.append(f"the figure for {plan.whole.label} as a whole")
    if needs.dependent_rank and "dependent_rank" not in plan.extras:
        out.append("the leader's rank by the second figure")
    if needs.issue_date and plan.date_basis != "issue_date":
        out.append("dating invoices by their issue date")
    if needs.customer_names and "customer_names" not in plan.extras:
        out.append("whether the orders name actual customers")
    if needs.spread and "spread" not in plan.extras:
        out.append("how far the highest is above the lowest")
    if needs.top and plan.top and needs.top != plan.top:
        out.append(f"the top {needs.top}")
    if needs.status_breakdown and (
        "order_status" not in plan.dims
        or (plan.statuses and not {"CANCELLED", "FULFILLED", "PENDING"} <= set(plan.statuses))
    ):
        out.append("both total orders across all statuses and the breakdown by order status")
    if needs.order_identity:
        out.append("the specific order or invoice identifier and date")
    if needs.department_filter:
        out.append("the requested department filter (sales data has no department field)")
    if needs.statuses and plan.statuses and not set(needs.statuses) <= set(plan.statuses):
        missing = [s.lower() for s in needs.statuses if s not in plan.statuses]
        out.append(f"counting {' and '.join(missing)} orders")
    return out


def _period_text(period: Period) -> str:
    return period.label


def rule_plan(question: str, needs: Needs, reference: date, latest: Period | None) -> str:  # noqa: PLR0915 - one pass over the named parts
    """A plan written from the question's named parts alone (JSON, for ``read_plan``)."""

    text = " ".join(question.split())
    measures = [m for m in needs.measures if m != "cancellation_rate"]
    if "cancellation_rate" in needs.measures:
        measures = ["cancellation_rate", "cancelled_orders", "orders"]
    net_at = _positions(_NET, text)
    if net_at is not None and "net_sales" not in measures and "invoiced" not in measures:
        positions = {m: _positions_of(m, text) for m in measures}
        before = [m for m in measures if (positions[m] or 0) < net_at]
        measures = [*before, "net_sales", *[m for m in measures if m not in before]]
    if not measures:
        measures = ["net_sales"]
    measures = measures[: an.MAX_MEASURES]
    group_by: list[str] = []
    entity_dims = {dim for dim, _v in needs.entities}
    for dim in needs.splits:
        if dim in an.CATEGORY_DIMS and dim in entity_dims and dim != "product":
            continue  # "Gulf's share of the regions": Gulf is named, the split stays
        if dim not in group_by:
            group_by.append(dim)
    if needs.dependent_rank and "product" not in group_by and re.search(r"\bproducts?\b", text):
        group_by.insert(0, "product")
    group_by = [d for d in group_by if d in an.CATEGORY_DIMS][:1] + [
        d for d in group_by if d in an.TIME_DIMS
    ][:1]
    named = list(needs.periods)
    periods: dict[str, object]
    days = [p for p in named if p.kind == "days"]
    if has_undated_days(text) or has_unsupported_relative(text):
        # Never silently fall back to an annual or YTD total for an undated or unsupported period.
        periods = {}
    elif len(named) >= 2:
        # Named periods are compared; split by their own step, the rules of read_plan make
        # them the groups (or one span when they run back to back).
        outer = [p for p in named if all(p.start <= q.start and q.end <= p.end for q in named)]
        each = [p for p in named if p not in outer] if len(named) >= 3 and outer else named
        periods = {
            "each": [
                _period_text(p) for p in [*each, *([outer[0]] if len(each) < len(named) else [])]
            ]
        }
    elif named:
        whole = max(named, key=lambda p: (p.end - p.start).days)
        periods = {"one": _period_text(whole)}
    elif rel := natural_relative_period(text, reference):
        periods = {"one": _period_text(rel)}
    elif years := sorted({int(y) for y in _YEARS.findall(text)}):
        periods = {"from": str(years[0]), "to": str(years[-1])}
    elif latest is not None:
        periods = {"one": latest.label}
    else:
        periods = {"one": str(reference.year)}
    if periods and days and len(days) == len(named) and len(days) >= 2:
        periods = {"each": [p.label for p in days]}
    filters: dict[str, list[str]] = {}
    for dim, value in needs.entities:
        if dim in group_by:
            continue
        filters.setdefault(dim, []).append(an.show_value(dim, value))
    if re.search(r"\boverdue\b", text, re.I):
        filters["invoice_status"] = ["Overdue"]
    elif re.search(r"\bpaid\s+invoices?\b", text, re.I):
        filters["invoice_status"] = ["Paid"]
    if "invoice_status" in filters and "invoiced" not in measures:
        measures = ["invoiced", *[m for m in measures if m != "net_sales"]][: an.MAX_MEASURES]
    top = needs.top
    sort = None
    if group_by and group_by[0] in an.CATEGORY_DIMS and _RANKING.search(text):
        sort = (
            "asc" if re.search(r"\b(?:lowest|least|fewest|worst|bottom)\b", text, re.I) else "desc"
        )
    if group_by and group_by[0] in an.TIME_DIMS and re.search(r"\bhighest|\bmost\b", text, re.I):
        sort = "desc"
    raw = {
        "measures": measures,
        "group_by": group_by,
        "periods": periods,
        "filters": filters,
        "sort": sort,
        "top": top,
        "chart": None,
    }
    return json.dumps(raw)


def _positions_of(key: str, text: str) -> int | None:
    pattern = {
        "units": _UNITS,
        "customers": _CUSTOMER_COUNT,
        "average_order": _AVERAGE,
        "order_value": _ORDER_VALUE,
        "invoiced": _INVOICE_AMOUNT,
        "largest_order": _LARGEST_ORDER,
        "orders": _ORDER_COUNT,
        "cancelled_orders": _RATE,
    }.get(key)
    return _positions(pattern, text) if pattern is not None else None
