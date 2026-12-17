"""ADR 0604 acceptance with a deterministic fake Google (``app.google.fake``).

Real PostgreSQL (RLS, app role), real Redis and Qdrant, the explicit fake model, and the
fake Google for OAuth, Drive v3 and Gmail send through an ``httpx.MockTransport``. This
is MOCKED evidence for the integration contract: it proves the app's own state machine,
fencing, authorization and delivery rules, not that real Google behaves the same. The
owner's live demo is the only live evidence.

The designated operator here is the fixture's tenant access admin, given the reader
roles and finance groups a provisioned demo operator has (``app.cli google-demo-users``).
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
import time
import uuid
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from email.message import EmailMessage
from pathlib import Path
from typing import Any

import httpx2
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.google.demo import EXPENSE_TITLE, TRAVEL_TITLE, expense_pages, text_pdf, travel_pages
from app.google.fake import FakeGoogle
from app.google.oauth import DRIVE_SCOPE, GMAIL_SCOPE
from app.google.service import GoogleUnavailable
from app.main import create_app
from app.reporting.model_client import FakeModelClient
from tests.integration.conftest import (
    DbHarness,
    disposable_database,
    document_settings,
    login,
    owner_exec,
)
from tests.integration.report_support import Stream, ask, auth

OPERATOR = "niletech/access-admin"
FINANCE = "niletech/finance-reader"
SALES = "niletech/sales-reader"
OTHER_TENANT = "isolation-test"
ROOT = "googleDemoRoot001"
CALLBACK = "http://localhost:8000/connectors/google/callback"
Q1 = "What were NileTech's net (tax-exclusive) fulfilled sales for Q1 2026, in USD?"
CLAIM_Q = "When must travel expense claims be submitted?"
RECEIPT_Q = "When is an original receipt required for an expense?"
PREFIX = "/api/v1/connectors/google"


# -- harness -------------------------------------------------------------------------------


@dataclass
class G:
    client: TestClient
    db: DbHarness
    fake: FakeGoogle
    build: Callable[..., TestClient]
    travel: str = ""
    expense: str = ""

    def token(self, ref: str) -> str:
        return login(self.client, self.db, ref)

    def email(self, ref: str) -> str:
        slug, key = ref.split("/", 1)
        return self.db.foundation.tenants[slug].users[key].email

    def uid(self, ref: str) -> str:
        slug, key = ref.split("/", 1)
        return str(self.db.foundation.tenants[slug].users[key].id)

    def status(self, token: str, client: TestClient | None = None) -> dict[str, Any]:
        r = (client or self.client).get(f"{PREFIX}/status", headers=auth(token))
        assert r.status_code == 200, r.text
        return dict(r.json())

    def start(self, token: str, service: str) -> httpx2.Response:
        return self.client.post(f"{PREFIX}/start", json={"service": service}, headers=auth(token))

    def finish(self, redirect: str) -> str:
        assert redirect.startswith(CALLBACK), redirect
        r = self.client.get(redirect.removeprefix("http://localhost:8000"))
        assert r.headers["cache-control"] == "no-store"
        assert r.headers["referrer-policy"] == "no-referrer"
        found = re.search(r"Reference: ([a-z_]+)", r.text)
        assert found, r.text
        assert (r.status_code == 200) == (found.group(1) == "connected")
        return found.group(1)

    def connect(self, service: str, *, account: str | None = None, decision: str = "allow") -> str:
        token = self.token(OPERATOR)
        r = self.start(token, service)
        assert r.status_code == 200, r.text
        url = r.json()["authorization_url"]
        redirect = self.fake.authorize(
            url, account=account or self.email(OPERATOR), decision=decision
        )
        return self.finish(redirect)

    def disconnect(self, service: str = "all") -> dict[str, Any]:
        r = self.client.post(
            f"{PREFIX}/disconnect", json={"service": service}, headers=auth(self.token(OPERATOR))
        )
        assert r.status_code == 200, r.text
        return dict(r.json())

    def reset(self, *services: str) -> None:
        """No connection, then the named services connected, in order."""

        if self.live() is not None:
            self.disconnect("all")
        self.fake.omit_refresh_token = False
        self.fake.issue_scopes = None
        self.fake.extra_scopes = set()
        self.fake.refresh_without_scope = False
        self.fake.send_faults.clear()
        for service in services:
            assert self.connect(service) == "connected"

    def connection(self) -> Any:
        rows = owner_exec(self.db, "SELECT * FROM google_connections").all()
        return rows[0] if rows else None

    def live(self) -> Any:
        """The connection unless it is disconnected (the row stays, fenced)."""

        row = self.connection()
        return row if row is not None and row.status != "disconnected" else None

    def denied(self, r: httpx2.Response, reason: str) -> None:
        """A gate refusal: a uniform 422 for the client, the reason in the audit log."""

        assert r.status_code == 422, r.text
        assert r.json()["error"]["code"] == "action_blocked", r.text
        recent = owner_exec(
            self.db,
            "SELECT reason FROM audit_events WHERE decision = 'deny'"
            " ORDER BY occurred_at DESC LIMIT 5",
        ).scalars()
        assert reason in list(recent), (reason, r.text)

    def sync(self) -> dict[str, Any]:
        r = self.client.post(f"{PREFIX}/drive/sync", headers=auth(self.token(OPERATOR)))
        assert r.status_code == 202, r.text
        return dict(r.json())

    def documents(self) -> dict[str, str]:
        rows = owner_exec(
            self.db,
            "SELECT i.external_id, i.document_id, i.state FROM drive_items i"
            " JOIN connector_sources s ON s.id = i.source_id"
            " WHERE s.auth_mode = 'google_oauth' AND i.state = 'active'"
            " AND i.document_id IS NOT NULL",
        ).all()
        return {r.external_id: str(r.document_id) for r in rows}

    def wait_ready(self, document_id: str, timeout: float = 30) -> None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            row = owner_exec(
                self.db,
                "SELECT v.status, g.version AS active, d.current_version FROM documents d"
                " JOIN document_versions v ON v.document_id = d.id"
                "  AND v.version = d.current_version"
                " LEFT JOIN document_generations g ON g.document_id = d.id"
                "  AND g.generation = d.active_generation WHERE d.id = :d",
                {"d": document_id},
            ).one()
            if row.status == "ready" and row.active == row.current_version:
                return
            assert row.status not in ("failed", "needs_ocr"), row
            time.sleep(0.05)
        raise AssertionError(f"{document_id} never became ready")

    def synced(self) -> dict[str, str]:
        outcome = self.sync()
        assert outcome["status"] == "succeeded", outcome
        docs = self.documents()
        for document_id in docs.values():
            self.wait_ready(document_id)
        return docs

    def ask(self, ref: str, question: str, sources: str = "drive", **kw: Any) -> Stream:
        return ask(self.client, self.token(ref), question, sources=sources, **kw)


def _app(g: G) -> FastAPI:
    app = g.client.app
    assert isinstance(app, FastAPI)
    return app


def _grant_demo_roles(db: DbHarness, ref: str) -> None:
    """What ``google-demo-users`` gives the operator: finance reader roles and groups."""

    tenant = db.foundation.tenants["niletech"]
    uid = tenant.users[ref.split("/")[1]].id
    owner_exec(
        db,
        "UPDATE users SET department = 'finance', clearance = 'confidential' WHERE id = :u",
        {"u": uid},
    )
    for role in ("reader", "report_reader"):
        owner_exec(
            db,
            "INSERT INTO user_roles (tenant_id, user_id, role_id) VALUES (:t, :u, :r)"
            " ON CONFLICT DO NOTHING",
            {"t": tenant.id, "u": uid, "r": tenant.roles[role].id},
        )
    for group in ("all-staff", "finance-team"):
        owner_exec(
            db,
            "INSERT INTO group_memberships (tenant_id, group_id, user_id) VALUES (:t, :g, :u)"
            " ON CONFLICT DO NOTHING",
            {"t": tenant.id, "g": tenant.groups[group].id, "u": uid},
        )
    owner_exec(
        db,
        "UPDATE tenant_settings SET enabled_connectors ="
        " array_append(enabled_connectors, 'gmail') WHERE tenant_id = :t"
        " AND NOT 'gmail' = ANY(enabled_connectors)",
        {"t": tenant.id},
    )


@pytest.fixture(scope="module")
def g(stub_http_url: str, qdrant_url: str, tmp_path_factory: pytest.TempPathFactory) -> Iterator[G]:
    from app.business_data.loader import import_sales_dataset
    from app.business_data.model import normalize
    from app.business_data.source import verify_vendored

    tmp: Path = tmp_path_factory.mktemp("google")
    fake = FakeGoogle()
    client_file = tmp / "client.json"
    client_file.write_text(
        json.dumps(
            {
                "web": {
                    "client_id": fake.client_id,
                    "client_secret": fake.client_secret,
                    "redirect_uris": [CALLBACK],
                }
            }
        )
    )
    key_file = tmp / "token.key"
    key_file.write_text(base64.b64encode(uuid.uuid4().bytes * 2).decode())
    clients: list[TestClient] = []
    with disposable_database(seed=True) as db:
        source = verify_vendored()
        import_sales_dataset(db.owner_engine, source, normalize(source), environment="test")
        _grant_demo_roles(db, OPERATOR)
        operator_email = db.foundation.tenants["niletech"].users["access-admin"].email
        fake.accounts.clear()
        fake.add_account(operator_email)
        fake.add_account("someone-else@example.test")
        finance_email = db.foundation.tenants["niletech"].users["finance-reader"].email
        prefix = "gt" + uuid.uuid4().hex[:8]

        def build(**overrides: Any) -> TestClient:
            overrides_transport = overrides.pop("docs_transport", None)
            values: dict[str, Any] = {
                "REPORT_DATABASE_URL": db.report_url,
                "EMAIL_DISPATCH_LEASE_SECONDS": 1,
                "GOOGLE_OAUTH_CLIENT_FILE": str(client_file),
                "GOOGLE_TOKEN_KEY_FILE": str(key_file),
                "GOOGLE_DEMO_ACCOUNT": operator_email,
                "GOOGLE_DEMO_TENANT": "niletech",
                "GOOGLE_DRIVE_ALLOWED_ROOT": ROOT,
                "GMAIL_DEMO_RECIPIENTS": finance_email,
                "GMAIL_LIVE_SEND_ENABLED": True,
                "GOOGLE_FAKE_BASE_URL": fake.base,
                **overrides,
            }
            settings = document_settings(
                db, stub_http_url, qdrant_url, str(tmp / "objects"), prefix, **values
            )
            client = TestClient(
                create_app(
                    settings,
                    google_transport=fake.transport(),
                    integrations_transport=overrides_transport,
                )
            )
            client.__enter__()
            clients.append(client)
            return client

        main = build()
        harness = G(main, db, fake, build)
        fake.folder("Company PDFs", file_id=ROOT)
        readers = (operator_email, finance_email)
        harness.travel = fake.pdf(
            "NileTech Travel Policy.pdf", text_pdf(travel_pages(14)), ROOT, readers
        )
        harness.expense = fake.pdf(
            "NileTech Expense Guide.pdf", text_pdf(expense_pages(750)), ROOT, readers
        )
        fake.pdf("Notes.md", b"# Notes\n\nNot a PDF.\n", ROOT, readers, mime_type="text/markdown")
        outside = fake.folder("Elsewhere")
        fake.pdf("Outside.pdf", text_pdf(["Outside the root. Claims take 99 days."]), outside)
        try:
            yield harness
        finally:
            main_app = main.app
            assert isinstance(main_app, FastAPI)
            main_app.state.documents._qdrant.delete_collection(
                main_app.state.report_runner.documents_workflow.collection()
            )
            for c in clients:
                c.__exit__(None, None, None)


# -- configuration and OAuth ----------------------------------------------------------------


def test_without_google_settings_the_app_works_and_google_is_unavailable(g: G) -> None:
    plain = g.build(
        GOOGLE_OAUTH_CLIENT_FILE=None,
        GOOGLE_TOKEN_KEY_FILE=None,
        GOOGLE_DEMO_ACCOUNT=None,
        GOOGLE_DEMO_TENANT=None,
        GOOGLE_FAKE_BASE_URL=None,
    )
    token = login(plain, g.db, OPERATOR)
    status = g.status(token, plain)
    assert status["available"] is False
    assert status["unavailable_reason"] == "google_not_configured"
    assert status["drive"]["state"] == status["gmail"]["state"] == "unavailable"
    r = plain.post(f"{PREFIX}/start", json={"service": "drive"}, headers=auth(token))
    assert r.status_code == 409 and r.json()["error"]["code"] == "google_not_configured"
    # The rest of the app is unaffected: a verified report still publishes.
    stream = ask(plain, token, Q1)
    assert stream.done["outcome"] == "published", stream.raw[-400:]


def test_a_missing_key_file_makes_google_unavailable_without_detail(g: G, tmp_path: Path) -> None:
    broken = g.build(GOOGLE_TOKEN_KEY_FILE=str(tmp_path / "absent.key"))
    status = g.status(login(broken, g.db, OPERATOR), broken)
    assert status["unavailable_reason"] == "token_key_unavailable"
    assert str(tmp_path) not in str(status)


def test_only_the_designated_operator_can_connect_and_others_see_no_account(g: G) -> None:
    g.reset("drive")
    finance = g.token(FINANCE)
    r = g.start(finance, "drive")
    assert r.status_code == 403 and r.json()["error"]["code"] == "not_google_operator"
    seen = g.status(finance)
    assert seen["account"] is None and seen["can_manage"] is False
    assert seen["drive"]["state"] == "connected"  # state is not secret, the account is
    assert seen["gmail"]["allowed_recipients"] == []
    r = g.client.post(f"{PREFIX}/disconnect", json={"service": "all"}, headers=auth(finance))
    assert r.status_code == 403
    assert g.status(g.token(OPERATOR))["account"] == g.email(OPERATOR)


def test_another_tenant_never_sees_or_uses_the_connection(g: G) -> None:
    g.reset("drive")
    other = next(iter(g.db.foundation.tenants[OTHER_TENANT].users))
    token = g.token(f"{OTHER_TENANT}/{other}")
    status = g.status(token)
    assert status["unavailable_reason"] == "tenant_not_enabled"
    assert status["account"] is None and status["connection_status"] == "none"
    assert g.start(token, "drive").status_code in (403, 409)


def test_denied_consent_connects_nothing(g: G) -> None:
    g.reset()
    assert g.connect("drive", decision="deny") == "access_denied"
    assert g.live() is None
    status = g.status(g.token(OPERATOR))
    assert status["drive"]["state"] == "disconnected"
    assert status["last_error_code"] == "access_denied"


def test_a_different_google_account_is_refused(g: G) -> None:
    g.reset()
    assert g.connect("drive", account="someone-else@example.test") == "account_mismatch"
    assert g.live() is None
    # The wrong account's grant is revoked at Google, not left behind.
    other = [t for t in g.fake.refresh_tokens.values() if t["email"] != g.email(OPERATOR)]
    assert other and all(t["revoked"] for t in other)


def test_a_state_works_once_and_a_reused_or_unknown_state_is_refused(g: G) -> None:
    g.reset()
    r = g.start(g.token(OPERATOR), "drive")
    redirect = g.fake.authorize(r.json()["authorization_url"], account=g.email(OPERATOR))
    assert g.finish(redirect) == "connected"
    assert g.finish(redirect) == "invalid_state"
    assert g.finish(f"{CALLBACK}?state=forged&code=x") == "invalid_state"
    assert g.finish(f"{CALLBACK}?code=x") == "invalid_state"


def test_an_expired_or_superseded_request_cannot_complete(g: G) -> None:
    g.reset()
    token = g.token(OPERATOR)
    first = g.start(token, "drive").json()["authorization_url"]
    second = g.start(token, "drive").json()["authorization_url"]
    # Starting again supersedes the first request.
    assert g.finish(g.fake.authorize(first, account=g.email(OPERATOR))) == "invalid_state"
    owner_exec(
        g.db,
        "UPDATE google_oauth_requests SET created_at = now() - interval '1 hour',"
        " expires_at = now() - interval '1 second'"
        " WHERE status = 'pending'",
    )
    assert g.finish(g.fake.authorize(second, account=g.email(OPERATOR))) in (
        "invalid_state",
        "state_expired",
    )
    assert g.live() is None


def test_a_signed_out_operator_cannot_complete_a_started_request(g: G) -> None:
    g.reset()
    token = g.token(OPERATOR)
    url = g.start(token, "drive").json()["authorization_url"]
    assert g.client.post("/api/v1/auth/logout", headers=auth(token)).status_code in (200, 204)
    assert g.finish(g.fake.authorize(url, account=g.email(OPERATOR))) == "session_ended"
    assert g.live() is None


def test_a_partial_grant_enables_nothing(g: G) -> None:
    g.reset()
    g.fake.issue_scopes = set()
    try:
        assert g.connect("gmail") == "scope_not_granted"
    finally:
        g.fake.issue_scopes = None
    assert g.live() is None or not g.connection().gmail_enabled


def test_a_first_connection_without_offline_access_is_refused(g: G) -> None:
    g.reset()
    g.fake.omit_refresh_token = True
    try:
        assert g.connect("drive") == "missing_refresh_token"
    finally:
        g.fake.omit_refresh_token = False
    assert g.live() is None


def test_drive_then_gmail_share_one_connection_in_either_order(g: G) -> None:
    for order in (("drive", "gmail"), ("gmail", "drive")):
        g.reset(order[0])
        first = g.connection()
        # Google often omits a new refresh token on incremental consent: the stored one
        # is kept for the same account.
        g.fake.omit_refresh_token = True
        try:
            assert g.connect(order[1]) == "connected"
        finally:
            g.fake.omit_refresh_token = False
        second = g.connection()
        assert second.id == first.id and second.generation == first.generation
        assert second.drive_enabled and second.gmail_enabled
        # The stored refresh token still works (Google issued no new one).
        owner_exec(
            g.db, "UPDATE google_connections SET access_token_expires_at = now() - interval '1 s'"
        )
        google = _app(g).state.google
        tenant = g.db.foundation.tenants["niletech"].id
        assert google.access_token(tenant, order[1]).generation == first.generation
        status = g.status(g.token(OPERATOR))
        assert status["drive"]["state"] == status["gmail"]["state"] == "connected"


def test_tokens_are_sealed_at_rest(g: G) -> None:
    g.reset("drive")
    row = g.connection()
    sealed = bytes(row.refresh_token_sealed)
    assert all(token.encode() not in sealed for token in g.fake.refresh_tokens), (
        "refresh token stored in clear"
    )
    assert row.key_fingerprint and len(row.key_fingerprint) >= 8


def test_refresh_then_revocation_at_google_requires_reconnect(g: G) -> None:
    g.reset("drive")
    google = _app(g).state.google
    tenant = g.db.foundation.tenants["niletech"].id
    first = google.access_token(tenant, "drive")
    g.fake.expire_access_tokens()
    owner_exec(
        g.db, "UPDATE google_connections SET access_token_expires_at = now() - interval '1 s'"
    )
    refreshed = google.access_token(tenant, "drive")
    assert refreshed.token != first.token and refreshed.generation == first.generation
    g.fake.revoke_all(g.email(OPERATOR))
    owner_exec(
        g.db, "UPDATE google_connections SET access_token_expires_at = now() - interval '1 s'"
    )
    with pytest.raises(GoogleUnavailable):
        google.access_token(tenant, "drive")
    assert g.connection().status == "reconnect_required"
    assert g.status(g.token(OPERATOR))["drive"]["state"] == "reconnect"
    assert g.connect("drive") == "connected"
    assert g.connection().status == "active"


def test_disconnect_all_revokes_erases_tokens_and_fences_the_generation(g: G) -> None:
    g.reset("drive", "gmail")
    before = g.connection()
    out = g.disconnect("all")
    assert out["connection_status"] == "disconnected"
    row = g.connection()
    assert row.refresh_token_sealed is None and row.access_token_sealed is None
    assert row.generation == before.generation + 1
    assert row.revocation_status == "revoked"
    assert all(data["revoked"] for data in g.fake.refresh_tokens.values())


def test_disconnecting_one_service_keeps_the_other(g: G) -> None:
    g.reset("drive", "gmail")
    g.disconnect("gmail")
    row = g.connection()
    assert row.status == "active" and row.drive_enabled and not row.gmail_enabled
    status = g.status(g.token(OPERATOR))
    assert status["drive"]["state"] == "connected"
    assert status["gmail"]["state"] == "disabled"


def test_the_callback_query_is_never_logged() -> None:
    import logging

    from app.logging_setup import _QueryRedaction

    record = logging.LogRecord(
        "uvicorn.access",
        logging.INFO,
        __file__,
        1,
        '%s - "%s %s HTTP/%s" %d',
        ("127.0.0.1", "GET", "/connectors/google/callback?code=SECRET&state=S", "1.1", 200),
        None,
    )
    _QueryRedaction().filter(record)
    assert "SECRET" not in record.getMessage()


# -- Drive PDFs ---------------------------------------------------------------------------


def result(g: G, stream: Stream) -> dict[str, Any]:
    value = owner_exec(
        g.db, "SELECT result FROM report_runs WHERE id = :r", {"r": stream.run_id}
    ).scalar_one()
    return dict(value or {})


def said(g: G, stream: Stream) -> str:
    return " ".join(s["text"] for s in result(g, stream).get("answer") or [])


def _citations(g: G, stream: Stream) -> list[dict[str, Any]]:
    return list(result(g, stream).get("citations") or [])


def test_only_pdfs_under_the_allowed_root_are_imported(g: G) -> None:
    g.reset("drive")
    docs = g.synced()
    assert set(docs) == {g.travel, g.expense}
    states = dict(
        owner_exec(
            g.db,
            "SELECT i.name, i.state FROM drive_items i JOIN connector_sources s"
            " ON s.id = i.source_id WHERE s.auth_mode = 'google_oauth'",
        ).all()
    )
    assert states.get("Notes.md") == "unsupported"
    assert "Outside.pdf" not in states
    # Repeating the setup is idempotent: one source.
    g.sync()
    count = owner_exec(
        g.db, "SELECT count(*) FROM connector_sources WHERE auth_mode = 'google_oauth'"
    ).scalar_one()
    assert count == 1


def test_the_drive_sync_route_is_operator_only(g: G) -> None:
    g.reset("drive")
    r = g.client.post(f"{PREFIX}/drive/sync", headers=auth(g.token(FINANCE)))
    assert r.status_code == 403
    g.reset()
    r = g.client.post(f"{PREFIX}/drive/sync", headers=auth(g.token(OPERATOR)))
    assert r.status_code == 409 and r.json()["error"]["code"] == "drive_not_connected"


def test_a_drive_only_answer_cites_the_pdf_and_page(g: G) -> None:
    g.reset("drive")
    docs = g.synced()
    stream = g.ask(FINANCE, CLAIM_Q)
    assert stream.done["outcome"] == "published", stream.raw[-600:]
    assert "14 days" in said(g, stream)
    (cite,) = {(c["document_id"], c.get("page")) for c in _citations(g, stream)}
    assert cite == (docs[g.travel], 2)
    stream = g.ask(FINANCE, RECEIPT_Q)
    assert stream.done["outcome"] == "published", stream.raw[-600:]
    assert "750 EGP" in said(g, stream)
    assert {c["document_id"] for c in _citations(g, stream)} == {docs[g.expense]}
    titles = {c.get("title") for c in _citations(g, stream)}
    assert titles <= {EXPENSE_TITLE, "NileTech Expense Guide.pdf", None}
    assert TRAVEL_TITLE  # referenced for readers of this test


def test_drive_only_never_falls_back_to_other_sources(g: G) -> None:
    g.reset("drive")
    g.synced()
    # A sales question in Drive-only scope is not routed to the sales report: it stays a
    # document question over the connected PDFs (the fake model may still quote one).
    stream = g.ask(FINANCE, Q1)
    run = owner_exec(
        g.db,
        "SELECT kind, source_scope FROM report_runs WHERE id = :r",
        {"r": stream.run_id},
    ).one()
    assert (run.kind, run.source_scope) == ("documents", "drive")
    assert "80,934,385" not in stream.raw and "80934385" not in stream.raw
    drive_docs = set(g.documents().values())
    assert {c["document_id"] for c in _citations(g, stream)} <= drive_docs


def test_an_unanswerable_drive_question_abstains(g: G) -> None:
    g.reset("drive")
    g.synced()
    stream = g.ask(FINANCE, "What is the visitor parking policy at the Cairo office?")
    assert stream.done["outcome"] == "abstained"


CLAIM_AR = "متى يجب تقديم مطالبات مصروفات السفر؟"


def test_an_arabic_drive_question_is_searched_in_english(
    g: G, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Drive-only skips routing, not translation: Arabic words never match English PDFs."""

    g.reset("drive")
    g.synced()
    fake = FakeModelClient({"translate": [json.dumps({"english": CLAIM_Q})]})
    monkeypatch.setattr(_app(g).state, "model", fake)
    stream = g.ask(FINANCE, CLAIM_AR)
    assert [purpose for purpose, _ in fake.calls] == ["translate"]  # no routing call
    run = owner_exec(
        g.db,
        "SELECT question, kind, source_scope FROM report_runs WHERE id = :r",
        {"r": stream.run_id},
    ).one()
    assert (run.question, run.kind, run.source_scope) == (CLAIM_Q, "documents", "drive")
    steps = (
        owner_exec(
            g.db,
            "SELECT payload->>'step' FROM report_run_events WHERE run_id = :r"
            " AND event_type = 'status'",
            {"r": stream.run_id},
        )
        .scalars()
        .all()
    )
    assert "translation" in steps  # so the answer goes back in Arabic


