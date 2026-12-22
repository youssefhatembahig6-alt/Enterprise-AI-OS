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
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from itertools import pairwise
from typing import Any, Literal

from app.reporting.contracts import Period
from app.reporting.ledger_scope import FULFILLED, INVOICE_JOIN, invoice_population
from app.reporting.line_coverage import lines_sql
from app.reporting.prompts import MalformedOutput, _json_object, format_money
from app.reporting.provenance import unsupported_source
from app.reporting.router import day_period, span, written_period

MAX_GROUPS = 36
MAX_PERIODS = 12
MAX_TOP = 20
MAX_MEASURES = 3
DEFAULT_CUSTOMER_TOP = 10

Source = Literal["orders", "lines", "invoices"]
Kind = Literal["money", "integer", "percent"]
DateBasis = Literal["order_date", "issue_date"]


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
        # Cancelled orders among every order counted (the plan then counts every status).
        Measure(
            "cancelled_orders",
            "Cancelled orders",
            "integer",
            {"orders": "count(*) FILTER (WHERE o.status = 'CANCELLED')"},
            "cancelled orders",
        ),
        # The single largest order's net value (not a sum: never added up across groups).
        Measure(
            "largest_order",
            "Largest single order (net)",
            "money",
            {"orders": "max(o.subtotal)"},
            "largest single order (net)",
        ),
        # The whole net value of the orders that contain a matching product line, each order
        # counted once (never once per matching line): only in the order roll-up query.
        Measure(
            "order_value",
            "Net value of the matching orders (each order once)",
            "money",
            {"lines": "sum(o.subtotal)"},
            "the whole net value of the matching orders (each order counted once)",
        ),
    )
}
# Worked out here from two queried measures, with exact decimals.
AVERAGE = Measure("average_order", "Average order value", "money", {}, "average order value")
RATE = Measure(
    "cancellation_rate",
    "Cancellation rate (cancelled ÷ all orders)",
    "percent",
    {},
    "cancellation rate (cancelled orders ÷ all orders of every status)",
)
LARGEST_SHARE = Measure(
    "largest_order_pct",
    "Largest order's share of net sales (%)",
    "percent",
    {},
    "the largest single order's share of net sales",
)
TAX_RATE = Measure(
    "tax_pct",
    "Tax as % of net sales",
    "percent",
    {},
    "tax as a percentage of net sales",
)
# A derived measure and the two queried measures it is worked out from (part, whole).
DERIVED: dict[str, tuple[str, str]] = {
    AVERAGE.key: ("net_sales", "orders"),
    RATE.key: ("cancelled_orders", "orders"),
    LARGEST_SHARE.key: ("largest_order", "net_sales"),
    TAX_RATE.key: ("tax", "net_sales"),
}
# The worked-out percentages (a group's own figure, not a share of a total).
DERIVED_PERCENTS = frozenset({RATE.key, LARGEST_SHARE.key, TAX_RATE.key})
ALL_MEASURES = (*MEASURES, AVERAGE.key, RATE.key, LARGEST_SHARE.key, TAX_RATE.key)
# What the model may call a measure, read as the catalogue's name.
MEASURE_ALIASES = {
    "sales": "net_sales",
    "revenue": "net_sales",
    "net_revenue": "net_sales",
    "order_count": "orders",
    "invoices": "orders",
    "invoice_count": "orders",
    "number_of_orders": "orders",
    "distinct_customers": "customers",
    "unique_customers": "customers",
    "customer_count": "customers",
    "units_sold": "units",
    "quantity": "units",
    "aov": "average_order",
    "average_order_value": "average_order",
    "cancelled": "cancelled_orders",
    "cancellations": "cancelled_orders",
    "cancelled_count": "cancelled_orders",
    "cancelled_percentage": "cancellation_rate",
    "cancellation_percentage": "cancellation_rate",
    "cancelled_rate": "cancellation_rate",
    "cancel_rate": "cancellation_rate",
    "basket_value": "order_value",
    "order_net_value": "order_value",
    "matching_order_value": "order_value",
    "orders_net_value": "order_value",
    "whole_order_value": "order_value",
    "largest_order_value": "largest_order",
    "max_order": "largest_order",
    "max_order_value": "largest_order",
    "biggest_order": "largest_order",
    "largest_single_order": "largest_order",
    "largest_order_share": "largest_order_pct",
    "largest_order_percent": "largest_order_pct",
    "tax_rate": "tax_pct",
    "tax_percentage": "tax_pct",
    "tax_share": "tax_pct",
    "effective_tax_rate": "tax_pct",
}

TIME_DIMS = ("day", "month", "quarter", "year")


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
        Dim("sku", "p.sku", "products", "SKU"),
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
    date_basis: DateBasis = "order_date"  # invoices may be dated by their issue date
    # Calculations the question asks for beyond the table (app.reporting.requirements):
    # "total_row", "overlap", "difference", "share_change", "share_gap", "dependent_rank",
    # "customer_names".
    extras: tuple[str, ...] = ()
    focus: tuple[str, ...] = ()  # group labels the question names ("Gulf")
    # The asked days after the end of the data (the periods hold only the covered part).
    uncovered: tuple[Period, ...] = ()
    # Orders in this currency only: data in more than one currency is reported one currency
    # at a time (no verified conversion rule), never added into one total.
    currency: str | None = None
    invoice_snapshot: date | None = None
    all_invoices: bool = False
    customer_region: bool = False

    def invoice_scope(self) -> tuple[str, str]:
        if not self.invoice_snapshot:
            return "", ""
        day = self.invoice_snapshot
        scope = "all data" if self.all_invoices else "by issue date"
        scope_ar = "كل البيانات" if self.all_invoices else "حسب تاريخ الإصدار"
        return (
            f"{self.invoice_label} as of {day.day} {day:%B %Y} ({day}), fulfilled orders, {scope}",
            f"{self.invoice_label_ar} في {day}، الطلبات المنفذة، {scope_ar}",
        )

    @property
    def invoice_label(self) -> str:
        if self.dims == ("invoice_status",):
            return "Invoice status"
        return (
            "Overdue"
            if dict(self.filters).get("invoice_status") == ("OVERDUE",)
            else "Outstanding (open and overdue)"
        )

    @property
    def invoice_label_ar(self) -> str:
        if self.dims == ("invoice_status",):
            return "حالة الفواتير"
        return (
            "المتأخرة"
            if dict(self.filters).get("invoice_status") == ("OVERDUE",)
            else "المستحقة (المفتوحة والمتأخرة)"
        )

    @property
    def compared(self) -> bool:
        return len(self.periods) > 1

    @property
    def date_column(self) -> str:
        return "i.issue_date" if self.date_basis == "issue_date" else "o.order_date"

    def label(self, key: str) -> str:
        """A measure's label in this plan: on invoices an order count counts invoices."""

        if key == "orders" and self.source == "invoices":
            return "Invoices"
        if key == "net_sales" and "order_value" in self.measures:
            return "Net sales of the matching product lines"
        return measure(key).label

    def words(self, key: str) -> str:
        if key == "orders" and self.source == "invoices":
            return "invoices"
        if key == "orders" and self.source == "lines" and dict(self.filters).get("product"):
            return "orders (each counted once)"
        if key == "net_sales" and "order_value" in self.measures:
            return "net sales of the matching product lines only"
        return measure(key).words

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

        out = [m for m in self.measures if m not in DERIVED]
        for key in self.measures:
            if key in DERIVED:
                out += [m for m in DERIVED[key] if m not in out]
        return tuple(out)

    def shown(self) -> tuple[str, ...]:
        """The table's columns, in the asked order, then what an average was worked from."""

        out = list(self.measures)
        out += [m for m in self.queried() if m not in out]
        return tuple(out)

    def share_keys(self) -> tuple[str, ...]:
        """The measures given a share of their total, one column each ("net_sales_share")."""

        if not (self.shares and self.group_dims):
            return ()
        return tuple(f"{m}_share" for m in self.measures if m not in DERIVED and additive(self, m))

    def columns(self) -> tuple[str, ...]:
        """Every column of the table: the measures, then shares and a difference."""

        out = [*self.shown(), *self.share_keys()]
        if "difference" in self.extras and difference_pair(self):
            out.append("difference")
        return tuple(out)

    def column_label(self, key: str) -> str:
        if key.endswith("_share"):
            base = key[: -len("_share")]
            whole = "its period's" if self.per_period_shares else "the"
            return f"Share of {whole} total {self.label(base).lower()} (%)"
        if key == "difference":
            a, b = difference_pair(self) or ("", "")
            return f"Difference ({self.label(a).lower()} \u2212 {self.label(b).lower()})"
        return self.label(key)

    def column_kind(self, key: str) -> Kind:
        if key.endswith("_share"):
            return "percent"
        if key == "difference":
            a, _b = difference_pair(self) or ("orders", "")
            return measure(a).kind
        return measure(key).kind

    @property
    def per_period_shares(self) -> bool:
        """Shares of a split by period and item are of each period's own total."""

        keys = self.group_dims
        return len(keys) == 2 and (
            keys[0] == "period" or keys[0] in TIME_DIMS or keys[1] in TIME_DIMS
        )

    def describe(self) -> str:  # noqa: PLR0915 - one pass over the plan's parts
        """The plan in words, written by rules (shown to the employee and to the checker)."""

        if self.customer_region:
            filters = dict(self.filters)
            return (
                f"Customers with orders in {self.whole.label}, country {filters['country'][0]}, "
                f"recorded sales region {filters['region'][0]}, all order statuses"
            )
        if self.invoice_snapshot:
            return f"{self.invoice_scope()[0]} — invoice count and amount issued {self.whole.label}"
        statuses = dict(self.filters).get("invoice_status", ())
        kind = _join([show_value("invoice_status", v).lower() for v in statuses], "or")

        def words(key: str) -> str:
            # "overdue invoice amount": the words of the question, not a filter after them
            return f"{kind} invoice amount" if key == "invoiced" and kind else self.words(key)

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
        if self.share_keys():
            if self.per_period_shares:
                text += ", with each one's share of its period's total"
            elif len(self.dims) == 1 or self.compared:
                scope = [
                    f"{CATEGORY_DIMS[k].words} {_join([show_value(k, v) for v in vs], 'or')}"
                    for k, vs in self.filters
                    if k in CATEGORY_DIMS
                ]
                whole = f"all {words(self.measures[0])}" + (
                    f" of {_join(scope)}" if scope else " of the company"
                )
                text += f", with each one's share of the total (the denominator: {whole})"
        # Splits by time are always shown in time order: say "highest first" only when true.
        if self.order and not self.top and _by_value(self.group_dims):
            text += ", lowest first" if self.order == "asc" else ", highest first"
        if self.compared:
            text += ", " + _join([p.label for p in self.periods]) + " compared"
        else:
            text += f", {self.periods[0].label}"
            if self.periods[0].kind == "days" and self.time_dim not in (None, "day"):
                text += f" (only those days, in each {self.time_dim})"
        for key, values in self.filters:
            shown = _join([show_value(key, v) for v in values], "or")
            if key == "invoice_status":
                if "invoiced" not in self.measures:
                    text += f", {shown.lower()} invoices only"
            elif key == "product":
                text += f", product {shown} only (no other product, however similar its name)"
            else:
                text += (
                    f", {CATEGORY_DIMS[key].words} {_join([show_value(key, v) for v in values])}"
                )
        if self.source == "invoices":
            if "invoice_status" not in dict(self.filters):
                text += " (invoices of every status)"
            if self.date_basis == "issue_date":
                text += " by invoice issue date"
        elif self.statuses:
            text += f" ({_join([s.lower() for s in self.statuses], 'or')} orders)"
        else:
            text += " (orders of every status)"
        extra = [EXTRA_WORDS[e](self) for e in self.extras if e in EXTRA_WORDS]
        if extra:
            text += "; also " + _join([e for e in extra if e])
        return text

    def title(self) -> str:
        text = self.describe()
        return text[:1].upper() + text[1:]


def _plural(word: str) -> str:
    if word.endswith("y") and not word.endswith(("ay", "ey", "oy")):
        return word[:-1] + "ies"
    return word + ("es" if word.endswith("s") else "s")


def measure(key: str) -> Measure:
    if key == AVERAGE.key:
        return AVERAGE
    if key == RATE.key:
        return RATE
    if key == LARGEST_SHARE.key:
        return LARGEST_SHARE
    if key == TAX_RATE.key:
        return TAX_RATE
    return MEASURES[key]


def difference_pair(plan: Plan) -> tuple[str, str] | None:
    """The two asked figures of the same kind whose difference is asked (first minus second)."""

    same = [m for m in plan.measures if measure(m).kind != "percent"]
    for a, b in pairwise(same):
        if measure(a).kind == measure(b).kind:
            return a, b
    return None


def _extra_total(plan: Plan) -> str:
    return f"the figures for {plan.whole.label} as a whole (a total row)"


def _extra_difference(plan: Plan) -> str:
    pair = difference_pair(plan)
    if pair is None:
        return ""
    return f"the difference {plan.words(pair[0])} minus {plan.words(pair[1])}"


def _extra_overlap(plan: Plan) -> str:
    return "the customers in both periods and in either period (each customer counted once)"


def _extra_share_change(plan: Plan) -> str:
    who = _join(list(plan.focus)) or "each one"
    return f"the change in {who}'s share in percentage points"


def _extra_share_gap(plan: Plan) -> str:
    who = _join(list(plan.focus)) or "each one"
    names = _join([plan.words(m) for m in plan.measures if m not in DERIVED][:2])
    return f"{who}'s shares of {names}, their two denominators and the gap in percentage points"


def _extra_rank(plan: Plan) -> str:
    if len(plan.measures) < 2:
        return ""
    a, b = plan.words(plan.measures[0]), plan.words(plan.measures[1])
    if plan.top and plan.top > 1:
        return (
            f"each one's rank by {a} and by {b} among all of them, and the biggest gap "
            "between its two ranks"
        )
    lead = "the lowest" if plan.order == "asc" else "the leader"
    return f"{lead} by {a} (ties named) and its rank by {b} among all of them"


def _extra_names(plan: Plan) -> str:
    return (
        "whether the orders name actual customers (orders under the placeholder customer "
        "“Uploaded file” have no customer name)"
    )


EXTRA_WORDS: dict[str, Callable[[Plan], str]] = {
    "total_row": _extra_total,
    "difference": _extra_difference,
    "overlap": _extra_overlap,
    "share_change": _extra_share_change,
    "share_gap": _extra_share_gap,
    "dependent_rank": _extra_rank,
    "customer_names": _extra_names,
    "spread": lambda _plan: "how far the highest is above the lowest",
    "product_tier": lambda _plan: (
        "each product named with its tier (a name sold in two tiers is two products)"
    ),
    "together": lambda plan: (
        f"what share the {'bottom' if plan.order == 'asc' else 'top'} {plan.top} make together"
    ),
}
PLACEHOLDER_CUSTOMER = "Uploaded file"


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


