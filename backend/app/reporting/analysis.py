"""Sales analysis plans: the model chooses building blocks, rules check and run them.

The model reads a sales question and writes a *plan*: which figures (measures), how to split
them (by month, quarter, year, region, country, customer, product, product tier, order or
invoice status), over which periods, with which filters, sorted or cut to a top N, and which
chart shows it best. Nothing in a plan is free text that reaches SQL:

* every block is checked against a fixed catalogue, filter values against the values the
  data actually holds, and periods against the question and the data's coverage;
* the SQL is written here from the checked plan (never by the model), then goes through the
  same read-only guard as every report query;
* a second, ungrouped query gives the totals, and the groups must add up to them;
* every sentence the model writes about the result is checked number by number against the
  table and the calculations made here (changes, shares, highest and lowest).

``app.reporting.workflow`` runs a plan; when no plan passes, the fixed questions of
``app.reporting.asked`` answer as before.
"""

from __future__ import annotations

import calendar
import re
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from itertools import pairwise
from typing import Any, Literal

from app.reporting.contracts import Period
from app.reporting.prompts import MalformedOutput, _json_object, format_money
from app.reporting.router import day_period, span, written_period

MAX_GROUPS = 36
MAX_PERIODS = 12
MAX_TOP = 20
MAX_MEASURES = 3
DEFAULT_CUSTOMER_TOP = 10

Source = Literal["orders", "lines", "invoices"]
Kind = Literal["money", "integer"]


@dataclass(frozen=True, slots=True)
class Measure:
    key: str
    label: str
    kind: Kind
    sql: dict[str, str]  # source -> aggregate expression
    words: str  # how the plan restatement names it


MEASURES: dict[str, Measure] = {
    m.key: m
    for m in (
        Measure(
            "net_sales",
            "Net sales (tax-exclusive)",
            "money",
            {"orders": "sum(o.subtotal)", "lines": "sum(l.line_total)"},
            "net sales",
        ),
        Measure("tax", "Tax", "money", {"orders": "sum(o.tax)"}, "tax"),
        Measure(
            "gross_sales",
            "Gross sales (tax-inclusive)",
            "money",
            {"orders": "sum(o.total)"},
            "gross sales",
        ),
        Measure(
            "orders",
            "Orders",
            "integer",
            {
                "orders": "count(*)",
                "lines": "count(DISTINCT o.id)",
                "invoices": "count(*)",
            },
            "orders",
        ),
        Measure(
            "customers",
            "Customers who ordered",
            "integer",
            {
                "orders": "count(DISTINCT o.customer_id)",
                "lines": "count(DISTINCT o.customer_id)",
                "invoices": "count(DISTINCT o.customer_id)",
            },
            "customers who ordered",
        ),
        Measure("units", "Units sold", "integer", {"lines": "sum(l.quantity)"}, "units sold"),
        Measure(
            "invoiced",
            "Invoiced amount",
            "money",
            {"invoices": "sum(i.amount)"},
            "invoiced amount",
        ),
    )
}
# Worked out here from two queried measures, with exact decimals.
AVERAGE = Measure("average_order", "Average order value", "money", {}, "average order value")
ALL_MEASURES = (*MEASURES, AVERAGE.key)

TIME_DIMS = ("month", "quarter", "year")


@dataclass(frozen=True, slots=True)
class Dim:
    key: str
    sql: str
    needs: str | None  # "customers", "products", "invoices" or None (orders only)
    words: str


CATEGORY_DIMS: dict[str, Dim] = {
    d.key: d
    for d in (
        Dim("region", "o.region", None, "region"),
        Dim("country", "c.country", "customers", "country"),
        Dim("customer", "c.name", "customers", "customer"),
        Dim("product", "p.name", "products", "product"),
        Dim("tier", "p.tier", "products", "product tier"),
        Dim("order_status", "o.status", None, "order status"),
        Dim("invoice_status", "i.status", "invoices", "invoice status"),
    )
}
ALL_DIMS = (*TIME_DIMS, *CATEGORY_DIMS)
CHARTS = ("bars", "line", "bars_line", "grouped_bars", "pie", "table")

COUNTRY_NAMES = {"AE": "United Arab Emirates", "EG": "Egypt", "ZZ": "Unspecified"}
COUNTRY_WORDS = {
    "uae": "AE",
    "emirates": "AE",
    "united arab emirates": "AE",
    "the uae": "AE",
    "dubai": "AE",
    "egypt": "EG",
    "unspecified": "ZZ",
    "unknown": "ZZ",
}
_ACRONYMS = frozenset({"EMEA", "APAC", "LATAM", "MENA", "GCC", "UAE", "USA", "UK"})
_RELATIVE = re.compile(
    r"\b(?:last|this|latest|recent|previous|past|ago|so far|current|year to date|ytd)\b", re.I
)
_YEAR = re.compile(r"(?<!\d)(?:19|20)\d{2}(?!\d)")
_HALF = re.compile(r"^(?:h([12])|(first|second) half(?: of)?)\s*(\d{4})$", re.I)


class PlanRejected(ValueError):
    """The plan breaks a rule. ``problems`` are short sentences fed back to the model."""

    def __init__(self, problems: Sequence[str]) -> None:
        super().__init__("; ".join(problems))
        self.problems = list(problems)


class PlanUnsupported(ValueError):
    """The model says the data cannot answer this (a forecast, profit, another currency)."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True, slots=True)
class Vocab:
    """The values the data holds for each filterable dimension, as stored."""

    values: dict[str, tuple[str, ...]]

    def match(self, dim: str, wanted: str) -> str | None:
        stored = self.values.get(dim, ())
        text = " ".join(wanted.split()).strip()
        if not text:
            return None
        if dim == "country":
            code = COUNTRY_WORDS.get(text.lower(), text.upper())
            return code if code in stored else None
        key = _plain(text)
        exact = [v for v in stored if _plain(v) == key]
        if exact:
            return exact[0]
        if dim in ("customer", "product"):
            near = [v for v in stored if key and key in _plain(v)]
            if len({_plain(v) for v in near}) == 1:
                return near[0]
        return None


def _plain(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()


def show_value(dim: str, value: Any) -> str:
    """How a stored dimension value is shown: "NORTH_AFRICA" -> "North Africa"."""

    if value is None or value == "":
        return "Unspecified"
    text = str(value)
    if dim == "country":
        return COUNTRY_NAMES.get(text, text)
    if dim in ("region", "order_status", "invoice_status"):
        if text in _ACRONYMS:
            return text
        return text.replace("_", " ").title()
    return text


@dataclass(frozen=True, slots=True)
class Plan:
    measures: tuple[str, ...]
    dims: tuple[str, ...]
    periods: tuple[Period, ...]  # one: a span (split by a time dim or not); more: compared
    filters: tuple[tuple[str, tuple[str, ...]], ...]
    statuses: tuple[str, ...]  # order statuses included; () means every status
    source: Source
    top: int | None
    order: Literal["desc", "asc"] | None
    chart: str
    notes: tuple[str, ...] = ()
    shares: bool = False  # the question asks for shares of the total

    @property
    def compared(self) -> bool:
        return len(self.periods) > 1

    @property
    def whole(self) -> Period:
        first, last = self.periods[0], self.periods[-1]
        if len(self.periods) == 1:
            return first
        return Period(
            kind="days", start=first.start, end=last.end, label=f"{first.label} to {last.label}"
        )

    @property
    def time_dim(self) -> str | None:
        return next((d for d in self.dims if d in TIME_DIMS), None)

    @property
    def group_dims(self) -> tuple[str, ...]:
        """The dimensions the result is grouped by, with "period" for compared periods."""

        return (("period",) if self.compared else ()) + self.dims

    def queried(self) -> tuple[str, ...]:
        """The measures the query returns: the asked ones, plus what an average needs."""

        out = [m for m in self.measures if m != AVERAGE.key]
        if AVERAGE.key in self.measures:
            out += [m for m in ("net_sales", "orders") if m not in out]
        return tuple(out)

    def shown(self) -> tuple[str, ...]:
        """The table's columns, in the asked order, then what an average was worked from."""

        out = list(self.measures)
        out += [m for m in self.queried() if m not in out]
        return tuple(out)

    def describe(self) -> str:
        """The plan in words, written by rules (shown to the employee and to the checker)."""

        statuses = dict(self.filters).get("invoice_status", ())
        kind = _join([show_value("invoice_status", v).lower() for v in statuses], "or")

        def words(key: str) -> str:
            # "overdue invoice amount": the words of the question, not a filter after them
            return f"{kind} invoice amount" if key == "invoiced" and kind else measure(key).words

        figures = _join([words(m) for m in self.measures])
        text = figures
        if self.top:
            first = self.dims[0]
            word = CATEGORY_DIMS[first].words if first in CATEGORY_DIMS else first
            main = words(self.measures[0])
            if self.top == 1:
                most = "lowest" if self.order == "asc" else "highest"
                text = f"the {word} with the {most} {main}"
            else:
                side = "bottom" if self.order == "asc" else "top"
                text = f"the {side} {self.top} {_plural(word)} by {main}"
            if len(self.measures) > 1:
                text += f" (with {_join([words(m) for m in self.measures[1:]])})"
        splits = [d for d in self.dims if not (self.top and d == self.dims[0])]
        if splits:
            text += " by " + " and ".join(
                CATEGORY_DIMS[d].words if d in CATEGORY_DIMS else d for d in splits
            )
        if self.shares and len(self.dims) == 1:
            text += ", with each one's share of the total"
        if self.order and not self.top and self.dims:
            text += ", lowest first" if self.order == "asc" else ", highest first"
        if self.compared:
            text += ", " + _join([p.label for p in self.periods]) + " compared"
        else:
            text += f", {self.periods[0].label}"
            if self.periods[0].kind == "days" and self.time_dim:
                text += f" (only those days, in each {self.time_dim})"
        for key, values in self.filters:
            shown = _join([show_value(key, v) for v in values], "or")
            if key == "invoice_status":
                if "invoiced" not in self.measures:
                    text += f", {shown.lower()} invoices only"
            else:
                text += (
                    f", {CATEGORY_DIMS[key].words} {_join([show_value(key, v) for v in values])}"
                )
        if self.source == "invoices":
            if "invoice_status" not in dict(self.filters):
                text += " (invoices of every status)"
        elif self.statuses:
            text += f" ({_join([s.lower() for s in self.statuses], 'or')} orders)"
        else:
            text += " (orders of every status)"
        return text

    def title(self) -> str:
        text = self.describe()
        return text[:1].upper() + text[1:]


