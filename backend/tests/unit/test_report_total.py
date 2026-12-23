"""Which amount is a report's own sales total (plan PR 7, review of PR 125): signs, changes,
other periods, scaled figures and tables. Whatever is not certain is not stated by rule."""

from __future__ import annotations

import re
import uuid
from datetime import date
from decimal import Decimal
from typing import Any

import pytest

from app.documents import checked, named_report, report_total
from app.documents.checked import Plan, Scan, Source, Unread
from app.reporting.router import extract_periods

TODAY = date(2026, 12, 23)
TITLE = "NileTech Sales Report Q3 2026"
ASKED = "What was total revenue in the Q3 2026 sales report?"


def source(title: str, text: str, **kw: Any) -> Source:
    return Source(uuid.uuid4(), title, 1, 1, text, "sha", **kw)


def plan(question: str, *sources: Source, unread: tuple[Unread, ...] = ()) -> Plan:
    ask = named_report.asked(question)
    assert ask is not None
    found = named_report.plan(ask, Scan(sources, unread), TODAY, question, "NileTech")
    assert found is not None
    for statement in found.statements:
        sentence = {"text": statement.text, "facts": list(statement.facts), "worked": []}
        assert checked.problem(sentence, [s.quote for s in statement.spans]) is None
    return found


def answer(body: str, question: str = ASKED) -> str | None:
    """What the rules say of a report with this body, or None when they leave the question
    to the ordinary answer over that report only."""

    report = source(TITLE, f"# {TITLE}\n\n{body}\n")
    found = plan(question, report)
    if found.only:
        assert found.only == (report.document_id,) and not found.statements
        return None
    return " ".join(s.text for s in found.statements)


STATED = [
    # The six cases of the review that do state a total, with the sign kept as written.
    ("Total revenue was -$125,000.00.", "-$125,000.00"),
    ("Total revenue was $-125,000.00.", "$-125,000.00"),
    ("Total revenue was \u2212$125,000.00.", "\u2212$125,000.00"),
    ("Total revenue: ($125,000.00)", "($125,000.00)"),
    ("| Metric | Value |\n|---|---|\n| Total revenue | ($125,000.00) |", "($125,000.00)"),
    # A total beside a change, a comparison or a target.
    ("Total revenue was $125,000.00.", "$125,000.00"),
    ("Total revenue was $125,000.00. Revenue increased by $500,000.", "$125,000.00"),
    ("Revenue increased to $500,000.00 from $400,000.00.", "$500,000.00"),
    (
        "Total sales for the quarter were $5,100,000.00, up from $4,000,000.00 in Q3 2025.",
        "$5,100,000.00",
    ),
    (
        "Total revenue in Q3 2026 was $125,000.00, compared with $110,000.00 in Q2 2026.",
        "$125,000.00",
    ),
    ("In Q3 2026, total revenue was $125,000.00.", "$125,000.00"),
    ("Total revenue: $125,000.00 (Q3 2026)", "$125,000.00"),
    ("Total revenue for the third quarter of 2026 was **$125,000.00**.", "$125,000.00"),
    ("Total revenue: $125,000.00\nOrders: 97", "$125,000.00"),
    # The column of the report's own period, not the one of last year.
    (
        "| Metric | Q3 2026 | Q3 2025 |\n|---|---|---|\n| Total revenue | $125,000.00 | $110,000.00 |",
        "$125,000.00",
    ),
    # A rounded figure repeats the exact one.
    ("Total revenue was $119,354,905.00, or about $119.4 million.", "$119,354,905.00"),
    ("Total revenue was $119,354,905.00.\n\nTotal revenue was $119.4 million.", "$119,354,905.00"),
]


@pytest.mark.parametrize(("body", "amount"), STATED)
def test_the_total_is_stated_as_the_report_writes_it(body: str, amount: str) -> None:
    text = answer(body)
    assert text is not None and f" of {amount} for Q3 2026" in text
    negative = amount[0] in "-\u2212(" or amount.startswith("$-")
    assert ("a negative amount" in text) == negative


