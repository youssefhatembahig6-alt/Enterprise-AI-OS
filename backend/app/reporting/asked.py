"""The fixed sales questions the report understands beyond one total, and their answers.

``app.chat.understanding`` writes these sentences after checking the model's reading, and
``app.reporting.router`` reads them back, so what a report means is still decided by rules:

* ``What were fulfilled sales in P?`` (also half years, years and other whole months);
* ``What were fulfilled sales in P compared with P?``;
* ``What was the average order value in P?``;
* ``Were fulfilled sales 90 million in P?`` (an amount the employee stated);
* ``Were fulfilled sales over 5 million in P?`` (or ``under``: a limit, not an amount);
* ``Was P the best month for fulfilled sales?``: the report cannot rank months, so the answer
  says so and gives that month's verified total (``unranked``).

Every figure comes from one verified query per period. The sentences that compare, divide or
confirm are calculated here from those verified figures, with exact decimals; no model writes
them.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Literal

from app.reporting.contracts import Period, SalesReportIntent
from app.reporting.prompts import format_money

Form = Literal["total", "compare", "average", "check", "unranked"]
Measure = Literal["net", "gross", "orders"]
Direction = Literal["about", "over", "under"]

A_YEAR_EARLIER = "the same period a year earlier"


@dataclass(frozen=True, slots=True)
class Claim:
    """An amount the employee stated, as written: "90 million" means to the nearest million."""

    text: str
    value: Decimal
    step: Decimal
    measure: Measure | None = None
    direction: Direction = "about"  # "over 5 million" is a limit, not "about 5 million"

    def fits(self, actual: Decimal) -> bool:
        if self.direction == "over":
            return actual > self.value
        if self.direction == "under":
            return actual < self.value
        return abs(actual - self.value) * 2 <= self.step

    @property
    def written(self) -> str:
        return self.text if self.direction == "about" else f"{self.direction} {self.text}"


@dataclass(frozen=True, slots=True)
class Asked:
    form: Form
    periods: tuple[str, ...]  # as written: "Q1 2026", "the latest full quarter"
    claim: Claim | None = None

    def question(self) -> str:
        first = self.periods[0]
        if self.form == "compare":
            return f"What were fulfilled sales in {first} compared with {self.periods[1]}?"
        if self.form == "average":
            return f"What was the average order value in {first}?"
        if self.form == "unranked":
            return f"Was {first} the best month for fulfilled sales?"
        if self.form == "check" and self.claim:
            if self.claim.measure == "orders":
                return f"Were there {self.claim.written} fulfilled orders in {first}?"
            kind = f"{self.claim.measure} " if self.claim.measure else ""
            return f"Were {kind}fulfilled sales {self.claim.written} in {first}?"
        return f"What were fulfilled sales in {first}?"


_SCALES = {
    **{"k": 3, "thousand": 3, "m": 6, "mn": 6, "million": 6},
    **{"b": 9, "bn": 9, "billion": 9},
}
# Scale words as employees type them too: "milion", "millon", "bilion", "thousnd".
_SCALE_WORD = r"th?ou?sa?nd|mil{1,3}i{0,2}l{0,2}i?ons?|bil{1,3}i{0,2}l{0,2}i?ons?|mn|bn|[kmb]"
_AMOUNT = (
    r"(?<![\w.,])(\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)"
    rf"(?:\s*({_SCALE_WORD})(?![a-z]))?(?![\w%]|[.,]\d)"
)
_AMOUNTS = re.compile(_AMOUNT, re.I)


def _zeros(scale: str) -> int:
    word = scale.lower()
    return _SCALES.get(word) or {"t": 3, "m": 6, "b": 9}[word[0]]


def amounts(text: str) -> list[Claim]:
    """The amounts written in the text, with the precision each was written to."""

    found = []
    for number, scale in _AMOUNTS.findall(text):
        digits = number.replace(",", "")
        zeros = _zeros(scale) if scale else 0
        step = Decimal(1).scaleb(zeros - len(digits.partition(".")[2]))
        if not scale and "." not in digits:  # 81000000 is as rough as "81 million"
            trailing = len(digits) - len(digits.rstrip("0"))
            step = Decimal(1).scaleb(max(0, min(trailing, len(digits) - 2)))
        word = next(w for w, z in _SCALES.items() if z == zeros and len(w) > 2) if scale else ""
        text_ = f"{number} {word}".strip()
        found.append(Claim(text_, Decimal(digits).scaleb(zeros), step))
    return found


def amount_starts(text: str) -> list[tuple[int, Decimal]]:
    """Where each written amount starts, with its value (for the words before it)."""

    return [(m.start(), amounts(m.group(0))[0].value) for m in _AMOUNTS.finditer(text)]


_FORMS: tuple[tuple[Form, re.Pattern[str]], ...] = (
    (
        "compare",
        re.compile(r"What were fulfilled sales in (.+?) compared with (.+?)\?", re.I),
    ),
    ("total", re.compile(r"What were fulfilled sales in (.+?)\?", re.I)),
    ("average", re.compile(r"What was the average order value in (.+?)\?", re.I)),
    ("unranked", re.compile(r"Was (.+?) the best month for fulfilled sales\?", re.I)),
)
_CHECK_SALES = re.compile(
    rf"Were (?:(net|gross) )?fulfilled sales (?:(over|under) )?({_AMOUNT}) in (.+?)\?", re.I
)
_CHECK_ORDERS = re.compile(
    rf"Were there (?:(over|under) )?({_AMOUNT}) fulfilled orders in (.+?)\?", re.I
)


def read_fixed(question: str) -> Asked | None:
    """The fixed question this is, exactly, or None."""

    for form, pattern in _FORMS:
        if match := pattern.fullmatch(question):
            return Asked(form, match.groups())
    if match := _CHECK_SALES.fullmatch(question):
        measure, way, written, period = match.group(1, 2, 3, 6)
        kind: Measure | None = None
        if measure:
            kind = "net" if measure.lower() == "net" else "gross"
        return Asked("check", (period,), _claim(written, kind, way))
    if match := _CHECK_ORDERS.fullmatch(question):
        way, written, period = match.group(1, 2, 5)
        return Asked("check", (period,), _claim(written, "orders", way))
    return None


def _claim(written: str, measure: Measure | None, way: str | None = None) -> Claim:
    (found,) = amounts(written)
    direction: Direction = "over" if way and way.lower() == "over" else "about"
    if way and way.lower() == "under":
        direction = "under"
    return Claim(found.text, found.value, found.step, measure, direction)


# -- calculated answers --------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Section:
    """One period with its verified row and the evidence that holds it."""

    intent: SalesReportIntent
    row: dict[str, Any]
    evidence_id: str
    evidence_sha256: str

    @property
    def label(self) -> str:
        return self.intent.period.label

    def amount(self, column: str) -> Decimal:
        return Decimal(str(self.row[column]))

    @property
    def average(self) -> dict[str, Decimal]:
        orders = self.amount("order_count")
        return {c: self.amount(c) / orders for c in ("net_sales", "gross_sales")}


Cite = tuple[int, str]  # (section, column)
Money = Callable[[Decimal], str]


def _money(currency: str) -> Money:
    def show(value: Decimal) -> str:
        cents = value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        return f"{currency} {format_money(str(cents))}"

    return show


def _percent(part: Decimal, of: Decimal) -> str:
    return f"{(part / of * 100).quantize(Decimal('0.1'), rounding=ROUND_HALF_UP):,}%"


def _months(period: Period) -> int:
    return 12 * (period.end.year - period.start.year) + period.end.month - period.start.month + 1


def _days(period: Period) -> int:
    return (period.end - period.start).days + 1


def _tax(column: str) -> str:
    return "without tax" if column == "net_sales" else "with tax"


@dataclass(frozen=True, slots=True)
class Checked:
    """Whether a stated amount is right, and the verified figure it was compared with."""

    right: bool
    column: str
    actual: Decimal
    difference: Decimal


def check_claim(claim: Claim, section: Section) -> Checked:
    columns = {
        "net": ("net_sales",),
        "gross": ("gross_sales",),
        "orders": ("order_count",),
        None: ("net_sales", "gross_sales"),
    }[claim.measure]
    if claim.measure == "orders" and claim.text.replace(",", "").isdigit():
        claim = replace(claim, step=Decimal(1))  # 291 orders are not "290 orders"
    if claim.direction != "about":
        columns = columns[:1]  # a limit is checked on one figure: net unless they said gross
    for column in columns:
        if claim.fits(section.amount(column)):
            return Checked(True, column, section.amount(column), Decimal(0))
    actual = section.amount(columns[0])
    return Checked(False, columns[0], actual, actual - claim.value)


def calculated_sentences(
    form: Form, claim: Claim | None, sections: Sequence[Section]
) -> list[tuple[str, list[Cite]]]:
    """The direct answer to a comparison, an average or "is that right?", from the rows."""

    first = sections[0]
    money = _money(first.intent.currency)
    net, gross, orders = "net_sales", "gross_sales", "order_count"
    if form == "compare":
        return _compared(first, sections[1], money)
    if form == "unranked":
        return [
            (
                f"The sales report can\u2019t rank months, so I can\u2019t say whether "
                f"{first.label} was the best month.",
                [],
            ),
            (
                f"Net sales (without tax) in {first.label} were {money(first.amount(net))}, or "
                f"{money(first.amount(gross))} with tax, from {int(first.amount(orders)):,} "
                "fulfilled orders.",
                [(0, net), (0, gross), (0, orders)],
            ),
        ]
    if form == "average":
        average = first.average
        return [
            (
                f"The average fulfilled order in {first.label} was worth {money(average[net])} "
                f"without tax, or {money(average[gross])} with tax (rounded to the cent).",
                [(0, net), (0, gross), (0, orders)],
            ),
            (
                f"That is net sales of {money(first.amount(net))} divided by "
                f"{int(first.amount(orders)):,} orders.",
                [(0, net), (0, orders)],
            ),
        ]
    if form != "check" or claim is None:
        return []
    checked = check_claim(claim, first)
    if claim.direction != "about":
        return _limit(claim, checked, first, money)
    if checked.column == orders:
        counted = f"There were {int(checked.actual):,} fulfilled orders in {first.label}"
        if checked.right:
            return [(f"Yes. {counted}.", [(0, orders)])]
        return [(f"No. {counted}, not {claim.text}.", [(0, orders)])]
    name = "Net" if checked.column == net else "Gross"
    said = f"{name} sales ({_tax(checked.column)}) in {first.label} were {money(checked.actual)}"
    if checked.right:
        about = "" if checked.actual == claim.value else f", which rounds to {claim.text}"
        return [(f"Yes. {said}{about}.", [(0, checked.column)])]
    more = "more" if checked.difference > 0 else "less"
    other = gross if checked.column == net else net
    return [
        (
            f"No. {said}, not {claim.text}: {money(abs(checked.difference))} {more}.",
            [(0, checked.column)],
        ),
        (
            f"{'Gross' if other == gross else 'Net'} sales ({_tax(other)}) were "
            f"{money(first.amount(other))}.",
            [(0, other)],
        ),
    ]


def _limit(
    claim: Claim, checked: Checked, first: Section, money: Money
) -> list[tuple[str, list[Cite]]]:
    """ "Were sales over 5 million?": Yes or No by the limit, and by how much."""

    answer = "Yes" if checked.right else "No"
    gap = abs(checked.actual - claim.value)
    side = "above" if checked.actual > claim.value else "below"
    if checked.column == "order_count":
        count = int(checked.actual)
        where = "exactly" if gap == 0 else f"{int(gap):,} {side}"
        return [
            (
                f"{answer}. There were {count:,} fulfilled orders in {first.label}: "
                f"{where} {claim.text}.",
                [(0, "order_count")],
            )
        ]
    name = "Net" if checked.column == "net_sales" else "Gross"
    where = f"exactly {claim.text}" if gap == 0 else f"{money(gap)} {side} {claim.text}"
    other = "gross_sales" if checked.column == "net_sales" else "net_sales"
    return [
        (
            f"{answer}. {name} sales ({_tax(checked.column)}) in {first.label} were "
            f"{money(checked.actual)}: {where}.",
            [(0, checked.column)],
        ),
        (
            f"{'Gross' if other == 'gross_sales' else 'Net'} sales ({_tax(other)}) were "
            f"{money(first.amount(other))}.",
            [(0, other)],
        ),
    ]


def _compared(a: Section, b: Section, money: Money) -> list[tuple[str, list[Cite]]]:
    net, gross, orders = "net_sales", "gross_sales", "order_count"
    cites: list[Cite] = [(0, net), (1, net)]
    difference = a.amount(net) - b.amount(net)
    if difference == 0:
        out = [
            (
                f"Net sales were the same in {a.label} and {b.label}: {money(a.amount(net))}.",
                cites,
            )
        ]
    else:
        high, low = (a, b) if difference > 0 else (b, a)
        share = f" ({_percent(abs(difference), low.amount(net))} more)" if low.amount(net) else ""
        out = [
            (
                f"Net sales were higher in {high.label} than in {low.label}, by "
                f"{money(abs(difference))}{share}: {money(high.amount(net))} against "
                f"{money(low.amount(net))}.",
                cites,
            )
        ]
    out.append(
        (
            f"With tax, {a.label} had {money(a.amount(gross))} and {b.label} "
            f"{money(b.amount(gross))}, from {int(a.amount(orders)):,} and "
            f"{int(b.amount(orders)):,} fulfilled orders.",
            [(0, gross), (1, gross), (0, orders), (1, orders)],
        )
    )
    unit = "days" if "days" in (a.intent.period.kind, b.intent.period.kind) else "months"
    length = _days if unit == "days" else _months
    lengths = length(a.intent.period), length(b.intent.period)
    if lengths[0] != lengths[1]:
        out.append(
            (
                f"The two periods are not equally long: {lengths[0]} and {lengths[1]} {unit}.",
                [],
            )
        )
    return out


__all__ = [
    "A_YEAR_EARLIER",
    "Asked",
    "Claim",
    "Section",
    "amount_starts",
    "amounts",
    "calculated_sentences",
    "check_claim",
    "read_fixed",
]
