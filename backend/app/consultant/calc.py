"""Deterministic business calculations for the consultant (``Decimal`` only).

Every function returns a ``Calculation`` that keeps its inputs (each with its value, unit
and the evidence or assumption it came from), the formula in words, the rounding rule and
the result. A model never does this arithmetic, and a model's number is never an input.

Money is only combined in one currency. ``CurrencyMismatch`` is raised otherwise: there is
no verified conversion rule, so amounts in different currencies are reported side by side.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import date
from decimal import ROUND_HALF_EVEN, ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Literal

MONEY_PLACES = Decimal("0.01")
PERCENT_PLACES = Decimal("0.1")
ROUNDING = "half-even to 0.01 (money) and 0.1 (percent), applied to the result only"

Unit = Literal["money", "percent", "months", "count", "ratio"]


class CalculationError(ValueError):
    """The inputs cannot give a defined result (no base, mixed currencies, ...)."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class CurrencyMismatch(CalculationError):
    def __init__(self) -> None:
        super().__init__("currency_mismatch")


@dataclass(frozen=True)
class Input:
    label: str
    value: Decimal
    unit: Unit
    currency: str | None = None
    ref: str | None = None  # an evidence id ("e3") or an assumption id ("a1")
    # How the value reads to a person when the number itself is not meaningful (a date
    # held as its day number, for the subtraction).
    display: str | None = None

    def money(self) -> str:
        if self.display is not None:
            return self.display
        return show(self.value, self.unit, self.currency)


@dataclass(frozen=True)
class Estimate(Input):
    """A cost read from a table of a document. ``compared``: the table itself lists it as an
    option; the total of a column is not known to be one. ``explicit``: it calls its rows options,
    alternatives or scenarios; a list of plans does not say that one is chosen."""

    compared: bool = True
    explicit: bool = True


@dataclass(frozen=True)
class Calculation:
    id: str
    kind: str
    label: str
    formula: str
    inputs: tuple[Input, ...]
    result: Decimal
    unit: Unit
    currency: str | None = None
    rounding: str = ROUNDING
    notes: tuple[str, ...] = field(default_factory=tuple)
    label_ar: str | None = None  # set where the Arabic cannot be built from kind and inputs

    @property
    def refs(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys(i.ref for i in self.inputs if i.ref))

    def shown(self) -> str:
        return show(self.result, self.unit, self.currency)

    def as_dict(self) -> dict[str, object]:
        return {
            "id": self.id,
            "kind": self.kind,
            "label": self.label,
            "formula": self.formula,
            "inputs": [
                {
                    "label": i.label,
                    "value": str(i.value),
                    "unit": i.unit,
                    "currency": i.currency,
                    "ref": i.ref,
                    "shown": i.money(),
                }
                for i in self.inputs
            ],
            "result": str(self.result),
            "unit": self.unit,
            "currency": self.currency,
            "shown": self.shown(),
            "rounding": self.rounding,
            "refs": list(self.refs),
            "notes": list(self.notes),
        }


def dec(value: object) -> Decimal:
    """A Decimal from an int, a Decimal or a plain decimal string (never a float)."""

    if isinstance(value, float):
        raise CalculationError("float_input")
    try:
        out = value if isinstance(value, Decimal) else Decimal(str(value).replace(",", ""))
    except (InvalidOperation, ValueError) as exc:
        raise CalculationError("not_a_number") from exc
    if not out.is_finite():
        raise CalculationError("not_a_number")
    return out


def money(value: Decimal) -> Decimal:
    return value.quantize(MONEY_PLACES, rounding=ROUND_HALF_EVEN)


def pct(value: Decimal) -> Decimal:
    return value.quantize(PERCENT_PLACES, rounding=ROUND_HALF_EVEN)


def show(value: Decimal, unit: Unit, currency: str | None = None) -> str:
    if unit == "money":
        q = money(value)
        whole = q == q.to_integral_value()
        text = f"{abs(q):,.0f}" if whole else f"{abs(q):,.2f}"
        sign = "-" if q < 0 else ""
        return f"{sign}{currency or ''} {text}".strip()
    if unit == "percent":
        return f"{pct(value).normalize():f}%"
    if unit == "months":
        return f"{value.normalize():f} months"
    return f"{value.normalize():f}"