def _plural(word: str) -> str:
    if word.endswith("y") and not word.endswith(("ay", "ey", "oy")):
        return word[:-1] + "ies"
    return word + ("es" if word.endswith("s") else "s")


def measure(key: str) -> Measure:
    return AVERAGE if key == AVERAGE.key else MEASURES[key]


def _join(items: Sequence[str], word: str = "and") -> str:
    items = list(items)
    if len(items) <= 1:
        return "".join(items)
    return ", ".join(items[:-1]) + f" {word} {items[-1]}"


# -- reading the model's plan ------------------------------------------------------------


def read_period(text: str) -> Period | None:
    """A period the plan names: "Q1 2026", "March 2026", "2025", "H1 2026", days."""

    text = " ".join(str(text).split()).strip().rstrip(".")
    if not text:
        return None
    if match := _HALF.match(text):
        half = 1 if (match.group(1) == "1" or (match.group(2) or "").lower() == "first") else 2
        year = int(match.group(3))
        found = span((year, 1 if half == 1 else 7), (year, 6 if half == 1 else 12))
        if found is None:
            return None
        return Period(kind="range", start=found.start, end=found.end, label=f"H{half} {year}")
    try:
        found = written_period(text)
    except ValueError:
        return None
    if found is not None:
        return found
    if match := re.fullmatch(r"(\d{4}-\d{2}-\d{2})\s*(?:to|-|\u2013)\s*(\d{4}-\d{2}-\d{2})", text):
        try:
            start, end = date.fromisoformat(match.group(1)), date.fromisoformat(match.group(2))
        except ValueError:
            return None
        return day_period(start, end) if start <= end else None
    return None


def _from_to(first: Period, last: Period) -> Period | None:
    if last.end < first.start:
        return None
    whole_months = (
        first.start.day == 1
        and last.end.day == (calendar.monthrange(last.end.year, last.end.month)[1])
    )
    if not whole_months:
        return day_period(first.start, last.end)
    if first.kind == last.kind and first.kind in ("quarter", "month") and first != last:
        label = f"{first.label} to {last.label}"
        return Period(kind="range", start=first.start, end=last.end, label=label)
    if first == last:
        return first
    found = span((first.start.year, first.start.month), (last.end.year, last.end.month))
    return found


def _periods(raw: Any, problems: list[str]) -> tuple[Period, ...]:
    if isinstance(raw, str):
        raw = {"one": raw}
    if isinstance(raw, list):
        raw = {"each": raw}
    if not isinstance(raw, dict):
        problems.append('"periods" must be {"from": .., "to": ..}, {"each": [..]} or {"one": ..}')
        return ()

    def one(text: Any) -> Period | None:
        found = read_period(str(text)) if isinstance(text, str) else None
        if found is None:
            problems.append(
                f'could not read the period {text!r}: write it like "Q1 2026", '
                '"March 2026", "2025", "H1 2026" or "3 Feb 2026 to 17 Mar 2026"'
            )
        return found

    if "each" in raw:
        items = raw["each"]
        if not isinstance(items, list) or not 1 <= len(items) <= MAX_PERIODS:
            problems.append(f'"each" must list 1 to {MAX_PERIODS} periods')
            return ()
        found = [one(x) for x in items]
        if any(p is None for p in found):
            return ()
        periods = sorted((p for p in found if p is not None), key=lambda p: p.start)
        for a, b in pairwise(periods):
            if b.start <= a.end:
                problems.append(f"the periods {a.label} and {b.label} overlap")
                return ()
        return tuple(periods)
    if "from" in raw or "to" in raw:
        first, last = one(raw.get("from")), one(raw.get("to"))
        if first is None or last is None:
            return ()
        joined = _from_to(first, last)
        if joined is None:
            problems.append(f"{last.label} is before {first.label}")
            return ()
        return (joined,)
    if "one" in raw:
        found_one = one(raw["one"])
        return (found_one,) if found_one else ()
    problems.append('"periods" must be {"from": .., "to": ..}, {"each": [..]} or {"one": ..}')
    return ()


def _strings(value: Any) -> list[str] | None:
    if value is None:
        return []
    if isinstance(value, str):
        return [value]
    if isinstance(value, list) and all(isinstance(x, str) for x in value):
        return list(value)
    return None


def _months(period: Period) -> int:
    return (period.end.year - period.start.year) * 12 + period.end.month - period.start.month + 1


def _steps(period: Period, grain: str) -> int:
    if grain == "month":
        return _months(period)
    if grain == "quarter":
        first = period.start.year * 4 + (period.start.month - 1) // 3
        last = period.end.year * 4 + (period.end.month - 1) // 3
        return last - first + 1
    return period.end.year - period.start.year + 1


