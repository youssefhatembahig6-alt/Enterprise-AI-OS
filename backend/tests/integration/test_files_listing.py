"""BUG-005: the Files listing reads everything in a fixed number of statements, and shows
exactly what the per-document checks allow.

``reference_listing`` is the listing as it was before the batching: one access decision,
one version query and one import query at a time, through the single-document functions
that every other path (citations, answers, uploads) still uses. The batch must agree with
it for every fixture user, record by record, field by field and in the same order."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Connection, text

from app.db.engine import tenant_transaction
from app.documents import access, store
from app.documents.ingest import DocumentService
from app.fixtures import load_foundation
from app.main import create_app
from app.repositories.resources import load_resource_metas
from app.security.context import AccessContext
from app.security.policy import Reason, ResourceMeta, Subject
from tests.integration.conftest import (
    DbHarness,
    disposable_database,
    document_settings,
    login,
    owner_exec,
)
from tests.integration.document_support import auth
from tests.integration.files_listing_support import (
    PENDING,
    SeededFiles,
    counted_statements,
    reset_files,
    seed_files,
)

LISTING_STATEMENTS = 15


@dataclass
class Files:
    db: DbHarness
    client: TestClient
    company: SeededFiles
    other: SeededFiles

    @property
    def service(self) -> DocumentService:
        service: DocumentService = self.client.app.state.documents  # type: ignore[attr-defined]
        return service

    def ctx(self, ref: str) -> AccessContext:
        """The context of any fixture user, also one who cannot sign in."""

        tenant, user = self.db.foundation.tenant_user(ref)
        return AccessContext(
            request_id=None,
            session_id=uuid.uuid4(),
            session_expires_at=datetime(2030, 1, 1, tzinfo=UTC),
            tenant_slug=tenant.slug,
            tenant_name=tenant.name,
            policy_epoch=0,
            email=user.email,
            display_name=user.key,
            role_keys=(),
            group_keys=(),
            subject=Subject(tenant_id=tenant.id, user_id=user.id, active=True),
        )

    def of(self, ref: str) -> SeededFiles:
        return self.company if ref.startswith("niletech/") else self.other

    def snapshot(self, ctx: AccessContext) -> AbstractContextManager[Connection]:
        return tenant_transaction(
            self.client.app.state.engine,  # type: ignore[attr-defined]
            ctx.tenant_id,
            ctx.user_id,
            snapshot=True,
        )

    def visible(self, ref: str) -> list[dict[str, Any]]:
        return self.service.visible(self.ctx(ref))

    def ids(self, ref: str) -> set[str]:
        return {d["document_id"] for d in self.visible(ref)}


@pytest.fixture(scope="module")
def files(stub_http_url: str, tmp_path_factory: pytest.TempPathFactory) -> Iterator[Files]:
    with disposable_database(seed=True) as db:
        company = seed_files(db, "niletech", 80, deleted=8)
        other = seed_files(db, "isolation-test", 30, deleted=4)
        settings = document_settings(
            db, stub_http_url, stub_http_url, str(tmp_path_factory.mktemp("files")), "files"
        )
        with TestClient(create_app(settings)) as client:
            yield Files(db, client, company, other)


def all_users() -> list[str]:
    return [
        f"{slug}/{key}"
        for slug, tenant in load_foundation().tenants.items()
        for key in tenant.users
    ]


# -- the listing before BUG-005, one document at a time ------------------------------------


def _orders(conn: Connection, document_id: UUID) -> dict[str, Any] | None:
    row = conn.execute(
        text(
            "SELECT status, order_count, period_start, period_end, currency, message,"
            " coverage, coverage_note FROM sales_upload_imports WHERE document_id = :d"
        ),
        {"d": document_id},
    ).one_or_none()
    if row is None:
        return None
    return {
        "status": row.status,
        "orders": row.order_count,
        "period_start": row.period_start.isoformat() if row.period_start else None,
        "period_end": row.period_end.isoformat() if row.period_end else None,
        "currency": row.currency,
        "message": row.message,
        "coverage": row.coverage,
        "coverage_note": row.coverage_note,
    }


def reference_listing(
    conn: Connection, user_id: UUID
) -> tuple[list[dict[str, Any]], dict[UUID, access.DocumentAccess]]:
    """The listing, and both decisions on every stored record, also the deleted ones."""

    out = []
    rights = {}
    ids = conn.execute(text("SELECT id FROM documents ORDER BY created_at, id")).scalars().all()
    for document_id in ids:
        doc = store.load_document(conn, document_id)
        assert doc is not None
        rights[doc.id] = access.DocumentAccess(
            read=access.can_read(conn, user_id, doc.id),
            administer=access.can_administer_document(conn, user_id, doc.id),
        )
        admin, reader = rights[doc.id].administer.allowed, rights[doc.id].read.allowed
        if doc.deleted_at is not None:
            continue
        if not admin and (not reader or doc.active_generation is None):
            continue
        numbers = conn.execute(
            text("SELECT version FROM document_versions WHERE document_id = :d ORDER BY version"),
            {"d": doc.id},
        ).scalars()
        versions = [store.load_version(conn, doc.id, n) for n in numbers]
        current = next((v for v in versions if v and v.version == doc.current_version), None)
        assert current is not None
        out.append(
            {
                "document_id": str(doc.id),
                "title": doc.title,
                "department": doc.department,
                "classification": doc.classification,
                "permission_state": doc.permission_state,
                "current_version": doc.current_version,
                "searchable": doc.active_generation is not None
                and doc.permission_state == "verified",
                "status": current.status,
                "error": {"code": current.error_code, "message": current.error_message}
                if current.error_code
                else None,
                "can_administer": admin,
                "requires_dataset": doc.required_dataset_id is not None,
                "can_read": reader,
                "sales_orders": _orders(conn, doc.id) if admin else None,
                "versions": [
                    {
                        "version": v.version,
                        "filename": v.filename,
                        "status": v.status,
                        "error_code": v.error_code,
                        "byte_size": v.byte_size,
                        "byte_sha256": v.byte_sha256,
                        "created_at": v.created_at.isoformat(),
                        "parser": v.parser,
                        "parse_notes": v.parse_notes or {},
                    }
                    for v in versions
                    if v is not None
                ]
                if admin
                else [],
            }
        )
    return out, rights


# -- the same answer as the single-document checks -----------------------------------------


@pytest.mark.parametrize("ref", all_users())
def test_the_batch_agrees_with_the_single_document_checks(files: Files, ref: str) -> None:
    """Every fixture user of both tenants, including an inactive one and those without any
    right: the same records, order, fields, versions, errors and imports. The decisions
    and their reasons agree too, also for records the user never sees: a wrong reason
    would hide a rule that is no longer checked."""

    ctx = files.ctx(ref)
    with files.snapshot(ctx) as conn:
        expected, decisions = reference_listing(conn, ctx.user_id)
        docs = [d for i in files.of(ref).ids if (d := store.load_document(conn, i))]
        assert access.documents_access(conn, ctx.user_id, docs) == decisions
    assert len(decisions) == len(files.of(ref).ids)
    assert files.visible(ref) == expected


def test_the_corpus_holds_every_kind_of_record(files: Files) -> None:
    """The test above means nothing for a kind of record that is missing."""

    made = files.company
    for kind in (
        made.deleted,
        made.inactive_resource,
        made.unshared,
        made.pending,
        made.failed,
        made.dataset,
        made.orders,
        made.connector,
        made.several_versions,
    ):
        assert kind
    everything = {str(d) for d in made.ids}
    hidden = {str(d) for d in made.deleted | made.inactive_resource}
    shown = files.visible("niletech/access-admin")
    assert {d["document_id"] for d in shown} == everything - hidden
    assert {d["status"] for d in shown} == {"ready", "failed", "needs_ocr", *PENDING}
    assert {d["permission_state"] for d in shown} == {"verified", "unknown"}
    assert any(d["requires_dataset"] for d in shown) and any(d["sales_orders"] for d in shown)
    reasons = set()
    for ref in all_users():
        ctx = files.ctx(ref)
        with files.snapshot(ctx) as conn:
            docs = store.list_documents(conn)
            rights = access.documents_access(conn, ctx.user_id, docs)
        reasons |= {r.read.reason for r in rights.values()}
    assert reasons >= {
        Reason.ALLOW,
        Reason.INACTIVE_SUBJECT,
        Reason.RESOURCE_INACTIVE,
        Reason.EXPLICIT_DENY,
        Reason.MISSING_CAPABILITY,
        Reason.DEPARTMENT_ATTRIBUTE,
        Reason.COUNTRY_ATTRIBUTE,
        Reason.NO_GRANT,
        Reason.CLEARANCE,
        Reason.UNKNOWN_INPUT,
    }


# -- cost ----------------------------------------------------------------------------------


@pytest.mark.parametrize("key", ["finance-reader", "finance-admin", "access-admin", "hr-reader"])
def test_the_number_of_statements_is_fixed(files: Files, key: str) -> None:
    ref = f"niletech/{key}"
    ctx = files.ctx(ref)
    with counted_statements() as many:
        listed = files.service.visible(ctx)
    assert listed
    with counted_statements() as one:
        files.service.get(ctx, UUID(listed[0]["document_id"]))
    # One document or all of them: the same statements.
    assert len(many) == len(one) <= LISTING_STATEMENTS


def test_the_listing_never_loads_document_text(files: Files) -> None:
    """The stored text and elements of a long file are megabytes that no listing shows."""

    with counted_statements() as sent:
        files.visible("niletech/access-admin")
    versions = [s for s in sent if "document_versions" in s]
    assert versions
    for statement in versions:
        assert "canonical_text" not in statement and "elements" not in statement
        assert "*" not in statement


# -- access --------------------------------------------------------------------------------


def test_missing_metadata_denies_reading_and_administration(
    files: Files, monkeypatch: pytest.MonkeyPatch
) -> None:
    ref = "niletech/access-admin"
    before = files.ids(ref)
    lost = next(iter(sorted(before)))
    real = load_resource_metas

    def without(conn: Connection, ids: list[UUID]) -> dict[UUID, ResourceMeta]:
        return {k: v for k, v in real(conn, ids).items() if str(k) != lost}

    monkeypatch.setattr(access, "load_resource_metas", without)
    assert files.ids(ref) == before - {lost}


def test_a_missing_dataset_denies_reading_but_not_administration(
    files: Files, monkeypatch: pytest.MonkeyPatch
) -> None:
    reader, admin = "niletech/finance-reader", "niletech/access-admin"
    derived = {d["document_id"] for d in files.visible(reader) if d["requires_dataset"]}
    assert derived, "the reader can open at least one dataset-derived record"
    seen, managed = files.ids(reader), files.ids(admin)
    dataset = files.db.foundation.tenants["niletech"].resources["sales-reporting"].id
    real = load_resource_metas

    def without(conn: Connection, ids: list[UUID]) -> dict[UUID, ResourceMeta]:
        assert dataset in ids, "the dataset is loaded in the same batch"
        return {k: v for k, v in real(conn, ids).items() if k != dataset}

    monkeypatch.setattr(access, "load_resource_metas", without)
    assert files.ids(reader) == seen - derived
    assert files.ids(admin) == managed


def test_an_administrator_without_read_rights_sees_metadata_only(files: Files) -> None:
    shown = files.visible("niletech/finance-admin")
    assert shown
    assert {d["department"] for d in shown} == {"finance"}
    assert all(d["can_administer"] and not d["can_read"] for d in shown)
    assert any(not d["searchable"] for d in shown), "administrators see unfinished records"


def test_a_reader_gets_no_administrator_fields(files: Files) -> None:
    shown = files.visible("niletech/finance-reader")
    assert shown
    for record in shown:
        assert record["can_read"] and not record["can_administer"]
        assert record["searchable"]
        assert record["versions"] == [] and record["sales_orders"] is None


def test_no_listing_crosses_tenants(files: Files) -> None:
    company = {str(d) for d in files.company.ids}
    other = {str(d) for d in files.other.ids}
    for ref in all_users():
        allowed = company if ref.startswith("niletech/") else other
        assert files.ids(ref) <= allowed


def test_one_record_and_the_list_agree(files: Files) -> None:
    client = files.client
    for ref in ("niletech/finance-reader", "niletech/hr-admin"):
        headers = auth(login(client, files.db, ref))
        shown = client.get("/api/v1/documents", headers=headers).json()
        assert shown == files.visible(ref)
        for record in shown[:5]:
            one = client.get(f"/api/v1/documents/{record['document_id']}", headers=headers)
            assert one.json() == record
        hidden = {str(d) for d in files.company.ids} - {d["document_id"] for d in shown}
        for document_id in [*sorted(hidden)[:5], *map(str, sorted(files.company.deleted)[:2])]:
            one = client.get(f"/api/v1/documents/{document_id}", headers=headers)
            assert one.status_code == 404


def test_every_change_of_access_shows_in_the_next_listing(files: Files) -> None:
    """Nothing is kept between requests: each change applies to the very next one, on the
    same session."""

    client, db = files.client, files.db
    tenant = db.foundation.tenants["niletech"]
    headers = auth(login(client, db, "niletech/finance-reader"))

    def listed() -> dict[str, dict[str, Any]]:
        response = client.get("/api/v1/documents", headers=headers)
        assert response.status_code == 200
        return {d["document_id"]: d for d in response.json()}

    before = listed()
    assert len(before) >= 4
    denied, deleted, unshared, inactive = sorted(before)[:4]
    user = tenant.users["finance-reader"].id
    owner_exec(
        db,
        "INSERT INTO resource_grants (tenant_id, resource_id, user_id, effect, action)"
        " VALUES (:t, :d, :u, 'deny', 'resource.read')",
        {"t": tenant.id, "d": denied, "u": user},
    )
    assert set(listed()) == set(before) - {denied}
    owner_exec(
        db,
        "DELETE FROM resource_grants WHERE resource_id = :d AND user_id = :u AND effect = 'deny'",
        {"d": denied, "u": user},
    )
    assert listed() == before

    for document_id, sql, undo in (
        (
            deleted,
            "UPDATE documents SET deleted_at = now() WHERE id = :d",
            "UPDATE documents SET deleted_at = NULL WHERE id = :d",
        ),
        (
            unshared,
            "UPDATE resources SET permission_state = 'unknown' WHERE id = :d",
            "UPDATE resources SET permission_state = 'verified' WHERE id = :d",
        ),
        (
            inactive,
            "UPDATE resources SET status = 'deleted' WHERE id = :d",
            "UPDATE resources SET status = 'active' WHERE id = :d",
        ),
    ):
        owner_exec(db, sql, {"d": document_id})
        assert set(listed()) == set(before) - {document_id}
        owner_exec(db, undo, {"d": document_id})
        assert listed() == before

    roles = owner_exec(
        db,
        "SELECT tenant_id, user_id, role_id, scope_department FROM user_roles WHERE user_id = :u",
        {"u": user},
    )
    held = [dict(row) for row in roles.mappings()]
    assert held
    owner_exec(db, "DELETE FROM user_roles WHERE user_id = :u", {"u": user})
    try:
        assert listed() == {}
    finally:
        for row in held:
            owner_exec(
                db,
                "INSERT INTO user_roles (tenant_id, user_id, role_id, scope_department)"
                " VALUES (:tenant_id, :user_id, :role_id, :scope_department)",
                row,
            )
    assert listed() == before


def test_a_tenant_without_files_gets_an_empty_list(files: Files) -> None:
    """The authorized empty list, and no needless query for versions or imports."""

    reset_files(files.db, "isolation-test")
    try:
        with counted_statements() as sent:
            assert files.visible("isolation-test/finance-admin") == []
        assert not any("document_versions" in s or "sales_upload" in s for s in sent)
    finally:
        files.other = seed_files(files.db, "isolation-test", 30, deleted=4)
