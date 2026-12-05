"""Comparisons, averages and stated amounts: calculated from verified rows, not by the model."""

from __future__ import annotations

import json
from decimal import Decimal
from typing import Any

import pytest

from app.chat.arabic import calculated_summary, period_unavailable, sales_summary
from app.reporting.asked import (
    Asked,
    Claim,
    Form,
    Section,
    amounts,
    calculated_sentences,
    read_fixed,
)
from app.reporting.contracts import SalesReportIntent
from app.reporting.prompts import MAX_SUMMARY_SENTENCES, MalformedOutput, parse_sentences
from app.reporting.router import next_to, written_period


def section(period: str, orders: int, net: str, gross: str) -> Section:
    found = written_period(period)
    assert found is not None
    intent = SalesReportIntent(
        report_key="sales.fulfilled",
        period=found,
        date_basis="order_date",
        included_statuses=("FULFILLED",),
        currency="USD",
    )
    tax = str(Decimal(gross) - Decimal(net))
    row: dict[str, Any] = {"order_count": orders, "net_sales": net, "tax_amount": tax}
    return Section(intent, {**row, "gross_sales": gross}, "e", "sha")


Q1 = section("Q1 2026", 4, "100.00", "114.00")
Q3 = section("Q3 2025", 3, "80.00", "91.20")
YEAR = section("2025", 12, "100.00", "114.00")


def text(form: Form, claim: Claim | None, *sections: Section) -> str:
    return " ".join(s for s, _ in calculated_sentences(form, claim, sections))


def test_a_comparison_names_the_higher_period_whatever_the_order() -> None:
    higher = "higher in Q1 2026 than in Q3 2025, by USD 20.00 (25.0% more): USD 100.00 against"
    assert higher in text("compare", None, Q1, Q3)
    assert higher in text("compare", None, Q3, Q1)
    assert "not equally long" not in text("compare", None, Q1, Q3)
    same = text("compare", None, Q1, YEAR)
    assert "were the same in Q1 2026 and 2025: USD 100.00" in same
    assert "not equally long: 3 and 12 months" in same


def test_an_average_is_rounded_to_the_cent_and_says_so() -> None:
    said = text("average", None, Q3)
    assert "worth USD 26.67 without tax, or USD 30.40 with tax (rounded to the cent)" in said
    assert "net sales of USD 80.00 divided by 3 orders" in said


@pytest.mark.parametrize(
    ("written", "value", "step"),
    [
        ("90 million", "90000000", "1000000"),
        ("33.3m", "33300000", "100000"),
        ("2,500", "2500", "100"),
        ("80,934,385", "80934385", "1"),
        ("80934385.00", "80934385.00", "0.01"),
        ("5k", "5000", "1000"),
        # Scale words typed with a slip.
        ("100 milion", "100000000", "1000000"),
        ("2 millon", "2000000", "1000000"),
        ("1.5 bilion", "1500000000", "100000000"),
        ("500 thousnd", "500000", "1000"),
    ],
)
def test_an_amount_keeps_the_precision_it_was_written_with(
    written: str, value: str, step: str
) -> None:
    (found,) = amounts(f"we sold {written}, right?")
    assert (found.value, found.step) == (Decimal(value), Decimal(step))


def test_percentages_and_quarters_are_not_amounts() -> None:
    assert amounts("Q1 grew 20% and v2 too") == []


@pytest.mark.parametrize(
    ("claim", "said"),
    [
        ("Were fulfilled sales 100 in Q1 2026?", "Yes. Net sales (without tax) in Q1 2026 were"),
        ("Were fulfilled sales 114 in Q1 2026?", "Yes. Gross sales (with tax) in Q1 2026 were"),
        ("Were net fulfilled sales 114 in Q1 2026?", "No. Net sales (without tax) in Q1 2026"),
        ("Were fulfilled sales 90 in Q1 2026?", "USD 100.00, not 90: USD 10.00 more."),
        ("Were gross fulfilled sales 120 in Q1 2026?", "USD 114.00, not 120: USD 6.00 less."),
        ("Were there 4 fulfilled orders in Q1 2026?", "Yes. There were 4 fulfilled orders"),
        ("Were there 5 fulfilled orders in Q1 2026?", "No. There were 4 fulfilled orders"),
    ],
)
def test_a_stated_amount_is_confirmed_or_corrected(claim: str, said: str) -> None:
    asked = read_fixed(claim)
    assert asked is not None and asked.claim is not None
    assert asked.question() == claim
    assert said in text("check", asked.claim, Q1)


