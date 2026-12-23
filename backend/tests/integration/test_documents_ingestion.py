"""Ingestion safety on real PostgreSQL and Qdrant: permissions before scheduling,
useful failure statuses, crash/retry without duplicates or partial publication,
reindex, versions, deletion tombstones and distinct identities."""

from __future__ import annotations

import base64
import hashlib
import os
import signal
import subprocess
import sys
import threading
import time
import uuid
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.db.engine import tenant_transaction
from app.documents import store
from app.documents.ingest import IngestionRunner, collection_name
from app.documents.parsers import ParseFailed
from app.documents.qdrant import QdrantClient, QdrantError
from app.documents.storage import StorageError
from app.main import create_app
from app.reporting.model_client import FakeModelClient, GatewayUnavailable
from app.tasks import documents as document_tasks
from app.tasks.worker import celery_app
from tests.integration.conftest import (
    JWT_SECRET,
    DbHarness,
    disposable_database,
    document_settings,
    login,
    owner_exec,
)
from tests.integration.document_support import (
    FIXTURES,
    EmbeddingGateway,
    auth,
    corpus_doc,
    upload,
    upload_body,
    wait_status,
)
from tests.integration.report_support import ask, replay

QUESTION = "How many invoices were overdue at the reference date?"


class Crash(Exception):
    """Simulated worker crash at an ingestion stage."""


@pytest.fixture(scope="module")
def ingest_db() -> Iterator[DbHarness]:
    with disposable_database(seed=True) as db:
        yield db


@pytest.fixture(scope="module")
def module_client(
    ingest_db: DbHarness,
    stub_http_url: str,
    qdrant_url: str,
    tmp_path_factory: pytest.TempPathFactory,
) -> Iterator[TestClient]:
    """One app and one Qdrant collection for the module (tests use distinct uploads)."""

    settings = document_settings(
        ingest_db,
        stub_http_url,
        qdrant_url,
        str(tmp_path_factory.mktemp("ingest")),
        "ti" + uuid.uuid4().hex[:8],
    )
    with TestClient(create_app(settings)) as client:
        yield client
        client.app.state.documents._qdrant.delete_collection(  # type: ignore[attr-defined]
            client.app.state.report_runner.documents_workflow.collection()  # type: ignore[attr-defined]
        )


@pytest.fixture
def app_client(module_client: TestClient, ingest_db: DbHarness) -> Iterator[TestClient]:
    yield module_client
    runner(module_client).fault = None
    # Tombstone this test's documents so later tests start from an empty corpus.
    owner_exec(ingest_db, "UPDATE resources SET status = 'deleted' WHERE kind = 'document'")
    owner_exec(ingest_db, "UPDATE documents SET deleted_at = now() WHERE deleted_at IS NULL")
    owner_exec(ingest_db, "UPDATE ingestion_jobs SET status = 'done' WHERE status <> 'done'")


def runner(client: TestClient) -> Any:
    return client.app.state.ingestion_runner  # type: ignore[attr-defined]


def qdrant_count(client: TestClient, document_id: str, generation: int | None = None) -> int:
    must: list[dict[str, Any]] = [{"key": "document_id", "match": {"value": document_id}}]
    if generation is not None:
        must.append({"key": "generation", "match": {"value": generation}})
    wf = client.app.state.report_runner.documents_workflow  # type: ignore[attr-defined]
    return int(wf.qdrant.count(wf.collection(), {"must": must}))


def job_for(db: DbHarness, document_id: str) -> tuple[uuid.UUID, uuid.UUID]:
    row = owner_exec(
        db,
        "SELECT id, tenant_id FROM ingestion_jobs WHERE document_id = :d"
        " ORDER BY created_at DESC LIMIT 1",
        {"d": document_id},
    ).one()
    return row.id, row.tenant_id


def expire_lease(db: DbHarness, job_id: uuid.UUID) -> None:
    owner_exec(
        db,
        "UPDATE ingestion_jobs SET claimed_until = now() - interval '1 second' WHERE id = :j",
        {"j": job_id},
    )


CRASHED = threading.Event()


def crash_at(client: TestClient, stage: str, times: int = 1) -> list[str]:
    """Make the next ``times`` passes through ``stage`` raise; ``CRASHED`` is set just
    before the simulated crash so tests wait on the event, not on sleeps."""

    seen: list[str] = []
    CRASHED.clear()

    def fault(name: str) -> None:
        seen.append(name)
        if name == stage and seen.count(stage) <= times:
            CRASHED.set()
            raise Crash(stage)

    runner(client).fault = fault
    return seen


def wait_crashed(db: DbHarness, job_id: uuid.UUID) -> None:
    assert CRASHED.wait(10), "the simulated crash did not happen"
    time.sleep(0.05)  # let the worker thread unwind
    assert (
        owner_exec(
            db, "SELECT status FROM ingestion_jobs WHERE id = :j", {"j": job_id}
        ).scalar_one()
        == "claimed"
    )


def generations(db: DbHarness, document_id: str) -> list[tuple[int, str, int]]:
    rows = owner_exec(
        db,
        "SELECT generation, status, chunk_count FROM document_generations"
        " WHERE document_id = :d ORDER BY generation",
        {"d": document_id},
    ).all()
    return [(r.generation, r.status, r.chunk_count) for r in rows]


def finance(db: DbHarness, client: TestClient) -> str:
    return upload(client, db, corpus_doc("finance-q1-commentary"))


# -- permissions before scheduling, authorization of uploads ----------------------------------


def test_permissions_are_committed_before_the_job_is_dispatched(
    app_client: TestClient, ingest_db: DbHarness
) -> None:
    service = app_client.app.state.documents  # type: ignore[attr-defined]
    original = service._dispatch
    observed: list[Any] = []

    def spy(job_id: uuid.UUID, tenant_id: uuid.UUID) -> None:
        row = owner_exec(
            ingest_db,
            "SELECT r.permission_state, (SELECT count(*) FROM resource_grants g WHERE g.resource_id = r.id)"
            " AS grants, j.status FROM ingestion_jobs j JOIN resources r ON r.id = j.document_id"
            " WHERE j.id = :j",
            {"j": job_id},
        ).one()
        observed.append(row)
        original(job_id, tenant_id)

    service._dispatch = spy
    try:
        document_id = finance(ingest_db, app_client)
    finally:
        service._dispatch = original
    assert len(observed) == 1
    assert observed[0].permission_state == "verified" and observed[0].grants == 2
    assert observed[0].status == "pending"
    wait_status(ingest_db, document_id, {"ready"})


@pytest.mark.parametrize(
    ("ref", "department", "status"),
    [
        ("niletech/finance-admin", "finance", 202),
        ("niletech/finance-admin", "hr", 403),
        ("niletech/finance-reader", "finance", 403),
        ("isolation-test/finance-admin", "finance", 202),
    ],
)
def test_upload_requires_admin_for_the_department(
    app_client: TestClient, ingest_db: DbHarness, ref: str, department: str, status: int
) -> None:
    body = upload_body(ingest_db, corpus_doc("it-security-handbook"))
    body["department"] = department
    response = app_client.post(
        "/api/v1/documents", json=body, headers=auth(login(app_client, ingest_db, ref))
    )
    assert response.status_code == status, response.text


# -- useful statuses for malformed and unsupported files -------------------------------------


@pytest.mark.parametrize(
    ("filename", "data", "status", "code"),
    [
        ("broken.pdf", b"%PDF-1.7\nthis is not a real pdf body", "failed", "malformed_file"),
        ("broken.xlsx", b"PK\x03\x04 not a workbook", "failed", "malformed_file"),
        ("empty.md", b"\n\n", "failed", "empty_document"),
        (
            "scanned-delivery-note.pdf",
            (FIXTURES / "files" / "scanned-delivery-note.pdf").read_bytes(),
            "needs_ocr",
            "needs_ocr",
        ),
    ],
)
def test_bad_files_end_with_a_useful_status(
    app_client: TestClient, ingest_db: DbHarness, filename: str, data: bytes, status: str, code: str
) -> None:
    admin = login(app_client, ingest_db, "niletech/access-admin")
    body = {
        "filename": filename,
        "content_base64": base64.b64encode(data).decode(),
        "department": "it",
        "permissions": {"classification": "internal", "grants": [{"group": "all-staff"}]},
    }
    response = app_client.post("/api/v1/documents", json=body, headers=auth(admin))
    assert response.status_code == 202
    document_id = response.json()["document_id"]
    assert wait_status(ingest_db, document_id, {status}) == status
    detail = app_client.get(f"/api/v1/documents/{document_id}", headers=auth(admin)).json()
    assert detail["status"] == status and detail["error"]["code"] == code
    assert detail["error"]["message"] and detail["searchable"] is False
    assert qdrant_count(app_client, document_id) == 0


# -- B2: the document list never shows an ingestion commit half applied ---------------------