def test_an_untranslatable_drive_question_asks_to_rephrase(
    g: G, monkeypatch: pytest.MonkeyPatch
) -> None:
    g.reset("drive")
    g.synced()
    fake = FakeModelClient({"translate": ["not json"]})
    monkeypatch.setattr(_app(g).state, "model", fake)
    stream = g.ask(FINANCE, CLAIM_AR)
    assert stream.run_id is None, stream.raw[-400:]
    assert stream.done["handler"] == "clarify" and "rephrase" in stream.raw


def test_a_user_without_drive_access_gets_nothing(g: G) -> None:
    g.reset("drive")
    g.synced()
    stream = g.ask(SALES, CLAIM_Q)
    assert stream.done["outcome"] == "abstained"
    assert "14 days" not in stream.raw


def test_disconnecting_drive_denies_content_at_once_and_a_new_sync_restores_it(g: G) -> None:
    g.reset("drive")
    g.synced()
    assert g.ask(FINANCE, CLAIM_Q).done["outcome"] == "published"
    g.disconnect("drive")
    denied = g.ask(FINANCE, CLAIM_Q)
    assert denied.done["outcome"] == "abstained" and "14 days" not in denied.raw
    assert g.connect("drive") == "connected"
    assert g.ask(FINANCE, CLAIM_Q).done["outcome"] == "abstained"  # not verified yet
    g.synced()
    assert g.ask(FINANCE, CLAIM_Q).done["outcome"] == "published"


