"""Dec 9 live hard test: asked-for order statuses, citations past rows without a region,
years with partial ends, and wording (counts, repeats)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from app.reporting import analysis as an
from app.reporting import requirements as req
from app.reporting.router import day_period
from app.reporting.workflow import ReportWorkflow
from tests.unit.test_report_requirements import VOCAB, column, facts_of, planned


@pytest.mark.parametrize(
    ("question", "statuses"),
    [
        ("Total sales in 2026 including pending orders", ("FULFILLED", "PENDING")),
        ("Total sales in 2026 plus cancelled orders", ("CANCELLED", "FULFILLED")),
        ("How many pending orders were there in 2026?", ("PENDING",)),
        ("Net sales of cancelled orders in Q1 2026", ("CANCELLED",)),
        ("Total sales in 2026 across all statuses", ("CANCELLED", "FULFILLED", "PENDING")),
        ("Total sales in 2026 excluding pending orders", ()),
        ("What was the cancellation rate in 2025?", ()),
        ("Sales of 2026", ()),
        ("What were fulfilled sales in Q1 2026?", ()),
    ],
)
def test_the_order_statuses_a_question_names(question: str, statuses: tuple[str, ...]) -> None:
    assert req.asked_statuses(question) == statuses


def test_the_rules_count_the_statuses_the_model_left_out() -> None:
    question = "Total sales in 2026 including pending orders"
    model = planned({"measures": ["net_sales"], "periods": {"one": "2026"}}, question)
    assert model.statuses == ("FULFILLED",)  # what the model planned (live, Dec 9)
    needs = req.read_needs(question, VOCAB)
    assert needs.beyond_totals
    done = req.complete(model, needs)
    assert done.statuses == ("FULFILLED", "PENDING")
    assert req.unmet(done, needs) == []
    assert req.unmet(model, needs) == ["counting pending orders"]


def test_sentences_cite_their_own_rows_past_a_row_without_a_region() -> None:
    plan = planned(
        {"measures": ["net_sales"], "group_by": ["region"], "periods": {"one": "2026"}},
        "Which region had the highest sales in 2026?",
    )
    cols = [column("region", "text"), column("net_sales", "decimal")]
    rows = [["UNSPECIFIED", "94.00"], ["EMEA", "53.00"], ["EUROPE", "44.00"], ["GULF", "34.00"]]
    found = facts_of(plan, cols, rows, ["225.00"])
    unplaced = next(f for f in found if "not recorded" in f.english)
    assert unplaced.english.startswith("The region is not recorded for some orders (USD 94.00")
    highest = next(f for f in found if f.kind == "highest")
    lowest = next(f for f in found if f.kind == "lowest")
    assert "EMEA" in highest.english and highest.cites == ((1, "net_sales"),)
    assert "Gulf" in lowest.english and lowest.cites == ((3, "net_sales"),)


def test_a_count_reads_as_a_number_of_things() -> None:
    plan = planned(
        {"measures": ["orders"], "group_by": ["month"], "periods": {"one": "Q3 2026"}},
        "How did orders change month by month in Q3 2026?",
    )
    groups = [
        an.Group(i, (m,), m, (m,), {"orders": Decimal(v)})
        for i, (m, v) in enumerate([("Jul 2026", 109), ("Aug 2026", 125), ("Sep 2026", 102)])
    ]
    text = [f.english for f in an.trend_facts(plan, groups, "USD")]
    assert (
        "The highest number of orders was in Aug 2026 (125) and the lowest in Sep 2026 (102)."
        in text
    )
    assert "Average per month: 112 orders (336 orders over 3 months)." in text


def test_years_with_partial_ends_are_one_span_and_never_compared_as_whole() -> None:
    question = "How did yearly sales change from 2024 to 2026?"
    compared = planned(
        {"measures": ["net_sales"], "periods": {"each": ["2024", "2025", "2026"]}}, question
    )
    first, cutoff = date(2024, 7, 1), date(2026, 9, 30)
    spanned = ReportWorkflow._years_as_span(compared, first, cutoff)
    assert spanned.time_dim == "year" and len(spanned.periods) == 1
    assert (spanned.periods[0].start, spanned.periods[0].end) == (
        date(2024, 1, 1),
        date(2026, 12, 31),
    )
    held = ReportWorkflow._years_as_span(compared, date(2023, 1, 1), date(2027, 1, 31))
    assert held is compared  # every year is held in full: compared as asked
    clipped = an.replace_plan(spanned, periods=(day_period(first, cutoff),))
    groups = [
        an.Group(i, (y,), y, (y,), {"net_sales": Decimal(v)})
        for i, (y, v) in enumerate([("2024", "96.00"), ("2025", "267.00"), ("2026", "264.00")])
    ]
    (only,) = an.trend_facts(clipped, groups, "USD")
    assert only.english == (
        "Net sales (tax-exclusive) by year: 2024 (from 1 July 2024 only) USD 96.00;"
        " 2025 USD 267.00; 2026 (to 30 September 2026 only) USD 264.00."
        " Only 2025 is a whole year in the data, so no like-for-like change between years"
        " is given."
    )


def test_a_summary_sentence_that_only_repeats_another_is_dropped() -> None:
    sentences = [
        "Gross sales including tax in September 2026 were USD 31.6M.",
        "The total gross sales (tax-inclusive) for September 2026 amounted to USD 31.6M.",
        "USD 31.6M was the gross sales figure for September 2026, tax-inclusive.",
        "That is USD 3.9M more than net sales of USD 27.7M.",
    ]
    cites = [[(0, "gross")], [(0, "gross")], [(0, "gross")], [(0, "net")]]
    kept, kept_cites = an.drop_repeats(sentences, cites)
    assert kept == [sentences[0], sentences[3]]
    assert kept_cites == [[(0, "gross")], [(0, "net")]]


def test_a_year_range_planned_as_its_two_ends_is_one_span() -> None:
    # The live model plans "from 2024 to 2026" as the two end years only.
    question = "How did yearly sales change from 2024 to 2026?"
    ends = planned({"measures": ["net_sales"], "periods": {"each": ["2024", "2026"]}}, question)
    first, cutoff = date(2024, 7, 1), date(2026, 9, 30)
    spanned = ReportWorkflow._years_as_span(ends, first, cutoff, question)
    assert spanned.time_dim == "year" and len(spanned.periods) == 1
    assert (spanned.periods[0].start, spanned.periods[0].end) == (
        date(2024, 1, 1),
        date(2026, 12, 31),
    )
    dashed = "Yearly net sales 2024-2026"
    assert ReportWorkflow._years_as_span(ends, first, cutoff, dashed).time_dim == "year"
    # Two years compared without a range keep the comparison (and its refusal).
    two = "Compare 2024 and 2026 sales"
    assert ReportWorkflow._years_as_span(ends, first, cutoff, two) is ends
    assert ReportWorkflow._years_as_span(ends, first, cutoff) is ends