def _same_currency(*inputs: Input) -> str | None:
    codes = {i.currency for i in inputs if i.unit == "money"}
    if len(codes) > 1:
        raise CurrencyMismatch
    return next(iter(codes), None)


def variance(cid: str, cost: Input, budget: Input) -> Calculation:
    """cost - budget: positive is over budget, negative is under it."""

    currency = _same_currency(cost, budget)
    result = money(cost.value - budget.value)
    over = result > 0
    label = (
        f"{cost.label} exceeds {budget.label} by {show(result, 'money', currency)}"
        if over
        else f"{cost.label} leaves {show(-result, 'money', currency)} of {budget.label}"
        if result < 0
        else f"{cost.label} uses exactly {budget.label}"
    )
    return Calculation(
        cid,
        "budget_variance" if over else "remaining_budget",
        label,
        "cost - budget",
        (cost, budget),
        result if over else -result,
        "money",
        currency,
        notes=("over budget",) if over else ("within budget",),
    )


def savings(cid: str, cheaper: Input, dearer: Input) -> Calculation:
    currency = _same_currency(cheaper, dearer)
    result = money(dearer.value - cheaper.value)
    if result < 0:
        raise CalculationError("not_cheaper")
    return Calculation(
        cid,
        "savings",
        f"{cheaper.label} saves {show(result, 'money', currency)} compared with {dearer.label}",
        "higher cost - lower cost",
        (cheaper, dearer),
        result,
        "money",
        currency,
    )


def difference(cid: str, before: Input, after: Input, label: str) -> Calculation:
    """after - before, in one currency."""

    currency = _same_currency(before, after)
    result = money(after.value - before.value)
    return Calculation(
        cid,
        "difference",
        f"{label}: {'+' if result > 0 else ''}{show(result, 'money', currency)}",
        "after - before",
        (before, after),
        result,
        "money",
        currency,
    )


def rate(percent: Decimal, moved: Decimal) -> str:
    """A percentage without its sign. A change too small for one decimal is not "0%"."""

    return "<0.1%" if percent == 0 and moved != 0 else show(abs(percent), "percent")


def percent_change(cid: str, before: Input, after: Input, label: str) -> Calculation:
    """Rounded half up, as in the verified sales reports: one change reads the same in both."""

    _same_currency(before, after)
    if before.value == 0:
        raise CalculationError("zero_base")
    result = ((after.value - before.value) * 100 / before.value).quantize(
        PERCENT_PLACES, rounding=ROUND_HALF_UP
    )
    return Calculation(
        cid,
        "percent_change",
        f"{label}: {'+' if result > 0 else '-' if result < 0 else ''}"
        f"{rate(result, after.value - before.value)}",
        "(after - before) / before x 100",
        (before, after),
        result,
        "percent",
        rounding="half-up to 0.1, applied to the result only",
    )


def share(cid: str, part: Input, whole: Input, label: str) -> Calculation:
    """What percentage ``part`` is of ``whole``, rounded half up."""

    _same_currency(part, whole)
    if whole.value == 0:
        raise CalculationError("zero_base")
    result = (part.value * 100 / whole.value).quantize(PERCENT_PLACES, rounding=ROUND_HALF_UP)
    return Calculation(
        cid,
        "share",
        f"{label}: {show(result, 'percent')}",
        "part / whole x 100",
        (part, whole),
        result,
        "percent",
        rounding="half-up to 0.1, applied to the result only",
    )


def in_arabic(c: Calculation, label: str) -> Calculation:
    """The same calculation with its Arabic label; a change keeps its sign."""

    sign = "+" if c.kind in ("difference", "percent_change") and c.result > 0 else ""
    return replace(c, label_ar=f"{label}: {sign}{c.shown()}")


