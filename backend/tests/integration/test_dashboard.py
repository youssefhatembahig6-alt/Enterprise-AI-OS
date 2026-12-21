"""The sales dashboard on real PostgreSQL: figures against independent SQL and against the
verified sales report, fallbacks for incomplete uploads, zero and mixed-currency periods,
who may see it, and chat questions held to a dashboard view."""

from __future__ import annotations

import csv
import io
import uuid
from collections.abc import Iterator
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from httpx2 import Response
from sqlalchemy import text

from app.main import create_app
from tests.integration.conftest import DbHarness, disposable_database, document_settings, login
from tests.integration.report_support import Stream, ask, auth
from tests.integration.test_uploaded_sales_orders import JULY, _upload

READER = "niletech/finance-reader"
TODAY = date(2026, 12, 8)
JUNE = {"start": "2026-06-01", "end": "2026-06-30"}
PATHS = ("", "/details?kind=products", "/details?kind=days", "/evidence", "/export.csv")


@pytest.fixture(scope="module")
def sales_db() -> Iterator[DbHarness]:
    from app.business_data.loader import import_sales_dataset
    from app.business_data.model import normalize
    from app.business_data.source import verify_vendored

    with disposable_database(seed=True) as db:
        source = verify_vendored()
        import_sales_dataset(db.owner_engine, source, normalize(source), environment="test")
        yield db


@pytest.fixture(scope="module")
def client(
    sales_db: DbHarness,
    stub_http_url: str,
    qdrant_url: str,
    tmp_path_factory: pytest.TempPathFactory,
) -> Iterator[TestClient]:
    settings = document_settings(
        sales_db,
        stub_http_url,
        qdrant_url,
        str(tmp_path_factory.mktemp("dashboard")),
        "db" + uuid.uuid4().hex[:8],
        REPORT_DATABASE_URL=sales_db.report_url,
    )
    with TestClient(create_app(settings)) as c:
        c.app.state.dashboard.today = lambda: TODAY  # type: ignore[attr-defined]
        c.app.state.report_runner.workflow.deps.today = lambda: TODAY  # type: ignore[attr-defined]
        yield c
        c.app.state.documents._qdrant.delete_collection(  # type: ignore[attr-defined]
            c.app.state.report_runner.documents_workflow.collection()  # type: ignore[attr-defined]
        )


def _get(
    client: TestClient, db: DbHarness, path: str = "", who: str = READER, **params: Any
) -> Response:
    response: Response = client.get(
        f"/api/v1/dashboard/sales{path}",
        params=params or None,
        headers=auth(login(client, db, who)),
    )
    return response


def _view(client: TestClient, db: DbHarness, **params: Any) -> dict[str, Any]:
    response = _get(client, db, **params)
    assert response.status_code == 200, response.text
    return dict(response.json())


def _one(db: DbHarness, sql: str, **params: Any) -> Any:
    with db.owner_engine.connect() as conn:
        return conn.execute(text(sql), params).one()


def _run(db: DbHarness, sql: str, **params: Any) -> None:
    with db.owner_engine.begin() as conn:
        conn.execute(text(sql), params)


def _fulfilled(db: DbHarness, start: str, end: str, region: str | None = None) -> Any:
    return _one(
        db,
        "SELECT count(*) AS orders, coalesce(sum(subtotal), 0) AS net, coalesce(sum(tax), 0) AS"
        " tax, count(DISTINCT customer_id) AS customers FROM sales_orders WHERE status ="
        " 'FULFILLED' AND currency = 'USD' AND order_date BETWEEN :a AND :b"
        " AND (CAST(:r AS text) IS NULL OR region = :r)",
        a=start,
        b=end,
        r=region,
    )


def _metric(view: dict[str, Any], key: str) -> dict[str, Any]:
    (found,) = [m for m in view["metrics"] if m["key"] == key]
    return dict(found)


# -- figures ---------------------------------------------------------------------------------


def test_a_covered_month_matches_independent_sql_and_the_verified_report(
    client: TestClient, sales_db: DbHarness
) -> None:
    view = _view(client, sales_db)  # no dates: the latest covered month
    assert view["status"] == "ready"
    assert view["scope"]["period"]["label"] == "June 2026"
    assert view["scope"]["comparison"]["label"] == "May 2026"
    assert view["scope"]["partial"] is False and view["scope"]["currency"] == "USD"
    expected = _fulfilled(sales_db, "2026-06-01", "2026-06-30")
    before = _fulfilled(sales_db, "2026-05-01", "2026-05-31")
    net = _metric(view, "net_sales")
    assert (net["value"], net["change"]["previous"]) == (str(expected.net), str(before.net))
    assert net["change"]["percent"] == str(
        ((expected.net - before.net) * 100 / before.net).quantize(Decimal("0.1"))
    )
    assert _metric(view, "orders")["value"] == str(expected.orders)
    assert _metric(view, "active_customers")["value"] == str(expected.customers)
    assert Decimal(_metric(view, "average_order")["value"]) == (
        expected.net / expected.orders
    ).quantize(Decimal("0.01"))

    points = view["series"]["points"]
    assert len(points) == 31  # May is the longer month
    assert points[30]["value"] is None and points[30]["previous"] is not None
    assert sum(Decimal(p["value"]) for p in points if p["value"]) == expected.net
    assert sum(Decimal(p["previous"]) for p in points if p["previous"]) == before.net
    assert view["breakdown"]["kind"] == "region"
    assert sum(Decimal(i["value"]) for i in view["breakdown"]["items"]) == expected.net

    # The existing verified sales report: same person, period, basis and currency.
    stream = ask(
        client, login(client, sales_db, READER), "What were fulfilled sales in June 2026?",
        mode="report",
    )  # fmt: skip
    assert stream.done["outcome"] == "published", stream.raw
    (table,) = [f.data["table"] for f in stream.of("token") if f.data["part"] == "table"]
    cells = {str(c) for row in table["rows"] for c in (row if isinstance(row, list) else [row])}
    assert f"{expected.net:,.2f}" in stream.raw and cells


