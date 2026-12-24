"""Evidence-bound arithmetic for document answers. No network FX lookups."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, DecimalException, localcontext

from app.documents.language import fold

OPERATIONS = ("add", "subtract", "multiply", "divide", "percent_change")
SCALES = {
    "thousand": 1000,
    "k": 1000,
    "million": 10**6,
    "m": 10**6,
    "mn": 10**6,
    "billion": 10**9,
    "bn": 10**9,
}
_CURRENCIES = {
    "$": "USD",
    "us$": "USD",
    "dollar": "USD",
    "€": "EUR",
    "euro": "EUR",
    "£": "GBP",
    "₹": "INR",
    "dirham": "AED",
    "riyal": "SAR",
    "egyptian pound": "EGP",
}
_CODE = r"(?:USD|EUR|GBP|EGP|AED|SAR|QAR|KWD|BHD|OMR|JOD|CAD|AUD|JPY|CHF|INR|CNY)"
CURRENCY_CODE = _CODE
_MONEY = rf"(?:US\$|[$€£₹]|{_CODE}|(?:dollar|euro|dirham|riyal|egyptian pound)s?\b)"
_COUNT = (
    r"(?:employees?|hires?|orders?|customers?|invoices?|items?|units?|months?|weeks?|"
    r"years?|days?|hours?|minutes?|people|users?|shipments?|products?|boxes|box|tickets?|"
    r"contracts?|accounts?|shares?|visits?|transactions?|staff|workers?|seats?|licenses?|"
    r"pieces?|requests?|projects?|clients?|departments?|offices?|stores?|kg|km)"
)
_FIGURE = re.compile(
    r"(?<![\w.])(?P<sign>[-\u2212+]?)"
    rf"(?:(?P<prefix>{_MONEY})\s*(?P<after>[-\u2212+]?))?"
    r"(?P<value>(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)(?![\d,]*\d)"
    rf"(?:\s*(?P<scale>{'|'.join(SCALES)})\b)?"
    rf"(?:\s*(?P<unit>percentage\s+points?\b|pp\b|%|percent\b|per\s+cent\b|{_MONEY}|-?{_COUNT}\b))?",
    re.I,
)
_RATE = re.compile(rf"\b1\s+({_CODE})\s*=\s*(\d+(?:\.\d+)?)\s+({_CODE})\b", re.I)


class NotWorked(ValueError):
    """A calculation cannot be supported by the available evidence."""


@dataclass(frozen=True)
class Figure:
    value: Decimal
    unit: str = ""

    @property
    def money(self) -> bool:
        return self.unit.isupper()


def _unit(raw: str) -> str:
    word = " ".join(raw.lower().lstrip("-").split())
    if word in {"%", "percent", "per cent"}:
        return "%"
    if word.startswith("percentage point") or word == "pp":
        return "pp"
    if re.fullmatch(_CODE, word, re.I):
        return word.upper()
    if word == "boxes":
        return "box"
    word = word.removesuffix("s")
    return _CURRENCIES.get(word, word)


def unit_of(raw: str) -> str:
    """The currency a text names ("US$", "dollars" and "USD" are one), or the unit itself."""

    return _unit(raw.strip())


_OTHER_COUNT = re.compile(r"\s*-?\s*([A-Za-z]{3,}s)\b")
_NON_COUNTS = frozenset(
    [
        "plus",
        "minus",
        "times",
        "equals",
        "represents",
        "makes",
        "costs",
        "gets",
        "gives",
        "versus",
        "was",
        "has",
        "totals",
        "shows",
        "means",
        "yields",
        "remains",
        "counts",
        "contains",
        "comes",
        "includes",
    ]
)


def figures(text: str) -> list[Figure]:
    """One scaled Decimal per occurrence. A displayed million cannot also count as one."""
    out = []
    text = text.replace("**", "")
    for match in _FIGURE.finditer(text):
        before, after = match["prefix"], match["unit"]
        tail = text[match.end() :]
        if (before and after) or (after and re.match(rf"\s*(?:{_MONEY}|%|pp\b)", tail, re.I)):
            raise NotWorked("conflicting units on a single figure")
        sign = match["sign"] + (match["after"] or "")
        if len(sign) > 1 or len(match["value"]) > 80:
            raise NotWorked("invalid amount")
        value = Decimal(match["value"].replace(",", ""))
        if sign in ("-", "\u2212"):
            value = value.copy_negate()
        if match["scale"]:
            with localcontext() as ctx:
                ctx.prec = 100
                value *= SCALES[match["scale"].lower()]
        unit = _unit(before or after or "")
        if not unit and (noun := _OTHER_COUNT.match(tail)) and noun[1].lower() not in _NON_COUNTS:
            unit = _unit(noun[1])
        out.append(Figure(value, unit))
    return out


def single(text: str) -> Figure:
    text = text.strip()
    match = _FIGURE.match(text)
    if not match:
        raise NotWorked("give one amount with its unit")
    if match.end() != len(text):
        suffix = _OTHER_COUNT.fullmatch(text[match.end() :])
        if not suffix or suffix[1].lower() in _NON_COUNTS or match["prefix"] or match["unit"]:
            raise NotWorked("give one amount with its unit")
    return figures(text)[0]


def supports(arg: str, evidence: list[Figure]) -> bool:
    item = single(arg)
    return any(
        item == x or (not item.unit and x.unit not in {"%", "pp"} and item.value == x.value)
        for x in evidence
    )


def _resolve(arg: str, evidence: list[Figure]) -> Figure:
    item = single(arg)
    if not supports(arg, evidence):
        raise NotWorked(f"{arg!r} is in neither the quote nor the question with that unit")
    if item.unit:
        return item
    units = {x.unit for x in evidence if x.value == item.value and x.unit}
    if len(units) > 1:
        raise NotWorked(f"ambiguous units for {arg!r}: specify the intended unit")
    return Figure(item.value, next(iter(units), ""))


def _rates(text: str) -> set[tuple[str, Decimal, str]]:
    return {(a.upper(), Decimal(rate), b.upper()) for a, rate, b in _RATE.findall(text)}


def _convert(items: list[Figure], target: str, quotes: list[str], sentence: str) -> list[Figure]:
    """Only explicit direct rates in document evidence, repeated in the answer."""
    if not target.isupper() or not all(x.money for x in items):
        raise NotWorked("incompatible units")
    rates = set().union(*(_rates(q) for q in quotes))
    result = []
    for item in items:
        if item.unit == target:
            result.append(item)
            continue
        choices = {r for r in rates if r[0] == item.unit and r[2] == target}
        if len(choices) != 1:
            raise NotWorked("a unique quoted exchange rate is required")
        rate = choices.pop()
        if rate[1] <= 0 or rate not in _rates(sentence):
            raise NotWorked("show the cited positive exchange rate")
        result.append(Figure(item.value * rate[1], target))
    return result


def _compute(op: str, items: list[Figure], given: Figure) -> Figure:
    a, b = items[:2]
    if op in ("add", "subtract"):
        if any(x.unit != a.unit for x in items):
            raise NotWorked("incompatible units")
        rest = sum((x.value for x in items[1:]), Decimal(0))
        if op == "add":
            return Figure(a.value + rest, a.unit)
        return Figure(a.value - rest, "pp" if a.unit == "%" else a.unit)
    if len(items) != 2:
        raise NotWorked(f"{op} takes exactly two arguments")
    if op == "percent_change":
        if a.unit != b.unit or a.value <= 0:
            raise NotWorked("relative change needs matching units and a positive baseline")
        return Figure((b.value - a.value) * 100 / a.value, "%")
    if "pp" in (a.unit, b.unit):
        raise NotWorked("percentage points are not a ratio")
    if op == "multiply":
        if a.unit == "%" or b.unit == "%":
            return Figure(a.value * b.value / 100, b.unit if a.unit == "%" else a.unit)
        if a.unit and b.unit and not (a.money ^ b.money):
            raise NotWorked("unsupported product of units")
        return Figure(a.value * b.value, a.unit if a.money else b.unit or a.unit)
    if b.value == 0:
        raise NotWorked("division by zero")
    if a.unit == b.unit:
        if given.unit == "%":
            return Figure(a.value * 100 / b.value, "%")
        return Figure(a.value / b.value)
    if b.unit == "%":
        return Figure(a.value * 100 / b.value, a.unit)
    if not b.unit or (a.money and not b.money):
        return Figure(a.value / b.value, a.unit)
    raise NotWorked("incompatible units for division")


def _matches(expected: Figure, shown: Figure) -> bool:
    if expected.unit != shown.unit:
        return False
    if expected.value == shown.value:
        return True
    # Do not accept a coarse integer approximation, or round a nonzero share away.
    if not shown.value or shown.value.same_quantum(Decimal(1)):
        return False
    return expected.value.quantize(shown.value, rounding=ROUND_HALF_UP) == shown.value


def rate_evidence(op: str, quote: str, sentence: str) -> bool:
    """A separately cited exchange rate must also appear in the working."""
    return op in ("add", "subtract") and bool(_rates(quote) & _rates(sentence))


_OPERATOR = re.compile(
    r"(?P<add>\bplus\b|\s\+\s)|(?P<subtract>\bminus\b|\s[-\u2212]\s)|"
    r"(?P<multiply>\btimes\b|\bmultiplied by\b|[\u00d7*])|"
    r"(?P<divide>\bdivided by\b|÷|(?<=\d)/(?=\d)|\s/\s)",
    re.I,
)


def _explanation(op: str, items: list[Figure], result: Figure, text: str) -> None:
    """Check explicit arithmetic wording even if the right numbers occur elsewhere."""
    text = _RATE.sub("", text.replace("**", ""))
    for symbol in _OPERATOR.finditer(text):
        left, right = figures(text[: symbol.start()]), figures(text[symbol.end() :])
        if not left or not right:
            continue
        if symbol.lastgroup != op:
            raise NotWorked("the displayed operation differs from the calculation")
        if op in ("divide", "subtract") and len(items) == 2 and [left[-1], right[0]] != items:
            raise NotWorked("the operands are reversed or unsupported")
    if op == "divide" and items[0].money and items[1].unit and result.money:
        for label in re.findall(rf"\b(?:per|a|each)\s+({_COUNT})\b", text, re.I):
            if _unit(label) != items[1].unit:
                raise NotWorked("the displayed rate uses a different denominator")
    if (
        op == "divide"
        and result.unit == "%"
        and re.search(
            r"\b(?:relative change|percent(?:age)? change|growth|increase|decrease)\b", text, re.I
        )
    ):
        raise NotWorked("use percent_change for relative change, not a share")
    if op == "percent_change":
        if result.value > 0 and re.search(r"\b(?:fell|decreased|declined)\b", text, re.I):
            raise NotWorked("the direction of change is wrong")
        if result.value < 0 and re.search(r"\b(?:rose|increased|grew)\b", text, re.I):
            raise NotWorked("the direction of change is wrong")


def _validate_display(
    items: list[Figure], result: Figure, sentence: str, evidence: list[Figure]
) -> None:
    remaining = figures(_RATE.sub("", sentence))
    for item in items:
        if item not in remaining:
            if item.unit and any(x.value == item.value for x in remaining):
                raise NotWorked(f"{item.value} counts {item.unit} in the source; keep its unit")
            raise NotWorked(f"the sentence does not show {item.value} with its unit")
        remaining.remove(item)
    # The result must be a separate occurrence even when it equals one operand.
    matches = [x for x in remaining if _matches(result, x)]
    if not matches:
        raise NotWorked("the sentence does not give the worked-out figure with the correct unit")
    for other in remaining:
        if other not in matches and (other not in evidence or other.value == result.value):
            raise NotWorked(f"number {other.value:f} is in neither the quote nor the question")


def verify(
    op: str, args: list[str], given: str, sentence: str, quotes: list[str], question: str
) -> tuple[Figure, str]:
    """Retain full precision through computation. Only compare at the stated precision."""
    try:
        with localcontext() as ctx:
            ctx.prec = 200
            return _verify(op, args, given, sentence, quotes, question)
    except DecimalException as exc:
        raise NotWorked("invalid financial precision") from exc


def _verify(
    op: str, args: list[str], given: str, sentence: str, quotes: list[str], question: str
) -> tuple[Figure, str]:
    if op not in OPERATIONS:
        raise NotWorked("unsupported operation")
    if len(args) < 2:
        raise NotWorked("arithmetic takes at least two arguments")
    evidence = [x for s in [*quotes, question] for x in figures(_RATE.sub("", s))]
    items = [_resolve(arg, evidence) for arg in args]
    shown = single(given)
    operands = items
    if op in ("add", "subtract") and len({x.unit for x in items}) > 1:
        operands = _convert(items, shown.unit, quotes, sentence)
    result = _compute(op, operands, shown)
    if _rates(sentence) - set().union(*(_rates(q) for q in quotes)):
        raise NotWorked("exchange rate is not cited")
    # A JSON numeric result can omit a currency/count label. The displayed text cannot.
    label = shown.unit or (result.unit if result.unit not in ("%", "pp") else "")
    try:
        if not _matches(result, Figure(shown.value, label)):
            raise NotWorked(f"the result is {result.value:f} {result.unit}, not {given}")
        _validate_display(items, result, sentence, figures(quotes[0]) + figures(question))
        _explanation(op, items, result, sentence)
    except NotWorked:
        if op != "add" or result.unit != "%":
            raise
        # Preserve the existing safe repair for a sum of percentages.
        sentence = " plus ".join(f"{x.value:f}%" for x in items) + f" is {result.value:f}%."
    return result, sentence


# -- one column of a table -------------------------------------------------------------------

_MORE = "(?:ات|\u0627)?"  # دولارات, دولارا
# The currencies a table names, over folded text. The first that fits is the one meant, so a
# longer name stands before the shorter one in it, and None is money that has no code here.
_NAMED: tuple[tuple[str, str | None], ...] = (
    (r"(?:ca|c)\$|canadian dollars?", "CAD"),
    (r"(?:au|a)\$|australian dollars?", "AUD"),
    (r"(?:hk|nz|sg|s|nt|r)\$|(?:hong kong|new zealand|singapore|taiwan) dollars?", None),
    (r"(?:us )?cents?|pence|pennies|piast(?:re|er)s?|fils|halalas?|قرش|قروش|هلله|هللات|فلس", None),
    (rf"us ?\$|usd|\$|(?:u\.?s\.? |american )?dollars?|دولار{_MORE}(?: امريكي)?", "USD"),
    (r"eur|euros?|€|يورو", "EUR"),
    (r"e£|egp|egyptian pounds?", "EGP"),
    (rf"gbp|£|british pounds?|(?:pounds? )?sterling|جنيه{_MORE} استرليني", "GBP"),
    (rf"جنيه{_MORE}(?: مصري)?", "EGP"),
    (rf"qar|qatari riyals?|ريال{_MORE} قطري", "QAR"),
    (rf"omr|omani rials?|ريال{_MORE} عماني", "OMR"),
    (rf"(?:yemeni|iranian) rials?|ريال{_MORE} (?:يمني|ايراني)", None),
    (rf"sar|(?:saudi )?(?:riyals?|rials?)|ريال{_MORE}(?: سعودي)?", "SAR"),
    (r"moroccan dirhams?|(?:درهم|دراهم) مغربي\w*", None),
    (r"aed|(?:uae |emirati )?dirhams?|(?:درهم|دراهم)(?: اماراتي)?", "AED"),
    (rf"kwd|kuwaiti dinars?|دينار{_MORE} كويتي", "KWD"),
    (rf"bhd|bahraini dinars?|دينار{_MORE} بحريني", "BHD"),
    (rf"jod|jordanian dinars?|دينار{_MORE} اردني", "JOD"),
    (rf"dinars?|دينار{_MORE}", None),
    (r"₹|inr|(?:indian )?rupees?", "INR"),
    (r"cad|aud|jpy|chf|cny", ""),  # the word itself
)
_CURRENCY = "(?:" + "|".join(pattern for pattern, _ in _NAMED) + ")"
# "ر.س", "ج.م", "LE": read before the text is folded, which would make "le" of any "Le" and one
# letter of the last letters of the Emirates and Jordan.
_SHORT_AR = {
    **{"ج.م": "جنيه مصري", "ر.س": "ريال سعودي", "د.إ": "درهم اماراتي", "ر.ق": "ريال قطري"},
    **{"ر.ع": "ريال عماني", "د.ك": "دينار كويتي", "د.ب": "دينار بحريني", "د.أ": "دينار اردني"},
}
_SHORT = re.compile(
    r"(?<![\w.])(?:(?P<pound>L\.?E\.?)|(?P<a>[جرد])\s?\.\s?(?P<b>[مسإقعكبأ])\.?)(?!\w)"
)


def _fold(text: str, *, marks: bool = True) -> str:
    """``fold``, with the short names of currencies written out."""

    def name(m: re.Match[str]) -> str:
        return "EGP" if m["pound"] else _SHORT_AR.get(f"{m['a']}.{m['b']}", m.group(0))

    return fold(_SHORT.sub(name, text), marks=marks)


_SCALES_NAMED: tuple[tuple[str, int], ...] = (
    (r"thousands?|k|['\u2019]?000['\u2019]?s?|الفا?|الاف", 1000),
    (r"millions?|mn|mm|m|ملايين|مليون", 10**6),
    (r"billions?|bn|مليارات|مليار", 10**9),
    (r"hundreds?|مئات", 100),
    (r"lakhs?", 10**5),
    (r"crores?", 10**7),
)
_SCALE = "(?:" + "|".join(pattern for pattern, _ in _SCALES_NAMED) + ")"
# "USD thousands", "$000s", "kUSD", "x 1,000", "بالألف دولار". A letter alone ("m") is a scale
# only beside a currency; otherwise it could be metres.
_JOINED = r"(?:ب(?:ال)?|لل|ال)?"
_MEASURE = re.compile(
    rf"(?<![a-z\u0621-\u064a])(?P<before>k|mn|mm|m|bn)?{_JOINED}(?P<currency>{_CURRENCY})"
    r"(?P<after>k|mn|mm|m|bn|['\u2019]?000['\u2019]?s?)?(?![a-z\u0621-\u064a\d])"
    rf"|(?<![\w,.]){_JOINED}(?P<scale>{_SCALE})(?!\w)"
    r"|(?<![\w,.])(?P<times>[x\u00d7*]\s*)?1[,.]?000(?P<more>[,.]?000)?(?P<plural>['\u2019]?s)?(?!\w)"
)
_LETTER_SCALES = frozenset({"k", "m", "mm", "mn", "bn"})


def _named(word: str) -> str:
    for pattern, code in _NAMED:
        if re.fullmatch(pattern, word):
            if code is None:
                break
            return code or word.upper()
    raise NotWorked("a currency is not clear")


def _factor(word: str) -> int:
    return next(value for pattern, value in _SCALES_NAMED if re.fullmatch(pattern, word))


def measure(text: str) -> tuple[str, int]:
    """The currency a header names and what its amounts are multiplied by: ("USD", 1000) for
    "Cost (USD thousands)" and ("", 1) for "Cost". ``NotWorked`` when it names two of them,
    or one that is not clear."""

    folded = " ".join(_fold(text).split())
    units: set[str] = set()
    factors: set[int] = set()
    letters: set[int] = set()
    for m in _MEASURE.finditer(folded):
        if m["currency"]:
            units.add(_named(m["currency"]))
            factors |= {_factor(w) for w in (m["before"], m["after"]) if w}
        elif m["scale"] in _LETTER_SCALES:
            letters.add(_factor(m["scale"]))
        elif m["scale"]:
            # "a grant of 2 million USD" is an amount and no scale.
            if not re.search(r"\d\s*$", folded[: m.start()]):
                factors.add(_factor(m["scale"]))
        elif (
            m["times"]
            or m["plural"]
            or re.search(rf"{_CURRENCY}\s*$", folded[: m.start()])
            or re.match(rf"\s*{_JOINED}{_CURRENCY}", folded[m.end() :])
        ):
            factors.add(10**6 if m["more"] else 1000)
    if letters and not units:
        raise NotWorked("a unit is not clear")
    factors |= letters
    if len(units) > 1 or len(factors) > 1:
        raise NotWorked("two units are named")
    return next(iter(units), ""), next(iter(factors), 1)


def without_measure(text: str) -> str:
    """The text without the currencies and scales it names."""

    return _MEASURE.sub(" ", _fold(text))


# "All figures in USD thousands", "Amounts: EGP", "(in thousands)", "المبالغ بالألف جنيه".
_DECLARES = re.compile(
    r"(?:(?<!\w)(?:in|figures|amounts|values|prices|costs|currency|units?|are|is|المبالغ|الارقام"
    r"|القيم|الاسعار|التكاليف|العمله|الوحده)\s*[:=]?|\(|^)\s*(?=(?P<rest>[^.;)،]{1,40}))"
)


def declared(text: str) -> tuple[str, int]:
    """The ``measure`` that a line above a table gives for its amounts, or ("", 1). A line
    that only mentions money ("bought from the 2 million USD grant") declares nothing."""

    folded = " ".join(_fold(text).split())
    found = {
        measure(m["rest"])
        for m in _DECLARES.finditer(folded)
        if _MEASURE.match(m["rest"])  # right after the word that announces it
    } - {("", 1)}
    if len(found) > 1:
        raise NotWorked("two units are named")
    return next(iter(found), ("", 1))


def names_money(text: str) -> bool:
    """Whether a text names any currency at all."""

    return re.search(rf"(?<!\w){_JOINED}{_CURRENCY}(?!\w)", _fold(text)) is not None


_SIGN = r"[-\u2212]"
_CELL = re.compile(
    rf"(?:(?P<outside>{_CURRENCY})\s*(?=\())?"
    rf"(?P<open>\()?\s*(?P<sign>{_SIGN})?\s*(?P<prefix>{_CURRENCY})?\s*(?P<after>{_SIGN})?\s*"
    r"(?P<number>\d(?:[\d.,\u066b\u066c ]*\d)?)"
    rf"\s*(?P<suffix>{_CURRENCY}|%|\u066a)?\s*(?P<close>\))?"
)
# What a cell says about how its column writes numbers: 1,234.56 or 1.234,56.
_POINT = re.compile(r"\d{1,3}(?:,\d{3})+\.\d+|\d{1,3}(?:,\d{3}){2,}|0\.\d+|\d+\.(?!\d{3}$)\d+")
_COMMA = re.compile(r"\d{1,3}(?:\.\d{3})+,\d+|\d{1,3}(?:\.\d{3}){2,}|0,\d+|\d+,(?!\d{3}$)\d+")
_ARABIC_POINT, _ARABIC_GROUP = "\u066b", "\u066c"


def _marks(number: str) -> tuple[str, str] | None:
    """The grouping and the decimal mark that a number settles on its own, or None: a space
    and the Arabic marks have one meaning, whatever the rest of the column does."""

    others = {c for c in number if c in ".,"}
    if _ARABIC_GROUP in number:
        return _ARABIC_GROUP, _ARABIC_POINT if _ARABIC_POINT in number else "."
    if _ARABIC_POINT in number:
        return next(iter(others), ","), _ARABIC_POINT
    if " " in number:
        return " ", next(iter(others), ".")
    return None


def _read(number: str, group: str, mark: str) -> Decimal:
    """The value of a number written with these marks, digit by digit. Anything that is not
    a whole number in threes, or without grouping, with one decimal part is refused."""

    whole, found, rest = number.partition(mark)
    parts = whole.split(group)
    if (
        not all(re.fullmatch(r"[0-9]+", part) for part in parts)
        or (found and not re.fullmatch(r"[0-9]+", rest))
        or (len(parts) > 1 and not re.fullmatch(r"[1-9][0-9]{0,2}", parts[0]))
        or any(len(part) != 3 for part in parts[1:])
    ):
        raise NotWorked("a cell is not one amount")
    return Decimal("".join(parts) + (f".{rest}" if rest else ""))


def column(cells: Sequence[str]) -> list[Figure]:
    """The amounts of one table column, in order. The column has to write its numbers in one
    way: "1.234" next to nothing that settles it could be a thousand or one and a bit, and
    then nothing may be added up. A minus and brackets both make an amount negative, also
    together, and a space only groups thousands."""

    parts = []
    for cell in cells:
        # A space of another kind is a space; two in a row are no grouping.
        plain = re.sub(r"[\u00a0\u2009\u202f]", " ", _fold(cell.strip(), marks=False))
        m = _CELL.fullmatch(plain)
        if (
            m is None
            or bool(m["open"]) != bool(m["close"])
            or (m["sign"] and m["after"])
            or sum(bool(m[name]) for name in ("outside", "prefix", "suffix")) > 1
        ):
            raise NotWorked("a cell is not one amount")
        parts.append((m, m["number"]))
    free = [number for _, number in parts if _marks(number) is None]
    # "1 234,50" settles the others too: its comma is a decimal mark.
    free += [n.replace(" ", "") for _, n in parts if " " in n and _ARABIC_GROUP not in n]
    points = any(_POINT.fullmatch(number) for number in free)
    commas = any(_COMMA.fullmatch(number) for number in free)
    if points and commas:
        raise NotWorked("the column writes its numbers in two ways")
    if not points and not commas and any(n for n in free if "." in n and _marks(n) is None):
        raise NotWorked("the separators of the column are ambiguous")
    usual = (".", ",") if commas else (",", ".")
    out = []
    for m, number in parts:
        value = _read(number, *(_marks(number) or usual))
        negative = bool(m["open"] or m["sign"] or m["after"])
        raw = m["outside"] or m["prefix"] or m["suffix"] or ""
        unit = "%" if raw in ("%", "\u066a") else _named(raw) if raw else ""
        out.append(Figure(value.copy_negate() if negative else value, unit))
    return out


_DIGITS_ONLY = re.compile(
    r"[(\s+\-\u2212]*\d(?:[\d\s.,'\u2019\u066b\u066c]|(?<!\d)[-\u2212]|[-\u2212](?!\d))*[)\s]*(?:[cd]r\.?)?"
)


def meant_as_number(cell: str) -> bool:
    """Whether a cell holds only digits, signs, separators and a currency, so that it stands
    for an amount also when it is not a sound one: "1 2", "1,23,456", "10-", "10.00 CR"."""

    bare = re.sub(_CURRENCY, " ", _fold(cell, marks=False)).strip()
    return _DIGITS_ONLY.fullmatch(bare) is not None


def scaled(value: Decimal, factor: int, *, back: bool = False) -> Decimal:
    """The amount times ``factor`` (a power of ten), or divided by it again, digit for digit:
    5.5 thousand is 5500 and not 5500.0."""

    places = len(str(factor)) - 1
    with localcontext() as context:
        context.prec = 60
        return value.scaleb(-places if back else places)


def total(values: Sequence[Decimal]) -> Decimal:
    """The exact sum, with as many decimals as the most precise amount."""

    with localcontext() as context:
        context.prec = 60
        return sum(values, Decimal(0))


def grouped(value: Decimal) -> str:
    """ "26,570.84": thousands separated, every decimal kept, and two for a broken amount."""

    exponent = value.as_tuple().exponent
    places = -exponent if isinstance(exponent, int) and exponent < 0 else 0
    return f"{value:,.{max(places, 2) if places else 0}f}"