def scaled(cid: str, base: Input, change_pct: Decimal, label: str) -> Calculation:
    """What-if: the base changed by ``change_pct`` percent (negative for a decrease)."""

    factor = Input("change", dec(change_pct), "percent")
    result = money(base.value * (Decimal(100) + factor.value) / Decimal(100))
    return Calculation(
        cid,
        "what_if",
        f"{label}: {show(result, 'money', base.currency)}",
        "base x (100 + change %) / 100",
        (base, factor),
        result,
        "money",
        base.currency,
    )


def margin(cid: str, revenue: Input, cost: Input) -> Calculation:
    _same_currency(revenue, cost)
    if revenue.value == 0:
        raise CalculationError("zero_base")
    result = pct((revenue.value - cost.value) / revenue.value * 100)
    return Calculation(
        cid,
        "margin",
        f"Margin: {show(result, 'percent')}",
        "(revenue - cost) / revenue x 100",
        (revenue, cost),
        result,
        "percent",
    )


def break_even(cid: str, fixed: Input, price: Input, unit_cost: Input) -> Calculation:
    _same_currency(fixed, price, unit_cost)
    contribution = price.value - unit_cost.value
    if contribution <= 0:
        raise CalculationError("no_contribution")
    units = (fixed.value / contribution).to_integral_value(rounding="ROUND_CEILING")
    return Calculation(
        cid,
        "break_even",
        f"Break-even: {units:,} units",
        "fixed costs / (price - unit cost), rounded up to a whole unit",
        (fixed, price, unit_cost),
        units,
        "count",
        notes=("rounded up",),
    )


def free_months_discount(cid: str, free: Input, term: Input) -> Calculation:
    """Free months on a term, as a discount percentage of the term."""

    if term.value <= 0:
        raise CalculationError("zero_base")
    result = pct(free.value / term.value * 100)
    return Calculation(
        cid,
        "free_months",
        f"{free.value.normalize():f} free month(s) on a {term.value.normalize():f}-month term "
        f"is a {show(result, 'percent')} discount",
        "free months / term months x 100",
        (free, term),
        result,
        "percent",
    )


__all__ = [
    "ROUNDING",
    "Calculation",
    "CalculationError",
    "CurrencyMismatch",
    "Input",
    "break_even",
    "dec",
    "free_months_discount",
    "margin",
    "money",
    "pct",
    "percent_change",
    "savings",
    "scaled",
    "show",
    "variance",
]


def total(cid: str, parts: tuple[Input, ...], label: str, label_ar: str) -> Calculation:
    """The sum of same-currency amounts (each part cites its record). Mixed currencies are
    refused, never converted."""

    if not parts:
        raise CalculationError("nothing_to_add")
    currency = _same_currency(*parts)
    result = money(sum((p.value for p in parts), Decimal(0)))
    return Calculation(
        cid,
        "total",
        f"{label}: {show(result, 'money', currency)}",
        "sum of the listed amounts",
        parts,
        result,
        "money",
        currency,
        label_ar=f"{label_ar}: {show(result, 'money', currency)}",
    )


def days_past(cid: str, due: date, as_of: date, what: str, what_ar: str, ref: str) -> Calculation:
    """Whole calendar days from a due date to the as-of date (positive: overdue)."""

    count = (as_of - due).days
    days = Decimal(count)
    duration = {1: "يومًا واحدًا", 2: "يومين"}.get(
        count, f"{count} أيام" if 3 <= count % 100 <= 10 else f"{count} يومًا"
    )
    return Calculation(
        cid,
        "days_past_due",
        f"{what} is {days} calendar days past its due date ({due.isoformat()})",
        "as-of date - due date (calendar days)",
        (
            Input("due date", Decimal(due.toordinal()), "count", None, ref, due.isoformat()),
            Input("as-of date", Decimal(as_of.toordinal()), "count", None, None, as_of.isoformat()),
        ),
        days,
        "count",
        label_ar=f"{what_ar} متأخرة {duration} عن تاريخ الاستحقاق ({due.isoformat()})",
    )
