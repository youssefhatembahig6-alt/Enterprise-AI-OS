"""The Consultant's sales analysis on a ledger of a few orders with known amounts: ties, equal
and empty periods, orders without a customer, a region or product lines, two currencies, a month
covered in part, receivables beside Odoo, and targets that documents state."""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from decimal import Decimal
from typing import Any

import pytest

from app.reporting.model_client import FakeModelClient
from tests.integration import sales_ledger as ledger
from tests.integration import test_consultant as base
from tests.integration import test_riyadh_evaluation as evaluation
from tests.integration.conftest import owner_exec
from tests.integration.document_support import auth, wait_status
from tests.integration.sales_ledger import DELTA, ORCHID, PALM, ROUTER, SPHINX, SWITCH, UNNAMED
from tests.integration.test_consultant import EXEC, FINANCE, Env, brief_of, run_stats, upload
from tests.integration.test_consultant_operations import states

env = base.env
model = base.model
live = base.live

ONLY_SALES = {"sources": ["sales_reports"]}
WITH_DOCUMENTS = ["sales_reports", "documents", "policies"]


@pytest.fixture(scope="module", autouse=True)
def records(env: Env) -> None:
    ledger.fill(env.db)


def told(env: Env, question: str, who: str = FINANCE, **body: Any) -> dict[str, Any]:
    return brief_of(env.consult(who, question, consultant=body or ONLY_SALES))


def said(env: Env, question: str) -> str:
    return str(told(env, question)["recommendation"]["text"])


# -- order -----------------------------------------------------------------------------------------


def test_equal_customers_share_a_place_and_the_unnamed_order_is_only_in_the_total(
    env: Env,
) -> None:
    text = said(env, "Who are our top three customers in Q1 2026?")
    # USD 195,000 in all, 90,000 of it from an order whose register names no customer.
    assert f"1. {DELTA} (USD 40,000, 20.5% of the total, tied)" in text
    assert f"1. {PALM} (USD 40,000, 20.5%, tied)" in text
    assert f"3. {ORCHID} (USD 25,000, 12.8%)" in text
    brief = told(env, "Who are our top three customers in Q1 2026?")
    assert any("USD 90,000.00 across 1 of 4 orders" in f["text"] for f in brief["facts"])
    assert UNNAMED not in json.dumps(brief)
    single = said(env, "Which customer bought the most in Q1 2026?")
    assert f"{DELTA} and {PALM} tie for the highest" in single and "90,000" not in single


def test_a_tie_is_broken_by_a_changed_amount_and_not_by_the_name(env: Env) -> None:
    with ledger.changed(env.db, "L-05", 40001):
        text = said(env, "Which customer bought the most in Q1 2026?")
    assert text.startswith(f"{PALM} has the highest") and "USD 40,001" in text
    assert "tie" not in text


def test_a_place_without_a_name_is_not_ranked(env: Env) -> None:
    text = said(env, "Which region sold the most in Q1 2026?")
    assert text.startswith("Europe has the highest") and "USD 65,000, 33.3% of the total" in text
    brief = told(env, "Rank our regions by sales in Q1 2026.")
    assert "Unspecified" not in brief["recommendation"]["text"]
    assert any("region is not recorded for some orders" in f["text"] for f in brief["facts"])


def test_missing_product_lines_are_said_beside_the_product_figures(env: Env) -> None:
    brief = told(env, "Which product sold the most in Q1 2026?")
    text = brief["recommendation"]["text"]
    assert "tie for the highest" in text and ROUTER in text and "USD 40,000 each" in text
    assert "no complete product lines" in text and "the order may change" in text
    assert states(brief)["sales_reports"] == "partial"
    # In a quarter where every order has its lines there is nothing to say.
    whole = told(env, "Which product sold the most in Q2 2026?")
    assert whole["recommendation"]["text"].startswith(f"{SWITCH} has the highest")
    assert "product lines" not in whole["recommendation"]["text"]
    assert states(whole)["sales_reports"] == "complete"


def test_a_cancelled_order_is_not_a_sale(env: Env) -> None:
    brief = told(env, "Rank our customers by revenue in Q1 2026.")
    assert SPHINX not in json.dumps(brief) and "999" not in json.dumps(brief)


@pytest.mark.parametrize(
    ("question", "amount"),
    [
        (f"What were sales to {PALM} in Q1 2026?", "USD 40,000"),
        (f"How much did {DELTA} buy in Q2 2026?", "USD 55,000"),
        ("What were sales in Egypt in Q2 2026?", "USD 105,000"),
    ],
)
def test_one_customer_or_country_has_its_own_figure(env: Env, question: str, amount: str) -> None:
    text = said(env, question)
    assert text.startswith("Verified net sales, ") and amount in text and "135,000" not in text