def _periods(raw: Any, problems: list[str], flags: list[str] | None = None) -> tuple[Period, ...]:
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
        # "Q1, Q2 and the whole of H1": the whole is the total of its parts, not a third
        # period. It is dropped here and asked for as a total row.
        if len(periods) >= 3:
            outer = [
                p
                for p in periods
                if all(p.start <= q.start and q.end <= p.end for q in periods if q is not p)
            ]
            if len(outer) == 1:
                periods = [p for p in periods if p is not outer[0]]
                if flags is not None:
                    flags.append("total_row")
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
    if grain == "day":
        return (period.end - period.start).days + 1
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
    measures = [MEASURE_ALIASES.get(m.strip().lower(), m.strip().lower()) for m in measures]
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
        notes.append("The data has no weekly split; shown by month.")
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
        problems.append("use only one of day, month, quarter and year")
    if dims and dims[0] in TIME_DIMS and len(dims) == 2:
        dims = [dims[1], dims[0]]  # the category first, so "top" applies to it

    flags: list[str] = []
    periods = _periods(raw.get("periods"), problems, flags)
    time_dim = next((d for d in dims if d in TIME_DIMS), None)
    if len(periods) > 1 and time_dim:
        if all(_is_step(p, time_dim) for p in periods):
            # "Q1 and Q4 2025" split by quarter: the periods already are the quarters.
            dims = [d for d in dims if d != time_dim]
        elif all(b.start == a.end + timedelta(days=1) for a, b in pairwise(periods)):
            # Back-to-back periods split by month: one span, split by month.
            joined = _from_to(periods[0], periods[-1])
            periods = (joined,) if joined else periods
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

    # A split by something filtered to one value has one group: it is the filter alone.
    dims = [d for d in dims if not (d in filters and len(filters[d]) == 1 and d in CATEGORY_DIMS)]
    focus: list[str] = []
    asks_share = bool(_SHARE_ASK.search(question))
    others = [d for d in dims if d in CATEGORY_DIMS]
    if asks_share and not others and not any(d in TIME_DIMS for d in dims):
        # "Gulf's share of company sales": the share of one region needs every region in
        # the denominator, so the region is a split (with Gulf named), not a filter.
        for dim in ("region", "country", "tier", "product"):
            if len(filters.get(dim, ())) == 1 and dim not in dims:
                focus.append(show_value(dim, filters.pop(dim)[0]))
                dims.insert(0, dim)
                break

    used = set(dims) | set(filters)
    lines = (
        "units" in measures or "order_value" in measures or bool(used & {"product", "tier", "sku"})
    )
    invoices = "invoiced" in measures or "invoice_status" in used
    source: Source = "orders"
    if lines and invoices:
        problems.append("products and invoices cannot be combined in one analysis")
    elif lines:
        source = "lines"
    elif invoices:
        source = "invoices"
    for key in measures:
        if key not in DERIVED and source not in MEASURES[key].sql:
            where = {"lines": "by product", "invoices": "with invoices", "orders": "by order"}
            problems.append(f"{MEASURES[key].words} is not available {where[source]}")
    if AVERAGE.key in measures and source == "invoices":
        problems.append("average order value is not available with invoices")
    rates = {"cancelled_orders", RATE.key} & set(measures)
    if rates and source != "orders":
        problems.append("cancellations are counted by order: drop the product or invoice parts")
    if rates and "order_status" in filters:
        problems.append(
            "a cancellation rate counts orders of every status in its denominator: do not "
            "filter on order status"
        )
    if "order_value" in measures:
        if not (filters.get("product") or filters.get("tier")):
            problems.append("the net value of matching orders needs a product or tier filter")
        if {"product", "tier"} & set(dims):
            problems.append(
                "the net value of matching orders cannot be split by product or tier (an order "
                "can hold several products)"
            )

    statuses: tuple[str, ...] = tuple(default_statuses)
    if "order_status" in filters:
        statuses = filters.pop("order_status")
    elif source == "invoices":
        statuses = FULFILLED
    elif "order_status" in dims or rates:
        statuses = ()

    date_basis: DateBasis = "order_date"
    by_issue = str(raw.get("date") or "").lower() in ("issue_date", "invoice_date", "issued")
    if source == "invoices" or by_issue or _ISSUED.search(question):
        if source == "invoices":
            date_basis = "issue_date"
        elif _ISSUED.search(question):
            problems.append(
                "the question dates invoices by their issue date: measure invoiced amounts "
                "(invoices) so the issue date can be used"
            )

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
        if time == "day" and len(periods) == 1 and _steps(periods[0], "day") > MAX_GROUPS:
            # Too many days to list one by one: the nearest split that fits is the month.
            dims = ["month" if d == "day" else d for d in dims]
            time = "month"
            notes.append(
                f"More than {MAX_GROUPS} days cannot be listed one by one; shown by month."
            )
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
        shares=asks_share,
        date_basis=date_basis,
        extras=tuple(flags),
        focus=tuple(focus),
    )
    chart, note = fit_chart(plan, asked_chart)
    notes += [note] if note else []
    return Plan(**{**_fields(plan), "chart": chart, "notes": tuple(notes)})


def _is_step(period: Period, grain: str) -> bool:
    """Whether a period is one whole step of a split ("Q1 2025" for quarter)."""

    if grain == "day":
        return period.start == period.end
    if grain == "month":
        return period.kind == "month"
    if grain == "quarter":
        return period.kind == "quarter"
    return period.kind == "range" and period.label == str(period.start.year)


# "Invoices issued in Q1": dated by the invoice issue date, not the order date.
_ISSUED = re.compile(
    r"\b(?:issued|issue\s+date|invoice\s+date|date\s+of\s+issue|invoiced\s+(?:in|on|during|between))\b"
    r"|تاريخ الفاتورة"
    r"|صدرت",
    re.I,
)


_NO_SUCH_SPLIT = {
    "week": "weekly",
    "weekly": "weekly",
    "weeks": "weekly",
}
_NEAREST_DIM = {
    **dict.fromkeys(_NO_SUCH_SPLIT, "month"),
    "daily": "day",
    "days": "day",
    "date": "day",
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
# "by week", "daily"; not "each day's amount" for named days, which are periods compared.
_ASKED_NO_SPLIT = re.compile(r"\b(?:by|per|each|every)\s+week\b(?!['\u2019])|\bweekly\b", re.I)
# A share of a whole: "share", "what percentage of sales", "% of the total". Not a
# percentage change or a rate ("percentage growth", "cancellation percentage").
_SHARE_ASK = re.compile(
    r"\b(?:shares?|proportion|portion|contribut\w*)\b"
    r"|\bpercent(?:age)?\s+(?:of|each|did|do|does|was|were|is)\b|%\s*of\b|\bwhat\s+%"
    r"|\u062d\u0635\u0629|\u0646\u0633\u0628\u0629 \u0643\u0644",
    re.I,
)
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
        sql = INVOICE_JOIN
    else:
        sql = "reporting.sales_orders o"
    if "customers" in needs:
        sql += " JOIN reporting.sales_customers c ON c.id = o.customer_id"
    return sql


def _between(period: Period, column: str = "o.order_date") -> str:
    return (
        f"{column} >= DATE '{period.start.isoformat()}'"
        f" AND {column} <= DATE '{period.end.isoformat()}'"
    )


def _filters(plan: Plan) -> list[str]:
    clauses = []
    if plan.invoice_snapshot:
        if plan.source != "invoices" or plan.statuses != FULFILLED:
            raise ValueError("Invalid invoice snapshot scope")
        clauses.append(invoice_population(f"DATE '{plan.invoice_snapshot.isoformat()}'"))
    elif plan.statuses:
        clauses.append(f"o.status IN ({', '.join(_literal(s) for s in plan.statuses)})")
    if plan.currency:
        currency_column = "i.currency" if plan.source == "invoices" else "o.currency"
        clauses.append(f"{currency_column} = {_literal(plan.currency)}")
    for dim, values in plan.filters:
        field = "c.region" if plan.customer_region and dim == "region" else CATEGORY_DIMS[dim].sql
        clauses.append(f"{field} IN ({', '.join(_literal(v) for v in values)})")
    return clauses


def _where(plan: Plan) -> str:
    column = plan.date_column
    if plan.invoice_snapshot and plan.all_invoices:
        return " AND ".join(_filters(plan))
    if plan.compared:
        parts = [" OR ".join(f"({_between(p, column)})" for p in plan.periods)]
        clauses = [f"({parts[0]})"]
    else:
        clauses = [_between(plan.periods[0], column)]
    return " AND ".join(clauses + _filters(plan))


def _dim_sql(plan: Plan, dim: str) -> str:
    column = plan.date_column
    if dim == "invoice_number" and plan.invoice_snapshot:
        return "i.invoice_number"
    if dim == "period":
        whens = " ".join(
            f"WHEN {_between(p, column)} THEN {_literal(p.label)}" for p in plan.periods
        )
        return f"CASE {whens} END"
    if dim in TIME_DIMS:
        return f"date_trunc('{dim}', {column})::date"
    if dim == "product" and "product_tier" in plan.extras:
        # The same name is sold in more than one tier (different SKUs): name each one.
        return "p.name || ' (' || p.tier || ')'"
    return CATEGORY_DIMS[dim].sql


# The order roll-up: each matching order once, with its matching lines added up inside it.
_ROLLUP_MEASURES = {
    "net_sales": "sum(m.line_sales)",
    "orders": "count(*)",
    "customers": "count(DISTINCT o.customer_id)",
    "units": "sum(m.units)::bigint",
    "order_value": "sum(o.subtotal)",
}


def _rollup_sql(plan: Plan) -> tuple[str, str]:
    """Lines matched by product or tier, rolled up to one row per order first, so an order
    with two matching lines counts once (and its whole value once)."""

    keys = plan.group_dims
    # Names and literals from the checked plan only (see compile_sql).
    inner = (
        "SELECT o.id AS order_id, sum(l.line_total) AS line_sales, sum(l.quantity) AS units"  # noqa: S608
        f" FROM {_from(plan)} WHERE {_where(plan)} GROUP BY o.id"
    )
    outer = "m JOIN reporting.sales_orders o ON o.id = m.order_id"
    if any(CATEGORY_DIMS[d].needs == "customers" for d in plan.dims if d in CATEGORY_DIMS):
        outer += " JOIN reporting.sales_customers c ON c.id = o.customer_id"
    measures = [f"{_ROLLUP_MEASURES[m]} AS {m}" for m in plan.queried()]
    head = f"WITH m AS ({inner}) SELECT "
    totals = f"{head}{', '.join(measures)} FROM {outer}"
    if not keys:
        return totals, totals
    selects = [f"{_dim_sql(plan, d)} AS {d}" for d in keys] + measures
    grouped = f"{head}{', '.join(selects)} FROM {outer}"
    if "customer" in keys and plan.top and not ordered_by_derived(plan):
        grouped += f" WHERE c.name <> {_literal(PLACEHOLDER_CUSTOMER)}"
    grouped += f" GROUP BY {', '.join(str(i + 1) for i in range(len(keys)))}"
    return grouped, totals


def _zero(expr: str, kind: Kind) -> str:
    """An aggregate that reads 0 for a period without rows ("0.00" keeps money exact)."""

    if expr.startswith("count("):
        return expr
    return f"coalesce({expr}, {'0.00' if kind == 'money' else '0'})"


def _periods_sql(plan: Plan, measures: Sequence[str], source: str) -> str | None:
    """Compared periods, one SELECT each: a period with no matching orders still has its row
    (with zeros), so a covered day without sales is shown, not dropped."""

    rest = _filters(plan)
    parts = []
    for period in plan.periods:
        where = " AND ".join([_between(period, plan.date_column), *rest])
        cells = [f"{_literal(period.label)} AS period", *measures]
        parts.append(f"SELECT {', '.join(cells)} FROM {source} WHERE {where}")  # noqa: S608
    sql = " UNION ALL ".join(parts)
    return sql if len(sql) <= MAX_UNION_CHARS else None


MAX_UNION_CHARS = 3600


def ordered_by_derived(plan: Plan) -> bool:
    """A top list cut here, not by the query: ranked by a worked-out figure (a rate), or
    one whose members are also ranked among every group ("its rank among all products")."""

    return bool(plan.top) and (plan.measures[0] == RATE.key or "dependent_rank" in plan.extras)


def compile_sql(plan: Plan) -> tuple[str, str]:
    """(grouped query, totals query), both read-only SELECTs over the reporting views."""

    if "order_value" in plan.measures:
        return _rollup_sql(plan)
    keys = plan.group_dims
    measures = [f"{MEASURES[m].sql[plan.source]} AS {m}" for m in plan.queried()]
    where, source = _where(plan), _from(plan)
    # Every part comes from the catalogue above or is a value matched against the data and
    # quoted by _literal; the whole query then goes through app.reporting.sql_guard.
    totals = f"SELECT {', '.join(measures)} FROM {source} WHERE {where}"  # noqa: S608
    if not keys:
        return totals, totals
    if keys == ("period",):
        zeroed = [
            f"{_zero(MEASURES[m].sql[plan.source], MEASURES[m].kind)} AS {m}"
            for m in plan.queried()
        ]
        if (each := _periods_sql(plan, zeroed, source)) is not None:
            return each, totals
    selects = [f"{_dim_sql(plan, d)} AS {d}" for d in keys] + measures
    grouped = f"SELECT {', '.join(selects)} FROM {source} WHERE {where}"  # noqa: S608
    if "customer" in keys and plan.top and not ordered_by_derived(plan):
        grouped += f" AND c.name <> {_literal(PLACEHOLDER_CUSTOMER)}"
    grouped += f" GROUP BY {', '.join(str(i + 1) for i in range(len(keys)))}"
    if plan.top and not ordered_by_derived(plan):
        first = DERIVED[plan.measures[0]][0] if plan.measures[0] in DERIVED else plan.measures[0]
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
        if dim == "day":
            return f"{day.day} {calendar.month_abbr[day.month]} {day.year}"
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


def rate(part: Decimal, whole: Decimal) -> Decimal | None:
    """A percentage to two decimals (17.07), or None when the whole is zero."""

    if whole == 0:
        return None
    return (part * 100 / whole).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _derive(key: str, values: dict[str, Decimal]) -> Decimal | None:
    """A worked-out figure, or None when its denominator is zero: an average over no
    orders or a rate of no orders is not defined (never shown as zero)."""

    part, whole = DERIVED[key]
    if values[whole] == 0:
        return None
    if key == AVERAGE.key:
        return average(values[part], values[whole])
    return rate(values[part], values[whole])


def undefined(plan: Plan, groups: Sequence[Group]) -> list[Group]:
    """The groups whose first, worked-out figure is not defined (zero denominator)."""

    first = plan.measures[0]
    return [g for g in groups if first in DERIVED and first not in g.values]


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
    zero_ok: bool = False,
) -> tuple[list[Group], dict[str, Decimal]]:
    """The result's groups and totals, after the checks that make them trustworthy.

    ``zero_ok``: an ungrouped total over days the data covers in full, where no order
    matching is a verified zero (the caller checks the coverage), not missing data."""

    keys = plan.group_dims
    _check_types(plan, columns, keys)
    _check_types(plan, total_columns, ())
    if len(total_rows) != 1:
        raise ResultRejected("no_totals")
    if zero_ok and not keys:
        zeros = [
            Decimal("0.00") if MEASURES[k].kind == "money" else Decimal(0) for k in plan.queried()
        ]
        # No order matched: a sum is NULL or a bare 0 (a count is 0); all are exact zeros.
        total_rows = [[v or z for v, z in zip(total_rows[0], zeros, strict=True)]]
        rows = [[v or z for v, z in zip(r, zeros, strict=True)] for r in rows]
        rows = rows or [zeros]
    totals = dict(zip(plan.queried(), (_decimal(v) for v in total_rows[0]), strict=True))
    nothing = not keys and all(not v for v in total_rows[0])  # an ungrouped total of no order
    # A top list may be empty even when the totals include unnamed orders.
    unnamed_only = "customer" in keys and plan.top and any(total_rows[0])
    if (
        not zero_ok
        and not unnamed_only
        and (not rows or nothing or (not keys and totals.get("orders", Decimal(1)) == 0))
    ):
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
        for key in plan.measures:
            if key in DERIVED and (found := _derive(key, values)) is not None:
                values[key] = found
        if (
            plan.invoice_snapshot
            and keys == ("invoice_status",)
            and raw_keys[0] not in {"PAID", "OPEN", "OVERDUE"}
        ):
            raise ResultRejected("unknown_invoice_status")
        parts = tuple(_key_label(plan, d, v) for d, v in zip(keys, raw_keys, strict=True))
        label = " \u00b7 ".join(parts) if parts else plan.periods[0].label
        groups.append(Group(index, tuple(raw_keys), label, parts, values))
    for key in plan.measures:
        if key in DERIVED and (found := _derive(key, totals)) is not None:
            totals[key] = found
    limited = bool(plan.top) and not ordered_by_derived(plan)
    if keys and not limited:
        for key in plan.queried():
            if additive(plan, key) and sum(g.values[key] for g in groups) != totals[key]:
                raise ResultRejected("groups_do_not_add_up")
    if "customer" in keys:
        # Unbounded queries must reconcile before removing unnamed groups.
        index = keys.index("customer")
        groups = [g for g in groups if g.keys[index] != PLACEHOLDER_CUSTOMER]
    if "dependent_rank" in plan.extras:
        _add_ranks(plan, groups)
    if ordered_by_derived(plan):
        groups = _top_by(plan, groups)
    groups = _sorted(plan, groups)
    _add_shares(plan, groups, totals)
    _add_difference(plan, groups, totals)
    return groups, totals