def test_edit_remove_unshare_and_restore_follow_drive(g: G) -> None:
    g.reset("drive")
    docs = g.synced()
    travel = docs[g.travel]
    file = g.fake.files[g.travel]

    def cites_travel(ref: str) -> bool:
        stream = g.ask(ref, CLAIM_Q)
        return any(c["document_id"] == travel for c in _citations(g, stream))

    try:
        g.fake.edit(g.travel, text_pdf(travel_pages(21)))
        g.synced()
        stream = g.ask(FINANCE, CLAIM_Q)
        assert "21 days" in said(g, stream)
        assert "14 days" not in stream.raw
        # Sharing removed for the finance reader: the travel PDF is no longer cited.
        file.readers = [e for e in file.readers if e != g.email(FINANCE)]
        g.synced()
        assert not cites_travel(FINANCE) and cites_travel(OPERATOR)
        # Moved out of the root: removed for everyone.
        file.readers.append(g.email(FINANCE))
        file.parents = ["elsewhere"]
        g.synced()
        assert g.travel not in g.documents()
        assert not cites_travel(OPERATOR)
    finally:
        file.parents = [ROOT]
        if g.email(FINANCE) not in file.readers:
            file.readers.append(g.email(FINANCE))
        g.fake.edit(g.travel, text_pdf(travel_pages(14)))
    g.synced()
    assert "14 days" in said(g, g.ask(FINANCE, CLAIM_Q))


