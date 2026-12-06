"""Sales for exact days: "fulfilled sales from 3 Feb to 17 Mar 2026".

The report used to read only whole months and quarters, so "17 Mar 2026" was taken for all
of March and the answer showed a different period than the one asked, still labelled
verified. Day-level dates are now read by rule, before months and quarters; the query, the
title, the comparison text and the checks all use the exact days, and a day whose year is
not known is clarified instead of answered for some other period.
"""

from __future__ import annotations

import json
import uuid
from datetime import date
from typing import Any

import pytest

from app.api.reports import _choose, _read
from app.chat.arabic import _period_name
from app.chat.translation import check_translation
from app.reporting.asked import Section, calculated_sentences
from app.reporting.claims import check_sentence
from app.reporting.contracts import ReportProfile, SalesReportIntent
from app.reporting.model_client import FakeModelClient
from app.reporting.router import (
    _year_earlier,
    day_period,
    extract_periods,
    has_undated_days,
    next_to,
    route,
    written_period,
)

PROFILE = ReportProfile(
    report_key="sales.fulfilled",
    resource_id=uuid.uuid4(),
    version=1,
    title="Fulfilled sales",
    currency="USD",
    date_basis="order_date",
    included_statuses=("FULFILLED",),
    status_domain=("FULFILLED", "PENDING", "CANCELLED"),
    net_measure="subtotal",
    tax_measure="tax",
    gross_measure="total",
    tax_treatment="net sales are tax-exclusive; gross = net + tax",
    periods=("quarter", "month"),
    fiscal_year_start_month=1,
)
D = date


@pytest.mark.parametrize(
    ("typed", "start", "end", "label"),
    [
        (
            "fulfilled sales from 3 Feb to 17 Mar 2026",
            D(2026, 2, 3),
            D(2026, 3, 17),
            "3 February to 17 March 2026",
        ),
        (
            "sales between 3 Feb and 17 Mar 2026",
            D(2026, 2, 3),
            D(2026, 3, 17),
            "3 February to 17 March 2026",
        ),
        ("sales 3-17 March 2026", D(2026, 3, 3), D(2026, 3, 17), "3 to 17 March 2026"),
        ("sales 3–17 March 2026", D(2026, 3, 3), D(2026, 3, 17), "3 to 17 March 2026"),  # noqa: RUF001
        ("sales March 3 to 17, 2026", D(2026, 3, 3), D(2026, 3, 17), "3 to 17 March 2026"),
        ("orders on 2026-02-03", D(2026, 2, 3), D(2026, 2, 3), "3 February 2026"),
        ("sales on March 5th, 2026", D(2026, 3, 5), D(2026, 3, 5), "5 March 2026"),
        ("sales 1st of March 2026", D(2026, 3, 1), D(2026, 3, 1), "1 March 2026"),
        (
            "sales from Dec 28 to Jan 3 2026",
            D(2025, 12, 28),
            D(2026, 1, 3),
            "28 December 2025 to 3 January 2026",
        ),
        (
            "sales 28 December 2025 through 3 January 2026",
            D(2025, 12, 28),
            D(2026, 1, 3),
            "28 December 2025 to 3 January 2026",
        ),
    ],
)
def test_day_ranges_are_read_exactly(typed: str, start: date, end: date, label: str) -> None:
    (period,) = extract_periods(typed)
    assert (period.kind, period.start, period.end, period.label) == ("days", start, end, label)
    # The label reads back as the same period (the fixed question is written with it).
    assert written_period(label) == period


@pytest.mark.parametrize(
    ("typed", "kind", "label"),
    [
        ("sales 1 Jan to 31 Mar 2026", "quarter", "Q1 2026"),
        ("sales 1 March to 31 March 2026", "month", "March 2026"),
        ("sales 1 Jan to 31 May 2026", "range", "January to May 2026"),
    ],
)
def test_whole_months_written_as_days_keep_their_usual_name(
    typed: str, kind: str, label: str
) -> None:
    (period,) = extract_periods(typed)
    assert (period.kind, period.label) == (kind, label)


