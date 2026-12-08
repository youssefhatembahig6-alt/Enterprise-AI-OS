"""Dec 8 hard-test fixes: a tunnel blip retried once, the largest order's and tax's share,
product tiers, quotes from bold table rows, a limit compared with the asked amount, and
policy lines restated with their currency and their "above" (no network, no model)."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from app.documents import answers
from app.reporting import analysis as an
from app.reporting import model_client
from app.reporting import requirements as req
from tests.unit.test_model_client import chunk, client_with, sse
from tests.unit.test_report_requirements import VOCAB


def plan_for(raw: dict[str, Any], question: str) -> an.Plan:
    needs = req.read_needs(question, VOCAB)
    return req.complete(an.read_plan(json.dumps(raw), question, VOCAB), needs)


# -- the model gateway ------------------------------------------------------------------


def test_a_brief_tunnel_failure_is_tried_once_more(monkeypatch: Any) -> None:
    monkeypatch.setattr(model_client, "RETRY_PAUSE_SECONDS", 0)
    calls: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        if len(calls) == 1:
            return httpx.Response(503, json={})
        return httpx.Response(200, content=sse([chunk("ok", "stop")]))

    result = client_with(handler).chat(
        [{"role": "user", "content": "x"}], purpose="report", max_tokens=3
    )
    assert result.text == "ok" and len(calls) == 2


def test_a_refused_sign_in_is_not_retried(monkeypatch: Any) -> None:
    monkeypatch.setattr(model_client, "RETRY_PAUSE_SECONDS", 0)
    calls: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        return httpx.Response(401, json={})

    with pytest.raises(model_client.GatewayAuthError):
        client_with(handler).chat([{"role": "user", "content": "x"}], purpose="sql", max_tokens=1)
    assert len(calls) == 1


# -- reports ------------------------------------------------------------------------------


def test_the_new_measures_are_named_and_never_added_up() -> None:
    plan = an.read_plan(
        json.dumps({"measures": ["net_sales", "tax_rate"], "periods": ["2025"]}),
        "Tax rate in 2025",
        VOCAB,
    )
    assert plan.measures == ("net_sales", "tax_pct")
    for key in ("largest_order", "largest_order_pct", "tax_pct"):
        assert an.measure(key).key == key
        assert not an.additive(plan, key)


def test_the_largest_orders_share_is_of_the_groups_own_sales() -> None:
    question = "In 2025, what share of each region's net sales came from its largest order?"
    plan = plan_for(
        {"measures": ["largest_order"], "group_by": ["region"], "periods": ["2025"]}, question
    )
    assert plan.measures == ("net_sales", "largest_order_pct")
    assert not plan.shares
    assert req.unmet(plan, req.read_needs(question, VOCAB)) == []


def test_tax_as_a_percentage_of_net_sales_is_a_ratio() -> None:
    question = "What was the total tax in 2025, and what percentage of net sales was it?"
    plan = plan_for({"measures": ["net_sales", "tax"], "periods": ["2025"]}, question)
    assert "tax_pct" in plan.measures
    assert req.unmet(plan, req.read_needs(question, VOCAB)) == []


def test_a_named_tier_puts_the_tier_beside_each_product() -> None:
    question = "Which product sold the most units in H1 2026? Give its tier."
    plan = plan_for(
        {"measures": ["units"], "group_by": ["product"], "periods": ["H1 2026"]}, question
    )
    assert "product_tier" in plan.extras
    assert "p.tier" in an._dim_sql(plan, "product")


# -- document answers ---------------------------------------------------------------------


def test_a_quote_from_a_bold_table_row_is_found_in_the_source() -> None:
    source = "| **BD3** | **Book accruals** for items of USD 10,000 or more**;** sign-off |"
    span = answers.locate_quote(source, "BD3 Book accruals for items of USD 10,000 or more;")
    assert span is not None
    start, end = span
    assert source[start:end].startswith("BD3") and source[start:end].endswith(";")


def test_an_asked_amount_is_compared_with_a_written_limit() -> None:
    quote = "Accrue every item of USD 10,000 or more."
    said = answers.prose_comparison(quote, "Do I accrue an invoice of USD 12,000?")
    assert said == "Your USD 12,000 is within “USD 10,000 or more”."
    below = answers.prose_comparison(quote, "Do I accrue an invoice of USD 9,000?")
    assert below is not None and "outside" in below
    assert answers.prose_comparison(quote, "Do I accrue an invoice of EUR 12,000?") is None


def test_a_bare_amount_gets_the_currency_its_policy_states() -> None:
    passage = {
        "span_text": "- Approval Threshold: 500\n- Currency: USD\n- Receipt Required Above: 25"
    }
    quote = "- Approval Threshold: 500"
    assert (
        answers._with_currency("The approval threshold is 500.", quote, passage)
        == "The approval threshold is USD 500."
    )
    assert answers._with_currency("It is USD 500.", quote, passage) == "It is USD 500."
    days = "- Advance Booking Days: 14"
    assert answers._with_currency("Book 14 days ahead.", days, passage) == "Book 14 days ahead."


def test_a_line_that_says_above_must_stay_above() -> None:
    quote = "- Receipt Required Above: 25"
    assert answers._lost_sense("A receipt is needed above USD 25.", quote) is None
    feedback = answers._lost_sense("The minimum amount needing a receipt is 25.", quote)
    assert feedback is not None and "say above 25" in feedback


def test_one_filtered_tier_is_not_repeated_beside_each_product() -> None:
    question = "In Q4 2025, rank the two best-selling products in the Enterprise tier."
    plan = plan_for(
        {
            "measures": ["net_sales"],
            "group_by": ["product"],
            "periods": ["Q4 2025"],
            "filters": {"tier": ["Enterprise"]},
        },
        question,
    )
    assert "product_tier" not in plan.extras
