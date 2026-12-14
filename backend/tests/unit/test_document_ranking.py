from datetime import date
from typing import Any

import pytest

from app.documents.answers import significant_terms
from app.documents.evidence import matches_field
from app.documents.ranking import Candidate, quarters, rank


def test_specific_identifier_and_diverse_sources() -> None:
    same = Candidate("register", "Stock register", "Parts available", False, 0.70)
    card = Candidate("pump", "Part MX-938", "Pump specification", False, 0.55)
    second = Candidate("order", "Stock order", "Parts required", False, 0.60)
    hits = [same, same, same, card, second]
    assert rank("Part MX-938", hits, significant_terms)[:3] == [3, 0, 4]


def test_quarter_granularity_and_coverage() -> None:
    assert quarters("October through December") == quarters("fourth quarter") == {4}
    assert quarters("2029-Q2") == {2}
    rows = [
        Candidate(q, q, "9 fulfilled orders", True, s)
        for q, s in [("2028-Q1", 0.64), ("2027-Q3", 0.62), ("2028-Q4", 0.59)]
    ]
    assert rank("Fourth quarter 2028", rows, significant_terms)[0] == 2
    rows.insert(
        0, Candidate("monthly", "2028-Q4", "Recorded region UK: 9 fulfilled orders", True, 0.8)
    )
    result = rank(
        "First versus final quarter in the export",
        rows,
        significant_terms,
        (date(2027, 8, 1), date(2028, 11, 7)),
    )
    assert set(result[:2]) == {2, 3}


@pytest.mark.parametrize(
    ("question", "evidence", "other"),
    [
        ("Annual interest rate?", "APR is 4%", "Principal is 500"),
        ("How much cash was received?", "Cash receipts", "Order net"),
        ("Where is the shipment ID?", "Tracking code Z52", "Package labels"),
        ("Do I get a warranty?", "Guarantee period: 12 months", "Insurance"),
        ("Which fines were imposed?", "Penalty paid", "Approval granted"),
    ],
)
def test_field_provenance(question: str, evidence: str, other: str) -> None:
    assert matches_field(question, evidence)
    assert not matches_field(question, other)


def test_current_registered_summary_vs_export_and_regional_breakdowns() -> None:
    from uuid import uuid4

    from app.documents.quarterly import summaries, total_period

    period = total_period("Show total net fulfilled sales in Q4 2031")
    assert period
    assert not total_period("What are fulfilled sales for Asia in Q4 2031?")
    assert not total_period("Which order topped fulfilled sales for Q4 2031?")
    assert not total_period("Compare fulfilled sales in Q4 2031 and Q1 2032")
    point = uuid4()
    upload = {
        "point_id": str(point),
        "title": "Regional report",
        "span_text": "Q4 2031 fulfilled sales\n400 orders | USD 123.00 net",
    }
    close = {
        "dataset_bound": True,
        "point_id": str(uuid4()),
        "title": "2031-Q4",
        "span_text": "400 fulfilled orders",
    }
    region = {**close, "span_text": "Recorded region west, 31 fulfilled orders"}
    sources: list[dict[str, Any]] = [upload, close, region]
    assert summaries(period, {point}, sources) == [upload]
    assert summaries(period, set(), sources) == [close]
    assert not summaries(period, {uuid4()}, sources)
    assert not summaries(period, {point, uuid4()}, sources)


def test_named_source_is_not_interchangeable_with_a_related_document() -> None:
    from app.documents.evidence import requested_source

    q = "What is the profit figure shown in the annual audit report for 2031?"
    assert requested_source(q, "Annual audit report, 2031")
    assert not requested_source(q, "Annual audit report 2030")
    assert not requested_source(q, "Accounting register 2031")
    assert requested_source("What was our net profit?", "Accounting register 2031")


def test_a_named_source_outranks_closer_matches_from_other_documents() -> None:
    register = Candidate("reg", "2029-Q1 fulfilled sales", "Q1 2029 revenue 12 orders", True, 0.80)
    other = Candidate("plan", "Revenue plan 2029", "Q1 2029 revenue target", False, 0.78)
    named = Candidate("rep", "Annual Board Report 2029", "Revenue grew in Q1", False, 0.40)
    question = "What revenue is stated in the annual board report for 2029?"
    assert rank(question, [register, other, named], significant_terms)[0] == 2
    # Without a named source nothing is demoted.
    assert rank("What was revenue in Q1 2029?", [register, other, named], significant_terms)[0] != 2
