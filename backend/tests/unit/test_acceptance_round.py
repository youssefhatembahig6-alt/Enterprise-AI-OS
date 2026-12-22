"""Fixes from the 7 December desktop acceptance test: plans that keep what was asked, and
summary checks that catch "grew the most" and "the largest monthly increase"."""

from __future__ import annotations

import json
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

from app.documents.answers import DocumentAnswerWorkflow, answer_messages, prompt_tokens
from app.reporting import analysis as an
from tests.unit.test_analysis_plan import VOCAB


def plan(raw: dict[str, Any], question: str) -> an.Plan:
    return an.read_plan(json.dumps(raw), question, VOCAB)


def grouped(
    p: an.Plan, columns: list[dict[str, str]], rows: list[list[Any]], total: Any
) -> tuple[list[an.Group], dict[str, Decimal]]:
    measures = [c for c in columns if c["name"] in p.queried()]
    return an.read_groups(p, columns, rows, measures, [[total]])


# -- plans ----------------------------------------------------------------------------------


def test_a_weekly_split_is_shown_by_month_and_says_so() -> None:
    p = plan(
        {
            "measures": ["net_sales"],
            "group_by": ["week"],
            "periods": {"one": "15 Feb 2026 to 10 Mar 2026"},
        },
        "Sales from 15 February 2026 to 10 March 2026 by week.",
    )
    assert p.dims == ("month",)
    assert any("no weekly split" in n for n in p.notes)


def test_a_share_question_keeps_every_row_not_only_the_top_one() -> None:
    p = plan(
        {
            "measures": ["net_sales"],
            "group_by": ["region"],
            "periods": {"one": "2025"},
            "sort": "asc",
            "top": 1,
        },
        "Which region had the smallest share of 2025 sales?",
    )
    assert p.top is None and p.order == "asc"
    assert p.describe() == (
        "net sales by region, with each one's share of the total (the denominator: all net "
        "sales of the company), lowest first, 2025 (fulfilled orders)"
    )


def test_highest_and_lowest_in_one_question_keeps_every_row() -> None:
    p = plan(
        {
            "measures": ["average_order"],
            "group_by": ["quarter"],
            "periods": {"one": "2025"},
            "sort": "desc",
            "top": 1,
        },
        "Which quarter of 2025 had the highest average order value, and by how much did it "
        "beat the lowest?",
    )
    assert p.top is None
    columns = [
        {"name": "quarter", "type": "date"},
        {"name": "net_sales", "type": "decimal"},
        {"name": "orders", "type": "integer"},
    ]
    rows: list[list[Any]] = [
        ["2025-01-01", "47720077.00", 166],
        ["2025-04-01", "72745185.00", 248],
        ["2025-07-01", "66567980.00", 238],
        ["2025-10-01", "80487170.00", 298],
    ]
    groups, totals = an.read_groups(p, columns, rows, columns[1:], [["267520412.00", 950]])
    spread = next(f for f in an.facts(p, groups, totals, "USD") if f.kind == "gap")
    assert spread.labels == ("Q2 2025", "Q4 2025")
    assert spread.numbers == (Decimal("23236.19"),)  # 293,327.36 - 270,091.17


def test_plurals_and_invoice_wording() -> None:
    p = plan(
        {"measures": ["net_sales"], "group_by": ["country"], "periods": "2025", "top": 3},
        "What are the top three countries by sales in 2025?",
    )
    assert p.describe().startswith("the top 3 countries by net sales")
    overdue = plan(
        {
            "measures": ["invoiced"],
            "group_by": ["customer"],
            "periods": "2025",
            "filters": {"invoice_status": ["Overdue"]},
            "top": 10,
        },
        "Overdue invoices by customer in 2025, top 10",
    )
    words = overdue.describe()
    assert words == "the top 10 customers by overdue invoice amount, 2025 by invoice issue date"


# -- summary checks -------------------------------------------------------------------------


def regions_by_quarter() -> tuple[an.Plan, list[an.Group], dict[str, Decimal], list[an.Fact]]:
    p = plan(
        {"measures": ["net_sales"], "group_by": ["region", "quarter"], "periods": "2025"},
        "Sales by region each quarter of 2025. Which region grew the most from Q1 to Q4?",
    )
    columns = [
        {"name": "region", "type": "text"},
        {"name": "quarter", "type": "date"},
        {"name": "net_sales", "type": "decimal"},
    ]
    values = {
        "EUROPE": ("15201220.00", "23656277.00", "18238227.00", "25051893.00"),
        "NORTH_AFRICA": ("9942139.00", "14546008.00", "12805169.00", "17663247.00"),
    }
    rows: list[list[Any]] = [
        [region, f"2025-{3 * q + 1:02d}-01", amount]
        for region, amounts in values.items()
        for q, amount in enumerate(amounts)
    ]
    total = sum(Decimal(r[2]) for r in rows)
    groups, totals = grouped(p, columns, rows, format(total, "f"))
    return p, groups, totals, an.facts(p, groups, totals, "USD")