@pytest.mark.parametrize(
    "typed",
    [
        "fulfilled sales from 3 Feb to 17 Mar 2026",
        "sales 17 Mar 2026",
        "sales between 3 Feb and 17 Mar 2026",
    ],
)
def test_a_day_is_never_taken_for_its_whole_month(typed: str) -> None:
    periods = extract_periods(typed)
    assert periods and all(p.kind == "days" for p in periods)
    decision = route(typed, PROFILE)
    assert decision.kind == "sales_report" and decision.intent is not None
    assert decision.intent.period.kind == "days"
    assert decision.intent.period.label != "March 2026"


@pytest.mark.parametrize(
    "typed",
    [
        "sales on 5 March",  # no year anywhere
        "sales from 3 Feb to 17 Mar",
        "sales march 5",
        "sales on 30 February 2026",  # not a real date
        "sales from 3 Feb to 17 Mar, in 2026 or 2027",  # two years: which one?
    ],
)
def test_a_day_without_a_certain_year_is_clarified_not_answered(typed: str) -> None:
    assert has_undated_days(typed)
    assert route(typed, PROFILE).kind == "clarify"


@pytest.mark.parametrize(
    ("typed", "label"),
    [
        ("did we pass 4 milion in march 25 or not", None),  # March 2025, as the chat reads it
        ("march 26 sales pls", None),
        ("sales in March 2026", "March 2026"),
        ("Q1 2026 sales summary", "Q1 2026"),
    ],
)
def test_months_quarters_and_two_digit_years_are_unchanged(typed: str, label: str | None) -> None:
    assert not has_undated_days(typed)
    assert [p.label for p in extract_periods(typed)] == ([label] if label else [])


def test_a_year_earlier_and_the_period_beside_days() -> None:
    days = day_period(D(2026, 2, 3), D(2026, 3, 17))
    earlier = _year_earlier(days)
    assert earlier is not None
    assert (earlier.start, earlier.end) == (D(2025, 2, 3), D(2025, 3, 17))
    leap = _year_earlier(day_period(D(2024, 2, 29), D(2024, 3, 1)))
    assert leap is not None and leap.start == D(2023, 2, 28)
    assert next_to(days, -1) is None and next_to(days, 1) is None  # no fixed "next"


# -- the chat: whatever the model reads, the rules read the days --------------------------


def says(**fields: Any) -> str:
    base = {"about": "sales", "follow_up": False, "parts": None, "claim": None, "want": "total"}
    return json.dumps({**base, "periods": [], "question": "", **fields})


def ask(typed: str, output: str) -> tuple[str, str]:
    read = _read(FakeModelClient({"understand": [output]}), typed, False, ())
    chosen, asked, _ = _choose(typed, read, None)
    return chosen.route, asked


@pytest.mark.parametrize(
    "periods",
    [
        [],  # the model's instructions: no whole months named
        ["March 2026"],  # the reading that used to win: the month of the end date
        ["February to March 2026"],
    ],
)
def test_the_chat_asks_for_the_exact_days(periods: list[str]) -> None:
    typed = "fulfilled sales from 3 Feb to 17 Mar 2026"
    handler, asked = ask(typed, says(periods=periods, question="What were fulfilled sales?"))
    assert handler == "report"
    assert asked == "What were fulfilled sales in 3 February to 17 March 2026?"
    decision = route(asked, PROFILE)
    assert decision.kind == "sales_report" and decision.intent is not None
    period = decision.intent.period
    assert (period.start, period.end) == (D(2026, 2, 3), D(2026, 3, 17))


