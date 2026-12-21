"""Regression cases from the strict desktop run of 7 Dec 2026, end to end on real PostgreSQL
with the vendored NileTech data (which ends on 30 Jun 2026) and a scripted model double.

Each case checks the exact figures of the question, through the model's plan and through
the plan the rules write when every model plan is rejected."""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.main import create_app
from app.reporting.model_client import FakeModelClient
from tests.integration.conftest import DbHarness, report_settings
from tests.integration.report_support import Stream, ask, auth, token_for

FINANCE = "niletech/finance-reader"
OK = json.dumps({"answers": True})
NO = json.dumps({"answers": False, "problem": "the plan does not answer the question"})
BAD = json.dumps({"measures": ["profit"], "group_by": [], "periods": {"one": "Q2 2025"}})

F_QUESTION = (
    "In Q2 2025, how many fulfilled orders included Workflow Automation Platform 2, and how "
    "many units of that exact product sold? Count each order once even if the product appears "
    "twice, and exclude the unnumbered product and Platform 3."
)
F_PLAN = json.dumps(
    {
        "measures": ["orders", "units"],
        "group_by": [],
        "periods": {"one": "Q2 2025"},
        "filters": {"product": ["Workflow Automation Platform 2"]},
    }
)
B_QUESTION = (
    "In Q4 2025, rank the two best-selling products in the Enterprise tier by net sales. What "
    "percentage of Enterprise-tier sales did those two make together? Use all fulfilled "
    "Enterprise sales that quarter as the denominator."
)
B_PLAN = json.dumps(
    {
        "measures": ["net_sales"],
        "group_by": ["product"],
        "periods": {"one": "Q4 2025"},
        "filters": {"tier": ["Enterprise"]},
        "sort": "desc",
        "top": 2,
    }
)
N_QUESTION = (
    "For marked overdue invoices issued in Q1 2025, show the total invoice amount and number of "
    "invoices. Include fulfilled orders. Do not substitute the order date for "
    "the invoice issue date."
)
# The model leaves the date basis out: the question's "issued" still decides it.
N_PLAN = json.dumps(
    {
        "measures": ["invoiced", "orders"],
        "group_by": [],
        "periods": {"one": "Q1 2025"},
        "filters": {"invoice_status": ["OVERDUE"]},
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


def scalar(db: DbHarness, sql: str) -> Any:
    """One figure straight from the NileTech tables (the only tenant with sales here)."""

    with db.owner_engine.connect() as conn:
        return conn.execute(text(sql)).scalar_one()


def run_of(client: TestClient, token: str, stream: Stream) -> dict[str, Any]:
    assert stream.done["outcome"] == "published", stream.raw[-1200:]
    run = client.get(f"/api/v1/runs/{stream.run_id}", headers=auth(token)).json()
    result: dict[str, Any] = run["result"]
    return result


def rows(result: dict[str, Any]) -> list[dict[str, Any]]:
    table = result["table"]
    labels = table.get("row_labels") or [""] * len(table["rows"])  # none without a split
    return [
        {"label": label, **{c["column"]: c["value"] for c in row}}
        for label, row in zip(labels, table["rows"], strict=True)
    ]


def text_of(stream: Stream) -> str:
    return " ".join(f.data["text"] for f in stream.of("token") if f.data["part"] == "text")


def ask_as_finance(
    make_client: Callable[..., TestClient], report_db: DbHarness, script: dict[str, Any], q: str
) -> tuple[TestClient, str, Stream, FakeModelClient]:
    model = FakeModelClient(script)
    client = make_client(model)
    token = token_for(client, report_db, FINANCE)
    return client, token, ask(client, token, q, mode="report"), model


@pytest.mark.parametrize(
    "script",
    [
        {"plan": [F_PLAN], "plan_check": [OK]},
        # Every model plan is rejected by the rules: the rules' own plan answers.
        {"plan": [BAD, BAD, BAD]},
        # Every model plan is rejected by the reviewer: the rules check the last one.
        {"plan": [F_PLAN, F_PLAN, F_PLAN], "plan_check": [NO, NO, NO]},
    ],
    ids=["model-plan", "plans-rejected", "reviewer-rejects"],
)
def test_f_orders_and_units_of_one_exact_product(
    make_client: Callable[..., TestClient], report_db: DbHarness, script: dict[str, Any]
) -> None:
    client, token, stream, model = ask_as_finance(make_client, report_db, script, F_QUESTION)
    result = run_of(client, token, stream)
    (row,) = rows(result)
    assert row["orders"] == 36 and row["units"] == 278
    assert "sql" not in [purpose for purpose, _ in model.calls]  # never the fixed questions
    text = text_of(stream)
    assert "36" in text and "278" in text


def test_f_paraphrase_for_another_product_and_quarter(
    make_client: Callable[..., TestClient], report_db: DbHarness
) -> None:
    question = (
        "Q3 2025: count the fulfilled orders containing Workflow Automation Platform 3 (each "
        "order once) and the units of that exact product."
    )
    client, token, stream, _ = ask_as_finance(
        make_client, report_db, {"plan": [BAD, BAD, BAD]}, question
    )
    (row,) = rows(run_of(client, token, stream))
    # The same figures straight from the line items.
    assert row["orders"] == scalar(
        report_db,
        "SELECT count(DISTINCT o.id) FROM sales_orders o JOIN sales_order_lines l "
        "ON l.order_id = o.id JOIN sales_products p ON p.id = l.product_id "
        "WHERE p.name = 'Workflow Automation Platform 3' AND o.status = 'FULFILLED' "
        "AND o.order_date BETWEEN '2025-07-01' AND '2025-09-30'",
    )


@pytest.mark.parametrize(
    "script",
    [
        {"plan": [B_PLAN], "plan_check": [OK]},
        {"plan": [BAD, BAD, BAD]},
    ],
    ids=["model-plan", "plans-rejected"],
)
def test_b_top_two_products_and_their_combined_share(
    make_client: Callable[..., TestClient], report_db: DbHarness, script: dict[str, Any]
) -> None:
    client, token, stream, _ = ask_as_finance(make_client, report_db, script, B_QUESTION)
    result = run_of(client, token, stream)
    top = [r for r in rows(result) if "whole period" not in r["label"]]
    assert [(r["label"], Decimal(str(r["net_sales"]))) for r in top] == [
        ("Workflow Automation Platform 3", Decimal("7858682.00")),
        ("Workflow Automation Platform", Decimal("7425722.00")),
    ]
    text = text_of(stream)
    assert "39.23%" in text  # of USD 38,958,856.00, every Enterprise sale that quarter
    assert "38,958,856" in text


def test_n_invoices_by_issue_date_not_order_date(
    make_client: Callable[..., TestClient], report_db: DbHarness
) -> None:
    script = {"plan": [N_PLAN], "plan_check": [OK]}
    client, token, stream, _ = ask_as_finance(make_client, report_db, script, N_QUESTION)
    result = run_of(client, token, stream)
    (row,) = rows(result)
    assert row["orders"] == 12
    assert Decimal(str(row["invoiced"])) == Decimal("3954139.02")
    assert result["definition"]["date_basis"] == "invoice_issue_date"
    # The fixture has invoices whose order and issue dates fall in different quarters: by
    # order date the same question finds 17 invoices and USD 5,411,714.52.
    by_order = scalar(
        report_db,
        "SELECT count(*) FROM sales_invoices i JOIN sales_orders o ON o.id = i.order_id "
        "WHERE i.status = 'OVERDUE' AND o.order_date BETWEEN '2025-01-01' AND '2025-03-31'",
    )
    assert by_order == 17


def test_n_invoices_issued_in_another_quarter_when_plans_are_rejected(
    make_client: Callable[..., TestClient], report_db: DbHarness
) -> None:
    question = "How many marked overdue invoices were issued in Q2 2025, and for what total amount?"
    client, token, stream, _ = ask_as_finance(
        make_client, report_db, {"plan": [BAD, BAD, BAD]}, question
    )
    result = run_of(client, token, stream)
    (row,) = rows(result)
    assert row["orders"] == scalar(
        report_db,
        "SELECT count(*) FROM sales_invoices i JOIN sales_orders o ON i.order_id=o.id "
        "WHERE o.status='FULFILLED' AND i.status = 'OVERDUE' "
        "AND issue_date BETWEEN '2025-04-01' AND '2025-06-30'",
    )
    assert result["definition"]["date_basis"] == "invoice_issue_date"


def test_p_a_range_partly_after_the_data_gives_the_covered_days_as_partial(
    make_client: Callable[..., TestClient], report_db: DbHarness
) -> None:
    # The vendored data ends on 30 Jun 2026; the live tenant's on 30 Sep 2026 is a unit test.
    question = (
        "Show fulfilled sales for 15 June through 15 July 2026. Tell me whether the full "
        "interval is covered; if part is unavailable, label any amount as partial."
    )
    client, token, stream, _ = ask_as_finance(
        make_client, report_db, {"plan": [BAD, BAD, BAD]}, question
    )
    result = run_of(client, token, stream)
    expected = scalar(
        report_db,
        "SELECT sum(subtotal) FROM sales_orders WHERE status = 'FULFILLED' "
        "AND order_date BETWEEN '2026-06-15' AND '2026-06-30'",
    )
    (row,) = rows(result)
    assert Decimal(str(row["net_sales"])) == expected
    text = text_of(stream)
    assert text.startswith("The asked interval is only partly covered")  # before any amount
    assert "15 to 30 June 2026 is covered" in text and "1 to 15 July 2026" in text


def test_a_weekly_split_the_reviewer_rejects_stays_refused(
    make_client: Callable[..., TestClient], report_db: DbHarness
) -> None:  # case 11: the rules never override the reviewer for a split the data lacks
    monthly = json.dumps(
        {
            "measures": ["net_sales"],
            "group_by": ["month"],
            "periods": {"one": "15 February 2026 to 10 March 2026"},
        }
    )
    script = {"plan": [monthly, monthly, monthly], "plan_check": [NO, NO, NO]}
    _, _, stream, _ = ask_as_finance(
        make_client, report_db, script, "Sales from 15 February 2026 to 10 March 2026 by week."
    )
    assert stream.done["outcome"] != "published"
    assert "weekly" in stream.raw


def test_r_a_difference_of_two_counts_is_summarised_and_published(
    make_client: Callable[..., TestClient], report_db: DbHarness
) -> None:  # case R: the summary prompt once failed on the difference column
    question = (
        "In Q1 2026, what is the difference between the number of completed orders from the "
        "UAE and the number of unique customers? Give me the two numbers and the difference."
    )
    plan = json.dumps(
        {
            "measures": ["orders", "customers"],
            "group_by": [],
            "periods": {"one": "Q1 2026"},
            "filters": {"country": ["United Arab Emirates"]},
        }
    )
    script = {"plan": [plan], "plan_check": [OK]}
    client, token, stream, _ = ask_as_finance(make_client, report_db, script, question)
    (row,) = rows(run_of(client, token, stream))
    where = (
        "FROM sales_orders o JOIN sales_customers c ON c.id = o.customer_id "
        "WHERE o.status = 'FULFILLED' AND c.country = 'AE' "
        "AND o.order_date BETWEEN '2026-01-01' AND '2026-03-31'"
    )
    orders = scalar(report_db, f"SELECT count(*) {where}")
    customers = scalar(report_db, f"SELECT count(DISTINCT o.customer_id) {where}")
    assert (row["orders"], row["customers"]) == (orders, customers)
    assert row["difference"] == orders - customers
    assert str(orders - customers) in text_of(stream)


def test_o_a_zero_baseline_the_model_calls_unsupported_is_planned_by_the_rules(
    make_client: Callable[..., TestClient], report_db: DbHarness
) -> None:  # case O, paraphrased: the model once refused it outright
    unsupported = json.dumps({"unsupported": "a percentage change needs a non-zero start"})
    question = (
        "Gulf fulfilled net sales: 14 January 2025 versus 15 January 2025. Each day's amount, "
        "the change, and is a percentage change defined when the first day is zero?"
    )
    client, token, stream, _ = ask_as_finance(
        make_client, report_db, {"plan": [unsupported]}, question
    )
    result = run_of(client, token, stream)
    assert [r["label"] for r in rows(result)] == ["14 January 2025", "15 January 2025"]
    assert "a percentage change is not defined" in text_of(stream)


def test_profit_stays_unsupported_whatever_the_model_says(
    make_client: Callable[..., TestClient], report_db: DbHarness
) -> None:
    unsupported = json.dumps({"unsupported": "profit or margins"})
    _, _, stream, _ = ask_as_finance(
        make_client,
        report_db,
        {"plan": [unsupported]},
        "What was our profit margin by product in Gulf in 2025?",
    )
    assert stream.done["outcome"] == "abstained"


@pytest.mark.parametrize(
    ("question", "count", "amount"),
    [
        ("How many invoices were overdue on 30 June 2026?", 151, "50019564.54"),
        ("How many past due invoices were issued in Q1 2025?", 12, "3954139.02"),
    ],
)
def test_invoice_aging(
    make_client: Callable[..., TestClient],
    report_db: DbHarness,
    question: str,
    count: int,
    amount: str,
) -> None:
    client = make_client()
    token = token_for(client, report_db, FINANCE)
    stream = ask(client, token, question)
    result = run_of(client, token, stream)
    (row,) = rows(result)
    assert row["orders"] == count
    assert Decimal(str(row["invoiced"])) == Decimal(amount)
    assert "2026-06-30" in result["title"]


@pytest.mark.parametrize(
    ("q", "answer"),
    [
        ("Which invoices are overdue?", "50,019,564.54"),
        ("Which customer has the highest outstanding balance?", "3,473,072.70"),
        ("What percentage of invoices are overdue?", "8.04%"),
        ("What is the difference between invoiced and collected revenue?", "153,074,780.22"),
    ],
)
def test_finance_status_grain(
    make_client: Callable[..., TestClient], report_db: DbHarness, q: str, answer: str
) -> None:
    client = make_client()
    stream = ask(client, token_for(client, report_db, FINANCE), q)
    assert stream.done["outcome"] == "published"
    assert "30 June 2026" in text_of(stream)
    assert answer in text_of(stream)
