"""Review Dec 10 2026 (F2): a named range of years includes every year in it, keeps a
request for complete full-year actuals, and two years asked for "only" stay two years."""

from __future__ import annotations

from datetime import date
from typing import Any

from app.reporting.workflow import ReportWorkflow
from tests.unit.test_report_requirements import planned

RANGE_Q = "How did yearly sales change from 2024 to 2026?"
FIRST, CUTOFF = date(2024, 7, 1), date(2026, 9, 30)


def _ends(question: str) -> Any:
    return planned({"measures": ["net_sales"], "periods": {"each": ["2024", "2026"]}}, question)


def _clip(question: str, first: date, reference: date) -> dict[str, Any]:
    workflow = ReportWorkflow.__new__(ReportWorkflow)  # _clip reads only the run's dataset
    state: Any = {
        "question": question,
        "dataset": {"reference_date": reference, "first_date": first},
    }
    return workflow._clip(state, _ends(question))


def test_a_fully_covered_range_planned_as_its_ends_compares_every_year() -> None:
    held = ReportWorkflow._years_as_span(
        _ends(RANGE_Q), date(2023, 1, 1), date(2027, 1, 31), RANGE_Q
    )
    assert [p.label for p in held.periods] == ["2024", "2025", "2026"]
    assert held.compared and held.time_dim is None  # compared as whole years, not a span


def test_a_partly_covered_range_is_one_span_by_year() -> None:
    spanned = ReportWorkflow._years_as_span(_ends(RANGE_Q), FIRST, CUTOFF, RANGE_Q)
    assert spanned.time_dim == "year" and len(spanned.periods) == 1
    assert (spanned.periods[0].start, spanned.periods[0].end) == (
        date(2024, 1, 1),
        date(2026, 12, 31),
    )
    result = _clip(RANGE_Q, FIRST, CUTOFF)
    assert "plan" in result  # partial years are answered, each one named


def test_full_year_actuals_over_a_partly_covered_range_are_refused() -> None:
    question = "Compare full-year sales actuals from 2024 to 2026"
    result = _clip(question, FIRST, CUTOFF)
    terminal = result["terminal"]
    assert terminal["kind"] == "abstain" and terminal["private"] == "full_year_partial"
    english, arabic = terminal["messages"]
    assert "Full-year actuals for 2024 to 2026 are not available" in english
    assert "1 July 2024 to 30 September 2026" in english
    assert "2024 إلى 2026" in arabic


def test_full_year_actuals_over_a_fully_covered_range_are_answered() -> None:
    question = "Compare full-year sales actuals from 2024 to 2026"
    result = _clip(question, date(2023, 1, 1), date(2027, 1, 31))
    assert [p.label for p in result["plan"].periods] == ["2024", "2025", "2026"]


def test_two_years_asked_for_only_stay_two_years() -> None:
    for question in (
        "Compare sales between 2024 and 2026 only",
        "Net sales for just 2024 and 2026",
        "Sales in only the years 2024 and 2026",
    ):
        ends = _ends(question)
        assert ReportWorkflow._years_as_span(ends, FIRST, CUTOFF, question) is ends, question


EACH_Q = "Compare total sales revenue for each year from 2023 to 2026"


def _every_year(question: str) -> Any:
    years = ["2023", "2024", "2025", "2026"]
    return planned({"measures": ["net_sales"], "periods": {"each": years}}, question)


def test_years_inside_a_named_range_are_asked_for() -> None:
    """Live Dec 10: the plan check refused 2024 and 2025 as years the question did not name,
    so 'each year from 2023 to 2026' could never be answered."""

    workflow = ReportWorkflow.__new__(ReportWorkflow)
    state: Any = {"question": EACH_Q, "dataset": {"reference_date": CUTOFF, "first_date": FIRST}}
    assert workflow._unasked_years(state, _every_year(EACH_Q)) is None
    result = workflow._clip(state, _every_year(EACH_Q))
    assert "plan" in result, result  # the covered part is answered, by year


def test_two_years_asked_for_only_still_flag_an_added_year() -> None:
    question = "Compare sales between 2024 and 2026 only"
    workflow = ReportWorkflow.__new__(ReportWorkflow)
    state: Any = {"question": question, "dataset": {"reference_date": CUTOFF, "first_date": FIRST}}
    extra = planned({"measures": ["net_sales"], "periods": {"each": ["2023", "2026"]}}, question)
    assert workflow._unasked_years(state, extra) == "2024 and 2026"


def _year_groups() -> list[Any]:
    from decimal import Decimal

    from app.reporting import analysis as an

    figures = [("2024", "96667025"), ("2025", "267520412"), ("2026", "264861860")]
    return [
        an.Group(i, (y,), y, (y,), {"net_sales": Decimal(v)}) for i, (y, v) in enumerate(figures)
    ]


def test_partial_end_years_are_left_out_of_ordinary_changes_too() -> None:
    """Live Dec 10: when the model's plan was not a plain trend (here: ordered), the answer
    said 'rose 174% from 2024 to 2026' and 'largest rise 2024 to 2025' between partial years."""

    from dataclasses import replace

    from app.reporting import analysis as an

    workflow = ReportWorkflow.__new__(ReportWorkflow)
    state: Any = {"question": EACH_Q, "dataset": {"reference_date": CUTOFF, "first_date": FIRST}}
    plan = replace(workflow._clip(state, _every_year(EACH_Q))["plan"], order="desc")
    assert not an.is_trend(plan, _year_groups())
    text = " ".join(
        f.english
        for f in an.facts(
            plan,
            _year_groups(),
            {"net_sales": sum(g.values["net_sales"] for g in _year_groups())},
            "USD",
        )
    )
    assert "Only 2025 is a whole year in the data" in text
    assert "2024 (from 1 July 2024 only)" in text
    assert "Largest rise" not in text and "174.0%" not in text
    # Nor ranked: 2024 is lowest only because the data starts in July.
    assert "lowest" not in text and "176.7%" not in text
