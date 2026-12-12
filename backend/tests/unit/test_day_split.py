"""A sales question "by day" over a short span is split one day at a time (live test,
12 December 2026: "Gulf net sales from 3 to 9 March 2026, by day" gave one total)."""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal
from typing import Any

import pytest

from app.reporting import analysis as an
from app.reporting import requirements as req
from tests.unit.test_analysis_plan import VOCAB

QUESTION = "Gulf fulfilled net sales from 3 March 2026 to 9 March 2026, by day."
REFERENCE = date(2026, 9, 30)


def _plan(raw: dict[str, Any], question: str) -> an.Plan:
    return an.read_plan(json.dumps(raw), question, VOCAB)


def _rule_plan(question: str) -> an.Plan:
    needs = req.read_needs(question, VOCAB)
    return an.read_plan(req.rule_plan(question, needs, REFERENCE, None), question, VOCAB)


def test_by_day_is_a_split_the_question_asks_for() -> None:
    assert "day" in req.read_needs(QUESTION, VOCAB).splits
    for question in (
        "Daily net sales from 1 to 7 March 2026",
        "Net sales per day from 1 to 7 March 2026",
        "Which day had the most orders from 1 to 14 March 2026?",
        "صافي المبيعات يومياً من 1 إلى 7 مارس 2026",
    ):
        assert "day" in req.read_needs(question, VOCAB).splits, question
    assert "day" not in req.read_needs("Net sales on 3 March 2026", VOCAB).splits


def test_the_rules_plan_one_row_per_day_for_the_named_region() -> None:
    plan = _rule_plan(QUESTION)
    assert plan.dims == ("day",)
    assert (plan.whole.start, plan.whole.end) == (date(2026, 3, 3), date(2026, 3, 9))
    assert dict(plan.filters)["region"] == ("GULF",)
    grouped, _total = an.compile_sql(plan)
    assert "date_trunc('day'," in grouped
    assert not req.unmet(plan, req.read_needs(QUESTION, VOCAB))


def test_day_rows_are_labelled_with_the_date() -> None:
    plan = _rule_plan(QUESTION)
    assert an._key_label(plan, "day", "2026-03-03") == "3 Mar 2026"


def test_the_model_may_write_daily_or_date_for_the_day_split() -> None:
    for word in ("day", "daily", "date"):
        plan = _plan(
            {"measures": ["net_sales"], "group_by": [word], "periods": "1 Mar 2026 to 7 Mar 2026"},
            "Net sales by day from 1 to 7 March 2026",
        )
        assert plan.dims == ("day",), word
        assert not plan.notes or not any("no daily" in n for n in plan.notes)


def test_too_many_days_are_shown_by_month_and_say_so() -> None:
    plan = _plan(
        {"measures": ["net_sales"], "group_by": ["day"], "periods": "Q1 2026"},
        "Net sales by day in Q1 2026",
    )
    assert plan.dims == ("month",)
    assert any("days cannot be listed one by one; shown by month" in n for n in plan.notes)


def test_weeks_are_still_shown_by_month() -> None:
    plan = _plan(
        {"measures": ["net_sales"], "group_by": ["week"], "periods": "Q1 2026"},
        "Net sales by week in Q1 2026",
    )
    assert plan.dims == ("month",)
    assert any("no weekly split" in n for n in plan.notes)
    assert an.no_split_reason("Daily net sales from 1 to 7 March 2026") is None


def test_a_day_by_day_trend_is_worded_in_days() -> None:
    plan = _rule_plan(QUESTION)
    days = ["3 Mar 2026", "4 Mar 2026", "5 Mar 2026", "6 Mar 2026"]
    sales = [Decimal("100.00"), Decimal("150.00"), Decimal("120.00"), Decimal("130.00")]
    groups = [
        an.Group(i, (d,), d, (d,), {"net_sales": s, "orders": Decimal(1)})
        for i, (d, s) in enumerate(zip(days, sales, strict=True))
    ]
    plan = an.replace_plan(plan, periods=(an.read_period("3 Mar 2026 to 6 Mar 2026"),))
    assert an.is_trend(plan, groups)
    text = [f.english for f in an.trend_facts(plan, groups, "USD")]
    assert any("day-to-day steps" in t for t in text), text
    assert not any("partial" in t for t in text), text