def read_plan(  # noqa: PLR0915 - one checking pass over the plan
    text: str,
    question: str,
    vocab: Vocab,
    default_statuses: Sequence[str] = ("FULFILLED",),
) -> Plan:
    """Check the model's plan against every rule; ``PlanRejected`` says what to fix."""

    try:
        raw = _json_object(text)
    except MalformedOutput as exc:
        raise PlanRejected([f"reply with one JSON object only ({exc.code})"]) from exc
    if raw.get("unsupported"):
        raise PlanUnsupported(str(raw["unsupported"])[:200])
    problems: list[str] = []

    measures = _strings(raw.get("measures"))
    if not measures:
        problems.append(f'"measures" must list 1 to {MAX_MEASURES} of: {", ".join(ALL_MEASURES)}')
        measures = []
    unknown = [m for m in measures if m not in ALL_MEASURES]
    if unknown:
        problems.append(f"unknown measures {unknown}; use only {', '.join(ALL_MEASURES)}")
    measures = list(dict.fromkeys(m for m in measures if m in ALL_MEASURES))[:MAX_MEASURES]

    dims = _strings(raw.get("group_by"))
    if dims is None:
        problems.append('"group_by" must be a list')
        dims = []
    notes: list[str] = []
    asked_split = _ASKED_NO_SPLIT.search(question)
    if asked_split and "month" in dims and not any(d.lower() in _NO_SUCH_SPLIT for d in dims):
        kind = "weekly" if "week" in asked_split.group(0).lower() else "daily"
        notes.append(f"The data has no {kind} split; shown by month.")
    for i, dim in enumerate(dims):
        near = _NEAREST_DIM.get(dim.strip().lower())
        if near is not None:
            dims[i] = near
            if dim.strip().lower() in _NO_SUCH_SPLIT:
                notes.append(
                    f"The data has no {_NO_SUCH_SPLIT[dim.strip().lower()]} split; shown by month."
                )
    bad = [d for d in dims if d not in ALL_DIMS]
    if bad:
        problems.append(f"unknown group_by {bad}; use only {', '.join(ALL_DIMS)}")
    dims = list(dict.fromkeys(d for d in dims if d in ALL_DIMS))
    if len(dims) > 2:
        problems.append("group by at most two things")
    if sum(d in TIME_DIMS for d in dims) > 1:
        problems.append("use only one of month, quarter and year")
    if dims and dims[0] in TIME_DIMS and len(dims) == 2:
        dims = [dims[1], dims[0]]  # the category first, so "top" applies to it

    periods = _periods(raw.get("periods"), problems)
    if len(periods) > 1 and any(d in TIME_DIMS for d in dims):
        problems.append(
            'list periods with "each" to compare them, or use {"from","to"} with a month, '
            "quarter or year split, not both"
        )

    filters: dict[str, tuple[str, ...]] = {}
    raw_filters = raw.get("filters") or {}
    if not isinstance(raw_filters, dict):
        problems.append('"filters" must be an object such as {"region": ["Gulf"]}')
        raw_filters = {}
    for dim, wanted in raw_filters.items():
        values = _strings(wanted)
        if dim not in CATEGORY_DIMS or not values:
            problems.append(f"cannot filter on {dim!r}; use {', '.join(CATEGORY_DIMS)}")
            continue
        matched = []
        for value in values:
            found = vocab.match(dim, value)
            if found is None:
                known = [show_value(dim, v) for v in vocab.values.get(dim, ())]
                hint = f"; known values: {', '.join(known[:30])}" if len(known) <= 30 else ""
                problems.append(f"no {CATEGORY_DIMS[dim].words} called {value!r} in the data{hint}")
            else:
                matched.append(found)
        if matched:
            filters[dim] = tuple(dict.fromkeys(matched))

    used = set(dims) | set(filters)
    lines = "units" in measures or bool(used & {"product", "tier"})
    invoices = "invoiced" in measures or "invoice_status" in used
    source: Source = "orders"
    if lines and invoices:
        problems.append("products and invoices cannot be combined in one analysis")
    elif lines:
        source = "lines"
    elif invoices:
        source = "invoices"
    for key in measures:
        if key != AVERAGE.key and source not in MEASURES[key].sql:
            where = {"lines": "by product", "invoices": "with invoices", "orders": "by order"}
            problems.append(f"{MEASURES[key].words} is not available {where[source]}")
    if AVERAGE.key in measures and source == "invoices":
        problems.append("average order value is not available with invoices")

    statuses: tuple[str, ...] = tuple(default_statuses)
    if "order_status" in filters:
        statuses = filters.pop("order_status")
    elif "order_status" in dims or source == "invoices":
        statuses = ()

    top = raw.get("top")
    if top is not None and (not isinstance(top, int) or isinstance(top, bool) or top < 1):
        problems.append(f'"top" must be a whole number from 1 to {MAX_TOP}, or null')
        top = None
    if isinstance(top, int) and top > MAX_TOP:
        top = MAX_TOP
    order = raw.get("sort")
    if order not in ("desc", "asc", None):
        problems.append('"sort" must be "desc", "asc" or null')
        order = None
    if top and not dims:
        problems.append('"top" needs a group_by such as product, customer, region or month')
        top = None
    few = bool(dims) and dims[0] not in ("customer", "product")
    if top == 1 and few and (_SHARE_ASK.search(question) or _HIGH_AND_LOW.search(question)):
        top = None  # "the smallest share", "the highest, and how far above the lowest": all
    if "customer" in dims and not top:
        top, order = DEFAULT_CUSTOMER_TOP, order or "desc"
    if top and not order:
        order = "desc"

    if periods:
        years = set(_YEAR.findall(question))
        named = {str(y) for p in periods for y in range(p.start.year, p.end.year + 1)}
        if years and not _RELATIVE.search(question):
            outside = sorted({str(p.start.year) for p in periods} - years)
            outside += sorted({str(p.end.year) for p in periods} - years)
            if outside and not (named & years):
                problems.append(
                    f"the question names {', '.join(sorted(years))}, not {', '.join(outside)}"
                )
        time = next((d for d in dims if d in TIME_DIMS), None)
        if time and len(periods) == 1 and _steps(periods[0], time) > MAX_GROUPS:
            problems.append(f"that is more than {MAX_GROUPS} {time}s; use a longer step")

    if problems:
        raise PlanRejected(problems)
    asked_chart = raw.get("chart") if raw.get("chart") in CHARTS else None
    plan = Plan(
        measures=tuple(measures),
        dims=tuple(dims),
        periods=periods,
        filters=tuple(sorted(filters.items())),
        statuses=statuses,
        source=source,
        top=top,
        order=order,
        chart="table",
        shares=bool(_SHARE_ASK.search(question)),
    )
    chart, note = fit_chart(plan, asked_chart)
    notes += [note] if note else []
    return Plan(**{**_fields(plan), "chart": chart, "notes": tuple(notes)})


_NO_SUCH_SPLIT = {
    "week": "weekly",
    "weekly": "weekly",
    "weeks": "weekly",
    "day": "daily",
    "daily": "daily",
    "days": "daily",
    "date": "daily",
}
_NEAREST_DIM = {
    **dict.fromkeys(_NO_SUCH_SPLIT, "month"),
    "monthly": "month",
    "months": "month",
    "quarterly": "quarter",
    "quarters": "quarter",
    "yearly": "year",
    "annual": "year",
    "years": "year",
    "regions": "region",
    "countries": "country",
    "customers": "customer",
    "products": "product",
    "tiers": "tier",
    "product_tier": "tier",
    "status": "order_status",
}
_MONTH_WORDS = "|".join(
    [calendar.month_name[i] for i in range(1, 13)] + [calendar.month_abbr[i] for i in range(1, 13)]
)
_DAY_OF_MONTH = re.compile(
    rf"\b\d{{1,2}}(?:st|nd|rd|th)?\s+(?:{_MONTH_WORDS})\b|\b(?:{_MONTH_WORDS})\s+\d{{1,2}}(?:st|nd|rd|th)?\b"
)
_ASKED_NO_SPLIT = re.compile(r"\b(?:by|per|each|every)\s+(?:week|day)\b|\b(?:weekly|daily)\b", re.I)
_SHARE_ASK = re.compile(r"\b(?:share|percent(?:age)?|proportion|portion)\b|%", re.I)
_HIGH_AND_LOW = re.compile(
    r"(?=.*\b(?:highest|most|largest|biggest|best|top)\b)"
    r"(?=.*\b(?:lowest|least|smallest|worst|bottom)\b)",
    re.I | re.S,
)


def _fields(plan: Plan) -> dict[str, Any]:
    return {name: getattr(plan, name) for name in Plan.__slots__}


def fit_chart(plan: Plan, asked: str | None, groups: int | None = None) -> tuple[str, str | None]:
    """The chart the plan asked for when it fits the data's shape, else the nearest that does
    (with a note saying why)."""

    timed = bool(plan.time_dim) or plan.compared
    kinds = {measure(m).kind for m in plan.measures}
    keys = plan.group_dims
    if not keys:
        best = "table"
    elif len(keys) == 2:
        best = "grouped_bars"
    elif timed and "money" in kinds and "integer" in kinds:
        best = "bars_line"
    elif plan.time_dim and (groups or 0) >= 6:
        best = "line"
    else:
        best = "bars"
    if asked is None or asked == best:
        return best, None
    why: str | None = None
    if asked == "table":
        return "table", None
    if not keys:
        why = "one total has nothing to plot"
    elif asked == "line" and not timed:
        why = "a line needs a time axis"
    elif asked == "bars_line" and not (timed and "money" in kinds and "integer" in kinds):
        why = "bars with a line need a time axis, an amount and a count"
    elif asked == "grouped_bars" and len(keys) != 2:
        why = "grouped bars need two splits"
    elif asked == "pie":
        additive = len(plan.measures) >= 1 and plan.measures[0] not in ("customers", AVERAGE.key)
        if len(keys) != 1 or timed or plan.top or not additive:
            why = "a pie needs parts of one whole"
        elif groups is not None and groups > 6:
            why = "a pie is hard to read with more than 6 parts"
    elif len(keys) == 2 and asked in ("bars", "line", "bars_line"):
        why = "two splits are shown as grouped bars"
    if why:
        return best, f"Shown as {best.replace('_', ' ')}: {why}."
    return asked, None


# -- the query -----------------------------------------------------------------------------


