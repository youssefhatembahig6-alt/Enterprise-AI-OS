from datetime import date
from decimal import Decimal
from typing import Any

import pytest

from app.google.service import GoogleError
from app.google.sheets import Entry, SheetRequest, entries


def test_budget_import_accepts_sheets_dates_and_preserves_cents() -> None:
    req = SheetRequest(spreadsheet_id="demoExample123", year=2026, quarter=2, tab="Budgets")
    serial = (date(2026, 4, 1) - date(1899, 12, 30)).days
    row: list[Any] = ["one", serial, "2026-06-30", "Engineering", "1023.10", "USD", "allocated"]
    header = list(Entry.model_fields)
    (item,) = entries([header, row], req)
    assert item.period_start == date(2026, 4, 1)
    assert item.amount == Decimal("1023.10")
    for index, value in [(1, False), (4, "10.055"), (4, -1), (5, "usd"), (6, "fulfilled_net")]:
        wrong = row.copy()
        wrong[index] = value
        with pytest.raises(GoogleError):
            entries([header, wrong], req)
