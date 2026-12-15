"""Regressions from the website QA of 2026-12-05 (output/reviews/enterprise-ai-os-web-qa-2026-12-05.json).

Figures from reference-data/niletech-0.1.6: Q1 2026, order date, FULFILLED, USD: 291 orders,
net USD 80,934,385.00, tax USD 11,330,813.90; of their invoices 46 were open and 24 overdue.
The model outputs below are the live Qwen3-14B-AWQ readings recorded for the QA prompts.
"""

from __future__ import annotations

from typing import Any

import pytest

from app.api.reports import _choose, _read
from app.documents.answers import EXPIRY_TEXT, unstated_expiry
from app.reporting.model_client import FakeModelClient
from app.reporting.prompts import report_messages
from app.reporting.requirements import is_order_identity_question
from app.reporting.router import after_correction, route
from app.tenancy.config import RUN_KIND_PACK
from tests.unit.test_chat_understanding import PROFILE, REFERENCE, ask, says
from tests.unit.test_documents_windows_and_services import passage, run_verify
from tests.unit.test_report_semantics import Q1 as Q1_INTENT
from tests.unit.test_report_semantics import ROW, claim

Q1 = "What were fulfilled sales in Q1 2026?"

# -- 1. the summary must describe what the query measures ---------------------------


@pytest.mark.parametrize(
    "text",
    [
        "The total tax collected was USD 11,330,813.90, resulting in gross sales of USD 92,265,198.90.",
        "Tax of USD 11,330,813.90 was paid on these orders.",
        "Customers were billed USD 92,265,198.90 in total.",
        "USD 92,265,198.90 was received from customers.",
        "Tax payments came to USD 11,330,813.90.",
        "Net sales of USD 80,934,385.00 were invoiced.",
    ],
)
def test_a_payment_or_collection_claim_is_refused(text: str) -> None:
    cites = [c for c in ("tax_amount", "gross_sales", "net_sales") if ROW_TEXT[c] in text]
    assert "payment_claim_not_in_evidence" in claim(text, cites)


ROW_TEXT = {
    "tax_amount": "11,330,813.90",
    "gross_sales": "92,265,198.90",
    "net_sales": "80,934,385.00",
}


@pytest.mark.parametrize(
    ("text", "cites"),
    [
        ("The tax on these orders was USD 11,330,813.90.", ["tax_amount"]),
        (
            "Tax was USD 11,330,813.90, resulting in gross sales of USD 92,265,198.90.",
            ["tax_amount", "gross_sales"],
        ),
        (
            "Net sales were USD 80,934,385.00 due to 291 fulfilled orders.",
            ["net_sales", "order_count"],
        ),
    ],
)
def test_the_tax_on_the_orders_is_still_published(text: str, cites: list[str]) -> None:
    assert claim(text, cites) == []


def test_the_summary_prompt_says_the_figures_are_not_payments_and_repairs_say_why() -> None:
    messages = report_messages(
        Q1_INTENT, PROFILE, ROW, ["sentence 3: payment_claim_not_in_evidence"]
    )
    assert "never say that sales or tax were collected, paid, received" in messages[1]["content"]
    assert "call tax_amount the tax on these orders" in messages[2]["content"]


# -- 2. the same Q1 question in other words -----------------------------------------


def other(question: str) -> str:
    return says("sales", question, periods=["Q1 2026"], want="other")


