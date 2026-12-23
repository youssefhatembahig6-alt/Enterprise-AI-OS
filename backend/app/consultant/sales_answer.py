"""What the verified sales queries returned, as the sentences of a brief.

Every figure here was read and checked by the report workflow (``ReportWorkflow.run_plan``):
the groups, the totals and the calculated sentences are the same objects a Chat report is
written from. This module chooses the ones a brief states, orders named customers, products and
places the way the query did, and says what the figures leave open: the days that were not
covered, the orders without a customer or a product, and that past sales are neither profit nor
demand. No figure is worked out here apart from the shares, by the report's own function.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any

from app.consultant import calc, dates, render
from app.consultant import sales_text as say
from app.consultant.amounts import MONEY
from app.consultant.decide import SalesFact
from app.consultant.render import Pair
from app.reporting import analysis as an
from app.reporting.contracts import Period
from app.reporting.router import day_period
from app.reporting.sales_request import SalesRequest

MAX_FACTS = 6
MAX_LISTED = 20  # names in one sentence
_LONGEST = 600  # a statement of the brief
# Stated whatever else is left out: they say what the figures cover.
_LIMITS = frozenset({"partial", "zero", "coverage", "customer_names", "unplaced", "undefined"})


@dataclass
class SalesRead:
    """What came of the requests of one question."""

    facts: list[SalesFact] = field(default_factory=list)
    gaps: tuple[str, ...] = ()  # of the question's gaps, those no query closed
    closed: frozenset[str] = frozenset()  # other gaps that the company's own records answer
    alone: bool = False  # the period before the one asked about is not in the data
    overdue: bool = False  # the overdue part of it was stated too
    register: bool = False  # what is unpaid was read from the company's own records
    notes: list[Pair] = field(default_factory=list)  # how the question's dates were read
    leads: list[Pair] = field(default_factory=list)  # said before the figures
    # What the records could not give: (the sentence, the missing item).
    lacking: list[tuple[Pair, Pair]] = field(default_factory=list)
    limits: list[Pair] = field(default_factory=list)  # said after them
    steps: list[Pair] = field(default_factory=list)
    missing: list[Pair] = field(default_factory=list)
    basis: list[str] = field(default_factory=list)  # what ``leads`` rests on
    periods: tuple[Period, ...] = ()  # those asked for, whether or not the data covers them
    unreal: bool = False  # the question names a date that does not exist
    # Why a target that was found is not compared, and the evidence that says so.
    target: tuple[Pair, tuple[str, ...]] | None = None


def _value(key: str, value: Decimal, currency: str) -> Pair:
    if key == "orders":
        return f"{int(value):,} orders", f"{int(value):,} طلب"
    if key == "units":
        return f"{int(value):,} units", f"{int(value):,} وحدة"
    shown = calc.show(value, "money", currency)
    return shown, shown


def _amounts(part: dict[str, Any], plan: an.Plan) -> tuple[str, ...]:
    """Every amount of money of one checked result, as the brief and the report write it."""

    money = [m for m in plan.measures if an.measure(m).kind == "money"]
    rows = [g.values for g in part["groups"]] + [part["totals"]]
    values = [row[m] for row in rows for m in money if m in row]
    if money and money[0] == plan.measures[0]:
        values += [f.numbers[2] for f in part["found"] if f.kind == "change" and len(f.numbers) > 2]
    code = part["currency"]
    # A sentence of the report can be quoted as it is, with the changes it was checked for.
    quoted = [
        " ".join(m.group(0).split()) for f in part["found"] for m in MONEY.finditer(f.english)
    ]
    return tuple(dict.fromkeys([*(calc.show(v, "money", code) for v in values), *quoted]))


# -- in order ----------------------------------------------------------------------------------


def _ranked(request: SalesRequest, plan: an.Plan, groups: Sequence[an.Group]) -> list[an.Group]:
    """The groups that can be put in order. Orders of no recorded region, and a month or a
    quarter the data covers only in part, are not among them."""

    left_out = an._unplaced(plan, groups)
    if plan.time_dim and len(plan.periods) == 1:
        left_out += [groups[i] for i, _, _ in an._partial_ends(plan, groups, plan.time_dim)]
    kept = [g for g in groups if g not in left_out]
    key = plan.measures[0]
    if request.order is None:
        return kept
    return sorted(
        sorted(kept, key=lambda g: g.label),
        key=lambda g: g.values[key],
        reverse=request.order == "desc",
    )


def _in_order(request: SalesRequest, plan: an.Plan, part: dict[str, Any]) -> Pair | None:
    """The order of customers, products, places or periods, with each amount and its share."""

    key, code, totals = plan.measures[0], part["currency"], part["totals"]
    groups = _ranked(request, plan, part["groups"])
    if request.limit and plan.dims[0] not in ("customer", "product"):
        groups = groups[: request.limit]
    if not groups:
        return None
    shared = plan.time_dim is None and an.additive(plan, key)
    rows: list[tuple[int, str, Pair, str]] = []
    for g in groups[:MAX_LISTED]:
        value = g.values[key]
        share = an.percent(value, totals[key]) if shared else None
        rank = 1 + sum(1 for x in groups if _before(x.values[key], value, request.order))
        shown = _value(key, value, code)
        rows.append((rank, g.label, shown, f"{share}%" if share is not None else ""))
    part_of = _part(plan)
    apart = any(d != plan.dims[0] for d, _ in plan.filters)
    when = say.when(plan.whole, not request.periods, part_of if apart else None)
    total = say.whole_of(part_of)
    more = len(groups) - len(rows)
    if plan.focus and (row := next((r for r in rows if r[1] in plan.focus), None)):
        return say.share_of(row[1], key, row[2], row[3], _value(key, totals[key], code), when)
    if request.single and request.order:
        return say.first_of(plan.dims[0], key, rows, request.order, when, total)
    cut = bool(request.limit and len(groups) >= request.limit)
    en, ar = say.in_order(plan.dims[0], key, rows, request.order, when, total, more, cut)
    if request.share and cut and (added := next(_kind(part, "together", "together_asked"), None)):
        en, ar = f"{en} {added.english}", f"{ar} {added.arabic}"
    return en, ar


def _kind(part: dict[str, Any], *kinds: str) -> Iterator[an.Fact]:
    return (f for f in part["found"] if f.kind in kinds)


def _before(a: Decimal, b: Decimal, order: str | None) -> bool:
    return a > b if order == "desc" else a < b if order == "asc" else False


def _most_changed(request: SalesRequest, plan: an.Plan, part: dict[str, Any]) -> list[Pair]:
    """Which product or place changed most between two periods, from the report's own changes."""

    changes = [f for f in part["found"] if f.kind == "change" and len(f.labels) == 3]
    if not changes:
        return []
    out: list[Pair] = []
    if request.order:
        way = 1 if request.order == "desc" else -1
        best = max(f.sign * f.numbers[2] * way for f in changes)
        first = [f for f in changes if f.sign * f.numbers[2] * way == best]
        out.append(say.changed_most(plan.dims[0], [f.labels[2] for f in first], first[0].sign, way))
        changes = first
    key, code = plan.measures[0], part["currency"]
    between = (plan.periods[0].label, plan.periods[-1].label)
    for f in changes[:MAX_FACTS]:
        before, after, change = (_value(key, v, code) for v in f.numbers[:3])
        share = an.percent(f.numbers[2], f.numbers[0])
        shown = calc.rate(share, f.numbers[2]) if share is not None else ""
        out.append(say.moved(f.labels[2], key, before, after, change, shown, f.sign, between))
    names = {f.labels[2] for f in part["found"] if f.kind == "change" and len(f.labels) == 3}
    at = plan.group_dims.index(plan.dims[0])
    once = sorted({g.parts[at] for g in part["groups"]} - names)
    if once:
        out.append(say.only_one_period(once))
    return out