def test_which_region_grew_most_is_ranked_by_amount_and_by_percent() -> None:
    p, groups, totals, found = regions_by_quarter()
    rank = next(f for f in found if f.kind == "change_rank")
    assert rank.ranks == (("Europe", "amount"), ("North Africa", "percent"))

    def problems(sentence: str) -> list[str]:
        return an.check_summary([sentence], p, groups, totals, found)[0]

    assert problems("Europe grew the most, by USD 9.9M from Q1 to Q4.") == []
    assert problems("North Africa grew the most in percent terms, 77.7%.") == []
    wrong = problems("North Africa grew the most, by USD 7.7M from Q1 to Q4.")
    assert any("did not rise the most" in w for w in wrong), wrong


def test_the_largest_monthly_increase_is_the_step_not_the_whole_span() -> None:
    p = plan(
        {"measures": ["customers"], "group_by": ["month"], "periods": {"one": "2025"}},
        "How many customers placed orders each month in 2025?",
    )
    counts = [47, 56, 60, 63, 70, 72, 61, 54, 85, 86, 91, 79]
    columns = [{"name": "month", "type": "date"}, {"name": "customers", "type": "integer"}]
    rows: list[list[Any]] = [[f"2025-{i + 1:02d}-01", n] for i, n in enumerate(counts)]
    groups, totals = an.read_groups(p, columns, rows, columns[1:], [[112]])
    found = an.facts(p, groups, totals, "USD")
    step = next(f for f in found if f.kind == "step" and f.sign > 0)
    assert step.labels == ("Aug 2025", "Sep 2025") and step.numbers == (Decimal(31),)
    wrong, _ = an.check_summary(
        ["The highest monthly increase was 32, a 68.1% rise from January to December."],
        p,
        groups,
        totals,
        found,
    )
    assert any("from one period to the next" in w for w in wrong), wrong
    ok, _ = an.check_summary(
        ["The largest monthly increase was 31, from August to September."],
        p,
        groups,
        totals,
        found,
    )
    assert ok == []


def test_a_figure_cut_at_the_written_digit_passes_and_uae_is_a_name() -> None:
    p = plan(
        {"measures": ["net_sales"], "group_by": ["country"], "periods": "2025"},
        "Sales by country in 2025",
    )
    columns = [{"name": "country", "type": "text"}, {"name": "net_sales", "type": "decimal"}]
    rows: list[list[Any]] = [["EG", "199886358.00"], ["AE", "54956563.00"]]
    groups, totals = grouped(p, columns, rows, "254842921.00")
    found = an.facts(p, groups, totals, "USD")
    for sentence in ("The UAE sold USD 54.9M.", "The UAE sold USD 55.0M."):
        assert an.check_summary([sentence], p, groups, totals, found)[0] == [], sentence
    wrong, _ = an.check_summary(["The UAE sold USD 54.8M."], p, groups, totals, found)
    assert any("United Arab Emirates" in w for w in wrong), wrong


def test_a_summary_written_as_one_string_is_read() -> None:
    text = json.dumps({"sentences": "Egypt led with USD 199.9M. The UAE followed."})
    assert an.parse_summary(text) == ["Egypt led with USD 199.9M.", "The UAE followed."]


def test_the_fallback_refusal_says_no_checked_plan_and_what_can_be_asked() -> None:
    message = an.unplanned_message("a reviewer said it does not answer the question")
    assert message.startswith("I couldn't build a checked analysis for this question (")
    assert "month, quarter or year, region, country, customer, product" in message
    assert "cannot split" not in message


# -- documents ------------------------------------------------------------------------------


def test_document_passages_are_trimmed_to_fit_the_model_context() -> None:
    def passage(n: int) -> dict[str, Any]:
        return {
            "source_id": f"s{n}",
            "title": "Sales register",
            "heading_path": [],
            "prefix": "",
            "span_text": "| NT-0001 | 2026-07-01 | 1,234,567.00 |\n" * 25,
        }

    five = [passage(n) for n in range(1, 6)]
    question = "Which sales rep closed the most deals?"
    assert prompt_tokens(answer_messages(question, five, None)) > 4096
    workflow = SimpleNamespace(
        deps=SimpleNamespace(settings=SimpleNamespace(model_expected_max_model_len=4096)),
        messages=answer_messages,
    )
    kept = DocumentAnswerWorkflow.fit(workflow, question, five)  # type: ignore[arg-type]
    assert 1 <= len(kept) < 5 and kept == five[: len(kept)]
    assert prompt_tokens(answer_messages(question, kept, None)) <= 4096 - 400 - 300


def test_tier_changes_belong_to_the_tier_written_before_them() -> None:
    p = plan(
        {
            "measures": ["net_sales"],
            "group_by": ["tier"],
            "periods": {"each": ["Q1 2025", "Q1 2026"]},
        },
        "How did each tier's sales change from Q1 2025 to Q1 2026?",
    )
    columns = [
        {"name": "period", "type": "text"},
        {"name": "tier", "type": "text"},
        {"name": "net_sales", "type": "decimal"},
    ]
    rows: list[list[Any]] = [
        ["Q1 2025", "Business", "11285027.00"],
        ["Q1 2025", "Enterprise", "24945344.00"],
        ["Q1 2026", "Business", "19195726.00"],
        ["Q1 2026", "Enterprise", "43067470.00"],
    ]
    groups, totals = grouped(p, columns, rows, "98493567.00")
    found = an.facts(p, groups, totals, "USD")
    ok = [
        "From Q1 2025 to Q1 2026, Business sales increased by USD 7.9M (70.1%), "
        "Enterprise by USD 18.1M (72.6%)."
    ]
    assert an.check_summary(ok, p, groups, totals, found)[0] == []
    swapped = ["Business sales increased by USD 18.1M, Enterprise by USD 7.9M."]
    assert an.check_summary(swapped, p, groups, totals, found)[0] != []