def test_products_reconcile_and_page(client: TestClient, sales_db: DbHarness) -> None:
    expected = _fulfilled(sales_db, "2026-06-01", "2026-06-30")
    view = _view(client, sales_db, **JUNE)
    assert view["table"]["kind"] == "products" and len(view["table"]["products"]) == 4
    rows, page = [], 1
    while True:
        details = _get(
            client, sales_db, "/details", kind="products", sort="units", page=page, page_size=7,
            **JUNE,
        ).json()  # fmt: skip
        rows += details["products"]
        if len(rows) >= details["total"]:
            break
        page += 1
    assert len({r["product"] for r in rows}) == details["total"] == view["table"]["total"]
    assert sum(Decimal(r["net_sales"]) for r in rows) == expected.net
    assert [r["units"] for r in rows] == sorted((r["units"] for r in rows), reverse=True)
    own = _one(
        sales_db,
        "SELECT sum(l.quantity) AS units, sum(l.line_total) AS net FROM sales_order_lines l"
        " JOIN sales_orders o ON o.id = l.order_id JOIN sales_products p ON p.id = l.product_id"
        " WHERE p.name = :s AND o.status = 'FULFILLED' AND o.order_date BETWEEN :a AND :b",
        s=rows[0]["product"], a="2026-06-01", b="2026-06-30",
    )  # fmt: skip
    assert (rows[0]["units"], rows[0]["net_sales"]) == (own.units, str(own.net))


def test_the_top_product_is_the_one_the_verified_report_names(
    client: TestClient, sales_db: DbHarness
) -> None:
    """Both group by product name: a product sold in two tiers is one product in each."""

    view = _view(client, sales_db, region="EUROPE", **JUNE)
    insight, top = view["insight"], view["table"]["products"][0]
    assert insight["headline"] == f"{top['product']} was the top product" and len(top["skus"]) > 1
    stream = ask(
        client,
        login(client, sales_db, READER),
        insight["question"],
        dashboard={**JUNE, "region": "EUROPE", "currency": "USD"},
    )
    assert f"{top['product']}: USD {Decimal(top['net_sales']):,.2f}" in stream.raw


def test_a_region_filter_applies_to_every_figure(client: TestClient, sales_db: DbHarness) -> None:
    view = _view(client, sales_db, region="EUROPE", **JUNE)
    expected = _fulfilled(sales_db, "2026-06-01", "2026-06-30", "EUROPE")
    assert view["scope"]["region"] == {"value": "EUROPE", "label": "Europe"}
    assert _metric(view, "net_sales")["value"] == str(expected.net)
    assert _metric(view, "active_customers")["value"] == str(expected.customers)
    points = view["series"]["points"]
    assert sum(Decimal(p["value"]) for p in points if p["value"]) == expected.net
    details = _get(
        client, sales_db, "/details", kind="products", page_size=50, region="EUROPE", **JUNE
    ).json()
    assert sum(Decimal(r["net_sales"]) for r in details["products"]) == expected.net
    evidence = _get(client, sales_db, "/evidence", region="EUROPE", **JUNE).json()
    assert all(c["passed"] for c in evidence["checks"]) and evidence["scope"] == view["scope"]
    assert _metric({"metrics": evidence["figures"]}, "net_sales")["value"] == str(expected.net)
    assert any(q["parameters"].get("region") == "EUROPE" for q in evidence["queries"])


def test_the_insight_names_the_figures_it_rests_on(client: TestClient, sales_db: DbHarness) -> None:
    insight = _view(client, sales_db, **JUNE)["insight"]
    now, then = (
        {
            r: _fulfilled(sales_db, f"2026-0{m}-01", f"2026-0{m}-{d}", r).net
            for r in ("EMEA", "EUROPE", "GULF", "NORTH_AFRICA")
        }
        for m, d in ((6, 30), (5, 31))
    )
    lead = max(now, key=lambda r: now[r] - then[r])
    assert lead == "EUROPE" and insight["headline"] == "Europe had the largest increase"
    assert f"{now[lead] - then[lead]:,.0f}" in insight["text"]
    assert insight["label"] == "Data insight" and len(insight["figures"]) == 4


