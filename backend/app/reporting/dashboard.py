"""The sales dashboard: fixed aggregates over the authoritative sales dataset.

Everything shown comes from the same source, rules and coverage as the verified sales
reports (``app.reporting.workflow``): the tenant's imported sales dataset plus the approved
uploads the caller may read, the report profile's order statuses, order dates and
tax-exclusive subtotals. No model writes or runs anything here.

Per request:

1. Authorize ``dataset.query`` for the caller and read their coverage (application role).
2. Run the fixed queries below in one read-only snapshot as the restricted reporting role.
3. Check that the parts add up to the totals.
4. Authorize again and confirm the caller's data did not change meanwhile; then audit.

Amounts stay exact decimals. Currencies are never mixed: one request reports one currency.
"""

from __future__ import annotations

import csv
import hashlib
import io
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID

from sqlalchemy import Connection, Engine, text

from app.db.engine import tenant_transaction
from app.reporting import coverage as cov
from app.reporting import dashboard_scope as ds
from app.reporting import store
from app.reporting.access import authorize_dataset
from app.reporting.analysis import show_value
from app.reporting.board_access import account_sections
from app.reporting.board_documents import department_sections, readable
from app.reporting.board_ledger import ledger_sections
from app.reporting.board_publish import live_sections
from app.reporting.contracts import ReportProfile
from app.reporting.dashboard_scope import Window
from app.reporting.executor import FixedQuery, QueryError, QueryResult, ReportExecutor, Select
from app.reporting.line_coverage import lines_sql
from app.repositories.audit import record_audit_event
from app.schemas.boards import BoardCatalog, BoardSection
from app.schemas.dashboard import (
    DashboardBreakdown,
    DashboardChange,
    DashboardCheck,
    DashboardCoverage,
    DashboardDay,
    DashboardDetails,
    DashboardEvidence,
    DashboardFigure,
    DashboardInsight,
    DashboardMetric,
    DashboardOptions,
    DashboardPart,
    DashboardPeriod,
    DashboardPoint,
    DashboardProduct,
    DashboardQuery,
    DashboardRegion,
    DashboardScope,
    DashboardSeries,
    DashboardSource,
    DashboardStatus,
    DashboardTable,
    SalesDashboard,
)
from app.security.context import AccessContext
from app.tenancy.config import RUN_KIND_PACK, CapabilityDisabled, require_pack

REPORT_KEY = "sales.fulfilled"
UNSPECIFIED = "UNSPECIFIED"
TOP_ROWS = 4
PAGE_SIZE = 10
EXPORT_ROWS = 1000

PRODUCT_SORTS = {
    "net_sales": "c.net",
    "units": "c.units",
    "product": "lower(c.name)",
    "change": "CASE WHEN p.net > 0 THEN (c.net - p.net) / p.net END",
}
DAY_SORTS = {
    "net_sales": "d.net",
    "orders": "d.orders",
    "day": "d.day",
    "average": "d.net / d.orders",
}
Order = Literal["asc", "desc"]
Kind = Literal["products", "days"]

NO_PREVIOUS = "No comparison period in the covered data"
ZERO_BASE = "The comparison period has no value to compare with"


class DashboardRestricted(Exception):
    """The caller may not query the sales data (or the tenant has none: same answer)."""