def test_uae_names_the_country_in_a_country_and_month_split() -> None:
    p = plan(
        {
            "measures": ["net_sales"],
            "group_by": ["country", "month"],
            "periods": "Q2 2026",
            "filters": {"country": ["Egypt", "UAE"]},
        },
        "Compare Egypt and the UAE month by month in Q2 2026.",
    )
    columns = [
        {"name": "country", "type": "text"},
        {"name": "month", "type": "date"},
        {"name": "net_sales", "type": "decimal"},
    ]
    rows: list[list[Any]] = [
        ["AE", "2026-04-01", "5441264.00"],
        ["AE", "2026-06-01", "6138886.00"],
        ["EG", "2026-04-01", "28265699.00"],
        ["EG", "2026-06-01", "23145910.00"],
    ]
    groups, totals = grouped(p, columns, rows, "62991759.00")
    found = an.facts(p, groups, totals, "USD")
    ok = [
        "The UAE's net sales rose from USD 5.4M in April to USD 6.1M in June, while Egypt's "
        "fell from USD 28.3M to USD 23.1M."
    ]
    assert an.check_summary(ok, p, groups, totals, found)[0] == []


def test_one_passage_too_long_alone_is_cut_at_a_line() -> None:
    row = "| NT-0001 | 2026-07-01 | 1,234,567.00 |\n"
    huge: dict[str, Any] = {
        "source_id": "s1",
        "title": "Register",
        "heading_path": [],
        "prefix": "",
        "span_text": row * 400,
    }
    workflow = SimpleNamespace(
        deps=SimpleNamespace(settings=SimpleNamespace(model_expected_max_model_len=4096)),
        messages=answer_messages,
    )
    (kept,) = DocumentAnswerWorkflow.fit(workflow, "Who owes most?", [huge])  # type: ignore[arg-type]
    assert huge["span_text"].startswith(kept["span_text"]) and kept["span_text"].endswith("\n")
    assert prompt_tokens(answer_messages("Who owes most?", [kept], None)) <= 4096 - 400 - 300


def test_a_month_split_for_a_weekly_question_says_why() -> None:
    p = plan(
        {"measures": ["net_sales"], "group_by": ["month"], "periods": "Q1 2026"},
        "Sales in Q1 2026 by week",
    )
    assert any("no weekly split" in n for n in p.notes)


def test_the_top_customer_and_its_share_stays_one_customer() -> None:
    p = plan(
        {
            "measures": ["net_sales"],
            "group_by": ["customer"],
            "periods": "H1 2026",
            "sort": "desc",
            "top": 1,
        },
        "Which customer bought the most in H1 2026, and what share is that?",
    )
    assert p.top == 1


def test_a_sales_follow_up_keeps_its_complete_question() -> None:
    from app.chat.understanding import parse_reading

    output = json.dumps(
        {
            "about": "sales",
            "follow_up": True,
            "parts": None,
            "periods": ["Q1 2026"],
            "want": "other",
            "claim": None,
            "question": "What were net sales by region and month in Q1 2026?",
        }
    )
    reading = parse_reading("now split it by month", output, ["Sales by region in Q1 2026"])
    assert reading.follow_up
    assert reading.question == "What were net sales by region and month in Q1 2026?"


def test_a_weekly_question_is_told_to_ask_by_month_with_an_example() -> None:
    reason = an.no_split_reason("Sales from 15 February 2026 to 10 March 2026 by week.")
    assert reason is not None
    message = an.unplanned_message(reason)
    assert "the data has no weekly split" in message
    assert "“Monthly sales from 15 February 2026 to 10 March 2026”" in message
    assert an.no_split_reason("Sales by region in Q1 2026") is None


def test_days_of_the_month_in_a_summary_are_not_figures() -> None:
    p = plan(
        {"measures": ["net_sales"], "group_by": ["month"], "periods": "15 Feb 2026 to 10 Mar 2026"},
        "Monthly sales from 15 February 2026 to 10 March 2026",
    )
    columns = [{"name": "month", "type": "date"}, {"name": "net_sales", "type": "decimal"}]
    rows: list[list[Any]] = [["2026-02-01", "12775038.00"], ["2026-03-01", "7358787.00"]]
    groups, totals = grouped(p, columns, rows, "20133825.00")
    found = an.facts(p, groups, totals, "USD")
    sentence = ["From 15 February to 10 March 2026, net sales were USD 12.8M in February."]
    assert an.check_summary(sentence, p, groups, totals, found)[0] == []