def test_export_holds_the_shown_view_only(client: TestClient, sales_db: DbHarness) -> None:
    response = _get(client, sales_db, "/export.csv", region="GULF", **JUNE)
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    rows = list(csv.reader(io.StringIO(response.content.decode("utf-8-sig"))))
    expected = _fulfilled(sales_db, "2026-06-01", "2026-06-30", "GULF")
    assert ["Region", "Gulf"] in rows and ["Period", "2026-06-01", "2026-06-30"] in rows
    assert ["Net sales", str(expected.net)] in [r[:2] for r in rows]
    assert not any("Europe" in r or any(c.startswith("SO-") for c in r) for r in rows)
    # The page's own days are exported; it says when they are part of a longer period.
    assert ["Partial period", "no"] in rows
    cut = _get(client, sales_db, "/export.csv", partial="true", **JUNE).content.decode("utf-8-sig")
    assert ["Partial period", "yes"] in list(csv.reader(io.StringIO(cut)))


# -- zero, missing and mixed -----------------------------------------------------------------


def test_a_covered_day_without_orders_is_zero_and_gives_no_percentage(
    client: TestClient, sales_db: DbHarness
) -> None:
    with sales_db.owner_engine.connect() as conn:
        sold = set(
            conn.execute(
                text("SELECT DISTINCT order_date FROM sales_orders WHERE status = 'FULFILLED'")
            ).scalars()
        )
    day = date(2025, 1, 2)
    while day in sold or day + timedelta(days=1) not in sold:
        day += timedelta(days=1)
    empty = _view(client, sales_db, start=day.isoformat(), end=day.isoformat())
    assert empty["status"] == "empty" and "zero, not missing" in empty["message"]
    assert _metric(empty, "net_sales")["value"] == "0.00"
    assert _metric(empty, "average_order")["value"] is None and empty["insight"] is None
    after = (day + timedelta(days=1)).isoformat()
    sales = _view(client, sales_db, start=after, end=after)
    change = _metric(sales, "net_sales")["change"]
    assert change["percent"] is None and change["previous"] == "0.00" and change["reason"]


def test_days_outside_the_data_are_unavailable_not_zero(
    client: TestClient, sales_db: DbHarness
) -> None:
    late = _view(client, sales_db, start="2026-11-01", end="2026-11-30")
    assert late["status"] == "period_unavailable" and late["metrics"] == []
    part = _view(client, sales_db, start="2026-06-15", end="2026-07-15")
    assert part["scope"]["partial"] is True
    assert part["scope"]["period"]["end"] == "2026-06-30"
    assert part["scope"]["comparison"]["start"] == "2026-05-30"  # 16 days before 15 June
    first = _view(client, sales_db, start="2024-07-01", end="2024-07-31")
    assert first["scope"]["comparison"] is None
    assert _metric(first, "net_sales")["change"]["percent"] is None


def test_currencies_are_never_added(client: TestClient, sales_db: DbHarness) -> None:
    before = _fulfilled(sales_db, "2025-03-01", "2025-03-31")
    _run(
        sales_db,
        "INSERT INTO sales_orders (tenant_id, id, order_number, customer_id, order_date, region,"
        " status, subtotal, tax, total, currency) SELECT tenant_id, gen_random_uuid(), 'EUR-1',"
        " customer_id, DATE '2025-03-05', region, 'FULFILLED', 500, 0, 500, 'EUR'"
        " FROM sales_orders LIMIT 1",
    )
    try:
        march = {"start": "2025-03-01", "end": "2025-03-31"}
        usd = _view(client, sales_db, **march)
        assert usd["options"]["currencies"] == ["USD", "EUR"]
        assert _metric(usd, "net_sales")["value"] == str(before.net)
        euro = _view(client, sales_db, currency="EUR", **march)
        assert _metric(euro, "net_sales")["value"] == "500.00"
        assert euro["table"]["kind"] == "days"  # that order has no product lines
        assert _get(client, sales_db, currency="EGP", **march).status_code == 422
    finally:
        _run(sales_db, "DELETE FROM sales_orders WHERE order_number = 'EUR-1'")


def test_orders_without_all_their_lines_hide_product_totals(
    client: TestClient, sales_db: DbHarness
) -> None:
    line = _one(
        sales_db,
        "SELECT l.id, l.line_total FROM sales_order_lines l JOIN sales_orders o"
        " ON o.id = l.order_id WHERE o.status = 'FULFILLED' AND o.order_date BETWEEN"
        " '2025-08-01' AND '2025-08-31' LIMIT 1",
    )
    _run(
        sales_db,
        "UPDATE sales_order_lines SET line_total = line_total + 1 WHERE id = :i",
        i=line.id,
    )
    try:
        august = {"start": "2025-08-01", "end": "2025-08-31"}
        view = _view(client, sales_db, **august)
        assert view["table"]["kind"] == "days" and "do not add up" in view["table"]["reason"]
        assert _get(client, sales_db, "/details", kind="products", **august).status_code == 422
        # The next month still shows products, without a product comparison.
        september = _view(client, sales_db, start="2025-09-01", end="2025-09-30")
        assert september["table"]["kind"] == "products"
        assert {p["change"]["percent"] for p in september["table"]["products"]} == {None}
    finally:
        _run(
            sales_db,
            "UPDATE sales_order_lines SET line_total = :v WHERE id = :i",
            v=line.line_total, i=line.id,
        )  # fmt: skip


# -- who may see it --------------------------------------------------------------------------


