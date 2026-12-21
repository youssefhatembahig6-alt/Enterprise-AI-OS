"""Uploaded order registers load into the sales data and leave it on delete (live
2026-12-06: Q3/Q4 2026 registers were documents only, and sales reports refused every
period after the reference pack's 30 June 2026)."""

from __future__ import annotations

import base64
import uuid
from collections.abc import Iterator
from datetime import date
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.db.engine import tenant_transaction
from app.main import create_app
from app.reporting.store import dataset_info
from tests.integration.conftest import DbHarness, disposable_database, document_settings, login
from tests.integration.document_support import auth, wait_status

UPLOADER = "niletech/access-admin"
JULY = """NileTech sales orders
July 2026 fulfilled sales
2 orders | USD 3,000.00 net
Includes fulfilled orders dated July 1 through July 31, regardless of invoice status.
The following pages list all 4 July 2026 orders by order date.
Order Order date Status Net Tax Gross
SO-900001 2026-07-01 FULFILLED 1,000.00 140.00 1,140.00
SO-900002 2026-07-10 FULFILLED 2,000.00 280.00 2,280.00
SO-900003 2026-07-20 PENDING 500.00 70.00 570.00
SO-900004 2026-07-31 CANCELLED 400.00 56.00 456.00
NileTech 0.1.6 / USD
"""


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
        str(tmp_path_factory.mktemp("sales-upload")),
        "su" + uuid.uuid4().hex[:8],
    )
    with TestClient(create_app(settings)) as c:
        yield c
        c.app.state.documents._qdrant.delete_collection(  # type: ignore[attr-defined]
            c.app.state.report_runner.documents_workflow.collection()  # type: ignore[attr-defined]
        )


def _upload(
    client: TestClient, db: DbHarness, name: str, body: str, department: str = "finance"
) -> str:
    token = login(client, db, UPLOADER)
    response = client.post(
        "/api/v1/documents",
        json={
            "filename": name,
            "content_base64": base64.b64encode(body.encode()).decode(),
            "department": department,
            "permissions": {
                "classification": "internal",
                "department_restricted": False,
                "allowed_countries": ["*"],
                "grants": [{"effect": "allow", "group": "all-staff"}],
            },
        },
        headers=auth(token),
    )
    assert response.status_code == 202, response.text
    document_id = str(response.json()["document_id"])
    assert wait_status(db, document_id, {"ready", "failed"}) == "ready"
    return document_id


def _uploaded(db: DbHarness, document_id: str) -> list[Any]:
    with db.owner_engine.connect() as conn:
        return list(
            conn.execute(
                text(
                    "SELECT o.order_number, o.status, o.subtotal, o.region FROM sales_orders o"
                    " JOIN sales_order_uploads u ON u.tenant_id = o.tenant_id AND u.order_id = o.id"
                    " WHERE u.document_id = :d ORDER BY o.order_number"
                ),
                {"d": document_id},
            ).all()
        )


def _coverage(client: TestClient, db: DbHarness) -> date:
    tenant = db.foundation.tenants["niletech"].id
    with tenant_transaction(client.app.state.documents._engine, tenant) as conn:  # type: ignore[attr-defined]
        info = dataset_info(conn)
    assert info is not None
    reference: date = info["reference_date"]
    return reference


def _detail(client: TestClient, db: DbHarness, document_id: str) -> dict[str, Any]:
    response = client.get(
        f"/api/v1/documents/{document_id}", headers=auth(login(client, db, UPLOADER))
    )
    assert response.status_code == 200, response.text
    return dict(response.json())


def test_upload_adds_orders_extends_coverage_and_delete_removes_them(
    client: TestClient, sales_db: DbHarness
) -> None:
    assert _coverage(client, sales_db) == date(2026, 6, 30)
    with sales_db.owner_engine.connect() as conn:
        before = conn.execute(text("SELECT count(*) FROM sales_orders")).scalar_one()

    document_id = _upload(client, sales_db, "july-2026-orders.txt", JULY)

    rows = _uploaded(sales_db, document_id)
    assert [r.order_number for r in rows] == ["SO-900001", "SO-900002", "SO-900003", "SO-900004"]
    assert {r.region for r in rows} == {"UNSPECIFIED"}
    assert _coverage(client, sales_db) == date(2026, 7, 31)
    status = _detail(client, sales_db, document_id)["sales_orders"]
    assert status["status"] == "imported" and status["orders"] == 4
    assert (status["period_start"], status["period_end"]) == ("2026-07-01", "2026-07-31")
    assert status["coverage"] == "verified"

    token = login(client, sales_db, UPLOADER)
    assert client.delete(f"/api/v1/documents/{document_id}", headers=auth(token)).status_code == 204

    assert _uploaded(sales_db, document_id) == []
    with sales_db.owner_engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM sales_orders")).scalar_one() == before
        assert (
            conn.execute(
                text("SELECT count(*) FROM sales_upload_imports WHERE document_id = :d"),
                {"d": document_id},
            ).scalar_one()
            == 0
        )
    assert _coverage(client, sales_db) == date(2026, 6, 30)


