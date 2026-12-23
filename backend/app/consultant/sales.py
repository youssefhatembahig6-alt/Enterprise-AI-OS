"""What a question asks of the verified sales records, as typed requests.

``read`` turns the employee's words into at most two ``SalesRequest``s (a figure or a
comparison, and an order of customers, products or places), once the days and the names the
records hold are known. Every word that limits or changes the figure has to be accounted for:
"laptop sales" when no product has that name, or "new customers", leaves the request open, and
the brief says so instead of giving the company's total. The figures themselves come from the
report workflow's own checked execution (``ReportWorkflow.run_plan``).
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date
from itertools import pairwise
from typing import Literal

from app.consultant import asked, dates, intent
from app.consultant.calendar_rules import Unreal, impossible
from app.consultant.words import cue, plain
from app.reporting import analysis as an
from app.reporting import requirements as req
from app.reporting.contracts import Period
from app.reporting.router import day_period
from app.reporting.sales_request import SalesRequest

RANKED = 5  # "our largest customers", with no number given
BESIDE = 3  # "which customer": the answer and the two next to it

# The gaps a verified query can close; the words of the question alone leave them open.
SALES_GAPS = frozenset(
    {
        "grouped_sales",
        "register_receivables",
        "target",
        "periods",
        "sales_scope",
        "share",
        "two_periods",
    }
)

# (dimension, one, several, one in Arabic, several in Arabic)
_NOUNS: tuple[tuple[str, str, str, tuple[str, ...], tuple[str, ...]], ...] = (
    ("customer", "customer|client|account|buyer", "customers|clients|accounts|buyers",
     ("عميل", "زبون"), ("عملاء", "عملائنا", "عملاءنا", "عميلين", "زبائن", "زبائننا")),
    ("product", "product|item|sku", "products|items|skus|goods",
     ("منتج", "صنف"), ("منتجات", "منتجاتنا", "منتجين", "اصناف")),
    ("region", "region|market|territory|area", "regions|markets|territories|areas",
     ("منطقه", "سوق", "اقليم"), ("مناطق", "مناطقنا", "منطقتين", "اسواق", "اسواقنا", "اقاليم")),
    ("country", "country", "countries", ("دوله", "بلد"), ("دول", "بلدان")),
    ("tier", "(?:product )?tier", "(?:product )?tiers", ("فئه",), ("فئات",)),
    ("month", "month", "months", ("شهر",), ("شهور", "اشهر")),
    ("quarter", "quarter", "quarters", ("ربع",), ("ارباع",)),
    ("year", "year", "years", ("سنه", "عام"), ("سنوات", "اعوام")),
)  # fmt: skip
_TIMES = ("month", "quarter", "year")
_ONE = {key: cue(one, *ar) for key, one, _, ar, _ in _NOUNS}
_SEVERAL = {key: cue(many, *ar) for key, _, many, _, ar in _NOUNS}
# Few enough values to give the complete order.
_FEW = frozenset(("region", "country", "tier", *_TIMES))
_PRODUCTS = frozenset(("product", "tier"))
_PAIR = cue("both", "عميلين", "منتجين", "منطقتين")

_LOW = cue(
    r"least|lowest|smallest|worst|weakest|bottom|fewest|slowest|poorest|under-?performing|"
    r"(?:worst|poorly)[- ]performing",
    "اقل", "اضعف", "اسوا", "ادني", "اصغر",
)  # fmt: skip
_HIGH = cue(
    r"most|highest|largest|biggest|top|best|strongest|leading|greatest|fastest|quickest",
    "اكثر", "اعلي", "اكبر", "افضل", "اقوي",
)  # fmt: skip
_NUMBERS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
    "nine": 9, "ten": 10, "twelve": 12, "fifteen": 15, "twenty": 20,
    "ثلاثه": 3, "ثلاث": 3, "اربعه": 4, "اربع": 4, "خمسه": 5, "خمس": 5, "سته": 6, "ست": 6,
    "سبعه": 7, "سبع": 7, "ثمانيه": 8, "ثماني": 8, "تسعه": 9, "تسع": 9, "عشره": 10, "عشر": 10,
}  # fmt: skip
_NUMBER = re.compile(rf"(?<![\w.,])(?:(\d{{1,3}})|({'|'.join(_NUMBERS)}))(?![\w%]|[.,]\d)")
_BY_ORDERS = cue(
    r"(?:most|fewest|least|number of|how many|count of) (?:\w+ )?orders?|orders? counts?|"
    r"by (?:the )?(?:number of )?orders",
    "عدد (?:ال)?(?:طلبات|طلبيات|اوامر)", "(?:اكثر|اقل) (?:ال)?طلبات",
)  # fmt: skip
# Who fell most is the first when the changes are put in order from the lowest.
_FALLEN = cue(r"fell|fallen|falling|dropped|declin\w+|decreas\w+|shr[aiu]nk", "تراجعا", "انخفاضا")
_BY_UNITS = cue(r"units?|quantit(?:y|ies)|volumes?", "وحدات", "وحده", "كميه", "كميات")
_UNITS_OF = re.compile(r"\b(?:how many|number of|count of) (?:\w+ )?units?\b")
_GROWN = cue(
    r"gr[eo]w\w*|increas\w+|rose|risen|improved?|fell|fallen|dropped|declin\w+|decreas\w+|"
    r"shr[aiu]nk|chang\w+",
    "نموا", "نمو", "نمت", "تراجعا", "تراجع", "انخفاضا", "ارتفاعا", "تغيرا",
)  # fmt: skip
# "Which region should we prioritise in 2027" plans that year; it does not ask for its sales.
_PLANNED = cue(
    r"should|shall|must|priorit\w+|focus\w*|attention|invest\w*|plan|concentrate|going forward",
    "ينبغي", "يجب", "نركز", "تركيز", "اولويه", "نعطي", "نستهدف", "علينا",
)  # fmt: skip
_AHEAD = re.compile(
    r"\b(?:in |for |during |over )?(?:the )?(?:next|coming|upcoming|following) "
    r"(?:few |two |three |six |twelve )?(?:weeks?|months?|quarters?|years?|half)\b"
    r"|(?<!\w)(?:في |خلال )?(?:ال)?(?:شهر|ربع|عام|سنه|فتره) (?:ال)?(?:قادمه?|مقبله?|تاليه?)(?!\w)"
)


def _words(text: str) -> frozenset[str]:
    return frozenset(text.split())


# How an order is asked for; none of these words names a part of the sales.
_ORDER_WORDS = _words(
    """
    rank ranked ranking rankings top bottom most least fastest slowest quickest
    highest lowest largest biggest smallest
    best worst strongest weakest leading leader leaders lead leads main key first greatest
    fewest poorest focus focused attention priority priorities prioritise prioritize
    prioritised prioritized concentrate deserve deserves deserving merit warrant management
    board team leadership directors look looking review reviewing successful unsuccessful
    popular seller sellers performing performer performers underperforming important valuable
    strong weak stop stopping drop discontinue retire keep continue call visit contact invest
    investing go forward planning plan plans order sort sorted list listed basis based terms
    contributed contribute contributes contributing contribution contributions contributor
    contributors responsible account accounts one ones two three four five six seven eight nine
    ten twelve fifteen twenty single name names named also next going rely depend dependent
    ranks better than rest others matter matters spending guessing guess unit units quantity
    quantities volume volumes region regions market markets territory territories area areas
    country countries tier tiers sku skus item measured bring brings bringing brought money
    portion proportion fraction percentage percentages percent represent represents represented
    رتب ترتيب اكثر اقل اكبر اصغر اعلي ادني افضل اسوا اضعف اقوي اهم اول اولا اولويه اولويات نركز
    تركيز نعطي عليه عليها عليهم ينبغي يجب علينا نتوقف نوقف ايقاف بيع بيعا مبيعا شراء اشتروا
    نجاحا ثلاثه ثلاث اربعه اربع خمسه خمس سته ست سبعه سبع ثمانيه ثماني تسعه تسع عشره عشر اداره
    تهتم نهتم قائمه حققوا حقق تحقق يحقق مساهمه ساهم ساهمت يساهم هم ثاني نراجع منطقه مناطق سوق
    اسواق دوله دول فئه فئات اقليم صنف اصناف زبائن زبون وحدات وحده كميه كميات منتج عميل عميلين
    منتجين منطقتين حيث ناحيه product customer client buyer buyers
    """
)
_MEASURE_WORDS = _words(
    "unit units quantity quantities volume volumes وحدات وحده كميه كميات break breakdown broken "
    "split full full-year complete annual yearly actuals "
    "portion proportion fraction percentage percent represent represents represented come comes"
)
_TARGET_WORDS = _words(
    "plan planned budget budgeted track ahead behind مستهدف مستهدفات اهداف هدف اهدافنا نحقق"
)
# "Sales after the launch": the days are limited by something that is no date.
_UNDATED = cue(
    r"(?:since|until|till|before|after|following|prior to|during)\s+(?:the|our|we|they|a|an|its|"
    r"that|this|last|\w+ing)",
    "بعد", "قبل", "منذ", "حتي", "اثناء",
)  # fmt: skip
# Around a date that was read with them: "since January 2026", "up to May 2026".
_BOUNDS = _words(
    "since until till before after onward onwards later start beginning end منذ حتي بعد قبل"
)
_SPLIT_BY = r"(?:by|per|for each|each|every|across|broken down by|split by)"
_SPLIT = {
    key: re.compile(
        rf"\b{_SPLIT_BY}\s+(?:the |our |all |all the )?(?:{one}|{many})\b"
        # "list all customers by sales", "each product with its revenue"
        rf"|\b(?:the |our |all |all the )?(?:{one}|{many}) (?:by|with (?:its|their)) "
        r"(?=(?:net |total )?(?:sales|revenue|turnover)\b)"
        rf"|(?<!\w)(?:حسب|لكل|كل)\s+(?:ال)?(?:{'|'.join((*ar_one, *ar_many))})(?!\w)"
    )
    for key, one, many, ar_one, ar_many in _NOUNS
}


@dataclass(frozen=True)
class Reading:
    """The requests that could be worked out, what stays open, and how the dates were read."""

    requests: tuple[SalesRequest, ...] = ()
    gaps: frozenset[str] = frozenset()  # of ``SALES_GAPS``, those left open
    dated: dates.Asked = field(default_factory=dates.Asked)
    ahead: tuple[Period, ...] = ()  # a time planned for, after the last day of the data
    planned: bool = False  # it asks what to put first, not only what was first


# -- the names in it ---------------------------------------------------------------------------


_NAMED = re.compile(r"\b[A-Z][\w'&.-]+(?:(?:,\s*|\s+(?:and|&)\s+|\s+)[A-Z][\w'&.-]+){0,4}")


def customer_hints(question: str) -> list[str]:
    """The names that the question writes with capitals, to look up among the customers. The
    records decide what is a customer; a name they do not hold matches nothing."""

    hints = an.question_customer_hints(question)
    for match in _NAMED.finditer(question):
        # "Compare Palm Trading and Delta Foods": each one, without the word that opens it.
        for part in re.split(r"\s+(?:and|&)\s+", match.group(0)):
            words = part.split()
            while words and not asked.sales_part(plain(words[0])):
                words = words[1:]
            name = " ".join(words).strip(" ,.?!")
            if len(name) >= 3 and name not in hints:
                hints.append(name)
    return hints[:8]


def _entities(clause: str, vocab: an.Vocab) -> tuple[tuple[str, str], ...]:
    """The customers, products and places of the records that it names. Orders without a
    customer are kept under one placeholder, which is never a customer."""

    found = req.read_needs(clause, vocab).entities
    return tuple((d, v) for d, v in found if not (d == "customer" and v == an.PLACEHOLDER_CUSTOMER))


def _spellings(dimension: str, value: str) -> list[str]:
    """How a question may write a stored name, longest first, in ``plain`` form."""

    names = {an.show_value(dimension, value), value, value.replace("_", " ")}
    names |= {re.sub(r"\s*\([^)]+\)\s*$", "", value), *re.findall(r"\(([^)]+)\)", value)}
    names |= set(req._AR_PLACES.get((dimension, value), ()))
    if dimension == "country":
        names |= {w for w, code in an.COUNTRY_WORDS.items() if code == value}
    return sorted({plain(n) for n in names if len(n) >= 2}, key=len, reverse=True)


def _without_names(text: str, entities: Sequence[tuple[str, str]]) -> str:
    """The text without those names, each with the noun beside it ("the Gulf region")."""

    for dimension, value in entities:
        noun = next(rf"(?:{one}|{many})" for key, one, many, *_ in _NOUNS if key == dimension)
        nouns_ar = next("|".join(ar) for key, _, _, ar, _ in _NOUNS if key == dimension)
        for name in _spellings(dimension, value):
            text = re.sub(
                rf"(?:\b{noun} |(?<!\w)(?:[وفبل]?(?:ال)?)(?:{nouns_ar}) )?"
                rf"(?<!\w)(?:[وفبل]?(?:ال)?)?{re.escape(name)}(?:'s)?(?!\w)(?: {noun}\b)?",
                " ",
                text,
            )
    return text


def _ambiguous(entities: Sequence[tuple[str, str]], question: str) -> bool:
    """Two customers of one name, and nothing in the question that says which."""

    text = plain(question)
    named = [v for d, v in entities if d == "customer"]
    short = [plain(re.sub(r"\s*\([^)]+\)\s*$", "", v)) for v in named]
    told = [all(plain(c) in text for c in re.findall(r"\(([^)]+)\)", v)) for v in named]
    return any(short.count(n) > 1 and not t for n, t in zip(short, told, strict=True))


# -- one request -------------------------------------------------------------------------------


def _nouns(text: str) -> list[str]:
    """What the text speaks of: customers, products, places, or steps of time."""

    found = [key for key, *_ in _NOUNS if _ONE[key].search(text) or _SEVERAL[key].search(text)]
    if "tier" in found and "product" in found:
        found.remove("product")  # "product tiers"
    return found


_PORTION = cue(r"portion|proportion|fraction|percentages?|per ?cent", "حصه", "نسبه", "نصيب")
_CUSTOMER_ORDERS = re.compile(r"\bcustomer orders\b")


def _asks_share(clause: str) -> bool:
    return bool(_PORTION.search(plain(clause))) or req.read_needs(clause, an.Vocab({})).share


_REGISTER = cue(
    r"(?:(?:our|the|my|its|company'?s?|own|verified)\s+)*sales\s+"
    r"(?:register|registry|records?|ledger|data|system|books?|reports?)",
    "سجل المبيعات", "سجلات المبيعات", "بيانات المبيعات", "سجل مبيعاتنا", "سجلات مبيعاتنا",
    "سجل مبيعات الشركه", "سجلات مبيعات الشركه", "تقارير المبيعات",
)  # fmt: skip


_DEBTORS = re.compile(
    r"\b(?:what|(?:which|list|show|name)(?: \w+){0,3}) (?:customers|clients|accounts|buyers)\b"
    r"(?: \w+){0,3} (?:owe|owes|owing|unpaid|overdue|outstanding|paid|late)\b"
    r"|\bwho (?:\w+ )?(?:owes?|has(?:n't| not| yet to) (?:paid|pay))\b"
    r"|(?<!\w)(?:من|اي|ما|اعرض) (?:هم )?(?:ال)?(?:عملاء|زبائن|عميل)(?!\w)"
)


def asks_debtors(question: str) -> bool:
    """Whether what is unpaid is asked for by customer ("which customers owe us")."""

    return bool(_DEBTORS.search(plain(question)))


def only_owed(question: str) -> bool:
    """Whether sales are named only as the records to read what is unpaid from."""

    return not intent.asks_sales(_REGISTER.sub(" ", plain(question)))


def asked_number(question: str) -> int | None:
    """How many are asked for ("the top four", "3 customers"); None when no number is given."""

    return _limit(dates.without(plain(question)))


def _limit(text: str) -> int | None:
    numbers = {int(m[1]) if m[1] else _NUMBERS[m[2]] for m in _NUMBER.finditer(text)}
    if not numbers and _PAIR.search(text):
        return 2
    return next(iter(numbers)) if len(numbers) == 1 and 0 not in numbers else None


def _measures(text: str, products: bool) -> tuple[str, ...]:
    if _BY_ORDERS.search(text):
        return ("orders", "net_sales")
    if _BY_UNITS.search(text):
        return ("units", "net_sales")
    # A line of an order is not an order: products are not given an order count.
    return ("net_sales",) if products else ("net_sales", "orders")


def _run(periods: Sequence[Period]) -> tuple[Period, ...] | None:
    """The one run of days that back-to-back periods make; None when they do not."""

    ordered = sorted(periods, key=lambda p: p.start)
    if any((b.start - a.end).days != 1 for a, b in pairwise(ordered)):
        return None
    return (day_period(ordered[0].start, ordered[-1].end),) if len(ordered) > 1 else tuple(ordered)


def _order(
    question: str,
    clause: str,
    vocab: an.Vocab,
    own: tuple[str, ...],
    periods: tuple[Period, ...],
) -> SalesRequest | None:
    """ "Which three customers buy most", "the least successful product", "our best month"."""

    entities = _entities(clause, vocab)
    if _ambiguous(entities, question):
        return None
    text = _without_names(plain(clause), entities)
    best = intent.best_period(text)
    bare = dates.without(text.replace(best, " ") if best else text)
    nouns = _nouns(f"{bare} {best}")
    if not nouns and len({d for d, _ in entities}) == 1 < len(entities):
        nouns = [entities[0][0]]  # "rank the Gulf and Europe"
    if asked.order_part(bare, own, _ORDER_WORDS) or len(nouns) != 1:
        return None
    if dates.numbers_left(text) - {str(_limit(bare))}:
        return None  # "in June 205": a number that is neither a date nor how many are asked for
    (dimension,) = nouns
    # "Is the Gulf our strongest region": its place among all of them.
    alone = [d for d, _ in entities].count(dimension) == 1
    filters = tuple(e for e in entities if not (alone and e[0] == dimension))
    low, high = bool(_LOW.search(text)), bool(_HIGH.search(text))
    if low and high and dimension not in _FEW:
        return None
    measures = _measures(bare, dimension in _PRODUCTS)
    if _GROWN.search(bare):
        # Who grew most: the change of each one between two periods, not their size.
        if len(periods) != 2 or dimension in _TIMES or dimension == "customer":
            return None
        order: Literal["asc", "desc"] = "asc" if low != bool(_FALLEN.search(bare)) else "desc"
        return SalesRequest(measures[:1], periods, dimension, filters, comparison=True, order=order)
    whole = _run(periods)
    if whole is None:
        return None
    limit = _limit(bare)
    single = limit == 1 or (
        limit is None and bool(_ONE[dimension].search(f"{bare} {best}"))
        and not _SEVERAL[dimension].search(f"{bare} {best}")
    )  # fmt: skip
    if dimension in _FEW:
        limit = None if single else limit
    elif single:
        limit = BESIDE
    return SalesRequest(
        measures,
        whole,
        dimension,
        filters,
        order="asc" if low and not high else "desc",
        limit=limit if limit or dimension in _FEW else RANKED,
        share=_asks_share(clause),
        single=single,
    )


def _step(period: Period) -> str | None:
    """The step that shows how a figure moved within ``period``; None within one month."""

    a, b = period.start, period.end
    months = (b.year - a.year) * 12 + b.month - a.month + 1
    return None if months < 2 else "month" if months <= 12 else "quarter"


def _figure(
    question: str,
    clause: str,
    vocab: an.Vocab,
    own: tuple[str, ...],
    dated: dates.Asked,
    change: bool,
    known: frozenset[str] | None,
) -> SalesRequest | str:
    """A total, a comparison or a breakdown; or the gap that stays open. ``known``: further
    words it may hold; None when its words limit nothing (the figures behind a decision)."""

    periods = dated.periods
    entities = _entities(clause, vocab) if known is not None else ()
    if _ambiguous(entities, question):
        return "sales_scope"
    text = _without_names(plain(clause), entities)
    dimension = next((key for key, pattern in _SPLIT.items() if pattern.search(text)), None)
    split, instead = (_SPLIT[dimension], " ") if dimension else (_CUSTOMER_ORDERS, "orders")
    text = split.sub(instead, text)
    if dimension or entities:  # "how many units of the router": units are counted, by product
        text = _UNITS_OF.sub(" units ", text)
    bounds = _BOUNDS if dated.bounded else frozenset()
    if known is not None and (
        asked.sales_part(text, own, _MEASURE_WORDS | known | bounds) or dates.numbers_left(text)
    ):
        return "sales_scope"
    held = [d for d, _ in entities]
    beside = {d for d in held if held.count(d) > 1}
    share = known is not None and _asks_share(clause)
    if len(beside) > 1 or (dimension and beside - {dimension}):
        return "sales_scope"
    if share and not dimension and set(held) <= {"customer"}:
        return "share"  # of what, the question does not say
    dimension = dimension or next(iter(beside), None)
    measures = _measures(text, bool({dimension, *held} & _PRODUCTS))
    if dimension in _TIMES:  # "sales by month in 2025"
        whole = _run(periods)
        return SalesRequest(measures, whole, dimension, tuple(entities)) if whole is not None \
            else "sales_scope"  # fmt: skip
    if dated.bounded and change and not dimension and (step := _step(periods[0])):
        return SalesRequest(measures[:1], periods, step, tuple(entities), comparison=True)
    if dimension and (change or len(periods) > 1) and len(periods) == 2:
        if dimension == "customer":
            return "sales_scope"
        return SalesRequest(measures[:1], periods, dimension, tuple(entities), comparison=True)
    if dimension:
        whole = _run(periods)
        if whole is None:
            return "sales_scope"
        limit = None if dimension in _FEW or beside else RANKED
        return SalesRequest(measures, whole, dimension, tuple(entities), "desc", limit, share=share)
    return SalesRequest(measures, periods, None, tuple(entities), share=share,
                        comparison=change or len(periods) > 1)  # fmt: skip


# -- the question ------------------------------------------------------------------------------


def _moves(operation: str, also: Sequence[str], question: str) -> bool:
    """Whether it asks how a figure moved, so that one period alone says nothing."""

    if "comparison" in (operation, *also):
        return True
    return operation == "explanation" and bool(_GROWN.search(plain(question)))


def _parts(question: str, operation: str, also: Sequence[str]) -> tuple[str, str | None, str]:
    """What the question says about figures, its request for an order, and the text whose
    dates are the figures' dates: what to do next says nothing about them, unless it is all
    that is asked."""

    about = intent.about_figures(question)
    ordered = "ranking" in (operation, *also)
    parts = asked.clauses(question)
    order = next((c for c in parts if intent.asks_order(c)), question) if ordered else None
    return about, order, about or (order if order is not None else question)


def impossible_dates(
    question: str, operation: str, also: Sequence[str], typed: str = ""
) -> tuple[Unreal, ...]:
    """The dates of the sales asked for that do not exist. ``typed``: the Arabic question that
    ``question`` is the translation of; a translation may turn 31 June into a real day."""

    found = impossible(_parts(question, operation, also)[2])
    if not found and typed:
        about = intent.about_figures(typed) if operation in intent.DECISIONS else typed
        found = impossible(about)
    return found


def read(
    question: str,
    operation: str,
    also: Sequence[str],
    gaps: Sequence[str],
    vocab: an.Vocab,
    first: date,
    last: date,
    own: tuple[str, ...] = (),
) -> Reading:
    """The requests of ``question``. ``gaps``: what its words alone leave open
    (``intent.read_intent``); those that a request answers are closed."""

    open_ = set(gaps) & SALES_GAPS
    if (
        "register_receivables" in open_
        and operation not in intent.DECISIONS
        and only_owed(question)
    ):
        return Reading(gaps=frozenset({"register_receivables"}))
    deciding = operation in intent.DECISIONS
    about, order, text = _parts(question, operation, also)
    parts = asked.clauses(question)
    entities = _entities(question, vocab) if not deciding else ()
    held = [d for d, _ in entities]
    beside = any(held.count(d) > 1 for d in held)
    target = "target" in gaps
    change = (deciding or _moves(operation, also, question)) and not beside and not target
    ahead: tuple[Period, ...] = ()
    growth = order is not None and bool(_GROWN.search(dates.without(plain(order))))
    if growth:
        change = not beside  # "which region grew most in Q2": beside the quarter before it
    planned = order is not None and bool(_PLANNED.search(plain(order)))
    if planned:
        text = _AHEAD.sub(" ", plain(text))
    dated = dates.resolve(text, first, last, change)
    limited = not deciding and any(
        _UNDATED.search(plain(c)) for c in parts if intent.about_sales(plain(c), operation)
    )
    if dated is None or (limited and not dated.periods):
        return Reading(gaps=frozenset(open_ | {"periods"}))
    if planned and dated.periods and all(p.start > last for p in dated.periods):
        ahead, dated = dated.periods, dates.Asked()
    requests: list[SalesRequest] = []
    if operation != "ranking":
        clause = next((c for c in asked.clauses(about) if intent.about_sales(plain(c), operation)
                       and c != order), about)  # fmt: skip
        known = None if deciding else _TARGET_WORDS if target else frozenset()
        found = _figure(question, clause, vocab, own, dated, change, known)
        if isinstance(found, SalesRequest):
            requests.append(found)
            open_ -= {"sales_scope", "periods", "share"}
        else:
            open_ |= {found}
            open_ -= {"periods"}
    if order is not None:
        # "Did sales rise in June, and which region sold most": in June, not with May added.
        named = dated.periods[1:] if dated.before and not growth else dated.periods
        ranked = _order(question, order, vocab, own, named)
        if ranked is not None:
            requests.append(ranked)
            open_ -= {"grouped_sales"}
        elif change and len(dated.periods) != 2:
            open_ = (open_ - {"grouped_sales"}) | {"two_periods"}
        else:
            open_ |= {"grouped_sales"}
        if operation == "ranking":
            open_ -= {"sales_scope", "periods", "share"}
    return Reading(tuple(requests), frozenset(open_), dated, ahead, planned)


__all__ = [
    "SALES_GAPS",
    "Reading",
    "asked_number",
    "asks_debtors",
    "customer_hints",
    "impossible_dates",
    "only_owed",
    "read",
]
