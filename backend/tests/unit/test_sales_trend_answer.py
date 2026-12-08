"""Trend answers ("how did sales change month by month?") are written by rules in one
fixed order with exact figures, whatever the model would have drafted."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import date
from decimal import Decimal
from typing import Any

from app.reporting import analysis as an
from app.reporting.router import day_period
from tests.unit.test_analysis_plan import VOCAB

MONTHS = ["Jan 2026", "Feb 2026", "Mar 2026", "Apr 2026"]
SALES = [Decimal("100.00"), Decimal("150.00"), Decimal("120.00"), Decimal("120.00")]
ORDERS = [Decimal(10), Decimal(12), Decimal(9), Decimal(11)]


def _plan(raw: dict[str, Any], question: str) -> an.Plan:
    return an.read_plan(json.dumps(raw), question, VOCAB)


def _groups() -> list[an.Group]:
    return [
        an.Group(i, (m,), m, (m,), {"net_sales": s, "orders": o})
        for i, (m, s, o) in enumerate(zip(MONTHS, SALES, ORDERS, strict=True))
    ]


MONTHLY: dict[str, Any] = {
    "measures": ["orders", "net_sales"],
    "group_by": ["month"],
    "periods": {"from": "Jan 2026", "to": "Apr 2026"},
    "chart": "bars_line",
}


def test_the_trend_answer_has_one_fixed_order_led_by_net_sales() -> None:
    plan = _plan(MONTHLY, "How did sales change month by month from Jan 2026 to Apr 2026?")
    assert an.is_trend(plan, _groups())
    found = an.trend_facts(plan, _groups(), "USD")
    assert [f.kind for f in found] == [
        "trend_change",
        "trend_steps",
        "step",
        "step",
        "trend_peak",
        "trend_average",
        "change",
    ]
    text = [f.english for f in found]
    assert text[0] == (
        "Net sales (tax-exclusive) rose from USD 100.00 in Jan 2026 to USD 120.00 in"
        " Apr 2026, a change of USD 20.00 (20.0%)."
    )
    assert text[1] == (
        "Net sales (tax-exclusive) rose in 1 of the 3 month-to-month steps and fell in 1;"
        " it did not change in 1."
    )
    assert text[2].startswith("Largest rise from one month to the next: Jan 2026 to Feb 2026")
    assert text[3].startswith("Largest fall from one month to the next: Feb 2026 to Mar 2026")
    assert text[4] == (
        "The highest net sales (tax-exclusive) was in Feb 2026 (USD 150.00) and the lowest"
        " in Jan 2026 (USD 100.00)."
    )
    assert text[5] == "Average per month: USD 122.50 (USD 490.00 over 4 months)."
    assert text[6].startswith("Orders rose from 10 in Jan 2026 to 11 in Apr 2026")
    assert all(f.arabic for f in found)


def test_a_partial_last_period_is_said_before_the_change() -> None:
    plan = _plan(MONTHLY, "Monthly sales trend from Jan 2026 to Apr 2026")
    cut = day_period(date(2026, 1, 1), date(2026, 4, 15))
    found = an.trend_facts(replace(plan, periods=(cut,)), _groups(), "USD")
    assert found[0].kind == "partial"
    assert found[0].english.startswith("Apr 2026 is a partial month")
    assert "15 April 2026" in found[0].english
    assert found[1].kind == "trend_change"


def test_other_shapes_are_not_trends() -> None:
    groups = _groups()
    ranked = _plan({**MONTHLY, "sort": "desc"}, "Best months of 2026")
    assert not an.is_trend(ranked, groups)
    by_region = _plan(
        {"measures": ["net_sales"], "group_by": ["region"], "periods": {"one": "2025"}},
        "Sales by region in 2025",
    )
    assert not an.is_trend(by_region, groups)
    assert not an.is_trend(_plan(MONTHLY, "Sales by month"), groups[:2])