def _literal(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _from(plan: Plan) -> str:
    needs = {
        CATEGORY_DIMS[d].needs for d in (*plan.dims, *dict(plan.filters)) if d in CATEGORY_DIMS
    }
    if plan.source == "lines":
        sql = (
            "reporting.sales_order_lines l"
            " JOIN reporting.sales_orders o ON o.id = l.order_id"
            " JOIN reporting.sales_products p ON p.id = l.product_id"
        )
    elif plan.source == "invoices":
        sql = "reporting.sales_invoices i JOIN reporting.sales_orders o ON o.id = i.order_id"
    else:
        sql = "reporting.sales_orders o"
    if "customers" in needs:
        sql += " JOIN reporting.sales_customers c ON c.id = o.customer_id"
    return sql


def _between(period: Period) -> str:
    return (
        f"o.order_date >= DATE '{period.start.isoformat()}'"
        f" AND o.order_date <= DATE '{period.end.isoformat()}'"
    )


def _where(plan: Plan) -> str:
    if plan.compared:
        parts = [" OR ".join(f"({_between(p)})" for p in plan.periods)]
        clauses = [f"({parts[0]})"]
    else:
        clauses = [_between(plan.periods[0])]
    if plan.statuses:
        clauses.append(f"o.status IN ({', '.join(_literal(s) for s in plan.statuses)})")
    for dim, values in plan.filters:
        clauses.append(f"{CATEGORY_DIMS[dim].sql} IN ({', '.join(_literal(v) for v in values)})")
    return " AND ".join(clauses)


def _dim_sql(plan: Plan, dim: str) -> str:
    if dim == "period":
        whens = " ".join(f"WHEN {_between(p)} THEN {_literal(p.label)}" for p in plan.periods)
        return f"CASE {whens} END"
    if dim in TIME_DIMS:
        return f"date_trunc('{dim}', o.order_date)::date"
    return CATEGORY_DIMS[dim].sql


def compile_sql(plan: Plan) -> tuple[str, str]:
    """(grouped query, totals query), both read-only SELECTs over the reporting views."""

    keys = plan.group_dims
    measures = [f"{MEASURES[m].sql[plan.source]} AS {m}" for m in plan.queried()]
    where, source = _where(plan), _from(plan)
    # Every part comes from the catalogue above or is a value matched against the data and
    # quoted by _literal; the whole query then goes through app.reporting.sql_guard.
    totals = f"SELECT {', '.join(measures)} FROM {source} WHERE {where}"  # noqa: S608
    if not keys:
        return totals, totals
    selects = [f"{_dim_sql(plan, d)} AS {d}" for d in keys] + measures
    grouped = f"SELECT {', '.join(selects)} FROM {source} WHERE {where}"  # noqa: S608
    grouped += f" GROUP BY {', '.join(str(i + 1) for i in range(len(keys)))}"
    if plan.top:
        first = plan.queried()[0] if plan.measures[0] == AVERAGE.key else plan.measures[0]
        expr = MEASURES[first].sql[plan.source]
        direction = "ASC" if plan.order == "asc" else "DESC"
        grouped += f" ORDER BY {expr} {direction}, 1 LIMIT {plan.top}"
    return grouped, totals


# -- the result ----------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Group:
    row: int  # the row of the grouped query result (evidence)
    keys: tuple[Any, ...]  # stored values, one per group dimension
    label: str
    parts: tuple[str, ...]  # the label of each dimension
    values: dict[str, Decimal]


class ResultRejected(ValueError):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _decimal(value: Any) -> Decimal:
    if value is None:
        return Decimal(0)
    try:
        return Decimal(str(value))
    except InvalidOperation as exc:
        raise ResultRejected("not_a_number") from exc


def _key_label(plan: Plan, dim: str, value: Any) -> str:
    if dim == "period":
        return str(value)
    if dim in TIME_DIMS:
        day = date.fromisoformat(str(value))
        if dim == "month":
            return f"{calendar.month_abbr[day.month]} {day.year}"
        if dim == "quarter":
            return f"Q{(day.month - 1) // 3 + 1} {day.year}"
        return str(day.year)
    return show_value(dim, value)


def average(net: Decimal, orders: Decimal) -> Decimal:
    if orders == 0:
        return Decimal("0.00")
    return (net / orders).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _check_types(plan: Plan, columns: list[dict[str, str]], keys: tuple[str, ...]) -> None:
    names = [c["name"] for c in columns]
    if names != [*keys, *plan.queried()]:
        raise ResultRejected("wrong_output_columns")
    types = {c["name"]: c["type"] for c in columns}
    for key in plan.queried():
        want = "decimal" if MEASURES[key].kind == "money" else "integer"
        if types[key] != want:
            raise ResultRejected("wrong_output_types")


def read_groups(
    plan: Plan,
    columns: list[dict[str, str]],
    rows: list[list[Any]],
    total_columns: list[dict[str, str]],
    total_rows: list[list[Any]],
) -> tuple[list[Group], dict[str, Decimal]]:
    """The result's groups and totals, after the checks that make them trustworthy."""

    keys = plan.group_dims
    _check_types(plan, columns, keys)
    _check_types(plan, total_columns, ())
    if len(total_rows) != 1:
        raise ResultRejected("no_totals")
    totals = dict(zip(plan.queried(), (_decimal(v) for v in total_rows[0]), strict=True))
    if not rows or (not keys and totals.get("orders", Decimal(1)) == 0):
        raise ResultRejected("no_matching_rows")
    groups: list[Group] = []
    for index, row in enumerate(rows):
        raw_keys, raw_values = row[: len(keys)], row[len(keys) :]
        values = dict(zip(plan.queried(), (_decimal(v) for v in raw_values), strict=True))
        for key, value in values.items():
            if MEASURES[key].kind == "money" and value.as_tuple().exponent != -2:
                raise ResultRejected("value_changing_cast")
        if {"net_sales", "tax", "gross_sales"} <= set(values) and (
            values["net_sales"] + values["tax"] != values["gross_sales"]
        ):
            raise ResultRejected("arithmetic_inconsistent")
        if AVERAGE.key in plan.measures:
            values[AVERAGE.key] = average(values["net_sales"], values["orders"])
        parts = tuple(_key_label(plan, d, v) for d, v in zip(keys, raw_keys, strict=True))
        label = " \u00b7 ".join(parts) if parts else plan.periods[0].label
        groups.append(Group(index, tuple(raw_keys), label, parts, values))
    if AVERAGE.key in plan.measures:
        totals[AVERAGE.key] = average(totals["net_sales"], totals["orders"])
    if keys and not plan.top:
        for key in plan.queried():
            if additive(plan, key) and sum(g.values[key] for g in groups) != totals[key]:
                raise ResultRejected("groups_do_not_add_up")
    groups = _sorted(plan, groups)
    return groups, totals


def additive(plan: Plan, key: str) -> bool:
    """Whether the groups' values must add up to the total (each row is in one group)."""

    if key in ("customers", AVERAGE.key):
        return "customer" in plan.dims and len(plan.group_dims) == 1
    if key == "orders" and plan.source == "lines":
        return not ({"product", "tier"} & set(plan.dims))
    return True


def _sorted(plan: Plan, groups: list[Group]) -> list[Group]:
    keys = plan.group_dims
    if not keys or plan.top:
        return groups
    first = plan.measures[0]
    if keys[0] == "period":
        order = {p.label: i for i, p in enumerate(plan.periods)}
        return sorted(groups, key=lambda g: (order.get(str(g.keys[0]), 0), *map(str, g.keys[1:])))
    if keys[0] in TIME_DIMS or (len(keys) == 2 and keys[1] in TIME_DIMS):
        return sorted(groups, key=lambda g: tuple(str(k) for k in g.keys))
    sign = 1 if plan.order == "asc" else -1
    return sorted(groups, key=lambda g: (sign * g.values[first], g.label))


# -- calculations and sentences ------------------------------------------------------------


def display(kind: Kind, value: Decimal, currency: str) -> str:
    if kind == "integer":
        return f"{int(value):,}"
    return f"{currency} {format_money(format(value.quantize(Decimal('0.01')), 'f'))}"


def percent(part: Decimal, whole: Decimal) -> Decimal | None:
    if whole == 0:
        return None
    return (part * 100 / whole).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)


@dataclass(frozen=True, slots=True)
class Fact:
    """One sentence worked out here, in English and Arabic, with what it may be cited by."""

    english: str
    arabic: str
    numbers: tuple[Decimal, ...]
    percents: tuple[Decimal, ...]
    labels: tuple[str, ...]
    cites: tuple[tuple[int, str], ...]  # (group index, measure)
    kind: str  # "change", "highest", "lowest", "total"
    sign: int = 0  # a change: 1 up, -1 down
    ranks: tuple[tuple[str, str], ...] = ()  # change_rank: (series, "amount" or "percent")