def listed(client: TestClient, token: str, document_id: str) -> dict[str, Any] | None:
    response = client.get("/api/v1/documents", headers=auth(token))
    assert response.status_code == 200, response.text
    return next((d for d in response.json() if d["document_id"] == document_id), None)


@pytest.mark.parametrize("endpoint", ["list", "detail"])
def test_activation_committing_mid_request_is_never_reported_ready_but_unsearchable(
    app_client: TestClient,
    ingest_db: DbHarness,
    monkeypatch: pytest.MonkeyPatch,
    endpoint: str,
) -> None:
    """B2 (docs/evidence/m7-functional/README.md). A listing reads the document rows
    (``active_generation``) and then, in a later statement, the versions (``status``). The
    activation transaction sets both. Under READ COMMITTED a commit between the two reads
    produced ``ready`` + ``searchable: false``, a terminal state for the UI's poller, so a
    correctly indexed upload kept the label "Not searchable" until the next sign-in.

    The interleaving is forced deterministically: the job is held just before activation,
    then committed from inside the request, between the two reads."""

    from app.documents import store

    crash_at(app_client, "before_activate")
    document_id = finance(ingest_db, app_client)
    job_id, tenant_id = job_for(ingest_db, document_id)
    wait_crashed(ingest_db, job_id)
    expire_lease(ingest_db, job_id)
    runner(app_client).fault = None

    real_summaries = store.version_summaries
    committed: list[str] = []

    def commit_activation_first(conn: Any, doc_ids: list[uuid.UUID]) -> Any:
        if uuid.UUID(document_id) in doc_ids and not committed:
            committed.append(runner(app_client).run_job(job_id, tenant_id))
        return real_summaries(conn, doc_ids)

    monkeypatch.setattr(store, "version_summaries", commit_activation_first)
    admin = login(app_client, ingest_db, "niletech/access-admin")
    if endpoint == "list":
        first = listed(app_client, admin, document_id)
    else:
        first = app_client.get(f"/api/v1/documents/{document_id}", headers=auth(admin)).json()
    assert committed == ["ready"], "the activation did not commit inside the request"
    assert first is not None
    # One snapshot: the state from before the commit, still in progress, so the UI keeps
    # polling. Never the mixed ("ready", False).
    assert (first["status"], first["searchable"]) == ("indexing", False)

    monkeypatch.setattr(store, "version_summaries", real_summaries)
    after = listed(app_client, admin, document_id)
    assert after is not None
    assert (after["status"], after["searchable"], after["permission_state"]) == (
        "ready",
        True,
        "verified",
    )


def test_unsearchable_states_are_still_reported(
    app_client: TestClient, ingest_db: DbHarness
) -> None:
    """The B2 fix keeps the genuine reasons a document is not searchable: sharing not
    set, failed ingestion, and a reader whose access was revoked."""

    admin = login(app_client, ingest_db, "niletech/access-admin")
    reader = login(app_client, ingest_db, "niletech/finance-reader")

    unshared = upload(app_client, ingest_db, corpus_doc("finance-q1-commentary"), permissions=False)
    failed_body = {
        "filename": "empty.md",
        "content_base64": base64.b64encode(b"\n\n").decode(),
        "department": "it",
        "permissions": {"classification": "internal", "grants": [{"group": "all-staff"}]},
    }
    response = app_client.post("/api/v1/documents", json=failed_body, headers=auth(admin))
    assert response.status_code == 202
    failed = response.json()["document_id"]
    shared = finance(ingest_db, app_client)
    wait_status(ingest_db, unshared, {"ready"})
    wait_status(ingest_db, failed, {"failed"})
    wait_status(ingest_db, shared, {"ready"})

    no_sharing = listed(app_client, admin, unshared)
    assert no_sharing is not None
    assert (no_sharing["status"], no_sharing["permission_state"], no_sharing["searchable"]) == (
        "ready",
        "unknown",
        False,
    )
    broken = listed(app_client, admin, failed)
    assert broken is not None
    assert (broken["status"], broken["searchable"], broken["error"]["code"]) == (
        "failed",
        False,
        "empty_document",
    )

    assert listed(app_client, reader, unshared) is None
    granted = listed(app_client, reader, shared)
    assert granted is not None and granted["searchable"] is True
    owner_exec(ingest_db, "DELETE FROM resource_grants WHERE resource_id = :d", {"d": shared})
    assert listed(app_client, reader, shared) is None
    assert app_client.get(f"/api/v1/documents/{shared}", headers=auth(reader)).status_code == 404


def test_unsupported_type_is_rejected_at_upload(
    app_client: TestClient, ingest_db: DbHarness
) -> None:
    admin = login(app_client, ingest_db, "niletech/access-admin")
    body = {
        "filename": "notes.docx",
        "content_base64": base64.b64encode(b"PK\x03\x04").decode(),
        "department": "it",
    }
    response = app_client.post("/api/v1/documents", json=body, headers=auth(admin))
    assert response.status_code == 422 and response.json()["error"]["code"] == "unsupported_type"


# -- crash, retry and partial publication ----------------------------------------------------


@pytest.mark.parametrize("stage", ["after_chunks", "after_upsert", "before_activate"])
def test_crash_then_retry_publishes_once_without_duplicates(
    app_client: TestClient, ingest_db: DbHarness, stage: str
) -> None:
    crash_at(app_client, stage)
    document_id = finance(ingest_db, app_client)
    job_id, tenant_id = job_for(ingest_db, document_id)
    # The crashed job stays claimed; nothing is active, so nothing is searchable.
    wait_crashed(ingest_db, job_id)
    assert [g[1] for g in generations(ingest_db, document_id)] == ["staging"]
    reader = login(app_client, ingest_db, "niletech/finance-reader")
    assert ask(app_client, reader, QUESTION, mode="documents").done["outcome"] == "abstained"
    # A duplicate delivery while the lease is held is a no-op.
    assert runner(app_client).run_job(job_id, tenant_id) == "not_claimed"
    expire_lease(ingest_db, job_id)
    assert runner(app_client).run_job(job_id, tenant_id) == "ready"
    # The retry used its own generation; the crashed attempt's is closed and empty.
    gens = generations(ingest_db, document_id)
    assert [(g[0], g[1]) for g in gens] == [(1, "failed"), (2, "active")]
    chunks = gens[1][2]
    in_db = owner_exec(
        ingest_db,
        "SELECT count(*), count(DISTINCT point_id) FROM document_chunks WHERE document_id = :d",
        {"d": document_id},
    ).one()
    assert tuple(in_db) == (chunks, chunks)
    assert qdrant_count(app_client, document_id) == chunks
    assert ask(app_client, reader, QUESTION, mode="documents").done["outcome"] == "published"
    runner(app_client).fault = None


def test_transient_embedding_failure_is_retried(
    app_client: TestClient, ingest_db: DbHarness
) -> None:
    ingestion = runner(app_client)
    real = ingestion._model
    ingestion._model = FakeModelClient(embed_error=GatewayUnavailable("gateway down"))
    try:
        document_id = finance(ingest_db, app_client)
        job_id, tenant_id = job_for(ingest_db, document_id)
        for _ in range(100):
            if owner_exec(
                ingest_db, "SELECT attempts FROM ingestion_jobs WHERE id = :j", {"j": job_id}
            ).scalar_one():
                break
            time.sleep(0.02)
        time.sleep(0.2)
        assert wait_status(ingest_db, document_id, {"queued"}) == "queued"
        reason = owner_exec(
            ingest_db,
            "SELECT error_code FROM document_versions WHERE document_id = :d",
            {"d": document_id},
        ).scalar_one()
        assert reason == "embedding_unavailable"
        assert (
            owner_exec(
                ingest_db, "SELECT status FROM ingestion_jobs WHERE id = :j", {"j": job_id}
            ).scalar_one()
            == "pending"
        )
    finally:
        ingestion._model = real
    expire_lease(ingest_db, job_id)
    assert ingestion.run_job(job_id, tenant_id) == "ready"
    assert [g[1] for g in generations(ingest_db, document_id)] == ["failed", "active"]
    assert (
        owner_exec(
            ingest_db,
            "SELECT error_code FROM document_versions WHERE document_id = :d",
            {"d": document_id},
        ).scalar_one()
        is None
    )