@pytest.mark.parametrize("path", PATHS)
def test_accounts_without_the_dataset_get_the_same_refusal(
    client: TestClient, sales_db: DbHarness, path: str
) -> None:
    other = sales_db.foundation.tenants["isolation-test"].id
    _run(
        sales_db,
        "UPDATE tenant_settings SET enabled_packs = '{documents,sales_reports}'"
        " WHERE tenant_id = :t",
        t=other,
    )
    bodies = set()
    for who in (
        "niletech/denied-reader",
        "niletech/sales-reader",
        "isolation-test/finance-reader",  # another tenant, which has no sales data
    ):
        response = _get(client, sales_db, path, who)
        assert response.status_code == 403
        error = response.json()["error"]
        bodies.add((error["code"], error["message"]))
        assert not any(w in response.text for w in ("USD", "niletech", "2026"))
    assert len(bodies) == 1
    assert client.get(f"/api/v1/dashboard/sales{path}").status_code == 401


def test_board_totals_and_access(client: TestClient, sales_db: DbHarness) -> None:
    path = "/api/v1/dashboard/views"
    assert client.get(path).status_code == 401
    for who in ("niletech/denied-reader", "isolation-test/finance-reader", "niletech/sales-reader"):
        response = client.get(path, headers=auth(login(client, sales_db, who)))
        assert response.status_code == 200
        assert not response.json()["sales"] and not response.json()["sections"]
    result = client.get(path, headers=auth(login(client, sales_db, READER)))
    assert "no-store" in result.headers["cache-control"]
    assert result.json()["sales"]
    boards = {s["board"]: s for s in result.json()["sections"]}
    assert set(boards) == {"executive", "finance", "operations"}
    june = _fulfilled(sales_db, JUNE["start"], JUNE["end"])
    assert Decimal(boards["executive"]["metrics"]["Net sales"]) == june.net
    assert boards["operations"]["rows"][-1] == ["2026-06", "129", "101", "10", "18"]
    outstanding = _one(
        sales_db,
        "SELECT sum(i.amount) AS unpaid FROM sales_invoices i "
        "JOIN sales_orders o ON o.id=i.order_id WHERE o.status='FULFILLED' AND i.status IN ('OPEN','OVERDUE')",
    )
    assert Decimal(boards["finance"]["metrics"]["Outstanding"]) == outstanding.unpaid


def test_revoked_access_ends_at_the_next_request(client: TestClient, sales_db: DbHarness) -> None:
    token = login(client, sales_db, READER)
    assert client.get("/api/v1/dashboard/sales", headers=auth(token)).status_code == 200
    user = sales_db.foundation.tenants["niletech"].users["finance-reader"].id
    _run(sales_db, "UPDATE users SET country = 'AE' WHERE id = :u", u=user)
    try:
        catalog = client.get("/api/v1/dashboard/views", headers=auth(token)).json()
        assert not catalog["sales"] and not catalog["sections"]
        for path in PATHS:
            got = client.get(f"/api/v1/dashboard/sales{path}", headers=auth(token))
            assert got.status_code == 403, got.text
        stream = ask(client, token, "Net sales by region", dashboard=_context())
        assert stream.done["outcome"] == "abstained"
    finally:
        _run(sales_db, "UPDATE users SET country = 'EG' WHERE id = :u", u=user)


def test_access_lost_while_reading_shows_nothing(client: TestClient, sales_db: DbHarness) -> None:
    service = client.app.state.dashboard  # type: ignore[attr-defined]
    user = sales_db.foundation.tenants["niletech"].users["finance-reader"].id
    token = login(client, sales_db, READER)
    real = service._view

    def view(*args: Any) -> Any:
        found = real(*args)
        _run(sales_db, "UPDATE users SET country = 'AE' WHERE id = :u", u=user)
        return found

    service._view = view
    try:
        response = client.get("/api/v1/dashboard/sales", headers=auth(token))
        assert response.status_code == 403
    finally:
        service._view = real
        _run(sales_db, "UPDATE users SET country = 'EG' WHERE id = :u", u=user)


@pytest.mark.parametrize(
    "params",
    [
        {"start": "2026-06-01"},
        {"start": "2026-06-30", "end": "2026-06-01"},
        {"start": "2024-07-01", "end": "2026-06-30"},
        {"region": "ATLANTIS"},
        {"region": "EUROPE' OR '1'='1"},
        {"currency": "usd"},
        {"currency": "EGP"},
        {"start": "now", "end": "now"},
    ],
)
def test_filters_are_checked(
    client: TestClient, sales_db: DbHarness, params: dict[str, str]
) -> None:
    for path in ("", "/evidence", "/export.csv"):
        assert _get(client, sales_db, path, **params).status_code == 422
    assert _get(client, sales_db, "/details", kind="orders").status_code == 422
    assert _get(client, sales_db, "/details", kind="days", sort="units").status_code == 422
    assert _get(client, sales_db, "/details", kind="products", sort="c.net").status_code == 422


def _sections(client: TestClient, db: DbHarness, who: str) -> dict[str, list[dict[str, Any]]]:
    response = client.get("/api/v1/dashboard/views", headers=auth(login(client, db, who)))
    assert response.status_code == 200
    found: dict[str, list[dict[str, Any]]] = {}
    for section in response.json()["sections"]:
        found.setdefault(section["title"], []).append(section)
    return found


