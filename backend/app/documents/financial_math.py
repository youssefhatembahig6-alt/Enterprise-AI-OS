"""Evidence-bound arithmetic for document answers. No network FX lookups."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, DecimalException, localcontext

from app.documents.numeric import AR_NUM_TRANS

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

_SIGN = r"[-\u2212]"
_CELL = re.compile(
    rf"(?P<open>\()?\s*(?P<sign>{_SIGN})?\s*(?P<prefix>{_MONEY})?\s*(?P<after>{_SIGN})?\s*"
    rf"(?P<number>\d[\d.,\u00a0\u202f ]*)\s*(?P<suffix>{_MONEY}|%)?\s*(?P<close>\))?",
    re.I,
)
# What a cell says about how its column writes numbers: 1,234.56 or 1.234,56.
_POINT = re.compile(r"\d{1,3}(?:,\d{3})+\.\d+|\d{1,3}(?:,\d{3}){2,}|0\.\d+|\d+\.(?!\d{3}$)\d+")
_COMMA = re.compile(r"\d{1,3}(?:\.\d{3})+,\d+|\d{1,3}(?:\.\d{3}){2,}|0,\d+|\d+,(?!\d{3}$)\d+")


def column(cells: Sequence[str]) -> list[Figure]:
    """The amounts of one table column, in order. The column has to write its numbers in one
    way: "1.234" next to nothing that settles it could be a thousand or one and a bit, and
    then nothing may be added up."""

    parts = []
    for cell in cells:
        m = _CELL.fullmatch(" ".join(cell.translate(AR_NUM_TRANS).split()))
        if m is None or bool(m["open"]) != bool(m["close"]) or (m["sign"] and m["after"]):
            raise NotWorked("a cell is not one amount")
        if m["prefix"] and m["suffix"]:
            raise NotWorked("two units on one amount")
        parts.append((m, re.sub(r"[\s\u00a0\u202f]", "", m["number"])))
    points = any(_POINT.fullmatch(number) for _, number in parts)
    commas = any(_COMMA.fullmatch(number) for _, number in parts)
    if points and commas:
        raise NotWorked("the column writes its numbers in two ways")
    if not points and not commas and any("." in number for _, number in parts):
        raise NotWorked("the separators of the column are ambiguous")
    group, mark = (".", ",") if commas else (",", ".")
    out = []
    for m, number in parts:
        whole, _, rest = number.partition(mark)
        grouped = whole.split(group)
        if (
            (rest and not rest.isdigit())
            or not all(g.isdigit() for g in grouped)
            or (len(grouped) > 1 and not re.fullmatch(r"[1-9]\d{0,2}", grouped[0]))
            or any(len(g) != 3 for g in grouped[1:])
        ):
            raise NotWorked("a cell is not one amount")
        value = Decimal("".join(grouped) + ("." + rest if rest else ""))
        negative = bool(m["open"]) != bool(m["sign"] or m["after"])
        unit = _unit(m["prefix"] or m["suffix"] or "")
        out.append(Figure(value.copy_negate() if negative else value, unit))
    return out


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
