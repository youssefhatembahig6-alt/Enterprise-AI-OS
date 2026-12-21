"""Read-only role dashboards. Tables and charts share the same checked rows."""

from datetime import datetime
from typing import Literal

from pydantic import Field

from app.schemas.auth import StrictModel

BoardName = Literal[
    "executive",
    "sales",
    "finance",
    "hr",
    "operations",
    "engineering",
    "legal",
    "support",
    "administration",
]


class BoardSection(StrictModel):
    board: BoardName
    title: str
    period: str
    note: str
    metrics: dict[str, str]
    columns: list[str]
    rows: list[list[str]]
    sources: list[str]
    currency: str | None = None
    published_at: datetime | None = None
    shared_live: bool = False
    # Numeric columns that can be plotted. The first column always labels the row.
    chart: list[int] = Field(default_factory=list)


class BoardCatalog(StrictModel):
    sales: bool
    sections: list[BoardSection]
    fetched_at: datetime
