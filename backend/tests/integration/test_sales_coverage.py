"""Plain sales totals over the days the data covers, through the chat's auto routing.

Live 2026-12-08: "Sales of 2026" and "Total sales" were refused ("can't report 2026 yet")
because the data ends before the year does. They now answer the covered part with its
exact dates and the cutoff; full-year actuals, uncovered periods and verified zeros each
get their own answer. Figures from uploaded files follow those files' permissions when
first published and when reopened, and an upload without reconciled control totals
never moves the coverage cutoff.
"""

from __future__ import annotations

import base64
import uuid
from collections.abc import Iterator
from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.main import create_app
from tests.integration.conftest import DbHarness, disposable_database, document_settings, login
from tests.integration.document_support import wait_status
from tests.integration.report_support import Stream, ask, auth, replay

READER = "niletech/finance-reader"
UPLOADER = "niletech/access-admin"
TODAY = date(2026, 12, 8)

# A July 2026 register with control totals that reconcile (verified coverage).
JULY = """NileTech sales orders
July 2026 fulfilled sales
2 orders | USD 3,000.00 net
Includes fulfilled orders dated July 1 through July 31, regardless of invoice status.
The following pages list all 4 July 2026 orders by order date.
Order Order date Status Net Tax Gross
SO-910001 2026-07-01 FULFILLED 1,000.00 140.00 1,140.00
SO-910002 2026-07-10 FULFILLED 2,000.00 280.00 2,280.00
SO-910003 2026-07-20 PENDING 500.00 70.00 570.00
SO-910004 2026-07-31 CANCELLED 400.00 56.00 456.00
NileTech 0.1.6 / USD
"""


def _dataset(db: DbHarness) -> None:
    from app.business_data.loader import import_sales_dataset
    from app.business_data.model import normalize
    from app.business_data.source import verify_vendored

    source = verify_vendored()
    import_sales_dataset(db.owner_engine, source, normalize(source), environment="test")


@pytest.fixture(scope="module")
def sales_db() -> Iterator[DbHarness]:
    with disposable_database(seed=True) as db:
        _dataset(db)
        yield db


def _client(
    db: DbHarness, stub: str, qdrant: str, tmp: pytest.TempPathFactory
) -> Iterator[TestClient]:
    settings = document_settings(
        db,
        stub,
        qdrant,
        str(tmp.mktemp("sales-coverage")),
        "sc" + uuid.uuid4().hex[:8],
        REPORT_DATABASE_URL=db.report_url,
    )
    with TestClient(create_app(settings)) as c:
        c.app.state.report_runner.workflow.deps.today = lambda: TODAY  # type: ignore[attr-defined]
        yield c
        c.app.state.documents._qdrant.delete_collection(  # type: ignore[attr-defined]
            c.app.state.report_runner.documents_workflow.collection()  # type: ignore[attr-defined]
        )


@pytest.fixture(scope="module")
def client(
    sales_db: DbHarness,
    stub_http_url: str,
    qdrant_url: str,
    tmp_path_factory: pytest.TempPathFactory,
) -> Iterator[TestClient]:
    yield from _client(sales_db, stub_http_url, qdrant_url, tmp_path_factory)


def _fulfilled(db: DbHarness, start: str, end: str) -> Decimal:
    with db.owner_engine.connect() as conn:
        total = conn.execute(
            text(
                "SELECT COALESCE(sum(subtotal), 0) FROM sales_orders"
                " WHERE status = 'FULFILLED' AND order_date BETWEEN :a AND :b"
            ),
            {"a": start, "b": end},
        ).scalar_one()
    return Decimal(total)


def _money(value: Decimal) -> str:
    return f"USD {value:,.2f}"


def _sentences(stream: Stream) -> list[str]:
    return [f.data["text"] for f in stream.of("token") if f.data.get("part") == "text"]


def _result(db: DbHarness, run_id: str) -> dict[str, Any]:
    with db.owner_engine.connect() as conn:
        found: dict[str, Any] = conn.execute(
            text("SELECT result FROM report_runs WHERE id = :r"), {"r": run_id}
        ).scalar_one()
    return found


def _chat(client: TestClient, db: DbHarness, question: str, who: str = READER) -> Stream:
    stream = ask(client, login(client, db, who), question)  # mode "auto", as the chat UI
    assert stream.status_code == 200, stream.raw
    return stream