class DashboardUnavailable(Exception):
    """Reporting is not configured, busy, or the data changed during the request."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class InvalidFilter(Exception):
    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


@dataclass(frozen=True, slots=True)
class Filters:
    start: date | None = None
    end: date | None = None
    region: str | None = None
    currency: str | None = None


@dataclass(frozen=True, slots=True)
class Access:
    profile: ReportProfile
    dataset: str
    fingerprint: str
    first: date | None
    last: date
    invoice_snapshot: date
    uploads: tuple[tuple[str, date, date], ...]  # title, first day, last day
    epoch: int


@dataclass(slots=True)
class Totals:
    orders: int = 0
    net: Decimal = Decimal("0.00")
    tax: Decimal = Decimal("0.00")
    customers: int = 0
    unnamed: int = 0  # orders under the placeholder customer of uploaded files


@dataclass(slots=True)
class Lines:
    """Whether the order lines explain the order amounts of a period in full."""

    orders: int = 0
    missing: int = 0
    mismatched: int = 0
    net: Decimal = Decimal("0.00")

    @property
    def complete(self) -> bool:
        return self.missing == 0 and self.mismatched == 0


@dataclass(slots=True)
class View:
    """One computed dashboard and what it was computed from."""

    access: Access
    fetched_at: datetime
    options: DashboardOptions
    status: DashboardStatus = "ready"
    message: str | None = None
    window: Window | None = None
    asked: Window | None = None
    previous: Window | None = None
    previous_reason: str | None = None
    currency: str = ""
    region: str | None = None
    now: Totals = field(default_factory=Totals)
    before: Totals | None = None
    lines: Lines | None = None
    lines_before: Lines | None = None
    days: dict[date, tuple[int, Decimal]] = field(default_factory=dict)
    days_before: dict[date, tuple[int, Decimal]] = field(default_factory=dict)
    regions: dict[str, tuple[int, Decimal]] = field(default_factory=dict)
    regions_before: dict[str, tuple[int, Decimal]] = field(default_factory=dict)
    products: list[DashboardProduct] = field(default_factory=list)
    product_count: int = 0
    checks: list[DashboardCheck] = field(default_factory=list)
    queries: list[DashboardQuery] = field(default_factory=list)


def placeholder_customer(tenant_id: UUID) -> UUID:
    """The "Uploaded file" customer of migration 0024: never a real customer."""

    digest = hashlib.md5(  # noqa: S324 - an identifier, not security
        f"{tenant_id}:uploaded-file-customer".encode()
    ).hexdigest()
    return UUID(digest)


def _money(value: Decimal) -> str:
    return format(value.quantize(Decimal("0.01")), "f")


def _period(window: Window) -> DashboardPeriod:
    return DashboardPeriod(start=window.start, end=window.end, label=window.label)


def _amount(currency: str, value: Decimal) -> str:
    whole = value == value.to_integral_value()
    return f"{currency} {value:,.0f}" if whole else f"{currency} {value:,.2f}"


def change(
    now: Decimal | None, before: Decimal | None, *, money: bool = True, reason: str | None = None
) -> DashboardChange:
    """The change against the comparison period; no percentage without a valid base."""

    def shown(value: Decimal) -> str:
        return _money(value) if money else format(value, "f")

    if reason is None and before is None:
        reason = NO_PREVIOUS
    if reason is not None or now is None or before is None:
        return DashboardChange(
            percent=None, previous=None, difference=None, reason=reason or ZERO_BASE
        )
    rise = ds.percent(now - before, before)
    return DashboardChange(
        percent=None if rise is None else format(rise, "f"),
        previous=shown(before),
        difference=shown(now - before),
        reason=ZERO_BASE if rise is None else None,
    )


# -- fixed SQL -------------------------------------------------------------------------------
# Values are always bound parameters. Text is joined only from the constants in this module.

_ELIGIBLE = (
    "o.status = ANY(%(statuses)s::text[]) AND o.currency = %(currency)s"
    " AND o.order_date BETWEEN %(start)s::date AND %(end)s::date"
)
_IN_REGION = " AND o.region = %(region)s"

_CURRENCIES = (
    "SELECT o.currency AS currency, count(*) AS orders FROM reporting.sales_orders o"
    " WHERE o.status = ANY(%(statuses)s::text[])"
    " AND o.order_date BETWEEN %(start)s::date AND %(end)s::date"
    " GROUP BY o.currency ORDER BY count(*) DESC, o.currency"
)
_REGIONS = (
    "SELECT o.region AS region, count(*) AS orders, sum(o.subtotal) AS net"  # noqa: S608
    f" FROM reporting.sales_orders o WHERE {_ELIGIBLE}"
    " GROUP BY o.region ORDER BY sum(o.subtotal) DESC, o.region"
)


def _totals_sql(where: str) -> str:
    return (
        "SELECT count(*) AS orders, coalesce(sum(o.subtotal), 0) AS net,"  # noqa: S608
        " coalesce(sum(o.tax), 0) AS tax,"
        " count(DISTINCT o.customer_id) FILTER (WHERE o.customer_id <> %(placeholder)s::uuid)"
        " AS customers,"
        " count(*) FILTER (WHERE o.customer_id IS NULL OR o.customer_id = %(placeholder)s::uuid)"
        " AS unnamed"
        f" FROM reporting.sales_orders o WHERE {where}"
    )


def _days_sql(where: str) -> str:
    return (
        "SELECT o.order_date AS day, count(*) AS orders, sum(o.subtotal) AS net"  # noqa: S608
        f" FROM reporting.sales_orders o WHERE {where} GROUP BY o.order_date ORDER BY o.order_date"
    )


def _product_rows(where: str) -> str:
    """Products by name, as in the verified reports: a name sold in two tiers is one row."""

    return (
        "SELECT p.name, string_agg(DISTINCT p.sku, ' ' ORDER BY p.sku) AS skus,"  # noqa: S608
        " sum(l.quantity) AS units,"
        " count(DISTINCT o.id) AS orders, sum(l.line_total) AS net"
        " FROM reporting.sales_orders o JOIN reporting.sales_order_lines l ON l.order_id = o.id"
        f" JOIN reporting.sales_products p ON p.id = l.product_id WHERE {where}"
        " GROUP BY p.name"
    )


def _products_sql(where: str, sort: str, order: Order) -> str:
    earlier = where.replace("%(start)s", "%(before_start)s").replace("%(end)s", "%(before_end)s")
    direction = "ASC" if order == "asc" else "DESC"
    return (
        "SELECT c.name AS product, c.skus AS skus, c.units AS units,"  # noqa: S608
        " c.orders AS orders, c.net AS net, p.net AS before"
        f" FROM ({_product_rows(where)}) c"
        f" LEFT JOIN ({_product_rows(earlier)}) p ON p.name = c.name"
        f" ORDER BY {PRODUCT_SORTS[sort]} {direction} NULLS LAST, c.name"
        " LIMIT %(size)s::int OFFSET %(skip)s::int"
    )


def _product_count_sql(where: str) -> str:
    return (
        "SELECT count(DISTINCT p.name) AS products"  # noqa: S608
        " FROM reporting.sales_orders o JOIN reporting.sales_order_lines l ON l.order_id = o.id"
        f" JOIN reporting.sales_products p ON p.id = l.product_id WHERE {where}"
    )


class SalesDashboardService:
    def __init__(
        self,
        app_engine: Engine,
        executor: ReportExecutor | None,
        *,
        today: Callable[[], date] | None = None,
    ) -> None:
        self._app = app_engine
        self._executor = executor
        self.today: Callable[[], date] = today or date.today

    # -- access ------------------------------------------------------------------------------

    def _authorize(self, ctx: AccessContext, use: str) -> Access:
        """The caller's access and coverage now. A refusal is audited, then raised; a tenant
        without sales data is refused the same way, so neither says what exists."""

        with tenant_transaction(self._app, ctx.tenant_id, ctx.user_id) as conn:
            profile = store.load_profile(conn, REPORT_KEY)
            resource = profile.resource_id if profile is not None else None
            decision = authorize_dataset(conn, ctx.user_id, resource)
            record_audit_event(
                conn,
                request_id=ctx.request_id,
                tenant_id=ctx.tenant_id,
                user_id=ctx.user_id,
                event_type="dashboard.authorize",
                action="dataset.query",
                resource_id=resource,
                decision="allow" if decision.allowed else "deny",
                reason=decision.reason.value,
                details={"use": use},
            )
            if decision.allowed:
                require_pack(conn, RUN_KIND_PACK["report"])
            access = (
                self._read_access(conn, ctx, profile)
                if profile is not None and decision.allowed
                else None
            )
        if access is None:
            raise DashboardRestricted
        return access

    def _read_access(
        self, conn: Connection, ctx: AccessContext, profile: ReportProfile
    ) -> Access | None:
        info = store.dataset_info(conn, ctx.user_id)
        if info is None:
            return None
        uploads = []
        for upload in info["uploads"]:
            title = conn.execute(
                text("SELECT title FROM documents WHERE id = :d"), {"d": upload["document_id"]}
            ).scalar_one_or_none()
            uploads.append((str(title or "Uploaded file"), upload["start"], upload["end"]))
        return Access(
            profile=profile,
            dataset=str(info["dataset"]),
            fingerprint=str(info["fingerprint"]),
            first=info["covered_from"],
            last=cov.cutoff(info["reference_date"], self.today()),
            invoice_snapshot=info["invoice_snapshot"],
            uploads=tuple(uploads),
            epoch=int(conn.execute(text("SELECT policy_epoch FROM tenants")).scalar_one()),
        )

    def _department_sections(self, ctx: AccessContext) -> list[BoardSection]:
        with tenant_transaction(self._app, ctx.tenant_id, ctx.user_id) as conn:
            docs = readable(conn, ctx.user_id, ctx.subject.department)
            result = department_sections(docs)
            result.extend(account_sections(conn, ctx.user_id))
            record_audit_event(
                conn,
                request_id=ctx.request_id,
                tenant_id=ctx.tenant_id,
                user_id=ctx.user_id,
                event_type="dashboard.documents",
                action="resource.read",
                decision="allow" if result else "deny",
                reason="eligible" if result else "no_eligible_summaries",
                details={"sources": len(docs)},
            )
        try:
            result.extend(live_sections(self._app, self._executor, ctx.tenant_id, ctx.user_id))
        except QueryError as exc:
            raise DashboardUnavailable(exc.code) from exc
        return result

    def boards(self, ctx: AccessContext) -> BoardCatalog:
        """Each source must pass its own policy. Document access never unlocks sales."""
        sections = self._department_sections(ctx)
        financial: list[BoardSection] = []
        try:
            access = self._authorize(ctx, "views")
            if self._executor and access.profile.included_statuses == ("FULFILLED",):
                with self._executor.snapshot(
                    tenant_id=ctx.tenant_id, user_id=ctx.user_id
                ) as select:
                    financial = ledger_sections(
                        select, access.first, access.last, access.invoice_snapshot, access.dataset
                    )
            if self._authorize(ctx, "views.publish") != access:
                raise DashboardUnavailable("data_changed")
            sales = True
        except (DashboardRestricted, CapabilityDisabled):
            financial = []
            sales = False
        except QueryError as exc:
            raise DashboardUnavailable(exc.code) from exc
        if sections and self._department_sections(ctx) != sections:
            raise DashboardUnavailable("data_changed")
        return BoardCatalog(
            sales=sales, sections=financial + sections, fetched_at=datetime.now(UTC)
        )

    def _compute(
        self,
        ctx: AccessContext,
        filters: Filters,
        use: str,
        build: Callable[[View, Select], Any] | None = None,
    ) -> tuple[View, Any]:
        """Authorize, read one consistent snapshot, then authorize again. When the caller's
        access or data changed in between, the whole request is read once more."""

        if self._executor is None:
            raise DashboardUnavailable("reports_unavailable")
        access = self._authorize(ctx, use)
        for _attempt in range(2):
            try:
                with self._executor.snapshot(
                    tenant_id=ctx.tenant_id, user_id=ctx.user_id
                ) as select:
                    view = self._view(ctx, access, filters, select)
                    extra = build(view, select) if build is not None else None
            except QueryError as exc:
                raise DashboardUnavailable(exc.code) from exc
            after = self._authorize(ctx, f"{use}.publish")
            if after == access:
                return view, extra
            access = after
        raise DashboardUnavailable("data_changed")

    # -- reading -----------------------------------------------------------------------------

    def _view(self, ctx: AccessContext, access: Access, filters: Filters, select: Select) -> View:
        nothing = DashboardOptions(
            currencies=[], regions=[], regions_reason="No sales data", months=[]
        )
        view = View(access=access, fetched_at=datetime.now(UTC), options=nothing)
        if access.first is None or access.first > access.last:
            view.status, view.message = "no_data", "There is no complete sales period to show yet."
            return view

        def run(name: str, sql: str, values: dict[str, Any], rows: int) -> QueryResult:
            result = select(FixedQuery(sql, values, rows))
            shown = {k: str(v) if not isinstance(v, int | list) else v for k, v in values.items()}
            view.queries.append(
                DashboardQuery(
                    name=name,
                    sql=sql,
                    parameters=shown,
                    row_count=len(result.rows),
                    executed_at=result.executed_at,
                )
            )
            return result

        self._choose_period(view, filters)
        statuses = list(access.profile.included_statuses)
        everything = {"statuses": statuses, "start": access.first, "end": access.last}
        currencies = [r[0] for r in run("Currencies", _CURRENCIES, everything, 50).rows]
        view.options.currencies = currencies
        view.currency = filters.currency or (
            access.profile.currency
            if access.profile.currency in currencies or not currencies
            else currencies[0]
        )
        if filters.currency is not None and filters.currency not in currencies:
            raise InvalidFilter("There are no sales in that currency in the data you can access.")
        if view.window is None:
            return view

        values: dict[str, Any] = {
            "statuses": statuses,
            "currency": view.currency,
            "start": view.window.start,
            "end": view.window.end,
        }
        earlier = (
            {**values, "start": view.previous.start, "end": view.previous.end}
            if view.previous is not None
            else None
        )
        view.regions = _pairs(run("Net sales by region", _REGIONS, values, 100))
        if earlier is not None:
            name = "Net sales by region, comparison"
            view.regions_before = _pairs(run(name, _REGIONS, earlier, 100))
        self._choose_region(view, filters.region, run)
        if view.status == "region_unavailable":
            return view
        if view.previous is None:
            earlier = None

        where = _ELIGIBLE + (_IN_REGION if view.region else "")
        place = {"placeholder": placeholder_customer(ctx.tenant_id)}
        picked = {"region": view.region} if view.region else {}
        view.now = _totals(run("Totals", _totals_sql(where), {**values, **place, **picked}, 1))
        view.days = _by_day(run("Net sales by day", _days_sql(where), {**values, **picked}, 366))
        view.lines = _lines(run("Order lines", lines_sql(where), {**values, **picked}, 1))
        if earlier is not None:
            old = {**earlier, **picked}
            view.before = _totals(
                run("Totals, comparison", _totals_sql(where), {**old, **place}, 1)
            )
            view.days_before = _by_day(
                run("Net sales by day, comparison", _days_sql(where), old, 366)
            )
            view.lines_before = _lines(run("Order lines, comparison", lines_sql(where), old, 1))
        if view.now.orders == 0:
            view.status = "empty"
            view.message = (
                f"No fulfilled orders were recorded in {view.window.label}. This period is "
                "covered by the data, so net sales are zero, not missing."
            )
        self._check(view)
        if self._has_products(view):
            count = run("Products sold", _product_count_sql(where), {**values, **picked}, 1)
            view.product_count = int(count.rows[0][0])
            view.products = self._products(view, select, "net_sales", "desc", TOP_ROWS, 0, run=run)
        return view

    @staticmethod
    def _choose_period(view: View, filters: Filters) -> None:
        access = view.access
        assert access.first is not None  # noqa: S101 - checked by the caller
        months = ds.covered_months(access.first, access.last)
        view.options.months = [_period(m) for m in months]
        if filters.start is None or filters.end is None:
            view.window, partial = ds.default_window(access.first, access.last)
            if partial:
                view.asked = ds.month_of(access.last)
        else:
            asked = Window(filters.start, filters.end)
            start, end = max(asked.start, access.first), min(asked.end, access.last)
            if start > end:
                view.status = "period_unavailable"
                view.message = (
                    f"{asked.label} is not covered by the data you can access. That does not "
                    "mean there were no sales."
                )
                return
            view.window = Window(start, end)
            if view.window != asked:
                view.asked = asked
        previous = ds.comparison_window(view.window)
        if previous.start < access.first:
            view.previous_reason = (
                f"{previous.label} is before the first covered day, so there is no comparison."
            )
        else:
            view.previous = previous

    @staticmethod
    def _choose_region(view: View, region: str | None, run: Callable[..., QueryResult]) -> None:
        """Regions offered are those the period's own orders carry (or the comparison's)."""

        assert view.window is not None  # noqa: S101 - set by _choose_period
        real = [r for r in view.regions if r]
        listed = [*real, *[r for r in view.regions_before if r and r not in view.regions]]
        if real:
            view.options.regions = [
                DashboardRegion(value=r, label=show_value("region", r)) for r in sorted(listed)
            ]
            view.options.regions_reason = None
        elif view.regions:
            view.options.regions_reason = (
                f"The orders of {view.window.label} do not record a region."
            )
        else:
            view.options.regions_reason = f"No orders in {view.window.label}"
        if region is None:
            return
        known = region in listed
        if not known:
            access = view.access
            everything = {
                "statuses": list(access.profile.included_statuses),
                "currency": view.currency,
                "start": access.first,
                "end": access.last,
            }
            known = region in _pairs(run("Regions in the data", _REGIONS, everything, 100))
        if not known:
            raise InvalidFilter("That region is not in the data you can access.")
        view.region = region
        name = show_value("region", region)
        missing = view.regions.get("", (0, Decimal(0)))[0]
        if missing:
            # One order without a region is enough: it may belong to the chosen one, so a
            # figure for that region would be too low without saying so.
            view.status = "region_unavailable"
            every = sum(count for count, _net in view.regions.values())
            orders = "The orders" if missing == every else f"{missing:,} of {every:,} orders"
            view.message = (
                f"{orders} of {view.window.label} do not record a region, so they cannot be "
                f"limited to {name}. Show all regions to see this period."
            )
        elif view.previous is not None and "" in view.regions_before:
            view.previous_reason = (
                f"Some orders of {view.previous.label} do not record a region, so {name} cannot "
                "be compared."
            )
            view.previous, view.regions_before = None, {}

    @staticmethod
    def _has_products(view: View) -> bool:
        return view.now.orders > 0 and view.lines is not None and view.lines.complete

    def _products(
        self,
        view: View,
        select: Select,
        sort: str,
        order: Order,
        size: int,
        skip: int,
        run: Callable[..., QueryResult] | None = None,
    ) -> list[DashboardProduct]:
        assert view.window is not None  # noqa: S101 - products exist only for a period
        compared = (
            view.previous is not None
            and view.lines_before is not None
            and view.lines_before.complete
        )
        # Without a valid comparison the earlier side is an empty period, never a wrong one.
        before = view.previous if compared else None
        values: dict[str, Any] = {
            "statuses": list(view.access.profile.included_statuses),
            "currency": view.currency,
            "start": view.window.start,
            "end": view.window.end,
            "before_start": before.start if before else date(1900, 1, 1),
            "before_end": before.end if before else date(1900, 1, 1),
            "size": size,
            "skip": skip,
        }
        if view.region:
            values["region"] = view.region
        where = _ELIGIBLE + (_IN_REGION if view.region else "")
        sql = _products_sql(where, sort, order)
        rows = max(size, 1)
        result = (
            run("Products", sql, values, rows)
            if run is not None
            else select(FixedQuery(sql, values, rows))
        )
        reason = None if compared else self._no_line_comparison(view)
        return [
            DashboardProduct(
                product=str(r["product"]),
                skus=str(r["skus"]).split(" "),
                units=int(r["units"]),
                orders=int(r["orders"]),
                net_sales=_money(Decimal(r["net"])),
                change=change(
                    Decimal(r["net"]),
                    Decimal(r["before"]) if r["before"] is not None else Decimal("0.00"),
                    reason=reason,
                ),
            )
            for r in result.row_dicts()
        ]

    @staticmethod
    def _no_line_comparison(view: View) -> str:
        if view.previous is None:
            return NO_PREVIOUS
        return f"The order lines of {view.previous.label} are incomplete"

    @staticmethod
    def _check(view: View) -> None:
        """The parts must add up to the totals of the same snapshot, or nothing is shown."""

        def add(name: str, parts: Decimal, whole: Decimal, orders: int, total: int) -> None:
            passed = parts == whole and orders == total
            view.checks.append(
                DashboardCheck(
                    name=name,
                    passed=passed,
                    detail=f"{_amount(view.currency, parts)} in {orders:,} orders against "
                    f"{_amount(view.currency, whole)} in {total:,} orders",
                )
            )
            if not passed:
                raise QueryError("totals_do_not_reconcile")

        sides = [("", view.now, view.days, view.regions)]
        if view.before is not None:
            sides.append((" (comparison)", view.before, view.days_before, view.regions_before))
        for suffix, totals, days, regions in sides:
            add(
                f"Days add up to net sales{suffix}",
                sum((n for _c, n in days.values()), Decimal("0.00")),
                totals.net,
                sum(c for c, _n in days.values()),
                totals.orders,
            )
            picked = [v for k, v in regions.items() if view.region in (None, k)]
            add(
                f"Regions add up to net sales{suffix}",
                sum((n for _c, n in picked), Decimal("0.00")),
                totals.net,
                sum(c for c, _n in picked),
                totals.orders,
            )
        if view.lines is not None and view.now.orders:
            complete = view.lines.complete and view.lines.net == view.now.net
            view.checks.append(
                DashboardCheck(
                    name="Order lines add up to net sales",
                    passed=complete,
                    detail=f"{view.lines.missing:,} of {view.lines.orders:,} orders have no "
                    f"lines; {view.lines.mismatched:,} differ from their order's net amount",
                )
            )

    # -- responses ---------------------------------------------------------------------------

    def overview(self, ctx: AccessContext, filters: Filters) -> SalesDashboard:
        view, _ = self._compute(ctx, filters, "overview")
        return render(view, ctx.tenant_name)

    def details(
        self,
        ctx: AccessContext,
        filters: Filters,
        *,
        kind: Kind,
        sort: str,
        order: Order,
        page: int,
        size: int,
    ) -> DashboardDetails:
        if sort not in (PRODUCT_SORTS if kind == "products" else DAY_SORTS):
            raise InvalidFilter("That column cannot be sorted.")

        def build(view: View, select: Select) -> tuple[list[DashboardProduct], int]:
            if kind != "products" or not self._has_products(view):
                return [], 0
            rows = self._products(view, select, sort, order, size, (page - 1) * size)
            return rows, view.product_count

        view, (products, total) = self._compute(ctx, filters, f"details.{kind}", build)
        if view.window is None or view.status == "region_unavailable":
            raise InvalidFilter(view.message or "That period is not available.")
        if kind == "products" and not self._has_products(view) and view.now.orders:
            raise InvalidFilter(_no_products(view))
        days: list[DashboardDay] = []
        if kind == "days":
            every = _sorted_days(view, sort, order)
            total = len(every)
            days = every[(page - 1) * size : page * size]
        return DashboardDetails(
            scope=_scope(view),
            kind=kind,
            sort=sort,
            order=order,
            page=page,
            page_size=size,
            total=total,
            products=products,
            days=days,
        )

    def evidence(self, ctx: AccessContext, filters: Filters) -> DashboardEvidence:
        view, _ = self._compute(ctx, filters, "evidence")
        if view.window is None or view.status == "region_unavailable":
            raise InvalidFilter(view.message or "That period is not available.")
        shown = render(view, ctx.tenant_name)
        assert shown.coverage is not None and shown.source is not None  # noqa: S101
        return DashboardEvidence(
            scope=_scope(view),
            coverage=shown.coverage,
            source=shown.source,
            fetched_at=view.fetched_at,
            dataset_fingerprint=f"{view.access.dataset}:{view.access.fingerprint}",
            policy_epoch=view.access.epoch,
            definitions=definitions(view),
            figures=shown.metrics,
            insight=shown.insight,
            checks=view.checks,
            queries=view.queries,
        )

    def export(
        self, ctx: AccessContext, filters: Filters, *, partial: bool = False
    ) -> tuple[str, bytes]:
        def build(view: View, select: Select) -> list[DashboardProduct]:
            if not self._has_products(view):
                return []
            return self._products(view, select, "net_sales", "desc", EXPORT_ROWS, 0)

        view, products = self._compute(ctx, filters, "export", build)
        if view.window is None or view.status == "region_unavailable":
            raise InvalidFilter(view.message or "That period is not available.")
        region = f"-{view.region.lower()}" if view.region else ""
        safe = "".join(c if c.isascii() and (c.isalnum() or c in "-_") else "-" for c in region)
        name = f"sales-overview-{view.window.start}-to-{view.window.end}{safe}.csv"
        return name, to_csv(view, render(view, ctx.tenant_name), products, partial=partial)


# -- reading rows ----------------------------------------------------------------------------


def _pairs(result: QueryResult) -> dict[str, tuple[int, Decimal]]:
    """Orders and net sales per region; orders without one are together under ""."""

    found: dict[str, tuple[int, Decimal]] = {}
    for region, orders, net in result.rows:
        key = "" if region in (None, "", UNSPECIFIED) else str(region)
        count, total = found.get(key, (0, Decimal("0.00")))
        found[key] = (count + int(orders), total + Decimal(net))
    return found


def _by_day(result: QueryResult) -> dict[date, tuple[int, Decimal]]:
    return {date.fromisoformat(d): (int(c), Decimal(n)) for d, c, n in result.rows}


def _totals(result: QueryResult) -> Totals:
    row = result.row_dicts()[0]
    return Totals(
        orders=int(row["orders"]),
        net=Decimal(row["net"]),
        tax=Decimal(row["tax"]),
        customers=int(row["customers"]),
        unnamed=int(row["unnamed"]),
    )


def _lines(result: QueryResult) -> Lines:
    row = result.row_dicts()[0]
    return Lines(
        orders=int(row["orders"]),
        missing=int(row["missing"]),
        mismatched=int(row["mismatched"]),
        net=Decimal(row["net"]),
    )


# -- presenting ------------------------------------------------------------------------------


def _scope(view: View) -> DashboardScope:
    assert view.window is not None  # noqa: S101 - callers have a period
    return DashboardScope(
        period=_period(view.window),
        partial=view.asked is not None,
        asked=_period(view.asked) if view.asked is not None else None,
        comparison=_period(view.previous) if view.previous is not None else None,
        comparison_reason=view.previous_reason,
        currency=view.currency,
        region=DashboardRegion(value=view.region, label=show_value("region", view.region))
        if view.region
        else None,
        statuses=[show_value("order_status", s) for s in view.access.profile.included_statuses],
    )


def _day(value: date) -> str:
    return Window(value, value).label


def _source(view: View) -> DashboardSource:
    used = [
        title
        for title, start, end in view.access.uploads
        if view.window is not None
        and any(
            start <= w.end and w.start <= end for w in (view.window, view.previous) if w is not None
        )
    ]
    return DashboardSource(
        name=f"Company sales dataset \N{MIDDLE DOT} {view.access.dataset}",
        basis="Fulfilled orders by order date, net of tax (order subtotal)",
        uploads=used,
    )


def _no_products(view: View) -> str:
    lines, window = view.lines, view.window
    assert lines is not None and window is not None  # noqa: S101 - callers have both
    if lines.missing == lines.orders:
        return f"The orders of {window.label} were recorded without product lines."
    if lines.missing:
        return (
            f"{lines.missing:,} of {lines.orders:,} orders in {window.label} have no product "
            "lines, so product totals would be incomplete."
        )
    return f"The product lines of {window.label} do not add up to the order amounts."


def metrics(view: View) -> list[DashboardMetric]:
    now, before = view.now, view.before

    def against(current: Decimal | None, old: Decimal | None, money: bool) -> DashboardChange:
        if before is None:
            return change(None, None, money=money, reason=view.previous_reason or NO_PREVIOUS)
        return change(current, old, money=money)

    average = ds.average(now.net, now.orders)
    average_before = ds.average(before.net, before.orders) if before is not None else None
    found = [
        DashboardMetric(
            key="net_sales",
            label="Net sales",
            kind="money",
            value=_money(now.net),
            note=None,
            change=against(now.net, before.net if before else None, True),
        ),
        DashboardMetric(
            key="orders",
            label="Fulfilled orders",
            kind="count",
            value=str(now.orders),
            note=None,
            change=against(Decimal(now.orders), Decimal(before.orders) if before else None, False),
        ),
        DashboardMetric(
            key="average_order",
            label="Avg. order value",
            kind="money",
            value=_money(average) if average is not None else None,
            note=None if average is not None else "Not defined without orders",
            change=against(average, average_before, True),
        ),
    ]
    if now.orders and now.customers == 0:
        found.append(
            DashboardMetric(
                key="tax",
                label="Tax",
                kind="money",
                value=_money(now.tax),
                note="These orders do not name their customers",
                change=against(now.tax, before.tax if before else None, True),
            )
        )
        return found
    named = now.orders - now.unnamed
    reason = None
    if now.unnamed or (before is not None and before.unnamed):
        reason = "Customers are not recorded on every order of both periods"
    customers = against(
        Decimal(now.customers), Decimal(before.customers) if before else None, False
    )
    if reason is not None and before is not None:
        customers = change(None, None, reason=reason)
    found.append(
        DashboardMetric(
            key="known_customers" if now.unnamed else "active_customers",
            label="Known customers" if now.unnamed else "Active customers",
            kind="count",
            value=str(now.customers),
            note=f"Named on {named:,} of {now.orders:,} orders" if now.unnamed else None,
            change=customers,
        )
    )
    return found


def _sum(days: dict[date, tuple[int, Decimal]], window: Window) -> tuple[int, Decimal]:
    inside = [v for day, v in days.items() if window.start <= day <= window.end]
    return sum(c for c, _ in inside), sum((n for _, n in inside), Decimal("0.00"))


def series(view: View) -> DashboardSeries:
    assert view.window is not None  # noqa: S101 - callers have a period
    grain = ds.series_grain(view.window)
    now = ds.steps(view.window, grain)
    before = ds.steps(view.previous, grain) if view.previous is not None else []
    points = []
    for index in range(max(len(now), len(before))):
        step = now[index] if index < len(now) else None
        old = before[index] if index < len(before) else None
        orders, value = _sum(view.days, step) if step else (None, None)
        previous = _sum(view.days_before, old)[1] if old else None
        points.append(
            DashboardPoint(
                label=ds.short_label(step) if step else "",
                start=step.start if step else None,
                end=step.end if step else None,
                value=_money(value) if value is not None else None,
                orders=orders,
                previous_start=old.start if old else None,
                previous_end=old.end if old else None,
                previous=_money(previous) if previous is not None else None,
            )
        )
    title = "Daily net sales" if grain == "day" else "Net sales in 7-day steps"
    return DashboardSeries(grain="day" if grain == "day" else "week", title=title, points=points)


def breakdown(view: View) -> DashboardBreakdown:
    """Sales by region, or by calendar week or month when the orders carry no region. With a
    region chosen the other regions stay listed, as the way to change it."""

    assert view.window is not None  # noqa: S101 - callers have a period
    real = {k: v for k, v in view.regions.items() if k}
    whole = sum((n for _c, n in view.regions.values()), Decimal("0.00"))

    def part(key: str, label: str, pair: tuple[int, Decimal], pick: str | None) -> DashboardPart:
        share = ds.percent(pair[1], whole)
        return DashboardPart(
            key=key,
            label=label,
            value=_money(pair[1]),
            orders=pair[0],
            share=format(share, "f") if share is not None else None,
            filter=pick,
        )

    if real:
        ranked = sorted(real.items(), key=lambda kv: (-kv[1][1], kv[0]))
        items = [part(k, show_value("region", k), v, k) for k, v in ranked]
        note = None
        if "" in view.regions:
            count = view.regions[""][0]
            items.append(part("", "Region not recorded", view.regions[""], None))
            note = f"{count:,} orders do not record a region. They are included in the totals."
        if view.region:
            note = (
                f"Everything else on this page shows {show_value('region', view.region)} only. "
                "The other regions stay here for comparison."
            )
        return DashboardBreakdown(kind="region", title="Sales by region", items=items, note=note)
    grain, parts = ds.calendar_parts(view.window)
    items = [part(w.start.isoformat(), ds.short_label(w), _sum(view.days, w), None) for w in parts]
    return DashboardBreakdown(
        kind="month" if grain == "month" else "week",
        title=f"Net sales by {grain}",
        items=items,
        note=view.options.regions_reason if view.regions else None,
    )


def _sorted_days(view: View, sort: str, order: Order) -> list[DashboardDay]:
    keys: dict[str, Callable[[tuple[date, tuple[int, Decimal]]], Any]] = {
        "net_sales": lambda kv: kv[1][1],
        "orders": lambda kv: kv[1][0],
        "day": lambda kv: kv[0],
        "average": lambda kv: ds.average(kv[1][1], kv[1][0]) or Decimal(0),
    }
    ranked = sorted(sorted(view.days.items()), key=keys[sort], reverse=order == "desc")
    return [
        DashboardDay(
            day=day,
            label=_day(day),
            orders=orders,
            net_sales=_money(net),
            average=_money(value) if (value := ds.average(net, orders)) is not None else None,
        )
        for day, (orders, net) in ranked
    ]


def table(view: View) -> DashboardTable:
    if view.products:
        return DashboardTable(
            kind="products",
            title="Top products",
            reason=None,
            products=view.products,
            days=[],
            total=view.product_count,
        )
    days = _sorted_days(view, "net_sales", "desc")
    return DashboardTable(
        kind="days",
        title="Top sales days",
        reason=_no_products(view) if view.now.orders else None,
        products=[],
        days=days[:TOP_ROWS],
        total=len(days),
    )


def insight(view: View) -> DashboardInsight | None:
    """One finding worked out from the checked figures: a comparison of sizes, never a
    cause. Each names the numbers it rests on."""

    if view.window is None or view.now.orders == 0 or view.now.net <= 0:
        return None
    now, before, cur = view.now, view.before, view.currency
    period = view.window.label

    def made(
        headline: str, body: str, rows: Sequence[tuple[str, str]], method: str, ask: str
    ) -> DashboardInsight:
        return DashboardInsight(
            label="Data insight",
            headline=headline,
            text=body,
            figures=[DashboardFigure(label=a, value=b) for a, b in rows],
            method=method,
            question=ask,
        )

    everywhere = "" not in view.regions and "" not in view.regions_before
    if view.region is None and everywhere and before is not None and len(view.regions) > 1:
        assert view.previous is not None  # noqa: S101 - set with before
        total = now.net - before.net
        zero = (0, Decimal("0.00"))
        moves = {
            r: view.regions.get(r, zero)[1] - view.regions_before.get(r, zero)[1]
            for r in {*view.regions, *view.regions_before}
        }
        if total != 0:
            up = total > 0
            lead = sorted(moves, key=lambda r: (-moves[r] if up else moves[r], r))[0]
            name, move = show_value("region", lead), moves[lead]
            word = "increase" if up else "decrease"
            return made(
                f"{name} had the largest {word}",
                f"{name} net sales {'rose' if up else 'fell'} by {_amount(cur, abs(move))} against "
                f"{view.previous.label}. Net sales across all regions "
                f"{'rose' if up else 'fell'} by {_amount(cur, abs(total))}.",
                [
                    (f"{name}, {period}", _amount(cur, view.regions.get(lead, zero)[1])),
                    (
                        f"{name}, {view.previous.label}",
                        _amount(cur, view.regions_before.get(lead, zero)[1]),
                    ),
                    (f"All regions, {period}", _amount(cur, now.net)),
                    (f"All regions, {view.previous.label}", _amount(cur, before.net)),
                ],
                f"The change of every region between the two periods, ranked; the largest {word} "
                "is shown. This compares sizes and does not explain the cause.",
                f"Compare net sales by region in {period} and {view.previous.label}",
            )
    if view.products:
        top = view.products[0]
        net = Decimal(top.net_sales)
        share = ds.percent(net, now.net)
        where = f" in {show_value('region', view.region)}" if view.region else ""
        name = top.product
        return made(
            f"{top.product} was the top product",
            f"{name} made up {share}% of net sales{where} in {period}: {_amount(cur, net)} of "
            f"{_amount(cur, now.net)}.",
            [(f"{name} net sales", _amount(cur, net)), ("Net sales", _amount(cur, now.net))],
            "The highest product net sales divided by the net sales of the same orders.",
            f"What are the top 5 products by net sales{where} in {period}?",
        )
    day, (orders, net) = max(view.days.items(), key=lambda kv: (kv[1][1], kv[0]))
    share = ds.percent(net, now.net)
    return made(
        f"{_day(day)} was the highest sales day",
        f"It made up {share}% of net sales in {period}: {_amount(cur, net)} of "
        f"{_amount(cur, now.net)}, from {orders:,} {'order' if orders == 1 else 'orders'}.",
        [(f"Net sales on {_day(day)}", _amount(cur, net)), ("Net sales", _amount(cur, now.net))],
        "The highest daily net sales divided by the net sales of the period.",
        f"Which days had the highest net sales in {period}?",
    )


def definitions(view: View) -> list[str]:
    return [
        "Net sales: the sum of order subtotals before tax. Each order is counted once.",
        "Orders included: status "
        + ", ".join(show_value("order_status", s) for s in view.access.profile.included_statuses)
        + ", by order date.",
        "Average order value: net sales divided by the number of orders, rounded to cents.",
        "Active customers: different customers on those orders. Orders from uploaded files "
        "without customer names are never counted as a customer.",
        "Product net sales: order line totals before tax, shown only when every order's lines "
        "add up to its subtotal.",
        f"Currency: {view.currency} only. Amounts in other currencies are not converted or added.",
    ]


def render(view: View, tenant: str) -> SalesDashboard:
    access, blank = view.access, view.window is None or view.status == "region_unavailable"
    notices = []
    if view.window is not None and view.asked is not None:
        notices.append(
            f"Partial period: {view.window.label}. The data does not cover all of "
            f"{view.asked.label}."
        )
    if view.region and "" in view.regions:
        count = view.regions[""][0]
        notices.append(
            f"{count:,} orders in this period do not record a region and are not in this view."
        )
    return SalesDashboard(
        status=view.status,
        message=view.message,
        tenant=tenant,
        fetched_at=view.fetched_at,
        coverage=DashboardCoverage(
            first=access.first,
            last=access.last,
            message=f"Sales data from {_day(access.first)} to {_day(access.last)}",
        )
        if access.first is not None
        else None,
        source=_source(view) if access.first is not None else None,
        options=view.options,
        scope=_scope(view) if view.window is not None else None,
        notices=notices,
        metrics=[] if blank else metrics(view),
        series=None if blank else series(view),
        breakdown=None if blank else breakdown(view),
        table=None if blank else table(view),
        insight=None if blank else insight(view),
    )


# -- export ----------------------------------------------------------------------------------


def csv_text(value: str) -> str:
    """Text that a spreadsheet would run as a formula is stored as plain text."""

    return f"'{value}" if value[:1] in ("=", "+", "-", "@", "\t", "\r", "\n") else value


def to_csv(
    view: View,
    shown: SalesDashboard,
    products: Sequence[DashboardProduct],
    *,
    partial: bool = False,
) -> bytes:
    """The figures on the page with their filters and source: totals per day, region or
    product only, never single orders or customers."""

    scope = _scope(view)
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\r\n")

    def row(*cells: str | int | Decimal | None) -> None:
        # Figures are our own exact decimals; only text can carry a formula.
        writer.writerow(
            ["" if c is None else csv_text(c) if isinstance(c, str) else c for c in cells]
        )

    def number(value: str | None) -> Decimal | None:
        return Decimal(value) if value is not None else None

    row("Sales overview", shown.tenant)
    row("Period", scope.period.start.isoformat(), scope.period.end.isoformat())
    row("Partial period", "yes" if scope.partial or partial else "no")
    if scope.comparison:
        row("Comparison", scope.comparison.start.isoformat(), scope.comparison.end.isoformat())
    else:
        row("Comparison", scope.comparison_reason or "none")
    row("Region", scope.region.label if scope.region else "All regions")
    row("Currency", scope.currency)
    row("Order statuses", ", ".join(scope.statuses))
    if shown.source:
        row("Source", shown.source.name)
        row("Basis", shown.source.basis)
        for title in shown.source.uploads:
            row("Uploaded file", title)
    if shown.coverage:
        row("Coverage", shown.coverage.first.isoformat(), shown.coverage.last.isoformat())
    row("Read at", shown.fetched_at.isoformat(timespec="seconds"))
    row("Dataset fingerprint", view.access.fingerprint)
    writer.writerow([])
    row("Figure", "Value", "Comparison", "Change %", "Note")
    for m in shown.metrics:
        note = "; ".join(n for n in (m.note, m.change.reason) if n)
        row(m.label, number(m.value), number(m.change.previous), number(m.change.percent), note)
    if shown.series:
        writer.writerow([])
        row(shown.series.title)
        row("From", "To", "Orders", "Net sales", "Comparison from", "Comparison to", "Comparison")
        for p in shown.series.points:
            row(
                p.start.isoformat() if p.start else None,
                p.end.isoformat() if p.end else None,
                p.orders,
                number(p.value),
                p.previous_start.isoformat() if p.previous_start else None,
                p.previous_end.isoformat() if p.previous_end else None,
                number(p.previous),
            )
    if shown.breakdown:
        writer.writerow([])
        row(shown.breakdown.title)
        row("Name", "Orders", "Net sales", "Share %")
        for item in shown.breakdown.items:
            if view.region and item.filter != view.region:
                continue  # the file holds the filtered view only
            row(item.label, item.orders, number(item.value), number(item.share))
    if products:
        writer.writerow([])
        row("Products")
        row("Product", "SKUs", "Units", "Orders", "Net sales", "Change %")
        for product in products:
            row(
                product.product,
                " ".join(product.skus),
                product.units,
                product.orders,
                number(product.net_sales),
                number(product.change.percent),
            )
    elif shown.table and shown.table.reason:
        writer.writerow([])
        row("Products", shown.table.reason)
    return ("\N{BYTE ORDER MARK}" + out.getvalue()).encode()