def test_department_admins_see_counts_of_the_accounts_they_administer(
    client: TestClient, sales_db: DbHarness
) -> None:
    (sales,) = _sections(client, sales_db, "niletech/sales-admin")["Account status"]
    assert sales["board"] == "administration"
    expected = _one(
        sales_db,
        "SELECT count(*) AS n, count(*) FILTER (WHERE status = 'active') AS active FROM users"
        " WHERE department = 'sales' AND tenant_id = (SELECT id FROM tenants WHERE slug = 'niletech')",
    )
    assert sales["rows"] == [
        ["sales", str(expected.n), str(expected.active), str(expected.n - expected.active)]
    ]
    everyone = _sections(client, sales_db, "niletech/access-admin")["Account status"][0]
    departments = {row[0] for row in everyone["rows"]}
    assert {"sales", "finance", "hr"} <= departments  # unscoped administration
    for who in ("niletech/sales-reader", READER, "isolation-test/finance-reader"):
        assert "Account status" not in _sections(client, sales_db, who)


def test_a_published_summary_reaches_only_its_recipient_until_policy_changes(
    client: TestClient, sales_db: DbHarness
) -> None:
    from app.db.engine import tenant_transaction
    from app.reporting.board_publish import Refused, publish, revoke

    service = client.app.state.dashboard  # type: ignore[attr-defined]
    users = sales_db.foundation.tenants["niletech"].users
    tenant = sales_db.foundation.tenants["niletech"].id

    def share(source: str, recipient: str, topic: str, apply: bool = True) -> list[Any]:
        return publish(
            sales_db.owner_engine, service._app, service._executor, tenant,
            users[source].id, users[recipient].id, topic, apply=apply,
        )  # fmt: skip

    for source, recipient, topic in (
        ("finance-reader", "hr-admin", "sales"),  # not the recipient's department
        ("finance-reader", "finance-reader", "executive"),  # to oneself
        ("finance-reader", "denied-reader", "executive"),  # explicitly denied
        ("sales-reader", "sales-admin", "sales"),  # the publisher cannot query sales
    ):
        with pytest.raises(Refused):
            share(source, recipient, topic)
    preview = share("finance-reader", "sales-admin", "sales", apply=False)
    assert [s.title for s in preview] == ["Monthly sales"]
    assert "Monthly sales" not in _sections(client, sales_db, "niletech/sales-admin")

    (published,) = share("finance-reader", "sales-admin", "sales")
    finance = _sections(client, sales_db, READER)["Business performance"][0]
    (shown,) = _sections(client, sales_db, "niletech/sales-admin")["Monthly sales"]
    assert shown["published_at"] and shown["metrics"] == finance["metrics"]
    assert shown["sources"] == ["Sales orders"]
    # A summary, not access: the figures behind it stay closed.
    token = login(client, sales_db, "niletech/sales-admin")
    for path in PATHS:
        got = client.get(f"/api/v1/dashboard/sales{path}", headers=auth(token))
        assert got.status_code == 403
    # Row security: no other account reads the row, not even through the table.
    for who, rows in (("sales-admin", 1), ("sales-reader", 0), ("access-admin", 0)):
        with tenant_transaction(service._app, tenant, users[who].id) as conn:
            count = conn.execute(text("SELECT count(*) FROM dashboard_publications")).scalar_one()
        assert count == rows, who
    for who in ("niletech/sales-reader", "isolation-test/finance-reader"):
        assert "Monthly sales" not in _sections(client, sales_db, who)

    # Any access policy change hides it until it is published again.
    other = users["hr-reader"].id
    _run(sales_db, "UPDATE users SET clearance = clearance WHERE id = :u", u=other)
    _run(sales_db, "UPDATE users SET country = 'AE' WHERE id = :u", u=other)
    _run(sales_db, "UPDATE users SET country = 'EG' WHERE id = :u", u=other)
    assert "Monthly sales" not in _sections(client, sales_db, "niletech/sales-admin")
    share("finance-reader", "sales-admin", "sales")
    assert "Monthly sales" in _sections(client, sales_db, "niletech/sales-admin")

    assert revoke(sales_db.owner_engine, tenant, users["sales-admin"].id, "sales") == 1
    assert "Monthly sales" not in _sections(client, sales_db, "niletech/sales-admin")
    audit = _one(
        sales_db,
        "SELECT count(*) FILTER (WHERE action = 'dashboard.publish') AS published,"
        " count(*) FILTER (WHERE action = 'dashboard.revoke') AS revoked"
        " FROM audit_events WHERE event_type = 'dashboard.publish'",
    )
    assert (audit.published, audit.revoked) == (2, 1)
    assert published.title == "Monthly sales"


# -- questions from the dashboard ------------------------------------------------------------


def _context(**more: Any) -> dict[str, Any]:
    return {**JUNE, "currency": "USD", **more}


def _evidence_sql(db: DbHarness, stream: Stream) -> list[str]:
    with db.owner_engine.connect() as conn:
        return list(
            conn.execute(
                text("SELECT executed_sql FROM report_evidence WHERE run_id = :r"),
                {"r": stream.run_id},
            ).scalars()
        )


