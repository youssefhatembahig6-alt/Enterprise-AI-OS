"""Unit tests for Phase 2 general AI quality and latency improvements."""

from __future__ import annotations

from app.api.reports import _choose, _Read
from app.chat.routing import route_chat
from app.chat.understanding import Reading
from app.documents import ranking, record_facts
from app.legal import extract as lx


def test_customer_order_counts_with_parentheses_and_commas_route_to_documents_without_dataset() -> (
    None
):
    for q in (
        "How many orders did Ward and Sons (AC-002) place, and how many of them were fulfilled?",
        "How many orders did Parrish, Washington and Bowen (AC-099) place?",
    ):
        read = _Read(q, Reading(about="sales", question=q))
        assert _choose(q, read, None, True, lambda: False)[0].route == "documents", q
        # Ordinary sales reports still stay with report authorization when denied:
        denied = "What were fulfilled net sales in Q2 2026?"
        assert _choose(denied, _Read(denied), None, True, lambda: False)[0].route == "report"


def test_sku_product_line_support_region_and_order_identity_route_to_documents() -> None:
    for q in (
        "Which SKUs make up the generations of Cloud Suite?",
        "How many customer accounts are recorded in the EMEA sales region?",
        "How much does product PRD-0001 cost?",
        "Which was the largest fulfilled order in 2024-Q3?",
        "Which invoice belongs to the largest fulfilled order of Q2 2025?",
        "On what date was the largest fulfilled order of Q3 2025 placed?",
    ):
        route = route_chat(q, None, Reading(about="sales", question=q))
        assert route.route == "documents", (q, route)


def test_record_facts_only_abstains_when_genuinely_ambiguous() -> None:
    # Multi-document comparison should NOT be marked ambiguous when field_pattern declines it
    comp = (
        "In FY2026, which had the larger allocated budget, Support or Engineering, and by how much?"
    )
    p1 = {
        "source_id": "s1",
        "title": "[CORPUS/budget-fy2026-support/en] Support budget and spend FY2026",
        "span_text": "Allocated budget USD 100,000.00.",
        "dataset_bound": True,
    }
    p2 = {
        "source_id": "s2",
        "title": "[CORPUS/budget-fy2026-engineering/en] Engineering budget and spend FY2026",
        "span_text": "Allocated budget USD 250,000.00.",
        "dataset_bound": True,
    }
    assert record_facts.draft(comp, [p1, p2]) == []
    assert not record_facts.ambiguous(comp, [p1, p2])
    assert (
        record_facts.problem(comp, [{"text": "Engineering had USD 150,000 more."}], [p1, p2])
        is None
    )

    # Largest fulfilled sales phrasing matches deterministic family rank
    fam_q = "Which SKU had the largest fulfilled sales in the Cloud Suite family?"
    fam_p = {
        "source_id": "s1",
        "title": "[CORPUS/family-cloud-suite/en] Cloud Suite family fulfilled sales",
        "span_text": "Largest SKU PRD-0022 with USD 1,500,000.00.",
        "dataset_bound": True,
    }
    assert len(record_facts.draft(fam_q, [fam_p])) == 1


def test_legal_extract_reads_net_payment_terms_and_colon_governing_law() -> None:
    pay_span = lx.Span(0, 30, "Payment terms: NET_45 in USD.")
    pay_attr = lx.attribute_in("payment", pay_span)
    assert pay_attr is not None
    assert pay_attr.value == 45
    assert "NET_45" in pay_attr.display

    law_span = lx.Span(0, 46, "**Governing law:** United Arab Emirates.")
    law_attr = lx.attribute_in("governing_law", law_span)
    assert law_attr is not None
    assert law_attr.value == "United Arab Emirates"


def test_ranking_prefers_arabic_edition_when_asked_in_arabic() -> None:
    en = ranking.Candidate(
        "doc-en", "[CORPUS/office-alx/en] Alexandria office profile", "55 employees", False, 0.80
    )
    ar = ranking.Candidate(
        "doc-ar", "[CORPUS/office-alx/ar] ملف مكتب الإسكندرية", "55 employees يعمل هنا", False, 0.79
    )
    order_en = ranking.rank(
        "How many employees in Alexandria?",
        [en, ar],
        lambda s: set(s.lower().split()),
        prefer_arabic=False,
    )
    order_ar = ranking.rank(
        "How many employees in Alexandria?",
        [en, ar],
        lambda s: set(s.lower().split()),
        prefer_arabic=True,
    )
    assert order_en[0] == 0
    assert order_ar[0] == 1