def test_two_named_customers_are_set_side_by_side(env: Env) -> None:
    text = said(env, f"Compare {PALM} and {DELTA} sales in Q2 2026.")
    assert text.index(f"1. {DELTA} (USD 55,000") < text.index(f"2. {PALM} (USD 30,000")
    assert ORCHID not in text


def test_the_share_of_one_product(env: Env) -> None:
    text = said(env, f"What share of sales came from {SWITCH} in Q2 2026?")
    assert text.startswith(f"{SWITCH}: 40.7% of verified net sales in Q2 2026")
    assert "USD 55,000 of USD 135,000" in text


def test_a_name_the_records_do_not_hold_is_not_answered_with_the_company(env: Env) -> None:
    brief = told(env, "What were sales to Falcon Shipping in Q1 2026?")
    assert brief["status"] == "insufficient_evidence" and "USD" not in json.dumps(brief)


# -- change ----------------------------------------------------------------------------------------


def test_the_change_is_stated_in_the_order_of_time(env: Env) -> None:
    down = "Net sales fell by USD 60,000 (30.8%), from USD 195,000 in Q1 2026 to USD 135,000 in Q2"
    for question in (
        "Did sales grow from Q1 2026 to Q2 2026?",
        "Did sales grow from Q2 2026 to Q1 2026?",
        "Compare Q2 2026 with Q1 2026 sales.",
        "Were sales in Q2 2026 higher than the quarter before?",
    ):
        assert down in said(env, question), question
    # The same two ends added up.
    assert "USD 330,000 in January to June 2026" in said(
        env, "How much did we sell from Q1 to Q2 2026 combined?"
    )


def test_orders_are_counted_when_their_number_is_asked_for(env: Env) -> None:
    for question in (
        "Did customer orders increase from Q4 2025 to Q1 2026?",
        "Have orders risen from Q4 2025 to Q1 2026?",
        "How many orders did we get in Q4 2025 and Q1 2026?",
    ):
        text = said(env, question)
        assert text.startswith("Verified orders: 1 in Q4 2025 and 4 in Q1 2026"), (question, text)
        assert "USD" not in text
    value = said(env, "Did the value of orders increase from Q4 2025 to Q1 2026?")
    assert "Verified orders" not in value


def test_equal_and_empty_quarters(env: Env) -> None:
    same = told(env, "Did sales grow from Q3 2025 to Q4 2025?")
    assert same["recommendation"]["text"].startswith("Net sales did not change, from USD 5,000")
    zero = told(env, "Did sales grow from Q2 2025 to Q3 2025?")
    text = zero["recommendation"]["text"]
    assert "rose by USD 5,000, from USD 0 in Q2 2025 to USD 5,000 in Q3 2025" in text
    assert "No percentage is given: the first amount is zero." in text
    assert [c["kind"] for c in zero["calculations"]] == ["difference"]
    gone = said(env, "Did sales grow from Q1 2025 to Q2 2025?")
    assert "USD 1,000" in gone and "USD 0" in gone
    # No order in a quarter that the data covers is a verified zero, not missing data.
    nothing = told(env, "What were sales in Q2 2025?")
    assert "USD 0 in Q2 2025" in nothing["recommendation"]["text"]
    assert any("Verified zero" in f["text"] for f in nothing["facts"])


@pytest.mark.parametrize(
    ("amount", "shown"),
    [
        (30000, "fell by USD 60,000 (30.8%)"),
        (90000, "did not change, from USD 195,000"),
        (90100, "rose by USD 100 (0.1%)"),
        (90001, "rose by USD 1 (<0.1%)"),
    ],
)
def test_the_direction_and_the_percentage_follow_the_amounts(
    env: Env, amount: int, shown: str
) -> None:
    with ledger.changed(env.db, "L-10", amount):
        assert shown in said(env, "Did sales grow from Q1 2026 to Q2 2026?")


def test_the_product_that_grew_most_counts_only_the_two_quarters(env: Env) -> None:
    text = said(env, "Which product grew most from Q1 to Q2 2026?")
    assert text.startswith(f"{SWITCH} grew most")
    assert "from USD 25,000 in Q1 2026 to USD 55,000 in Q2 2026, up USD 30,000 (120%)" in text


# -- coverage --------------------------------------------------------------------------------------