@pytest.mark.parametrize("question", ["Sales of 2026", "Total sales in 2026"])
def test_a_partly_covered_year_gives_its_verified_partial_total(
    client: TestClient, sales_db: DbHarness, question: str
) -> None:
    stream = _chat(client, sales_db, question)
    assert stream.done["outcome"] == "published", stream.raw
    amount = _money(_fulfilled(sales_db, "2026-01-01", "2026-06-30"))
    lead = _sentences(stream)[0]
    assert lead.startswith(f"2026 sales through 30 June were {amount}"), lead
    assert "covering 1 January to 30 June 2026" in lead
    assert "partial result: data after 30 June 2026 is unavailable" in lead
    result = _result(sales_db, str(stream.run_id))
    coverage = result["data_coverage"]
    assert coverage["partial"] is True and coverage["cutoff"] == "2026-06-30"
    assert [(p["start"], p["end"]) for p in coverage["covered"]] == [("2026-01-01", "2026-06-30")]
    assert [(p["start"], p["end"]) for p in coverage["unavailable"]] == [
        ("2026-07-01", "2026-12-31")
    ]
    assert result["definition"]["currency"] == "USD"
    assert result["definition"]["included_statuses"] == ["FULFILLED"]


def test_total_sales_with_no_date_covers_every_available_day(
    client: TestClient, sales_db: DbHarness
) -> None:
    stream = _chat(client, sales_db, "Total sales")
    assert stream.done["outcome"] == "published", stream.raw
    amount = _money(_fulfilled(sales_db, "2024-07-01", "2026-06-30"))
    lead = _sentences(stream)[0]
    assert (
        "Total net sales (tax-exclusive) across all available data, "
        f"1 July 2024 to 30 June 2026: {amount}"
    ) in lead, lead
    assert "status Fulfilled" in lead and "Data after 30 June 2026 is unavailable" in lead
    assert "Every month in this range has recorded orders" in lead
    assert _result(sales_db, str(stream.run_id))["data_coverage"]["partial"] is False


def test_a_fully_covered_year_returns_its_full_total(
    client: TestClient, sales_db: DbHarness
) -> None:
    stream = _chat(client, sales_db, "Sales of 2025")
    assert stream.done["outcome"] == "published", stream.raw
    amount = _money(_fulfilled(sales_db, "2025-01-01", "2025-12-31"))
    assert any(amount in s for s in _sentences(stream)), _sentences(stream)
    assert not any("partial" in s.lower() for s in _sentences(stream))
    assert _result(sales_db, str(stream.run_id))["data_coverage"]["partial"] is False


def test_an_uncovered_year_is_unavailable_not_zero(client: TestClient, sales_db: DbHarness) -> None:
    stream = _chat(client, sales_db, "Sales of 2027")
    assert stream.done["outcome"] == "abstained"
    message = stream.done["abstention"]["message"]
    assert stream.done["abstention"]["code"] == "period_unavailable"
    assert "unavailable" in message and "not a zero-sales result" in message
    assert "USD 0.00" not in stream.raw


def test_full_year_actuals_are_refused_with_the_partial_total_offered(
    client: TestClient, sales_db: DbHarness
) -> None:
    stream = _chat(client, sales_db, "Total sales for the full year 2026")
    assert stream.done["outcome"] == "abstained", stream.raw
    message = stream.done["abstention"]["message"]
    assert message.startswith("Full-year 2026 actuals are not available yet")
    assert "1 January to 30 June 2026" in message and "Sales of 2026" in message


def test_today_caps_the_cutoff(client: TestClient, sales_db: DbHarness) -> None:
    workflow = client.app.state.report_runner.workflow  # type: ignore[attr-defined]
    workflow.deps.today = lambda: date(2026, 3, 15)
    try:
        stream = _chat(client, sales_db, "Sales of 2026")
    finally:
        workflow.deps.today = lambda: TODAY
    amount = _money(_fulfilled(sales_db, "2026-01-01", "2026-03-15"))
    assert _sentences(stream)[0].startswith(f"2026 sales through 15 March were {amount}")


def _upload(client: TestClient, db: DbHarness, body: str, group: str) -> str:
    response = client.post(
        "/api/v1/documents",
        json={
            "filename": f"orders-{uuid.uuid4().hex[:6]}.txt",
            "content_base64": base64.b64encode(body.encode()).decode(),
            "department": "finance",
            "permissions": {
                "classification": "internal",
                "department_restricted": False,
                "allowed_countries": ["*"],
                "grants": [{"effect": "allow", "group": group}],
            },
        },
        headers=auth(login(client, db, UPLOADER)),
    )
    assert response.status_code == 202, response.text
    document_id = str(response.json()["document_id"])
    assert wait_status(db, document_id, {"ready", "failed"}) == "ready"
    return document_id