_AR_MEASURE = {
    "net_sales": "صافي المبيعات",
    "tax": "الضريبة",
    "gross_sales": "إجمالي المبيعات",
    "orders": "عدد الطلبات",
    "customers": "عدد العملاء",
    "units": "الوحدات المباعة",
    "invoiced": "قيمة الفواتير",
    "average_order": "متوسط قيمة الطلب",
}


def _bdi(text: str) -> str:
    return f"\u2068{text}\u2069"


def facts(  # noqa: PLR0915 - one pass over the calculations
    plan: Plan, groups: Sequence[Group], totals: dict[str, Decimal], currency: str
) -> list[Fact]:
    """The calculations a summary may state: totals, change over time, highest, lowest and
    share of the total. Exact decimals; percentages to one decimal place."""

    out: list[Fact] = []
    first = plan.measures[0]
    m = measure(first)

    def show(value: Decimal) -> str:
        return display(m.kind, value, currency)

    keys = plan.group_dims
    if not keys:
        g = groups[0]
        for key in plan.measures:
            mm = measure(key)
            value = g.values[key]
            out.append(
                Fact(
                    f"{mm.label} in {g.label}: {display(mm.kind, value, currency)}.",
                    f"{_AR_MEASURE[key]} في {_bdi(g.label)}: "
                    f"{_bdi(display(mm.kind, value, currency))}.",
                    (value,),
                    (),
                    (g.label,),
                    ((0, key),),
                    "total",
                )
            )
        return out
    timed = len(keys) == 1 and (keys[0] == "period" or keys[0] in TIME_DIMS)
    if timed and len(groups) >= 2:
        out.append(_change(first, groups, 0, len(groups) - 1, currency))
    over_time = [i for i, d in enumerate(keys) if d == "period" or d in TIME_DIMS]
    if len(keys) == 2 and over_time:
        # One change per series: "Gulf: net sales rose from ... in Q1 2025 to ... in Q4 2025".
        series = 1 - over_time[0]
        by: dict[str, list[int]] = {}
        for index, g in enumerate(groups):
            by.setdefault(g.parts[series], []).append(index)
        changes = [
            _change(first, groups, indexes[0], indexes[-1], currency, name)
            for name, indexes in by.items()
            if len(indexes) >= 2
        ]
        if len(changes) >= 2:
            out.append(_change_rank(changes, first, currency))  # first: it answers "most"
        out += changes
    if timed and len(groups) >= 3:
        out += _steps_of(first, groups, currency, plan)
    if plan.top == 1 and groups:
        g = groups[0]
        most = "lowest" if plan.order == "asc" else "highest"
        ar_most = "الأقل" if most == "lowest" else "الأعلى"
        out.append(
            Fact(
                f"{g.label} had the {most} {m.label.lower()}: {show(g.values[first])}.",
                f"{_bdi(g.label)} كان {ar_most} في {_AR_MEASURE[first]}: "
                f"{_bdi(show(g.values[first]))}.",
                (g.values[first],),
                (),
                (g.label,),
                ((0, first),),
                most,
            )
        )
    if len(groups) >= 3 or (not timed and len(groups) >= 2):
        index_hi = max(range(len(groups)), key=lambda i: groups[i].values[first])
        index_lo = min(range(len(groups)), key=lambda i: groups[i].values[first])
        for index, kind in ((index_hi, "highest"), (index_lo, "lowest")):
            g = groups[index]
            value = g.values[first]
            share = (
                percent(value, totals[first])
                if not timed and additive(plan, first) and len(keys) == 1
                else None
            )
            if kind == "lowest" and (plan.top and plan.order != "asc"):
                continue  # the lowest of a top N is not a finding
            share_en = f", {share}% of the total {show(totals[first])}" if share is not None else ""
            share_ar = (
                f"، أي {_bdi(f'{share}%')} من الإجمالي {_bdi(show(totals[first]))}"
                if share is not None
                else ""
            )
            ar_kind = "الأعلى" if kind == "highest" else "الأقل"
            out.append(
                Fact(
                    f"The {kind} {m.label.lower()} was {g.label}: {show(value)}{share_en}.",
                    f"{ar_kind} في {_AR_MEASURE[first]} كان {_bdi(g.label)}: "
                    f"{_bdi(show(value))}{share_ar}.",
                    (value, totals[first]) if share is not None else (value,),
                    (share,) if share is not None else (),
                    (g.label,),
                    ((index, first),),
                    kind,
                )
            )
    if len(groups) >= 2 and not (plan.top and plan.top < len(groups)):
        out += _spread(first, groups, currency)
    single = len(keys) == 1 and additive(plan, first)
    if single and (2 <= len(groups) <= 12 or plan.top) and totals[first] > 0:
        shares = [(i, g, percent(g.values[first], totals[first])) for i, g in enumerate(groups)]
        listed = ", ".join(f"{g.label} {p}%" for _i, g, p in shares)
        listed_ar = "، ".join(f"{_bdi(g.label)} {_bdi(f'{p}%')}" for _i, g, p in shares)
        out.append(
            Fact(
                f"Share of the total {m.label.lower()} ({show(totals[first])}): {listed}.",
                f"الحصة من إجمالي {_AR_MEASURE[first]} ({_bdi(show(totals[first]))}): {listed_ar}.",
                (totals[first],),
                tuple(p for _i, _g, p in shares if p is not None),
                tuple(g.label for _i, g, _p in shares),
                tuple((i, first) for i, _g, _p in shares),
                "share",
            )
        )
    if single and plan.top and len(groups) >= 2 and totals[first] > 0:
        out.append(_together(first, groups, totals[first], show))
    if not out and groups:
        g = groups[0]
        value = g.values[first]
        out.append(
            Fact(
                f"{m.label}, {g.label}: {show(value)}.",
                f"{_AR_MEASURE[first]}، {_bdi(g.label)}: {_bdi(show(value))}.",
                (value,),
                (),
                (g.label,),
                ((0, first),),
                "total",
            )
        )
    return out


MAX_LEAD_FACTS = 5


def lead_facts(found: Sequence[Fact]) -> list[Fact]:
    """The calculations written out when the model's summary did not pass: the first few."""

    return list(found)[:MAX_LEAD_FACTS]


def _change_rank(changes: Sequence[Fact], key: str, currency: str) -> Fact:
    """Which series rose most: by amount and by percent, which can differ."""

    m = measure(key)
    by_amount = max(changes, key=lambda f: f.sign * f.numbers[2])
    with_pct = [f for f in changes if f.percents]
    by_pct = max(with_pct, key=lambda f: f.sign * f.percents[0]) if with_pct else by_amount
    a_name, p_name = by_amount.labels[2], by_pct.labels[2]
    amount = display(m.kind, by_amount.numbers[2], currency)
    a_words = "rise" if by_amount.sign > 0 else "change"
    english = f"Largest {a_words} by amount: {a_name} ({amount})"
    arabic = f"الأكبر بالقيمة: {_bdi(a_name)} ({_bdi(amount)})"
    if by_pct.percents:
        pct = f"{by_pct.percents[0]}%"
        english += f"; by percent: {p_name} ({pct})"
        arabic += f"؛ بالنسبة: {_bdi(p_name)} ({_bdi(pct)})"
    return Fact(
        english + ".",
        arabic + ".",
        (by_amount.numbers[2],),
        by_pct.percents[:1],
        (a_name, p_name),
        (),
        "change_rank",
        0,
        ((a_name, "amount"), (p_name, "percent")),
    )


def _steps_of(key: str, groups: Sequence[Group], currency: str, plan: Plan) -> list[Fact]:
    """The largest rise and fall between neighbouring periods ("month to month")."""

    if plan.order:  # sorted by the figure, the neighbours are not next in time
        return []
    m = measure(key)
    pairs = list(pairwise(range(len(groups))))
    out = []
    for word, ar, pick in (("rise", "ارتفاع", max), ("fall", "انخفاض", min)):
        ia, ib = pick(pairs, key=lambda p: groups[p[1]].values[key] - groups[p[0]].values[key])
        a, b = groups[ia], groups[ib]
        change = b.values[key] - a.values[key]
        if (change > 0) != (word == "rise") or change == 0:
            continue
        amount = display(m.kind, abs(change), currency)
        pct = percent(change, a.values[key])
        pct_text = f" ({abs(pct)}%)" if pct is not None else ""
        out.append(
            Fact(
                f"Largest {word} from one {plan.time_dim or 'period'} to the next: "
                f"{a.label} to {b.label}, {amount}{pct_text}.",
                f"أكبر {ar} بين فترتين متتاليتين: من {_bdi(a.label)} إلى {_bdi(b.label)}، "
                f"{_bdi(amount)}{_bdi(pct_text)}.",
                (abs(change),),
                (abs(pct),) if pct is not None else (),
                (a.label, b.label),
                ((ia, key), (ib, key)),
                "step",
                1 if change > 0 else -1,
            )
        )
    return out