RANK_COUNT = "rank_count"


def rank_key(key: str) -> str:
    return f"{key}_rank"


def _add_ranks(plan: Plan, groups: Sequence[Group]) -> None:
    """Each group's rank by its first two figures among every group (1 = the largest; ties
    share a rank), before a top list is cut, so a rank is never among the kept rows only."""

    if len(plan.measures) < 2:
        return
    for key in plan.measures[:2]:
        for g in groups:
            if key in g.values:
                g.values[rank_key(key)] = Decimal(
                    1 + sum(1 for h in groups if key in h.values and h.values[key] > g.values[key])
                )
    for g in groups:
        g.values[RANK_COUNT] = Decimal(len(groups))


def _top_by(plan: Plan, groups: list[Group]) -> list[Group]:
    """The top N by the plan's first (worked-out) figure; a tie at the cut stays in."""

    key, sign = plan.measures[0], (1 if plan.order == "asc" else -1)
    # A group whose figure is not defined has no rank.
    ranked = sorted(
        (g for g in groups if key in g.values), key=lambda g: (sign * g.values[key], g.label)
    )
    top = plan.top or len(ranked)
    if len(ranked) <= top:
        return ranked
    edge = ranked[top - 1].values[key]
    return [g for i, g in enumerate(ranked) if i < top or g.values[key] == edge]


def _add_shares(plan: Plan, groups: Sequence[Group], totals: dict[str, Decimal]) -> None:
    """Each group's share of its whole, to two decimals: the total of everything counted,
    or, split by period and item, the total of its own period."""

    keys = plan.share_keys()
    if not keys:
        return
    time_at = next(
        (i for i, d in enumerate(plan.group_dims) if d == "period" or d in TIME_DIMS), None
    )
    for share_key in keys:
        base = share_key[: -len("_share")]
        wholes: dict[Any, Decimal] = {}
        if plan.per_period_shares and time_at is not None:
            for g in groups:
                wholes[g.keys[time_at]] = wholes.get(g.keys[time_at], Decimal(0)) + g.values[base]
        for g in groups:
            whole = wholes[g.keys[time_at]] if wholes and time_at is not None else totals[base]
            g.values[share_key] = rate(g.values[base], whole) or Decimal("0.00")
            g.values[f"{share_key}_whole"] = whole


def _add_difference(plan: Plan, groups: Sequence[Group], totals: dict[str, Decimal]) -> None:
    pair = difference_pair(plan)
    if "difference" not in plan.extras or pair is None:
        return
    a, b = pair
    for values in (*(g.values for g in groups), totals):
        values["difference"] = values[a] - values[b]


def additive(plan: Plan, key: str) -> bool:
    """Whether the groups' values must add up to the total (each row is in one group)."""

    if key in DERIVED_PERCENTS or key == "largest_order":
        return False
    if key in ("customers", AVERAGE.key):
        return "customer" in plan.dims and len(plan.group_dims) == 1
    if key == "orders" and plan.source == "lines":
        return not ({"product", "tier"} & set(plan.dims))
    return True


def _by_value(keys: Sequence[str]) -> bool:
    """Whether groups by these keys are shown by value (else in time or name order)."""

    return bool(keys) and keys[0] != "period" and not any(k in TIME_DIMS for k in keys)


def _sorted(plan: Plan, groups: list[Group]) -> list[Group]:
    keys = plan.group_dims
    if not keys or (plan.top and not ordered_by_derived(plan)):
        return groups
    first = plan.measures[0]
    if keys[0] == "period":
        order = {p.label: i for i, p in enumerate(plan.periods)}
        return sorted(groups, key=lambda g: (order.get(str(g.keys[0]), 0), *map(str, g.keys[1:])))
    if not _by_value(keys):
        return sorted(groups, key=lambda g: tuple(str(k) for k in g.keys))
    sign = 1 if plan.order == "asc" else -1
    return sorted(
        groups,
        key=lambda g: (first not in g.values, sign * g.values.get(first, Decimal(0)), g.label),
    )


# -- calculations and sentences ------------------------------------------------------------


def display(kind: Kind, value: Decimal, currency: str) -> str:
    if kind == "integer":
        return f"{int(value):,}"
    if kind == "percent":
        return f"{value.quantize(Decimal('0.01'))}%"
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
    kind: str  # "change", "highest", "lowest", "total", ...
    sign: int = 0  # a change: 1 up, -1 down
    ranks: tuple[tuple[str, str], ...] = ()  # change_rank: (series, "amount" or "percent")

    @property
    def required(self) -> bool:
        """A calculation the question asked for: the answer must state it."""

        return self.kind in REQUIRED_KINDS or (
            self.kind in ("highest", "lowest") and len(self.labels) > 1
        )


# Facts that answer an explicit part of a question; they lead and are always stated.
REQUIRED_KINDS = frozenset(
    {
        "partial",
        "coverage",
        "zero",
        "unplaced",
        "undefined",
        "spread",
        "together_asked",
        "total_row",
        "overlap",
        "difference",
        "share_change",
        "share_change_rank",
        "share_gap",
        "dependent_rank",
        "rank_gap",
        "customer_names",
        "rate_leader",
        "zero_base",
        "empty_days",
    }
)


_AR_MEASURE = {
    "net_sales": "صافي المبيعات",
    "tax": "الضريبة",
    "gross_sales": "إجمالي المبيعات",
    "orders": "عدد الطلبات",
    "customers": "عدد العملاء",
    "units": "الوحدات المباعة",
    "invoiced": "قيمة الفواتير",
    "average_order": "متوسط قيمة الطلب",
    "cancelled_orders": "الطلبات الملغاة",
    "cancellation_rate": "نسبة الإلغاء",
    "order_value": "صافي قيمة الطلبات المطابقة",
    "largest_order": "أكبر طلب منفرد (الصافي)",
    "largest_order_pct": "نسبة أكبر طلب من صافي المبيعات",
    "tax_pct": "الضريبة كنسبة من صافي المبيعات",
}


def _ar(plan: Plan, key: str) -> str:
    if key == "orders" and plan.source == "invoices":
        return "عدد الفواتير"
    if key == "net_sales" and "order_value" in plan.measures:
        return "صافي مبيعات بنود المنتج المطابقة"
    return _AR_MEASURE[key]


def _undefined_fact(plan: Plan, key: str, groups: Sequence[Group]) -> Fact:
    """A worked-out figure with a zero denominator: not defined, never a zero."""

    whole = DERIVED[key][1]
    labels = [g.label for g in groups]
    return Fact(
        f"{plan.label(key)} is not defined for {_join(labels)}: there were no "
        f"{plan.words(whole)} to divide by.",
        f"لا يمكن حساب {_ar(plan, key)} في {'، '.join(_bdi(x) for x in labels)} "
        f"لأن {_ar(plan, whole)} صفر.",
        (),
        (),
        tuple(labels),
        (),
        "undefined",
    )


_NO_PLACE = frozenset({"UNSPECIFIED", "ZZ", "", None})


def _unplaced(plan: Plan, groups: Sequence[Group]) -> list[Group]:
    """The groups whose region or country is not recorded (orders from an uploaded file)."""

    places = [i for i, d in enumerate(plan.group_dims) if d in ("region", "country")]
    if not places:
        return []
    return [g for g in groups if any(g.keys[i] in _NO_PLACE for i in places)]


def _unplaced_fact(plan: Plan, groups: Sequence[Group], currency: str) -> Fact:
    dim = next(d for d in plan.group_dims if d in ("region", "country"))
    word, word_ar = ("region", "المنطقة") if dim == "region" else ("country", "الدولة")
    others = [
        " \u00b7 ".join(p for p, d in zip(g.parts, plan.group_dims, strict=True) if d != dim)
        for g in groups
    ]
    named = _join([o for o in others if o])
    where = f"the orders of {named}" if named else "some orders"
    where_ar = f"طلبات {_bdi(named)}" if named else "بعض الطلبات"
    first = plan.measures[0]
    kind = measure(first).kind
    amounts = [g.values[first] for g in groups if first in g.values]
    amount = (
        f" ({display(kind, sum(amounts, Decimal(0)), currency)} {plan.words(first)})"
        if amounts and kind != "percent"
        else ""
    )
    return Fact(
        f"The {word} is not recorded for {where}{amount}: they were loaded from "
        f"an uploaded file, so they are shown as Unspecified and no {word} can be named or "
        f"ranked for them.",
        f"{word_ar} غير مسجلة ل{where_ar}{_bdi(amount)}: حُمّلت من ملف مرفوع، لذا "
        f"تظهر كغير محددة ولا يمكن تسمية {word_ar} أو ترتيبها لها.",
        (sum(amounts, Decimal(0)),) if amounts and kind != "percent" else (),
        (),
        tuple(o for o in others if o),
        (),
        "unplaced",
    )


def _bdi(text: str) -> str:
    return f"\u2068{text}\u2069"