# -- one result --------------------------------------------------------------------------------


def _part(plan: an.Plan) -> Pair | None:
    """Whose sales they are, when they are not the whole company's."""

    held = [an.show_value(d, v) for d, values in plan.filters for v in values]
    return (render.listed(held, "en"), render.listed(held, "ar")) if held else None


def facts_of(
    request: SalesRequest, plan: an.Plan, part: dict[str, Any], base: int
) -> list[SalesFact]:
    """The verified sentences of one currency's result; the first one opens the brief.
    ``base``: how many saved queries came before this result's own (rows, totals, names)."""

    code: str = part["currency"]
    found: list[an.Fact] = [f for f in part["found"] if len(f.english) <= _LONGEST]
    limits = [f for f in found if f.kind in _LIMITS]
    # "The lowest" of the first five is not the lowest of all.
    left_out = _LIMITS | ({"gap"} if plan.top else set())
    chosen = [*limits, *(f for f in found if f.kind not in left_out)][:MAX_FACTS]
    amounts = _amounts(part, plan)
    values: dict[str, tuple[Decimal, str | None]] = {}
    orders: dict[str, Decimal] = {}
    leads: list[Pair] = []
    if plan.group_dims in ((), ("period",)):
        if plan.measures[0] == "units":
            kind = "change" if plan.compared else "total"
            leads = [(f.english, f.arabic) for f in found if f.kind == kind][:1]
        else:
            values = {g.label: (g.values["net_sales"], code) for g in part["groups"]}
            orders = {g.label: g.values["orders"] for g in part["groups"] if "orders" in g.values}
    elif plan.compared:
        leads = _most_changed(request, plan, part)
    elif request.comparison:  # step by step over one stretch of time
        steps = _kind(part, "trend_change", "trend_steps", "trend_peak")
        leads = [(f.english, f.arabic) for f in steps]
    elif (lead := _in_order(request, plan, part)) is not None:
        leads = [lead]
    if plan.uncovered:
        leads.append(say.partly_covered(plan.periods[-1].end, plan.uncovered[-1]))
    out = [
        SalesFact(
            f.english,
            "",
            values,
            orders,
            ar=f.arabic,
            source=base + (2 if f.kind == "customer_names" else 1 if f.kind in _LIMITS else 0),
            part=_part(plan),
            whole=not request.periods,
        )
        for f in chosen
    ]
    if leads and out:
        # Bound to the rows it is read from, not to the totals or the count of names.
        first = next((f for f in out if f.source == base), out[0])
        first.lead = (" ".join(en for en, _ in leads), " ".join(ar for _, ar in leads))
        first.amounts = amounts
    return out