def _spread(key: str, groups: Sequence[Group], currency: str) -> list[Fact]:
    """How far the highest is above the lowest."""

    m = measure(key)
    hi = max(range(len(groups)), key=lambda i: groups[i].values[key])
    lo = min(range(len(groups)), key=lambda i: groups[i].values[key])
    if hi == lo:
        return []
    gap = groups[hi].values[key] - groups[lo].values[key]
    pct = percent(gap, groups[lo].values[key])
    amount = display(m.kind, gap, currency)
    pct_text = f" ({pct}% more)" if pct is not None else ""
    return [
        Fact(
            f"The highest, {groups[hi].label}, is {amount} above the lowest, "
            f"{groups[lo].label}{pct_text}.",
            f"الأعلى {_bdi(groups[hi].label)} يزيد على الأقل {_bdi(groups[lo].label)} بمقدار "
            f"{_bdi(amount)}{_bdi(pct_text)}.",
            (gap,),
            (pct,) if pct is not None else (),
            (groups[hi].label, groups[lo].label),
            ((hi, key), (lo, key)),
            "gap",
        )
    ]


def _together(
    first: str, groups: Sequence[Group], total: Decimal, show: Callable[[Decimal], str]
) -> Fact:
    """The top groups added up, and their share of everything counted."""

    together = sum((g.values[first] for g in groups), Decimal(0))
    part = percent(together, total)
    return Fact(
        f"The top {len(groups)} together: {show(together)}"
        + (f", {part}% of the total {show(total)}." if part is not None else "."),
        f"أعلى {len(groups)} معًا: {_bdi(show(together))}"
        + (f"، {_bdi(f'{part}%')} من الإجمالي." if part is not None else "."),
        (together, total),
        (part,) if part is not None else (),
        tuple(g.label for g in groups),
        tuple((i, first) for i in range(len(groups))),
        "together",
    )


def _change(
    key: str, groups: Sequence[Group], ia: int, ib: int, currency: str, series: str = ""
) -> Fact:
    """From the first group to the last, exact; the percentage to one decimal place."""

    m = measure(key)
    a, b = groups[ia], groups[ib]
    va, vb = a.values[key], b.values[key]
    change = vb - va
    pct = percent(change, va)
    if change == 0:
        words, ar = "did not change", "لم يتغير"
    else:
        words = "rose" if change > 0 else "fell"
        ar = "ارتفع" if change > 0 else "انخفض"

    def show(value: Decimal) -> str:
        return display(m.kind, value, currency)

    amount = show(abs(change))
    pct_text = f" ({abs(pct)}%)" if pct is not None and change != 0 else ""
    head = f"{series}: {m.label.lower()}" if series else m.label
    english = f"{head} {words} from {show(va)} in {a.label} to {show(vb)} in {b.label}" + (
        f", a change of {amount}{pct_text}." if change != 0 else "."
    )
    ar_head = f"{_bdi(series)}: {_AR_MEASURE[key]}" if series else _AR_MEASURE[key]
    arabic = (
        f"{ar_head} {ar} من {_bdi(show(va))} في {_bdi(a.label)} إلى "
        f"{_bdi(show(vb))} في {_bdi(b.label)}"
        + (f"، بفارق {_bdi(amount)}{_bdi(pct_text)}." if change != 0 else ".")
    )
    return Fact(
        english,
        arabic,
        (va, vb, abs(change)),
        (abs(pct),) if pct is not None else (),
        (a.label, b.label, *([series] if series else [])),
        ((ia, key), (ib, key)),
        "change",
        (change > 0) - (change < 0),
    )


_NUMBER = re.compile(
    r"(?<![\w.])(?:USD|US\$|\$)?\s*(-?\d[\d,]*(?:\.\d+)?)\s*"
    r"(%|percent\b|per cent\b|million\b|mn\b|m\b|bn\b|billion\b|k\b|thousand\b)?",
    re.I,
)
_SCALE = {
    "million": Decimal(10**6),
    "mn": Decimal(10**6),
    "m": Decimal(10**6),
    "bn": Decimal(10**9),
    "billion": Decimal(10**9),
    "k": Decimal(10**3),
    "thousand": Decimal(10**3),
}
_UP = re.compile(r"\b(?:rose|grew|grow|increased?|up|higher|gain(?:ed)?|growth|rise)\b", re.I)
_DOWN = re.compile(r"\b(?:fell|fall|declined?|decreased?|down|lower|drop(?:ped)?|shrank)\b", re.I)
_HIGH = re.compile(r"\b(?:highest|most|largest|biggest|top|best|leading|leads?)\b", re.I)
_LOW = re.compile(r"\b(?:lowest|least|smallest|worst|weakest)\b", re.I)
_CAUSE = re.compile(
    r"\b(?:because|due to|driven by|thanks to|caused|forecast|will|expect|predict|likely)\b", re.I
)


@dataclass(frozen=True, slots=True)
class Written:
    """A number written in a sentence, with the precision it was written to."""

    value: Decimal
    step: Decimal
    is_percent: bool
    at: int = 0  # where it is written in the sentence
    end: int = 0


def _written(text: str) -> list[Written]:
    out = []
    for match in _NUMBER.finditer(text):
        digits, unit = match.group(1).replace(",", ""), (match.group(2) or "").lower()
        try:
            value = Decimal(digits)
        except InvalidOperation:
            continue
        exponent = value.as_tuple().exponent
        step = Decimal(1).scaleb(exponent if isinstance(exponent, int) else 0)
        if unit in ("%", "percent", "per cent"):
            out.append(Written(value, step, True, match.start(1), match.end()))
            continue
        scale = _SCALE.get(unit, Decimal(1))
        out.append(Written(value * scale, step * scale, False, match.start(1), match.end()))
    return out


_COUNT_BEFORE = re.compile(r"\b(?:top|best|bottom|first|last|these|all|the)\s*$", re.I)
_COUNT_AFTER = re.compile(
    r"^\s*(?:products?|customers?|clients?|regions?|countr(?:y|ies)|tiers?|months?|"
    r"quarters?|years?|periods?|statuses|items?|groups?)\b",
    re.I,
)


def _counts(sentence: str, written: Written) -> bool:
    """Whether a small number counts the rows ("the top 5", "5 products"), not a figure."""

    return bool(
        _COUNT_BEFORE.search(sentence[: written.at]) or _COUNT_AFTER.search(sentence[written.end :])
    )


def _close(written: Written, value: Decimal) -> bool:
    """Rounded to the precision written, or cut there ("54.9M" for 54.96M)."""

    gap = abs(value) - abs(written.value)
    return abs(gap) * 2 <= written.step or (written.step > 1 and 0 <= gap < written.step)


def _spans(
    sentence: str, name: str, aliases: dict[str, set[str]] | None = None
) -> list[tuple[int, int]]:
    """Where a name is written, leaving out places where it is only the start of a longer
    name ("Platform" inside "Platform 2")."""

    found = [m.span() for m in re.finditer(rf"(?<!\w){re.escape(name)}(?!\w)", sentence)]
    if not found or not aliases:
        return found
    longer = {a for names in aliases.values() for a in names if len(a) > len(name) and name in a}
    covers = [
        m.span()
        for other in longer
        for m in re.finditer(rf"(?<!\w){re.escape(other)}(?!\w)", sentence)
    ]
    return [(a, b) for a, b in found if not any(c <= a and b <= d for c, d in covers)]


def _mentions(
    sentence: str, names: Iterable[str], aliases: dict[str, set[str]] | None = None
) -> list[tuple[int, int]]:
    return [span for name in names for span in _spans(sentence, name, aliases)]


CLAUSE_PENALTY = 60
_CLAUSE = re.compile(r"[,;]|\b(?:and|while|whereas|but|then|followed by)\b", re.I)
_LINK = re.compile(r"\s+(?:in|for|during|at)\s+", re.I)
_BACK = re.compile(
    r"\s*(?:[(:]|\bat|\bwith|\bof)?\s*(?:had|sold|was|were)?\s*(?:USD|US\$|\$)?\s*", re.I
)


def _gap(sentence: str, written: Written, span: tuple[int, int]) -> int:
    """How far a mention is from a number; "19.2M in Q3" ties the number to what follows."""

    start, end = span
    if start >= written.end:
        between = sentence[written.end : start]
        if _LINK.fullmatch(between):
            return 0
        # "Business +7.9M, Enterprise +18.1M": a name after a comma or "and" starts the next
        # item, so the number belongs to the name before it.
        apart = _CLAUSE.search(between) is not None
        return start - written.end + (CLAUSE_PENALTY if apart else 0)
    if _BACK.fullmatch(sentence[end : written.at]):
        return 0  # "Platform (USD 35.5M)", "Q3: 19.2M", "Gulf had 6.0M"
    return max(written.at - end, 1)