def test_an_order_number_already_in_the_data_blocks_the_whole_file(
    client: TestClient, sales_db: DbHarness
) -> None:
    with sales_db.owner_engine.connect() as conn:
        pack = conn.execute(
            text("SELECT order_number, subtotal FROM sales_orders ORDER BY order_number LIMIT 1")
        ).one()
    clash = JULY.replace("SO-900002", pack.order_number)
    document_id = _upload(client, sales_db, "clash.txt", clash)

    assert _uploaded(sales_db, document_id) == []
    status = _detail(client, sales_db, document_id)["sales_orders"]
    assert status["status"] == "conflict"
    assert pack.order_number in status["message"]
    with sales_db.owner_engine.connect() as conn:
        kept = conn.execute(
            text("SELECT subtotal FROM sales_orders WHERE order_number = :n"),
            {"n": pack.order_number},
        ).scalar_one()
    assert kept == pack.subtotal
    assert _coverage(client, sales_db) == date(2026, 6, 30)


def test_other_departments_and_plain_documents_add_nothing(
    client: TestClient, sales_db: DbHarness
) -> None:
    hr = _upload(client, sales_db, "hr-orders.txt", JULY.replace("SO-9000", "SO-9100"), "hr")
    assert _uploaded(sales_db, hr) == []
    assert _detail(client, sales_db, hr)["sales_orders"] is None

    plain = _upload(client, sales_db, "memo.txt", "Quarterly memo\nNo orders in this file.\n")
    assert _detail(client, sales_db, plain)["sales_orders"] is None


def test_the_application_role_still_cannot_write_sales_tables(sales_db: DbHarness) -> None:
    with sales_db.owner_engine.connect() as conn:
        for privilege in ("INSERT", "UPDATE", "DELETE"):
            assert not conn.execute(
                text("SELECT has_table_privilege(:r, 'sales_orders', :p)"),
                {"r": sales_db.app_role, "p": privilege},
            ).scalar_one()


def test_an_earlier_file_covers_only_the_days_it_states(
    client: TestClient, sales_db: DbHarness
) -> None:
    def covered() -> date:
        tenant = sales_db.foundation.tenants["niletech"].id
        engine = client.app.state.documents._engine  # type: ignore[attr-defined]
        with tenant_transaction(engine, tenant) as conn:
            info = dataset_info(conn)
        assert info is not None
        first: date = info["covered_from"]
        return first

    base = covered()
    assert base.day == 1
    before = date(base.year - (base.month == 1), (base.month - 2) % 12 + 1, 15)
    month, year = before.strftime("%B"), before.year
    title = f"NileTech sales orders\n{month} {year} fulfilled sales\n"
    stated = f"Includes fulfilled orders dated {month} 15 through {month} 30.\n"
    count = "3 orders | USD 300.00 net\n"
    listed = f"The following pages list all 3 {month} {year} orders by order date.\n"

    def rows(first: int) -> str:
        return "Order Order date Status Net Tax Gross\n" + "".join(
            f"SO-{first + n} {year}-{before.month:02}-{16 + n} FULFILLED 100.00 14.00 114.00\n"
            for n in range(3)
        )

    # Without control totals that reconcile, a file never extends what the data covers.
    for body, coverage, expected in (
        (title + stated + rows(930001) + "USD\n", "unverified", base),
        (title + count + stated + listed + rows(940001) + "USD\n", "verified", before),
    ):
        document_id = _upload(client, sales_db, f"earlier-{coverage}.txt", body)
        assert len(_uploaded(sales_db, document_id)) == 3
        assert _detail(client, sales_db, document_id)["sales_orders"]["coverage"] == coverage
        assert covered() == expected
        token = login(client, sales_db, UPLOADER)
        deleted = client.delete(f"/api/v1/documents/{document_id}", headers=auth(token))
        assert deleted.status_code == 204
    assert covered() == base
