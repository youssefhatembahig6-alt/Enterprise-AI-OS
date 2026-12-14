"""A "revenue" answer says what its figure is: the register's net sales of fulfilled orders,
before tax, without pending or cancelled orders, and not cash received."""

from __future__ import annotations

import json
from typing import Any

from app.reporting import analysis as an
from tests.unit.test_analysis_plan import VOCAB


def plan(raw: dict[str, Any], question: str) -> an.Plan:
    return an.read_plan(json.dumps(raw), question, VOCAB)


def test_revenue_names_its_basis_in_english_and_arabic() -> None:
    q = "What was total revenue in Q1 2026?"
    fact = an.basis_fact(q, plan({"measures": ["net_sales"], "periods": {"one": "Q1 2026"}}, q))
    assert fact is not None
    assert "fulfilled orders" in fact.english and "not cash received" in fact.english
    assert "before tax" in fact.english and "المنفذة" in fact.arabic
    assert fact.numbers == () and not fact.required


def test_arabic_revenue_word_is_recognised() -> None:
    q = "كم كانت الإيرادات في الربع الأول من 2026؟"
    p = plan({"measures": ["net_sales"], "periods": {"one": "Q1 2026"}}, q)
    assert an.basis_fact(q, p) is not None


def test_sales_without_the_word_revenue_gets_no_note() -> None:
    q = "What were fulfilled sales in Q1 2026?"
    p = plan({"measures": ["net_sales"], "periods": {"one": "Q1 2026"}}, q)
    assert an.basis_fact(q, p) is None


def test_other_bases_get_no_fulfilled_note() -> None:
    q = "What was revenue in Q1 2026 including pending orders?"
    p = plan(
        {
            "measures": ["net_sales"],
            "periods": {"one": "Q1 2026"},
            "filters": {"order_status": ["FULFILLED", "PENDING"]},
        },
        q,
    )
    assert an.basis_fact(q, p) is None
    q = "What was the order count behind revenue in Q1 2026?"
    p = plan({"measures": ["orders"], "periods": {"one": "Q1 2026"}}, q)
    assert an.basis_fact(q, p) is None