def test_stale_permissions_deny_drive_answers(g: G) -> None:
    g.reset("drive")
    g.synced()
    owner_exec(
        g.db,
        "UPDATE connector_sources SET last_verified_sync_at = now() - interval '30 days'"
        " WHERE auth_mode = 'google_oauth'",
    )
    try:
        assert g.ask(FINANCE, CLAIM_Q).done["outcome"] == "abstained"
    finally:
        g.synced()


def test_a_sync_that_outlives_a_reconnect_is_superseded(g: G) -> None:
    g.reset("drive")
    g.synced()
    sync = _app(g).state.drive_sync
    real = sync.oauth_clients

    def reconnect_mid_run(tenant_id: Any) -> Any:
        client, generation = real(tenant_id)
        g.disconnect("all")
        assert g.connect("drive") == "connected"
        return client, generation

    sync.oauth_clients = reconnect_mid_run
    try:
        outcome = g.sync()
    finally:
        sync.oauth_clients = real
    assert outcome["status"] != "succeeded"
    row = owner_exec(
        g.db,
        "SELECT permissions_current, connection_generation FROM connector_sources"
        " WHERE auth_mode = 'google_oauth'",
    ).one()
    assert row.connection_generation != g.connection().generation or not row.permissions_current
    assert g.ask(FINANCE, CLAIM_Q).done["outcome"] == "abstained"
    g.synced()


# -- Gmail delivery of an approved report -------------------------------------------------


def _draft(
    client: TestClient, token: str, run_id: str, to: str, provider: str = "gmail"
) -> httpx2.Response:
    return client.post(
        "/api/v1/actions/email-drafts",
        json={"source_run_id": run_id, "recipient_user_id": to, "provider": provider},
        headers=auth(token),
    )


def _approve(client: TestClient, token: str, draft: dict[str, Any]) -> str:
    r = client.post(
        f"/api/v1/actions/email-drafts/{draft['action_id']}/approve",
        json={"version": draft["version"], "draft_sha256": draft["draft_sha256"]},
        headers=auth(token),
    )
    assert r.status_code == 200, r.text
    return str(r.json()["approval_token"])


def _send(client: TestClient, token: str, draft: dict[str, Any], approval: str) -> httpx2.Response:
    return client.post(
        f"/api/v1/actions/email-drafts/{draft['action_id']}/send",
        json={
            "version": draft["version"],
            "draft_sha256": draft["draft_sha256"],
            "approval_token": approval,
        },
        headers=auth(token),
    )


def _outbox(g: G, action_id: str) -> Any:
    rows = owner_exec(g.db, "SELECT * FROM email_outbox WHERE action_id = :a", {"a": action_id})
    found = rows.all()
    return found[0] if found else None


def _wait(g: G, action_id: str, statuses: set[str], timeout: float = 15) -> Any:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        row = _outbox(g, action_id)
        if row is not None and row.status in statuses:
            return row
        time.sleep(0.05)
    raise AssertionError(f"outbox never reached {statuses}: {_outbox(g, action_id)}")


def _report_draft(g: G, client: TestClient | None = None) -> tuple[str, dict[str, Any]]:
    c = client or g.client
    token = login(c, g.db, OPERATOR)
    stream = ask(c, token, Q1)
    assert stream.done["outcome"] == "published", stream.raw[-400:]
    r = _draft(c, token, str(stream.run_id), g.uid(FINANCE))
    assert r.status_code == 201, r.text
    return token, dict(r.json())


def _sent_for(g: G, before: int) -> list[EmailMessage]:
    return [m.parsed() for m in g.fake.sent[before:]]


def test_an_approved_report_goes_through_gmail_once_with_the_exact_pdf(g: G) -> None:
    g.reset("gmail")
    token, draft = _report_draft(g)
    assert draft["provider"] == "gmail" and draft["sender"] == g.email(OPERATOR)
    attachment = g.client.get(
        f"/api/v1/actions/email-drafts/{draft['action_id']}/attachment", headers=auth(token)
    )
    assert attachment.status_code == 200
    before = len(g.fake.sent)
    r = _send(g.client, token, draft, _approve(g.client, token, draft))
    assert r.status_code in (200, 202), r.text
    row = _wait(g, draft["action_id"], {"delivered"})
    assert row.provider == "gmail" and row.status_reason == "gmail_accepted"
    (message,) = _sent_for(g, before)
    assert row.provider_message_id == g.fake.sent[-1].id
    assert message["From"].addresses[0].addr_spec == g.email(OPERATOR)
    assert [a.addr_spec for a in message["To"].addresses] == [g.email(FINANCE)]
    assert g.fake.sent[-1].account == g.email(OPERATOR)
    (part,) = [p for p in message.iter_attachments() if p.get_content_type() == "application/pdf"]
    content = part.get_content()
    assert hashlib.sha256(content).hexdigest() == draft["attachment"]["sha256"]
    assert content == attachment.content
    # A repeat click with the same approval is refused; nothing else is sent.
    again = _send(g.client, token, draft, "x" * 43)
    assert again.status_code >= 400
    delivery = _app(g).state.email_delivery
    assert delivery.deliver(row.execution_key, row.tenant_id) != "delivered"
    assert len(g.fake.sent) == before + 1


def test_concurrent_dispatch_sends_once(g: G) -> None:
    g.reset("gmail")
    token, draft = _report_draft(g)
    state = _app(g).state
    delivery = state.email_delivery
    dispatch, state.actions.dispatch = state.actions.dispatch, None
    before = len(g.fake.sent)
    try:
        r = _send(g.client, token, draft, _approve(g.client, token, draft))
        assert r.status_code == 202, r.text
        row = _outbox(g, draft["action_id"])
        with ThreadPoolExecutor(4) as pool:
            outcomes = list(
                pool.map(lambda _: delivery.deliver(row.execution_key, row.tenant_id), range(4))
            )
    finally:
        state.actions.dispatch = dispatch
    assert outcomes.count("delivered") == 1, outcomes
    assert len(g.fake.sent) == before + 1


def test_the_kill_switch_stops_approval_and_sending_but_keeps_drafts(g: G) -> None:
    g.reset("gmail")
    off = g.build(GMAIL_LIVE_SEND_ENABLED=False)
    token, draft = _report_draft(g, off)  # drafts can still be prepared and reviewed
    before = len(g.fake.sent)
    r = off.post(
        f"/api/v1/actions/email-drafts/{draft['action_id']}/approve",
        json={"version": draft["version"], "draft_sha256": draft["draft_sha256"]},
        headers=auth(token),
    )
    g.denied(r, "gmail_live_send_disabled")
    # Approved while sending was on, then switched off before the send: refused too.
    approval = _approve(g.client, token, draft)
    g.denied(_send(off, token, draft, approval), "gmail_live_send_disabled")
    assert _outbox(g, draft["action_id"]) is None and len(g.fake.sent) == before
    assert g.status(token, off)["gmail"]["can_send"] is False


def test_a_recipient_outside_the_allowlist_is_refused(g: G) -> None:
    g.reset("gmail")
    token = g.token(OPERATOR)
    stream = ask(g.client, token, Q1)
    # An active, authorized finance user who is simply not on GMAIL_DEMO_RECIPIENTS.
    uid = g.uid("niletech/inactive-reader")
    owner_exec(g.db, "UPDATE users SET status = 'active' WHERE id = :u", {"u": uid})
    try:
        g.denied(_draft(g.client, token, str(stream.run_id), uid), "recipient_not_allowlisted")
        assert _draft(g.client, token, str(stream.run_id), uid, "draft").status_code == 201
    finally:
        owner_exec(g.db, "UPDATE users SET status = 'inactive' WHERE id = :u", {"u": uid})


def test_only_the_bound_sender_can_use_gmail(g: G) -> None:
    g.reset("gmail")
    token = g.token(FINANCE)
    stream = ask(g.client, token, Q1)
    r = _draft(g.client, token, str(stream.run_id), g.uid(FINANCE))
    g.denied(r, "gmail_sender_not_authorized")
    # An omitted provider cannot authorize Gmail delivery.
    draft = g.client.post(
        "/api/v1/actions/email-drafts",
        headers=auth(token),
        json={"source_run_id": str(stream.run_id), "recipient_user_id": g.uid(FINANCE)},
    ).json()
    assert draft["provider"] == "draft"
    g.denied(
        g.client.post(
            f"/api/v1/actions/email-drafts/{draft['action_id']}/approve",
            headers=auth(token),
            json={"version": draft["version"], "draft_sha256": draft["draft_sha256"]},
        ),
        "connector_disabled",
    )
    assert _outbox(g, draft["action_id"]) is None
    assert _draft(g.client, token, str(stream.run_id), g.uid(FINANCE), "mailpit").status_code == 422


def test_gmail_disconnected_or_reconnected_blocks_an_approved_draft(g: G) -> None:
    g.reset("gmail")
    token, draft = _report_draft(g)
    approval = _approve(g.client, token, draft)
    g.disconnect("all")
    assert g.connect("gmail") == "connected"  # same account, new generation
    r = _send(g.client, token, draft, approval)
    g.denied(r, "gmail_sender_changed")