def test_a_year_covered_in_part_names_the_days_on_each_side(env: Env) -> None:
    brief = told(env, "What were sales in 2026?")
    text = brief["recommendation"]["text"]
    assert "USD 342,000 in 1 January to 20 July 2026" in text
    assert "ends on 20 July 2026" in text and "21 July to 31 December 2026" in text
    assert states(brief)["sales_reports"] == "partial"


@pytest.mark.parametrize(
    "question",
    [
        "What were sales in July 2026?",
        "Compare June with July 2026 sales.",
        "Did sales grow from 2025 to 2026?",
        "What were sales in August 2026?",
        "Which customer bought the most in July 2026?",
    ],
)
def test_a_period_that_is_not_complete_is_not_compared_or_replaced(env: Env, question: str) -> None:
    brief = told(env, question)
    text = brief["recommendation"]["text"]
    assert brief["status"] == "insufficient_evidence" and "USD" not in json.dumps(brief)
    assert "No complete verified sales are available" in text and "no other period" in text
    assert any("5 January 2025 to 20 July 2026" in m for m in brief["missing"])


# -- currencies ------------------------------------------------------------------------------------


def test_two_currencies_are_stated_apart_and_never_added(env: Env) -> None:
    for question in ("What were sales in Q1 2025?", "What are our total sales?"):
        text = said(env, question)
        assert "EUR 700" in text and re.search(r"USD (1,000|353,000)\b", text)
        assert "never added together" in text
        assert "1,700" not in text and "353,700" not in text
    ranked = said(env, "Rank our customers by revenue in Q1 2025.")
    assert f"1. {DELTA} (EUR 700" in ranked and f"1. {PALM} (USD 1,000" in ranked


# -- receivables -----------------------------------------------------------------------------------


def test_the_register_states_what_is_open_and_what_is_overdue(env: Env) -> None:
    text = said(env, "How much do customers owe us according to our sales records?")
    assert "USD 41,400 outstanding on 4 invoices" in text and "as of 20 July 2026" in text
    assert "USD 14,700 overdue on 2 invoices" in text and "40,000" not in text
    for question in (
        "Who owes us the most in our sales register?",
        "Which customers owe us money according to the sales register?",
    ):
        text = said(env, question)
        assert text.index(f"1. {DELTA} (USD 30,000)") < text.index(f"2. {PALM} (USD 5,700, tied)")
        assert f"2. {SPHINX} (USD 5,700, tied)" in text
        assert "All customers together: USD 41,400." in text


def test_the_register_and_odoo_are_never_one_figure(env: Env, live: Callable[..., None]) -> None:
    question = "Give a short brief on collections using Odoo invoices and our sales register."
    live("odoo", base.ODOO_POLICIES, "1")
    brief = told(env, question, sources=["sales_reports", "odoo"])
    text = brief["recommendation"]["text"]
    assert "USD 41,400 outstanding" in text and "Odoo" in text
    assert states(brief)["odoo"] in ("complete", "partial")
    assert "are not added together or matched" in text or "not added" in text
    kinds = {e["source_type"] for e in brief["evidence"]}
    assert {"sql_report"} < kinds


# -- targets ---------------------------------------------------------------------------------------

APPROVED = """# Sales targets 2026

Status: Approved
Approval date: 2026-01-04

The net sales target for H1 2026 is USD 300,000.
The net sales target for Q2 2026 in the Gulf is USD 90,000.
"""


@contextmanager
def document(env: Env, text: str, name: str, department: str = "finance") -> Iterator[str]:
    made = upload(env.client, env.db, name, "Sales targets 2026", department, "internal",
                  text.encode())  # fmt: skip
    try:
        assert wait_status(env.db, made, {"ready", "failed"}) == "ready"
        yield made
    finally:
        gone = env.client.delete(
            f"/api/v1/documents/{made}", headers=auth(env.token("niletech/access-admin"))
        )
        assert gone.status_code in (200, 202, 204), gone.text


MEETING = "Did we meet our sales target for the first half of 2026?"