def test_a_filtered_question_stays_inside_the_view(client: TestClient, sales_db: DbHarness) -> None:
    token = login(client, sales_db, READER)
    stream = ask(client, token, "What were net sales?", dashboard=_context(region="EUROPE"))
    assert stream.done["outcome"] == "published", stream.raw
    expected = _fulfilled(sales_db, "2026-06-01", "2026-06-30", "EUROPE")
    assert f"{expected.net:,.2f}" in stream.raw
    everything = _fulfilled(sales_db, "2026-06-01", "2026-06-30")
    assert f"{everything.net:,.2f}" not in stream.raw
    queries = _evidence_sql(sales_db, stream)
    assert queries and all("EUROPE" in q and "2026-06-01" in q and "USD" in q for q in queries)
    shown = stream.frames[0].data["dashboard"]
    assert shown["region"]["label"] == "Europe" and shown["period"]["label"] == "June 2026"
    # The saved conversation shows what was typed, not the server's wording.
    with sales_db.owner_engine.connect() as conn:
        typed = conn.execute(
            text("SELECT question FROM chat_turns WHERE run_id = :r"), {"r": stream.run_id}
        ).scalar_one()
    assert typed == "What were net sales?"


def test_the_insight_question_compares_regions(client: TestClient, sales_db: DbHarness) -> None:
    view = _view(client, sales_db, **JUNE)
    token = login(client, sales_db, READER)
    stream = ask(client, token, view["insight"]["question"], dashboard=_context())
    assert stream.done["outcome"] == "published", stream.raw
    for month, last in (("06", "30"), ("05", "31")):
        for region in ("EUROPE", "GULF"):
            amount = _fulfilled(sales_db, f"2026-{month}-01", f"2026-{month}-{last}", region).net
            assert f"{amount:,.2f}" in stream.raw or str(amount) in stream.raw


@pytest.mark.parametrize(
    ("question", "context"),
    [
        ("What were net sales in March 2025?", {}),
        ("What were net sales in the Gulf region?", {"region": "EUROPE"}),
        ("What were net sales?", {"region": "ATLANTIS"}),
        ("How many cancelled orders were there?", {}),
        ("What were net sales in May 2026?", {"compare": False}),
    ],
)
def test_questions_outside_the_view_are_refused_not_widened(
    client: TestClient, sales_db: DbHarness, question: str, context: dict[str, Any]
) -> None:
    token = login(client, sales_db, READER)
    stream = ask(client, token, question, dashboard=_context(**context))
    assert stream.done["outcome"] == "abstained", stream.raw
    assert "dashboard" in stream.done["abstention"]["message"]
    assert not stream.of("token") or "USD" not in str([f.data for f in stream.of("token")])


def test_the_rules_rank_days_and_answer_nothing_unrelated(
    client: TestClient, sales_db: DbHarness
) -> None:
    """The planning model is the fake one here, so both questions are read by the rules."""

    token = login(client, sales_db, READER)
    stream = ask(client, token, "Which days had the highest net sales?", dashboard=_context())
    best = _one(
        sales_db,
        "SELECT sum(subtotal) AS net FROM sales_orders WHERE status = 'FULFILLED'"
        " AND order_date BETWEEN '2026-06-01' AND '2026-06-30'"
        " GROUP BY order_date ORDER BY 1 DESC LIMIT 1",
    )
    assert stream.done["outcome"] == "published" and f"{best.net:,.2f}" in stream.raw
    stream = ask(client, token, "Who is the chief executive?", dashboard=_context())
    assert stream.done["outcome"] == "abstained", stream.raw
    assert "dashboard" in stream.done["abstention"]["message"]


def test_a_denied_account_gets_no_figures_through_a_dashboard_question(
    client: TestClient, sales_db: DbHarness
) -> None:
    token = login(client, sales_db, "niletech/denied-reader")
    stream = ask(client, token, "What were net sales?", dashboard=_context())
    assert stream.done["outcome"] == "abstained"
    assert stream.done["abstention"]["code"] == "no_accessible_data"


# -- uploaded registers (last: they extend the data for the rest of the module) ---------------


def test_an_upload_the_caller_cannot_read_adds_nothing(
    client: TestClient, sales_db: DbHarness
) -> None:
    document = _upload(client, sales_db, "July orders.txt", JULY)
    assert _view(client, sales_db)["scope"]["period"]["label"] == "July 2026"
    _run(sales_db, "DELETE FROM resource_grants WHERE resource_id = :d", d=document)
    view = _view(client, sales_db)
    assert view["scope"]["period"]["label"] == "June 2026"
    assert view["coverage"]["last"] == "2026-06-30"
    july = _view(client, sales_db, start="2026-07-01", end="2026-07-31")
    assert july["status"] == "period_unavailable" and "3,000" not in str(july)