def test_a_comparison_of_two_day_ranges() -> None:
    typed = "compare sales 1-15 March 2026 with 1-15 April 2026"
    handler, asked = ask(typed, says(want="compare", periods=["March 2026", "April 2026"]))
    assert handler == "report"
    assert asked == (
        "What were fulfilled sales in 1 to 15 March 2026 compared with 1 to 15 April 2026?"
    )
    decision = route(asked, PROFILE)
    assert decision.kind == "sales_report" and decision.compared is not None


def test_an_amount_to_check_for_days() -> None:
    typed = "were sales over 5 million from 3 Feb to 17 Mar 2026"
    handler, asked = ask(typed, says(want="check", claim="over 5 million", periods=[]))
    assert handler == "report"
    assert asked == "Were fulfilled sales over 5 million in 3 February to 17 March 2026?"


# -- the answer's own checks and wording -------------------------------------------------


def intent(period_text: str) -> SalesReportIntent:
    period = written_period(period_text)
    assert period is not None
    return SalesReportIntent(
        report_key="sales.fulfilled",
        period=period,
        date_basis="order_date",
        included_statuses=("FULFILLED",),
        currency="USD",
    )


ROW = {"order_count": 97, "net_sales": "100.00", "tax_amount": "14.00", "gross_sales": "114.00"}


@pytest.mark.parametrize(
    ("period_text", "sentence"),
    [
        ("3 February to 17 March 2026", "From 3 February to 17 March 2026, there were 97 orders."),
        ("3 to 17 March 2026", "From 3 to 17 March 2026, there were 97 orders."),
        ("3 to 17 March 2026", "From March 3-17, 2026, there were 97 orders."),
        ("5 March 2026", "On March 5th, 2026, there were 97 orders."),
    ],
)
def test_the_dates_in_a_summary_are_not_taken_for_figures(period_text: str, sentence: str) -> None:
    checked = check_sentence(
        0, {"text": sentence, "cites": ["order_count"]}, ROW, intent(period_text)
    )
    assert checked.failures == []
    assert checked.matched == {"97": "order_count"}


def test_an_invented_figure_beside_the_dates_is_still_caught() -> None:
    sentence = "From 3 February to 17 March 2026, there were 98 orders."
    checked = check_sentence(
        0, {"text": sentence, "cites": ["order_count"]}, ROW, intent("3 February to 17 March 2026")
    )
    assert "figure_not_in_evidence" in checked.failures


def section(period_text: str, net: str) -> Section:
    row = {"order_count": 10, "net_sales": net, "tax_amount": "0.00", "gross_sales": net}
    return Section(intent(period_text), row, "e", "sha")


def test_comparing_day_ranges_counts_days_not_months() -> None:
    a, b = section("1 to 15 March 2026", "100.00"), section("1 to 20 April 2026", "90.00")
    said = " ".join(s for s, _ in calculated_sentences("compare", None, (a, b)))
    assert "not equally long: 15 and 20 days" in said
    same = section("1 to 15 April 2026", "90.00")
    said = " ".join(s for s, _ in calculated_sentences("compare", None, (a, same)))
    assert "not equally long" not in said


def test_arabic_names_the_days() -> None:
    assert _period_name(day_period(D(2026, 2, 3), D(2026, 3, 17))) == (
        "الفترة من 3 فبراير إلى 17 مارس 2026"
    )
    assert _period_name(day_period(D(2025, 12, 28), D(2026, 1, 3))) == (
        "الفترة من 28 ديسمبر 2025 إلى 3 يناير 2026"
    )
    assert _period_name(day_period(D(2026, 3, 5), D(2026, 3, 5))) == "يوم 5 مارس 2026"


def test_an_arabic_day_range_translation_keeps_its_months() -> None:
    original = "كم كانت المبيعات من 3 فبراير إلى 17 مارس 2026؟"
    assert check_translation(original, "What were sales from 3 February to 17 March 2026?") is None
    assert (
        check_translation(original, "What were sales from 3 February to 17 April 2026?")
        == "period_changed"
    )