def _grant(client: TestClient, db: DbHarness, document_id: str, group: str) -> None:
    response = client.put(
        f"/api/v1/documents/{document_id}/permissions",
        json={
            "classification": "internal",
            "department_restricted": False,
            "allowed_countries": ["*"],
            "grants": [{"effect": "allow", "group": group}],
        },
        headers=auth(login(client, db, UPLOADER)),
    )
    assert response.status_code == 204, response.text


def _delete(client: TestClient, db: DbHarness, document_id: str) -> None:
    token = login(client, db, UPLOADER)
    assert client.delete(f"/api/v1/documents/{document_id}", headers=auth(token)).status_code == 204


def test_upload_figures_follow_the_file_permissions_now_and_on_reopen(
    client: TestClient, sales_db: DbHarness
) -> None:
    document_id = _upload(client, sales_db, JULY, "finance-team")
    try:
        stream = _chat(client, sales_db, "Total sales")
        assert stream.done["outcome"] == "published", stream.raw
        with_july = _fulfilled(sales_db, "2024-07-01", "2026-07-31")
        assert f"1 July 2024 to 31 July 2026: {_money(with_july)}" in _sentences(stream)[0]
        run_id = str(stream.run_id)
        token = login(client, sales_db, READER)
        assert replay(client, token, run_id).of("token")

        _grant(client, sales_db, document_id, "sales-team")  # the reader loses the file

        again = replay(client, login(client, sales_db, READER), run_id)
        assert not again.of("token"), "a revoked source file's figures were replayed"
        assert _money(with_july) not in again.raw
        evidence = _result(sales_db, run_id)["evidence"]["evidence_id"]
        response = client.get(
            f"/api/v1/evidence/{evidence}", headers=auth(login(client, sales_db, READER))
        )
        assert response.status_code in (403, 404), response.text

        now = _chat(client, sales_db, "Total sales")  # their data now ends before the file
        without = _money(_fulfilled(sales_db, "2024-07-01", "2026-06-30"))
        assert f"1 July 2024 to 30 June 2026: {without}" in _sentences(now)[0]
    finally:
        _delete(client, sales_db, document_id)


def test_a_partial_extract_cannot_move_the_cutoff(client: TestClient, sales_db: DbHarness) -> None:
    # The same register with one order missing: the totals no longer reconcile.
    partial = JULY.replace("SO-910002 2026-07-10 FULFILLED 2,000.00 280.00 2,280.00\n", "").replace(
        "SO-9100", "SO-9200"
    )
    document_id = _upload(client, sales_db, partial, "finance-team")
    try:
        with sales_db.owner_engine.connect() as conn:
            coverage = conn.execute(
                text("SELECT coverage FROM sales_upload_imports WHERE document_id = :d"),
                {"d": document_id},
            ).scalar_one()
        assert coverage == "unverified"
        stream = _chat(client, sales_db, "Sales of 2026")
        lead = _sentences(stream)[0]
        assert "through 30 June" in lead and "July" not in lead.split("unavailable")[0], lead
    finally:
        _delete(client, sales_db, document_id)


@pytest.fixture(scope="module")
def zero_db() -> Iterator[DbHarness]:
    with disposable_database(seed=True) as db:
        _dataset(db)
        with db.owner_engine.begin() as conn:  # no order of 2025 was fulfilled
            conn.execute(
                text(
                    "UPDATE sales_orders SET status = 'CANCELLED'"
                    " WHERE order_date BETWEEN '2025-01-01' AND '2025-12-31'"
                )
            )
        yield db


@pytest.fixture(scope="module")
def zero_client(
    zero_db: DbHarness,
    stub_http_url: str,
    qdrant_url: str,
    tmp_path_factory: pytest.TempPathFactory,
) -> Iterator[TestClient]:
    yield from _client(zero_db, stub_http_url, qdrant_url, tmp_path_factory)


def test_a_covered_year_without_sales_is_a_verified_zero(
    zero_client: TestClient, zero_db: DbHarness
) -> None:
    stream = _chat(zero_client, zero_db, "Sales of 2025")
    with zero_db.owner_engine.connect() as conn:
        stats = conn.execute(
            text("SELECT stats FROM report_runs WHERE id = :r"), {"r": stream.run_id}
        ).scalar_one()
    assert stream.done["outcome"] == "published", {
        k: v for k, v in stats.items() if k in ("rejections", "route", "private_reason")
    }
    lead = _sentences(stream)[0]
    assert lead.startswith("Verified zero: the data covers 2025 in full"), lead
    assert "USD 0.00" in lead
    assert _result(zero_db, str(stream.run_id))["data_coverage"]["verified_zero"] is True