def test_an_uploaded_month_uses_honest_fallbacks(client: TestClient, sales_db: DbHarness) -> None:
    with sales_db.owner_engine.connect() as conn:
        document = conn.execute(
            text("SELECT document_id FROM sales_upload_imports WHERE status = 'imported'")
        ).scalar_one()
        group = conn.execute(
            text("SELECT id FROM groups WHERE key = 'all-staff' AND tenant_id = :t"),
            {"t": sales_db.foundation.tenants["niletech"].id},
        ).scalar_one()
    _run(
        sales_db,
        "INSERT INTO resource_grants (tenant_id, resource_id, group_id, effect, action)"
        " SELECT tenant_id, id, :g, 'allow', 'resource.read' FROM resources WHERE id = :d",
        g=group, d=document,
    )  # fmt: skip
    view = _view(client, sales_db)
    assert view["scope"]["period"]["label"] == "July 2026"
    assert view["source"]["uploads"] == ["July orders"] or len(view["source"]["uploads"]) == 1
    assert _metric(view, "net_sales")["value"] == "3000.00"
    assert _metric(view, "tax")["label"] == "Tax"  # no "1 active customer"
    assert "customers" not in {m["key"] for m in view["metrics"]}
    assert view["options"]["regions"] == [] and view["options"]["regions_reason"]
    assert view["breakdown"]["kind"] == "week"
    assert sum(Decimal(i["value"]) for i in view["breakdown"]["items"]) == Decimal("3000.00")
    assert view["table"]["kind"] == "days" and view["table"]["reason"]
    limited = _view(client, sales_db, region="EUROPE", start="2026-07-01", end="2026-07-31")
    assert limited["status"] == "region_unavailable" and limited["metrics"] == []

    mixed = _view(client, sales_db, start="2026-06-15", end="2026-07-14")
    both = _fulfilled(sales_db, "2026-06-15", "2026-07-14")
    assert _metric(mixed, "net_sales")["value"] == str(both.net)
    known = _metric(mixed, "known_customers")
    assert known["value"] == str(both.customers - 1) and "of" in known["note"]
    assert mixed["breakdown"]["items"][-1]["label"] == "Region not recorded"
    assert mixed["table"]["kind"] == "days"

    # Some of these orders may be Europe's: a figure for Europe would be too low, unsaid.
    partly = _view(client, sales_db, start="2026-06-15", end="2026-07-14", region="EUROPE")
    assert partly["status"] == "region_unavailable" and partly["metrics"] == []
    assert "do not record a region" in partly["message"] and " of " in partly["message"]

    token = login(client, sales_db, READER)
    stream = ask(
        client, token, "How many customers ordered?",
        dashboard={"start": "2026-07-01", "end": "2026-07-31", "currency": "USD"},
    )  # fmt: skip
    assert stream.done["outcome"] == "abstained"
    assert "does not name customers" in stream.done["abstention"]["message"]
    for start in ("2026-07-01", "2026-06-15"):
        products = ask(
            client,
            token,
            "What are the top products by net sales?",
            dashboard={"start": start, "end": "2026-07-31", "currency": "USD"},
        )
        assert products.done["outcome"] == "abstained"
        assert "Product details are missing" in products.done["abstention"]["message"]


def test_zero_base_and_switched_off_reports(client: TestClient, sales_db: DbHarness) -> None:
    tenant = sales_db.foundation.tenants["niletech"].id
    with sales_db.owner_engine.connect() as conn:
        packs = conn.execute(
            text("SELECT enabled_packs FROM tenant_settings WHERE tenant_id = :t"), {"t": tenant}
        ).scalar_one()
    less = [p for p in packs if p != "sales_reports"]
    change = "UPDATE tenant_settings SET enabled_packs = :p WHERE tenant_id = :t"
    _run(sales_db, change, p=less, t=tenant)
    try:
        assert _get(client, sales_db).json()["error"]["code"] == "capability_disabled"
    finally:
        _run(sales_db, change, p=packs, t=tenant)


def test_one_region_is_not_reported_from_orders_that_record_none(
    client: TestClient, sales_db: DbHarness
) -> None:
    """July has sales but no regions: Europe must not read as a fall to zero."""

    view = _view(client, sales_db)
    period = view["scope"]["period"]
    assert period["label"] == "July 2026"
    context = {"start": period["start"], "end": period["end"], "currency": "USD"}
    token = login(client, sales_db, READER)
    stream = ask(
        client, token, "Compare net sales in Europe with the previous month", dashboard=context
    )
    assert stream.done["outcome"] == "abstained", stream.raw
    assert "does not record a region" in stream.done["abstention"]["message"]


def test_short_dashboard_total_skips_model_planning(
    client: TestClient, sales_db: DbHarness, monkeypatch: pytest.MonkeyPatch
) -> None:
    deps = client.app.state.report_runner.workflow.deps  # type: ignore[attr-defined]
    monkeypatch.setattr(deps, "settings", deps.settings.model_copy(update={"report_planner": True}))
    visited: list[str] = []
    monkeypatch.setattr(deps, "before_node", lambda name, state: visited.append(name))
    token = login(client, sales_db, READER)
    start, end = "2026-06-08", "2026-06-14"
    expected = _fulfilled(sales_db, start, end, "EUROPE")
    stream = ask(
        client,
        token,
        "What were net sales?",
        dashboard={"start": start, "end": end, "region": "EUROPE", "currency": "USD"},
    )
    assert stream.done["outcome"] == "published", stream.raw
    assert "analyse" in visited and "plan" not in visited
    assert f"{expected.net:,.2f}" in stream.raw


