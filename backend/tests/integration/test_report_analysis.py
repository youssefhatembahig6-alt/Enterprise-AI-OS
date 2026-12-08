"""Planned sales analyses end to end (REPORT_PLANNER on), on real PostgreSQL with a scripted
model double: the plan is checked, the SQL written by rules, the groups add up to the
totals, the summary's numbers are checked, and a plan that never passes falls back to the
fixed questions."""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from datetime import date
from decimal import Decimal
from itertools import pairwise
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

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


def _sales_by(db: DbHarness, unit: str, start: str, end: str) -> list[tuple[str, Decimal]]:
    with db.owner_engine.connect() as conn:
        rows = conn.execute(
            text(
                f"SELECT date_trunc('{unit}', order_date)::date, sum(subtotal) FROM sales_orders"
                " WHERE status = 'FULFILLED' AND order_date BETWEEN :a AND :b"
                " GROUP BY 1 ORDER BY 1"
            ),
            {"a": start, "b": end},
        ).all()
    return [(str(r[0]), Decimal(r[1])) for r in rows]


def test_a_quarterly_trend_is_planned_checked_and_published(
    make_client: Callable[..., TestClient], report_db: DbHarness
) -> None:
    # A drafted summary is never asked for: a trend is written by rules, in a fixed order.
    model = FakeModelClient({"plan": [TREND_PLAN], "plan_check": [OK]})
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
    quarters = [v for _d, v in _sales_by(report_db, "quarter", "2025-01-01", "2026-03-31")]
    said = sentences(stream)
    first, end = quarters[0], quarters[-1]
    assert said[0].startswith(
        f"Net sales (tax-exclusive) rose from USD {first:,.2f} in Q1 2025 to"
        f" USD {end:,.2f} in Q1 2026, a change of USD {end - first:,.2f}"
    ), said
    ups = sum(1 for a, b in pairwise(quarters) if b > a)
    assert said[1].startswith(
        f"Net sales (tax-exclusive) rose in {ups} of the 4 quarter-to-quarter steps"
    ), said
    assert said[2].startswith("Largest rise from one quarter to the next:")
    assert any(s.startswith("The highest net sales (tax-exclusive) was in") for s in said)
    average = (sum(quarters, Decimal(0)) / 5).quantize(Decimal("0.01"))
    assert f"Average per quarter: USD {average:,.2f}" in " ".join(said)
    assert said[-1].startswith("Orders rose from")
    verification = stream.done["verification"]
    assert verification["narrative"] == "calculated"

    run = client.get(f"/api/v1/runs/{stream.run_id}", headers=auth(token)).json()
    result = run["result"]
    assert result["chart"]["kind"] == "bars_line" and result["chart"]["line"] == "orders"
    assert len(result["more_evidence"]) == 1  # the totals query
    figure = client.get(f"/api/v1/runs/{stream.run_id}/figure", headers=auth(token))
    assert figure.status_code == 200 and figure.json()["kind"] == "bars_line"
    pdf = client.get(f"/api/v1/runs/{stream.run_id}/report.pdf", headers=auth(token))
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")
    # Model calls: one plan and one check. No SQL or summary was written by the model.
    assert [purpose for purpose, _ in model.calls] == ["plan", "plan_check"]


MONTHLY_PLAN = json.dumps(
    {
        "measures": ["net_sales"],
        "group_by": ["month"],
        "periods": {"from": "Jan 2026", "to": "Jun 2026"},
        "chart": "line",
    }
)