def _days(labels: list[str], sales: list[str]) -> list[an.Group]:
    return [
        an.Group(i, (d,), d, (d,), {"net_sales": Decimal(s), "orders": Decimal(1)})
        for i, (d, s) in enumerate(zip(labels, sales, strict=True))
    ]


def test_days_without_orders_are_named_and_the_answer_is_not_a_trend() -> None:
    plan = _rule_plan(QUESTION)
    groups = _days(["5 Mar 2026", "9 Mar 2026"], ["10.00", "348572.00"])
    empty = an.empty_days(plan, groups)
    assert [d.day for d in empty] == [3, 4, 6, 7, 8]
    assert not an.is_trend(plan, groups)
    fact = an.empty_days_fact(plan, empty, 7)
    assert fact.required
    assert fact.english == (
        "No matching orders on 3 Mar 2026, 4 Mar 2026, 6 Mar 2026, 7 Mar 2026 and 8 Mar 2026"
        " (5 of the 7 days), so those days had no sales and have no row."
    )
    full = _days(
        [f"{d} Mar 2026" for d in range(3, 10)],
        ["1.00", "2.00", "3.00", "4.00", "5.00", "6.00", "7.00"],
    )
    assert an.empty_days(plan, full) == []


def test_day_figures_read_on_a_day() -> None:
    plan = an.replace_plan(
        _rule_plan(QUESTION), periods=(an.read_period("3 Mar 2026 to 6 Mar 2026"),)
    )
    groups = _days([f"{d} Mar 2026" for d in range(3, 7)], ["100.00", "150.00", "120.00", "130.00"])
    text = " ".join(f.english for f in an.trend_facts(plan, groups, "USD"))
    assert "USD 100.00 on 3 Mar 2026 to USD 130.00 on 6 Mar 2026" in text
    assert "was on 4 Mar 2026" in text and " in 3 Mar" not in text


def test_daily_breakdown_including_the_total_keeps_the_whole_period() -> None:
    question = (
        "Fulfilled net sales in Egypt from March 3 to March 9, 2026, by day, including the total?"
    )
    plan = _rule_plan(question)
    completed = req.complete(plan, req.read_needs(question, VOCAB))
    assert "total_row" in completed.extras
    groups = _days(
        [f"{d} Mar 2026" for d in (3, 4, 5, 7, 8, 9)],
        ["480167", "834269", "191667", "264960", "615079", "348572"],
    )
    totals = {"net_sales": sum((g.values["net_sales"] for g in groups), Decimal(0))}
    table = an.build_table(completed, groups, "daily", "USD", totals, "whole")
    assert table.rows[-1][0]["value"] == "2734714"
    assert table.rows[-1][0]["ref"]["evidence_id"] == "whole"
    assert not req.read_needs("Daily total sales by day", VOCAB).overall


def test_missing_days_are_not_consecutive_steps() -> None:
    plan = _rule_plan(QUESTION)
    groups = _days(["3 Mar 2026", "4 Mar 2026", "9 Mar 2026"], ["10", "12", "500"])
    steps = an._steps_of(plan, "net_sales", groups, "USD")
    assert [step.cites for step in steps] == [((0, "net_sales"), (1, "net_sales"))]
    sparse = _days(["3 Mar 2026", "5 Mar 2026", "9 Mar 2026"], ["10", "12", "500"])
    assert not an._steps_of(plan, "net_sales", sparse, "USD")


