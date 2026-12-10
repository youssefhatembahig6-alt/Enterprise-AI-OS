"""Review Dec 10 2026 (F6): the evidence digest does not depend on the database session's
timezone. Evidence written from a UTC timestamp verifies when read back as +02:00."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone
from uuid import uuid4

from app.reporting import store
from app.reporting.executor import QueryResult, result_sha256


def test_evidence_written_in_utc_verifies_when_read_in_cairo_time() -> None:
    executed = datetime(2026, 12, 10, 3, 42, 56, 806475, tzinfo=UTC)
    ids = {"evidence_id": uuid4(), "tenant_id": uuid4(), "run_id": uuid4()}
    result = QueryResult(
        executed_sql="SELECT 1",
        parameters={"row_limit": 201},
        columns=[{"name": "n", "type": "integer"}],
        rows=[[1]],
        executed_at=executed,
    )
    written = result_sha256(
        store.evidence_payload(**ids, result=result, dataset_fingerprint="fp", policy_epoch=3)
    )
    cairo = executed.astimezone(timezone(timedelta(hours=2)))
    assert cairo.isoformat().endswith("+02:00")  # what a Cairo session returns
    row = store.EvidenceRow(
        id=ids["evidence_id"],
        tenant_id=ids["tenant_id"],
        run_id=ids["run_id"],
        owner_user_id=uuid4(),
        resource_id=uuid4(),
        report_key="sales.fulfilled",
        executed_sql="SELECT 1",
        parameters={"row_limit": 201},
        columns=[{"name": "n", "type": "integer"}],
        rows=[[1]],
        row_count=1,
        semantics={},
        dataset_fingerprint="fp",
        policy_epoch=3,
        executed_at=cairo,
        result_sha256=written,
    )
    assert row.recomputed_sha256() == written
    assert store.evidence_time(cairo) == "2026-12-10T03:42:56.806475+00:00"