def test_an_approved_target_for_the_same_dates_is_compared(env: Env) -> None:
    with document(env, APPROVED, "sales-targets-2026.md"):
        brief = told(env, MEETING, sources=WITH_DOCUMENTS)
        text = brief["recommendation"]["text"]
        assert "USD 330,000" in text and "USD 300,000" in text and "USD 30,000" in text
        assert "110%" in text or "110.0%" in text
        kinds = {c["kind"]: c for c in brief["calculations"]}
        assert Decimal(str(kinds["difference"]["result"])) == 30000
        # Both sides are cited: the document line and the verified query.
        basis = set(brief["recommendation"]["basis"])
        cited = {e["source_type"] for e in brief["evidence"] if e["id"] in basis}
        assert "sql_report" in cited and cited & {"document", "policy"}
        assert not any("approved sales target" in m for m in brief["missing"])
        # The same document does not give a target for another period.
        other = told(env, "Did we meet our sales target for Q1 2026?", sources=WITH_DOCUMENTS)
        assert any("approved sales target" in m for m in other["missing"])
        assert "300,000" not in other["recommendation"]["text"]
        # Someone who may read neither the file nor the sales gets neither.
        hidden = told(env, MEETING, who=EXEC, sources=WITH_DOCUMENTS)
        assert "300,000" not in json.dumps(hidden) and "330,000" not in json.dumps(hidden)


@pytest.mark.parametrize(
    "text",
    [
        APPROVED.replace("Status: Approved\nApproval date: 2026-01-04", "Status: Draft"),
        APPROVED.replace("Status: Approved\nApproval date: 2026-01-04\n", ""),
        APPROVED.replace("USD 300,000", "EUR 300,000"),
        APPROVED.replace("for H1 2026", "for H1 2027"),
        APPROVED.replace("for H1 2026", "for H1 2026 from new customers"),
        APPROVED.replace("The net sales target", "The gross sales target"),
        APPROVED + "The revised net sales target for H1 2026 is USD 410,000.\n"
        "The net sales target for H1 2026 is USD 290,000.\n",
    ],
    ids=["draft", "no status", "euro", "other year", "part", "gross", "two amounts"],
)
def test_a_target_that_is_not_comparable_stays_unknown(env: Env, text: str) -> None:
    with document(env, text, "sales-targets-other.md"):
        brief = told(env, MEETING, sources=WITH_DOCUMENTS)
    said_ = brief["recommendation"]["text"]
    assert "USD 330,000" in said_ and "300,000" not in said_ and "290,000" not in said_
    assert "actual sales are not compared with a target" in said_
    assert any("approved sales target" in m for m in brief["missing"])
    assert not brief["calculations"]


# -- Arabic ----------------------------------------------------------------------------------------


def test_the_arabic_answer_keeps_ties_zeroes_and_currencies(
    env: Env, model: Callable[[FakeModelClient], None]
) -> None:
    def arabic(question: str, english: str) -> str:
        model(evaluation.translator(english))
        brief = told(env, question)
        return re.sub("[\u2066-\u2069]", "", brief["arabic"]["recommendation/text"])

    text = arabic("من هم أكبر ثلاثة عملاء في الربع الأول من 2026؟",
                  "Who are our three largest customers in Q1 2026?")  # fmt: skip
    assert f"1. {DELTA} (USD 40,000" in text and f"1. {PALM} (USD 40,000" in text
    text = arabic("هل زادت المبيعات من الربع الثاني إلى الربع الثالث من عام 2025؟",
                  "Did sales increase from Q2 2025 to Q3 2025?")  # fmt: skip
    assert "USD 5,000" in text and "USD 0" in text and "%" not in text
    text = arabic("كم بلغت المبيعات في الربع الأول من 2025؟", "What were sales in Q1 2025?")
    assert "EUR 700" in text and "USD 1,000" in text


# -- a read that fails -------------------------------------------------------------------------------


def test_a_failed_read_is_not_told_as_missing_access_and_never_asks_the_model(
    env: Env, model: Callable[[FakeModelClient], None], monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.reporting.executor import QueryError

    fake = FakeModelClient({})
    model(fake)
    real = env.workflow._query

    def broken(state: Any, sql: str) -> Any:
        if "sum(" in sql:
            raise QueryError("query_statement_timeout", "too slow")
        return real(state, sql)

    monkeypatch.setattr(env.workflow, "_query", broken)
    stream = env.consult(FINANCE, "What were sales in Q1 2026?", consultant=ONLY_SALES)
    brief = brief_of(stream)
    text = brief["recommendation"]["text"]
    assert "USD" not in json.dumps(brief) and "available to you" not in text
    assert states(brief)["sales_reports"] == "unavailable"
    assert run_stats(env, stream.run_id)["rejections"] and fake.calls == []
    assert (
        owner_exec(
            env.db, "SELECT count(*) FROM report_evidence WHERE run_id = :r", {"r": stream.run_id}
        ).scalar_one()
        == 0
    )
