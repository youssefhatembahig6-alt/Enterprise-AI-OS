"""The fixed sales questions the report understands beyond one total, and their answers.

``app.chat.understanding`` writes these sentences after checking the model's reading, and
``app.reporting.router`` reads them back, so what a report means is still decided by rules:

* ``What were fulfilled sales in P?`` (also half years, years and other whole months);
* ``What were fulfilled sales in P compared with P?``;
* ``What was the average order value in P?``;
* ``Were fulfilled sales 90 million in P?`` (an amount the employee stated).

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

Form = Literal["total", "compare", "average", "check"]
Measure = Literal["net", "gross", "orders"]

A_YEAR_EARLIER = "the same period a year earlier"


@dataclass(frozen=True, slots=True)
class Claim:
    """An amount the employee stated, as written: "90 million" means to the nearest million."""

    text: str
    value: Decimal
    step: Decimal
    measure: Measure | None = None

    def fits(self, actual: Decimal) -> bool:
        return abs(actual - self.value) * 2 <= self.step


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
        if self.form == "check" and self.claim:
            if self.claim.measure == "orders":
                return f"Were there {self.claim.text} fulfilled orders in {first}?"
            kind = f"{self.claim.measure} " if self.claim.measure else ""
            return f"Were {kind}fulfilled sales {self.claim.text} in {first}?"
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


_FORMS: tuple[tuple[Form, re.Pattern[str]], ...] = (
    (
        "compare",
        re.compile(r"What were fulfilled sales in (.+?) compared with (.+?)\?", re.I),
    ),
    ("total", re.compile(r"What were fulfilled sales in (.+?)\?", re.I)),
    ("average", re.compile(r"What was the average order value in (.+?)\?", re.I)),
)
_CHECK_SALES = re.compile(rf"Were (?:(net|gross) )?fulfilled sales ({_AMOUNT}) in (.+?)\?", re.I)
_CHECK_ORDERS = re.compile(rf"Were there ({_AMOUNT}) fulfilled orders in (.+?)\?", re.I)


def read_fixed(question: str) -> Asked | None:
    """The fixed question this is, exactly, or None."""

    for form, pattern in _FORMS:
        if match := pattern.fullmatch(question):
            return Asked(form, match.groups())
    if match := _CHECK_SALES.fullmatch(question):
        measure, written, period = match.group(1), match.group(2), match.group(5)
        kind: Measure | None = None
        if measure:
            kind = "net" if measure.lower() == "net" else "gross"
        return Asked("check", (period,), _claim(written, kind))
    if match := _CHECK_ORDERS.fullmatch(question):
        return Asked("check", (match.group(4),), _claim(match.group(1), "orders"))
    return None


def _claim(written: str, measure: Measure | None) -> Claim:
    (found,) = amounts(written)
    return Claim(found.text, found.value, found.step, measure)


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
    lengths = _months(a.intent.period), _months(b.intent.period)
    if lengths[0] != lengths[1]:
        out.append(
            (
                f"The two periods are not equally long: {lengths[0]} and {lengths[1]} months.",
                [],
            )
        )
    return out


__all__ = [
    "A_YEAR_EARLIER",
    "Asked",
    "Claim",
    "Section",
    "amounts",
    "calculated_sentences",
    "check_claim",
    "read_fixed",
]