def _nearest(
    sentence: str, written: Written, named: Sequence[Group], aliases: dict[str, set[str]]
) -> list[Group]:
    """The named groups closest to a number: by each part's nearest mention, summed."""

    def distance(g: Group) -> int:
        parts = g.parts or (g.label,)
        total = 0
        for part in parts:
            spots = _mentions(sentence, [a for a in aliases[g.label] if _part_of(a, part)], aliases)
            spots += _mentions(sentence, [g.label], aliases)
            total += min((_gap(sentence, written, s) for s in spots), default=10_000)
        return total

    scored = sorted((distance(g), i) for i, g in enumerate(named))
    best = scored[0][0] if scored else 0
    return [named[i] for d, i in scored if d == best]


def check_summary(  # noqa: PLR0915 - one checking pass over the sentences
    sentences: Sequence[str],
    plan: Plan,
    groups: Sequence[Group],
    totals: dict[str, Decimal],
    found: Sequence[Fact],
) -> tuple[list[str], list[list[tuple[int, str]]]]:
    """Problems with the model's sentences (empty when every number is right), and the cells
    each sentence states, for its citations. A number next to a group's name must be that
    group's figure, or a calculation about it, or a total."""

    problems: list[str] = []
    cites: list[list[tuple[int, str]]] = []
    aliases = _aliases(groups)
    labels = sorted({a for names in aliases.values() for a in names}, key=len)
    labels += [p.label for p in plan.periods]
    small = {Decimal(len(groups)), Decimal(plan.top or 0), Decimal(len(plan.periods))}
    changes = [f for f in found if f.kind == "change"]
    series_at = {i for i, d in enumerate(plan.group_dims) if d != "period" and d not in TIME_DIMS}
    highest = next((f for f in found if f.kind == "highest"), None)
    lowest = next((f for f in found if f.kind == "lowest"), None)
    for number, sentence in enumerate(sentences, start=1):
        cited: list[tuple[int, str]] = []
        named = [g for g in groups if _names(sentence, g, aliases)] or [
            g  # "Business rose 7.9M": the series named without its periods
            for g in groups
            if len(g.parts) > 1
            and any(
                _says(sentence, a, aliases)
                for i, part in enumerate(g.parts)
                if i in series_at
                for a in aliases[g.label]
                if _part_of(a, part)
            )
        ]
        stripped = sentence
        for label in sorted(set(labels), key=len, reverse=True):
            stripped = re.sub(
                rf"(?<!\w){re.escape(label)}(?!\w)", lambda m: " " * len(m.group()), stripped
            )
        stripped = _YEAR.sub(lambda m: " " * len(m.group()), stripped)
        stripped = _DAY_OF_MONTH.sub(lambda m: " " * len(m.group()), stripped)
        if _CAUSE.search(sentence):
            problems.append(f"sentence {number}: state only what the figures show (no causes)")
        for written in _written(stripped):
            if written.value in small and _counts(sentence, written):
                continue
            near = _nearest(sentence, written, named, aliases) if named else []
            names = {g.label for g in near}
            if written.is_percent:
                pool = [f for f in found if not names or names & set(f.labels)] or list(found)
                if not any(_close(written, p) for f in pool for p in f.percents):
                    problems.append(
                        f"sentence {number}: {written.value}% is not a calculated value"
                        + (f" for {_join(sorted(names))}" if names else "")
                    )
                continue
            matches = [
                (i, key)
                for i, g in enumerate(groups)
                for key, value in g.values.items()
                if _close(written, value)
            ]
            in_totals = any(_close(written, v) for v in totals.values())
            in_facts = in_totals or any(_close(written, v) for f in found for v in f.numbers)
            if near:
                own = [(i, k) for i, k in matches if groups[i] in near]
                about = in_totals or any(
                    _close(written, v) for f in found if names & set(f.labels) for v in f.numbers
                )
                if not own and not about:
                    problems.append(
                        f"sentence {number}: {written.value:,} is not the figure of "
                        f"{_join(sorted(names))}"
                    )
                    continue
                matches = own or matches
            if matches:
                cited.extend(matches[:1])
            elif not in_facts and written.value not in small:
                problems.append(f"sentence {number}: {written.value:,} is not in the table")
        named_labels = {g.label for g in named} | {
            part
            for g in groups
            for part in g.parts
            if len(g.parts) > 1
            and any(_says(sentence, a, aliases) for a in aliases[g.label] if _part_of(a, part))
        }
        relevant = [f for f in changes if named_labels & set(f.labels)]
        if not relevant and len(changes) == 1:
            relevant = changes
        signs = {f.sign for f in relevant}
        if len(signs) == 1:
            sign = signs.pop()
            up, down = bool(_UP.search(sentence)), bool(_DOWN.search(sentence))
            if up and not down and sign < 0:
                problems.append(f"sentence {number}: the figures fell, they did not rise")
            if down and not up and sign > 0:
                problems.append(f"sentence {number}: the figures rose, they did not fall")
        one = named[0].label if len(named) == 1 else None
        high, low = bool(_HIGH.search(sentence)), bool(_LOW.search(sentence))
        if one and highest and high and not low and one not in highest.labels:
            problems.append(f"sentence {number}: {one} is not the highest")
        if one and lowest and low and not high and one not in lowest.labels:
            problems.append(f"sentence {number}: {one} is not the lowest")
        problems += [f"sentence {number}: {p}" for p in _most_change(sentence, found, named_labels)]
        cites.append(list(dict.fromkeys(cited)))
    return problems, cites


_MOST = re.compile(
    r"\b(?:most|largest|biggest|highest|strongest|fastest|greatest|steepest|sharpest)\b", re.I
)
_STEP_WORDS = re.compile(
    r"\b(?:monthly|quarterly|month[- ](?:to|on|over)[- ]month|quarter[- ](?:to|on|over)[- ]"
    r"quarter|from one (?:month|quarter|period) to the next|single[- ]month)\b",
    re.I,
)


def _most_change(sentence: str, found: Sequence[Fact], named: set[str]) -> list[str]:
    """ "X grew the most" must be the series that rose most (by amount, or by percent when
    the sentence gives a percent); "the largest monthly increase" must be the step."""

    if not (_MOST.search(sentence) and _UP.search(sentence)):
        return []
    out = []
    rank = next((f for f in found if f.kind == "change_rank"), None)
    if rank is not None:
        series = {f.labels[2] for f in found if f.kind == "change" and len(f.labels) > 2}
        claimed = [name for name in series if name in named]
        if len(claimed) == 1:
            has_pct = any(w.is_percent for w in _written(sentence))
            has_amount = any(not w.is_percent for w in _written(sentence))
            by = {kind: name for name, kind in rank.ranks}
            if has_pct and not has_amount:
                want = {by["percent"]} if "percent" in by else set()
            elif has_amount and not has_pct:
                want = {by["amount"]}
            else:
                want = set(by.values())
            if claimed[0] not in want:
                out.append(
                    f"{claimed[0]} did not rise the most ({rank.english.rstrip('.')}); say "
                    "whether it is by amount or by percent"
                )
    step = next((f for f in found if f.kind == "step" and f.sign > 0), None)
    if step is not None and _STEP_WORDS.search(sentence):
        amounts = [w for w in _written(sentence) if not w.is_percent]
        if amounts and not any(_close(w, step.numbers[0]) for w in amounts):
            out.append(f"the largest rise from one period to the next is: {step.english}")
    return out


def _aliases(groups: Sequence[Group]) -> dict[str, set[str]]:
    """How a sentence may name each group: its label and parts, and for months the full
    name ("November 2025"), without the year when every group is in the same year."""

    years = {p[-4:] for g in groups for p in g.parts if p[-4:].isdigit()}
    out: dict[str, set[str]] = {}
    for g in groups:
        names = {g.label, *g.parts}
        for part in g.parts:
            short, _, year = part.partition(" ")
            if short in _MONTH_ABBR and year.isdigit():
                full = calendar.month_name[_MONTH_ABBR[short]]
                names |= {f"{full} {year}", *([full, short] if len(years) == 1 else [])}
            if short.startswith("Q") and year.isdigit() and len(years) == 1:
                names.add(short)
        for part in g.parts or (g.label,):
            names |= _COUNTRY_ALIASES.get(part, set())
        out[g.label] = names
    return out


