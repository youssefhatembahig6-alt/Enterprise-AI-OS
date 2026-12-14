"""Regression tests for SQL financial planning guards: customer filter retention,
total-vs-fulfilled order distinction, and individual order/invoice identity protection."""

from __future__ import annotations

import json

from app.reporting import analysis as an
from app.reporting import requirements as req

VOCAB = an.Vocab(
    {
        "region": ("EMEA", "GULF"),
        "country": ("AE", "EG"),
        "product": ("Analytics Suite",),
        "tier": ("Enterprise",),
        "order_status": ("CANCELLED", "FULFILLED", "PENDING"),
        "invoice_status": ("PAID", "UNPAID"),
        "customer": ("Meridian Logistics, LLC (AC-404)", "Harbor Retail (AC-101)"),
    }
)


def test_question_customer_hints_extracts_account_codes_and_phrases() -> None:
    q = "What were the fulfilled net sales of Meridian Logistics, LLC (AC-404) from July 2024 to June 2026?"
    hints = an.question_customer_hints(q)
    assert "AC-404" in hints
    assert any("Meridian Logistics" in h for h in hints)


def test_dropped_customer_filter_is_rejected_by_unmet() -> None:
    q = "What were the fulfilled net sales of Meridian Logistics, LLC (AC-404) in Q2 2026?"
    needs = req.read_needs(q, VOCAB)
    assert ("customer", "Meridian Logistics, LLC (AC-404)") in needs.entities
    assert needs.beyond_totals

    unfiltered_json = json.dumps(
        {
            "measures": ["net_sales"],
            "group_by": [],
            "periods": {"one": "Q2 2026"},
            "filters": {},
            "sort": None,
            "top": None,
            "chart": "table",
        }
    )
    unfiltered = an.read_plan(unfiltered_json, q, VOCAB, ("FULFILLED",))
    missing = req.unmet(unfiltered, needs)
    assert any("Meridian Logistics" in m for m in missing)

    filtered_json = json.dumps(
        {
            "measures": ["net_sales"],
            "group_by": [],
            "periods": {"one": "Q2 2026"},
            "filters": {"customer": ["Meridian Logistics, LLC (AC-404)"]},
            "sort": None,
            "top": None,
            "chart": "table",
        }
    )
    filtered = an.read_plan(filtered_json, q, VOCAB, ("FULFILLED",))
    assert not req.unmet(filtered, needs)


def test_total_and_fulfilled_orders_requires_all_statuses_and_breakdown() -> None:
    q = "How many orders are listed in the Q3 2026 sales register, and how many were fulfilled?"
    needs = req.read_needs(q, VOCAB)
    assert needs.status_breakdown
    assert needs.beyond_totals
    assert set(needs.statuses) == {"CANCELLED", "FULFILLED", "PENDING"}
    assert "order_status" in needs.splits

    fulfilled_only_json = json.dumps(
        {
            "measures": ["orders"],
            "group_by": [],
            "periods": {"one": "Q3 2026"},
            "filters": {},
            "sort": None,
            "top": None,
            "chart": "table",
        }
    )
    raw_plan = an.read_plan(fulfilled_only_json, q, VOCAB, ("FULFILLED",))
    # Before completion, a FULFILLED-only plan without order_status fails unmet()
    assert req.unmet(raw_plan, needs)

    # complete() upgrades it to all-status breakdown by order_status with total_row
    completed = req.complete(raw_plan, needs)
    assert "order_status" in completed.dims
    assert completed.statuses == ()
    assert "total_row" in completed.extras
    assert not req.unmet(completed, needs)


def test_individual_order_or_invoice_identity_is_not_answered_by_aggregate_alone() -> None:
    for q, period in (
        ("Which was the largest fulfilled order in 2024-Q3?", "Q3 2024"),
        ("Which order was the largest fulfilled order in Q1 2026?", "Q1 2026"),
        ("Which invoice belongs to the largest fulfilled order of Q2 2025?", "Q2 2025"),
        ("On what date was the largest fulfilled order of Q3 2025 placed?", "Q3 2025"),
    ):
        needs = req.read_needs(q, VOCAB)
        assert needs.order_identity, q
        assert needs.beyond_totals, q
        agg_json = json.dumps(
            {
                "measures": ["largest_order"],
                "group_by": [],
                "periods": {"one": period},
                "filters": {},
                "sort": None,
                "top": None,
                "chart": "table",
            }
        )
        plan = an.read_plan(agg_json, q, VOCAB, ("FULFILLED",))
        assert any("order or invoice identifier" in m for m in req.unmet(plan, needs)), q
