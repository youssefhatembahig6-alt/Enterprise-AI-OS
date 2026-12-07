"""Planned sales analyses end to end (REPORT_PLANNER on), on real PostgreSQL with a scripted
model double: the plan is checked, the SQL written by rules, the groups add up to the
totals, the summary's numbers are checked, and a plan that never passes falls back to the
fixed questions."""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.reporting.model_client import FakeModelClient
from tests.integration.conftest import DbHarness, report_settings
from tests.integration.report_support import (
    NILETECH_Q1,
    Stream,
    ask,
    assert_only_status_before_publication,
    auth,
    token_for,
)

FINANCE = "niletech/finance-reader"
TREND_Q = "Show the quarterly sales trend from Q1 2025 to Q1 2026"
TREND_PLAN = json.dumps(
    {
        "measures": ["net_sales", "orders"],
        "group_by": ["quarter"],
        "periods": {"from": "Q1 2025", "to": "Q1 2026"},
        "filters": {},
        "sort": None,
        "top": None,
        "chart": "bars_line",
    }
)
REGION_PLAN = json.dumps(
    {
        "measures": ["net_sales"],
        "group_by": ["region"],
        "periods": {"one": "Q1 2026"},
        "sort": "desc",
        "chart": "bars",
    }
)
OK = json.dumps({"answers": True})


@pytest.fixture
def make_client(report_db: DbHarness, stub_http_url: str) -> Iterator[Callable[..., TestClient]]:
    clients: list[TestClient] = []

    def build(model: Any = None, **overrides: Any) -> TestClient:
        settings = report_settings(report_db, stub_http_url, REPORT_PLANNER=True, **overrides)
        client = TestClient(create_app(settings, model=model))
        client.__enter__()
        clients.append(client)
        return client

    yield build
    for client in clients:
        client.__exit__(None, None, None)


def table_of(stream: Stream) -> dict[str, Any]:
    (frame,) = [f for f in stream.of("token") if f.data["part"] == "table"]
    return frame.data


def sentences(stream: Stream) -> list[str]:
    return [f.data["text"] for f in stream.of("token") if f.data["part"] == "text"]


def steps(stream: Stream) -> list[str]:
    return [f.data["step"] for f in stream.of("status")]


def test_a_quarterly_trend_is_planned_checked_and_published(
    make_client: Callable[..., TestClient], report_db: DbHarness
) -> None:
    summary = json.dumps(
        {
            "sentences": [
                "Net sales grew 69.6% from Q1 2025 to Q1 2026, reaching USD 80.9M.",
                "Q1 2026 had 291 orders.",
            ]
        }
    )
    model = FakeModelClient({"plan": [TREND_PLAN], "plan_check": [OK], "summary": [summary]})
    client = make_client(model)
    token = token_for(client, report_db, FINANCE)
    stream = ask(client, token, TREND_Q, mode="report")
    assert stream.done["outcome"] == "published", stream.raw[-800:]
    assert_only_status_before_publication(stream)
    assert {"planning", "plan_check", "query_verification"} <= set(steps(stream))
    planned = next(f for f in stream.of("status") if f.data["step"] == "planning")
    assert "net sales and orders by quarter, Q1 2025 to Q1 2026" in planned.data["label"]

    table = table_of(stream)
    labels = table["table"]["row_labels"]
    assert labels == ["Q1 2025", "Q2 2025", "Q3 2025", "Q4 2025", "Q1 2026"]
    last = {c["column"]: c["value"] for c in table["table"]["rows"][-1]}
    assert last == {"net_sales": NILETECH_Q1["net_sales"], "orders": NILETECH_Q1["order_count"]}
    assert sentences(stream)[0].startswith("Net sales grew 69.6%")
    verification = stream.done["verification"]
    assert verification["narrative"] == "numbers_checked"
    assert verification["label"] == "figures_verified_summary_numbers_checked"

    run = client.get(f"/api/v1/runs/{stream.run_id}", headers=auth(token)).json()
    result = run["result"]
    assert result["chart"]["kind"] == "bars_line" and result["chart"]["line"] == "orders"
    assert len(result["more_evidence"]) == 1  # the totals query
    figure = client.get(f"/api/v1/runs/{stream.run_id}/figure", headers=auth(token))
    assert figure.status_code == 200 and figure.json()["kind"] == "bars_line"
    pdf = client.get(f"/api/v1/runs/{stream.run_id}/report.pdf", headers=auth(token))
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")
    # Model calls: one plan, one check, one summary. No SQL was written by the model.
    assert [purpose for purpose, _ in model.calls] == ["plan", "plan_check", "summary"]


