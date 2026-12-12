"""A sales question "by day" over a short span is split one day at a time (live test,
12 December 2026: "Gulf net sales from 3 to 9 March 2026, by day" gave one total)."""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal
from typing import Any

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
    totals = {"net_sales": sum(g.values["net_sales"] for g in groups)}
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