def test_a_timeout_is_uncertain_and_never_resent(g: G) -> None:
    g.reset("gmail")
    token, draft = _report_draft(g)
    before = len(g.fake.sent)
    g.fake.send_faults.append("timeout_after_accept")
    _send(g.client, token, draft, _approve(g.client, token, draft))
    row = _wait(g, draft["action_id"], {"uncertain"})
    assert row.status_reason == "gmail_ambiguous"
    assert len(g.fake.sent) == before + 1  # Google did accept it
    delivery = _app(g).state.email_delivery
    delivery.deliver(row.execution_key, row.tenant_id)
    delivery.reconcile(row.execution_key, row.tenant_id)
    row = _outbox(g, draft["action_id"])
    assert row.status == "uncertain" and row.status_reason == "gmail_outcome_unknown"
    assert len(g.fake.sent) == before + 1


@pytest.mark.parametrize("fault", ["null_id", "numeric_id", "empty_id", "no_id"])
def test_an_accepted_send_without_a_valid_id_is_uncertain_and_never_resent(
    g: G, fault: str
) -> None:
    g.reset("gmail")
    token, draft = _report_draft(g)
    before = len(g.fake.sent)
    g.fake.send_faults.append(fault)
    _send(g.client, token, draft, _approve(g.client, token, draft))
    row = _wait(g, draft["action_id"], {"uncertain"})
    assert row.status_reason == "gmail_ambiguous" and row.provider_message_id is None
    assert len(g.fake.sent) == before + 1  # Google did take it
    delivery = _app(g).state.email_delivery
    assert delivery.deliver(row.execution_key, row.tenant_id) != "delivered"
    delivery.reconcile(row.execution_key, row.tenant_id)
    assert _outbox(g, draft["action_id"]).status == "uncertain"
    assert len(g.fake.sent) == before + 1  # never sent a second time


def test_a_refused_connection_is_retried_and_sent_once(g: G) -> None:
    g.reset("gmail")
    token, draft = _report_draft(g)
    before = len(g.fake.sent)
    g.fake.send_faults.append("connect")
    _send(g.client, token, draft, _approve(g.client, token, draft))
    deadline = time.monotonic() + 10
    while _outbox(g, draft["action_id"]).attempts < 1 and time.monotonic() < deadline:
        time.sleep(0.05)
    row = _wait(g, draft["action_id"], {"pending"})
    assert row.status_reason == "not_sent_retry" and row.attempts == 1
    assert len(g.fake.sent) == before
    assert _app(g).state.action_worker.tick()["deliver"] == ["delivered"]
    assert _outbox(g, draft["action_id"]).status == "delivered"
    assert len(g.fake.sent) == before + 1


def test_rejected_credentials_block_the_send_and_ask_to_reconnect(g: G) -> None:
    g.reset("gmail")
    token, draft = _report_draft(g)
    before = len(g.fake.sent)
    g.fake.send_faults.append("401")
    _send(g.client, token, draft, _approve(g.client, token, draft))
    row = _wait(g, draft["action_id"], {"blocked", "failed"})
    assert row.status_reason == "gmail_auth_failed"
    assert len(g.fake.sent) == before
    assert g.connection().status == "reconnect_required"


def test_gmail_never_falls_back_after_disconnect(g: G) -> None:
    g.reset("gmail")
    token, draft = _report_draft(g)
    approval = _approve(g.client, token, draft)
    g.disconnect("gmail")
    r = _send(g.client, token, draft, approval)
    g.denied(r, "gmail_not_connected")
    assert _outbox(g, draft["action_id"]) is None


def test_the_provider_of_a_queued_row_cannot_change(g: G) -> None:
    g.reset("gmail")
    token, draft = _report_draft(g)
    _send(g.client, token, draft, _approve(g.client, token, draft))
    _wait(g, draft["action_id"], {"delivered"})
    with pytest.raises(Exception, match="provider"):
        owner_exec(
            g.db,
            "UPDATE email_outbox SET provider = 'mailpit' WHERE action_id = :a",
            {"a": draft["action_id"]},
        )


# -- emailing a cited Drive answer ---------------------------------------------------------


def _drive_answer_draft(g: G) -> tuple[str, dict[str, Any]]:
    token = g.token(OPERATOR)
    stream = ask(g.client, token, CLAIM_Q, sources="drive")
    assert stream.done["outcome"] == "published", stream.raw[-400:]
    r = _draft(g.client, token, str(stream.run_id), g.uid(FINANCE))
    assert r.status_code == 201, r.text
    return token, dict(r.json())


def test_a_cited_drive_answer_is_emailed_with_its_sources(g: G) -> None:
    g.reset("drive", "gmail")
    g.synced()
    token, draft = _drive_answer_draft(g)
    assert draft["source_kind"] == "drive_answer"
    assert "14 days" in draft["body"] and "Sources:" in draft["body"]
    assert re.search(r"page 2", draft["body"], re.IGNORECASE)
    before = len(g.fake.sent)
    _send(g.client, token, draft, _approve(g.client, token, draft))
    _wait(g, draft["action_id"], {"delivered"})
    (message,) = _sent_for(g, before)
    part = message.get_body(("plain",))
    assert part is not None
    body = part.get_content()
    assert "14 days" in body and "Sources:" in body


def test_a_changed_pdf_blocks_the_old_drive_answer_draft(g: G) -> None:
    g.reset("drive", "gmail")
    g.synced()
    token, draft = _drive_answer_draft(g)
    approval = _approve(g.client, token, draft)
    g.fake.edit(g.travel, text_pdf(travel_pages(21)))
    try:
        g.synced()
        r = _send(g.client, token, draft, approval)
        g.denied(r, "evidence_changed")
        fresh = g.ask(OPERATOR, CLAIM_Q)
        assert "21 days" in said(g, fresh)
    finally:
        g.fake.edit(g.travel, text_pdf(travel_pages(14)))
        g.synced()


def test_a_recipient_who_loses_drive_access_is_refused(g: G) -> None:
    g.reset("drive", "gmail")
    g.synced()
    token, draft = _drive_answer_draft(g)
    approval = _approve(g.client, token, draft)
    file = g.fake.files[g.travel]
    file.readers = [e for e in file.readers if e != g.email(FINANCE)]
    try:
        g.synced()
        r = _send(g.client, token, draft, approval)
        g.denied(r, "recipient_not_authorized")
    finally:
        file.readers.append(g.email(FINANCE))
        g.synced()


def test_a_company_answer_cannot_be_sent_as_a_drive_answer(g: G) -> None:
    g.reset("drive", "gmail")
    g.synced()
    token = g.token(OPERATOR)
    stream = ask(g.client, token, CLAIM_Q, sources="company", mode="documents")
    if stream.done["outcome"] != "published":
        pytest.skip("no company-scope answer to compare")
    r = _draft(g.client, token, str(stream.run_id), g.uid(FINANCE))
    g.denied(r, "unsupported_source")


# -- provisioning ---------------------------------------------------------------------------


def test_demo_users_are_added_once_and_existing_users_are_never_changed(g: G) -> None:
    from app.google.demo import provision_demo_users

    operator, recipient = "Demo.Owner@Example.test", "demo.recipient@example.test"
    done, passwords = provision_demo_users(
        g.db.owner_engine,
        "niletech",
        operator,
        [recipient, g.email(FINANCE)],
        g.email(FINANCE),
        department="finance",
        manager=recipient,
    )
    assert [(d.email, d.role, d.created) for d in done] == [
        ("demo.owner@example.test", "operator", True),
        ("demo.recipient@example.test", "recipient", True),
        (g.email(FINANCE), "recipient", False),
        ("demo.recipient@example.test", "manager", False),
    ]
    assert set(passwords) == {"demo.owner@example.test", "demo.recipient@example.test"}
    grants = owner_exec(
        g.db,
        "SELECT rc.capability, ur.scope_department FROM users u"
        " JOIN user_roles ur ON ur.user_id = u.id"
        " JOIN role_capabilities rc ON rc.role_id = ur.role_id WHERE u.email = :e",
        {"e": "demo.owner@example.test"},
    ).all()
    caps = {(c, d) for c, d in grants}
    # Only what connecting and setting up the folder need: no user administration or audit.
    assert ("tenant.config", None) in caps and ("resource.admin", "finance") in caps
    assert not {c for c, _ in caps} & {"identity.admin", "audit.read"}
    assert ("resource.admin", None) not in caps
    manager = owner_exec(
        g.db,
        "SELECT m.email FROM users u JOIN users m ON m.id = u.manager_user_id WHERE u.email = :e",
        {"e": "demo.owner@example.test"},
    ).scalar_one()
    assert manager == recipient
    again, new = provision_demo_users(
        g.db.owner_engine, "niletech", operator, [recipient], g.email(FINANCE)
    )
    assert new == {} and not any(d.created for d in again)
    assert "can be the operator" in again[0].note
    connectors = owner_exec(
        g.db,
        "SELECT enabled_connectors FROM tenant_settings s JOIN tenants t ON t.id = s.tenant_id"
        " WHERE t.slug = 'niletech'",
    ).scalar_one()
    assert {"google_drive", "gmail", "upload"} <= set(connectors)

    # The provisioned operator, with only those roles, connects Drive and sets up the folder.
    if g.live() is not None:
        g.disconnect("all")
    g.fake.add_account("demo.owner@example.test")
    client = g.build(GOOGLE_DEMO_ACCOUNT="demo.owner@example.test")
    r = client.post(
        "/api/v1/auth/login",
        json={
            "tenant": "niletech",
            "email": "demo.owner@example.test",
            "password": passwords["demo.owner@example.test"],
        },
    )
    assert r.status_code == 200, r.text
    token = r.json()["access_token"]
    r = client.post(f"{PREFIX}/start", json={"service": "drive"}, headers=auth(token))
    assert r.status_code == 200, r.text
    redirect = g.fake.authorize(r.json()["authorization_url"], account="demo.owner@example.test")
    assert "Reference: connected" in client.get(redirect.removeprefix("http://localhost:8000")).text
    r = client.post(f"{PREFIX}/drive/sync", headers=auth(token))
    assert r.status_code == 202, r.text
    r = client.post(f"{PREFIX}/disconnect", json={"service": "all"}, headers=auth(token))
    assert r.status_code == 200, r.text