@pytest.mark.parametrize(
    ("question", "overall"),
    [
        (
            "Fulfilled net sales in Egypt from March 3 to March 9, 2026, by day, including the total.",
            True,
        ),
        (
            "Including the total, fulfilled net sales in Egypt from March 3 to March 9, 2026 by day.",
            True,
        ),
        (
            "Fulfilled net sales in Egypt from March 3 to March 9, 2026, including the total, by day",
            True,
        ),
        ("Fulfilled net sales in Egypt from March 3 to March 9, 2026 by day with the total", True),
        (
            "Fulfilled net sales in Egypt from March 3 to March 9, 2026 by day and the grand total?",
            True,
        ),
        (
            "Fulfilled net sales in Egypt from March 3 to March 9, 2026 by day, plus a total for the period.",
            True,
        ),
        ("صافي المبيعات المنجزة في مصر من 3 إلى 9 مارس 2026 حسب اليوم مع الإجمالي", True),
        ("صافي المبيعات في مصر من 3 إلى 9 مارس 2026 يوميا والإجمالي الكلي", True),
        ("Daily total sales in Egypt from March 3 to March 9, 2026", False),
        ("Total sales by day in Egypt from March 3 to March 9, 2026", False),
        ("Fulfilled net sales including the total discount by day in March 2026", False),
        ("إجمالي المبيعات حسب اليوم في مصر من 3 إلى 9 مارس 2026", False),
    ],
)
def test_whole_period_total_wording(question: str, overall: bool) -> None:
    assert req.read_needs(question, VOCAB).overall is overall


def test_a_one_row_span_with_the_total_keeps_both() -> None:
    question = "Fulfilled net sales in the Gulf from March 3 to March 9, 2026, by day, including the total."
    completed = req.complete(_rule_plan(question), req.read_needs(question, VOCAB))
    assert "total_row" in completed.extras
    groups = _days(["9 Mar 2026"], ["348572"])
    table = an.build_table(completed, groups, "daily", "USD", {"net_sales": Decimal("348572")}, "w")
    assert [r[0]["value"] for r in table.rows] == ["348572", "348572"]
    assert not an._steps_of(completed, "net_sales", groups, "USD")


def test_sorted_daily_rows_compare_calendar_neighbours() -> None:
    plan = _rule_plan(QUESTION)
    # Listed by the figure, not by date: rows 0 and 1 are not next to each other in time.
    groups = _days(["9 Mar 2026", "3 Mar 2026", "4 Mar 2026"], ["500", "10", "12"])
    steps = an._steps_of(plan, "net_sales", groups, "USD")
    assert [s.cites for s in steps] == [((1, "net_sales"), (2, "net_sales"))]


def test_trend_step_count_skips_missing_days() -> None:
    plan = _rule_plan(QUESTION)
    groups = _days(
        ["3 Mar 2026", "4 Mar 2026", "5 Mar 2026", "9 Mar 2026"], ["10", "12", "11", "500"]
    )
    text = " ".join(f.english for f in an.trend_facts(plan, groups, "USD"))
    assert "of the 2 " in text and "5 Mar 2026 to 9 Mar 2026" not in text


def test_month_and_leap_day_neighbours() -> None:
    leap = _rule_plan("Fulfilled net sales in Egypt from February 27 to March 2, 2028, by day.")
    assert leap.group_dims == ("day",) and len(leap.periods) == 1
    days = _days(["28 Feb 2028", "29 Feb 2028", "1 Mar 2028"], ["5", "9", "30"])
    assert an._neighbours(leap, days) == [(0, 1), (1, 2)]
    assert an._neighbours(leap, _days(["28 Feb 2028", "1 Mar 2028"], ["5", "30"])) == []
    monthly = _plan(
        {"measures": ["net_sales"], "group_by": ["month"], "periods": "Jan 2026 to Jun 2026"},
        "Net sales by month from January to June 2026",
    )
    assert monthly.group_dims == ("month",) and len(monthly.periods) == 1
    months = _days(["Jan 2026", "Feb 2026", "Apr 2026", "May 2026"], ["1", "2", "9", "3"])
    assert an._neighbours(monthly, months) == [(0, 1), (2, 3)]
    steps = an._steps_of(monthly, "net_sales", months, "USD")
    assert all(s.cites != ((1, "net_sales"), (2, "net_sales")) for s in steps)
