"""Synthetic order and invoice questions across automatic and explicit routing."""

import pytest

from app.api import reports
from app.chat.routing import route_chat
from app.chat.understanding import Reading
from app.reporting.model_client import FakeModelClient
from app.reporting.requirements import classify_order, is_order_identity_question


@pytest.mark.parametrize(
    "question",
    [
        "When was our biggest order placed?",
        "Was the largest order's invoice paid?",
        "Who placed order SO-12345?",
        "What is the invoice's status?",
        "Which client placed the highest-value order?",
        "When is the invoice for the largest order due?",
        "What is the due date of the invoice?",
        "Show the issue date for the invoice.",
        "What was the value of the largest order and was its invoice paid?",
        "What was the amount of the largest order and who placed it?",
        "What was the largest order\u2019s payment status?",
        "What was the value of the largest order and what was its ID?",
        "Which customer does the largest fulfilled order belong to?",
        "ما هو تاريخ أكبر طلب؟",
    ],
)
def test_record_survives_conflicting_sales_reading(question: str) -> None:
    assert classify_order(question).kind == "record"
    assert is_order_identity_question(question)
    read = reports._Read(question, Reading("sales", "Show total sales"))
    for planner in (True, False):
        route, asked, _ = reports._choose(question, read, None, planner, lambda: True)
        assert route.route == "documents"
        assert asked == question


@pytest.mark.parametrize(
    "question",
    [
        "Which order status has the highest total revenue?",
        "Which invoice status has the highest count?",
        "Which customer placed the most orders?",
        "How many fulfilled orders?",
        "Count overdue invoices. Do not substitute the order date for the invoice issue date.",
        "Show total revenue by order status for Acme (CUST-123)",
        "What was the largest order worth?",
        "Show the value of the largest order",
        "What share of sales came from the largest order?",
        "ما إجمالي المبيعات حسب حالة الطلب؟",
    ],
)
def test_aggregates_keep_scope_and_authorization(question: str) -> None:
    assert classify_order(question).kind == "aggregate"
    read = reports._Read(question, Reading("documents", "Which order?"))
    route, asked, _ = reports._choose(question, read, None, True, lambda: False)
    assert (route.route, asked) == ("report", question)


def test_sales_follow_up_references_a_transaction() -> None:
    full = "Was the invoice for order SO-12345 paid?"
    read = reports._Read("Was it paid?", Reading("sales", full, follow_up=True))
    route, asked, _ = reports._choose("Was it paid?", read, None, True)
    assert (route.route, asked) == ("documents", full)


def test_documents_disabled_never_falls_back_to_totals() -> None:
    question = "Who placed order SO-12345?"
    assert route_chat(question, frozenset({"sales_reports"})).route == "clarify"


def test_compound_record_stays_together(monkeypatch: pytest.MonkeyPatch) -> None:
    question = "What was the value of the largest order and was its invoice paid?"
    reading = Reading("sales", None, parts=("Show total revenue", "Was it paid?"))
    monkeypatch.setattr(reports, "read_question", lambda *args, **kwargs: reading)
    read = reports._read(FakeModelClient(), question, False)
    assert read.english == question
    assert not read.rest


@pytest.mark.parametrize(
    "first, second",
    [
        ("Show total revenue", "identify the largest order"),
        ("Identify the largest order", "show total revenue"),
    ],
)
def test_independent_requests_preserve_order(first: str, second: str) -> None:
    read = reports._read(FakeModelClient(), f"{first} and {second}", False)
    assert (read.english, read.rest) == (first, (second,))
    assert {route_chat(q, None).route for q in (first, second)} == {"report", "documents"}


def test_shared_scope_requires_clarification() -> None:
    question = "Show total revenue for Acme (CUST-123) and identify the largest order"
    read = reports._read(FakeModelClient(), question, False)
    route, asked, message = reports._choose(question, read, None)
    assert (route.route, asked, read.rest) == ("clarify", question, ())
    assert "separately" in message