@pytest.mark.parametrize(
    ("wrong", "wrong_from", "damage", "error"),
    [
        ({"revision": "0" * 40}, 0, {}, "GatewayRevisionMismatch"),
        ({"model": "other/embedder"}, 0, {}, "GatewayRevisionMismatch"),
        ({"revision": None}, 0, {}, "GatewayRevisionMismatch"),  # an older gateway
        ({"revision": "0" * 40}, 1, {}, "GatewayRevisionMismatch"),  # only a later batch
        # The right identity with a malformed vector, only in a later batch.
        ({}, 1, {"embedding": [0.5] * 256}, "GatewayProtocolError"),
        ({}, 1, {"embedding": "1" * 1024}, "GatewayProtocolError"),
        ({}, 1, {"embedding": [True] * 1024}, "GatewayProtocolError"),
        ({}, 1, {"embedding": [float("nan")] * 1024}, "GatewayProtocolError"),
        ({}, 1, {"sparse": {"indices": "12", "values": [1.0, 1.0]}}, "GatewayProtocolError"),
        ({}, 1, {"sparse": {"indices": [1], "values": ["1.0"]}}, "GatewayProtocolError"),
    ],
)
def test_incompatible_vectors_are_never_written(
    app_client: TestClient,
    ingest_db: DbHarness,
    monkeypatch: pytest.MonkeyPatch,
    wrong: dict[str, Any],
    wrong_from: int,
    damage: dict[str, Any],
    error: str,
) -> None:
    """Remediation PR 8. The real gateway client ingests a document, then the gateway serves
    another embedder with the same vector size, or malformed vectors, during a reindex. Qdrant gets no write, the
    active generation keeps its points, and the job is retried with a telling reason."""

    monkeypatch.setattr("app.reporting.model_client.EMBED_BATCH", 2)
    base = runner(app_client)
    settings = base._settings.model_copy(
        update={"qdrant_collection_prefix": "tid" + uuid.uuid4().hex[:8]}
    )
    gateway = EmbeddingGateway(settings)
    writes: list[str] = []

    def record(method: str, path: str, _: dict[str, Any] | None) -> None:
        if method in ("PUT", "DELETE") or "/points/delete" in path:
            writes.append(f"{method} {path}")

    qdrant = QdrantClient(settings.qdrant_url, on_request=record)
    ingestion = IngestionRunner(base._engine, settings, base._objects, qdrant, gateway.client)
    collection = collection_name(settings, gateway.client)
    assert collection.endswith("__baai_bge_m3_5617a9f61b02_1024")

    with undispatched(app_client):
        document_id = finance(ingest_db, app_client)
    everything = {"must": [{"key": "document_id", "match": {"value": document_id}}]}
    try:
        assert ingestion.run_job(*job_for(ingest_db, document_id)) == "ready"
        assert gateway.batches > 1, "the document must need more than one batch"
        points = qdrant.count(collection, everything)
        assert points == generations(ingest_db, document_id)[0][2] > 0

        job_id, tenant_id = queue_reindex(app_client, ingest_db, document_id)
        writes.clear()
        gateway.batches, gateway.wrong, gateway.wrong_from = 0, wrong, wrong_from
        gateway.damage = damage
        assert ingestion.run_job(job_id, tenant_id) == "retry"
        assert gateway.batches == wrong_from + 1
        assert writes == []
        assert qdrant.count(collection, everything) == points
        assert [g[:2] for g in generations(ingest_db, document_id)] == [
            (1, "active"),
            (2, "staging"),
        ]
        row = owner_exec(
            ingest_db,
            "SELECT v.error_code, (SELECT e.details->>'error' FROM audit_events e"
            " WHERE e.resource_id = v.document_id AND e.reason = 'retry_scheduled'"
            " ORDER BY e.occurred_at DESC LIMIT 1) AS error"
            " FROM document_versions v WHERE v.document_id = :d",
            {"d": document_id},
        ).one()
        assert tuple(row) == ("embedding_unavailable", error)

        gateway.wrong, gateway.damage = {}, {}  # the pinned embedder is back
        assert ingestion.run_job(job_id, tenant_id) == "ready"
        assert [g[1] for g in generations(ingest_db, document_id)] == [
            "retired",
            "failed",
            "active",
        ]
        assert qdrant.count(collection, everything) == points
    finally:
        qdrant.delete_collection(collection)
        qdrant.close()


def test_reindex_keeps_the_old_generation_searchable_until_the_new_one_is_complete(
    app_client: TestClient, ingest_db: DbHarness
) -> None:
    document_id = finance(ingest_db, app_client)
    wait_status(ingest_db, document_id, {"ready"})
    first_points = qdrant_count(app_client, document_id, 1)
    admin = login(app_client, ingest_db, "niletech/access-admin")
    reader = login(app_client, ingest_db, "niletech/finance-reader")
    crash_at(app_client, "before_activate")
    assert (
        app_client.post(f"/api/v1/documents/{document_id}/reindex", headers=auth(admin)).status_code
        == 202
    )
    wait_crashed(ingest_db, job_for(ingest_db, document_id)[0])
    assert qdrant_count(app_client, document_id, 2) == first_points
    assert [g[1] for g in generations(ingest_db, document_id)] == ["active", "staging"]
    stream = ask(app_client, reader, QUESTION, mode="documents")
    assert stream.done["outcome"] == "published"
    cited_generation = owner_exec(
        ingest_db, "SELECT generation FROM answer_sources WHERE run_id = :r", {"r": stream.run_id}
    ).scalar_one()
    assert cited_generation == 1  # never the staging generation
    job_id, tenant_id = job_for(ingest_db, document_id)
    expire_lease(ingest_db, job_id)
    runner(app_client).fault = None
    assert runner(app_client).run_job(job_id, tenant_id) == "ready"
    assert [g[1] for g in generations(ingest_db, document_id)] == ["retired", "failed", "active"]
    assert qdrant_count(app_client, document_id, 1) == 0  # retired points cleaned up
    assert qdrant_count(app_client, document_id, 2) == 0  # and the crashed attempt's
    assert qdrant_count(app_client, document_id, 3) == first_points


def test_new_version_activates_and_old_citations_open_the_cited_version(
    app_client: TestClient, ingest_db: DbHarness
) -> None:
    document_id = finance(ingest_db, app_client)
    wait_status(ingest_db, document_id, {"ready"})
    reader = login(app_client, ingest_db, "niletech/finance-reader")
    old = ask(app_client, reader, QUESTION, mode="documents")
    old_cid = old.of("citation")[0].data["citation_id"]
    original = (FIXTURES / "files" / "finance-q1-commentary.md").read_text()
    revised = original.replace("370 open invoices", "412 open invoices")
    admin = login(app_client, ingest_db, "niletech/access-admin")
    response = app_client.post(
        f"/api/v1/documents/{document_id}/versions",
        json={
            "filename": "finance-q1-commentary.md",
            "content_base64": base64.b64encode(revised.encode()).decode(),
        },
        headers=auth(admin),
    )
    assert response.status_code == 202 and response.json()["version"] == 2
    wait_status(ingest_db, document_id, {"ready"})
    new = ask(app_client, reader, QUESTION, mode="documents")
    assert "412 open invoices" in new.of("citation")[0].data["quote"]
    reopened = app_client.get(
        f"/api/v1/runs/{old.run_id}/citations/{old_cid}", headers=auth(reader)
    ).json()
    assert reopened["version"] == 1 and reopened["current_version"] == 2
    assert reopened["is_current_version"] is False
    assert "370 open invoices" in reopened["quote"] and reopened["integrity"] == "verified"


def jobs_of(db: DbHarness, document_id: str) -> int:
    return int(
        owner_exec(
            db, "SELECT count(*) FROM ingestion_jobs WHERE document_id = :d", {"d": document_id}
        ).scalar_one()
    )


def test_conditional_reindex_sends_only_the_verified_current_bytes(
    app_client: TestClient, ingest_db: DbHarness
) -> None:
    """M8: the connect script reindexes a fixture only if its current version still holds
    the fixture's exact bytes; the backend re-checks that under the row lock."""

    document_id = finance(ingest_db, app_client)
    wait_status(ingest_db, document_id, {"ready"})
    admin = login(app_client, ingest_db, "niletech/access-admin")
    original = (FIXTURES / "files" / "finance-q1-commentary.md").read_bytes()
    fixture_sha = hashlib.sha256(original).hexdigest()
    described = app_client.get(f"/api/v1/documents/{document_id}", headers=auth(admin)).json()
    assert [(v["version"], v["byte_sha256"]) for v in described["versions"]] == [(1, fixture_sha)]
    expect_v1 = {"expected_version": 1, "expected_byte_sha256": fixture_sha}
    url = f"/api/v1/documents/{document_id}/reindex"
    before = jobs_of(ingest_db, document_id)
    assert app_client.post(url, json=expect_v1, headers=auth(admin)).status_code == 202
    assert jobs_of(ingest_db, document_id) == before + 1
    wait_status(ingest_db, document_id, {"ready"})
    # The fixture is replaced by a new version with different content.
    revised = original.replace(b"370 open invoices", b"412 open invoices")
    response = app_client.post(
        f"/api/v1/documents/{document_id}/versions",
        json={
            "filename": "finance-q1-commentary.md",
            "content_base64": base64.b64encode(revised).decode(),
        },
        headers=auth(admin),
    )
    assert response.status_code == 202
    wait_status(ingest_db, document_id, {"ready"})
    queued = jobs_of(ingest_db, document_id)
    for stale in (
        expect_v1,  # the old version is no longer current
        {"expected_version": 2, "expected_byte_sha256": fixture_sha},  # content differs
        {"expected_byte_sha256": fixture_sha},
    ):
        refused = app_client.post(url, json=stale, headers=auth(admin))
        assert refused.status_code == 409, refused.text
        assert refused.json()["error"]["code"] == "document_changed"
    assert jobs_of(ingest_db, document_id) == queued  # nothing was queued for embedding
    # Unconditional reindex keeps working as before.
    assert app_client.post(url, headers=auth(admin)).status_code == 202