def _users_and_roles(g: G) -> list[int]:
    return [
        int(owner_exec(g.db, f"SELECT count(*) FROM {t}").scalar_one())  # noqa: S608 - fixed
        for t in ("users", "user_roles", "role_capabilities")
    ]


def test_an_administrator_cannot_be_the_template_for_demo_users(g: G) -> None:
    from app.google.demo import provision_demo_users

    admin = owner_exec(
        g.db,
        "SELECT u.email FROM users u JOIN user_roles ur ON ur.user_id = u.id"
        " JOIN role_capabilities rc ON rc.role_id = ur.role_id JOIN tenants t"
        " ON t.id = u.tenant_id WHERE t.slug = 'niletech' AND rc.capability = 'identity.admin'"
        " LIMIT 1",
    ).scalar_one()
    before = _users_and_roles(g)
    with pytest.raises(ValueError, match="administrative capabilities"):
        provision_demo_users(
            g.db.owner_engine, "niletech", "x.op@example.test", ["x.rcpt@example.test"], admin
        )
    assert _users_and_roles(g) == before


def test_a_widened_operator_role_is_refused_not_reused(g: G) -> None:
    from app.google.demo import provision_demo_users

    tenant = g.db.foundation.tenants["niletech"].id
    role = owner_exec(
        g.db,
        "INSERT INTO roles (tenant_id, key, name) VALUES (:t, 'google_operator', 'Widened')"
        " ON CONFLICT (tenant_id, key) DO UPDATE SET name = EXCLUDED.name RETURNING id",
        {"t": tenant},
    ).scalar_one()
    owner_exec(
        g.db,
        "INSERT INTO role_capabilities (tenant_id, role_id, capability)"
        " VALUES (:t, :r, 'identity.admin') ON CONFLICT DO NOTHING",
        {"t": tenant, "r": role},
    )
    before = _users_and_roles(g)
    try:
        with pytest.raises(ValueError, match="other capabilities"):
            provision_demo_users(
                g.db.owner_engine, "niletech", "y.op@example.test", [], g.email(FINANCE)
            )
        assert _users_and_roles(g) == before  # nothing created, the role not widened further
    finally:
        owner_exec(
            g.db,
            "DELETE FROM role_capabilities WHERE role_id = :r AND capability = 'identity.admin'",
            {"r": role},
        )


def test_demo_users_need_a_department(g: G) -> None:
    from app.google.demo import provision_demo_users

    before = _users_and_roles(g)
    with pytest.raises(ValueError, match="department"):
        provision_demo_users(
            g.db.owner_engine, "niletech", "z.op@example.test", [], g.email(FINANCE), department=" "
        )
    assert _users_and_roles(g) == before


# -- The allowed Drive root is enforced at every authorization point --------------------


@pytest.mark.parametrize("new_root", ["otherRootFolder01", None])
def test_changing_the_allowed_root_denies_indexed_documents_before_any_sync(
    g: G, new_root: str | None
) -> None:
    """Changing or clearing GOOGLE_DRIVE_ALLOWED_ROOT takes effect at the next authorization
    point (search, reopening a citation, approval, delivery), with no new sync in between."""

    g.reset("drive", "gmail")
    g.synced()
    state = _app(g).state
    token = g.token(OPERATOR)
    stream = ask(g.client, token, CLAIM_Q, sources="drive")
    assert stream.done["outcome"] == "published", stream.raw[-400:]
    run, cid = str(stream.run_id), _citations(g, stream)[0]["citation_id"]
    reopen = f"/api/v1/runs/{run}/citations/{cid}"
    assert g.client.get(reopen, headers=auth(token)).status_code == 200
    pending = _draft(g.client, token, run, g.uid(FINANCE))
    assert pending.status_code == 201, pending.text
    queued = _draft(g.client, token, run, g.uid(FINANCE))
    assert queued.status_code == 201, queued.text
    dispatch, state.actions.dispatch = state.actions.dispatch, None
    try:  # approved and handed to the outbox, but not delivered yet
        q = dict(queued.json())
        sent = _send(g.client, token, q, _approve(g.client, token, q))
        assert sent.status_code == 202, sent.text
    finally:
        state.actions.dispatch = dispatch
    row = _outbox(g, q["action_id"])
    assert row.status == "pending"
    syncs = owner_exec(g.db, "SELECT count(*) FROM connector_sync_runs").scalar_one()
    before = len(g.fake.sent)

    moved = g.build(GOOGLE_DRIVE_ALLOWED_ROOT=new_root)
    moved_app = moved.app
    assert isinstance(moved_app, FastAPI)
    op, reader = login(moved, g.db, OPERATOR), login(moved, g.db, FINANCE)
    for who in (op, reader):  # retrieval
        denied = ask(moved, who, CLAIM_Q, sources="drive")
        assert denied.done["outcome"] == "abstained" and "14 days" not in denied.raw
    assert moved.get(reopen, headers=auth(op)).status_code != 200  # reopening
    p = dict(pending.json())
    approve = moved.post(  # approval
        f"/api/v1/actions/email-drafts/{p['action_id']}/approve",
        json={"version": p["version"], "draft_sha256": p["draft_sha256"]},
        headers=auth(op),
    )
    assert approve.status_code >= 400, approve.text
    delivery = moved_app.state.email_delivery  # delivery of the already approved one
    assert delivery.deliver(row.execution_key, row.tenant_id) != "delivered"
    assert _outbox(g, q["action_id"]).status != "delivered"
    assert len(g.fake.sent) == before
    # Nothing was synced or deleted: the old root's content is only denied, not lost.
    after = owner_exec(g.db, "SELECT count(*) FROM connector_sync_runs").scalar_one()
    assert after == syncs
    back = g.build()
    assert ask(back, login(back, g.db, FINANCE), CLAIM_Q, sources="drive").done["outcome"] == (
        "published"
    )


# -- A disconnect makes every earlier sign-in stale -------------------------------------


def _pending_redirect(g: G, service: str) -> str:
    r = g.start(g.token(OPERATOR), service)
    assert r.status_code == 200, r.text
    return g.fake.authorize(r.json()["authorization_url"], account=g.email(OPERATOR))


def _code_of(redirect: str) -> str:
    found = re.search(r"[?&]code=([^&]+)", redirect)
    assert found, redirect
    return found.group(1)


def test_a_full_disconnect_expires_a_pending_sign_in(g: G) -> None:
    g.reset("drive")
    redirect = _pending_redirect(g, "gmail")  # consented at Google, callback not back yet
    g.disconnect("all")
    expired = owner_exec(
        g.db, "SELECT status, error_code FROM google_oauth_requests ORDER BY created_at DESC"
    ).first()
    assert expired is not None and (expired.status, expired.error_code) == (
        "expired",
        "disconnected",
    )
    assert g.finish(redirect) == "invalid_state"
    assert g.live() is None
    assert not g.fake.codes[_code_of(redirect)]["used"]  # never exchanged


def test_a_stale_callback_cannot_restore_a_disconnected_connection(g: G) -> None:
    """Even a request that is still pending (for example one written while the disconnect
    ran) is bound to the generation it started under."""

    g.reset("drive")
    generation = g.connection().generation
    redirect = _pending_redirect(g, "gmail")
    g.disconnect("all")
    owner_exec(  # simulate the request surviving the disconnect
        g.db,
        "UPDATE google_oauth_requests SET status = 'pending', error_code = NULL,"
        " finished_at = NULL WHERE error_code = 'disconnected'",
    )
    assert g.finish(redirect) == "superseded"
    row = g.connection()
    assert row.status == "disconnected" and row.generation == generation + 1
    assert row.refresh_token_sealed is None and not row.gmail_enabled
    assert not g.fake.codes[_code_of(redirect)]["used"]


def test_a_callback_racing_a_disconnect_never_leaves_google_connected(g: G) -> None:
    for _ in range(3):
        g.reset("drive")
        redirect = _pending_redirect(g, "gmail")
        path = redirect.removeprefix("http://localhost:8000")
        token = g.token(OPERATOR)
        with ThreadPoolExecutor(2) as pool:
            done = pool.submit(g.client.get, path)
            off = pool.submit(
                g.client.post,
                f"{PREFIX}/disconnect",
                json={"service": "all"},
                headers=auth(token),
            )
            assert done.result().status_code in (200, 400, 409)
            assert off.result().status_code == 200
        row = g.connection()
        assert row.status == "disconnected" and row.refresh_token_sealed is None


# -- Scopes: an explicit allowlist, and the current grant only --------------------------