CHANGES = [
    "Revenue fell by $125,000.00.",
    "Revenue increased by $500,000.",
    "Revenue was up $125,000.00.",
    "Total revenue changed: $125,000.00",
    "The total revenue variance was $125,000.00.",
    "Total revenue was $125,000.00 below target.",
    "Total revenue lost was $125,000.00.",
]
OTHER_PERIODS = [
    "Revenue was $125,000.00 last year.",
    "Total revenue was $125,000.00\nlast year.",
    "Last year's total revenue was $125,000.00.",
    "Total revenue was $125,000.00, last year's figure.",
    "Total revenue was $110,000.00 in Q3 2025.",
    "Total revenue was $110,000.00 in Q3 2025 and $125,000.00 in Q3 2026.",
    "Total revenue was $125,000.00 and $110,000.00 in Q3 2026 and Q3 2025 respectively.",
    "Total revenue year to date was $125,000.00.",
    "Total revenue in 2026 was $125,000.00.",
    "Total revenue in July was $125,000.00.",
    "Total revenue for the year was $125,000.00.",
    "## Prior year\n\nTotal revenue: $125,000.00",
    "Prior year:\nTotal revenue: $125,000.00",
    "| Metric | Q3 2025 | Change |\n|---|---|---|\n| Total revenue | $125,000.00 | $5,000.00 |",
    "| | Q2 2026 |\n|---|---|\n| Total revenue | $125,000.00 |",
]
SCALED = [
    "Total revenue was $119.35M.",
    "Total revenue was $119.4 million.",
    "Total revenue was $125,000.00 million.",
    "Amounts in thousands of USD.\n\nTotal revenue: $125,000.00",
    "Total revenue (USD '000): $125,000.00",
    "Total revenue was $119,354,905.00.\n\nTotal revenue was $125 million.",
]
OTHER_MEASURES = [
    "Gulf revenue was $125,000.00.",
    "In the Gulf, total revenue was $125,000.00.",
    "Total revenue was $125,000.00 in the Gulf.",
    "## Revenue by region\n\n| Region | Q3 total |\n|---|---|\n| Total revenue | $5,000.00 |",
    "Deferred revenue was $125,000.00.",
    "Recurring revenue: $125,000.00",
    "Cost of revenue was $125,000.00.",
    "Total revenue was $125,000.00 per order.",
    "Total revenue target: $125,000.00",
    "| Metric | Target |\n|---|---|\n| Total revenue | $125,000.00 |",
    "Total revenue is expected to reach $125,000.00.",
]
UNCERTAIN = [
    "Total revenue was not $125,000.00.",
    "Total revenue was about $125,000.00.",
    "Total revenue was over $125,000.00.",
    "Total revenue - $125,000.00",  # a dash or a minus?
    "Total revenue ($125,000.00)",  # an aside or a negative?
    "Total revenue: $125,000.00 $110,000.00",
    "Total revenue was $125,000.00. Total revenue was $126,000.00.",
    "Total revenue was -$125,000.00. Total revenue was $125,000.00.",
    "Gross sales were $6,000.00. Net sales were $5,000.00.",
]


@pytest.mark.parametrize("body", [*CHANGES, *OTHER_PERIODS, *SCALED, *OTHER_MEASURES, *UNCERTAIN])
def test_an_uncertain_amount_is_left_to_the_ordinary_answer(body: str) -> None:
    assert answer(body) is None


@pytest.mark.parametrize(
    ("body", "asked", "expected"),
    [
        ("Gross sales were $6,000.00. Net sales were $5,000.00.", "net sales", "$5,000.00"),
        ("Gross sales were $6,000.00. Net sales were $5,000.00.", "gross sales", "$6,000.00"),
        ("Gross sales were $6,000.00.", "net sales", None),
        ("Net sales were $5,000.00.", "gross sales", None),
        # The report names the measure, but not in a sentence that is certain.
        ("Total sales were $6,000.00. Net sales fell by $5,000.00.", "net sales", None),
    ],
)
def test_the_measure_asked_is_the_measure_stated(
    body: str, asked: str, expected: str | None
) -> None:
    text = answer(body, f"What were {asked} in the Q3 2026 sales report?")
    assert text is None if expected is None else expected in (text or "")


# -- the shared reader and check of amounts -------------------------------------------------


@pytest.mark.parametrize(
    ("written", "value"),
    [
        ("$125,000.00", "125000"),
        ("-$125,000.00", "-125000"),
        ("$-125,000.00", "-125000"),
        ("\u2212USD 5,000", "-5000"),
        ("-5,000 USD", "-5000"),
        ("$119.35M", "119350000"),
        ("$82.2 million", "82200000"),
        ("$3k", "3000"),
        ("US$ 5.00", "5"),
    ],
)
def test_an_amount_is_read_whole_with_its_sign_and_scale(written: str, value: str) -> None:
    (found,) = checked.AMOUNT.finditer(f"It was {written} then.")
    assert found.group(0) == written
    assert checked.money(written)[0] == Decimal(value)


