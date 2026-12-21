"""The dashboard's period, comparison, percentage, export and question rules."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any, cast

import pytest
from pydantic import ValidationError

from app.reporting import analysis as an
from app.reporting import dashboard_scope as ds
from app.reporting.dashboard import SalesDashboardService, View, change, csv_text
from app.reporting.dashboard_question import OutsideView, ViewLimit, limit_plan, scoped_question
from app.reporting.dashboard_scope import Window
from app.schemas.dashboard import DashboardContext, DashboardOptions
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


def test_a_file_that_starts_mid_month_does_not_cover_that_whole_month() -> None:
    base, june = date(2024, 7, 3), date(2024, 6, 15)
    half = Window(june, date(2024, 6, 30))
    assert ds.covered_from(base, []) == date(2024, 7, 1)  # the base data covers whole months
    assert ds.covered_from(base, [Window(date(2026, 7, 1), date(2026, 7, 31))]) == date(2024, 7, 1)
    assert ds.covered_from(base, [half]) == june
    may = Window(date(2024, 5, 1), date(2024, 5, 31))
    assert ds.covered_from(base, [may]) == date(2024, 7, 1)  # June is missing between them
    assert ds.covered_from(base, [may, Window(date(2024, 6, 1), date(2024, 6, 30))]) == may.start
    assert ds.covered_from(None, []) is None
    assert [m.label for m in ds.covered_months(june, date(2024, 8, 31))] == [
        "August 2024",
        "July 2024",
    ]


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


@pytest.mark.parametrize(
    ("asked", "scoped"),
    [
        # Live 20 Dec 2026: "in June in June 2026" was refused or took minutes to plan.
        ("What were our net sales in June?", "What were our net sales in June 2026?"),
        ("How did June change?", "How did June 2026 change compared with May 2026?"),
        ("Compare May and June", "Compare May 2026 and June 2026?"),
        ("Compare May 2026 and June 2026", "Compare May 2026 and June 2026?"),
        ("Net sales in March", "Net sales in March 2026?"),  # then refused: outside the view
        ("Sales on June 5?", "Sales on June 5, 2026?"),
        ("Sales from June 5 to 10", "Sales from June 5 to 10, 2026?"),
        ("May I see net sales?", "May I see net sales in June 2026?"),
    ],
)
def test_a_month_named_without_a_year_is_the_month_on_the_page(asked: str, scoped: str) -> None:
    assert scoped_question(asked, ViewLimit.of(JUNE)) == scoped


def test_a_month_of_the_comparison_year_keeps_its_own_year() -> None:
    january = ViewLimit.of(
        DashboardContext(start=date(2026, 1, 1), end=date(2026, 1, 31), currency="USD")
    )
    assert scoped_question("Compare December and January", january) == (
        "Compare December 2025 and January 2026?"
    )


def _regions(now: dict[str, tuple[int, Decimal]], before: dict[str, tuple[int, Decimal]]) -> View:
    view = View(
        access=cast(Any, None),
        fetched_at=datetime.now(UTC),
        options=DashboardOptions(currencies=[], regions=[], regions_reason=None, months=[]),
        window=Window(date(2026, 8, 1), date(2026, 8, 31)),
        previous=Window(date(2026, 7, 1), date(2026, 7, 31)),
        regions=now,
        regions_before=before,
    )
    SalesDashboardService._choose_region(view, "EUROPE", cast(Any, None))
    return view


def test_orders_without_a_region_withhold_a_region_figure_or_its_comparison() -> None:
    europe, nowhere = (3, Decimal("30.00")), (2, Decimal("20.00"))
    partly = _regions({"EUROPE": europe, "": nowhere}, {"EUROPE": europe})
    assert partly.status == "region_unavailable"
    assert partly.message is not None and partly.message.startswith("2 of 5 orders of August 2026")

    uncompared = _regions({"EUROPE": europe}, {"EUROPE": europe, "": nowhere})
    assert uncompared.status == "ready" and uncompared.region == "EUROPE"
    assert uncompared.previous is None and uncompared.regions_before == {}
    assert uncompared.previous_reason is not None and "July 2026" in uncompared.previous_reason

    compared = _regions({"EUROPE": europe}, {"EUROPE": europe})
    assert compared.previous is not None and compared.previous_reason is None
