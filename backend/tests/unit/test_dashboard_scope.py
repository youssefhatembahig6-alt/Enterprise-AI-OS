"""The dashboard's period, comparison, percentage, export and question rules."""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal

import pytest
from pydantic import ValidationError

from app.reporting import analysis as an
from app.reporting import dashboard_scope as ds
from app.reporting.dashboard import change, csv_text
from app.reporting.dashboard_question import OutsideView, ViewLimit, limit_plan, scoped_question
from app.reporting.dashboard_scope import Window
from app.schemas.dashboard import DashboardContext
from app.schemas.reports import ChatRequest

VOCAB = an.Vocab({"region": ("EUROPE", "GULF")})


def plan_of(period: str, filters: dict[str, list[str]] | None = None) -> an.Plan:
    raw = {
        "measures": ["net_sales"],
        "group_by": [],
        "periods": {"one": period},
        "filters": filters or {},
        "sort": None,
        "top": None,
        "chart": None,
    }
    named = "Gulf net sales" if filters else "Net sales"
    return an.read_plan(json.dumps(raw), f"{named} in {period}", VOCAB, ("FULFILLED",))


JUNE = DashboardContext(start=date(2026, 6, 1), end=date(2026, 6, 30), currency="USD")


def test_default_period_is_the_latest_fully_covered_month() -> None:
    first = date(2024, 7, 1)
    assert ds.default_window(first, date(2026, 6, 30)) == (
        Window(date(2026, 6, 1), date(2026, 6, 30)),
        False,
    )
    assert ds.default_window(first, date(2026, 7, 14))[0].label == "June 2026"
    part, partial = ds.default_window(date(2026, 7, 1), date(2026, 7, 14))
    assert (part, partial) == (Window(date(2026, 7, 1), date(2026, 7, 14)), True)


def test_months_compare_with_months_and_other_periods_with_equal_lengths() -> None:
    assert ds.comparison_window(Window(date(2026, 3, 1), date(2026, 3, 31))) == Window(
        date(2026, 2, 1), date(2026, 2, 28)
    )
    other = ds.comparison_window(Window(date(2026, 6, 10), date(2026, 6, 20)))
    assert other == Window(date(2026, 5, 30), date(2026, 6, 9)) and other.days == 11


def test_steps_cover_the_period_once() -> None:
    window = Window(date(2026, 1, 1), date(2026, 6, 30))
    assert ds.series_grain(window) == "week"
    for parts in (ds.steps(window, "week"), ds.calendar_parts(window)[1]):
        assert sum(p.days for p in parts) == window.days
        assert parts[0].start == window.start and parts[-1].end == window.end
    assert len(ds.steps(Window(date(2026, 2, 1), date(2026, 2, 28)), "day")) == 28


def test_changes_need_a_valid_base() -> None:
    assert change(Decimal("110"), Decimal("100")).percent == "10.0"
    assert change(Decimal("90"), Decimal("100")).percent == "-10.0"
    zero = change(Decimal("5"), Decimal("0"))
    assert zero.percent is None and zero.reason and zero.difference == "5.00"
    assert change(Decimal("5"), None).percent is None
    assert ds.average(Decimal("10"), 0) is None


@pytest.mark.parametrize("text", ["=1+1", "+x", "-x", "@sum(A1)", "\tx", "\rx"])
def test_exported_text_never_runs_as_a_formula(text: str) -> None:
    assert csv_text(text) == "'" + text
    assert csv_text("Q3 orders") == "Q3 orders"


def test_the_view_is_written_into_the_question() -> None:
    region = ViewLimit.of(JUNE.model_copy(update={"region": "NORTH_AFRICA"}))
    assert (
        scoped_question("Which products sold the most?", region)
        == "Which products sold the most in the North Africa region in June 2026?"
    )
    assert scoped_question("Why did sales change?", ViewLimit.of(JUNE)) == (
        "Why did sales change in June 2026 compared with May 2026?"
    )
    assert scoped_question("Net sales in March 2025", ViewLimit.of(JUNE)) == (
        "Net sales in March 2025?"
    )
    assert ViewLimit.from_record(region.record()) == region


def test_plans_are_held_to_the_view() -> None:
    regions = ("EUROPE", "GULF")
    view = ViewLimit.of(JUNE.model_copy(update={"region": "EUROPE"}))
    held = limit_plan(plan_of("June 2026"), view, ("FULFILLED",), regions)
    assert dict(held.filters)["region"] == ("EUROPE",) and held.currency == "USD"
    limit_plan(plan_of("May 2026"), view, ("FULFILLED",), regions)  # the comparison
    with pytest.raises(OutsideView):
        limit_plan(plan_of("April 2026"), view, ("FULFILLED",), regions)
    alone = ViewLimit.of(JUNE.model_copy(update={"compare": False}))
    with pytest.raises(OutsideView):
        limit_plan(plan_of("May 2026"), alone, ("FULFILLED",), regions)
    with pytest.raises(OutsideView):
        limit_plan(plan_of("June 2026", {"region": ["Gulf"]}), view, ("FULFILLED",), regions)
    with pytest.raises(OutsideView):
        limit_plan(plan_of("June 2026"), view, ("FULFILLED", "PENDING"), regions)
    with pytest.raises(OutsideView):
        limit_plan(plan_of("June 2026"), view, ("FULFILLED",), ("GULF",))


def test_dashboard_context_is_for_company_sales_questions() -> None:
    ChatRequest(question="q", dashboard=JUNE)
    for extra in ({"mode": "documents"}, {"sources": "drive"}, {"mode": "consultant"}):
        with pytest.raises(ValidationError):
            ChatRequest.model_validate(
                {"question": "q", "dashboard": JUNE.model_dump(mode="json"), **extra}
            )
    with pytest.raises(ValidationError):
        ChatRequest.model_validate(
            {"question": "q", "dashboard": {**JUNE.model_dump(mode="json"), "net_sales": "1"}}
        )
