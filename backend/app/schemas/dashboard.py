"""Sales dashboard responses (docs/contracts/dashboard.md). Amounts are exact decimal
strings; the browser formats them and never adds them up."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Literal

from pydantic import Field

from app.schemas.auth import StrictModel


class DashboardPeriod(StrictModel):
    start: date
    end: date
    label: str


class DashboardRegion(StrictModel):
    value: str
    label: str


class DashboardScope(StrictModel):
    period: DashboardPeriod
    partial: bool = Field(description="Only the covered part of the asked days is reported.")
    asked: DashboardPeriod | None = Field(description="The asked days, when partial.")
    comparison: DashboardPeriod | None
    comparison_reason: str | None = Field(description="Why there is no comparison period.")
    currency: str
    region: DashboardRegion | None
    statuses: list[str]


class DashboardCoverage(StrictModel):
    first: date
    last: date
    message: str


class DashboardSource(StrictModel):
    name: str
    basis: str
    uploads: list[str] = Field(description="Uploaded files the caller may read in this period.")


class DashboardOptions(StrictModel):
    currencies: list[str]
    regions: list[DashboardRegion]
    regions_reason: str | None = Field(description="Why there is no region filter.")
    months: list[DashboardPeriod] = Field(description="Fully covered months, latest first.")


class DashboardChange(StrictModel):
    percent: str | None = Field(description="Change in percent, one decimal, signed.")
    previous: str | None
    difference: str | None
    reason: str | None = Field(description="Why no percentage is shown.")


class DashboardMetric(StrictModel):
    key: Literal[
        "net_sales", "orders", "average_order", "active_customers", "known_customers", "tax"
    ]
    label: str
    kind: Literal["money", "count"]
    value: str | None = Field(description="Null when the figure is not defined (no orders).")
    note: str | None
    change: DashboardChange


class DashboardPoint(StrictModel):
    label: str
    start: date | None
    end: date | None
    value: str | None = Field(description="Null: the period has no such day. 0.00: no sales.")
    orders: int | None
    previous_start: date | None
    previous_end: date | None
    previous: str | None


class DashboardSeries(StrictModel):
    grain: Literal["day", "week"]
    title: str
    points: list[DashboardPoint]


class DashboardPart(StrictModel):
    key: str
    label: str
    value: str
    orders: int
    share: str | None
    filter: str | None = Field(description="The region value that selects this row, if any.")


class DashboardBreakdown(StrictModel):
    kind: Literal["region", "week", "month"]
    title: str
    items: list[DashboardPart]
    note: str | None


class DashboardProduct(StrictModel):
    product: str
    skus: list[str] = Field(description="Every SKU sold under this name in the view.")
    units: int
    orders: int
    net_sales: str
    change: DashboardChange


class DashboardDay(StrictModel):
    day: date
    label: str
    orders: int
    net_sales: str
    average: str | None


class DashboardTable(StrictModel):
    kind: Literal["products", "days"]
    title: str
    reason: str | None = Field(description="Why products are not shown.")
    products: list[DashboardProduct]
    days: list[DashboardDay]
    total: int


class DashboardFigure(StrictModel):
    label: str
    value: str


class DashboardInsight(StrictModel):
    label: Literal["Data insight"]
    headline: str
    text: str
    figures: list[DashboardFigure]
    method: str
    question: str = Field(description="An editable question for Investigate with AI.")


DashboardStatus = Literal["ready", "empty", "period_unavailable", "region_unavailable", "no_data"]


class SalesDashboard(StrictModel):
    status: DashboardStatus
    message: str | None
    tenant: str
    fetched_at: datetime
    coverage: DashboardCoverage | None
    source: DashboardSource | None
    options: DashboardOptions
    scope: DashboardScope | None
    notices: list[str]
    metrics: list[DashboardMetric]
    series: DashboardSeries | None
    breakdown: DashboardBreakdown | None
    table: DashboardTable | None
    insight: DashboardInsight | None


class DashboardDetails(StrictModel):
    scope: DashboardScope
    kind: Literal["products", "days"]
    sort: str
    order: Literal["asc", "desc"]
    page: int
    page_size: int
    total: int
    products: list[DashboardProduct]
    days: list[DashboardDay]


class DashboardCheck(StrictModel):
    name: str
    passed: bool
    detail: str


class DashboardQuery(StrictModel):
    name: str
    sql: str
    parameters: dict[str, Any]
    row_count: int
    executed_at: datetime


class DashboardEvidence(StrictModel):
    scope: DashboardScope
    coverage: DashboardCoverage
    source: DashboardSource
    fetched_at: datetime
    dataset_fingerprint: str
    policy_epoch: int
    definitions: list[str]
    figures: list[DashboardMetric]
    insight: DashboardInsight | None
    checks: list[DashboardCheck]
    queries: list[DashboardQuery]


class DashboardContext(StrictModel):
    """The dashboard view a chat question is limited to. Filters only: every figure is
    read again by the server under the caller's current permissions."""

    start: date
    end: date
    region: str | None = Field(default=None, min_length=1, max_length=80)
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    compare: bool = Field(
        default=True, description="Keep the dashboard's comparison period in the scope."
    )
