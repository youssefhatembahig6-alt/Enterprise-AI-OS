"""M8 freely worded chat questions: the model reads, fixed rules check the reading."""

from __future__ import annotations

import json
import uuid
from datetime import date
from typing import Any

import pytest

from app.api.reports import _choose, _read
from app.chat.routing import is_settled
from app.chat.understanding import Reading, parse_reading, read_question
from app.reporting.contracts import ReportProfile
from app.reporting.model_client import FakeModelClient, GatewayUnavailable
from app.reporting.prompts import MalformedOutput
from app.reporting.router import extract_periods, relative_period, route

REFERENCE = date(2026, 6, 30)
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


def says(about: str, question: str = "", **fields: Any) -> str:
    empty = {"months": None, "year": None, "latest": None, "total": about == "sales" or None}
    return json.dumps({"about": about, **empty, "question": question, **fields})


def ask(typed: str, output: str) -> tuple[str, str]:
    """(handler, the question it gets) with one scripted reading."""

    english, reading = _read(FakeModelClient({"understand": [output]}), typed, False)
    chosen, asked, _ = _choose(typed, english, reading, None)
    return chosen.route, asked


@pytest.mark.parametrize(
    ("typed", "fields", "period"),
    [
        ("what is the net sales in the last quarter of 2026", {}, "Q4 2026"),
        ("net sales in first quarter", {"months": [1, 3]}, "the most recent Q1"),
        ("first three months of 2026, what came in", {"months": [1, 3], "year": 2026}, "Q1 2026"),
        ("give me sales in last quarter", {"latest": "quarter"}, "the latest full quarter"),
        ("money from selling last month", {"latest": "month"}, "the latest full month"),
        ("orders in the last month of 2025", {"months": [12, 12], "year": 2025}, "December 2025"),
        ("total revenue for 3/2026", {"months": [3, 3], "year": 2026}, "March 2026"),
        ("march 26 sales pls", {"months": [3, 3]}, "March 2026"),
        ("sales march '25", {"months": [3, 3], "year": 2025}, "March 2025"),
        # A year the employee did not write is dropped.
        ("second quarter revenue", {"months": [4, 6], "year": 2024}, "the most recent Q2"),
        ("sales between July and September 2025", {"months": [7, 9], "year": 2025}, "Q3 2025"),
    ],
)
def test_a_sales_question_in_any_words_gets_its_period(
    typed: str, fields: dict[str, Any], period: str
) -> None:
    assert ask(typed, says("sales", **fields)) == (
        "report",
        f"What were fulfilled sales in {period}?",
    )


@pytest.mark.parametrize(
    ("typed", "fields"),
    [
        ("second quarter revenue", {"months": [1, 3]}),  # another quarter than the one written
        ("march sales", {"months": [4, 4]}),
        ("march sales", {"months": [4, 6]}),
        ("sales from may to june", {"months": [5, 6]}),  # not one month or quarter
        ("sales in 2025", {"months": [1, 12], "year": 2025}),
        ("sales in 2025", {"latest": "quarter"}),
        ("sales in 2024 and 2025", {"months": [1, 3], "year": 2025}),
        ("how much did we sell?", {}),
        ("sales on 5 march", {"months": [3, 3]}),
        ("sales on march 24", {"months": [3, 3]}),
        ("sales in January and March 2026", {"months": [1, 3], "year": 2026}),
        ("sales march", {"months": ["3", True]}),
    ],
)
def test_an_uncertain_period_is_asked_for_and_never_guessed(
    typed: str, fields: dict[str, Any]
) -> None:
    handler, asked = ask(typed, says("sales", **fields))
    assert (handler, asked) == ("report", typed)
    decision = route(asked, PROFILE, REFERENCE)
    assert decision.intent is None
    assert decision.kind in ("clarify", "unsupported")


def test_a_split_or_ranking_is_never_answered_with_a_total() -> None:
    reading = says("sales", months=[4, 6], year=2026, total=False)
    typed = "did money from selling go up in the second quarter of 2026"
    assert ask(typed, reading) == ("clarify", typed)
    # The report itself refuses what the fixed rules know.
    typed = "sales by region in the first quarter of 2026"
    assert ask(typed, says("sales", months=[1, 3], year=2026)) == ("report", typed)


def test_informal_words_reach_the_documents_in_the_usual_words() -> None:
    usual = "How many days of annual leave do employees get?"
    typed = "how many days off do i get every year"
    assert ask(typed, says("documents", usual)) == ("documents", usual)
    # Words the rules know are searched as typed.
    typed = "what is our annual leave policy"
    assert ask(typed, says("documents", usual)) == ("documents", typed)