def test_targets_require_current_permission_and_reviewed_content(
    client: TestClient, sales_db: DbHarness, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.reporting.approved_editions import EDITIONS

    doc = _upload(
        client,
        sales_db,
        "targets.txt",
        "2026-Q2 sales targets\n\n2 representative targets for 2026-04-01 to 2026-06-30, "
        "USD 30.00 in total.\n\nBy region: GULF 2 targets, USD 30.00, largest USD 20.00.",
        "sales",
    )
    path = "/api/v1/dashboard/views"
    headers = auth(login(client, sales_db, "niletech/sales-reader"))
    assert not client.get(path, headers=headers).json()["sections"]
    sha = _one(
        sales_db,
        "SELECT text_sha256 FROM document_versions WHERE document_id=:d AND version=1",
        d=doc,
    )[0]
    monkeypatch.setitem(EDITIONS, sha, ("sales", "targets-2026-q2"))
    catalog = client.get(path, headers=headers).json()
    assert not catalog["sales"]
    (section,) = catalog["sections"]
    assert section["rows"] == [["GULF", "30.00", "2", "20.00"]]
    _run(sales_db, "DELETE FROM resource_grants WHERE resource_id = :d", d=doc)
    assert not client.get(path, headers=headers).json()["sections"]


def test_migration_0040_publishes_nothing_and_round_trips() -> None:
    from alembic import command
    from alembic.config import Config

    from tests.integration.conftest import migrate

    def exists(db: DbHarness) -> Any:
        return _one(db, "SELECT to_regclass('dashboard_publications') IS NOT NULL AS found").found

    with disposable_database(seed=True, revision="0039_jira_account_reports") as harness:
        assert exists(harness) is False
        migrate(harness, "0040_dashboard_publications")
        assert exists(harness) is True
        assert _one(harness, "SELECT count(*) AS n FROM dashboard_publications").n == 0
        grants = _one(
            harness,
            "SELECT string_agg(privilege_type, ',' ORDER BY privilege_type) AS p"
            " FROM information_schema.role_table_grants"
            " WHERE table_name = 'dashboard_publications' AND grantee = :r",
            r=harness.app_role,
        )
        assert grants.p == "SELECT"  # the application can never write a publication
        config = Config("alembic.ini")
        config.attributes["url"] = harness.owner_url
        with pytest.MonkeyPatch.context() as env:
            env.setenv("EAIOS_APP_DB_ROLE", harness.app_role)
            env.setenv("EAIOS_REPORT_DB_ROLE", harness.report_role)
            command.downgrade(config, "0039_jira_account_reports")
        assert exists(harness) is False
        migrate(harness, "0040_dashboard_publications")
        assert exists(harness) is True


def test_live_dashboard_follows_data_and_permissions(
    client: TestClient, sales_db: DbHarness
) -> None:
    from app.reporting.board_publish import Refused, publish, revoke

    service = client.app.state.dashboard  # type: ignore[attr-defined]
    tenant = sales_db.foundation.tenants["niletech"]
    source = tenant.users["finance-reader"].id
    recipient = tenant.users["sales-admin"].id
    headers = auth(login(client, sales_db, "niletech/sales-admin"))

    def share() -> None:
        publish(
            sales_db.owner_engine,
            service._app,
            service._executor,
            tenant.id,
            source,
            recipient,
            "sales",
            apply=True,
            live=True,
        )

    def amount() -> Decimal | None:
        response = client.get("/api/v1/dashboard/views", headers=headers)
        assert response.status_code == 200 and not response.json()["sales"]
        for section in response.json()["sections"]:
            if section["title"] == "Monthly sales":
                assert section["shared_live"] and section["published_at"] is None
                assert section["sources"] == ["Sales orders"]
                return Decimal(section["metrics"]["Net sales"])
        return None

    share()
    original = amount()
    assert original
    audit = _one(
        sales_db,
        "SELECT user_id,details FROM audit_events WHERE action='dashboard.publish' "
        "ORDER BY occurred_at DESC LIMIT 1",
    )
    assert (
        audit.user_id is None
        and audit.details["source"] == str(source)
        and audit.details["operator"]
    )
    _run(sales_db, "UPDATE dashboard_publications SET published_at=now()-interval '31 days'")
    _upload(
        client, sales_db, "unrelated.txt", "An ordinary HR memo without financial records.", "hr"
    )
    assert amount() == original
    _run(
        sales_db,
        "INSERT INTO sales_orders (tenant_id,id,order_number,customer_id,order_date,region,"
        "status,subtotal,tax,total,currency) SELECT tenant_id,gen_random_uuid(),'LIVE-1',customer_id,"
        "(SELECT max(order_date) FROM sales_orders),region,'FULFILLED',10,0,10,'USD' "
        "FROM sales_orders LIMIT 1",
    )
    try:
        assert amount() == original + 10
    finally:
        _run(sales_db, "DELETE FROM sales_orders WHERE order_number='LIVE-1'")
    assert amount() == original
    doc = _upload(client, sales_db, "sales-memo.txt", "Sales team meeting notes.", "sales")
    _run(
        sales_db,
        "INSERT INTO resource_grants (tenant_id,resource_id,user_id,effect,action) "
        "VALUES (:t,:d,:u,'deny','resource.read')",
        t=tenant.id,
        d=doc,
        u=recipient,
    )
    assert amount() is None
    with pytest.raises(Refused, match="Explicit denial"):
        share()
    _run(
        sales_db,
        "DELETE FROM resource_grants WHERE resource_id=:d AND user_id=:u",
        d=doc,
        u=recipient,
    )
    assert amount() == original
    _run(sales_db, "UPDATE users SET country='AE' WHERE id=:u", u=source)
    try:
        assert amount() is None
    finally:
        _run(sales_db, "UPDATE users SET country='EG' WHERE id=:u", u=source)
    assert amount() == original
    assert revoke(sales_db.owner_engine, tenant.id, recipient, "sales") == 1
    assert amount() is None