FULL_DRIVE = "https://www.googleapis.com/auth/drive"


def _tenant_id(g: G) -> Any:
    return g.db.foundation.tenants["niletech"].id


def _expire_access_token(g: G) -> None:
    owner_exec(
        g.db,
        "UPDATE google_connections SET access_token_expires_at = now() - interval '1 hour'",
    )


@pytest.mark.parametrize(
    "extra", [FULL_DRIVE, "profile", "https://www.googleapis.com/auth/gmail.readonly"]
)
def test_a_grant_with_any_scope_outside_the_allowlist_is_refused_and_revoked(
    g: G, extra: str
) -> None:
    g.reset()
    g.fake.extra_scopes = {extra}
    revoked = sum(1 for t in g.fake.refresh_tokens.values() if t["revoked"])
    assert g.connect("drive") == "unexpected_scope"
    assert g.live() is None
    assert sum(1 for t in g.fake.refresh_tokens.values() if t["revoked"]) == revoked + 1


def test_canonical_identity_scopes_are_stored_not_the_request_aliases(g: G) -> None:
    g.reset("drive")
    stored = set(g.connection().granted_scopes)
    assert stored == {"openid", "https://www.googleapis.com/auth/userinfo.email", DRIVE_SCOPE}


def test_a_scope_removed_at_google_is_dropped_at_the_next_refresh(g: G) -> None:
    g.reset("drive", "gmail")
    google = _app(g).state.google
    g.fake.accounts[g.email(OPERATOR)].granted.discard(GMAIL_SCOPE)  # removed at Google
    _expire_access_token(g)
    assert google.access_token(_tenant_id(g), "drive").token  # drive still works
    row = g.connection()
    assert GMAIL_SCOPE not in row.granted_scopes and not row.gmail_enabled and row.drive_enabled
    with pytest.raises(GoogleUnavailable):
        google.access_token(_tenant_id(g), "gmail")


def test_reconnecting_keeps_only_what_google_now_grants(g: G) -> None:
    g.reset("drive", "gmail")
    g.fake.accounts[g.email(OPERATOR)].granted.discard(GMAIL_SCOPE)
    assert g.connect("drive") == "connected"
    row = g.connection()
    assert GMAIL_SCOPE not in row.granted_scopes and not row.gmail_enabled


def test_a_refresh_reporting_a_broader_scope_disables_the_connection(g: G) -> None:
    g.reset("drive")
    google = _app(g).state.google
    g.fake.extra_scopes = {FULL_DRIVE}
    _expire_access_token(g)
    with pytest.raises(GoogleUnavailable):
        google.access_token(_tenant_id(g), "drive")
    row = g.connection()
    assert row.status == "reconnect_required" and row.last_error_code == "unexpected_scope"
    assert row.refresh_token_sealed is None and row.access_token_sealed is None
    assert list(row.granted_scopes) == [] and not row.drive_enabled


def test_a_refresh_without_scopes_is_not_used_and_changes_nothing(g: G) -> None:
    g.reset("drive")
    google = _app(g).state.google
    g.fake.refresh_without_scope = True
    _expire_access_token(g)
    before = g.connection()
    with pytest.raises(GoogleUnavailable) as exc:
        google.access_token(_tenant_id(g), "drive")
    assert exc.value.code == "scope_not_reported"
    after = g.connection()
    assert (after.status, after.granted_scopes, after.access_token_sealed) == (
        before.status,
        before.granted_scopes,
        before.access_token_sealed,
    )


def test_personal_gmail_isolated_senders_and_recipients(g: G, tmp_path: Path) -> None:
    from app.security.google_accounts import ACCOUNT_KEYS

    mapping = {key: f"{key}@example.test" for key in ACCOUNT_KEYS}
    (tmp_path / "accounts.json").write_text(json.dumps(mapping))
    g.reset()
    client = g.build(
        GOOGLE_SIGNIN_CLIENT_FILE=str(tmp_path / "client.json"),
        GOOGLE_DEMO_ACCOUNT=mapping["access.admin"],
    )
    h = G(client, g.db, g.fake, g.build)
    users = {OPERATOR: mapping["access.admin"], FINANCE: mapping["finance.reader"]}
    for ref, email in users.items():
        account = h.fake.add_account(email)
        owner_exec(
            h.db,
            "INSERT INTO google_signin_identities VALUES (:t,:u,:s)",
            {"t": h.db.foundation.tenants["niletech"].id, "u": h.uid(ref), "s": account.subject},
        )
    tokens = {ref: h.token(ref) for ref in users}

    def connect(ref: str, account: str) -> str:
        r = h.start(tokens[ref], "gmail")
        assert r.status_code == 200, r.text
        return h.finish(
            h.fake.authorize(r.json()["authorization_url"], account=account, decision="allow")
        )

    assert connect(FINANCE, users[OPERATOR]) == "account_mismatch"
    assert h.start(tokens[FINANCE], "drive").status_code == 403
    assert h.connect("drive", account=users[OPERATOR]) == "connected"
    assert h.status(tokens[OPERATOR])["can_manage"]
    assert not h.status(tokens[FINANCE])["can_manage"]
    _check_mapped_file_permissions(h, mapping)
    for ref, email in users.items():
        status = h.status(tokens[ref])["gmail"]
        assert status["can_manage"] and not status["can_send"]
        assert connect(ref, email) == "connected"
    for ref, to in ((OPERATOR, FINANCE), (FINANCE, OPERATOR)):
        token = tokens[ref]
        status = h.status(token)["gmail"]
        assert status["can_send"] and status["sender"] == users[ref]
        assert users[ref] not in status["allowed_recipients"]
        run = str(ask(client, token, Q1).run_id)
        assert _draft(client, token, run, h.uid(ref)).status_code >= 400
        assert _draft(client, token, run, h.uid("niletech/denied-reader")).status_code >= 400
        response = _draft(client, token, run, h.uid(to))
        assert response.status_code == 201, response.text
        draft = response.json()
        before = len(h.fake.sent)
        assert _send(client, token, draft, _approve(client, token, draft)).status_code in (200, 202)
        _wait(h, draft["action_id"], {"delivered"})
        (msg,) = _sent_for(h, before)
        assert h.fake.sent[-1].account == users[ref]
        assert msg["To"].addresses[0].addr_spec == users[to]
    owner_exec(
        h.db,
        "UPDATE tenant_settings SET enabled_connectors=enabled_connectors || ARRAY['sheets','calendar'] WHERE tenant_id=:t",
        {"t": _tenant_id(h)},
    )
    for name in ("sheets", "calendar"):
        r = h.start(tokens[OPERATOR], name)
        assert (
            h.finish(
                h.fake.authorize(
                    r.json()["authorization_url"], account=users[OPERATOR], decision="allow"
                )
            )
            == "connected"
        )
        assert h.status(tokens[FINANCE])[name]["state"] != "connected"
    h.disconnect("gmail")
    assert h.status(tokens[OPERATOR])["calendar"]["state"] == "connected"
    h.disconnect("calendar")
    h.disconnect("sheets")
    owner_exec(
        h.db,
        "UPDATE tenant_settings SET enabled_connectors=array_remove(array_remove(enabled_connectors,'calendar'),'sheets') WHERE tenant_id=:t",
        {"t": _tenant_id(h)},
    )
    assert not h.status(tokens[OPERATOR])["gmail"]["can_send"]
    assert h.status(tokens[FINANCE])["gmail"]["can_send"]


def _check_mapped_file_permissions(h: G, mapping: dict[str, str]) -> None:
    from app.connectors.drive import DrivePermission
    from app.connectors.sync import resolve_permissions
    from app.db.engine import tenant_transaction

    perms = [
        DrivePermission("user", "reader", mapping["finance.reader"]),
        DrivePermission("user", "reader", h.email(SALES)),
        DrivePermission("anyone", "reader"),
    ]
    with tenant_transaction(_app(h).state.google.engine, _tenant_id(h)) as conn:
        result = resolve_permissions(
            conn, perms, google_users={mapping["finance.reader"]: h.email(FINANCE)}
        )
        assert [str(row[1]) for row in result.grants] == [h.uid(FINANCE)]
        assert not resolve_permissions(conn, perms, google_users={}).grants


def test_mapped_drive_transfer_keeps_original_until_private_files_match(
    g: G, tmp_path: Path
) -> None:
    from app.security.google_accounts import ACCOUNT_KEYS

    g.reset("drive")
    g.synced()
    old = g.connection()
    mapping = {key: f"{key}@transfer.test" for key in ACCOUNT_KEYS}
    (tmp_path / "accounts.json").write_text(json.dumps(mapping))
    admin = g.fake.add_account(mapping["access.admin"])
    owner_exec(
        g.db,
        "INSERT INTO google_signin_identities VALUES (:t,:u,:s) ON CONFLICT (tenant_id,user_id) DO UPDATE SET google_subject=excluded.google_subject",
        {"t": _tenant_id(g), "u": g.uid(OPERATOR), "s": admin.subject},
    )
    new_root = g.fake.folder("Replacement")
    client = g.build(
        GOOGLE_SIGNIN_CLIENT_FILE=str(tmp_path / "client.json"),
        GOOGLE_DEMO_ACCOUNT=admin.email,
        GOOGLE_DRIVE_REPLACE_ROOT=ROOT,
        GOOGLE_DRIVE_ALLOWED_ROOT=new_root,
    )
    h = G(client, g.db, g.fake, g.build)
    assert h.status(h.token(OPERATOR))["drive"]["state"] == "disconnected"
    assert h.connect("drive", account=admin.email) == "drive_transfer_unverified"
    assert h.connection().google_email == old.google_email
    files = [
        f
        for f in g.fake.files.values()
        if ROOT in f.parents and f.mime_type == "application/pdf" and not f.trashed
    ]
    for f in files:
        g.fake.pdf(f.name, f.content, new_root)
    g.fake.files[new_root].anyone_with_link = True
    assert h.connect("drive", account=admin.email) == "drive_transfer_unverified"
    g.fake.files[new_root].anyone_with_link = False
    assert h.connect("drive", account=admin.email) == "connected"
    assert h.connection().generation > old.generation
    assert h.connection().google_email == admin.email
    assert h.status(h.token(OPERATOR))["drive"]["source"] is None
    assert h.sync()["status"] == "succeeded"