def test_a_monthly_trend_through_the_chat_says_its_last_month_is_partial(
    make_client: Callable[..., TestClient], report_db: DbHarness
) -> None:
    model = FakeModelClient({"plan": [MONTHLY_PLAN], "plan_check": [OK]})
    client = make_client(model)
    client.app.state.report_runner.workflow.deps.today = lambda: date(2026, 6, 15)  # type: ignore[attr-defined]
    token = token_for(client, report_db, FINANCE)
    stream = ask(client, token, "How did sales change month by month in 2026?")  # auto route
    assert stream.done["outcome"] == "published", stream.raw[-800:]
    months = _sales_by(report_db, "month", "2026-01-01", "2026-06-15")
    said = sentences(stream)
    total = sum((v for _d, v in months), Decimal(0))
    assert said[0].startswith(f"2026 sales through 15 June were USD {total:,.2f}"), said
    assert "This is a partial result" in said[0]
    assert said[1].startswith("Jun 2026 is a partial month: its figures cover only the days")
    assert "to 15 June 2026" in said[1]
    assert said[1].endswith("It is left out of the comparisons below.")
    # The comparisons run over the whole months, January to May.
    (start, first), (_may, last) = months[0], months[-2]
    assert start == "2026-01-01"
    words = "rose" if last > first else "fell"
    assert said[2].startswith(
        f"Net sales (tax-exclusive) {words} from USD {first:,.2f} in Jan 2026"
    ), said
    assert f"USD {last:,.2f} in May 2026" in said[2]
    assert "of the 4 month-to-month steps" in said[3]
    whole = sum((v for _d, v in months[:-1]), Decimal(0))
    assert (
        f"Average per month: USD {whole / 5:,.2f} (USD {whole:,.2f} over 5 whole months)." in said
    )
    assert not any("Jun 2026" in x for x in said[2:]), said
    assert "summary" not in [purpose for purpose, _ in model.calls]
    again = ask(client, token, "How did sales change month by month in 2026?")
    assert sentences(again) == said  # the same question reads the same way every time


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


def _net(db: DbHarness, start: str, end: str, statuses: tuple[str, ...]) -> Decimal:
    with db.owner_engine.connect() as conn:
        value = conn.execute(
            text(
                "SELECT sum(subtotal) FROM sales_orders WHERE status = ANY(:s)"
                " AND order_date BETWEEN :a AND :b"
            ),
            {"s": list(statuses), "a": start, "b": end},
        ).scalar_one()
    return Decimal(value)


def test_pending_orders_the_model_left_out_are_counted(
    make_client: Callable[..., TestClient], report_db: DbHarness
) -> None:
    # Live, Dec 9: the plan kept fulfilled orders only and the answer never said so.
    plan = json.dumps({"measures": ["net_sales"], "periods": {"one": "2025"}})
    model = FakeModelClient({"plan": [plan], "plan_check": [OK]})
    client = make_client(model)
    token = token_for(client, report_db, FINANCE)
    stream = ask(client, token, "Total sales in 2025 including pending orders")
    assert stream.done["outcome"] == "published", stream.raw[-800:]
    both = _net(report_db, "2025-01-01", "2025-12-31", ("FULFILLED", "PENDING"))
    fulfilled = _net(report_db, "2025-01-01", "2025-12-31", ("FULFILLED",))
    said = " ".join(sentences(stream))
    assert f"USD {both:,.2f}" in said, said
    assert f"USD {fulfilled:,.2f}" not in said
    run = client.get(f"/api/v1/runs/{stream.run_id}", headers=auth(token)).json()
    assert run["result"]["definition"]["included_statuses"] == ["FULFILLED", "PENDING"]


def test_years_with_partial_ends_are_named_and_not_compared(
    make_client: Callable[..., TestClient], report_db: DbHarness
) -> None:
    # Live, Dec 9: compared years were refused because 2024 starts in July.
    plan = json.dumps({"measures": ["net_sales"], "periods": {"each": ["2024", "2025", "2026"]}})
    model = FakeModelClient({"plan": [plan], "plan_check": [OK]})
    client = make_client(model)
    token = token_for(client, report_db, FINANCE)
    stream = ask(client, token, "How did yearly sales change from 2024 to 2026?")
    assert stream.done["outcome"] == "published", stream.raw[-800:]
    years = _sales_by(report_db, "year", "2024-01-01", "2026-12-31")
    assert [d for d, _v in years] == ["2024-01-01", "2025-01-01", "2026-01-01"]
    (_a, y24), (_b, y25), (_c, y26) = years
    said = sentences(stream)
    line = next(s for s in said if s.startswith("Net sales (tax-exclusive) by year:"))
    assert f"2024 (from 1 July 2024 only) USD {y24:,.2f}" in line
    assert f"2025 USD {y25:,.2f}" in line
    assert f"2026 (to 30 June 2026 only) USD {y26:,.2f}" in line
    assert "Only 2025 is a whole year in the data" in line
    assert not any(" rose from " in s or " fell from " in s for s in said), said