@pytest.mark.parametrize(
    ("typed", "reworded"),
    [
        (
            "What were net fulfilled sales for the first quarter of 2026 and how many orders was that?",
            "What were net fulfilled sales in Q1 2026 and how many orders were there?",
        ),
        (
            "what were net fulfiled sales for the first quater of 2026 and how many orders was that?",
            "What were net fulfilled sales in Q1 2026 and how many orders were there?",
        ),
        (
            "hey im pulling togethr the managment deck and i keep getting differnt totals from ppl. "
            "for the first quater of 2026, how much did we actualy sell on fulfiled orders befor tax? "
            "pls tell me how many orders are behind that too so i can chek my sheet.",
            "What were the total sales on fulfilled orders before tax in Q1 2026, and how many orders were there?",
        ),
        # The two Arabic prompts, as the model translated them.
        (
            "What was the net sales of completed orders in Q1 2026 before tax?",
            "What were net sales of completed orders in Q1 2026 before tax?",
        ),
        (
            "What is the net sales of completed orders in Q1 2026?",
            "What is the net sales of completed orders in Q1 2026?",
        ),
    ],
)
def test_the_reports_own_figures_in_other_words_get_the_q1_report(
    typed: str, reworded: str
) -> None:
    assert ask(typed, other(reworded)) == ("report", Q1)
    decision = route(Q1, PROFILE, REFERENCE)
    assert decision.kind == "sales_report" and decision.intent is not None
    assert decision.intent.period.label == "Q1 2026"


@pytest.mark.parametrize(
    ("typed", "reworded"),
    [
        (
            "What was the total value before tax of cancelled orders only in Q1 2026? Please exclude fulfilled and pending orders.",
            "What was the total value before tax of cancelled orders in Q1 2026?",
        ),
        (
            "How much were pending orders worth before tax in Q1 2026? Count only pending orders.",
            "What was the value of pending orders before tax in Q1 2026?",
        ),
        (
            "For Q1 2026, what were net fulfilled sales counting ONLY orders whose individual subtotal exceeded USD 100,000? I am looking for our large orders.",
            "What were net fulfilled sales in Q1 2026 for orders over USD 100,000?",
        ),
        (
            "For Q1 2026, what were net fulfilled sales counting ONLY orders whose individual subtotal was below USD 1,000?",
            "What were net fulfilled sales in Q1 2026 for orders under USD 1,000?",
        ),
        (
            "How much were our fulfilled sales to Boyd-Williams in Q1 2026?",
            "What were fulfilled sales to Boyd-Williams in Q1 2026?",
        ),
        (
            "how much were our fulfilled sales to boyd-williams in q1 2026?",
            "What were fulfilled sales to Boyd-Williams in Q1 2026?",
        ),
        ("how many laptops did we sell in q1 2026", "How many laptops were sold in Q1 2026?"),
        # The model dropped the name: the typed words still have it.
        (
            "What were fulfilled sales to Boyd-Williams in Q1 2026?",
            "What were fulfilled sales in Q1 2026?",
        ),
    ],
)
def test_other_definitions_and_filters_are_still_refused(typed: str, reworded: str) -> None:
    handler, asked = ask(typed, other(reworded))
    assert asked != Q1
    if handler == "report":  # the report's own rules refuse it
        assert route(asked, PROFILE, REFERENCE).kind == "unsupported"
    else:
        assert handler == "clarify"


def test_individual_order_lookup_routes_to_authorized_documents_not_q1_total() -> None:
    typed = "For Q1 2026, what were the net sales of order SO-001815 alone?"
    reworded = "What were the net sales of order SO-001815 in Q1 2026?"
    assert is_order_identity_question(typed) is True
    handler, asked = ask(typed, other(reworded))
    assert asked != Q1
    assert handler == "documents"
    # Without document access enabled, an individual order lookup must not fall back to SQL.
    read = _read(FakeModelClient({"understand": [other(reworded)]}), typed, False, ())
    chosen, _asked, _reply = _choose(typed, read, frozenset({RUN_KIND_PACK["report"]}))
    assert chosen.route == "clarify"
    assert chosen.reason == "order_record_unavailable"


# -- 5. an explicit correction of the period ----------------------------------------

CORRECTED = (
    "Our slide is about Q1 2026. Actually scratch that, I need Q2 2026 only. "
    "What were net fulfilled sales for Q2?"
)


