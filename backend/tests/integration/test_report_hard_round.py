"""Regression cases from the 28-question hard test of 7 Dec 2026, end to end on real
PostgreSQL with the vendored NileTech data and a scripted model double.

Expected figures are worked out here with SQL from the same tables, so the cases hold for
any data, not only this snapshot."""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.main import create_app
from app.reporting.analysis import ordinal
from app.reporting.model_client import FakeModelClient
from tests.integration.conftest import DbHarness, report_settings
from tests.integration.report_support import Stream, ask, auth, token_for

FINANCE = "niletech/finance-reader"
OK = json.dumps({"answers": True})
BAD = json.dumps({"measures": ["profit"], "group_by": [], "periods": {"one": "2025"}})
REJECTED = {"plan": [BAD, BAD, BAD]}

# Units and net sales of every product in 2025 (fulfilled orders), with both ranks.
PRODUCTS_2025 = """
WITH x AS (
  SELECT p.name, sum(l.quantity) AS u, sum(l.line_total) AS s
  FROM sales_orders o
  JOIN sales_order_lines l ON l.tenant_id = o.tenant_id AND l.order_id = o.id
  JOIN sales_products p ON p.tenant_id = l.tenant_id AND p.id = l.product_id
  WHERE o.status = 'FULFILLED' AND o.order_date BETWEEN '2025-01-01' AND '2025-12-31'
  GROUP BY 1
)
SELECT name, u,
  (SELECT count(*) FROM x y WHERE y.u > x.u) + 1 AS ru,
  (SELECT count(*) FROM x y WHERE y.s > x.s) + 1 AS rs,
  (SELECT count(*) FROM x) AS n
FROM x ORDER BY u DESC, name
"""

Q7 = (
    "In 2025, which product sold the fewest fulfilled units, and where did it rank by net "
    "sales among all products? Name any ties."
)
Q7_PLAN = json.dumps(
    {
        "measures": ["units", "net_sales"],
        "group_by": ["product"],
        "periods": {"one": "2025"},
        "sort": "asc",
        "top": 1,
    }
)
Q28 = (
    "Take the top 5 products by 2025 units. For each, give its net sales rank among all "
    "products, and say which of the five has the biggest gap between its units rank and its "
    "sales rank."
)
Q28_PLAN = json.dumps(
    {
        "measures": ["units", "net_sales"],
        "group_by": ["product"],
        "periods": {"one": "2025"},
        "sort": "desc",
        "top": 5,
    }
)


@pytest.fixture
def make_client(report_db: DbHarness, stub_http_url: str) -> Iterator[Callable[..., TestClient]]:
    clients: list[TestClient] = []

    def build(model: Any = None) -> TestClient:
        settings = report_settings(report_db, stub_http_url, REPORT_PLANNER=True)
        client = TestClient(create_app(settings, model=model))
        client.__enter__()
        clients.append(client)
        return client

    yield build
    for client in clients:
        client.__exit__(None, None, None)


def fetch(db: DbHarness, sql: str) -> list[Any]:
    with db.owner_engine.connect() as conn:
        return list(conn.execute(text(sql)).all())


def text_of(stream: Stream) -> str:
    return " ".join(f.data["text"] for f in stream.of("token") if f.data["part"] == "text")


def labels_of(client: TestClient, token: str, stream: Stream) -> list[str]:
    assert stream.done["outcome"] == "published", stream.raw[-1200:]
    run = client.get(f"/api/v1/runs/{stream.run_id}", headers=auth(token)).json()
    labels: list[str] = run["result"]["table"].get("row_labels") or []
    return labels


def ask_as_finance(
    make_client: Callable[..., TestClient], report_db: DbHarness, script: dict[str, Any], q: str
) -> tuple[TestClient, str, Stream]:
    client = make_client(FakeModelClient(script))
    token = token_for(client, report_db, FINANCE)
    return client, token, ask(client, token, q, mode="report")