def test_job_outcome_stays_pending_while_a_delayed_worker_leaves_the_old_index_active(
    app_client: TestClient, ingest_db: DbHarness
) -> None:
    """M8 regression: reindex must wait for ITS job. While the job is stalled before
    activation, the current version reports ``indexing`` (the runner sets it before
    building the new generation and sets ``ready`` only in the activation transaction)
    but the document is still searchable through the OLD active generation; the job
    outcome is pending. It turns active in the current embedding space only after that
    exact job activates the new generation."""

    document_id = finance(ingest_db, app_client)
    wait_status(ingest_db, document_id, {"ready"})
    admin = login(app_client, ingest_db, "niletech/access-admin")
    crash_at(app_client, "before_activate")
    queued = app_client.post(f"/api/v1/documents/{document_id}/reindex", headers=auth(admin))
    assert queued.status_code == 202
    job_id = queued.json()["job_id"]
    wait_crashed(ingest_db, uuid.UUID(job_id))
    described = app_client.get(f"/api/v1/documents/{document_id}", headers=auth(admin)).json()
    # Status describes the current version's ingestion; searchability the active generation.
    assert (described["status"], described["searchable"]) == ("indexing", True)  # old index serves
    job_url = f"/api/v1/documents/{document_id}/jobs/{job_id}"
    stalled = app_client.get(job_url, headers=auth(admin)).json()
    assert stalled["outcome"] == "pending"
    assert stalled["in_current_space"] is False
    assert stalled["active_generation"] == 1 and stalled["generation"] == 2
    assert stalled["active_in_current_space"] is True  # the OLD generation is what serves
    # The worker recovers and activates the new generation.
    db_job, tenant_id = job_for(ingest_db, document_id)
    assert str(db_job) == job_id
    expire_lease(ingest_db, db_job)
    runner(app_client).fault = None
    assert runner(app_client).run_job(db_job, tenant_id) == "ready"
    done = app_client.get(job_url, headers=auth(admin)).json()
    assert (done["status"], done["outcome"], done["in_current_space"]) == ("done", "active", True)
    assert done["active_generation"] == 3 and done["chunk_count"] > 0
    after = app_client.get(f"/api/v1/documents/{document_id}", headers=auth(admin)).json()
    assert (after["status"], after["searchable"]) == ("ready", True)
    # Only administrators of the document can read job outcomes.
    reader = login(app_client, ingest_db, "niletech/finance-reader")
    assert app_client.get(job_url, headers=auth(reader)).status_code in (403, 404)


# -- concurrent version uploads: one object per attempt ----------------------------------------

VERSION_FILE = "finance-q1-commentary.md"


class GatedStore:
    """The app's object store, with chosen payloads held just after their bytes are written
    (``written``) until the test sets ``release``. ``fail`` payloads then raise, like a PUT
    that reached the store but timed out for the client. No sleeps: every step is an event."""

    def __init__(self, inner: Any, *payloads: bytes) -> None:
        self.inner = inner
        self.written = {p: threading.Event() for p in payloads}
        self.release = {p: threading.Event() for p in payloads}
        self.keys: dict[bytes, str] = {}
        self.fail: set[bytes] = set()

    def put(self, key: str, data: bytes) -> None:
        self.inner.put(key, data)
        self.keys[data] = key
        if data in self.written:
            self.written[data].set()
            assert self.release[data].wait(20), "the test never released this upload"
        if data in self.fail:
            raise StorageError("injected: the write was not acknowledged")

    def get(self, key: str) -> bytes:
        return bytes(self.inner.get(key))

    def delete(self, key: str) -> None:
        self.inner.delete(key)

    def exists(self, key: str) -> bool:
        try:
            self.inner.get(key)
        except StorageError:
            return False
        return True


def revision(label: str) -> bytes:
    original = (FIXTURES / "files" / VERSION_FILE).read_bytes()
    return original + f"\n\nRevision {label}.\n".encode()


def post_version(client: TestClient, token: str, document_id: str, data: bytes) -> Any:
    return client.post(
        f"/api/v1/documents/{document_id}/versions",
        json={"filename": VERSION_FILE, "content_base64": base64.b64encode(data).decode()},
        headers=auth(token),
    )


def stored_versions(db: DbHarness, document_id: str) -> dict[int, Any]:
    rows = owner_exec(
        db,
        "SELECT version, storage_key, byte_sha256, byte_size FROM document_versions"
        " WHERE document_id = :d ORDER BY version",
        {"d": document_id},
    ).all()
    return {r.version: r for r in rows}


def assert_stored(objects: Any, row: Any, payload: bytes) -> None:
    stored = objects.get(row.storage_key)
    assert row.byte_sha256 == hashlib.sha256(payload).hexdigest()
    assert hashlib.sha256(stored).hexdigest() == row.byte_sha256, (
        f"version {row.version} reads another upload's bytes"
    )
    assert stored == payload and row.byte_size == len(payload)


@contextmanager
def overlapped(
    client: TestClient, token: str, document_id: str, first: bytes, second: bytes
) -> Iterator[tuple[GatedStore, dict[bytes, Any]]]:
    """Two requests for one document, stopped when ``first`` and then ``second`` are in the
    object store and neither has allocated its version."""

    service = client.app.state.documents  # type: ignore[attr-defined]
    real = service._objects
    gate = GatedStore(real, first, second)
    service._objects = gate
    try:
        with ThreadPoolExecutor(2) as pool:
            try:
                calls = {}
                for payload in (first, second):
                    calls[payload] = pool.submit(post_version, client, token, document_id, payload)
                    assert gate.written[payload].wait(20), "the upload never reached the store"
                yield gate, calls
            finally:  # never leave a request thread blocked if an assertion failed
                for event in gate.release.values():
                    event.set()
    finally:
        service._objects = real


@pytest.mark.parametrize("commits_first", ["first_writer", "second_writer"])
def test_overlapping_version_uploads_keep_their_own_bytes(
    app_client: TestClient, ingest_db: DbHarness, commits_first: str
) -> None:
    """Both requests store their bytes while version 1 is current, then commit in a forced
    order. With a key derived from the unlocked ``current_version + 1`` both wrote to
    ``.../2/<filename>``: versions 2 and 3 shared one object holding the second writer's
    bytes, so the first writer's version no longer matched its recorded SHA-256."""

    document_id = finance(ingest_db, app_client)
    wait_status(ingest_db, document_id, {"ready"})
    admin = login(app_client, ingest_db, "niletech/access-admin")
    a, b = revision("A"), revision("B")
    order = [a, b] if commits_first == "first_writer" else [b, a]
    with overlapped(app_client, admin, document_id, a, b) as (gate, calls):
        assert set(stored_versions(ingest_db, document_id)) == {1}  # nothing allocated yet
        for expected, payload in enumerate(order, start=2):
            gate.release[payload].set()
            response = calls[payload].result(20)
            assert response.status_code == 202, response.text
            assert response.json()["version"] == expected
    rows = stored_versions(ingest_db, document_id)
    assert set(rows) == {1, 2, 3}
    for version, payload in enumerate(order, start=2):
        assert_stored(gate.inner, rows[version], payload)
    assert len({r.storage_key for r in rows.values()}) == 3
    # The first version keeps the original version-numbered key format and stays readable.
    assert rows[1].storage_key.endswith(f"/{document_id}/1/{VERSION_FILE}")
    assert_stored(gate.inner, rows[1], (FIXTURES / "files" / VERSION_FILE).read_bytes())
    # One job per version, and the current version is indexed from its own bytes.
    assert jobs_of(ingest_db, document_id) == 3
    assert wait_status(ingest_db, document_id, {"ready", "failed"}) == "ready"
    assert f"Revision {'B' if order[1] == b else 'A'}." in (
        version_row(ingest_db, document_id).canonical_text
    )