def receivables(plan: an.Plan, part: dict[str, Any], base: int) -> SalesFact | None:
    """What the company's own sales records show as not yet paid; no Odoo record is in it."""

    code, totals = part["currency"], part["totals"]
    as_of = plan.invoice_snapshot
    if as_of is None or not part["found"]:
        return None
    overdue = dict(plan.filters).get("invoice_status") == ("OVERDUE",)
    shown = calc.show(totals["invoiced"], "money", code)
    if plan.dims == ("customer",):
        owed = [g.values["invoiced"] for g in part["groups"]]
        rows = [  # equal amounts share a place
            (
                1 + sum(v > g.values["invoiced"] for v in owed),
                g.label,
                _value("invoiced", g.values["invoiced"], code),
                "",
            )
            for g in part["groups"][:MAX_LISTED]
        ]
        lead = say.register_debtors(rows, shown, overdue, as_of)
    else:
        lead = say.register_owed(shown, int(totals["orders"]), overdue, as_of)
    fact = next((f for f in part["found"] if MONEY.search(f.english)), part["found"][0])
    return SalesFact(fact.english, "", {}, ar=fact.arabic, source=base, lead=lead,
                     amounts=_amounts(part, plan))  # fmt: skip


# -- what it leaves open -----------------------------------------------------------------------


def explain_dates(asked: dates.Asked, first: date, last: date, alone: bool = False) -> list[Pair]:
    """How the periods were found, when the question did not write them out."""

    names = [p.label for p in asked.periods]
    if not names:
        return [say.all_data(day_period(first, last).label)]
    out = []
    if asked.latest:
        out.append(say.latest_year(names))
    if asked.relative:
        out.append(say.counted_back(names, last))
    if asked.before and not alone:
        out.append(say.period_before(names[0], names[-1]))
    return out


def advise(
    read: SalesRead, request: SalesRequest, asks_why: bool, asks_step: bool, ahead: Sequence[Period]
) -> None:
    """What a past sales figure does and does not support, and the step it does support."""

    dimension = request.dimension
    if ahead:
        read.missing.append(say.demand_ahead(ahead[0].label))
    if request.order and not request.comparison and dimension in say.NOUNS:
        if dimension in ("month", "quarter", "year"):
            return
        if asks_why or asks_step or ahead:
            lowest = request.order == "asc"
            read.limits += [
                say.NOT_A_LOSS if lowest else say.review_first(dimension, request.single),
                say.past_sales_only(dimension),
            ]
            read.missing.append(say.profit_and_demand(dimension))
            read.steps.append(say.CHECK_COSTS if lowest else say.CONFIRM_MARGIN)
    elif asks_step and (request.comparison or dimension is None):
        read.steps.append(say.CHECK_CONTRIBUTORS)


__all__ = ["SalesRead", "advise", "explain_dates", "facts_of", "receivables"]