@pytest.mark.parametrize(
    "script",
    [{"plan": [Q7_PLAN], "plan_check": [OK]}, REJECTED],
    ids=["model-plan", "plans-rejected"],
)
def test_the_fewest_units_product_is_ranked_among_every_product(
    make_client: Callable[..., TestClient], report_db: DbHarness, script: dict[str, Any]
) -> None:  # Q7: once ranked "1 of 1" among the one row the query kept
    products = fetch(report_db, PRODUCTS_2025)
    fewest = products[-1]
    client, token, stream = ask_as_finance(make_client, report_db, script, Q7)
    assert fewest.name in labels_of(client, token, stream)
    said = text_of(stream)
    assert f"{fewest.name} had the fewest units sold" in said
    assert f"ranks {fewest.rs} of {fewest.n}" in said
    assert f"of {fewest.n}" in said and "1 of 1" not in said


@pytest.mark.parametrize(
    "script",
    [{"plan": [Q28_PLAN], "plan_check": [OK]}, REJECTED],
    ids=["model-plan", "plans-rejected"],
)
def test_each_of_the_top_five_gets_both_ranks_and_the_widest_gap(
    make_client: Callable[..., TestClient], report_db: DbHarness, script: dict[str, Any]
) -> None:  # Q28: once answered as a plain top 5 with no ranks and no note
    products = fetch(report_db, PRODUCTS_2025)
    top = products[:5]
    client, token, stream = ask_as_finance(make_client, report_db, script, Q28)
    assert labels_of(client, token, stream) == [p.name for p in top]
    said = text_of(stream)
    for p in top:
        assert f"{p.name} ({ordinal(p.ru)} by units sold, {ordinal(p.rs)} by net sales" in said
    widest = max(abs(p.ru - p.rs) for p in top)
    leaders = [p.name for p in top if abs(p.ru - p.rs) == widest]
    assert f"The biggest gap between the two ranks is {leaders[0]}" in said
    assert f"{widest} places" in said


def test_a_two_day_comparison_the_model_refuses_is_planned_by_the_rules(
    make_client: Callable[..., TestClient], report_db: DbHarness
) -> None:  # Q11: "Compare" made the fixed router's reason "comparison", which blocked the rules
    unsupported = json.dumps({"unsupported": "percentage change without time span"})
    question = (
        "Compare Gulf fulfilled net sales on 5 January 2025 and 6 January 2025. Give both "
        "days, the dollar change, and whether a percentage change makes sense."
    )
    first = fetch(
        report_db,
        "SELECT coalesce(sum(subtotal), 0) AS s FROM sales_orders WHERE status = 'FULFILLED' "
        "AND region = 'GULF' AND order_date = '2025-01-05'",
    )[0].s
    client, token, stream = ask_as_finance(
        make_client, report_db, {"plan": [unsupported]}, question
    )
    assert labels_of(client, token, stream) == ["5 January 2025", "6 January 2025"]
    if first == 0:
        assert "a percentage change is not defined" in text_of(stream)


def test_a_forecast_the_model_refuses_stays_refused(
    make_client: Callable[..., TestClient], report_db: DbHarness
) -> None:
    unsupported = json.dumps({"unsupported": "a forecast"})
    _, _, stream = ask_as_finance(
        make_client,
        report_db,
        {"plan": [unsupported]},
        "Compare Gulf net sales in Q1 2025 with our forecast for Q1 2027.",
    )
    assert stream.done["outcome"] == "abstained"