def test_a_summary_with_a_wrong_number_is_replaced_by_calculated_sentences(
    make_client: Callable[..., TestClient], report_db: DbHarness
) -> None:
    wrong = json.dumps({"sentences": ["Gulf sold USD 99.9M in Q1 2026."]})
    model = FakeModelClient(
        {"plan": [REGION_PLAN], "plan_check": [OK], "summary": [wrong, wrong, wrong]}
    )
    client = make_client(model)
    stream = ask(
        client, token_for(client, report_db, FINANCE), "Sales by region in Q1 2026", mode="report"
    )
    assert stream.done["outcome"] == "published", stream.raw[-800:]
    assert stream.done["verification"]["narrative"] == "calculated"
    table = table_of(stream)
    rows = table["table"]["rows"]
    values = [
        Decimal(str(next(c["value"] for c in row if c["column"] == "net_sales"))) for row in rows
    ]
    assert values == sorted(values, reverse=True)  # highest first
    assert sum(values) == Decimal(str(NILETECH_Q1["net_sales"]))  # the groups add up
    assert sentences(stream)[0].startswith("The highest net sales (tax-exclusive) was ")
    assert "99.9" not in stream.raw


def test_a_plan_that_never_passes_falls_back_to_the_fixed_questions(
    make_client: Callable[..., TestClient], report_db: DbHarness
) -> None:
    bad = json.dumps({"measures": ["profit"], "group_by": [], "periods": {"one": "Q1 2026"}})
    model = FakeModelClient({"plan": [bad, bad, bad]})
    client = make_client(model)
    stream = ask(
        client,
        token_for(client, report_db, FINANCE),
        "What were fulfilled sales in Q1 2026?",
        mode="report",
    )
    assert stream.done["outcome"] == "published", stream.raw[-800:]
    cells = {c["column"]: c["value"] for c in table_of(stream)["table"]["rows"][0]}
    assert cells == NILETECH_Q1  # the fixed question's report, as without the planner
    assert "sql" in [purpose for purpose, _ in model.calls]


def test_a_plan_the_reviewer_keeps_rejecting_runs_only_once_the_rules_find_every_part(
    make_client: Callable[..., TestClient], report_db: DbHarness
) -> None:
    no = json.dumps({"answers": False, "problem": "the question asks for a split by region"})
    model = FakeModelClient(
        {"plan": [TREND_PLAN, TREND_PLAN, TREND_PLAN], "plan_check": [no, no, no]}
    )
    client = make_client(model)
    stream = ask(client, token_for(client, report_db, FINANCE), TREND_Q, mode="report")
    feedback = [m for purpose, m in model.calls if purpose == "plan"][1][-1]["content"]
    assert "a reviewer said it does not answer the question" in feedback
    # The reviewer is a model and can be wrong: after the last attempt the rules check the
    # plan names every part of the question (here it does), and say that they did.
    assert stream.done["outcome"] == "published", stream.raw[-800:]
    checked = [
        f.data["label"]
        for f in stream.of("status")
        if f.data["step"] == "plan_check" and f.data.get("state") == "completed"
    ]
    assert checked and checked[-1].endswith("(rules)")
    labels = table_of(stream)["table"]["row_labels"]
    assert labels == ["Q1 2025", "Q2 2025", "Q3 2025", "Q4 2025", "Q1 2026"]


def test_a_period_after_the_data_ends_is_refused_with_the_latest_one(
    make_client: Callable[..., TestClient], report_db: DbHarness
) -> None:
    late = json.dumps(
        {"measures": ["net_sales"], "group_by": ["month"], "periods": {"one": "2031"}}
    )
    client = make_client(FakeModelClient({"plan": [late]}))
    stream = ask(
        client, token_for(client, report_db, FINANCE), "Monthly sales in 2031", mode="report"
    )
    assert stream.done["outcome"] == "abstained"
    assert stream.done["abstention"]["code"] == "period_unavailable"