_COUNTRY_ALIASES = {
    "United Arab Emirates": {"UAE", "the UAE", "U.A.E.", "Emirates", "the Emirates"},
}


_MONTH_ABBR = {calendar.month_abbr[i]: i for i in range(1, 13)}


def _names(sentence: str, group: Group, aliases: dict[str, set[str]]) -> bool:
    """Whether the sentence names this group: its label, or every part of it."""

    if _says(sentence, group.label, aliases):
        return True
    if len(group.parts) <= 1:
        return any(_says(sentence, a, aliases) for a in aliases[group.label])
    return all(
        any(_says(sentence, a, aliases) for a in aliases[group.label] if _part_of(a, part))
        for part in group.parts
    )


def _part_of(alias: str, part: str) -> bool:
    if alias in _COUNTRY_ALIASES.get(part, ()):
        return True
    short = part.partition(" ")[0]
    full = calendar.month_name[_MONTH_ABBR[short]] if short in _MONTH_ABBR else short
    return alias in (part, short) or alias.startswith(full)


def _says(sentence: str, name: str, aliases: dict[str, set[str]] | None = None) -> bool:
    return bool(_spans(sentence, name, aliases))


MAX_SUMMARY_SENTENCES = 4


def parse_summary(text: str) -> list[str]:
    raw = _json_object(text)
    sentences = raw.get("sentences", raw.get("summary"))
    if isinstance(sentences, str):
        sentences = [x for x in re.split(r"(?<=[.!?])\s+(?=[A-Z])", sentences.strip()) if x]
    if isinstance(sentences, list):
        sentences = sentences[:MAX_SUMMARY_SENTENCES]
    if not isinstance(sentences, list) or not sentences:
        raise MalformedOutput("invalid_sentences")
    out = []
    for item in sentences:
        value = item.get("text") if isinstance(item, dict) else item
        if not isinstance(value, str) or not value.strip() or len(value) > 600:
            raise MalformedOutput("invalid_sentences")
        out.append(" ".join(value.split()))
    return out


def plan_check_answer(text: str) -> tuple[bool, str]:
    raw = _json_object(text)
    answers = raw.get("answers")
    if not isinstance(answers, bool):
        raise MalformedOutput("invalid_check")
    problem = raw.get("problem")
    return answers, str(problem)[:300] if isinstance(problem, str) else ""


@dataclass(slots=True)
class Built:
    """The published table of an analysis (the same shape as other sales reports)."""

    columns: list[dict[str, str]]
    rows: list[list[dict[str, Any]]]
    row_labels: list[str]
    citations: list[dict[str, Any]]
    cite_ids: dict[tuple[int, str], str] = field(default_factory=dict)


def build_table(plan: Plan, groups: Sequence[Group], evidence_id: str, currency: str) -> Built:
    columns = [{"key": m, "label": measure(m).label, "type": measure(m).kind} for m in plan.shown()]
    built = Built(columns, [], [g.label for g in groups], [])
    many = len(groups) > 1
    for index, g in enumerate(groups):
        cells = []
        for key in plan.shown():
            mm = measure(key)
            cid = f"c{len(built.citations) + 1}"
            built.cite_ids[index, key] = cid
            source_column = "net_sales" if key == AVERAGE.key else key
            ref = {"evidence_id": evidence_id, "row": g.row, "column": source_column}
            label = mm.label + (f", {g.label}" if many else "")
            if key == AVERAGE.key:
                label += " (net sales \u00f7 orders)"
            built.citations.append({"citation_id": cid, **ref, "label": label})
            value = g.values[key]
            cells.append(
                {
                    "column": key,
                    "value": int(value) if mm.kind == "integer" else format(value, "f"),
                    "display": display(mm.kind, value, currency),
                    "ref": ref,
                    "citation_id": cid,
                }
            )
        built.rows.append(cells)
    return built


def chart_spec(plan: Plan, groups: Sequence[Group]) -> dict[str, Any]:
    """What the figure draws: the chart kind, the bar and line measures and the axes."""

    chart, note = fit_chart(plan, plan.chart, len(groups))
    notes = [*plan.notes, *([note] if note else [])]
    money = [m for m in plan.shown() if measure(m).kind == "money"]
    counts = [m for m in plan.shown() if measure(m).kind == "integer"]
    bars = plan.measures[0]
    line = None
    if chart == "bars_line":
        bars = money[0] if money else plan.measures[0]
        line = next((m for m in plan.measures if m in counts), counts[0] if counts else None)
    elif chart == "line":
        bars = plan.measures[0]
    spec: dict[str, Any] = {"kind": chart, "bars": bars, "line": line, "notes": notes}
    if chart == "grouped_bars" and len(plan.group_dims) == 2:
        time_second = plan.group_dims[1] in TIME_DIMS or plan.group_dims[1] == "period"
        x, series = (1, 0) if time_second else (0, 1)
        spec["x"] = [g.parts[x] for g in groups]
        spec["series"] = [g.parts[series] for g in groups]
    return spec


def unsupported_message(reason: str) -> str:
    """The refusal when the sales data cannot answer: what is missing, and what it holds."""

    what = " ".join(reason.split())[:80].rstrip(".") or "that"
    return (
        f"The sales data can't answer this ({what}). It holds orders, products, customers and "
        "invoices in USD up to the latest import: I can show net, tax and gross sales, orders, "
        "units, customers, average order value and invoiced amounts, by month, quarter or "
        "year, region, country, customer, product, product tier or status, as totals, "
        "trends, top lists, comparisons and shares."
    )


FORECAST = re.compile(r"\b(?:forecast|predict|project(?:ed|ion)?|estimate|expect)", re.I)


def no_split_reason(question: str) -> str | None:
    """For "by week" or "daily": what to ask instead, since the data has months at most."""

    found = _ASKED_NO_SPLIT.search(question)
    if found is None:
        return None
    kind = "weekly" if "week" in found.group(0).lower() else "daily"
    asked = _ASKED_NO_SPLIT.sub("", question).strip().rstrip(".?! ")
    return (
        f"the data has no {kind} split; ask for the same period by month, for example "
        f"\u201cMonthly {asked[:1].lower()}{asked[1:]}\u201d"
    )


def unplanned_message(reason: str) -> str:
    """The refusal when no plan passed the checks: say so, and what can be asked."""

    why = " ".join(reason.split())[:240].rstrip(".")
    return (
        "I couldn't build a checked analysis for this question"
        + (f" ({why})" if why else "")
        + ". Try asking it more directly. The sales data holds net, tax and gross sales, "
        "orders, units, customers, average order value and invoiced amounts, by month, "
        "quarter or year, region, country, customer, product, product tier or status, as "
        "totals, trends, top lists, comparisons and shares."
    )


def needs_customers(plan: Plan) -> bool:
    return "customer" in plan.dims or "customer" in dict(plan.filters)


def vocab_sql() -> str:
    """The values of every filterable dimension except customers (looked up when needed)."""

    parts = [
        "SELECT 'region' AS dim, o.region AS value FROM reporting.sales_orders o GROUP BY 2",
        "SELECT 'country', c.country FROM reporting.sales_customers c GROUP BY 2",
        "SELECT 'product', p.name FROM reporting.sales_products p GROUP BY 2",
        "SELECT 'tier', p.tier FROM reporting.sales_products p GROUP BY 2",
        "SELECT 'order_status', o.status FROM reporting.sales_orders o GROUP BY 2",
        "SELECT 'invoice_status', i.status FROM reporting.sales_invoices i GROUP BY 2",
    ]
    return " UNION ALL ".join(parts)


def customer_sql(names: Iterable[str]) -> str:
    likes = " OR ".join(
        f"lower(c.name) LIKE {_literal('%' + _plain(n).replace(' ', '%') + '%')}" for n in names
    )
    where = f"WHERE {likes}"  # names quoted by _literal
    return f"SELECT c.name AS value FROM reporting.sales_customers c {where} GROUP BY 1"  # noqa: S608


def vocab_from(rows: Iterable[Sequence[Any]], customers: Iterable[str] = ()) -> Vocab:
    values: dict[str, list[str]] = {}
    for dim, value in rows:
        if value is not None:
            values.setdefault(str(dim), []).append(str(value))
    values["customer"] = [str(c) for c in customers]
    return Vocab({k: tuple(sorted(set(v))) for k, v in values.items()})


def asked_customers(text: str) -> list[str]:
    """The customer names a plan filters on, to look up before it is checked."""

    try:
        raw = _json_object(text)
    except MalformedOutput:
        return []
    filters = raw.get("filters")
    if not isinstance(filters, dict):
        return []
    names = _strings(filters.get("customer")) or []
    return [n for n in names if _plain(n)][:5]