@pytest.mark.parametrize("failure", ["storage_write", "transaction"])
def test_a_failed_version_upload_leaves_the_committed_version_intact(
    app_client: TestClient, ingest_db: DbHarness, monkeypatch: pytest.MonkeyPatch, failure: str
) -> None:
    """The failing upload writes after the good one, which then commits as version 2; only
    then does the failure fire (an unacknowledged write, or an error after the version row
    was inserted). Its cleanup removes its own object and nothing else."""

    from app.documents import ingest

    document_id = finance(ingest_db, app_client)
    wait_status(ingest_db, document_id, {"ready"})
    admin = login(app_client, ingest_db, "niletech/access-admin")
    good, bad = revision("good"), revision("bad")
    with overlapped(app_client, admin, document_id, good, bad) as (gate, calls):
        gate.release[good].set()
        assert calls[good].result(20).json()["version"] == 2
        if failure == "storage_write":
            gate.fail.add(bad)
            expected: type[Exception] = StorageError
        else:  # the version row and job are already inserted when the audit write fails
            expected = Crash

            def failing_audit(conn: Any, **_: Any) -> None:
                assert (
                    conn.execute(
                        text("SELECT current_version FROM documents WHERE id = :d"),
                        {"d": document_id},
                    ).scalar_one()
                    == 3
                )
                raise Crash("audit")

            monkeypatch.setattr(ingest, "record_audit_event", failing_audit)
        gate.release[bad].set()
        with pytest.raises(expected):
            calls[bad].result(20)
        monkeypatch.undo()
    rows = stored_versions(ingest_db, document_id)
    assert set(rows) == {1, 2} and jobs_of(ingest_db, document_id) == 2
    assert_stored(gate.inner, rows[2], good)
    assert not gate.exists(gate.keys[bad]), "the failed attempt left its object behind"
    # Retrying the failed upload is an ordinary new version.
    retried = post_version(app_client, admin, document_id, bad)
    assert retried.status_code == 202 and retried.json()["version"] == 3
    rows = stored_versions(ingest_db, document_id)
    assert_stored(gate.inner, rows[2], good)
    assert_stored(gate.inner, rows[3], bad)


@pytest.mark.parametrize("outcome_check", ["answers", "unavailable"])
def test_cleanup_keeps_the_object_when_the_commit_succeeded_but_was_not_acknowledged(
    app_client: TestClient,
    ingest_db: DbHarness,
    monkeypatch: pytest.MonkeyPatch,
    outcome_check: str,
) -> None:
    """The connection can drop after PostgreSQL committed. The request fails, but the
    version exists, so its object must stay. If the database cannot say what happened the
    object is kept too: an orphan is recoverable, a deleted committed object is not."""

    from app.db.engine import tenant_transaction as real_transaction
    from app.documents import ingest, store
    from app.repositories.audit import record_audit_event as real_audit

    document_id = finance(ingest_db, app_client)
    wait_status(ingest_db, document_id, {"ready"})
    admin = login(app_client, ingest_db, "niletech/access-admin")
    payload = revision("lost acknowledgement")
    uploading: set[int] = set()  # id of the connection that recorded this version

    def audit(conn: Any, **kw: Any) -> None:
        real_audit(conn, **kw)
        if kw["event_type"] == "document.version":
            uploading.add(id(conn))

    @contextmanager
    def lost_ack(*args: Any, **kw: Any) -> Iterator[Any]:
        with real_transaction(*args, **kw) as conn:
            yield conn
            lost = id(conn) in uploading
        if lost:  # the real transaction has committed
            uploading.clear()
            raise Crash("commit acknowledgement lost")

    monkeypatch.setattr(ingest, "record_audit_event", audit)
    monkeypatch.setattr(ingest, "tenant_transaction", lost_ack)
    checks: list[bool] = []
    real_check = store.storage_key_committed

    def check(*args: Any) -> bool:
        if outcome_check == "unavailable":
            checks.append(False)
            raise Crash("database unavailable")
        checks.append(real_check(*args))
        return checks[-1]

    monkeypatch.setattr(store, "storage_key_committed", check)
    with pytest.raises(Crash, match="commit acknowledgement lost"):
        post_version(app_client, admin, document_id, payload)
    assert checks == [outcome_check == "answers"]
    objects = app_client.app.state.documents._objects  # type: ignore[attr-defined]
    rows = stored_versions(ingest_db, document_id)
    assert set(rows) == {1, 2}
    assert_stored(objects, rows[2], payload)