@pytest.mark.parametrize(
    ("claim", "said"),
    [
        # Round 4: "was it over 5 million?" was answered "No ... not 5 million: more".
        ("Were fulfilled sales over 90 in Q1 2026?", "Yes. Net sales (without tax) in Q1 2026"),
        ("Were fulfilled sales over 90 in Q1 2026?", "USD 100.00: USD 10.00 above 90."),
        ("Were fulfilled sales over 110 in Q1 2026?", "No. Net sales (without tax) in Q1 2026"),
        ("Were gross fulfilled sales over 110 in Q1 2026?", "Yes. Gross sales (with tax)"),
        ("Were fulfilled sales under 110 in Q1 2026?", "Yes. Net sales"),
        ("Were fulfilled sales under 90 in Q1 2026?", "No. Net sales"),
        (
            "Were fulfilled sales over 100 in Q1 2026?",
            "No. Net sales (without tax) in Q1 2026 were",
        ),
        ("Were there over 3 fulfilled orders in Q1 2026?", "Yes. There were 4 fulfilled orders"),
        ("Were there under 3 fulfilled orders in Q1 2026?", "No. There were 4 fulfilled orders"),
    ],
)
def test_a_limit_is_checked_as_above_or_below(claim: str, said: str) -> None:
    asked = read_fixed(claim)
    assert asked is not None and asked.claim is not None
    assert asked.question() == claim
    assert said in text("check", asked.claim, Q1)


def test_the_arabic_limit_answer_says_above_or_below() -> None:
    asked = read_fixed("Were fulfilled sales over 90 in Q1 2026?")
    assert asked and asked.claim
    said = calculated_summary("check", asked.claim, [Q1])
    assert said and said.startswith("نعم،") and "أعلى من" in said and "وليس" not in said


def test_fixed_questions_are_read_back_exactly() -> None:
    for asked in (
        Asked("total", ("the latest full quarter",)),
        Asked("compare", ("Q1 2026", "2025")),
        Asked("average", ("January to June 2026",)),
    ):
        assert read_fixed(asked.question()) == asked
    assert read_fixed("What were fulfilled sales by region in Q1 2026?") is None


def test_the_period_beside_another_one() -> None:
    for period, step, label in (
        ("Q1 2026", -1, "Q4 2025"),
        ("Q4 2025", 1, "Q1 2026"),
        ("January 2026", -1, "December 2025"),
        ("2025", 1, "2026"),
    ):
        found = written_period(period)
        beside = next_to(found, step) if found else None  # type: ignore[arg-type]
        assert beside and beside.label == label
    half = written_period("January to June 2026")
    assert half and next_to(half, 1) is None


def test_the_arabic_answers_hold_the_same_figures() -> None:
    compared = calculated_summary("compare", None, [Q1, Q3])
    assert compared and "الربع الأول من 2026 أعلى منه في الربع الثالث من 2025" in compared
    assert "USD 20.00" in compared
    average = calculated_summary("average", None, [Q3])
    assert average and "USD 26.67" in average
    (claim,) = amounts("90")
    wrong = calculated_summary("check", claim, [Q1])
    assert wrong and wrong.startswith("لا،") and "USD 100.00" in wrong
    assert calculated_summary("total", None, [Q1]) is None
    shown = dict.fromkeys(("order_count", "net_sales", "tax_amount", "gross_sales"), "1")
    assert "عام 2025" in sales_summary(YEAR.intent.period, shown)
    half = written_period("January to June 2026")
    reference = Q1.intent.period.end
    assert half and "من يناير إلى يونيو 2026" in period_unavailable(
        half, Q1.intent.period, reference, part=True
    )


def test_a_summary_of_one_sentence_per_figure_is_not_thrown_away() -> None:
    def summary(count: int) -> str:
        return json.dumps({"sentences": [{"text": "x", "cites": ["net_sales"]}] * count})

    assert len(parse_sentences(summary(4))) == 4
    with pytest.raises(MalformedOutput):
        parse_sentences(summary(MAX_SUMMARY_SENTENCES + 1))


NOVEMBER = section("November 2025", 41, "12345678.90", "14074073.95")


def test_a_best_month_question_says_the_report_cannot_rank_then_gives_the_total() -> None:
    sentences = calculated_sentences("unranked", None, [NOVEMBER])
    assert sentences == [
        (
            "The sales report can\u2019t rank months, so I can\u2019t say whether November 2025 "
            "was the best month.",
            [],
        ),
        (
            "Net sales (without tax) in November 2025 were USD 12,345,678.90, or "
            "USD 14,074,073.95 with tax, from 41 fulfilled orders.",
            [(0, "net_sales"), (0, "gross_sales"), (0, "order_count")],
        ),
    ]
    assert not any(s.startswith(("Yes", "No")) for s, _ in sentences)
    assert read_fixed("Was November 2025 the best month for fulfilled sales?") == Asked(
        "unranked", ("November 2025",)
    )
    assert Asked("unranked", ("November 2025",)).question() == (
        "Was November 2025 the best month for fulfilled sales?"
    )
    arabic = calculated_summary("unranked", None, [NOVEMBER])
    assert arabic is not None and "12,345,678.90" in arabic and "14,074,073.95" in arabic
