"""Read a single template from the caller's own Sheets grant. No local content cache."""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator
from sqlalchemy import text

from app.google.service import GoogleError
from app.google.workspace import Workspace
from app.reporting import store
from app.reporting.access import authorize_dataset
from app.tenancy.config import load_settings


class SheetRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    spreadsheet_id: str = Field(pattern=r"^[A-Za-z0-9_-]{10,150}$")
    tab: Literal["Targets", "Budgets"]
    year: int = Field(ge=2000, le=2100)
    quarter: int = Field(ge=1, le=4)


class Entry(BaseModel):
    record_id: str = Field(min_length=1, max_length=100)
    period_start: date
    period_end: date
    group: str = Field(min_length=1, max_length=100)
    amount: Decimal = Field(ge=0, max_digits=16, decimal_places=2)
    currency: str = Field(pattern="^[A-Z]{3}$")
    basis: Literal["unverified", "fulfilled_net", "allocated"]

    @field_validator("period_start", "period_end", mode="before")
    @classmethod
    def sheet_date(cls, value: Any) -> date:
        # Sheets returns a serial day for cells automatically formatted as dates.
        if type(value) is int and 1 <= value <= 100000:
            return date(1899, 12, 30) + timedelta(days=value)
        if isinstance(value, str) and len(value) == 10:
            return date.fromisoformat(value)
        raise ValueError("Use an ISO date or a Sheets date cell.")


def entries(rows: Any, req: SheetRequest) -> list[Entry]:
    keys = list(Entry.model_fields)
    if not isinstance(rows, list) or not rows or rows[0] != keys:
        raise GoogleError(422, "header", "Expected columns: " + ", ".join(keys))
    seen = set()
    result = []
    for i, row in enumerate(rows[1:], 2):
        try:
            if (
                not isinstance(row, list)
                or len(row) != len(keys)
                or any(isinstance(v, bool) for v in row)
            ):
                raise ValueError
            item = Entry.model_validate(dict(zip(keys, row, strict=True)))
            if (
                item.record_id in seen
                or item.period_end < item.period_start
                or ((req.tab == "Budgets") != (item.basis == "allocated"))
            ):
                raise ValueError
            seen.add(item.record_id)
            result.append(item)
        except (ValueError, ValidationError) as e:
            raise GoogleError(422, "invalid_row", f"Invalid or duplicate record at row {i}.") from e
    return result


def analyze(ws: Workspace, req: SheetRequest) -> dict[str, Any]:
    allowed = ws.google.settings.google_sheet_ids
    if allowed and req.spreadsheet_id not in {s.strip() for s in allowed.split(",")}:
        raise GoogleError(403, "sheet_denied", "This spreadsheet is outside the configured list.")
    area = req.tab + "!A:G"
    response = ws.request(
        f"/v4/spreadsheets/{req.spreadsheet_id}/values/{area}",
        valueRenderOption="UNFORMATTED_VALUE",
        dateTimeRenderOption="SERIAL_NUMBER",
    )
    parsed = entries(response.get("values"), req)
    start = date(req.year, 3 * req.quarter - 2, 1)
    end = date(req.year + req.quarter // 4, req.quarter % 4 * 3 + 1, 1) - timedelta(days=1)
    selected = [x for x in parsed if (x.period_start, x.period_end) == (start, end)]
    if not selected:
        raise GoogleError(422, "missing_period", "No records for that quarter.")
    totals: dict[tuple[str, str], Decimal] = {}
    for x in selected:
        key = (x.group, x.currency)
        totals[key] = totals.get(key, Decimal(0)) + x.amount
    actual: dict[tuple[str, str], Decimal] = {}
    note = (
        "Budget allocations"
        if req.tab == "Budgets"
        else "Target basis unverified. Comparison withheld."
    )
    with ws.transaction() as conn:
        ws.check(conn, "sheet_read")
        if all(x.basis == "fulfilled_net" for x in selected):
            profile = store.load_profile(conn, "sales.fulfilled")
            note = "Sales dataset permission required to compare."
            if (
                profile
                and "sales_reports" in load_settings(conn).enabled_packs
                and authorize_dataset(conn, ws.ctx.user_id, profile.resource_id).allowed
            ):
                info = store.dataset_info(conn, ws.ctx.user_id)
                note = "The sales register does not cover the full quarter."
                if (
                    info
                    and info["first_date"]
                    and info["first_date"] <= start
                    and end <= info["reference_date"]
                ):
                    rows = conn.execute(
                        text("""
                        SELECT region,currency,sum(subtotal) AS net FROM sales_orders
                        WHERE status='FULFILLED' AND order_date BETWEEN :start AND :end
                        GROUP BY region,currency
                    """),
                        {"start": start, "end": end},
                    )
                    actual = {(r.region, r.currency): r.net for r in rows}
                    note = "Fulfilled net sales before tax. Blank means no match."
    return {
        "range": area,
        "source": req.spreadsheet_id,
        "read_at": datetime.now(UTC).isoformat(),
        "records": len(selected),
        "note": note,
        "rows": [
            {
                "group": k[0],
                "currency": k[1],
                "amount": str(v),
                "actual": str(actual[k]) if k in actual else None,
                "difference": str(actual[k] - v) if k in actual else None,
            }
            for k, v in sorted(totals.items())
        ],
    }