def test_an_amount_that_is_not_whole_is_none() -> None:
    for text in ("$1.234.567,89", "--$5"):
        assert not checked.AMOUNT.findall(text), text
    assert checked.AMOUNT.findall("$1,000-$2,000") == ["$1,000", "$2,000"]  # a range


@pytest.mark.parametrize(
    ("said", "quote", "wrong"),
    [
        ("The total is $125,000.00.", "Total revenue was -$125,000.00.", True),
        ("The total is -$125,000.00.", "Total revenue was -$125,000.00.", False),
        ("The total is $125,000.00.", "| Total | ($125,000.00) |", True),
        ("The total is ($125,000.00).", "| Total | ($125,000.00) |", False),
        ("The total is -$125,000.00.", "Revenue: ($125,000.00)", False),
        ("The total is $119.35.", "Total revenue was $119.35M.", True),
        ("The total is $119,350,000.00.", "Total revenue was $119.35M.", False),
        ("The total is USD 5.", "| USD | -5 |", True),
        ("The limit is USD 25.", "the limit (USD 25) applies", False),
    ],
)
def test_a_planned_sentence_keeps_the_sign_and_the_scale(
    said: str, quote: str, wrong: bool
) -> None:
    sentence = {"text": said, "facts": [], "worked": []}
    assert (checked.problem(sentence, [quote]) is not None) == wrong


@pytest.mark.parametrize(
    ("said", "quote"),
    [
        ("Total revenue was $125,000.00.", "Revenue fell by $125,000.00."),
        ("Total revenue was $125,000.00.", "Total revenue was -$125,000.00."),
        ("Total revenue was $125,000.00.", "Total revenue: ($125,000.00)"),
        ("Total revenue was $125,000.00.", "Revenue was $125,000.00 last year."),
        ("Q3 2026 revenue was $110,000.00.", "Total revenue was $110,000.00 in Q3 2025."),
        ("Revenue was $500,000.", "Revenue increased by $500,000."),
    ],
)
def test_a_models_sentence_may_not_turn_these_into_the_total(said: str, quote: str) -> None:
    assert report_total.misread(said, quote) is not None


@pytest.mark.parametrize(
    ("said", "quote"),
    [
        ("Total revenue was $125,000.00.", "Total revenue was $125,000.00."),
        ("Revenue fell by $125,000.00.", "Revenue fell by $125,000.00."),
        ("Revenue was -$125,000.00.", "Total revenue was -$125,000.00."),
        ("Revenue was negative, at $125,000.00.", "Total revenue was -$125,000.00."),
        ("Revenue last year was $125,000.00.", "Revenue was $125,000.00 last year."),
        ("In Q3 2025 revenue was $110,000.00.", "Total revenue was $110,000.00 in Q3 2025."),
        ("The Gulf target is $5,000.00.", "The target fell to $5,000.00."),
    ],
)
def test_a_models_faithful_sentence_passes(said: str, quote: str) -> None:
    assert report_total.misread(said, quote) is None


# -- editions that were not read ------------------------------------------------------------

BODY = f"# {TITLE}\n\nTotal revenue was $125,000.00.\n"
REPORT = source(TITLE, BODY)


def missed(*titles: str, **kw: Any) -> tuple[Unread, ...]:
    return tuple(Unread(uuid.uuid4(), title, 1, **kw) for title in titles)


@pytest.mark.parametrize(
    "title",
    [
        TITLE,  # the same name: another copy, perhaps with another figure
        f"{TITLE} v2",
        f"{TITLE} (corrected)",
        "NileTech_Sales_Report_Q3_2026_restated",
        "Quarterly sales report",  # its period is not in the title, so it may be this one
    ],
)
def test_no_edition_is_called_the_one_in_force_when_another_was_not_read(title: str) -> None:
    (left_out,) = missed(title)
    found = plan(ASKED, REPORT, unread=(left_out,))
    assert not found.statements and not found.only and found.refusal is not None
    assert found.refusal[1] == "report_scan_incomplete"
    assert "$" not in found.refusal[2][0] and title not in found.refusal[2][0]
    assert left_out in found.consulted