def test_workspace_connectors(g: G) -> None:
    from app.google.oauth import BUSY_SCOPE

    # Exercise both Workspace services with mixed-case operator configuration.
    client = g.build(GOOGLE_DEMO_ACCOUNT=g.email(OPERATOR).swapcase())
    g = G(client, g.db, g.fake, g.build)
    g.reset()
    t = g.token(OPERATOR)
    assert g.start(t, "sheets").status_code == 403
    owner_exec(
        g.db,
        "UPDATE tenant_settings SET enabled_connectors=enabled_connectors || ARRAY['sheets','calendar'] WHERE tenant_id=:t",
        {"t": _tenant_id(g)},
    )
    g.fake.issue_scopes = {BUSY_SCOPE}
    assert g.connect("calendar") == "scope_not_granted"
    g.reset("gmail", "sheets", "calendar")
    assert g.status(t)["calendar"]["state"] == "connected"
    data = {"spreadsheet_id": "demoSheet123", "year": 2026, "quarter": 2, "tab": "Targets"}
    url = PREFIX + "/sheets/analyze"
    assert g.client.post(url, json=data, headers=auth(g.token(FINANCE))).status_code == 403
    r = g.client.post(url, json=data, headers=auth(t))
    assert r.status_code == 200, r.text
    assert r.json()["rows"][0]["actual"] is not None, r.text
    g.fake.sheet_rows[1][6] = "unverified"
    assert g.client.post(url, json=data, headers=auth(t)).json()["rows"][0]["actual"] is None
    g.fake.sheet_rows.append(g.fake.sheet_rows[1])
    assert g.client.post(url, json=data, headers=auth(t)).status_code == 422
    g.disconnect("sheets")
    assert g.client.post(url, json=data, headers=auth(t)).status_code == 403
    url = PREFIX + "/calendar/drafts"
    meeting = {
        "summary": "Regional review",
        "day": "2032-05-05",
        "earliest": "10:00",
        "minutes": 30,
        "guests": [g.email(FINANCE)],
    }
    g.fake.busy = [{"start": "2032-05-05T10:00:00+03:00", "end": "2032-05-05T10:30:00+03:00"}]
    r = g.client.post(url, json=meeting, headers=auth(t))
    assert r.status_code == 200, r.text
    assert "T10:30:" in r.json()["event"]["start"]["dateTime"]
    assert not g.fake.events
    approval = url + "/" + r.json()["draft_id"] + "/approve"
    assert g.client.post(approval, headers=auth(g.token(OPERATOR))).status_code == 409
    g.fake.busy[0]["end"] = "2032-05-05T11:00:00+03:00"
    assert g.client.post(approval, headers=auth(t)).status_code == 409
    g.fake.busy = []
    check = approval.removesuffix("approve") + "check"
    assert g.client.post(check, headers=auth(t)).status_code == 409
    assert not g.fake.events
    insert = "POST /calendars/primary/events"
    assert insert not in g.fake.calls
    failed = g.client.post(url, json=meeting, headers=auth(t))
    failed_url = url + "/" + failed.json()["draft_id"]
    g.fake.fail_event_before_store = True
    assert g.client.post(failed_url + "/approve", headers=auth(t)).status_code == 502
    for action in ("/check", "/approve"):
        response = g.client.post(failed_url + action, headers=auth(t))
        assert response.status_code == 409, response.text
        assert response.json()["error"]["code"] == "not_created"
        assert not g.fake.events

    assert g.fake.calls.count(insert) == 1
    g.fake.lose_event_response = True
    assert g.client.post(approval, headers=auth(t)).status_code == 502
    assert g.client.post(check, headers=auth(t)).json()["state"] == "sent"
    for _ in range(2):
        assert g.client.post(approval, headers=auth(t)).json()["state"] == "sent"
    assert len(g.fake.events) == 1
    assert g.fake.calls.count(insert) == 2

    # A Google insert conflict also reconciles by ID without another insert.
    existing = g.client.post(url, json=meeting, headers=auth(t)).json()
    g.fake.events[existing["event"]["id"]] = existing["event"]
    existing_url = url + "/" + existing["draft_id"]
    assert g.client.post(existing_url + "/approve", headers=auth(t)).status_code == 502
    assert g.client.post(existing_url + "/check", headers=auth(t)).json()["state"] == "sent"
    assert g.fake.calls.count(insert) == 3
    g.disconnect("calendar")
    assert g.status(t)["gmail"]["state"] == "connected"
    g.reset()


def test_personal_docs_live_flow(g: G, tmp_path: Path) -> None:
    """Real grant and HTTP adapter, with Google endpoints replaced at transport only."""
    import httpx

    from app.google.oauth import SERVICE_SCOPES
    from app.integrations import fakes
    from app.security.google_accounts import ACCOUNT_KEYS

    g.reset()
    mapping = {key: f"docs-{key}@example.test" for key in ACCOUNT_KEYS}
    (tmp_path / "accounts.json").write_text(json.dumps(mapping))
    email = mapping["finance.reader"]
    account = g.fake.add_account(email)
    g.fake.add_account(mapping["access.admin"])
    params = {
        "t": g.db.foundation.tenants["niletech"].id,
        "u": g.uid(FINANCE),
        "s": account.subject,
    }
    owner_exec(g.db, "DELETE FROM google_signin_identities WHERE user_id=:u", params)
    owner_exec(g.db, "DELETE FROM gmail_connections WHERE authorized_by=:u", params)
    owner_exec(g.db, "INSERT INTO google_signin_identities VALUES (:t,:u,:s)", params)
    owner_exec(
        g.db,
        "UPDATE tenant_settings SET enabled_connectors=enabled_connectors || ARRAY['google_docs','sheets'] WHERE tenant_id=:t",
        params,
    )
    owner_exec(
        g.db,
        "INSERT INTO integration_policies(tenant_id,provider,operation,enabled,allowed_groups) VALUES (:t,'google_docs','docs.read_document',true,ARRAY['all-staff'])",
        params,
    )
    doc = fakes.forecast_document(suggestions=False)
    shared = True

    def read(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "docs.googleapis.com"
        assert request.url.path == "/v1/documents/" + fakes.DOC_FORECAST
        assert request.url.params["includeTabsContent"] == "true"
        assert request.url.params["suggestionsViewMode"] == "PREVIEW_WITHOUT_SUGGESTIONS"
        bearer = request.headers["authorization"].split()[1]
        assert g.fake.access_tokens[bearer]["email"] == email
        return httpx.Response(200, json=doc) if shared else httpx.Response(403, json={})

    client = g.build(
        GOOGLE_SIGNIN_CLIENT_FILE=str(tmp_path / "client.json"),
        GOOGLE_DEMO_ACCOUNT=mapping["access.admin"],
        docs_transport=httpx.MockTransport(read),
    )
    h = G(client, g.db, g.fake, g.build)
    token = h.token(FINANCE)
    headers = auth(token)
    base = "/api/v1/connectors/google_docs"

    def connect(which: str, who: str) -> str:
        r = client.post(PREFIX + "/start", json={"service": which}, headers=headers)
        assert r.status_code == 200, r.text
        url = r.json()["authorization_url"]
        result = h.finish(h.fake.authorize(url, account=who, decision="allow"))
        return result

    assert connect("google_docs", mapping["access.admin"]) == "account_mismatch"
    assert connect("sheets", email) == "connected"
    assert SERVICE_SCOPES["google_docs"] not in account.granted
    assert connect("google_docs", email) == "connected"
    assert SERVICE_SCOPES["google_docs"] in account.granted
    document = {"document": fakes.DOC_FORECAST}
    assert client.post(base + "/preview", json=document, headers=headers).status_code == 403
    selected = client.post(
        base + "/documents", json={**document, "label": "Riyadh"}, headers=headers
    )
    assert selected.status_code == 200, selected.text
    result = client.post(base + "/preview", json=document, headers=headers)
    assert result.status_code == 200, result.text
    evidence = result.json()["evidence"]
    assert evidence[-1]["locator"]["detail"]["tab"] == "Assumptions"
    path = "/api/v1/connectors/evidence/" + evidence[0]["id"]
    assert client.get(path, headers=headers).json()["state"] == "valid"
    doc["revisionId"] = "rev-c"
    assert client.get(path, headers=headers).json()["state"] == "changed"
    shared = False
    assert client.get(path, headers=headers).json()["state"] == "revoked"
    shared = True
    assert client.post(base + "/disconnect", headers=headers).status_code == 200
    assert h.status(token)["sheets"]["state"] == "connected"
    assert client.get(path, headers=headers).json()["state"] == "revoked"
    assert client.post(base + "/preview", json=document, headers=headers).status_code == 403