@pytest.mark.parametrize(
    "changed",
    ["Can I work from home 2 days a week?", "Can I not work from home?", "", "x" * 5000],
)
def test_a_rewording_that_changes_the_question_is_dropped(changed: str) -> None:
    typed = "can i work from home"
    assert ask(typed, says("documents", changed)) == ("documents", typed)


@pytest.mark.parametrize(
    ("typed", "about", "handler"),
    [
        ("Why did collections lag revenue in Q1 2026?", "sales", "documents"),
        ("When do our contracts expire?", "documents", "legal"),
        ("what is our annual leave policy", "general", "documents"),
        ("what is our annual leave policy", "unclear", "documents"),
        ("How many days are in February 2026?", "general", "general"),
        ("who won the world cup in 2022", "general", "general"),
        ("that thing from before", "unclear", "clarify"),
    ],
)
def test_the_rules_keep_what_they_know_better(typed: str, about: str, handler: str) -> None:
    assert ask(typed, says(about, typed)) == (handler, typed)


@pytest.mark.parametrize(
    "typed",
    [
        "hello",
        "What is a contract?",
        "What were fulfilled sales in Q1 2026?",
        "What were NileTech's net (tax-exclusive) fulfilled sales for Q1 2026, in USD?",
        "Hi, total net sales for February 2026 please",
    ],
)
def test_a_plain_question_needs_no_model_call(typed: str) -> None:
    assert is_settled(typed)
    model = FakeModelClient()
    assert _read(model, typed, False) == (typed, None)
    assert model.calls == []


@pytest.mark.parametrize(
    "typed",
    [
        "net sales in first quarter",
        "what is our leave policy",
        "sales in Q1 2026 except the biggest order",
        "July and September 2025 sales",
    ],
)
def test_other_questions_are_read(typed: str) -> None:
    assert not is_settled(typed)


@pytest.mark.parametrize("output", ["{}", "no json", '{"about": "payroll"}', '["sales"]'])
def test_an_unusable_reading_leaves_the_rules_alone(output: str) -> None:
    with pytest.raises(MalformedOutput):
        parse_reading("net sales", output)
    model = FakeModelClient({"understand": [output]})
    assert read_question(model, "what is our leave policy") is None
    assert ask("what is our leave policy", output) == ("documents", "what is our leave policy")


def test_a_model_failure_leaves_the_rules_alone(monkeypatch: pytest.MonkeyPatch) -> None:
    model = FakeModelClient()

    def down(*_: object, **__: object) -> None:
        raise GatewayUnavailable("down")

    monkeypatch.setattr(model, "chat", down)
    assert read_question(model, "what is our leave policy") is None


def test_a_disabled_handler_stays_disabled() -> None:
    reading = Reading("sales", None, "What were fulfilled sales in Q1 2026?")
    chosen, _, _ = _choose("what came in", "what came in", reading, frozenset({"documents"}))
    assert chosen.route != "report"


@pytest.mark.parametrize(
    ("phrase", "label"),
    [
        ("the latest full quarter", "Q2 2026"),
        ("the latest full month", "June 2026"),
        ("the most recent Q1", "Q1 2026"),
        ("the most recent Q4", "Q4 2025"),
        ("the most recent March", "March 2026"),
        ("the most recent December", "December 2025"),
    ],
)
def test_a_period_without_a_year_is_the_latest_in_the_data(phrase: str, label: str) -> None:
    question = f"What were fulfilled sales in {phrase}?"
    decision = route(question, PROFILE, REFERENCE)
    assert decision.intent is not None
    assert decision.intent.period.label == label
    assert route(question, PROFILE).kind == "clarify"  # only with a reference date


def test_an_unfinished_month_or_quarter_is_not_the_latest() -> None:
    middle = date(2026, 5, 10)
    quarter = relative_period("the latest full quarter", middle)
    month = relative_period("the latest full month", middle)
    assert quarter and quarter.label == "Q1 2026"
    assert month and month.label == "April 2026"
    january = relative_period("the latest full month", date(2026, 1, 5))
    assert january and january.label == "December 2025"


@pytest.mark.parametrize(
    ("question", "labels"),
    [
        ("sales in the last quarter of 2026", {"Q4 2026"}),
        ("give me q 2 2026 turnover", {"Q2 2026"}),
        ("sales between July and September 2025", {"July 2025", "September 2025"}),
        ("Jan, Feb and March 2026 sales", {"January 2026", "February 2026", "March 2026"}),
        ("sales from Q1 to Q2 2026", {"Q1 2026", "Q2 2026"}),
        ("first and second quarter of 2026", {"Q1 2026", "Q2 2026"}),
    ],
)
def test_joined_periods_are_all_found(question: str, labels: set[str]) -> None:
    assert {p.label for p in extract_periods(question)} == labels