def test_the_largest_change_in_share_is_stated_and_a_wrong_claim_is_rejected(
    make_client: Callable[..., TestClient], report_db: DbHarness
) -> None:  # Q4: the summary named North Africa although Gulf's share moved further
    shares = fetch(
        report_db,
        """
        WITH x AS (
          SELECT extract(year FROM order_date) AS y, region, sum(subtotal) AS s
          FROM sales_orders WHERE status = 'FULFILLED'
            AND (order_date BETWEEN '2025-01-01' AND '2025-03-31'
              OR order_date BETWEEN '2026-01-01' AND '2026-03-31')
          GROUP BY 1, 2
        ), y AS (SELECT *, 100 * s / sum(s) OVER (PARTITION BY y) AS sh FROM x)
        SELECT a.region, b.sh - a.sh AS pp
        FROM y a JOIN y b ON a.region = b.region AND b.y = 2026 WHERE a.y = 2025
        ORDER BY abs(b.sh - a.sh) DESC
        """,
    )
    names = {"GULF": "Gulf", "NORTH_AFRICA": "North Africa", "EMEA": "EMEA", "EUROPE": "Europe"}
    leader, other = names[shares[0].region], names[shares[1].region]
    wrong = json.dumps({"sentences": [f"{other}'s share of company net sales changed the most."]})
    plan = json.dumps(
        {
            "measures": ["net_sales"],
            "group_by": ["region"],
            "periods": {"each": ["Q1 2025", "Q1 2026"]},
        }
    )
    question = (
        "Between Q1 2025 and Q1 2026, which region's share of company net sales changed the "
        "most in percentage points? Use each quarter's own company total."
    )
    client, token, stream = ask_as_finance(
        make_client,
        report_db,
        {"plan": [plan], "plan_check": [OK], "summary": [wrong, wrong, wrong]},
        question,
    )
    labels_of(client, token, stream)
    said = text_of(stream)
    assert stream.done["verification"]["narrative"] == "calculated"
    assert f"The largest change in share in percentage points was {leader}," in said
    assert f"{other}'s share of company net sales changed the most" not in said


def test_which_grew_more_by_amount_across_dollars_and_orders_is_rejected(
    make_client: Callable[..., TestClient], report_db: DbHarness
) -> None:  # Q16
    wrong = json.dumps(
        {"sentences": ["Net sales grew more by amount, while orders grew more by percent."]}
    )
    plan = json.dumps(
        {
            "measures": ["net_sales", "orders"],
            "group_by": [],
            "periods": {"each": ["Q2 2025", "Q1 2026"]},
        }
    )
    client, token, stream = ask_as_finance(
        make_client,
        report_db,
        {"plan": [plan], "plan_check": [OK], "summary": [wrong, wrong, wrong]},
        "Compare Q2 2025 with Q1 2026: net sales and orders. Which grew more?",
    )
    labels_of(client, token, stream)
    assert stream.done["verification"]["narrative"] == "calculated"
    assert "grew more by amount" not in text_of(stream)


def test_a_year_that_frames_two_named_months_is_not_reported_as_unanswered(
    make_client: Callable[..., TestClient], report_db: DbHarness
) -> None:  # Q27: "Not answered here: the period Q1 2026"
    question = (
        "In Q1 2026, how many distinct customers ordered from the Gulf in January, in "
        "February, in both months, and in either month? Don't add the monthly counts."
    )
    client, token, stream = ask_as_finance(make_client, report_db, REJECTED, question)
    assert labels_of(client, token, stream)[:2] == ["January 2026", "February 2026"]
    said = text_of(stream)
    assert "Not answered here" not in said
    assert "in both" in said


def test_a_bottom_list_is_called_the_bottom(
    make_client: Callable[..., TestClient], report_db: DbHarness
) -> None:  # Q19: "the top 2 together" for the two lowest regions
    plan = json.dumps(
        {
            "measures": ["net_sales"],
            "group_by": ["region"],
            "periods": {"one": "2025"},
            "sort": "asc",
            "top": 2,
        }
    )
    question = (
        "Which are the bottom 2 regions by net sales in 2025, what share of the total did each "
        "make, and what share did the two make together?"
    )
    client, token, stream = ask_as_finance(
        make_client, report_db, {"plan": [plan], "plan_check": [OK]}, question
    )
    labels_of(client, token, stream)
    said = text_of(stream)
    assert "The bottom 2 together" in said
    assert "The top 2" not in said and "The highest net sales" not in said


def test_a_margin_question_is_refused_without_a_model_call(
    make_client: Callable[..., TestClient], report_db: DbHarness
) -> None:  # Q21: once sent to a document search that found nothing
    model = FakeModelClient({})
    client = make_client(model)
    token = token_for(client, report_db, FINANCE)
    stream = ask(
        client,
        token,
        "What was our gross margin on Workflow Automation Platform in 2025?",
        mode="report",
    )
    assert stream.done["outcome"] == "abstained"
    assert "selling prices, not costs" in stream.raw
    assert model.calls == []