def _pp(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _ledger_facts(groups: Sequence[Group], totals: dict[str, Decimal], currency: str) -> list[Fact]:
    """Reconciled status rows supply the denominator and both balance components."""
    by_status = {g.keys[0]: g.values for g in groups}
    late = by_status.get("OVERDUE", {})
    paid = by_status.get("PAID", {}).get("invoiced", Decimal(0))
    count = late.get("orders", Decimal(0))
    amount = late.get("invoiced", Decimal(0))
    whole, invoiced = totals["orders"], totals["invoiced"]
    share = rate(count, whole)
    if share is None:
        return []
    citations = tuple((i, k) for i in range(len(groups)) for k in ("orders", "invoiced"))
    billed, settled, balance, overdue = (
        display("money", v, currency) for v in (invoiced, paid, invoiced - paid, amount)
    )
    return [
        Fact(
            f"Overdue: {count:,} of {whole:,} invoices ({share}%), worth {overdue}.",
            f"المتأخرة: {count:,} من {whole:,} فاتورة ({share}%) بقيمة {overdue}.",
            (count, whole, amount),
            (share,),
            (),
            citations,
            "total",
        ),
        Fact(
            f"Invoiced: {billed}. Marked paid: {settled}. Outstanding: {balance}. "
            "A paid status does not establish when cash was received.",
            f"الفواتير: {billed}. المسجلة كمدفوعة: {settled}. المستحق: {balance}. "
            "حالة الدفع لا تثبت تاريخ التحصيل.",
            (invoiced, paid, invoiced - paid),
            (),
            (),
            citations,
            "total",
        ),
    ]


def facts(
    plan: Plan, groups: Sequence[Group], totals: dict[str, Decimal], currency: str
) -> list[Fact]:
    """The calculations (see ``_facts``), each cited to its row of the published table.
    Groups left out of the rankings (no region recorded, a zero denominator) keep their
    table rows, so the sentences about the others are cited past them."""

    if not groups and "customer" in plan.group_dims:
        return []
    if plan.invoice_snapshot and plan.dims == ("invoice_number",):
        count = len(groups)
        total = _total_row(plan, totals, currency)
        found = [
            replace(
                total,
                english=f"Showing the {count} largest invoices by face value. {total.english}",
                arabic=f"نعرض أكبر {count} فاتورة حسب القيمة. {total.arabic}",
                cites=((count, "orders"), (count, "invoiced")),
            )
        ]
    elif plan.invoice_snapshot and plan.dims == ("invoice_status",):
        found = _ledger_facts(groups, totals, currency)
    else:
        found = _facts(plan, groups, totals, currency)
    if plan.invoice_snapshot:
        en, ar = plan.invoice_scope()
        found = [
            replace(f, english=f"{en}. {f.english}", arabic=f"{ar}. {f.arabic}") for f in found
        ]
    kept = list(groups)
    if plan.group_dims:
        if missing := undefined(plan, kept):
            kept = [g for g in kept if g not in missing]
        if unplaced := _unplaced(plan, kept):
            kept = [g for g in kept if g not in unplaced]
    if len(kept) == len(groups):
        return found
    rows = [next(i for i, g in enumerate(groups) if g is k) for k in kept]
    return [
        replace(f, cites=tuple((rows[i], key) for i, key in f.cites if i < len(rows)))
        for f in found
    ]


def _facts(  # noqa: PLR0915 - one pass over the calculations
    plan: Plan, groups: Sequence[Group], totals: dict[str, Decimal], currency: str
) -> list[Fact]:
    """The calculations a summary may state: totals, change over time, highest, lowest and
    share of the total, and the calculations the question asked for by name (a difference,
    an overlap, a change in share in percentage points ...). Exact decimals; changes to one
    decimal place, shares, rates and percentage points to two."""

    out: list[Fact] = []
    first = plan.measures[0]
    m = measure(first)

    def show(value: Decimal) -> str:
        return display(m.kind, value, currency)

    keys = plan.group_dims
    if not keys:
        g = groups[0]
        out += _difference(plan, totals, g.label, currency)
        for key in plan.measures:
            kind = measure(key).kind
            if key not in g.values:  # a zero denominator
                out.append(_undefined_fact(plan, key, [g]))
                continue
            value = g.values[key]
            out.append(
                Fact(
                    f"{plan.label(key)} {_at(plan)} {g.label}: {display(kind, value, currency)}.",
                    f"{_ar(plan, key)} في {_bdi(g.label)}: {_bdi(display(kind, value, currency))}.",
                    (value,) if kind != "percent" else (),
                    (value,) if kind == "percent" else (),
                    (g.label,),
                    ((0, key),),
                    "total",
                )
            )
        return out
    if missing := undefined(plan, groups):
        # Not defined there (zero denominator): said once, and left out of every ranking.
        out.append(_undefined_fact(plan, first, missing))
        groups = [g for g in groups if g not in missing]
        if not groups:
            return out
    if unplaced := _unplaced(plan, groups):
        # Uploaded orders carry no region or country: said once, never ranked as a place.
        out.append(_unplaced_fact(plan, unplaced, currency))
        groups = [g for g in groups if g not in unplaced]
        if not groups:
            return out
    timed = len(keys) == 1 and (keys[0] == "period" or keys[0] in TIME_DIMS)
    out += _required(plan, groups, totals, currency)
    # A span the data covers only in part at either end (2024 from July, 2026 to September):
    # its partial first or last period is left out of every change worked out over time, as
    # in the trend answer (live Dec 10: "each year from 2023 to 2026" compared them as whole).
    lo_i, hi_i = 0, len(groups) - 1
    # (A plain trend gets its own fixed answer with these notes: see trend_facts.)
    if timed and keys[0] in TIME_DIMS and len(plan.periods) == 1 and not is_trend(plan, groups):
        partial = _partial_ends(plan, groups, keys[0])
        lo_i = 1 if any(i == 0 for i, _w, _a in partial) else 0
        hi_i -= 1 if any(i == len(groups) - 1 for i, _w, _a in partial) else 0
        if partial and hi_i - lo_i < 1:
            out += _few_whole(plan, groups, partial, first, currency)
        elif partial:
            out += [_partial_note(groups[i].label, keys[0], w, a, True) for i, w, a in partial]
    if timed and hi_i - lo_i >= 1:
        for key in plan.measures:
            if measure(key).kind != "percent":
                out.append(_change(plan, key, groups, lo_i, hi_i, currency))
    over_time = [i for i, d in enumerate(keys) if d == "period" or d in TIME_DIMS]
    if len(keys) == 2 and over_time:
        # One change per series: "Gulf: net sales rose from ... in Q1 2025 to ... in Q4 2025".
        series = 1 - over_time[0]
        by: dict[str, list[int]] = {}
        for index, g in enumerate(groups):
            by.setdefault(g.parts[series], []).append(index)
        changes = [
            _change(plan, first, groups, indexes[0], indexes[-1], currency, name)
            for name, indexes in by.items()
            if len(indexes) >= 2
        ]
        if len(changes) >= 2:
            out.append(_change_rank(changes, first, currency))  # first: it answers "most"
        out += changes
    if timed and hi_i - lo_i >= 2:
        whole = groups[lo_i : hi_i + 1]
        for fact in _steps_of(plan, first, whole, currency):
            out.append(replace(fact, cites=tuple((i + lo_i, k) for i, k in fact.cites)))
    if plan.top == 1 and groups:
        g = groups[0]
        tied = [x for x in groups if x.values[first] == g.values[first]]
        most = "lowest" if plan.order == "asc" else "highest"
        ar_most = "الأقل" if most == "lowest" else "الأعلى"
        names = _join([x.label for x in tied])
        out.append(
            Fact(
                f"{names} had the {most} {plan.label(first).lower()}"
                + (" (a tie)" if len(tied) > 1 else "")
                + f": {show(g.values[first])}{_rate_counts(plan, first, g)}.",
                f"{_bdi(names)} كان {ar_most} في {_ar(plan, first)}: "
                f"{_bdi(show(g.values[first]))}.",
                (*_plain_numbers(m.kind, g.values[first]), *_counts_of(plan, first, g)),
                (g.values[first],) if m.kind == "percent" else (),
                tuple(x.label for x in tied),
                tuple((groups.index(x), first) for x in tied),
                "rate_leader" if first == RATE.key else most,
            )
        )
    # Ranked only among whole periods: a partial first or last period is low because the
    # data covers only part of it, not because sales were low (live Dec 10).
    rank = list(range(lo_i, hi_i + 1))
    if len(rank) >= 3 or (not timed and len(rank) >= 2):
        extremes = (("highest", max), ("lowest", min))
        for side, pick in extremes:
            value = pick(groups[i].values[first] for i in rank)
            tied_at = [i for i in rank if groups[i].values[first] == value]
            if side == "lowest" and (plan.top and plan.order != "asc"):
                continue  # the lowest of a top N is not a finding
            if side == "highest" and (plan.top and plan.order == "asc"):
                continue  # nor the highest of a bottom N
            share = (
                percent(value, totals[first])
                if not timed and additive(plan, first) and len(keys) == 1 and len(tied_at) == 1
                else None
            )
            names = _join([groups[i].label for i in tied_at])
            tie = len(tied_at) > 1
            share_en = f", {share}% of the total {show(totals[first])}" if share is not None else ""
            share_ar = (
                f"، أي {_bdi(f'{share}%')} من الإجمالي {_bdi(show(totals[first]))}"
                if share is not None
                else ""
            )
            ar_kind = "الأعلى" if side == "highest" else "الأقل"
            english = (
                f"The {side} {figure_name(plan, first)} was {names}: {show(value)}{share_en}."
                if not tie
                else f"The {side} {figure_name(plan, first)} was a tie between {names}, "
                f"at {show(value)} each."
            )
            if first == RATE.key and not tie:
                english = english[:-1] + _rate_counts(plan, first, groups[tied_at[0]]) + "."
            arabic = (
                f"{ar_kind} في {_ar(plan, first)} كان {_bdi(names)}: {_bdi(show(value))}{share_ar}."
                if not tie
                else f"{ar_kind} في {_ar(plan, first)} تعادل فيه {_bdi(names)} بقيمة "
                f"{_bdi(show(value))} لكل منها."
            )
            out.append(
                Fact(
                    english,
                    arabic,
                    (*_plain_numbers(m.kind, value), *([totals[first]] if share else [])),
                    ((share,) if share is not None else ())
                    + ((value,) if m.kind == "percent" else ()),
                    tuple(groups[i].label for i in tied_at),
                    tuple((i, first) for i in tied_at),
                    side,
                )
            )
    if len(rank) >= 2 and not (plan.top and plan.top < len(groups)) and m.kind != "percent":
        spread = [
            replace(f, cites=tuple((i + lo_i, k) for i, k in f.cites))
            for f in _spread(plan, first, groups[lo_i : hi_i + 1], currency)
        ]
        if "spread" in plan.extras:  # asked for ("by how much did it beat the lowest?")
            spread = [replace(f, kind="spread") for f in spread]
        out += spread
    single = len(keys) == 1 and additive(plan, first)
    if (
        single
        and keys[0] != "period"
        and (2 <= len(groups) <= 12 or plan.top)
        and totals[first] > 0
    ):
        shares = [(i, g, percent(g.values[first], totals[first])) for i, g in enumerate(groups)]
        listed = ", ".join(f"{g.label} {p}%" for _i, g, p in shares)
        listed_ar = "، ".join(f"{_bdi(g.label)} {_bdi(f'{p}%')}" for _i, g, p in shares)
        exact = tuple(g.values.get(f"{first}_share") for _i, g, _p in shares)
        out.append(
            Fact(
                f"Share of the total {plan.label(first).lower()} ({show(totals[first])}): "
                f"{listed}.",
                f"الحصة من إجمالي {_ar(plan, first)} ({_bdi(show(totals[first]))}): {listed_ar}.",
                (totals[first],),
                tuple(p for _i, _g, p in shares if p is not None)
                + tuple(x for x in exact if x is not None),
                tuple(g.label for _i, g, _p in shares),
                tuple((i, first) for i, _g, _p in shares),
                "share",
            )
        )
    if single and plan.top and len(groups) >= 2 and totals[first] > 0:
        together = _together(plan, first, groups, totals[first], show)
        # "What percentage did those two make together?": asked for, so always stated.
        out.append(
            replace(together, kind="together_asked") if "together" in plan.extras else together
        )
    if not out and groups:
        g = groups[0]
        value = g.values[first]
        out.append(
            Fact(
                f"{plan.label(first)}, {g.label}: {show(value)}.",
                f"{_ar(plan, first)}، {_bdi(g.label)}: {_bdi(show(value))}.",
                (value,),
                (),
                (g.label,),
                ((0, first),),
                "total",
            )
        )
    return out


def _plain_numbers(kind: Kind, value: Decimal) -> tuple[Decimal, ...]:
    return () if kind == "percent" else (value,)


def _counts_of(plan: Plan, key: str, g: Group) -> tuple[Decimal, ...]:
    if key != RATE.key:
        return ()
    part, whole = DERIVED[key]
    return (g.values[part], g.values[whole])


def _rate_counts(plan: Plan, key: str, g: Group) -> str:
    """ "17.07% (14 cancelled of 82 orders)": the counts a rate was worked out from."""

    if key != RATE.key:
        return ""
    part, whole = DERIVED[key]
    return f" ({int(g.values[part]):,} cancelled of {int(g.values[whole]):,} orders)"


def _required(
    plan: Plan, groups: Sequence[Group], totals: dict[str, Decimal], currency: str
) -> list[Fact]:
    """The calculations the question asked for by name, worked out from the table."""

    out: list[Fact] = []
    if "total_row" in plan.extras:
        out.append(_total_row(plan, totals, currency))
    if "overlap" in plan.extras and (found := _overlap(plan, groups, totals)) is not None:
        out.append(found)
    if "share_change" in plan.extras:
        out += _share_changes(plan, groups, currency)
    if "share_gap" in plan.extras:
        out += _share_gaps(plan, groups, totals, currency)
    if "dependent_rank" in plan.extras:
        out += _dependent_rank(plan, groups, currency)
    if "difference" in plan.extras:
        out += _difference(plan, totals, plan.whole.label, currency)
    return out


def _total_row(plan: Plan, totals: dict[str, Decimal], currency: str) -> Fact:
    """The whole period at once: "Q1 2025 to Q2 2025 as a whole: average order value
    USD 290,978.89 (USD 120,465,262.00 net sales / 414 orders)"."""

    label = plan.whole.label
    parts, parts_ar, numbers = [], [], []
    for key in plan.measures:
        kind = measure(key).kind
        value = totals[key]
        text = f"{plan.label(key).lower()} {display(kind, value, currency)}"
        if key == AVERAGE.key:
            net, orders = totals["net_sales"], totals["orders"]
            text += (
                f" ({display('money', net, currency)} net sales ÷ {int(orders):,} orders, "
                "so each order counts once)"
            )
            numbers += [net, orders]
        if key == "customers":
            text += " (each customer counted once)"
        parts.append(text)
        parts_ar.append(f"{_ar(plan, key)} {_bdi(display(kind, value, currency))}")
        numbers += [value] if kind != "percent" else []
    return Fact(
        f"{label} as a whole: {_join(parts)}.",
        f"{_bdi(label)} ككل: {'، '.join(parts_ar)}.",
        tuple(numbers),
        tuple(totals[k] for k in plan.measures if measure(k).kind == "percent"),
        (label,),
        (),
        "total_row",
    )


def _overlap(plan: Plan, groups: Sequence[Group], totals: dict[str, Decimal]) -> Fact | None:
    """Customers in each of two periods, in either, and in both (|A| + |B| - |A or B|)."""

    if "customers" not in plan.measures or len(groups) != 2 or len(plan.group_dims) != 1:
        return None
    a, b = groups
    ca, cb, either = a.values["customers"], b.values["customers"], totals["customers"]
    both = ca + cb - either
    return Fact(
        f"Customers who ordered: {int(ca):,} in {a.label} and {int(cb):,} in {b.label}; "
        f"{int(either):,} in either (each customer counted once) and {int(both):,} in both.",
        f"العملاء الذين طلبوا: {_bdi(f'{int(ca):,}')} في {_bdi(a.label)} و"
        f"{_bdi(f'{int(cb):,}')} في {_bdi(b.label)}؛ {_bdi(f'{int(either):,}')} في أي منهما "
        f"(كل عميل مرة واحدة) و{_bdi(f'{int(both):,}')} في كليهما.",
        (ca, cb, either, both),
        (),
        (a.label, b.label),
        ((0, "customers"), (1, "customers")),
        "overlap",
    )


def _series_parts(plan: Plan) -> tuple[int, int] | None:
    keys = plan.group_dims
    if len(keys) != 2:
        return None
    time_at = next((i for i, d in enumerate(keys) if d == "period" or d in TIME_DIMS), None)
    return None if time_at is None else (time_at, 1 - time_at)


def _share_changes(plan: Plan, groups: Sequence[Group], currency: str) -> list[Fact]:
    """A named item's share of each period's own total, first period to last, with the
    change in percentage points (worked out from the exact shares)."""

    found = _series_parts(plan)
    keys = plan.share_keys()
    if found is None or not keys:
        return []
    time_at, series_at = found
    share_key, base = keys[0], keys[0][: -len("_share")]
    by: dict[str, list[int]] = {}
    for index, g in enumerate(groups):
        by.setdefault(g.parts[series_at], []).append(index)
    names = [n for n in by if n in plan.focus] or list(by)[:4]
    out = []
    label = plan.label(base).lower()
    for name in names:
        indexes = by.get(name, [])
        if len(indexes) < 2:
            continue
        a, b = groups[indexes[0]], groups[indexes[-1]]
        wa, wb = a.values[f"{share_key}_whole"], b.values[f"{share_key}_whole"]
        if wa == 0 or wb == 0:
            continue
        exact = b.values[base] * 100 / wb - a.values[base] * 100 / wa
        points = _pp(exact)
        sa, sb = a.values[share_key], b.values[share_key]
        word = "rose" if points > 0 else "fell" if points < 0 else "did not change"
        ar_word = "ارتفعت" if points > 0 else "انخفضت" if points < 0 else "لم تتغير"
        pa, pb = a.parts[time_at], b.parts[time_at]

        def money(value: Decimal) -> str:
            return display(measure(base).kind, value, currency)

        out.append(
            Fact(
                f"{name}'s share of {label} {word} from {sa}% ({money(a.values[base])} of "
                f"{money(wa)}) in {pa} to {sb}% ({money(b.values[base])} of {money(wb)}) in "
                f"{pb}, a change of {'+' if points > 0 else ''}{points} percentage points.",
                f"حصة {_bdi(name)} من {_ar(plan, base)} {ar_word} من {_bdi(f'{sa}%')} "
                f"({_bdi(money(a.values[base]))} من {_bdi(money(wa))}) في {_bdi(pa)} إلى "
                f"{_bdi(f'{sb}%')} ({_bdi(money(b.values[base]))} من {_bdi(money(wb))}) في "
                f"{_bdi(pb)}، بتغير قدره {_bdi(str(points))} نقطة مئوية.",
                (a.values[base], wa, b.values[base], wb, abs(points)),
                (sa, sb),
                (name, a.label, b.label, pa, pb),
                ((indexes[0], base), (indexes[-1], base)),
                "share_change",
                (points > 0) - (points < 0),
            )
        )
    if len(out) >= 2:
        out.insert(0, _share_change_rank(out))
    return out


def _signed_points(fact: Fact) -> Decimal:
    return fact.numbers[4] * fact.sign


def _share_change_rank(changes: Sequence[Fact]) -> Fact:
    """ "Which region's share changed the most?": the largest move in either direction,
    ties named, worked out from the exact changes in percentage points."""

    widest = max(abs(_signed_points(f)) for f in changes)
    top = [f for f in changes if abs(_signed_points(f)) == widest]
    moves = "; ".join(
        f"{f.labels[0]}, {'+' if f.sign > 0 else ''}{_signed_points(f)} percentage points"
        for f in top
    )
    moves_ar = "، ".join(f"{_bdi(f.labels[0])} {_bdi(str(_signed_points(f)))}" for f in top)
    return Fact(
        "The largest change in share in percentage points was "
        + (f"a tie: {moves}." if len(top) > 1 else f"{moves}."),
        f"أكبر تغير في الحصة بالنقاط المئوية: {moves_ar} نقطة مئوية.",
        (widest,),
        (),
        tuple(f.labels[0] for f in top),
        tuple(c for f in top for c in f.cites),
        "share_change_rank",
    )


def _share_gaps(
    plan: Plan, groups: Sequence[Group], totals: dict[str, Decimal], currency: str
) -> list[Fact]:
    """One item's share of two different totals (orders and net sales), each with its own
    denominator, and the gap between the two shares in percentage points."""

    keys = plan.share_keys()
    if len(keys) < 2 or len(plan.group_dims) != 1:
        return []
    (ka, kb), out = keys[:2], []
    a, b = ka[: -len("_share")], kb[: -len("_share")]
    chosen = [i for i, g in enumerate(groups) if g.label in plan.focus] or [0]
    for index in chosen:
        g = groups[index]
        if totals[a] == 0 or totals[b] == 0:
            continue
        exact_a, exact_b = g.values[a] * 100 / totals[a], g.values[b] * 100 / totals[b]
        gap = _pp(abs(exact_a - exact_b))
        sa, sb = g.values[ka], g.values[kb]
        larger = plan.label(b if exact_b > exact_a else a).lower()
        la, lb = plan.label(a).lower(), plan.label(b).lower()

        def show(key: str, value: Decimal) -> str:
            return display(measure(key).kind, value, currency)

        verdict = (
            f"the share of {larger} is larger by {gap} percentage points"
            if gap
            else "the two shares are equal"
        )
        out.append(
            Fact(
                f"{g.label}: {sa}% of {la} ({show(a, g.values[a])} of {show(a, totals[a])}) and "
                f"{sb}% of {lb} ({show(b, g.values[b])} of {show(b, totals[b])}); {verdict}.",
                f"{_bdi(g.label)}: {_bdi(f'{sa}%')} من {_ar(plan, a)} "
                f"({_bdi(show(a, g.values[a]))} من {_bdi(show(a, totals[a]))}) و{_bdi(f'{sb}%')} "
                f"من {_ar(plan, b)} ({_bdi(show(b, g.values[b]))} من "
                f"{_bdi(show(b, totals[b]))})؛ الفرق {_bdi(str(gap))} نقطة مئوية لصالح "
                f"{_ar(plan, b if exact_b > exact_a else a)}.",
                (g.values[a], totals[a], g.values[b], totals[b], gap),
                (sa, sb),
                (g.label,),
                ((index, a), (index, b)),
                "share_gap",
            )
        )
    return out


def _dependent_rank(plan: Plan, groups: Sequence[Group], currency: str) -> list[Fact]:
    """The leader by the first figure (the lowest, for a bottom list; ties named), then its
    rank by the second figure among every group, ties sharing a rank. For a top list of
    several, each one's two ranks among every group and the biggest gap between them."""

    if len(plan.measures) < 2 or len(plan.group_dims) != 1 or not groups:
        return []
    a, b = plan.measures[0], plan.measures[1]
    ka, kb = measure(a).kind, measure(b).kind
    ranked = rank_key(b) in groups[0].values

    def rank(g: Group, key: str) -> int:
        if ranked:
            return int(g.values[rank_key(key)])
        return 1 + sum(1 for h in groups if h.values[key] > g.values[key])

    count = int(groups[0].values[RANK_COUNT]) if ranked else len(groups)
    if plan.top and plan.top > 1 and len(groups) > 1:
        return _rank_list(plan, groups, currency, rank, count)
    low = plan.order == "asc"
    best = (min if low else max)(g.values[a] for g in groups)
    leaders = [g for g in groups if g.values[a] == best]
    word, word_ar = ("fewest", "أقل") if low else ("most", "أعلى")
    if ka == "money":
        word = "lowest" if low else "highest"
    out = []
    for leader in leaders:
        at = rank(leader, b)
        level = [g.label for g in groups if g.values[b] == leader.values[b] and g is not leader]
        tied = f", tied with {_join(level)}" if level else ""
        tied_ar = f"، بالتساوي مع {_bdi(_join(level))}" if level else ""
        rivals = [g.label for g in leaders if g is not leader]
        lead = f" (tied with {_join(rivals)})" if rivals else ""
        out.append(
            Fact(
                f"{leader.label} had the {word} {plan.label(a).lower()}{lead}: "
                f"{display(ka, leader.values[a], currency)}. By {plan.label(b).lower()} it "
                f"ranks {at} of {count} ({display(kb, leader.values[b], currency)}"
                f"{tied}).",
                f"{_bdi(leader.label)} صاحب {word_ar} {_ar(plan, a)}: "
                f"{_bdi(display(ka, leader.values[a], currency))}. وترتيبه في {_ar(plan, b)} "
                f"{_bdi(str(at))} من {_bdi(str(count))} "
                f"({_bdi(display(kb, leader.values[b], currency))}{tied_ar}).",
                (leader.values[a], leader.values[b], Decimal(at), Decimal(count)),
                (),
                (leader.label,),
                ((groups.index(leader), a), (groups.index(leader), b)),
                "dependent_rank",
            )
        )
    return out


def ordinal(n: int) -> str:
    """1st, 2nd, 3rd, 4th ... 11th, 12th, 13th, 21st."""

    tail = "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{tail}"


def _rank_list(
    plan: Plan,
    groups: Sequence[Group],
    currency: str,
    rank: Callable[[Group, str], int],
    count: int,
) -> list[Fact]:
    """ "Take the top 5 by units; give each one's sales rank": both ranks of every kept
    group among all of them, then the one whose two ranks are furthest apart."""

    a, b = plan.measures[0], plan.measures[1]
    la, lb = plan.label(a).lower(), plan.label(b).lower()
    rows = [(g, rank(g, a), rank(g, b)) for g in groups]

    def both(ra: int, rb: int) -> str:
        return f"{ordinal(ra)} by {la}, {ordinal(rb)} by {lb}"

    def both_ar(ra: int, rb: int) -> str:
        return f"المركز {_bdi(str(ra))} في {_ar(plan, a)} والمركز {_bdi(str(rb))} في {_ar(plan, b)}"

    listed = "; ".join(f"{g.label} ({both(ra, rb)})" for g, ra, rb in rows)
    listed_ar = "؛ ".join(f"{_bdi(g.label)} ({both_ar(ra, rb)})" for g, ra, rb in rows)
    numbers = (*(Decimal(x) for _g, ra, rb in rows for x in (ra, rb)), Decimal(count))
    cites = tuple((i, key) for i in range(len(groups)) for key in (a, b))
    out = [
        Fact(
            f"Ranks among all {count}: {listed}.",
            f"الترتيب بين الـ{_bdi(str(count))} ({_ar(plan, a)}، {_ar(plan, b)}): {listed_ar}.",
            numbers,
            (),
            tuple(g.label for g in groups),
            cites,
            "dependent_rank",
        )
    ]
    gaps = [(g, abs(ra - rb), ra, rb) for g, ra, rb in rows]
    widest = max(gap for _g, gap, _ra, _rb in gaps)
    top = [(g, ra, rb) for g, gap, ra, rb in gaps if gap == widest]
    names = _join([g.label for g, _ra, _rb in top])
    if len(top) == 1:
        detail, detail_ar = both(top[0][1], top[0][2]), both_ar(top[0][1], top[0][2])
    else:
        detail = "; ".join(f"{g.label}: {both(ra, rb)}" for g, ra, rb in top)
        detail_ar = "؛ ".join(f"{_bdi(g.label)}: {both_ar(ra, rb)}" for g, ra, rb in top)
    tie = " (a tie)" if len(top) > 1 else ""
    out.append(
        Fact(
            f"The biggest gap between the two ranks is {names}{tie}: {widest} places ({detail}).",
            f"أكبر فرق بين الترتيبين لدى {_bdi(names)}: {_bdi(str(widest))} مراكز ({detail_ar}).",
            (Decimal(widest), *(Decimal(x) for _g, ra, rb in top for x in (ra, rb))),
            (),
            tuple(g.label for g, _ra, _rb in top),
            tuple((groups.index(g), key) for g, _ra, _rb in top for key in (a, b)),
            "rank_gap",
        )
    )
    return out


def _difference(plan: Plan, totals: dict[str, Decimal], label: str, currency: str) -> list[Fact]:
    pair = difference_pair(plan)
    if "difference" not in plan.extras or pair is None:
        return []
    a, b = pair
    kind = measure(a).kind
    value = totals[a] - totals[b]

    def show(x: Decimal) -> str:
        return display(kind, x, currency)

    return [
        Fact(
            f"In {label}, {plan.label(a).lower()} minus {plan.label(b).lower()}: "
            f"{show(totals[a])} \u2212 {show(totals[b])} = {show(value)}.",
            f"في {_bdi(label)}، الفرق بين {_ar(plan, a)} و{_ar(plan, b)}: "
            f"{_bdi(show(totals[a]))} \u2212 {_bdi(show(totals[b]))} = {_bdi(show(value))}.",
            (totals[a], totals[b], abs(value)),
            (),
            (label,),
            ((0, a), (0, b)) if not plan.group_dims else (),
            "difference",
        )
    ]


MAX_LEAD_FACTS = 5


def lead_facts(found: Sequence[Fact]) -> list[Fact]:
    """The calculations written out when the model's summary did not pass: the asked-for
    ones first, then the first few others."""

    asked = [f for f in found if f.required]
    rest = [f for f in found if not f.required]
    return asked + rest[: max(MAX_LEAD_FACTS - len(asked), 1)]


def _change_rank(changes: Sequence[Fact], key: str, currency: str) -> Fact:
    """Which series rose most: by amount and by percent, which can differ. Each leader is
    given with both its amount and its percentage."""

    m = measure(key)
    by_amount = max(changes, key=lambda f: f.sign * f.numbers[2])
    with_pct = [f for f in changes if f.percents]
    by_pct = max(with_pct, key=lambda f: f.sign * f.percents[0]) if with_pct else by_amount
    a_name, p_name = by_amount.labels[2], by_pct.labels[2]
    amount = display(m.kind, by_amount.numbers[2], currency)
    a_pct = f", {by_amount.percents[0]}%" if by_amount.percents else ""
    a_words = "rise" if by_amount.sign > 0 else "change"
    english = f"Largest {a_words} by amount: {a_name} ({amount}{a_pct})"
    arabic = f"الأكبر بالقيمة: {_bdi(a_name)} ({_bdi(amount + a_pct)})"
    numbers = [by_amount.numbers[2]]
    percents = list(by_amount.percents[:1])
    if by_pct.percents and by_pct is not by_amount:
        pct = f"{by_pct.percents[0]}%"
        p_amount = display(m.kind, by_pct.numbers[2], currency)
        english += f"; by percent: {p_name} ({pct}, {p_amount})"
        arabic += f"؛ بالنسبة: {_bdi(p_name)} ({_bdi(pct + '، ' + p_amount)})"
        numbers.append(by_pct.numbers[2])
        percents.append(by_pct.percents[0])
    elif by_pct.percents:
        english += " (also the largest by percent)"
        arabic += " (وهو الأكبر بالنسبة أيضًا)"
    return Fact(
        english + ".",
        arabic + ".",
        tuple(numbers),
        tuple(percents),
        (a_name, p_name),
        (),
        "change_rank",
        0,
        ((a_name, "amount"), (p_name, "percent")),
    )


def _neighbours(plan: Plan, groups: Sequence[Group]) -> list[tuple[int, int]]:
    """Row index pairs that are next to each other in time, for a "one period to the next"
    comparison. When the rows are one time split of one span, a pair is two neighbouring
    calendar steps (3 and 4 Mar; Jan and Feb), found by label whatever the row order: a
    step with no matching rows has no row, and the rows on either side of it are not
    neighbours. Otherwise (compared periods) neighbouring rows, as listed."""

    if len(plan.group_dims) == 1 and plan.group_dims[0] in TIME_DIMS and len(plan.periods) == 1:
        grain, span = plan.group_dims[0], plan.periods[0]
        labels = []
        day = _bucket_start(span.start, grain)
        while day <= span.end:
            labels.append(_key_label(plan, grain, day.isoformat()))
            day = _bucket_end(day, grain) + timedelta(days=1)
        row = {g.label: i for i, g in enumerate(groups)}
        return [(row[a], row[b]) for a, b in pairwise(labels) if a in row and b in row]
    return list(pairwise(range(len(groups))))


def _steps_of(plan: Plan, key: str, groups: Sequence[Group], currency: str) -> list[Fact]:
    """The largest rise and fall between neighbouring periods ("month to month")."""

    if plan.order and plan.group_dims[0] not in TIME_DIMS and plan.group_dims[0] != "period":
        return []  # sorted by the figure, the neighbours are not next in time
    m = measure(key)
    if m.kind == "percent":
        return []
    pairs = _neighbours(plan, groups)
    if not pairs:
        return []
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


def _spread(plan: Plan, key: str, groups: Sequence[Group], currency: str) -> list[Fact]:
    """How far the highest is above the lowest."""

    m = measure(key)
    hi = max(range(len(groups)), key=lambda i: groups[i].values[key])
    lo = min(range(len(groups)), key=lambda i: groups[i].values[key])
    if hi == lo or groups[hi].values[key] == groups[lo].values[key]:
        return []
    gap = groups[hi].values[key] - groups[lo].values[key]
    pct = percent(gap, groups[lo].values[key])
    amount = display(m.kind, gap, currency)
    pct_text = f" ({pct}% more)" if pct is not None else ""
    pct_ar = f" (أعلى بنسبة {pct}%)" if pct is not None else ""
    return [
        Fact(
            f"The highest, {groups[hi].label}, is {amount} above the lowest, "
            f"{groups[lo].label}{pct_text}.",
            f"الأعلى {_bdi(groups[hi].label)} يزيد على الأقل {_bdi(groups[lo].label)} بمقدار "
            f"{_bdi(amount)}{_bdi(pct_ar) if pct_ar else ''}.",
            (gap,),
            (pct,) if pct is not None else (),
            (groups[hi].label, groups[lo].label),
            ((hi, key), (lo, key)),
            "gap",
        )
    ]


def _together(
    plan: Plan,
    first: str,
    groups: Sequence[Group],
    total: Decimal,
    show: Callable[[Decimal], str],
) -> Fact:
    """The top groups added up, and their share of everything counted (the denominator)."""

    together = sum((g.values[first] for g in groups), Decimal(0))
    part = percent(together, total)
    exact = rate(together, total)
    names = _join([g.label for g in groups])
    end, end_ar = ("bottom", "أقل") if plan.order == "asc" else ("top", "أعلى")
    return Fact(
        f"The {end} {len(groups)} together ({names}): {show(together)}"
        + (f", {exact}% of the total {show(total)}." if exact is not None else "."),
        f"{end_ar} {len(groups)} معًا ({_bdi(names)}): {_bdi(show(together))}"
        + (f"، {_bdi(f'{exact}%')} من الإجمالي {_bdi(show(total))}." if exact is not None else "."),
        (together, total),
        tuple(x for x in (part, exact) if x is not None),
        tuple(g.label for g in groups),
        tuple((i, first) for i in range(len(groups))),
        "together",
    )


def _change(
    plan: Plan,
    key: str,
    groups: Sequence[Group],
    ia: int,
    ib: int,
    currency: str,
    series: str = "",
) -> Fact:
    """From the first group to the last, exact; the percentage to one decimal place. From
    a zero start there is no percentage: the sentence says so."""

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
    signed = f"\u2212{amount}" if change < 0 else amount  # "a change of minus USD 12,384.00"
    pct_text = f" ({abs(pct)}%)" if pct is not None and change != 0 else ""
    head = f"{series}: {plan.label(key).lower()}" if series else plan.label(key)
    at = _at(plan)
    english = f"{head} {words} from {show(va)} {at} {a.label} to {show(vb)} {at} {b.label}" + (
        f", a change of {signed}{pct_text}." if change != 0 else "."
    )
    ar_head = f"{_bdi(series)}: {_ar(plan, key)}" if series else _ar(plan, key)
    arabic = (
        f"{ar_head} {ar} من {_bdi(show(va))} في {_bdi(a.label)} إلى "
        f"{_bdi(show(vb))} في {_bdi(b.label)}"
        + (f"، بفارق {_bdi(amount)}{_bdi(pct_text) if pct_text else ''}." if change != 0 else ".")
    )
    kind = "change"
    if va == 0 and change != 0:
        english = english[:-1] + (
            f"; a percentage change is not defined, because {a.label} starts from zero."
        )
        arabic = arabic[:-1] + f"؛ ولا تُعرَّف نسبة التغير لأن {_bdi(a.label)} يبدأ من الصفر."
        kind = "zero_base" if not series else "change"
    return Fact(
        english,
        arabic,
        (va, vb, abs(change)),
        (abs(pct),) if pct is not None else (),
        (a.label, b.label, *([series] if series else [])),
        ((ia, key), (ib, key)),
        kind,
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


_WORD = re.compile(r"[^\W\d_]+", re.U)


def drop_repeats(
    sentences: Sequence[str], cites: Sequence[list[tuple[int, str]]]
) -> tuple[list[str], list[list[tuple[int, str]]]]:
    """The summary without sentences that only restate an earlier one: the same figures
    with mostly the same words ("Gross sales were USD 31.6M ... The total gross sales
    amounted to USD 31.6M ...")."""

    kept: list[str] = []
    kept_cites: list[list[tuple[int, str]]] = []
    seen: list[tuple[frozenset[str], set[str]]] = []
    for sentence, cited in zip(sentences, cites, strict=False):
        numbers = frozenset(m.group(1).rstrip(",.") for m in _NUMBER.finditer(sentence))
        words = {w.lower() for w in _WORD.findall(sentence) if len(w) > 2}
        repeat = bool(numbers) and any(
            numbers == n and len(words & w) >= 0.4 * len(words | w) for n, w in seen
        )
        if repeat:
            continue
        seen.append((numbers, words))
        kept.append(sentence)
        kept_cites.append(cited)
    return kept, kept_cites


def figure_name(plan: Plan, key: str) -> str:
    """The figure's name in "the highest ... was": "number of orders" for a count, so the
    sentence reads as one thing (not "the highest orders was")."""

    name = plan.label(key).lower()
    return f"number of {name}" if measure(key).kind == "integer" else name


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
    changes = [f for f in found if f.kind in ("change", "zero_base")]
    series_at = {i for i, d in enumerate(plan.group_dims) if d != "period" and d not in TIME_DIMS}
    highest = next((f for f in found if f.kind == "highest"), None)
    lowest = next((f for f in found if f.kind == "lowest"), None)
    for number, sentence in enumerate(sentences, start=1):
        if unsupported_source(sentence):
            problems.append(f"sentence {number}: source not in the query evidence")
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
        if _SAME.search(sentence) and len({w.value for w in _written(stripped)}) >= 2:
            # "grew by the same percentage, 41.3% and 41.2%"
            problems.append(f"sentence {number}: the figures differ; do not call them the same")
        for written in _written(stripped):
            if written.value in small and _counts(sentence, written):
                continue
            near = _nearest(sentence, written, named, aliases) if named else []
            names = {g.label for g in near}
            if written.is_percent:
                pool = [f for f in found if not names or names & set(f.labels)] or list(found)
                own_pcts = [
                    v
                    for g in (near or groups)
                    for k, v in g.values.items()
                    if k.endswith("_share") or k in DERIVED_PERCENTS
                ]
                if not any(_close(written, p) for f in pool for p in f.percents) and not any(
                    _close(written, p) for p in own_pcts
                ):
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
        compared = _compared(sentence, named, plan.measures[0], aliases)
        if compared is not None:
            # "Q2 beat Q4 by ...": two groups compared with each other, not a change over
            # time; the order of their values is what is checked.
            signs = set()
            if not compared[0]:
                problems.append(f"sentence {number}: {compared[1]}")
        if len(signs) == 1:
            sign = signs.pop()
            up, down = bool(_UP.search(sentence)), bool(_DOWN.search(sentence))
            if up and not down and sign < 0:
                problems.append(f"sentence {number}: the figures fell, they did not rise")
            if down and not up and sign > 0:
                problems.append(f"sentence {number}: the figures rose, they did not fall")
        one = named[0].label if len(named) == 1 else None
        high, low = bool(_HIGH.search(sentence)), bool(_LOW.search(sentence))
        gap = next((f for f in found if f.kind == "rank_gap"), None)
        if gap is not None and _GAP_WORDS.search(sentence):
            if one and high and one not in gap.labels:
                problems.append(
                    f"sentence {number}: {one} does not have the biggest gap between its ranks"
                )
            high = low = False  # "the biggest gap" is about ranks, not the highest figure
        problems += [
            f"sentence {number}: {p}" for p in _rank_claims(sentence, plan, groups, found, aliases)
        ]
        if one and highest and high and not low and one not in highest.labels:
            problems.append(f"sentence {number}: {one} is not the highest")
        if one and lowest and low and not high and one not in lowest.labels:
            problems.append(f"sentence {number}: {one} is not the lowest")
        problems += [
            f"sentence {number}: {p}" for p in _other_extremes(sentence, plan, groups, aliases)
        ]
        problems += [f"sentence {number}: {p}" for p in _ties(sentence, named, highest, lowest)]
        if _mixed_units(sentence, plan, found):
            problems.append(
                f"sentence {number}: amounts and counts are different units; state each "
                "change on its own instead of saying which grew most"
            )
        problems += [f"sentence {number}: {p}" for p in _most_change(sentence, found, named_labels)]
        problems += [f"sentence {number}: {p}" for p in _most_share(sentence, found, named_labels)]
        cites.append(list(dict.fromkeys(cited)))
    return problems, cites


_TIE_WORDS = re.compile(r"\b(?:tie[sd]?|tying|one of|both|joint(?:ly)?|equal(?:ly)?|each)\b", re.I)


_GAP_WORDS = re.compile(r"\b(?:gap|apart|differ\w*|difference|mismatch)\b", re.I)
# "6th", "ranks 4", "ranked #2", "in 3rd place"; never "of 19" (the count ranked).
_RANK_SAID = re.compile(
    r"\b(\d{1,3})(?:st|nd|rd|th)\b|\branks?(?:ed)?\s+(?:no\.?\s*|number\s+|#\s*)?(\d{1,3})\b"
    r"|#\s*(\d{1,3})\b",
    re.I,
)


def _ranks_of(plan: Plan, groups: Sequence[Group], found: Sequence[Fact]) -> dict[str, set[int]]:
    """Each group's ranks (by its first two figures among every group), when the answer
    states ranks."""

    if not any(f.kind in ("dependent_rank", "rank_gap") for f in found):
        return {}
    keys = plan.measures[:2]
    out: dict[str, set[int]] = {}
    for g in groups:
        ranks = set()
        for key in keys:
            if rank_key(key) in g.values:
                ranks.add(int(g.values[rank_key(key)]))
            elif key in g.values:
                ranks.add(
                    1 + sum(1 for h in groups if key in h.values and h.values[key] > g.values[key])
                )
        out[g.label] = ranks
    for f in found:
        if f.kind == "dependent_rank" and len(f.labels) == 1 and len(f.numbers) == 4:
            out.setdefault(f.labels[0], set()).add(int(f.numbers[2]))
    return out


def _rank_claims(
    sentence: str,
    plan: Plan,
    groups: Sequence[Group],
    found: Sequence[Fact],
    aliases: dict[str, set[str]],
) -> list[str]:
    """ "Document Intelligence Suite 2 ranks 3rd by net sales": a rank said after a group's
    name must be one of that group's ranks."""

    ranks = _ranks_of(plan, groups, found)
    if not ranks:
        return []
    spots = sorted(
        (start, label)
        for label in ranks
        for name in aliases.get(label, {label})
        for start, _end in _spans(sentence, name, aliases)
    )
    out = []
    for said in _RANK_SAID.finditer(sentence):
        value = int(next(x for x in said.groups() if x))
        before = [label for start, label in spots if start < said.start()]
        if not before:
            continue
        label = before[-1]
        if value not in ranks[label]:
            shown = " or ".join(ordinal(r) for r in sorted(ranks[label]))
            out.append(f"{label} ranks {shown}, not {ordinal(value)}")
    return out


_EXTREME_OF = {
    "units": re.compile(r"\b(highest|most|lowest|fewest|least)\s+(?:number\s+of\s+)?units\b", re.I),
    "orders": re.compile(
        r"\b(highest|most|lowest|fewest|least)\s+(?:number\s+of\s+)?orders?\b(?!\s+value)", re.I
    ),
    "customers": re.compile(
        r"\b(highest|most|lowest|fewest|least)\s+(?:number\s+of\s+)?customers\b", re.I
    ),
    "average_order": re.compile(r"\b(highest|lowest)\s+average\s+order\b", re.I),
}


def _other_extremes(
    sentence: str, plan: Plan, groups: Sequence[Group], aliases: dict[str, set[str]]
) -> list[str]:
    """ "A had the highest units sold at 144, followed by B with 152": the group named just
    before such a claim must lead in that figure. The ranking by the plan's first figure is
    checked on its own; this covers the others."""

    spots = sorted(
        (start, g.label)
        for g in groups
        for name in aliases.get(g.label, {g.label})
        for start, _end in _spans(sentence, name, aliases)
    )
    out = []
    for key in plan.measures[1:]:
        values = {g.label: g.values[key] for g in groups if key in g.values}
        pattern = _EXTREME_OF.get(key)
        if pattern is None or len(values) < 2:
            continue
        for said in pattern.finditer(sentence):
            before = [label for start, label in spots if start < said.start() and label in values]
            if not before:
                continue
            low = said[1].lower() in ("lowest", "fewest", "least")
            best = min(values.values()) if low else max(values.values())
            if values[before[-1]] != best:
                word = "lowest" if low else "highest"
                out.append(f"{before[-1]} does not have the {word} {measure(key).label.lower()}")
    return out


def _ties(
    sentence: str, named: Sequence[Group], highest: Fact | None, lowest: Fact | None
) -> list[str]:
    """ "The lowest was January" when January and April tie: every tied group is named."""

    out = []
    labels = {g.label for g in named}
    for fact, words, word in ((highest, _HIGH, "highest"), (lowest, _LOW, "lowest")):
        if fact is None or len(fact.labels) < 2 or not words.search(sentence):
            continue
        tied = set(fact.labels)
        if labels & tied and not tied <= labels and not _TIE_WORDS.search(sentence):
            out.append(f"{_join(sorted(tied))} tie for the {word}: name them all")
    return out


def _mixed_units(sentence: str, plan: Plan, found: Sequence[Fact]) -> bool:
    """ "Net sales grew most", "net sales grew more by amount": with one series and figures
    in different units (an amount and a count) there is no amount to rank a change against.
    Their percentages can be compared ("orders grew faster in percent")."""

    most = bool(_MOST.search(sentence) and _UP.search(sentence))
    more = bool(_GREW_MORE.search(sentence))
    if not (most or more) or _STEP_WORDS.search(sentence):
        return False
    if any(f.kind == "change_rank" for f in found):
        return False
    kinds = {measure(m).kind for m in plan.measures}
    if len(kinds) < 2:
        return False
    by_percent = bool(_IN_PERCENT.search(sentence))
    return most or bool(_BY_AMOUNT.search(sentence)) or not by_percent


_GREW_MORE = re.compile(
    r"\b(?:grew|rose|increased|gained|climbed|jumped|expanded)\s+(?:\w+\s+)?"
    r"(?:more|faster|further)\b|\bmore\s+growth\b|\bgrew\s+(?:the\s+)?most\b",
    re.I,
)
_BY_AMOUNT = re.compile(
    r"\bby\s+(?:amount|value|volume|size)\b|\bin\s+(?:absolute|raw)\s+terms\b|\babsolute\b", re.I
)
_IN_PERCENT = re.compile(r"%|\bper\s?cent\w*|\bpercentage\b|\brate\b", re.I)
_CHANGED = re.compile(r"\b(?:chang\w*|mov\w*|shift\w*|swing\w*|swung)\b", re.I)


def _most_share(sentence: str, found: Sequence[Fact], named: set[str]) -> list[str]:
    """ "North Africa's share changed the most": it must be the largest move in percentage
    points (either way, or the largest rise or fall when the sentence says which)."""

    changes = [f for f in found if f.kind == "share_change"]
    if len(changes) < 2 or not _MOST.search(sentence):
        return []
    claimed = [f for f in changes if f.labels[0] in named]
    if len(claimed) != 1:
        return []
    up, down = bool(_UP.search(sentence)), bool(_DOWN.search(sentence))
    if _CHANGED.search(sentence) or up == down:
        pool, how = changes, "changed"
        size = {id(f): abs(_signed_points(f)) for f in pool}
    elif up:
        pool, how = [f for f in changes if f.sign > 0], "rose"
        size = {id(f): _signed_points(f) for f in pool}
    else:
        pool, how = [f for f in changes if f.sign < 0], "fell"
        size = {id(f): -_signed_points(f) for f in pool}
    if not pool:
        return []
    widest = max(size.values())
    leaders = {f.labels[0] for f in pool if size[id(f)] == widest}
    if claimed[0].labels[0] in leaders:
        return []
    return [
        f"{claimed[0].labels[0]}'s share is not the one that {how} the most in percentage "
        f"points; that is {_join(sorted(leaders))} ({widest} points)"
    ]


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


_ABOVE = re.compile(
    r"\b(?:higher|more|greater|larger|bigger|above|ahead\s+of|beat|beats|exceed(?:s|ed)?|"
    r"outsold|outperformed|led)\b",
    re.I,
)
_BELOW = re.compile(r"\b(?:lower|less|smaller|below|behind|trailed)\b", re.I)
_SAME = re.compile(
    r"\bthe\s+same\s+(?:percentage|percent|rate|amount|growth|pace|share|figure|number|value)\b"
    r"|\b(?:equal(?:ly)?|identical(?:ly)?)\b",
    re.I,
)
_AGAINST = re.compile(
    r"\bthan\b|\b(?:beat|beats|ahead\s+of|exceed(?:s|ed)?|outsold|outperformed|led|above|"
    r"below|behind|trailed)\b",
    re.I,
)
_OVER_TIME = re.compile(
    r"\bfrom\b.+\bto\b|\b(?:rose|grew|increased|fell|declined|decreased|dropped|changed)\b",
    re.I,
)


def _compared(
    sentence: str, named: Sequence[Group], key: str, aliases: dict[str, set[str]]
) -> tuple[bool, str] | None:
    """A sentence comparing exactly two named groups ("Q2 was higher than Q4", "Q2 beat Q4
    by ..."): whether the first named is on the side the wording says. None when the
    sentence is not such a comparison."""

    if len(named) != 2 or key not in named[0].values or key not in named[1].values:
        return None
    if _OVER_TIME.search(sentence) or not _AGAINST.search(sentence):
        return None  # a change from one period to another, or no comparison at all
    above, below = bool(_ABOVE.search(sentence)), bool(_BELOW.search(sentence))
    if above == below:
        return None

    def first_at(g: Group) -> int:
        spans = [
            a for name in {g.label, *aliases[g.label]} for a, _ in _spans(sentence, name, aliases)
        ]
        return min(spans) if spans else len(sentence)

    a, b = sorted(named, key=first_at)
    va, vb = a.values[key], b.values[key]
    right = va > vb if above else va < vb
    side = "above" if above else "below"
    return right, f"{a.label} is not {side} {b.label}"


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


def build_table(
    plan: Plan,
    groups: Sequence[Group],
    evidence_id: str,
    currency: str,
    totals: dict[str, Decimal] | None = None,
    totals_id: str | None = None,
) -> Built:
    keys = plan.columns()
    columns = [{"key": k, "label": plan.column_label(k), "type": plan.column_kind(k)} for k in keys]
    built = Built(columns, [], [g.label for g in groups], [])
    many = len(groups) > 1
    rows: list[tuple[int, str, dict[str, Decimal], str]] = [
        (g.row, g.label, g.values, evidence_id) for g in groups
    ]
    if "total_row" in plan.extras and totals is not None and totals_id is not None:
        # The whole period as one more row, cited to the totals query.
        rows.append((0, f"{plan.whole.label} (whole period)", totals, totals_id))
        built.row_labels.append(rows[-1][1])
        many = True
    for index, (row, label_of_row, values, source_id) in enumerate(rows):
        cells: list[dict[str, Any]] = []
        for key in keys:
            if key not in values:
                continue  # no share of a whole period: the cell is left out
            kind = plan.column_kind(key)
            cid = f"c{len(built.citations) + 1}"
            built.cite_ids[index, key] = cid
            source_column = key
            if key in DERIVED:
                source_column = DERIVED[key][0]
            elif key.endswith("_share"):
                source_column = key[: -len("_share")]
            elif key == "difference":
                source_column = (difference_pair(plan) or ("orders", ""))[0]
            ref = {"evidence_id": source_id, "row": row, "column": source_column}
            label = plan.column_label(key) + (f", {label_of_row}" if many else "")
            if key == AVERAGE.key:
                label += " (net sales \u00f7 orders)"
            built.citations.append({"citation_id": cid, **ref, "label": label})
            value = values[key]
            cells.append(
                {
                    "column": key,
                    "value": int(value) if kind == "integer" else format(value, "f"),
                    "display": display(kind, value, currency),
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
    spec: dict[str, Any] = {
        "kind": chart,
        "bars": bars,
        "line": line,
        "notes": notes,
        "groups": len(groups),
    }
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
    """For "by week": what to ask instead, since the data has no weekly split."""

    found = _ASKED_NO_SPLIT.search(question)
    if found is None:
        return None
    asked = _ASKED_NO_SPLIT.sub("", question).strip().rstrip(".?! ")
    return (
        "the data has no weekly split; ask for the same period by month, for example "
        f"\u201cMonthly {asked[:1].lower()}{asked[1:]}\u201d"
    )


def unplanned_message(reason: str) -> str:
    """The refusal when no plan passed the checks: say so, and what can be asked."""

    why = " ".join(reason.split())[:240].rstrip(".")
    return (
        "I couldn't build a checked analysis for this question"
        + (f" ({why})" if why else "")
        + ". Try asking it more directly. The sales data holds net, tax and gross sales, "
        "orders, units, customers, average order value and invoiced amounts, by day (up to "
        f"{MAX_GROUPS} days), month, quarter or year, region, country, customer, product, "
        "product tier or status, as totals, trends, top lists, comparisons and shares."
    )


def needs_customers(plan: Plan) -> bool:
    return "customer" in plan.dims or "customer" in dict(plan.filters)


def vocab_sql() -> str:
    """The values of every filterable dimension except customers (looked up when needed)."""

    parts = [
        "SELECT 'region' AS dim, o.region AS value FROM reporting.sales_orders o GROUP BY 2",
        "SELECT 'country', c.country FROM reporting.sales_customers c GROUP BY 2",
        "SELECT 'product', p.name FROM reporting.sales_products p GROUP BY 2",
        "SELECT 'sku', p.sku FROM reporting.sales_products p GROUP BY 2",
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


_ACCOUNT_CODE_HINT = re.compile(r"\b([A-Z]{2,5}-\d{2,6})\b")
_CUSTOMER_PHRASE_HINT = re.compile(
    r"\b(?:of|for|by|from|to|with|customer|account|client)\s+"
    r"([A-Z][\w'&.-]+(?:(?:,\s*|\s+(?:and|&)\s+|\s+)[A-Z][\w'&.-]+){0,4})",
)
_HINT_STOP = re.compile(
    r"\s+(?:from|in|during|between|for|on|over|since|until|to)\s+"
    r"(?:(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)\w*|q[1-4]|fy\s*\d{4}|h[12]|\d{4})\b.*$",
    re.I,
)


def question_customer_hints(question: str) -> list[str]:
    """Candidate customer names or account codes mentioned in a question, for lookup against
    ``reporting.sales_customers`` so a planner omission cannot silently drop a customer filter."""

    hints: list[str] = []
    for code in _ACCOUNT_CODE_HINT.findall(question):
        if code not in hints:
            hints.append(code)
    for match in _CUSTOMER_PHRASE_HINT.finditer(question):
        phrase = _HINT_STOP.sub("", match.group(1)).strip(" ,.?!")
        if len(_plain(phrase)) >= 3 and phrase not in hints:
            hints.append(phrase)
    return hints[:5]


def replace_plan(plan: Plan, **changes: Any) -> Plan:
    return Plan(**{**_fields(plan), **changes})


def _on(day: date, year: bool = True) -> str:
    return f"{day.day} {calendar.month_name[day.month]}" + (f" {day.year}" if year else "")


def partial_fact(plan: Plan, totals: dict[str, Decimal], reference: date, currency: str) -> Fact:
    """Which asked days the data covers, which it does not, and that the figures are only
    for the covered days (stated before any amount)."""

    covered = _join([p.label for p in plan.periods])
    missing = _join([p.label for p in plan.uncovered])
    first = plan.measures[0]
    amount = display(measure(first).kind, totals[first], currency)
    end = _on(reference)
    days = plan.periods[0]
    tail = len(plan.periods) == 1 and all(p.start > days.end for p in plan.uncovered)
    year = days.start.year
    if tail and days.start == date(year, 1, 1) and days.end.year == year:
        # "Sales of 2026" with data to 30 September: the covered part of the year.
        cut = _on(days.end, False)
        counted = (
            f", orders with status {_join([x.title() for x in plan.statuses])}"
            if plan.statuses and set(plan.statuses) != {"FULFILLED"}
            else ""
        )
        english = (
            f"{year} sales through {cut} were {amount} ({plan.label(first).lower()}{counted}), "
            f"covering 1 January to {_on(days.end)}. This is a partial result: data after "
            f"{_on(days.end)} is unavailable (coverage cutoff {end})."
        )
        arabic = (
            f"مبيعات {year} حتى {_bdi(cut)} بلغت {_bdi(amount)} ({_ar(plan, first)})، "
            f"وتغطي من 1 يناير إلى {_bdi(_on(days.end))}. هذه نتيجة جزئية: البيانات بعد "
            f"{_bdi(_on(days.end))} غير متاحة (تاريخ نهاية التغطية {_bdi(end)})."
        )
    else:
        english = (
            f"The asked interval is only partly covered: the data ends {end}, so {covered} "
            f"is covered and {missing} is not available. Partial {plan.label(first).lower()} "
            f"for {covered} only: {amount}."
        )
        arabic = (
            f"الفترة المطلوبة مغطاة جزئيًا فقط: تنتهي البيانات في {_bdi(end)}، لذلك "
            f"{_bdi(covered)} مغطاة و{_bdi(missing)} غير متاحة. القيمة الجزئية "
            f"({_ar(plan, first)}) لـ{_bdi(covered)} فقط: {_bdi(amount)}."
        )
    return Fact(
        english,
        arabic,
        (totals[first],) if measure(first).kind != "percent" else (),
        (),
        (covered, missing),
        (),
        "partial",
    )


def all_data_fact(
    plan: Plan, totals: dict[str, Decimal], currency: str, empty_months: Sequence[str]
) -> Fact:
    """ "Total sales" with no date: the total over every covered day, its dates, its
    metric and any month inside them with no orders at all."""

    first = plan.measures[0]
    days = plan.periods[0]
    amount = display(measure(first).kind, totals[first], currency)
    gaps = (
        f" No orders at all are recorded in {_join(list(empty_months))}; those months may be "
        "gaps in the data."
        if empty_months
        else " Every month in this range has recorded orders."
    )
    english = (
        f"Total {plan.label(first).lower()} across all available data, "
        f"{_on(days.start)} to {_on(days.end)}: {amount} (orders with status "
        f"{_join([s.title() for s in plan.statuses]) or 'any'}). Data after {_on(days.end)} "
        f"is unavailable.{gaps}"
    )
    arabic = (
        f"إجمالي {_ar(plan, first)} لكل البيانات المتاحة من {_bdi(_on(days.start))} إلى "
        f"{_bdi(_on(days.end))}: {_bdi(amount)}. البيانات بعد {_bdi(_on(days.end))} غير متاحة."
        + (f" لا توجد طلبات في {_bdi(_join(list(empty_months)))}." if empty_months else "")
    )
    return Fact(
        english,
        arabic,
        (totals[first],) if measure(first).kind != "percent" else (),
        (),
        (days.label,),
        ((0, first),),
        "coverage",
    )


# "Revenue" (or "turnover") is answered with the register's net sales of fulfilled orders.
# Said once, so the figure is not read as a reported, gross or cash-received amount.
_REVENUE_WORD = re.compile(r"\b(?:revenues?|turnover)\b|[اإ]يراد|العائدات", re.I)


def basis_fact(question: str, plan: Plan) -> Fact | None:
    """What a revenue figure is, when the question says "revenue" and the answer gives the
    register's net sales of fulfilled orders (the default basis): before tax, pending and
    cancelled orders left out, and not money received."""

    if not _REVENUE_WORD.search(question) or "net_sales" not in plan.measures:
        return None
    if plan.statuses != ("FULFILLED",) or plan.invoice_snapshot:
        return None
    return Fact(
        "Revenue here means net sales before tax of fulfilled orders in the sales register; "
        "pending and cancelled orders are left out, and it is not cash received from customers.",
        "الإيرادات هنا تعني صافي المبيعات قبل الضريبة للطلبات المنفذة في سجل المبيعات، دون "
        "الطلبات المعلقة أو الملغاة، وهي ليست النقد المحصل من العملاء.",
        (),
        (),
        (),
        (),
        "basis",
    )


def zero_fact(plan: Plan, currency: str) -> Fact:
    """A verified zero: every asked day is covered and no matching order exists."""

    first = plan.measures[0]
    label = plan.whole.label
    amount = display(measure(first).kind, Decimal("0.00"), currency)
    return Fact(
        f"Verified zero: the data covers {label} in full and records no matching orders, so "
        f"{plan.label(first).lower()} for {label} were {amount}.",
        f"صفر موثق: البيانات تغطي {_bdi(label)} بالكامل ولا توجد طلبات مطابقة، لذلك "
        f"{_ar(plan, first)} لـ{_bdi(label)}: {_bdi(amount)}.",
        (Decimal("0.00"),),
        (),
        (label,),
        ((0, first),),
        "zero",
    )


def line_coverage_sql(plan: Plan) -> str:
    """Check orders before any product join could silently drop incomplete ones."""

    # Use the requested periods and dashboard region. Product filters cannot be
    # applied until we know that all orders have usable product information.
    scoped = replace_plan(
        plan,
        source="orders",
        dims=(),
        measures=("orders",),
        filters=tuple(pair for pair in plan.filters if pair[0] == "region"),
        customer_region=False,
    )
    return lines_sql(_where(scoped))


def customer_names_sql(plan: Plan) -> str:
    """How many of the counted orders are under the placeholder customer of uploaded files,
    and how many actual customers the others name."""

    source = _from(plan)
    if " reporting.sales_customers c " not in f"{source} ":
        source += " JOIN reporting.sales_customers c ON c.id = o.customer_id"
    placeholder = _literal(PLACEHOLDER_CUSTOMER)
    amount = {"lines": "l.line_total", "invoices": "i.amount"}.get(plan.source, "o.subtotal")
    if plan.measures[0] == "gross_sales":
        amount = "o.total"
    return (
        f"SELECT count(DISTINCT o.id) AS orders,"  # noqa: S608 - catalogue parts and _literal
        f" count(DISTINCT o.id) FILTER (WHERE c.name = {placeholder}) AS placeholder_orders,"
        f" count(DISTINCT c.id) FILTER (WHERE c.name <> {placeholder}) AS named_customers,"
        f" sum({amount}) FILTER (WHERE c.name = {placeholder}) AS placeholder_amount"
        f" FROM {source} WHERE {_where(plan)}"
    )


def customer_names_fact(plan: Plan, row: Sequence[Any], evidence_index: int, currency: str) -> Fact:
    orders, placeholder, named = (Decimal(str(v or 0)) for v in row[:3])
    where = plan.whole.label
    amount = _decimal(row[3])
    if placeholder == 0:
        english = (
            f"Customer names: all {int(orders):,} orders in {where} name an actual customer "
            f"({int(named):,} customers), so a breakdown by named customer is available."
        )
        arabic = (
            f"أسماء العملاء: كل الطلبات ({_bdi(f'{int(orders):,}')}) في {_bdi(where)} تحمل اسم "
            f"عميل فعلي ({_bdi(f'{int(named):,}')} عميل)، لذلك يتوفر تقسيم حسب العميل."
        )
    else:
        value = display("money", amount, currency)
        basis = "Invoiced amount" if plan.source == "invoices" else "Net sales"
        if plan.measures[0] == "gross_sales":
            basis = "Gross sales"
        english = (
            f"{basis} without a customer name: {value} across {int(placeholder):,} "
            f"of {int(orders):,} orders in {where}. These sales are included in the total. "
            + (
                f"Only the {int(named):,} named customers can be ranked."
                if named
                else "No named customers can be ranked."
            )
        )
        arabic = (
            f"المبلغ بلا اسم عميل: {_bdi(value)} ضمن الإجمالي. "
            f"عدد الطلبات بلا اسم عميل: {int(placeholder):,} من {int(orders):,}. "
            f"عدد العملاء المسمّين: {int(named):,}."
        )
    return Fact(
        english,
        arabic,
        (orders, placeholder, named, orders - placeholder, amount),
        (),
        (where,),
        (),
        "customer_names",
    )


def required_facts(
    found: Sequence[Fact], summary: Sequence[str], growth: bool = False, compare: bool = False
) -> list[Fact]:
    """The asked-for calculations a drafted summary does not state in full: each must have
    every one of its numbers written somewhere in the summary. ``compare``: the question
    sets two periods or groups side by side, so a change between exactly two states both
    figures as well as the gap."""

    written = [w for sentence in summary for w in _written(sentence)]

    def stated(fact: Fact) -> bool:
        if fact.kind == "coverage" and not fact.numbers:  # its only content is the period
            return any(all(label in sentence for label in fact.labels) for sentence in summary)
        # In full: an asked-for figure rounded ("39.2%", "USD 39.0M") is not stated, so the
        # exact sentence is added.
        numbers = [n for n in fact.numbers if n != 0]
        plain = all(
            any(not w.is_percent and abs(w.value) == abs(n) for w in written) for n in numbers
        )
        pcts = all(any(w.is_percent and _as_precise(w, p) for w in written) for p in fact.percents)
        return plain and pcts

    out = []
    for fact in found:
        wanted = (
            fact.required
            or (growth and fact.kind == "change_rank")
            or (compare and fact.kind == "change" and len(fact.labels) == 2)
        )
        if wanted and not stated(fact):
            out.append(fact)
    return out


def _as_precise(written: Written, value: Decimal) -> bool:
    """Written exactly, or more precisely ("39.23%" states a fact's "39.2%" too)."""

    exponent = value.as_tuple().exponent
    step = Decimal(1).scaleb(exponent if isinstance(exponent, int) else 0)
    found = abs(written.value)
    return found == abs(value) or (
        written.step < step and found.quantize(step, rounding=ROUND_HALF_UP) == abs(value)
    )


def unanswered_message(reason: str, parts: Sequence[str]) -> str:
    """The refusal when no checked plan covers the question: what it asked for, so nothing is
    answered by a simpler question instead."""

    why = " ".join(reason.split())[:200].rstrip(".")
    named = _join(list(parts)[:6])
    return (
        "I couldn't build a checked analysis that answers every part of this question"
        + (f" ({why})" if why else "")
        + (f". It asks for {named}" if named else "")
        + ", and I won't replace it with a simpler total. Try asking for fewer parts at once."
    )


# -- trend answers ------------------------------------------------------------------------
#
# "How did sales change month by month?": one span split by month, quarter or year. The
# answer is written by these rules in a fixed order (never a drafted summary), so the same
# kind of question always reads the same way, with exact figures:
#   overall change, how many steps rose and fell, the largest rise and fall, the highest
#   and lowest period, the average per period, then the other figures' overall change.

TREND_KINDS = frozenset({"trend_change", "trend_steps", "step", "trend_peak", "trend_average"})
_TREND_STEP_WORDS = {
    "day": "day-to-day",
    "month": "month-to-month",
    "quarter": "quarter-to-quarter",
    "year": "year-to-year",
}
_TREND_UNIT_AR = {"day": "يوم", "month": "شهر", "quarter": "ربع", "year": "سنة"}


def is_trend(plan: Plan, groups: Sequence[Group]) -> bool:
    """One span split only by time, in time order, with at least three periods."""

    keys = plan.group_dims
    return (
        len(keys) == 1
        and keys[0] in TIME_DIMS
        and not plan.compared
        and not plan.top
        and not plan.order
        and len(groups) >= 3
        and measure(trend_measure(plan)).kind != "percent"
        and not (keys[0] == "day" and empty_days(plan, groups))
    )


def _at(plan: Plan) -> str:
    """ "on 3 Mar 2026" for a day, "in Mar 2026" for anything longer."""

    return "on" if plan.time_dim == "day" else "in"


def empty_days(plan: Plan, groups: Sequence[Group]) -> list[date]:
    """The days of a span split only by day that have no row: no matching order that day."""

    if plan.group_dims != ("day",) or len(plan.periods) != 1:
        return []
    span = plan.periods[0]
    shown = {g.label for g in groups}
    days = (span.start + timedelta(days=i) for i in range(_steps(span, "day")))
    return [d for d in days if _key_label(plan, "day", d.isoformat()) not in shown]


def empty_days_fact(plan: Plan, days: Sequence[date], total_days: int) -> Fact:
    """Says which days of a day-by-day answer had no matching order (so no row)."""

    labels = [_key_label(plan, "day", d.isoformat()) for d in days]
    english = (
        f"No matching orders on {_join(labels)} ({len(days)} of the {total_days} days), "
        "so those days had no sales and have no row."
    )
    arabic = (
        f"لا توجد طلبات مطابقة في {'، '.join(_bdi(x) for x in labels)} "
        f"({_bdi(str(len(days)))} من {_bdi(str(total_days))} يوم)، "
        "لذلك لا مبيعات ولا صف لتلك الأيام."
    )
    return Fact(english, arabic, (), (), tuple(labels), (), "empty_days")


def trend_measure(plan: Plan) -> str:
    """The figure the trend is about: net sales when asked for, else the first one."""

    return "net_sales" if "net_sales" in plan.measures else plan.measures[0]


def _bucket_start(day: date, unit: str) -> date:
    if unit == "day":
        return day
    if unit == "year":
        return date(day.year, 1, 1)
    if unit == "quarter":
        return date(day.year, 3 * ((day.month - 1) // 3) + 1, 1)
    return day.replace(day=1)


def _bucket_end(day: date, unit: str) -> date:
    if unit == "day":
        return day
    if unit == "year":
        return date(day.year, 12, 31)
    month = 3 * ((day.month - 1) // 3) + 3 if unit == "quarter" else day.month
    return date(day.year, month, calendar.monthrange(day.year, month)[1])


def _day_words(day: date) -> str:
    return f"{day.day} {calendar.month_name[day.month]} {day.year}"


def _partial_ends(plan: Plan, groups: Sequence[Group], unit: str) -> list[tuple[int, str, str]]:
    """The first or last period the span covers only in part: (index, English, Arabic)."""

    span = plan.periods[0]
    out = []
    if span.start != _bucket_start(span.start, unit):
        out.append((0, f"from {_day_words(span.start)}", f"من {_day_words(span.start)}"))
    if span.end != _bucket_end(span.end, unit):
        out.append((len(groups) - 1, f"to {_day_words(span.end)}", f"حتى {_day_words(span.end)}"))
    return out


def _partial_note(label: str, unit: str, words: str, words_ar: str, left_out: bool) -> Fact:
    tail_en = " It is left out of the comparisons below." if left_out else ""
    tail_ar = " لذلك لا يدخل في المقارنات أدناه." if left_out else ""
    return Fact(
        f"{label} is a partial {unit}: its figures cover only the days {words}." + tail_en,
        f"{_bdi(label)} {_TREND_UNIT_AR[unit]} جزئي: أرقامه تغطي الأيام {words_ar} فقط." + tail_ar,
        (),
        (),
        (label,),
        (),
        "partial",
    )


def _few_whole(
    plan: Plan,
    groups: Sequence[Group],
    partial: Sequence[tuple[int, str, str]],
    key: str,
    currency: str,
) -> list[Fact]:
    """Fewer than two whole periods (2024 from July, 2025, 2026 to September): each period
    with its figure, the partial ones named, and no change worked out between them."""

    unit = plan.time_dim or "month"
    m = measure(key)
    cut = {i: (w, a) for i, w, a in partial}
    parts, parts_ar = [], []
    for g in groups:
        index = groups.index(g)
        value = display(m.kind, g.values[key], currency)
        words, words_ar = cut.get(index, ("", ""))
        parts.append(f"{g.label}{f' ({words} only)' if words else ''} {value}")
        parts_ar.append(f"{_bdi(g.label)}{f' ({words_ar} فقط)' if words_ar else ''} {_bdi(value)}")
    whole = [g.label for i, g in enumerate(groups) if i not in cut]
    english = (
        f"{plan.label(key)} by {unit}: {'; '.join(parts)}. "
        + (
            f"Only {_join(whole)} is a whole {unit} in the data"
            if whole
            else f"No whole {unit} is in the data"
        )
        + f", so no like-for-like change between {unit}s is given."
    )
    arabic = (
        f"{_ar(plan, key)} حسب الفترة: {'؛ '.join(parts_ar)}. "
        "لا توجد فترتان كاملتان على الأقل، لذلك لا تُحسب نسبة تغير قابلة للمقارنة."
    )
    return [
        Fact(
            english,
            arabic,
            tuple(x for g in groups for x in _plain_numbers(m.kind, g.values[key])),
            (),
            tuple(g.label for g in groups),
            tuple((i, key) for i in range(len(groups))),
            "trend_change",
        )
    ]


def trend_facts(plan: Plan, groups: Sequence[Group], currency: str) -> list[Fact]:
    """The fixed trend answer (see above). ``groups`` are in time order. A first or last
    period the data covers only in part is named and left out of the comparisons."""

    unit = plan.time_dim or "month"
    key = trend_measure(plan)
    m = measure(key)

    def show(value: Decimal) -> str:
        return display(m.kind, value, currency)

    partial = _partial_ends(plan, groups, unit)
    lo_i = 1 if any(i == 0 for i, _w, _a in partial) else 0
    hi_i = (
        len(groups) - 2 if any(i == len(groups) - 1 for i, _w, _a in partial) else len(groups) - 1
    )
    if hi_i - lo_i < 1:
        return _few_whole(plan, groups, partial, key, currency)
    left_out = lo_i > 0 or hi_i < len(groups) - 1
    out = [_partial_note(groups[i].label, unit, w, a, left_out) for i, w, a in partial]
    whole = list(range(lo_i, hi_i + 1))
    span_groups = [groups[i] for i in whole]
    out.append(replace(_change(plan, key, groups, lo_i, hi_i, currency), kind="trend_change"))

    # Day to day (month to month): only calendar neighbours, never across a missing day.
    pairs = _neighbours(plan, span_groups)
    steps = [span_groups[j].values[key] - span_groups[i].values[key] for i, j in pairs]
    if steps:
        up, down = sum(1 for x in steps if x > 0), sum(1 for x in steps if x < 0)
        flat = len(steps) - up - down
        step_words = _TREND_STEP_WORDS[unit]
        english = (
            f"{plan.label(key)} rose in {up} of the {len(steps)} {step_words} steps"
            f" and fell in {down}" + (f"; it did not change in {flat}." if flat else ".")
        )
        arabic = (
            f"ارتفع {_ar(plan, key)} في {up} من {len(steps)} خطوة بين فترات متتالية "
            f"وانخفض في {down}" + (f"، ولم يتغير في {flat}." if flat else ".")
        )
        out.append(
            Fact(
                english,
                arabic,
                (Decimal(up), Decimal(down), Decimal(len(steps))),
                (),
                (),
                (),
                "trend_steps",
            )
        )
    for fact in _steps_of(plan, key, span_groups, currency):
        out.append(replace(fact, cites=tuple((i + lo_i, k) for i, k in fact.cites)))

    hi = max(whole, key=lambda i: groups[i].values[key])
    lo = min(whole, key=lambda i: groups[i].values[key])
    if groups[hi].values[key] != groups[lo].values[key]:
        a, b = groups[hi], groups[lo]
        name = figure_name(plan, key)
        out.append(
            Fact(
                f"The highest {name} was {_at(plan)} {a.label} ({show(a.values[key])}) and the"
                f" lowest {_at(plan)} {b.label} ({show(b.values[key])}).",
                f"أعلى {_ar(plan, key)} كان في {_bdi(a.label)} ({_bdi(show(a.values[key]))}) "
                f"والأقل في {_bdi(b.label)} ({_bdi(show(b.values[key]))}).",
                (*_plain_numbers(m.kind, a.values[key]), *_plain_numbers(m.kind, b.values[key])),
                (),
                (a.label, b.label),
                ((hi, key), (lo, key)),
                "trend_peak",
            )
        )
    if additive(plan, key):
        total = sum((g.values[key] for g in span_groups), Decimal(0))
        whole_word = f"whole {unit}s" if left_out else f"{unit}s"
        if m.kind == "money":
            average = (total / len(span_groups)).quantize(Decimal("0.01"))
            shown, of_total = display("money", average, currency), show(total)
        else:  # a count: "112 orders" ("112.3 orders" when it does not divide evenly)
            average = (total / len(span_groups)).quantize(Decimal("0.1")).normalize()
            what = plan.label(key).lower()
            shown, of_total = f"{average:,f} {what}", f"{show(total)} {what}"
        out.append(
            Fact(
                f"Average per {unit}: {shown} ({of_total} over {len(span_groups)} {whole_word}).",
                f"المتوسط لكل {_TREND_UNIT_AR[unit]}: {_bdi(shown)} ({_bdi(of_total)} "
                f"على {len(span_groups)}).",
                (average, total),
                (),
                (),
                (),
                "trend_average",
            )
        )
    for other in plan.measures:
        if other != key and measure(other).kind != "percent":
            change = _change(plan, other, groups, lo_i, hi_i, currency)
            out.append(replace(change, kind="change"))
    return out