def test_cleanup_waits_for_an_unsettled_commit_before_deciding(
    app_client: TestClient, ingest_db: DbHarness, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A transaction whose client gave up may still be open on the server. It holds the
    document row lock, so the check cannot answer "not committed" while it is unsettled:
    it gives up instead and the caller keeps the object."""

    from sqlalchemy.exc import OperationalError

    document_id = uuid.UUID(finance(ingest_db, app_client))
    wait_status(ingest_db, str(document_id), {"ready"})
    _, tenant_id = job_for(ingest_db, str(document_id))
    engine = app_client.app.state.documents._engine  # type: ignore[attr-defined]
    monkeypatch.setattr(store, "OUTCOME_LOCK_TIMEOUT", "100ms")
    with tenant_transaction(engine, tenant_id) as unsettled:
        store.add_version(
            unsettled,
            tenant_id=tenant_id,
            document_id=document_id,
            filename=VERSION_FILE,
            media_type="text/markdown",
            byte_size=1,
            byte_sha256="0" * 64,
            storage_key_for=lambda d, v: "unsettled-key",
            created_by=None,
        )
        with (
            pytest.raises(OperationalError, match="lock timeout"),
            tenant_transaction(engine, tenant_id) as conn,
        ):
            store.storage_key_committed(conn, document_id, "unsettled-key")
    with tenant_transaction(engine, tenant_id) as conn:
        assert store.storage_key_committed(conn, document_id, "unsettled-key") is True
        assert store.storage_key_committed(conn, document_id, "never-committed") is False


# -- lease takeover: a fenced worker cannot touch its replacement ---------------------------


class Gate:
    """Holds one worker at a chosen point: the test waits for ``reached``, and the worker
    for ``go``. No sleeps."""

    def __init__(self) -> None:
        self.reached = threading.Event()
        self.go = threading.Event()

    def hold(self) -> None:
        self.reached.set()
        assert self.go.wait(60), "the test never released the worker"


def worker(client: TestClient, at: str | None, gate: Gate) -> IngestionRunner:
    """An independent ingestion worker with its own Qdrant connection, held once at ``at``.
    Names ending in ``_fails`` raise there after the gate opens: the late failure path.
    ``upsert`` and ``cleanup`` hold the request just before it is sent to Qdrant."""

    base = runner(client)
    once = threading.Event()

    def hold(error: Exception | None = None) -> None:
        if not once.is_set():
            once.set()
            gate.hold()
            if error is not None:
                raise error

    class Model(FakeModelClient):
        def embed_text(self, texts: list[str], **kw: Any) -> Any:
            if at == "embed":
                hold()
            elif at == "embed_fails":
                hold(GatewayUnavailable("late"))
            return super().embed_text(texts, **kw)

    def on_request(method: str, path: str, body: dict[str, Any] | None) -> None:
        if method == "PUT" and "/points" in path:
            if at == "upsert":
                hold()
            elif at == "upsert_fails":
                hold(QdrantError("late"))
        elif path.endswith("/points/delete?wait=true") and at == "cleanup":
            hold()

    out = IngestionRunner(
        base._engine,
        base._settings,
        base._objects,
        QdrantClient(base._settings.qdrant_url, on_request=on_request),
        Model(),
        fault=lambda stage: hold() if stage == at else None,
    )
    if at == "parse_fails":

        def late_parse_failure(*_: Any, **__: Any) -> Any:
            hold(ParseFailed("malformed_file", "late"))

        out._canonical = late_parse_failure  # type: ignore[method-assign]
    return out


@contextmanager
def undispatched(client: TestClient) -> Iterator[None]:
    """Jobs are committed but not run: the test delivers them to its own workers."""

    service = client.app.state.documents  # type: ignore[attr-defined]
    original, service._dispatch = service._dispatch, lambda job_id, tenant_id: None
    try:
        yield
    finally:
        service._dispatch = original


def queue_reindex(
    client: TestClient, db: DbHarness, document_id: str
) -> tuple[uuid.UUID, uuid.UUID]:
    admin = login(client, db, "niletech/access-admin")
    with undispatched(client):
        response = client.post(f"/api/v1/documents/{document_id}/reindex", headers=auth(admin))
    assert response.status_code == 202, response.text
    return job_for(db, document_id)


def shared_state(client: TestClient, db: DbHarness, document_id: str, job_id: uuid.UUID) -> Any:
    """Everything a stale worker could damage, except points of its own generation."""

    row = owner_exec(
        db,
        "SELECT j.status, j.attempts, j.generation, j.claimed_until, j.last_dispatched_at,"
        " v.status AS version_status, v.error_code, v.canonical_text, v.text_sha256, v.updated_at,"
        " d.active_generation"
        " FROM ingestion_jobs j JOIN documents d ON d.id = j.document_id"
        " JOIN document_versions v ON v.document_id = d.id AND v.version = d.current_version"
        " WHERE j.id = :j",
        {"j": job_id},
    ).one()
    points = {g: qdrant_count(client, document_id, g) for g in (row.active_generation, 3)}
    return tuple(row), generations(db, document_id), points


def assert_searchable(client: TestClient, db: DbHarness) -> None:
    reader = login(client, db, "niletech/finance-reader")
    assert ask(client, reader, QUESTION, mode="documents").done["outcome"] == "published"


def assert_one_searchable_generation(
    client: TestClient, db: DbHarness, document_id: str, active: int
) -> None:
    gens = generations(db, document_id)
    assert [g[0] for g in gens if g[1] == "active"] == [active]
    assert not [g for g in gens if g[1] == "staging"]
    chunks = next(g[2] for g in gens if g[0] == active)
    assert chunks > 0 and qdrant_count(client, document_id, active) == chunks
    assert qdrant_count(client, document_id) == chunks  # no points of any other generation
    assert_searchable(client, db)


@pytest.mark.parametrize("replacement", ["finished", "still_staging"])
@pytest.mark.parametrize(
    "held_at",
    ["parse_fails", "embed", "embed_fails", "upsert", "upsert_fails", "before_activate"],
)
def test_worker_that_lost_its_lease_cannot_touch_the_replacement(
    app_client: TestClient, ingest_db: DbHarness, held_at: str, replacement: str
) -> None:
    """The first worker is alive but held past its lease. A second one takes the job over
    and either finishes or is itself held with a complete staging generation. Then the
    first one continues, into success or into its failure path."""

    document_id = finance(ingest_db, app_client)
    wait_status(ingest_db, document_id, {"ready"})
    job_id, tenant_id = queue_reindex(app_client, ingest_db, document_id)
    old_gate, new_gate = Gate(), Gate()
    old = worker(app_client, held_at, old_gate)
    new = worker(
        app_client, "before_activate" if replacement == "still_staging" else None, new_gate
    )
    with ThreadPoolExecutor(2) as pool:
        try:
            old_run = pool.submit(old.run_job, job_id, tenant_id)
            assert old_gate.reached.wait(30)
            expire_lease(ingest_db, job_id)
            new_run = pool.submit(new.run_job, job_id, tenant_id)
            if replacement == "finished":
                assert new_run.result(30) == "ready"
            else:
                assert new_gate.reached.wait(30)
            assert_searchable(app_client, ingest_db)
            before = shared_state(app_client, ingest_db, document_id, job_id)
            assert before[0][1:3] == (2, 3)  # second attempt, third generation

            old_gate.go.set()
            assert old_run.result(30) == "claim_lost"
            assert shared_state(app_client, ingest_db, document_id, job_id) == before
            assert qdrant_count(app_client, document_id, 2) == 0  # only its own points went
            assert_searchable(app_client, ingest_db)

            new_gate.go.set()
            assert new_run.result(30) == "ready"
        finally:
            old_gate.go.set()
            new_gate.go.set()
    assert [g[:2] for g in generations(ingest_db, document_id)] == [
        (1, "retired"),
        (2, "failed"),
        (3, "active"),
    ]
    assert_one_searchable_generation(app_client, ingest_db, document_id, 3)


def test_late_cleanup_request_of_a_stale_worker_misses_the_replacement(
    app_client: TestClient, ingest_db: DbHarness
) -> None:
    """The stale worker has already chosen what to delete and its Qdrant request is still
    on the way while the replacement activates."""

    document_id = finance(ingest_db, app_client)
    wait_status(ingest_db, document_id, {"ready"})
    job_id, tenant_id = queue_reindex(app_client, ingest_db, document_id)
    old_gate, cleanup_gate, new_gate = Gate(), Gate(), Gate()
    old = worker(app_client, "cleanup", cleanup_gate)
    old.fault = lambda stage: old_gate.hold() if stage == "before_activate" else None
    new = worker(app_client, "before_activate", new_gate)
    with ThreadPoolExecutor(2) as pool:
        try:
            old_run = pool.submit(old.run_job, job_id, tenant_id)
            assert old_gate.reached.wait(30)
            expire_lease(ingest_db, job_id)
            new_run = pool.submit(new.run_job, job_id, tenant_id)
            assert new_gate.reached.wait(30)
            old_gate.go.set()
            assert cleanup_gate.reached.wait(30)
            new_gate.go.set()
            assert new_run.result(30) == "ready"
            cleanup_gate.go.set()
            assert old_run.result(30) == "claim_lost"
        finally:
            for gate in (old_gate, cleanup_gate, new_gate):
                gate.go.set()
    assert_one_searchable_generation(app_client, ingest_db, document_id, 3)


def point_at_retired_generation(db: DbHarness, document_id: str) -> None:
    """The state the unfenced code could commit: a duplicate activation retired generation
    1 (its own, already active) and left the document pointing to it. The process ended
    before its Qdrant cleanup, so the points are still there."""

    owner_exec(
        db,
        "UPDATE document_generations SET status = 'retired' WHERE document_id = :d",
        {"d": document_id},
    )
    row = owner_exec(
        db,
        "SELECT d.active_generation, g.status FROM documents d JOIN document_generations g"
        " ON g.document_id = d.id AND g.generation = d.active_generation WHERE d.id = :d",
        {"d": document_id},
    ).one()
    assert tuple(row) == (1, "retired")


def test_cleanup_keeps_a_retired_generation_the_live_document_still_points_to(
    app_client: TestClient, ingest_db: DbHarness
) -> None:
    document_id = finance(ingest_db, app_client)
    wait_status(ingest_db, document_id, {"ready"})
    point_at_retired_generation(ingest_db, document_id)
    served = qdrant_count(app_client, document_id, 1)
    assert served > 0
    assert_searchable(app_client, ingest_db)
    job_id, tenant_id = queue_reindex(app_client, ingest_db, document_id)
    old_gate, new_gate = Gate(), Gate()
    old = worker(app_client, "before_activate", old_gate)
    new = worker(app_client, "before_activate", new_gate)
    with ThreadPoolExecutor(2) as pool:
        try:
            old_run = pool.submit(old.run_job, job_id, tenant_id)
            assert old_gate.reached.wait(30)
            expire_lease(ingest_db, job_id)
            new_run = pool.submit(new.run_job, job_id, tenant_id)
            assert new_gate.reached.wait(30)

            old_gate.go.set()
            assert old_run.result(30) == "claim_lost"
            # Its cleanup ran (its own points are gone) and spared what search still uses.
            assert qdrant_count(app_client, document_id, 2) == 0
            assert qdrant_count(app_client, document_id, 1) == served
            assert qdrant_count(app_client, document_id, 3) == served
            assert_searchable(app_client, ingest_db)

            new_gate.go.set()
            assert new_run.result(30) == "ready"
        finally:
            old_gate.go.set()
            new_gate.go.set()
    # The pointer moved, so generation 1 is ordinary garbage now.
    assert qdrant_count(app_client, document_id, 1) == 0
    assert_one_searchable_generation(app_client, ingest_db, document_id, 3)


def test_cleanup_of_a_deleted_document_ignores_its_old_pointer(
    app_client: TestClient, ingest_db: DbHarness
) -> None:
    """Only the worker cleans up here: the tombstone is committed without the API's own
    best-effort Qdrant deletion."""

    document_id = finance(ingest_db, app_client)
    wait_status(ingest_db, document_id, {"ready"})
    point_at_retired_generation(ingest_db, document_id)
    job_id, tenant_id = queue_reindex(app_client, ingest_db, document_id)
    with tenant_transaction(runner(app_client)._engine, tenant_id) as conn:
        store.delete_document(conn, uuid.UUID(document_id))
    assert qdrant_count(app_client, document_id, 1) > 0
    assert runner(app_client).run_job(job_id, tenant_id) == "deleted"
    assert qdrant_count(app_client, document_id) == 0


def test_expired_lease_without_a_takeover_does_not_stop_the_worker(
    app_client: TestClient, ingest_db: DbHarness
) -> None:
    with undispatched(app_client):
        document_id = finance(ingest_db, app_client)
    job_id, tenant_id = job_for(ingest_db, document_id)
    gate = Gate()
    with ThreadPoolExecutor(1) as pool:
        try:
            run = pool.submit(
                worker(app_client, "before_activate", gate).run_job, job_id, tenant_id
            )
            assert gate.reached.wait(30)
            expire_lease(ingest_db, job_id)
        finally:
            gate.go.set()
        assert run.result(30) == "ready"
    assert_one_searchable_generation(app_client, ingest_db, document_id, 1)


def test_takeover_waits_for_a_fenced_transaction_already_in_progress(
    app_client: TestClient, ingest_db: DbHarness
) -> None:
    """The claim check and the changes it protects commit together: a claim arriving in
    between waits for the row lock and then finds the job done."""

    with undispatched(app_client):
        document_id = finance(ingest_db, app_client)
    job_id, tenant_id = job_for(ingest_db, document_id)
    engine = runner(app_client)._engine
    with tenant_transaction(engine, tenant_id) as conn:
        job = store.claim_job(conn, job_id, 600)
    assert job is not None
    expire_lease(ingest_db, job_id)

    def take_over() -> store.JobRow | None:
        with tenant_transaction(engine, tenant_id) as conn:
            return store.claim_job(conn, job_id, 600)

    with ThreadPoolExecutor(1) as pool:
        with tenant_transaction(engine, tenant_id) as conn:
            store.finish_job(conn, job)
            claim = pool.submit(take_over)
            deadline = time.monotonic() + 30
            while not owner_exec(
                ingest_db,
                "SELECT count(*) FROM pg_locks WHERE NOT granted AND locktype = 'transactionid'",
            ).scalar_one():
                assert time.monotonic() < deadline and not claim.done()
                time.sleep(0.01)
        assert claim.result(30) is None
    with pytest.raises(store.ClaimLost), tenant_transaction(engine, tenant_id) as conn:
        store.release_job(conn, job)


# -- worker death: no release, no exception handler -------------------------------------------


@pytest.mark.parametrize(
    ("stage", "indexed_before"),
    [
        ("after_chunks", True),
        ("after_upsert", True),
        ("before_activate", True),
        ("after_upsert", False),
    ],
)
def test_killed_worker_process_is_recovered_by_redispatch(
    app_client: TestClient,
    ingest_db: DbHarness,
    monkeypatch: pytest.MonkeyPatch,
    stage: str,
    indexed_before: bool,
) -> None:
    if indexed_before:
        document_id = finance(ingest_db, app_client)
        wait_status(ingest_db, document_id, {"ready"})
        job_id, tenant_id = queue_reindex(app_client, ingest_db, document_id)
    else:
        with undispatched(app_client):
            document_id = finance(ingest_db, app_client)
        job_id, tenant_id = job_for(ingest_db, document_id)
    settings = runner(app_client)._settings
    env = {
        **os.environ,
        "EAIOS_ENV": "test",
        "DATABASE_URL": ingest_db.app_url,
        "REDIS_URL": settings.redis_url.get_secret_value(),
        "QDRANT_URL": settings.qdrant_url,
        "S3_ENDPOINT_URL": settings.s3_endpoint_url,
        "JWT_SECRET": JWT_SECRET,
        "DOCUMENT_STORE": "filesystem",
        "DOCUMENT_FS_ROOT": settings.document_fs_root,
        "QDRANT_COLLECTION_PREFIX": settings.qdrant_collection_prefix,
        "MODEL_MODE": "fake",
    }
    child = subprocess.Popen(  # noqa: S603 - this interpreter, our own module
        [
            sys.executable,
            "-m",
            "tests.integration.ingestion_child",
            str(job_id),
            str(tenant_id),
            stage,
        ],
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        assert child.stdout is not None
        # The app logs JSON lines to stdout too; EOF means the child died on its own.
        assert any(line.strip() == "blocked" for line in child.stdout)
    finally:
        child.kill()
        child.communicate()
    assert child.returncode == -signal.SIGKILL

    def job() -> tuple[str, int]:
        row = owner_exec(
            ingest_db, "SELECT status, attempts FROM ingestion_jobs WHERE id = :j", {"j": job_id}
        ).one()
        return row.status, row.attempts

    assert job() == ("claimed", 1)
    dead = 2 if indexed_before else 1
    assert generations(ingest_db, document_id)[-1][:2] == (dead, "staging")
    if indexed_before:
        assert_searchable(app_client, ingest_db)

    # The real beat task finds the job once its lease has expired, and not before.
    sent: list[list[str]] = []
    monkeypatch.setenv("DATABASE_URL", ingest_db.app_url)
    monkeypatch.setattr(celery_app, "send_task", lambda name, args, queue: sent.append(args))
    document_tasks.dispatch_due_ingestion_jobs()
    assert sent == []
    expire_lease(ingest_db, job_id)
    document_tasks.dispatch_due_ingestion_jobs()
    assert sent == [[str(job_id), str(tenant_id)]]
    monkeypatch.setattr(document_tasks, "_runner", runner(app_client))
    assert document_tasks.ingest_document(*sent[0]) == "ready"
    assert document_tasks.ingest_document(*sent[0]) == "not_claimed"  # duplicate delivery
    assert job() == ("done", 2)
    assert_one_searchable_generation(app_client, ingest_db, document_id, dead + 1)


# -- deletion tombstones -------------------------------------------------------------------


def test_deleted_documents_are_unsearchable_and_late_retries_cannot_resurrect_them(
    app_client: TestClient, ingest_db: DbHarness
) -> None:
    crash_at(app_client, "before_activate")
    document_id = finance(ingest_db, app_client)
    job_id, tenant_id = job_for(ingest_db, document_id)
    wait_crashed(ingest_db, job_id)
    assert [g[1] for g in generations(ingest_db, document_id)] == ["staging"]
    assert qdrant_count(app_client, document_id) > 0  # points exist but are not eligible
    admin = login(app_client, ingest_db, "niletech/access-admin")
    assert (
        app_client.delete(f"/api/v1/documents/{document_id}", headers=auth(admin)).status_code
        == 204
    )
    expire_lease(ingest_db, job_id)
    runner(app_client).fault = None
    assert runner(app_client).run_job(job_id, tenant_id) == "deleted"
    assert (
        owner_exec(
            ingest_db, "SELECT active_generation FROM documents WHERE id = :d", {"d": document_id}
        ).scalar_one()
        is None
    )
    assert qdrant_count(app_client, document_id) == 0
    reader = login(app_client, ingest_db, "niletech/finance-reader")
    assert (
        app_client.get(f"/api/v1/documents/{document_id}", headers=auth(reader)).status_code == 404
    )


def test_deleting_an_active_document_removes_it_from_answers_and_citations(
    app_client: TestClient, ingest_db: DbHarness
) -> None:
    document_id = finance(ingest_db, app_client)
    wait_status(ingest_db, document_id, {"ready"})
    reader = login(app_client, ingest_db, "niletech/finance-reader")
    before = ask(app_client, reader, QUESTION, mode="documents")
    cid = before.of("citation")[0].data["citation_id"]
    admin = login(app_client, ingest_db, "niletech/access-admin")
    assert (
        app_client.delete(f"/api/v1/documents/{document_id}", headers=auth(admin)).status_code
        == 204
    )
    after = ask(app_client, reader, QUESTION, mode="documents")
    assert all(c.data["document_id"] != document_id for c in after.of("citation"))
    assert (
        app_client.get(
            f"/api/v1/runs/{before.run_id}/citations/{cid}", headers=auth(reader)
        ).status_code
        == 404
    )
    assert qdrant_count(app_client, document_id) == 0


# -- distinct identities -----------------------------------------------------------------------


def test_identical_bytes_under_other_tenants_or_permissions_stay_distinct(
    app_client: TestClient, ingest_db: DbHarness
) -> None:
    doc = corpus_doc("it-security-handbook")
    open_copy = upload(app_client, ingest_db, doc)
    restricted = dict(
        doc,
        permissions=dict(
            doc["permissions"],
            classification="restricted",
            grants=[{"user": "board-member", "effect": "allow"}],
        ),
    )
    restricted_copy = upload(app_client, ingest_db, restricted)
    isolation = dict(
        doc,
        tenant="isolation-test",
        permissions=dict(
            doc["permissions"],
            department="finance",
            grants=[{"group": "all-staff", "effect": "allow"}],
        ),
    )
    other_tenant = upload(app_client, ingest_db, isolation)
    ids = [open_copy, restricted_copy, other_tenant]
    for document_id in ids:
        wait_status(ingest_db, document_id, {"ready"})
    assert len(set(ids)) == 3
    hashes = (
        owner_exec(
            ingest_db,
            "SELECT DISTINCT byte_sha256 FROM document_versions WHERE document_id = ANY(CAST(:i AS uuid[]))",
            {"i": ids},
        )
        .scalars()
        .all()
    )
    assert len(hashes) == 1  # same bytes...
    points = owner_exec(
        ingest_db,
        "SELECT document_id::text, point_id::text FROM document_chunks"
        " WHERE document_id = ANY(CAST(:i AS uuid[]))",
        {"i": ids},
    ).all()
    by_doc: dict[str, set[str]] = {}
    for row in points:
        by_doc.setdefault(row.document_id, set()).add(row.point_id)
    assert len(by_doc) == 3
    assert not (by_doc[open_copy] & by_doc[restricted_copy]) and not (
        by_doc[open_copy] & by_doc[other_tenant]
    )
    # ...but separate permissions: the sales reader sees only the open copy.
    reader = login(app_client, ingest_db, "niletech/sales-reader")
    stream = ask(app_client, reader, "What is the minimum password length?", mode="documents")
    cited = {c.data["document_id"] for c in stream.of("citation")}
    assert cited <= {open_copy} and cited


# -- Docling (M1 parser choice) and its documented fallback -------------------------------

DOCLING_SCAN = {
    "parser": "docling-test",
    "elements": [
        {
            "type": "heading",
            "text": "Delivery note DN-2026-0412",
            "page": 1,
            "heading_path": ["Delivery note DN-2026-0412"],
        },
        {
            "type": "paragraph",
            "text": "Delivered to Alexandria warehouse on 14 April 2026.",
            "page": 1,
            "heading_path": ["Delivery note DN-2026-0412"],
        },
        {
            "type": "table",
            "text": "Item | Qty\nPallet racks | 12",
            "page": 1,
            "heading_path": ["Delivery note DN-2026-0412"],
            "header_end": 10,
        },
    ],
    "notes": {"docling_version": "test", "pages": 1},
}


def version_row(db: DbHarness, document_id: str) -> Any:
    return owner_exec(
        db,
        "SELECT parser, parse_notes, text_sha256, canonical_text, elements, status"
        " FROM document_versions WHERE document_id = :d ORDER BY version DESC LIMIT 1",
        {"d": document_id},
    ).one()


def test_docling_elements_are_stored_and_reindex_never_reparses(
    app_client: TestClient, ingest_db: DbHarness
) -> None:
    ingestion = runner(app_client)
    real = ingestion._model
    ingestion._model = FakeModelClient(parse_result=DOCLING_SCAN)
    try:
        document_id = upload(app_client, ingest_db, corpus_doc("delivery-note-scan"))
        assert wait_status(ingest_db, document_id, {"ready", "needs_ocr", "failed"}) == "ready"
    finally:
        ingestion._model = real
    first = version_row(ingest_db, document_id)
    assert first.parser == "docling-test"
    table = first.elements[2]
    assert first.canonical_text[table["start"] : table["end"]] == "Item | Qty\nPallet racks | 12"
    assert table["header_end"] == 10 and table["page"] == 1

    # Docling now unavailable: a reindex rebuilds from the stored elements; the
    # text-layer fallback (which would say needs_ocr for this scan) is never consulted.
    ingestion._model = FakeModelClient(parse_result=GatewayUnavailable("down"))
    try:
        admin = login(app_client, ingest_db, "niletech/access-admin")
        response = app_client.post(f"/api/v1/documents/{document_id}/reindex", headers=auth(admin))
        assert response.status_code == 202
        for _ in range(200):
            if [g[1] for g in generations(ingest_db, document_id)] == ["retired", "active"]:
                break
            time.sleep(0.05)
    finally:
        ingestion._model = real
    assert [g[1] for g in generations(ingest_db, document_id)] == ["retired", "active"]
    again = version_row(ingest_db, document_id)
    assert (again.parser, again.text_sha256, again.elements) == (
        first.parser,
        first.text_sha256,
        first.elements,
    )
    detail = app_client.get(f"/api/v1/documents/{document_id}", headers=auth(admin)).json()
    assert detail["versions"][0]["parser"] == "docling-test"


def test_without_docling_pdfs_use_the_documented_fallback(
    app_client: TestClient, ingest_db: DbHarness
) -> None:
    document_id = upload(app_client, ingest_db, corpus_doc("sales-tables-pdf"))
    assert wait_status(ingest_db, document_id, {"ready", "failed"}) == "ready"
    row = version_row(ingest_db, document_id)
    assert row.parser == "pdfplumber-text-v1"
    assert row.parse_notes["docling"] == "unavailable: not_configured"
    assert row.parse_notes["fallback"] == "pdfplumber text layer (M1 documented fallback)"
    assert row.elements and all(
        row.canonical_text[e["start"] : e["end"]].strip() for e in row.elements
    )
    scan = upload(app_client, ingest_db, corpus_doc("delivery-note-scan"))
    assert wait_status(ingest_db, scan, {"needs_ocr", "ready", "failed"}) == "needs_ocr"


def test_a_malformed_docling_result_falls_back_instead_of_failing(
    app_client: TestClient, ingest_db: DbHarness
) -> None:
    from app.reporting.model_client import FakeModelClient

    ingestion = runner(app_client)
    real = ingestion._model
    ingestion._model = FakeModelClient(parse_result={"parser": "other", "elements": "x"})
    try:
        document_id = upload(app_client, ingest_db, corpus_doc("company-overview-pdf"))
        assert wait_status(ingest_db, document_id, {"ready", "failed"}) == "ready"
    finally:
        ingestion._model = real
    row = version_row(ingest_db, document_id)
    assert row.parse_notes["docling"] == "unavailable: malformed_parse_result"


def test_dataset_revocation_hides_derived_upload(
    app_client: TestClient, ingest_db: DbHarness
) -> None:
    admin = login(app_client, ingest_db, "niletech/finance-admin")
    reader = login(app_client, ingest_db, "niletech/finance-reader")
    body = upload_body(ingest_db, corpus_doc("finance-q1-commentary"))
    body["required_report_key"] = "sales.fulfilled"
    response = app_client.post("/api/v1/documents", headers=auth(admin), json=body)
    assert response.status_code == 202
    doc_id = response.json()["document_id"]
    wait_status(ingest_db, doc_id, {"ready"})
    visible = listed(app_client, reader, doc_id)
    assert visible and visible["requires_dataset"]
    answer = ask(app_client, reader, QUESTION, mode="documents")
    assert answer.done["outcome"] == "published"
    citation = answer.of("citation")[0].data
    assert citation["document_id"] == doc_id
    run_path = f"/api/v1/runs/{answer.run_id}"
    path = f"{run_path}/citations/{citation['citation_id']}"
    assert app_client.get(path, headers=auth(reader)).status_code == 200
    tenant = ingest_db.foundation.tenants["niletech"]
    params = {
        "t": tenant.id,
        "r": tenant.resources["sales-reporting"].id,
        "u": tenant.users["finance-reader"].id,
    }
    owner_exec(
        ingest_db,
        "INSERT INTO resource_grants (tenant_id, resource_id, user_id, effect, action)"
        " VALUES (:t, :r, :u, 'deny', 'dataset.query')",
        params,
    )
    try:
        assert listed(app_client, reader, doc_id) is None
        assert (
            app_client.get(f"/api/v1/documents/{doc_id}", headers=auth(reader)).status_code == 404
        )
        assert listed(app_client, admin, doc_id) is not None
        for suffix in ("", "?whole=true", "/file"):
            assert app_client.get(path + suffix, headers=auth(reader)).status_code == 404
        again = replay(app_client, reader, str(answer.run_id))
        assert not again.of("token") and not again.of("citation")
        assert again.of("error")[-1].data["code"] == "access_revoked"
        cached = app_client.get(run_path, headers=auth(reader))
        assert cached.json()["result"] is None
        second = ask(app_client, reader, QUESTION, mode="documents")
        assert second.done["abstention"]["code"] == "no_sources"
        for marker in (citation["quote"], body["filename"], doc_id):
            assert marker not in again.raw + cached.text + second.raw
    finally:
        owner_exec(
            ingest_db,
            "DELETE FROM resource_grants WHERE tenant_id=:t AND resource_id=:r AND user_id=:u "
            "AND effect='deny' AND action='dataset.query'",
            params,
        )
    assert listed(app_client, reader, doc_id)


def test_dataset_binding_survives_retirement_and_blocks_downgrade() -> None:
    from alembic import command
    from alembic.config import Config
    from sqlalchemy.exc import IntegrityError

    from tests.integration.conftest import migrate

    with disposable_database(revision="0027_google_connections") as db:
        migrate(db)
        tenant = db.foundation.tenants["niletech"]
        dataset = tenant.resources["sales-reporting"].id
        assert not owner_exec(
            db,
            "SELECT has_column_privilege(:role, 'documents', 'required_dataset_id', 'UPDATE')",
            {"role": db.app_role},
        ).scalar_one()
        with db.owner_engine.begin() as conn:
            doc, _, _ = store.create_document(
                conn,
                tenant_id=tenant.id,
                title="Retired analysis",
                filename="retired.md",
                media_type="text/markdown",
                byte_size=1,
                byte_sha256=hashlib.sha256(b"x").hexdigest(),
                storage_key_for=lambda doc_id, version: f"{doc_id}/{version}",
                permissions=None,
                unknown_department="finance",
                created_by=tenant.users["finance-admin"].id,
                required_dataset_id=dataset,
            )
        with pytest.raises(IntegrityError, match="documents_dataset_fk"):
            owner_exec(
                db,
                "UPDATE documents SET required_dataset_id=:other WHERE id=:doc",
                {
                    "doc": doc,
                    "other": db.foundation.tenants["isolation-test"]
                    .resources["sales-reporting"]
                    .id,
                },
            )
        owner_exec(db, "UPDATE documents SET deleted_at=now() WHERE id=:doc", {"doc": doc})
        config = Config("alembic.ini")
        config.attributes["url"] = db.owner_url
        with pytest.raises(IntegrityError, match="documents_unbound"):
            command.downgrade(config, "0027_google_connections")
        assert owner_exec(db, "SELECT version_num FROM alembic_version").scalar_one() == (
            "0028_document_dataset"
        )
        assert (
            owner_exec(
                db, "SELECT required_dataset_id FROM documents WHERE id=:doc", {"doc": doc}
            ).scalar_one()
            == dataset
        )