@pytest.fixture(scope="module")
def euro_db() -> Iterator[DbHarness]:
    with disposable_database(seed=True) as db:
        _dataset(db)
        with db.owner_engine.begin() as conn:  # every MENA order of 2025 was billed in EUR
            conn.execute(
                text(
                    "UPDATE sales_orders SET currency = 'EUR'"
                    " WHERE order_date BETWEEN '2025-01-01' AND '2025-12-31'"
                    " AND region = (SELECT min(region) FROM sales_orders)"
                )
            )
        yield db


@pytest.fixture(scope="module")
def euro_client(
    euro_db: DbHarness,
    stub_http_url: str,
    qdrant_url: str,
    tmp_path_factory: pytest.TempPathFactory,
) -> Iterator[TestClient]:
    yield from _client(euro_db, stub_http_url, qdrant_url, tmp_path_factory)


def _by_currency(db: DbHarness, start: str, end: str) -> dict[str, Decimal]:
    with db.owner_engine.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT currency, sum(subtotal) FROM sales_orders WHERE status = 'FULFILLED'"
                " AND order_date BETWEEN :a AND :b GROUP BY currency"
            ),
            {"a": start, "b": end},
        ).all()
    return {str(r[0]): Decimal(r[1]) for r in rows}


def test_each_currency_gets_its_own_total_never_one_sum(
    euro_client: TestClient, euro_db: DbHarness
) -> None:
    stream = _chat(euro_client, euro_db, "Total sales in 2025")
    assert stream.done["outcome"] == "published", stream.raw
    expected = _by_currency(euro_db, "2025-01-01", "2025-12-31")
    assert set(expected) == {"EUR", "USD"}
    said = " ".join(_sentences(stream))
    assert "2 currencies" in said and "not added into one total" in said, said
    for code, value in expected.items():
        assert f"{code} {value:,.2f}" in said, (code, said)
    mixed = f"{sum(expected.values()):,.2f}"
    assert mixed not in said  # the two currencies are never added together
    result = _result(euro_db, str(stream.run_id))
    assert result["definition"]["currencies"] == ["EUR", "USD"]
    assert result["chart"]["kind"] == "table"
    labels = result["table"]["row_labels"]
    assert [x.split(" · ")[0] for x in labels] == ["EUR", "USD"], labels
    cells = [c for row in result["table"]["rows"] for c in row]
    shown = {c["display"] for c in cells}
    assert {f"{code} {value:,.2f}" for code, value in expected.items()} <= shown
    with euro_db.owner_engine.connect() as conn:  # each figure is cited to its own query
        evidence = {
            str(r[0]): r[1]
            for r in conn.execute(
                text("SELECT id, semantics FROM report_evidence WHERE run_id = :r"),
                {"r": stream.run_id},
            )
        }
    for cell in cells:
        currency = cell["display"].split(" ")[0]
        assert evidence[cell["ref"]["evidence_id"]]["currency"] == currency


def test_fiscal_sales_cover_interior_months(client: TestClient, sales_db: DbHarness) -> None:
    question = "Show fulfilled net sales for FY2025, October 2024 through September 2025"
    stream = _chat(client, sales_db, question)
    assert stream.done["outcome"] == "published", stream.raw
    amount = _money(_fulfilled(sales_db, "2024-10-01", "2025-09-30"))
    assert amount in " ".join(_sentences(stream)), stream.raw
    token = login(client, sales_db, READER)
    citations = stream.of("citation")
    assert citations
    for citation in citations:
        evidence = client.get(
            f"/api/v1/evidence/{citation.data['evidence_id']}", headers=auth(token)
        )
        assert evidence.status_code == 200
        sql = evidence.json()["executed_sql"]
        assert "2024-10-01" in sql and "2025-09-30" in sql
    for unsupported in (
        "Show fulfilled net sales for FY2025",
        "Show fulfilled net sales for FY2026, October 2025 through September 2026",
        "Show fulfilled net sales for FY2025, October 2024 through September 2025 in EMEA",
    ):
        refused = _chat(client, sales_db, unsupported)
        assert refused.done["outcome"] == "abstained", refused.raw