@pytest.mark.parametrize(
    ("title", "bound"),
    [
        ("NileTech Sales Report Q2 2026", False),
        (f"{TITLE} (draft)", False),
        (f"{TITLE} superseded", False),
        ("NileTech Sales Q3 2026 order lines", True),  # an extract of the register
        (f"{TITLE} board copy", False),  # another report, which the answer names as unused
    ],
)
def test_an_unread_document_that_cannot_be_this_report_changes_nothing(
    title: str, bound: bool
) -> None:
    found = plan(ASKED, REPORT, unread=missed(title, dataset_bound=bound))
    assert found.refusal is None and "$125,000.00" in found.statements[0].text


def test_the_latest_report_is_named_only_when_no_newer_one_was_left_out() -> None:
    question = "What was total revenue in the latest quarterly sales report?"
    older, newer = missed("NileTech Sales Report Q1 2025", "NileTech Sales Report Q4 2026")
    assert "$125,000.00" in plan(question, REPORT, unread=(older,)).statements[0].text
    refused = plan(question, REPORT, unread=(older, newer))
    assert refused.refusal is not None and refused.refusal[1] == "report_scan_incomplete"


def test_a_version_that_was_asked_for_is_not_doubted_for_another_one() -> None:
    second = source(f"{TITLE} v2", BODY)
    question = "What was total revenue in the Q3 2026 sales report v2?"
    assert plan(question, second, unread=missed(f"{TITLE} v3")).statements
    assert plan(question, second, unread=missed(f"{TITLE} v2")).refusal is not None


def test_another_question_about_the_report_says_that_not_all_was_read() -> None:
    (left_out,) = missed(f"{TITLE} v2")
    found = plan("What does the Q3 2026 sales report say about hiring?", REPORT, unread=(left_out,))
    assert set(found.only) == {REPORT.document_id, left_out.document_id}
    assert found.gaps == (named_report.NOT_ALL_READ,) and left_out in found.consulted


def test_one_long_report_and_no_other_is_searched_and_said_to_be_read_in_part() -> None:
    (long,) = missed(TITLE)
    found = plan(ASKED, unread=(long,))
    assert found.only == (long.document_id,) and found.gaps == (named_report.NOT_ALL_READ,)


def test_the_newest_reports_are_read_first() -> None:
    names = [f"NileTech Sales Report Q{q} {y}" for y in (2024, 2025) for q in (1, 2, 3, 4)]
    titles = {uuid.uuid4(): n for n in [*names, "NileTech Sales Report", f"{names[-1]} v2"]}
    ask = named_report.asked("What was revenue in the latest quarterly sales report?")
    assert ask is not None
    order = [titles[i] for i in named_report.candidates(ask, titles, "NileTech")]
    assert order[:3] == ["NileTech Sales Report", f"{names[-1]} v2", names[-1]]
    assert order[-1] == names[0]


# -- beside the register --------------------------------------------------------------------


def stated(amount: str, label: str = "total revenue") -> checked.Stated:
    period = extract_periods("Q3 2026")[0]
    return checked.Stated(amount, label, period)


def test_the_comparison_gives_the_difference_and_its_direction() -> None:
    report = stated("$119,354,905.00")
    lower, definition = named_report.compared(report, Decimal("94086051.00"), "USD")
    assert "USD 94,086,051.00 for Q3 2026" in lower[0] and "does not match" in lower[0]
    assert "USD 25,268,854.00 lower" in lower[0] and "أقل" in lower[1]
    assert "total revenue" in definition[0]
    higher = named_report.compared(stated("$5.00", "net sales"), Decimal("7.50"), "USD")
    assert len(higher) == 1 and "USD 2.50 higher" in higher[0][0]
    (same,) = named_report.compared(report, Decimal("119354905"), "USD")
    assert "the same amount" in same[0] and "مطابق" in same[1]


def test_a_negative_report_figure_is_compared_with_its_sign() -> None:
    said = named_report.compared(stated("($5.00)"), Decimal("5.00"), "USD")
    assert "does not match" in said[0][0] and "USD 10.00 higher" in said[0][0]


def test_amounts_in_two_currencies_and_gross_sales_are_not_compared() -> None:
    assert named_report.compared(stated("EUR 5.00"), Decimal("5.00"), "USD") == []
    assert not named_report.comparable(stated("$5.00", "gross sales"))
    assert named_report.comparable(stated("$5.00", "net sales"))


def test_the_limitation_names_no_figure_and_no_reason() -> None:
    english, arabic = named_report.not_compared(stated("$5.00").period)
    assert not re.search(r"\$|USD|permission|access|data", english)
    assert "What were net sales in Q3 2026?" in english and "Q3 2026" in arabic