def test_an_explicit_correction_uses_the_corrected_period() -> None:
    reading = says("sales", "What were net fulfilled sales in Q2 2026?", periods=["Q2 2026"])
    assert ask(CORRECTED, reading) == ("report", "What were fulfilled sales in Q2 2026?")
    # Without a usable reading the rules alone read the correction too.
    decision = route(CORRECTED, PROFILE, REFERENCE)
    assert decision.kind == "sales_report" and decision.intent is not None
    assert decision.intent.period.label == "Q2 2026"


@pytest.mark.parametrize(
    ("typed", "label"),
    [
        ("Sales for Q1 2026, no wait, Q2 2026", "Q2 2026"),
        ("Fulfilled sales in Q1 2026. Sorry, I meant March 2026.", "March 2026"),
        ("Q1 2026 sales. Use Q2 2026 instead.", "Q2 2026"),
    ],
)
def test_other_corrections(typed: str, label: str) -> None:
    decision = route(typed, PROFILE, REFERENCE)
    assert decision.intent is not None and decision.intent.period.label == label


@pytest.mark.parametrize(
    "typed",
    [
        "What were fulfilled sales in Q1 or Q2 2026?",
        "Show sales for Q2 2026 instead of Q1 2026",  # which one is dropped is not certain here
        "Our slide is about Q1 2026 and Q2 2026. What were net fulfilled sales?",
    ],
)
def test_ambiguous_periods_are_still_asked_about(typed: str) -> None:
    assert after_correction(typed) == typed
    assert route(typed, PROFILE, REFERENCE).kind == "clarify"


# -- 4. a part the policy does not answer is said, never invented -------------------

LEAVE = "## Conditions\n\n- Up to 5 unused days may be carried into the next year."
CARRY = (
    "I have 8 days of unused annual leave. Can I carry all 8 over into next year, "
    "and when do the carried days expire?"
)


def leave(**extra: Any) -> dict[str, Any]:
    return passage(LEAVE, title="Leave Policy", document_states_expiry=False, **extra)


def test_the_expiry_the_policy_does_not_state_is_said_to_be_unspecified() -> None:
    sentence = {
        "text": "No. Up to 5 unused days may be carried into the next year.",
        "cites": ["s1"],
        "quote": "Up to 5 unused days may be carried into the next year.",
    }
    answer = run_verify(CARRY, [sentence], leave())
    texts = [a["text"] for a in answer]
    assert any("5 unused days" in t for t in texts)
    assert texts[-1] == "The Leave Policy does not specify an expiry date for the carried days."
    assert answer[-1]["citations"] == []
    assert not any(ch.isdigit() for ch in texts[-1])  # no invented date


def test_never_said_when_the_document_has_expiry_wording() -> None:
    verified = [{"text": "Up to 5 days may be carried.", "quote": "Up to 5", "passage": leave()}]
    assert unstated_expiry(CARRY, verified) is not None
    stated = passage(LEAVE, title="Leave Policy", document_states_expiry=True)
    assert unstated_expiry(CARRY, [{**verified[0], "passage": stated}]) is None
    # A passage without the flag (an older run's state) never claims silence.
    assert unstated_expiry(CARRY, [{**verified[0], "passage": passage(LEAVE)}]) is None
    # An answer that already speaks of the expiry needs nothing more.
    said = {
        **verified[0],
        "text": "Carried days expire on 31 March.",
        "quote": "expire on 31 March",
    }
    assert unstated_expiry(CARRY, [said]) is None


def test_no_expiry_sentence_when_none_is_asked_or_nothing_was_verified() -> None:
    verified = [{"text": "Up to 5 days may be carried.", "quote": "Up to 5", "passage": leave()}]
    assert unstated_expiry("Can I carry 8 days over?", verified) is None
    assert unstated_expiry(CARRY, []) is None


@pytest.mark.parametrize(
    "text",
    [
        "Carried days expire on 31 March.",
        "Unused days lapse.",
        "must be used by the end of Q1",
        "valid until June",
    ],
)
def test_expiry_wording_is_recognised(text: str) -> None:
    assert EXPIRY_TEXT.search(text)
