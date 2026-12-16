"""M6 acceptance: verified report -> email draft -> human approval -> outbox -> Mailpit,
plus scheduled briefings that only ever produce drafts for review.

Real PostgreSQL (RLS, app role), real Redis and a real Mailpit server (SMTP + HTTP API).
Report runs use the explicit fake model double (labelled ``fake``): this is integration
evidence for the action flow, not model-quality evidence.
"""

from __future__ import annotations

import dataclasses
import hashlib
import io
import os
import secrets
import shlex
import subprocess
import threading
import time
import uuid
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from email.message import EmailMessage
from typing import Any

import httpx
import httpx2
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.actions.mail import (
    Accepted,
    Ambiguous,
    MailpitLookup,
    MailpitUnavailable,
    NotSent,
    SmtpMailer,
    build_message,
)
from app.db.engine import create_app_engine, tenant_transaction
from app.main import create_app
from tests.integration.conftest import (
    DbHarness,
    disposable_database,
    login,
    owner_exec,
    report_settings,
    tenant_packs,
)
from tests.integration.report_support import ask, auth, wait_for_run

SMTP_HOST = os.environ.get("TEST_MAILPIT_SMTP_HOST")
SMTP_PORT = int(os.environ.get("TEST_MAILPIT_SMTP_PORT", "1025"))
MAILPIT_API = os.environ.get("TEST_MAILPIT_API_URL")
Q1 = "What were NileTech's net (tax-exclusive) fulfilled sales for Q1 2026, in USD?"
FINANCE = "niletech/finance-reader"
Q1_NET = "80,934,385.00"


class SimulatedCrash(BaseException):
    """Raised from a fault-injection hook: nothing after it in the worker runs."""


# -- fixtures --------------------------------------------------------------------------


@pytest.fixture(scope="session")
def mailpit() -> tuple[str, int, str]:
    if not (SMTP_HOST and MAILPIT_API):
        message = "TEST_MAILPIT_SMTP_HOST and TEST_MAILPIT_API_URL are required for M6 tests"
        if os.environ.get("EAIOS_REQUIRE_INTEGRATION") == "1":
            pytest.fail(message)
        pytest.skip(message)
    return SMTP_HOST, SMTP_PORT, MAILPIT_API


@pytest.fixture(scope="session")
def actions_db() -> Iterator[DbHarness]:
    """Own disposable database (these tests change memberships, grants and statuses)."""

    from app.business_data.loader import import_sales_dataset
    from app.business_data.model import normalize
    from app.business_data.source import verify_vendored

    with disposable_database(seed=True) as db:
        source = verify_vendored()
        import_sales_dataset(db.owner_engine, source, normalize(source), environment="test")
        yield db


@pytest.fixture
def make_client(
    actions_db: DbHarness, stub_http_url: str, mailpit: tuple[str, int, str]
) -> Iterator[Callable[..., TestClient]]:
    clients: list[TestClient] = []
    host, port, api = mailpit

    def build(mailer: Any = None, lookup: Any = None, **overrides: Any) -> TestClient:
        values = {
            "SMTP_HOST": host,
            "SMTP_PORT": port,
            "MAILPIT_API_URL": api,
            "EMAIL_DISPATCH_LEASE_SECONDS": 1,
            **overrides,
        }
        app = create_app(
            report_settings(actions_db, stub_http_url, **values),
            mailer=mailer,
            mail_lookup=lookup,
        )
        client = TestClient(app)
        client.__enter__()
        clients.append(client)
        return client

    yield build
    for client in clients:
        client.__exit__(None, None, None)


def app_state(client: TestClient) -> Any:
    """The app's state (delivery hooks, worker, service), for fault injection."""

    return client.app.state  # type: ignore[attr-defined]


def user_id(db: DbHarness, ref: str) -> str:
    slug, key = ref.split("/", 1)
    return str(db.foundation.tenants[slug].users[key].id)


@contextmanager
def activated(db: DbHarness, ref: str) -> Iterator[str]:
    """The fixture's inactive finance reader, temporarily active: an authorized second
    recipient with the same dataset access as the finance reader."""

    uid = user_id(db, ref)
    owner_exec(db, "UPDATE users SET status = 'active' WHERE id = :u", {"u": uid})
    try:
        yield uid
    finally:
        owner_exec(db, "UPDATE users SET status = 'inactive' WHERE id = :u", {"u": uid})


@contextmanager
def without_finance_team(db: DbHarness, ref: str) -> Iterator[None]:
    tenant = db.foundation.tenants["niletech"]
    group, uid = tenant.groups["finance-team"].id, user_id(db, ref)
    owner_exec(
        db,
        "DELETE FROM group_memberships WHERE group_id = :g AND user_id = :u",
        {"g": group, "u": uid},
    )
    try:
        yield
    finally:
        owner_exec(
            db,
            "INSERT INTO group_memberships (tenant_id, group_id, user_id) VALUES (:t, :g, :u)"
            " ON CONFLICT DO NOTHING",
            {"t": tenant.id, "g": group, "u": uid},
        )


RECIPIENT = "niletech/inactive-reader"


@pytest.fixture
def recipient(actions_db: DbHarness) -> Iterator[str]:
    with activated(actions_db, RECIPIENT) as uid:
        yield uid


def recipient_email(db: DbHarness) -> str:
    return db.foundation.tenants["niletech"].users["inactive-reader"].email


def publish_q1(client: TestClient, token: str) -> str:
    stream = ask(client, token, Q1)
    assert stream.done["outcome"] == "published", stream.raw[-400:]
    assert stream.run_id
    return stream.run_id


def create_draft(client: TestClient, token: str, run_id: str, to: str) -> dict[str, Any]:
    r = client.post(
        "/api/v1/actions/email-drafts",
        json={"source_run_id": run_id, "recipient_user_id": to},
        headers=auth(token),
    )
    assert r.status_code == 201, r.text
    body: dict[str, Any] = r.json()
    return body


def approve(client: TestClient, token: str, draft: dict[str, Any]) -> dict[str, Any]:
    r = client.post(
        f"/api/v1/actions/email-drafts/{draft['action_id']}/approve",
        json={"version": draft["version"], "draft_sha256": draft["draft_sha256"]},
        headers=auth(token),
    )
    assert r.status_code == 200, r.text
    body: dict[str, Any] = r.json()
    return body


def send(
    client: TestClient, token: str, draft: dict[str, Any], approval_token: str, **over: Any
) -> httpx2.Response:
    body = {
        "version": draft["version"],
        "draft_sha256": draft["draft_sha256"],
        "approval_token": approval_token,
        **over,
    }
    return client.post(
        f"/api/v1/actions/email-drafts/{draft['action_id']}/send", json=body, headers=auth(token)
    )


def outbox(db: DbHarness, action_id: str) -> Any:
    rows = owner_exec(
        db,
        "SELECT * FROM email_outbox WHERE action_id = :a",
        {"a": action_id},
    ).all()
    return rows[0] if rows else None


def wait_outbox(db: DbHarness, action_id: str, statuses: set[str], timeout: float = 15) -> Any:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        row = outbox(db, action_id)
        if row is not None and row.status in statuses:
            return row
        time.sleep(0.05)
    raise AssertionError(f"outbox never reached {statuses}: {outbox(db, action_id)}")


def mailpit_messages(api: str, message_id: str) -> list[dict[str, Any]]:
    bare = message_id.strip("<>")
    r = httpx.get(f"{api}/api/v1/search", params={"query": f"message-id:{bare}"}, timeout=5)
    r.raise_for_status()
    return [m for m in r.json()["messages"] if m["MessageID"] == bare]


def mailpit_body(api: str, mailpit_id: str) -> dict[str, Any]:
    r = httpx.get(f"{api}/api/v1/message/{mailpit_id}", timeout=5)
    r.raise_for_status()
    body: dict[str, Any] = r.json()
    return body


def mailpit_attachments(api: str, mailpit_id: str) -> list[tuple[dict[str, Any], bytes]]:
    """Every attachment Mailpit holds for a message, with its downloaded bytes."""

    full = mailpit_body(api, mailpit_id)
    out = []
    for part in full.get("Attachments") or []:
        r = httpx.get(f"{api}/api/v1/message/{mailpit_id}/part/{part['PartID']}", timeout=5)
        r.raise_for_status()
        out.append((part, r.content))
    return out


def open_attachment(
    client: TestClient, token: str, draft: dict[str, Any], version: int | None = None
) -> httpx2.Response:
    query = f"?version={version}" if version is not None else ""
    return client.get(
        f"/api/v1/actions/email-drafts/{draft['action_id']}/attachment{query}",
        headers=auth(token),
    )


def pdf_text(content: bytes) -> str:
    import pdfplumber

    with pdfplumber.open(io.BytesIO(content)) as pdf:
        return "\n".join(page.extract_text() or "" for page in pdf.pages)


def audit_reasons(db: DbHarness, action_id: str) -> list[str]:
    rows = owner_exec(
        db,
        "SELECT action, decision, reason FROM audit_events"
        " WHERE details->>'action_id' = :a OR details->>'subject_id' = :a ORDER BY occurred_at",
        {"a": action_id},
    ).all()
    return [f"{r.action}:{r.decision}:{r.reason}" for r in rows]


def flow_to_approval(
    client: TestClient, db: DbHarness, to: str
) -> tuple[str, dict[str, Any], dict[str, Any]]:
    token = login(client, db, FINANCE)
    run_id = publish_q1(client, token)
    draft = create_draft(client, token, run_id, to)
    return token, draft, approve(client, token, draft)


# -- the complete flow -----------------------------------------------------------------


def test_verified_report_to_draft_to_approval_to_mailpit(
    make_client: Callable[..., TestClient],
    actions_db: DbHarness,
    recipient: str,
    mailpit: tuple[str, int, str],
) -> None:
    client = make_client()
    token = login(client, actions_db, FINANCE)
    run_id = publish_q1(client, token)

    draft = create_draft(client, token, run_id, recipient)
    assert draft["status"] == "draft" and draft["version"] == 1 and not draft["edited"]
    assert draft["recipient"]["email"] == recipient_email(actions_db)
    # A short, editable message; the figures travel in the PDF.
    assert "Verification: figures_verified" in draft["body"]
    assert Q1_NET not in draft["body"] and len(draft["body"].splitlines()) <= 12
    assert draft["delivery"] is None
    attachment = draft["attachment"]
    assert draft["has_attachment"] and attachment["content_type"] == "application/pdf"
    assert attachment["filename"].startswith("verified-report-")
    assert attachment["filename"] in draft["body"]

    # The reviewer opens the exact PDF before approving.
    opened = open_attachment(client, token, draft)
    assert opened.status_code == 200, opened.text
    assert opened.headers["content-type"] == "application/pdf"
    assert opened.headers["cache-control"] == "no-store"
    assert opened.headers["x-content-sha256"] == attachment["sha256"]
    assert hashlib.sha256(opened.content).hexdigest() == attachment["sha256"]
    assert len(opened.content) == attachment["size_bytes"]
    text_of_pdf = pdf_text(opened.content)
    for expected in (Q1_NET, "Q1 2026", "USD", "Figure 1.", "figures_verified", "Evidence"):
        assert expected in text_of_pdf, expected

    # Nothing is queued before approval.
    assert outbox(actions_db, draft["action_id"]) is None
    approval = approve(client, token, draft)
    assert approval["version"] == 1 and approval["draft_sha256"] == draft["draft_sha256"]
    stored = owner_exec(
        actions_db,
        "SELECT token_sha256, actor_user_id, session_id FROM email_approvals WHERE action_id = :a",
        {"a": draft["action_id"]},
    ).one()
    assert approval["approval_token"] not in str(stored)  # only the hash is stored
    assert str(stored.actor_user_id) == user_id(actions_db, FINANCE)

    r = send(client, token, draft, approval["approval_token"])
    assert r.status_code == 202, r.text
    row = wait_outbox(actions_db, draft["action_id"], {"delivered"})
    assert row.attempts == 1 and row.status_reason == "smtp_accepted"
    assert row.message_id == f"<{row.execution_key}@eaios.local>"

    (message,) = mailpit_messages(mailpit[2], row.message_id)
    assert [a["Address"] for a in message["To"]] == [recipient_email(actions_db)]
    assert message["Subject"] == draft["subject"]
    full = mailpit_body(mailpit[2], message["ID"])
    received = full["Text"].replace("\r\n", "\n").strip()
    assert received == draft["body"].strip() and Q1_NET not in received
    # Exactly one attachment: the reviewed PDF, byte for byte.
    ((part, content),) = mailpit_attachments(mailpit[2], message["ID"])
    assert part["ContentType"] == "application/pdf"
    assert part["FileName"] == attachment["filename"]
    assert hashlib.sha256(content).hexdigest() == attachment["sha256"]

    final = client.get(f"/api/v1/actions/email-drafts/{draft['action_id']}", headers=auth(token))
    assert final.json()["status"] == "delivered"
    assert final.json()["delivery"]["status"] == "delivered"
    trail = audit_reasons(actions_db, draft["action_id"])
    for expected in (
        "email.draft:info:draft_created",
        "email.approve:allow:approved",
        "email.send:allow:queued",
        "email.deliver:allow:claimed",
        "email.deliver:allow:smtp_accepted",
    ):
        assert expected in trail, trail


# -- approval binding ------------------------------------------------------------------


def test_forged_approval_is_rejected(
    make_client: Callable[..., TestClient], actions_db: DbHarness, recipient: str
) -> None:
    client = make_client()
    token, draft, _ = flow_to_approval(client, actions_db, recipient)
    r = send(client, token, draft, secrets.token_urlsafe(32))
    assert r.status_code == 409 and r.json()["error"]["code"] == "approval_rejected"
    assert outbox(actions_db, draft["action_id"]) is None
    assert "email.send:deny:approval_unknown" in audit_reasons(actions_db, draft["action_id"])


def test_expired_approval_is_rejected(
    make_client: Callable[..., TestClient], actions_db: DbHarness, recipient: str
) -> None:
    client = make_client()
    token, draft, approval = flow_to_approval(client, actions_db, recipient)
    owner_exec(
        actions_db,
        "UPDATE email_approvals SET created_at = now() - interval '2 hours',"
        " expires_at = now() - interval '1 hour' WHERE action_id = :a",
        {"a": draft["action_id"]},
    )
    r = send(client, token, draft, approval["approval_token"])
    assert r.status_code == 409 and "expired" in r.json()["error"]["message"]
    assert outbox(actions_db, draft["action_id"]) is None


def test_same_version_can_be_approved_again_after_expiry(
    make_client: Callable[..., TestClient],
    actions_db: DbHarness,
    recipient: str,
    mailpit: tuple[str, int, str],
) -> None:
    client = make_client()
    token, draft, first = flow_to_approval(client, actions_db, recipient)
    owner_exec(
        actions_db,
        "UPDATE email_approvals SET created_at = now() - interval '2 hours',"
        " expires_at = now() - interval '1 hour' WHERE action_id = :a",
        {"a": draft["action_id"]},
    )
    shown = client.get(f"/api/v1/actions/email-drafts/{draft['action_id']}", headers=auth(token))
    assert shown.json()["approval_expires_at"] is None  # the UI offers "Approve" again
    assert send(client, token, draft, first["approval_token"]).status_code == 409
    second = approve(client, token, draft)  # same version, same hash
    assert second["version"] == draft["version"] == 1
    assert second["approval_token"] != first["approval_token"]
    assert send(client, token, draft, first["approval_token"]).status_code == 409
    assert send(client, token, draft, second["approval_token"]).status_code == 202
    row = wait_outbox(actions_db, draft["action_id"], {"delivered"})
    assert len(mailpit_messages(mailpit[2], row.message_id)) == 1
    statuses = (
        owner_exec(
            actions_db,
            "SELECT status FROM email_approvals WHERE action_id = :a ORDER BY created_at",
            {"a": draft["action_id"]},
        )
        .scalars()
        .all()
    )
    assert statuses == ["invalidated", "consumed"]


def test_reused_approval_is_rejected(
    make_client: Callable[..., TestClient],
    actions_db: DbHarness,
    recipient: str,
    mailpit: tuple[str, int, str],
) -> None:
    client = make_client()
    token, draft, approval = flow_to_approval(client, actions_db, recipient)
    assert send(client, token, draft, approval["approval_token"]).status_code == 202
    again = send(client, token, draft, approval["approval_token"])
    assert again.status_code == 409 and "already used" in again.json()["error"]["message"]
    row = wait_outbox(actions_db, draft["action_id"], {"delivered"})
    assert len(mailpit_messages(mailpit[2], row.message_id)) == 1
    assert "email.send:deny:approval_used" in audit_reasons(actions_db, draft["action_id"])


def test_approval_is_bound_to_actor_session_and_tenant(
    make_client: Callable[..., TestClient], actions_db: DbHarness, recipient: str
) -> None:
    client = make_client()
    token, draft, approval = flow_to_approval(client, actions_db, recipient)
    action = draft["action_id"]

    # Same user, different session: the approval belongs to the session that reviewed.
    other_session = login(client, actions_db, FINANCE)
    r = send(client, other_session, draft, approval["approval_token"])
    assert r.status_code == 409 and r.json()["error"]["code"] == "approval_rejected"

    # Another user of the same tenant cannot even see the draft.
    sales = login(client, actions_db, "niletech/sales-reader")
    r = send(client, sales, draft, approval["approval_token"])
    assert r.status_code == 404
    assert (
        client.get(f"/api/v1/actions/email-drafts/{action}", headers=auth(sales)).status_code == 404
    )
    assert open_attachment(client, sales, draft).status_code == 404

    # Another tenant: same 404, and RLS hides the approval row itself.
    foreign = login(client, actions_db, "isolation-test/finance-reader")
    r = send(client, foreign, draft, approval["approval_token"])
    assert r.status_code == 404
    assert open_attachment(client, foreign, draft).status_code == 404
    engine = create_app_engine(actions_db.app_url, pool_size=1)
    try:
        iso = actions_db.foundation.tenants["isolation-test"].id
        with tenant_transaction(engine, iso) as conn:
            seen = conn.execute(
                text("SELECT count(*) FROM email_approvals WHERE action_id = :a"), {"a": action}
            ).scalar_one()
            outboxes = conn.execute(text("SELECT count(*) FROM email_outbox")).scalar_one()
        assert seen == 0 and outboxes == 0
    finally:
        engine.dispose()

    # The rightful session still works afterwards: rejections consumed nothing.
    assert send(client, token, draft, approval["approval_token"]).status_code == 202
    trail = audit_reasons(actions_db, action)
    assert "email.send:deny:approval_actor" in trail


def test_cross_tenant_approval_token_cannot_send_own_tenant_draft(
    make_client: Callable[..., TestClient], actions_db: DbHarness, recipient: str
) -> None:
    """A valid niletech token presented against another niletech draft, and a draft id
    from niletech presented by another tenant, both fail without consuming anything."""

    client = make_client()
    token, first, approval = flow_to_approval(client, actions_db, recipient)
    run_id = owner_exec(
        actions_db,
        "SELECT source_run_id FROM email_actions WHERE id = :a",
        {"a": first["action_id"]},
    ).scalar_one()
    second = create_draft(client, token, str(run_id), recipient)
    r = send(client, token, second, approval["approval_token"])
    assert r.status_code == 409 and r.json()["error"]["code"] == "approval_rejected"
    assert "email.send:deny:approval_mismatch" in audit_reasons(actions_db, second["action_id"])
    status = owner_exec(
        actions_db,
        "SELECT status FROM email_approvals WHERE action_id = :a",
        {"a": first["action_id"]},
    ).scalar_one()
    assert status == "active"


# -- edits -----------------------------------------------------------------------------


def test_edit_after_approval_requires_fresh_approval(
    make_client: Callable[..., TestClient],
    actions_db: DbHarness,
    recipient: str,
    mailpit: tuple[str, int, str],
) -> None:
    client = make_client()
    token, draft, old = flow_to_approval(client, actions_db, recipient)
    edited = client.put(
        f"/api/v1/actions/email-drafts/{draft['action_id']}",
        json={
            "version": draft["version"],
            "draft_sha256": draft["draft_sha256"],
            "recipient_user_id": recipient,
            "subject": "Q1 2026 sales (reviewed)",
            "body": draft["body"] + "\n\nReviewed by finance before sending.",
        },
        headers=auth(token),
    )
    assert edited.status_code == 200, edited.text
    v2 = edited.json()
    assert v2["version"] == 2 and v2["edited"] and v2["status"] == "draft"
    assert v2["draft_sha256"] != draft["draft_sha256"]
    # The message changed; the reviewed PDF carries over unchanged and stays bound.
    assert v2["attachment"] == draft["attachment"]
    for version in (1, 2):
        r = open_attachment(client, token, v2, version)
        assert hashlib.sha256(r.content).hexdigest() == draft["attachment"]["sha256"]

    # The old approval is dead, with the old or the new version reference.
    for ref in (draft, v2):
        r = send(client, token, ref, old["approval_token"])
        assert r.status_code == 409 and r.json()["error"]["code"] == "approval_rejected"
    assert outbox(actions_db, draft["action_id"]) is None

    # Editing with a stale version is a conflict, not a silent overwrite.
    stale = client.put(
        f"/api/v1/actions/email-drafts/{draft['action_id']}",
        json={
            "version": 1,
            "draft_sha256": draft["draft_sha256"],
            "recipient_user_id": recipient,
            "subject": "x",
            "body": "y",
        },
        headers=auth(token),
    )
    assert stale.status_code == 409 and stale.json()["error"]["code"] == "version_conflict"

    fresh = approve(client, token, v2)
    assert send(client, token, v2, fresh["approval_token"]).status_code == 202
    row = wait_outbox(actions_db, draft["action_id"], {"delivered"})
    assert row.version == 2
    (message,) = mailpit_messages(mailpit[2], row.message_id)
    assert message["Subject"] == "Q1 2026 sales (reviewed)"
    assert "Reviewed by finance" in mailpit_body(mailpit[2], message["ID"])["Text"]
    ((_, content),) = mailpit_attachments(mailpit[2], message["ID"])
    assert hashlib.sha256(content).hexdigest() == draft["attachment"]["sha256"]
    versions = owner_exec(
        actions_db,
        "SELECT version, edited_by IS NOT NULL AS edited FROM email_draft_versions"
        " WHERE action_id = :a ORDER BY version",
        {"a": draft["action_id"]},
    ).all()
    assert [(v.version, v.edited) for v in versions] == [(1, False), (2, True)]


def test_draft_versions_are_immutable_and_tampering_is_detected(
    make_client: Callable[..., TestClient], actions_db: DbHarness, recipient: str
) -> None:
    client = make_client()
    token, draft, approval = flow_to_approval(client, actions_db, recipient)
    with pytest.raises(Exception, match=r"immutable|not allowed|reject"):
        owner_exec(
            actions_db,
            "UPDATE email_draft_versions SET body = 'tampered' WHERE action_id = :a",
            {"a": draft["action_id"]},
        )
    # The app role cannot update versions at all.
    engine = create_app_engine(actions_db.app_url, pool_size=1)
    try:
        tenant = actions_db.foundation.tenants["niletech"].id
        with (
            pytest.raises(Exception, match="permission denied"),
            tenant_transaction(engine, tenant) as conn,
        ):
            conn.execute(
                text("UPDATE email_draft_versions SET body = 'x' WHERE action_id = :a"),
                {"a": draft["action_id"]},
            )
    finally:
        engine.dispose()
    assert send(client, token, draft, approval["approval_token"]).status_code == 202


def test_requests_cannot_supply_addresses_or_identity(
    make_client: Callable[..., TestClient], actions_db: DbHarness, recipient: str
) -> None:
    client = make_client()
    token = login(client, actions_db, FINANCE)
    run_id = publish_q1(client, token)
    for extra in (
        {"recipient_email": "attacker@evil.example"},
        {"tenant_id": str(uuid.uuid4())},
        {"owner_user_id": user_id(actions_db, "niletech/sales-reader")},
    ):
        r = client.post(
            "/api/v1/actions/email-drafts",
            json={"source_run_id": run_id, "recipient_user_id": recipient, **extra},
            headers=auth(token),
        )
        assert r.status_code == 422 and r.json()["error"]["code"] == "invalid_request"
    foreign_user = user_id(actions_db, "isolation-test/finance-reader")
    r = client.post(
        "/api/v1/actions/email-drafts",
        json={"source_run_id": run_id, "recipient_user_id": foreign_user},
        headers=auth(token),
    )
    assert r.status_code == 422 and "not a user in your organization" in r.text
    draft = create_draft(client, token, run_id, recipient)
    r = client.put(
        f"/api/v1/actions/email-drafts/{draft['action_id']}",
        json={
            "version": 1,
            "draft_sha256": draft["draft_sha256"],
            "recipient_user_id": recipient,
            "subject": "Hi\r\nBcc: attacker@evil.example",
            "body": "x",
        },
        headers=auth(token),
    )
    assert r.status_code == 422
    # Another user's run cannot be a source.
    sales = login(client, actions_db, "niletech/sales-reader")
    r = client.post(
        "/api/v1/actions/email-drafts",
        json={"source_run_id": run_id, "recipient_user_id": recipient},
        headers=auth(sales),
    )
    assert r.status_code == 404


@pytest.mark.parametrize(
    ("ref", "reason"),
    [
        ("niletech/board-member", "recipient_not_authorized"),  # no dataset.query role
        ("niletech/denied-reader", "recipient_not_authorized"),  # explicit deny grant
    ],
)
def test_unauthorized_recipient_cannot_be_drafted(
    make_client: Callable[..., TestClient], actions_db: DbHarness, ref: str, reason: str
) -> None:
    client = make_client()
    token = login(client, actions_db, FINANCE)
    run_id = publish_q1(client, token)
    r = client.post(
        "/api/v1/actions/email-drafts",
        json={"source_run_id": run_id, "recipient_user_id": user_id(actions_db, ref)},
        headers=auth(token),
    )
    assert r.status_code == 422 and r.json()["error"]["code"] == "action_blocked"
    rows = owner_exec(
        actions_db,
        "SELECT reason FROM audit_events WHERE action = 'email.draft' AND decision = 'deny'"
        " AND details->>'subject_id' = :r",
        {"r": run_id},
    ).all()
    assert reason in [row.reason for row in rows]


# -- revocation before send --------------------------------------------------------------


@pytest.mark.parametrize(
    "change",
    ["sender_loses_access", "recipient_loses_access", "recipient_deactivated", "pack_disabled"],
)
def test_permission_revocation_before_send_blocks_it(
    make_client: Callable[..., TestClient],
    actions_db: DbHarness,
    recipient: str,
    change: str,
) -> None:
    client = make_client()
    token, draft, approval = flow_to_approval(client, actions_db, recipient)

    @contextmanager
    def revoked() -> Iterator[None]:
        if change == "sender_loses_access":
            with without_finance_team(actions_db, FINANCE):
                yield
        elif change == "recipient_loses_access":
            with without_finance_team(actions_db, RECIPIENT):
                yield
        elif change == "recipient_deactivated":
            owner_exec(
                actions_db, "UPDATE users SET status = 'inactive' WHERE id = :u", {"u": recipient}
            )
            yield
        else:
            with tenant_packs(
                actions_db, "niletech", ["documents", "sales_reports", "legal", "code"]
            ):
                yield

    with revoked():
        r = send(client, token, draft, approval["approval_token"])
    assert r.status_code == 422 and r.json()["error"]["code"] == "action_blocked", r.text
    assert outbox(actions_db, draft["action_id"]) is None
    state = owner_exec(
        actions_db,
        "SELECT a.status, a.status_reason, ap.status AS approval FROM email_actions a"
        " JOIN email_approvals ap ON ap.action_id = a.id WHERE a.id = :a",
        {"a": draft["action_id"]},
    ).one()
    assert state.status == "draft" and state.approval == "invalidated"
    # Once access is back, the old approval still cannot be used: a fresh one is needed.
    r = send(client, token, draft, approval["approval_token"])
    assert r.status_code == 409


def test_revocation_after_queueing_blocks_at_dispatch(
    make_client: Callable[..., TestClient],
    actions_db: DbHarness,
    recipient: str,
    mailpit: tuple[str, int, str],
) -> None:
    client = make_client()
    app_state(client).actions.dispatch = None
    token, draft, approval = flow_to_approval(client, actions_db, recipient)
    assert send(client, token, draft, approval["approval_token"]).status_code == 202
    with without_finance_team(actions_db, RECIPIENT):
        outcomes = app_state(client).action_worker.tick()
    assert "blocked" in outcomes["deliver"]
    row = outbox(actions_db, draft["action_id"])
    assert row.status == "blocked" and row.status_reason == "recipient_not_authorized"
    assert row.attempts == 0 and mailpit_messages(mailpit[2], row.message_id) == []


def test_cancel_before_dispatch(
    make_client: Callable[..., TestClient],
    actions_db: DbHarness,
    recipient: str,
    mailpit: tuple[str, int, str],
) -> None:
    client = make_client()
    app_state(client).actions.dispatch = None
    token, draft, approval = flow_to_approval(client, actions_db, recipient)
    assert send(client, token, draft, approval["approval_token"]).status_code == 202
    r = client.post(
        f"/api/v1/actions/email-drafts/{draft['action_id']}/cancel", headers=auth(token)
    )
    assert r.status_code == 200 and r.json()["status"] == "cancelled"
    app_state(client).action_worker.tick()
    row = outbox(actions_db, draft["action_id"])
    assert row.status == "cancelled" and mailpit_messages(mailpit[2], row.message_id) == []


def test_owner_revocation_withholds_draft_content(
    make_client: Callable[..., TestClient], actions_db: DbHarness, recipient: str
) -> None:
    client = make_client()
    token = login(client, actions_db, FINANCE)
    draft = create_draft(client, token, publish_q1(client, token), recipient)
    with without_finance_team(actions_db, FINANCE):
        r = client.get(f"/api/v1/actions/email-drafts/{draft['action_id']}", headers=auth(token))
        body = r.json()
        assert body["content_withheld"] and body["body"] is None and body["subject"] is None
        assert Q1_NET not in r.text and "80934385" not in r.text
        # The PDF carries the figures: it is closed too, on every open, and audited.
        assert body["has_attachment"] and body["attachment"] is None
        blocked = open_attachment(client, token, draft)
        assert blocked.status_code == 422, blocked.text
        assert blocked.json()["error"]["code"] == "action_blocked"
        assert blocked.headers["content-type"].startswith("application/json")
        assert b"%PDF" not in blocked.content
    assert "email.attachment:deny:source_access_revoked" in audit_reasons(
        actions_db, draft["action_id"]
    )
    # Access back: the same bytes open again.
    r = open_attachment(client, token, draft)
    assert r.status_code == 200
    assert hashlib.sha256(r.content).hexdigest() == draft["attachment"]["sha256"]


# -- crash recovery and reconciliation -----------------------------------------------------


def _crash(row: Any) -> None:
    raise SimulatedCrash(str(row.execution_key))


def test_crash_after_claim_before_dispatch_is_reconciled_and_sent_once(
    make_client: Callable[..., TestClient],
    actions_db: DbHarness,
    recipient: str,
    mailpit: tuple[str, int, str],
) -> None:
    client = make_client()
    state = app_state(client)
    state.email_delivery.hooks["before_smtp"] = _crash
    token, draft, approval = flow_to_approval(client, actions_db, recipient)
    assert send(client, token, draft, approval["approval_token"]).status_code == 202

    row = wait_outbox(actions_db, draft["action_id"], {"dispatching"})
    assert row.attempts == 1 and mailpit_messages(mailpit[2], row.message_id) == []
    state.email_delivery.hooks.clear()
    time.sleep(1.2)  # lease (1 s in tests) expires

    worker = state.action_worker
    assert worker.tick()["stale"] == ["uncertain"]
    assert outbox(actions_db, draft["action_id"]).status == "uncertain"
    # No SMTP-start record for attempt 1: it provably never reached SMTP.
    assert smtp_attempts(actions_db, row.execution_key) == []
    assert worker.tick()["reconcile"] == ["requeued"]
    assert worker.tick()["deliver"] == ["delivered"]
    row = outbox(actions_db, draft["action_id"])
    assert row.status == "delivered" and row.attempts == 2
    assert smtp_attempts(actions_db, row.execution_key) == [2]
    assert len(mailpit_messages(mailpit[2], row.message_id)) == 1
    trail = audit_reasons(actions_db, draft["action_id"])
    assert "email.deliver:info:dispatch_lease_expired" in trail
    assert "email.deliver:info:never_reached_smtp_retry" in trail


def test_crash_after_mailpit_acceptance_is_reconciled_without_resending(
    make_client: Callable[..., TestClient],
    actions_db: DbHarness,
    recipient: str,
    mailpit: tuple[str, int, str],
) -> None:
    client = make_client()
    state = app_state(client)
    state.email_delivery.hooks["after_accept"] = _crash
    token, draft, approval = flow_to_approval(client, actions_db, recipient)
    assert send(client, token, draft, approval["approval_token"]).status_code == 202

    row = wait_outbox(actions_db, draft["action_id"], {"dispatching"})
    deadline = time.monotonic() + 10
    while not mailpit_messages(mailpit[2], row.message_id) and time.monotonic() < deadline:
        time.sleep(0.05)
    assert len(mailpit_messages(mailpit[2], row.message_id)) == 1  # accepted, not recorded
    assert outbox(actions_db, draft["action_id"]).confirmed_at is None
    state.email_delivery.hooks.clear()
    time.sleep(1.2)

    worker = state.action_worker
    assert worker.tick()["stale"] == ["uncertain"]
    assert worker.tick()["reconcile"] == ["delivered"]
    row = outbox(actions_db, draft["action_id"])
    assert row.status == "delivered" and row.status_reason == "reconciled_found"
    assert row.attempts == 1 and row.mailpit_id
    assert worker.tick().get("deliver") is None
    assert len(mailpit_messages(mailpit[2], row.message_id)) == 1  # never re-sent
    final = client.get(f"/api/v1/actions/email-drafts/{draft['action_id']}", headers=auth(token))
    assert final.json()["status"] == "delivered"


# -- review round 1: access lost after the claim, receipts, lock order ---------------------


def _membership(db: DbHarness, ref: str, present: bool) -> None:
    tenant = db.foundation.tenants["niletech"]
    params = {"t": tenant.id, "g": tenant.groups["finance-team"].id, "u": user_id(db, ref)}
    if present:
        owner_exec(
            db,
            "INSERT INTO group_memberships (tenant_id, group_id, user_id) VALUES (:t, :g, :u)"
            " ON CONFLICT DO NOTHING",
            params,
        )
    else:
        owner_exec(db, "DELETE FROM group_memberships WHERE group_id = :g AND user_id = :u", params)


class _NoChatHistory:
    """Chat history for an app running on a schema older than migration 0017."""

    def earlier_questions(self, ctx: Any, conversation_id: Any) -> list[str]:
        return []

    def record_run(self, *args: Any, **kwargs: Any) -> None:
        return None


@contextmanager
def pre_0023_drafts() -> Iterator[None]:
    """Stand in for workers older than migration 0023 on an older schema: draft versions
    are written and read without the attachment columns, with the hash those workers
    computed, and approvals without migration 0026's schedule_id. After the upgrade such drafts are exactly the "existing drafts" the current
    code must still approve and send as plain text."""

    from app.actions import store as action_store
    from app.actions.integrity import version_sha

    def insert_version(conn: Any, tenant_id: Any, v: Any) -> None:
        legacy = dataclasses.replace(v, attachment_sha256=None, attachment_filename=None)
        legacy = dataclasses.replace(legacy, draft_sha256=version_sha(tenant_id, legacy))
        conn.execute(
            text(
                "INSERT INTO email_draft_versions (tenant_id, action_id, version,"
                " recipient_user_id, recipient_email, subject, body, source_sha256,"
                " draft_sha256, edited_by) VALUES (:t, :a, :v, :ru, :re, :s, :b, :src, :d, :e)"
            ),
            {
                "t": tenant_id,
                "a": legacy.action_id,
                "v": legacy.version,
                "ru": legacy.recipient_user_id,
                "re": legacy.recipient_email,
                "s": legacy.subject,
                "b": legacy.body,
                "src": legacy.source_sha256,
                "d": legacy.draft_sha256,
                "e": legacy.edited_by,
            },
        )

    def load_version(conn: Any, action_id: Any, version: int) -> Any:
        row = conn.execute(
            text(
                "SELECT action_id, version, recipient_user_id, recipient_email, subject, body,"
                " source_sha256, draft_sha256, edited_by, created_at FROM email_draft_versions"
                " WHERE action_id = :a AND version = :v"
            ),
            {"a": action_id, "v": version},
        ).one_or_none()
        return action_store.VersionRow(*row) if row else None

    def insert_approval(conn: Any, **kw: Any) -> Any:
        # Before migration 0026: session approvals only, no schedule_id column.
        assert kw.pop("schedule_id", None) is None
        return conn.execute(
            text(
                "INSERT INTO email_approvals (id, tenant_id, action_id, version, draft_sha256,"
                " actor_user_id, session_id, token_sha256, expires_at) VALUES (:id, :t, :a, :v,"
                " :d, :u, :s, :tok, clock_timestamp() + make_interval(secs => :ttl))"
                " RETURNING expires_at"
            ),
            {
                "id": kw["approval_id"],
                "t": kw["tenant_id"],
                "a": kw["action_id"],
                "v": kw["version"],
                "d": kw["draft_sha"],
                "u": kw["actor"],
                "s": kw["session_id"],
                "tok": kw["token_sha"],
                "ttl": kw["ttl_seconds"],
            },
        ).scalar_one()

    from app.reporting import store as run_store
    from app.repositories import resources

    with pytest.MonkeyPatch.context() as patch:
        # Before migration 0027 (ADR 0604): no source scope, outbox provider columns or
        # Google connection (every source is operator-credentialed).
        patch.setattr(
            run_store,
            "_RUN_COLUMNS",
            run_store._RUN_COLUMNS.replace(", source_scope", ", 'company' AS source_scope"),
        )
        patch.setattr(
            action_store,
            "_OUTBOX",
            action_store._OUTBOX.replace(
                "provider, provider_message_id,\n    provider_accepted_at",
                "'mailpit' AS provider, NULL AS provider_message_id,"
                " NULL::timestamptz AS provider_accepted_at",
            ),
        )
        patch.setattr(
            resources,
            "PERMISSIONS_CURRENT_SQL",
            resources.PERMISSIONS_CURRENT_SQL.replace(resources.GOOGLE_CONNECTION_SQL, ""),
        )
        patch.setattr(action_store, "insert_version", insert_version)
        patch.setattr(action_store, "load_version", load_version)
        patch.setattr(action_store, "insert_attachment", lambda *a, **k: None)
        patch.setattr(action_store, "insert_approval", insert_approval)
        patch.setattr(
            action_store, "_APPROVAL", action_store._APPROVAL.replace(", schedule_id", "")
        )
        yield


def queued(client: TestClient, db: DbHarness, to: str) -> tuple[str, dict[str, Any], Any]:
    """A send queued in the outbox but not dispatched (the test drives the worker)."""

    app_state(client).actions.dispatch = None
    token, draft, approval = flow_to_approval(client, db, to)
    assert send(client, token, draft, approval["approval_token"]).status_code == 202
    return token, draft, outbox(db, draft["action_id"])


@pytest.mark.parametrize("who", [FINANCE, RECIPIENT])
def test_access_lost_after_claim_blocks_the_smtp_handoff(
    make_client: Callable[..., TestClient],
    actions_db: DbHarness,
    recipient: str,
    mailpit: tuple[str, int, str],
    who: str,
) -> None:
    client = make_client()
    _, draft, row = queued(client, actions_db, recipient)
    delivery = app_state(client).email_delivery
    claimed: list[Any] = []

    def revoke(claimed_row: Any) -> None:
        claimed.append(claimed_row)
        assert outbox(actions_db, draft["action_id"]).status == "dispatching"
        _membership(actions_db, who, present=False)

    delivery.hooks["before_smtp"] = revoke
    try:
        assert delivery.deliver(row.execution_key, row.tenant_id) == "blocked"
    finally:
        delivery.hooks.clear()
        _membership(actions_db, who, present=True)
    assert claimed  # the claim really committed first
    final = outbox(actions_db, draft["action_id"])
    expected = "source_access_revoked" if who == FINANCE else "recipient_not_authorized"
    assert final.status == "blocked" and final.status_reason == expected
    assert final.attempts == 1 and final.smtp_accepted_at is None
    assert mailpit_messages(mailpit[2], row.message_id) == []  # Mailpit received nothing
    assert f"email.deliver:deny:{expected}" in audit_reasons(actions_db, draft["action_id"])


class RevokeDuringSmtp:
    """Starts a revocation while the handoff is talking SMTP and checks it is held back
    by the handoff's policy-epoch lock until the outcome is recorded."""

    def __init__(self, inner: SmtpMailer, db: DbHarness) -> None:
        self.inner, self.db = inner, db
        self.thread: threading.Thread | None = None
        self.blocked_during_smtp = False
        self.membership_during_smtp: int | None = None

    def send(self, message: EmailMessage, sender: str, recipient: str) -> Accepted:
        self.thread = threading.Thread(
            target=_membership, args=(self.db, RECIPIENT, False), daemon=True
        )
        self.thread.start()
        self.thread.join(0.5)
        self.blocked_during_smtp = self.thread.is_alive()
        self.membership_during_smtp = _membership_count(self.db, RECIPIENT)
        return self.inner.send(message, sender, recipient)


def _membership_count(db: DbHarness, ref: str) -> int:
    tenant = db.foundation.tenants["niletech"]
    return int(
        owner_exec(
            db,
            "SELECT count(*) FROM group_memberships WHERE group_id = :g AND user_id = :u",
            {"g": tenant.groups["finance-team"].id, "u": user_id(db, ref)},
        ).scalar_one()
    )


def test_revocation_during_the_handoff_waits_until_the_outcome_is_recorded(
    make_client: Callable[..., TestClient],
    actions_db: DbHarness,
    recipient: str,
    mailpit: tuple[str, int, str],
) -> None:
    host, port, api = mailpit
    mailer = RevokeDuringSmtp(SmtpMailer(host, port, 5), actions_db)
    client = make_client(mailer=mailer)
    delivery = app_state(client).email_delivery
    _, _draft, row = queued(client, actions_db, recipient)
    assert _membership_count(actions_db, RECIPIENT) == 1  # something to revoke
    try:
        assert delivery.deliver(row.execution_key, row.tenant_id) == "delivered"
        assert mailer.thread is not None
        mailer.thread.join(10)
        # While SMTP ran, the revocation had not committed (it waited on the lock)...
        assert mailer.membership_during_smtp == 1
        assert mailer.blocked_during_smtp
        # ...and it committed once the outcome was recorded.
        assert not mailer.thread.is_alive()
        assert _membership_count(actions_db, RECIPIENT) == 0
    finally:
        _membership(actions_db, RECIPIENT, present=True)
    assert len(mailpit_messages(api, row.message_id)) == 1


class CountingMailer:
    """The real SMTP mailer, counting every SMTP attempt the application makes."""

    def __init__(self, inner: SmtpMailer) -> None:
        self.inner, self.calls = inner, 0
        self.last_failure: str | None = None

    def send(self, message: EmailMessage, sender: str, recipient: str) -> Accepted:
        self.calls += 1
        self.last_failure = None
        try:
            return self.inner.send(message, sender, recipient)
        except NotSent as exc:
            self.last_failure = str(exc)
            raise


def smtp_attempts(db: DbHarness, execution_key: Any) -> list[int]:
    return list(
        owner_exec(
            db,
            "SELECT attempt FROM email_smtp_attempts WHERE execution_key = :k ORDER BY attempt",
            {"k": execution_key},
        ).scalars()
    )


def test_receipt_deleted_after_acceptance_stays_uncertain_and_is_never_resent(
    make_client: Callable[..., TestClient],
    actions_db: DbHarness,
    recipient: str,
    mailpit: tuple[str, int, str],
) -> None:
    """Mailpit accepts the email, the worker crashes before recording confirmation, and
    only that email is deleted from Mailpit (other messages, including older receipts,
    are untouched). Absence no longer proves the attempt never reached SMTP, so the
    delivery stays uncertain and no second SMTP attempt is made."""

    host, port, api = mailpit
    mailer = CountingMailer(SmtpMailer(host, port, 5))
    client = make_client(mailer=mailer)
    # An earlier, confirmed delivery whose receipt stays in Mailpit throughout.
    _, _, earlier = queued(client, actions_db, recipient)
    delivery = app_state(client).email_delivery
    assert delivery.deliver(earlier.execution_key, earlier.tenant_id) == "delivered"

    _, draft, row = queued(client, actions_db, recipient)
    delivery.hooks["after_accept"] = _crash
    try:
        with pytest.raises(SimulatedCrash):
            delivery.deliver(row.execution_key, row.tenant_id)
    finally:
        delivery.hooks.clear()
    assert mailer.calls == 2
    assert smtp_attempts(actions_db, row.execution_key) == [1]
    deadline = time.monotonic() + 10
    while not mailpit_messages(api, row.message_id) and time.monotonic() < deadline:
        time.sleep(0.05)
    (accepted,) = mailpit_messages(api, row.message_id)
    assert outbox(actions_db, draft["action_id"]).confirmed_at is None

    # Delete only that email.
    deleted = httpx.request(
        "DELETE", f"{api}/api/v1/messages", json={"IDs": [accepted["ID"]]}, timeout=5
    )
    deleted.raise_for_status()
    assert mailpit_messages(api, row.message_id) == []
    assert len(mailpit_messages(api, earlier.message_id)) == 1

    time.sleep(1.2)  # lease expires
    worker = app_state(client).action_worker
    try:
        assert worker.tick()["stale"] == ["uncertain"]
        for _ in range(3):
            assert worker.tick()["reconcile"] == ["receipt_missing"]
        final = outbox(actions_db, draft["action_id"])
        assert final.status == "uncertain"
        assert final.status_reason == "receipt_missing_after_smtp"
        assert final.attempts == 1 and final.confirmed_at is None
        assert mailer.calls == 2  # no second SMTP attempt
        assert smtp_attempts(actions_db, row.execution_key) == [1]
        assert mailpit_messages(api, row.message_id) == []
        shown = client.get(
            f"/api/v1/actions/email-drafts/{draft['action_id']}",
            headers=auth(login(client, actions_db, FINANCE)),
        ).json()
        assert shown["status"] == "uncertain"
        assert shown["status_reason"] == "receipt_missing_after_smtp"
        trail = audit_reasons(actions_db, draft["action_id"])
        assert trail.count("email.deliver:info:receipt_missing_after_smtp") == 1
    finally:
        # Operator resolution so later tests' scheduler passes are not affected.
        owner_exec(
            actions_db,
            "UPDATE email_outbox SET status = 'failed', status_reason = 'test_cleanup'"
            " WHERE execution_key = :k",
            {"k": row.execution_key},
        )


def _restart_command() -> str:
    """The configured Mailpit restart command, or skip/fail. Called before the test
    creates any state: skipping after a crashed delivery would leave a stale
    ``dispatching`` row that later reconciliation passes in this module pick up."""

    command = os.environ.get("TEST_MAILPIT_RESTART_CMD")
    if not command:
        message = "TEST_MAILPIT_RESTART_CMD is required for the Mailpit restart test"
        if os.environ.get("EAIOS_REQUIRE_MAILPIT_RESTART") == "1":
            pytest.fail(message)
        pytest.skip(message)
    return command


def _restart_mailpit(api: str, command: str) -> None:
    subprocess.run(shlex.split(command), check=True, capture_output=True, timeout=60)  # noqa: S603
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        try:
            if httpx.get(f"{api}/api/v1/info", timeout=2).status_code == 200:
                return
        except httpx.HTTPError:
            pass
        time.sleep(0.5)
    raise AssertionError("Mailpit did not come back")


def test_mailpit_restart_after_acceptance_keeps_the_receipt(
    make_client: Callable[..., TestClient],
    actions_db: DbHarness,
    recipient: str,
    mailpit: tuple[str, int, str],
) -> None:
    """Mailpit accepts the message, the worker dies before recording it, Mailpit and the
    application both restart: the persisted receipt is found and nothing is re-sent."""

    restart = _restart_command()
    client = make_client()
    _, draft, row = queued(client, actions_db, recipient)
    delivery = app_state(client).email_delivery
    delivery.hooks["after_accept"] = _crash
    with pytest.raises(SimulatedCrash):
        delivery.deliver(row.execution_key, row.tenant_id)
    assert len(mailpit_messages(mailpit[2], row.message_id)) == 1
    assert outbox(actions_db, draft["action_id"]).status == "dispatching"

    _restart_mailpit(mailpit[2], restart)
    restarted = make_client()  # a new application process
    time.sleep(1.2)
    worker = app_state(restarted).action_worker
    assert worker.tick()["stale"] == ["uncertain"]
    assert worker.tick()["reconcile"] == ["delivered"]
    final = outbox(actions_db, draft["action_id"])
    assert final.status == "delivered" and final.status_reason == "reconciled_found"
    assert final.attempts == 1
    assert len(mailpit_messages(mailpit[2], row.message_id)) == 1


def test_cancel_waits_for_the_claim_instead_of_deadlocking(
    make_client: Callable[..., TestClient],
    actions_db: DbHarness,
    recipient: str,
    mailpit: tuple[str, int, str],
) -> None:
    """Deterministic interleaving: the claim holds the action and outbox locks while a
    cancel starts. The cancel waits on the action lock (same order), then reports that
    it is too late; nothing deadlocks and exactly one email is sent."""

    client = make_client()
    token, draft, row = queued(client, actions_db, recipient)
    state = app_state(client)
    ctx = state.identity.authenticate(token, None)
    results: list[Any] = []

    def cancel() -> None:
        try:
            results.append(state.actions.cancel(ctx, uuid.UUID(draft["action_id"])))
        except Exception as exc:
            results.append(exc)

    canceller = threading.Thread(target=cancel)

    def during_claim(_: Any) -> None:
        canceller.start()
        canceller.join(0.5)
        assert canceller.is_alive()  # waiting for the action lock, not deadlocked

    state.email_delivery.hooks["claim_locked"] = during_claim
    try:
        outcome = state.email_delivery.deliver(row.execution_key, row.tenant_id)
    finally:
        state.email_delivery.hooks.clear()
    canceller.join(10)
    assert outcome == "delivered"
    (result,) = results
    assert getattr(result, "code", None) in ("action_locked", "too_late"), result
    assert len(mailpit_messages(mailpit[2], row.message_id)) == 1


def test_cancel_racing_dispatch_is_consistent(
    make_client: Callable[..., TestClient],
    actions_db: DbHarness,
    recipient: str,
    mailpit: tuple[str, int, str],
) -> None:
    client = make_client()
    state = app_state(client)
    for _ in range(8):
        token, draft, row = queued(client, actions_db, recipient)
        ctx = state.identity.authenticate(token, None)
        barrier = threading.Barrier(2)
        out: dict[str, Any] = {}

        def run(
            name: str,
            fn: Callable[[], Any],
            out: dict[str, Any] = out,
            barrier: threading.Barrier = barrier,
        ) -> None:
            barrier.wait()
            try:
                out[name] = fn()
            except Exception as exc:
                out[name] = exc

        threads = [
            threading.Thread(
                target=run,
                args=(
                    "cancel",
                    lambda d=draft, c=ctx: state.actions.cancel(c, uuid.UUID(d["action_id"])),
                ),
            ),
            threading.Thread(
                target=run,
                args=(
                    "deliver",
                    lambda r=row: state.email_delivery.deliver(r.execution_key, r.tenant_id),
                ),
            ),
        ]
        for t in threads:
            t.start()
        for t in threads:
            t.join(30)
        assert not isinstance(out["deliver"], Exception), out
        final = outbox(actions_db, draft["action_id"])
        sent = len(mailpit_messages(mailpit[2], row.message_id))
        if final.status == "cancelled":
            assert sent == 0 and out["deliver"] == "not_pending:cancelled"
            assert getattr(out["cancel"], "status", None) == "cancelled"
        else:
            assert final.status == "delivered" and sent == 1
            assert getattr(out["cancel"], "code", None) in ("action_locked", "too_late")


class AcceptThenTimeout:
    """Hands the message to the real Mailpit, then reports a timeout waiting for the
    reply: the classic ambiguous SMTP outcome."""

    def __init__(self, inner: SmtpMailer) -> None:
        self.inner = inner

    def send(self, message: EmailMessage, sender: str, recipient: str) -> Accepted:
        self.inner.send(message, sender, recipient)
        raise Ambiguous("TimeoutError after DATA")


class ClosedMailpit(MailpitLookup):
    def __init__(self) -> None:
        super().__init__("http://127.0.0.1:9", timeout=0.5)


def test_ambiguous_smtp_outcome_is_uncertain_and_never_blindly_retried(
    make_client: Callable[..., TestClient],
    actions_db: DbHarness,
    recipient: str,
    mailpit: tuple[str, int, str],
) -> None:
    host, port, api = mailpit
    client = make_client(
        mailer=AcceptThenTimeout(SmtpMailer(host, port, 5)), lookup=ClosedMailpit()
    )
    token, draft, approval = flow_to_approval(client, actions_db, recipient)
    assert send(client, token, draft, approval["approval_token"]).status_code == 202
    row = wait_outbox(actions_db, draft["action_id"], {"uncertain"})
    assert row.status_reason == "smtp_ambiguous" and row.uncertain_since is not None
    shown = client.get(f"/api/v1/actions/email-drafts/{draft['action_id']}", headers=auth(token))
    assert shown.json()["status"] == "uncertain"

    worker = app_state(client).action_worker
    # Mailpit's API is unreachable: the send stays uncertain; nothing is retried.
    for _ in range(3):
        assert worker.tick()["reconcile"] == ["unavailable"]
    assert outbox(actions_db, draft["action_id"]).status == "uncertain"
    assert len(mailpit_messages(api, row.message_id)) == 1

    worker.delivery.lookup = MailpitLookup(api)  # the API comes back
    assert worker.tick()["reconcile"] == ["delivered"]
    assert len(mailpit_messages(api, row.message_id)) == 1


def test_duplicate_delivery_attempts_are_no_ops(
    make_client: Callable[..., TestClient],
    actions_db: DbHarness,
    recipient: str,
    mailpit: tuple[str, int, str],
) -> None:
    client = make_client()
    app_state(client).actions.dispatch = None
    token, draft, approval = flow_to_approval(client, actions_db, recipient)
    assert send(client, token, draft, approval["approval_token"]).status_code == 202
    row = outbox(actions_db, draft["action_id"])
    delivery = app_state(client).email_delivery
    with ThreadPoolExecutor(4) as pool:
        outcomes = list(
            pool.map(lambda _: delivery.deliver(row.execution_key, row.tenant_id), range(4))
        )
    assert outcomes.count("delivered") == 1, outcomes
    assert len(mailpit_messages(mailpit[2], row.message_id)) == 1


def test_unreachable_smtp_before_data_is_retried_safely(
    make_client: Callable[..., TestClient],
    actions_db: DbHarness,
    recipient: str,
    mailpit: tuple[str, int, str],
) -> None:
    client = make_client(mailer=SmtpMailer("127.0.0.1", 9, 0.5))
    delivery = app_state(client).email_delivery
    token, draft, approval = flow_to_approval(client, actions_db, recipient)
    assert send(client, token, draft, approval["approval_token"]).status_code == 202
    deadline = time.monotonic() + 5
    while outbox(actions_db, draft["action_id"]).attempts < 1 and time.monotonic() < deadline:
        time.sleep(0.05)
    row = wait_outbox(actions_db, draft["action_id"], {"pending"})
    assert row.status_reason == "not_sent_retry" and row.attempts == 1
    delivery.mailer = SmtpMailer(mailpit[0], mailpit[1], 5)
    assert app_state(client).action_worker.tick()["deliver"] == ["delivered"]
    (message,) = mailpit_messages(mailpit[2], row.message_id)
    # The retry carried the approved attachment, not a re-rendered one.
    ((_, content),) = mailpit_attachments(mailpit[2], message["ID"])
    assert hashlib.sha256(content).hexdigest() == draft["attachment"]["sha256"]


# -- scheduled briefings -----------------------------------------------------------------


def create_schedule(client: TestClient, token: str, to: str, question: str = Q1) -> dict[str, Any]:
    r = client.post(
        "/api/v1/actions/briefings",
        json={
            "question": question,
            "recipient_user_id": to,
            "interval_seconds": 86400,
            "first_run_at": (datetime.now(UTC) - timedelta(seconds=1)).isoformat(),
        },
        headers=auth(token),
    )
    assert r.status_code == 201, r.text
    body: dict[str, Any] = r.json()
    return body


def occurrences(db: DbHarness, schedule_id: str) -> list[Any]:
    return list(
        owner_exec(
            db,
            "SELECT * FROM briefing_occurrences WHERE schedule_id = :s ORDER BY due_at",
            {"s": schedule_id},
        ).all()
    )


def run_schedule(client: TestClient, db: DbHarness, schedule_id: str) -> Any:
    worker = app_state(client).action_worker
    worker.tick()
    (occ,) = occurrences(db, schedule_id)
    if occ.run_id is not None:
        wait_for_run(db, str(occ.run_id))
        worker.tick()
    (occ,) = occurrences(db, schedule_id)
    return occ


def test_scheduled_briefing_produces_a_draft_and_never_sends_without_approval(
    make_client: Callable[..., TestClient],
    actions_db: DbHarness,
    recipient: str,
    mailpit: tuple[str, int, str],
) -> None:
    client = make_client()
    token = login(client, actions_db, FINANCE)
    schedule = create_schedule(client, token, recipient)
    occ = run_schedule(client, actions_db, schedule["schedule_id"])
    assert occ.status == "review" and occ.status_reason == "awaiting_human_approval"
    assert occ.policy_epoch is not None and occ.action_id is not None
    action = str(occ.action_id)

    # Many more scheduler passes: still a draft, no approval, nothing in the outbox.
    for _ in range(3):
        app_state(client).action_worker.tick()
    assert (
        owner_exec(
            actions_db, "SELECT count(*) FROM email_approvals WHERE action_id = :a", {"a": action}
        ).scalar_one()
        == 0
    )
    assert outbox(actions_db, action) is None
    draft = client.get(f"/api/v1/actions/email-drafts/{action}", headers=auth(token)).json()
    assert draft["origin"] == "briefing" and draft["status"] == "draft"
    # A scheduled briefing gets the same reviewable PDF as a draft made from the chat.
    assert draft["has_attachment"] and Q1_NET not in draft["body"]
    pdf = open_attachment(client, token, draft)
    assert hashlib.sha256(pdf.content).hexdigest() == draft["attachment"]["sha256"]
    assert Q1_NET in pdf_text(pdf.content)
    # The next occurrence is scheduled, once.
    listed = client.get("/api/v1/actions/briefings", headers=auth(token)).json()
    (mine,) = [s for s in listed if s["schedule_id"] == schedule["schedule_id"]]
    assert datetime.fromisoformat(mine["next_run_at"]) > datetime.now(UTC)
    assert len(mine["occurrences"]) == 1

    # Sending needs an approval like any other draft.
    r = send(client, token, draft, secrets.token_urlsafe(32))
    assert r.status_code == 409
    approval = approve(client, token, draft)
    assert send(client, token, draft, approval["approval_token"]).status_code == 202
    row = wait_outbox(actions_db, action, {"delivered"})
    (message,) = mailpit_messages(mailpit[2], row.message_id)
    ((_, content),) = mailpit_attachments(mailpit[2], message["ID"])
    assert hashlib.sha256(content).hexdigest() == draft["attachment"]["sha256"]


def test_scheduled_briefing_reloads_permissions_at_run_time(
    make_client: Callable[..., TestClient], actions_db: DbHarness, recipient: str
) -> None:
    client = make_client()
    token = login(client, actions_db, FINANCE)
    schedule = create_schedule(client, token, recipient)
    # Access removed after the schedule was created: the run uses current permissions.
    with without_finance_team(actions_db, FINANCE):
        occ = run_schedule(client, actions_db, schedule["schedule_id"])
    assert occ.status == "failed" and occ.action_id is None
    run = owner_exec(
        actions_db, "SELECT status, result FROM report_runs WHERE id = :r", {"r": occ.run_id}
    ).one()
    assert run.status != "published" and run.result is None


def test_scheduled_briefing_for_deactivated_owner_is_blocked(
    make_client: Callable[..., TestClient], actions_db: DbHarness, recipient: str
) -> None:
    client = make_client()
    token = login(client, actions_db, FINANCE)
    schedule = create_schedule(client, token, recipient)
    owner = user_id(actions_db, FINANCE)
    owner_exec(actions_db, "UPDATE users SET status = 'inactive' WHERE id = :u", {"u": owner})
    try:
        app_state(client).action_worker.tick()
    finally:
        owner_exec(actions_db, "UPDATE users SET status = 'active' WHERE id = :u", {"u": owner})
    (occ,) = occurrences(actions_db, schedule["schedule_id"])
    assert occ.status == "blocked" and occ.status_reason == "owner_inactive"
    assert occ.run_id is None and occ.action_id is None


def test_scheduled_briefing_recipient_without_access_is_blocked(
    make_client: Callable[..., TestClient], actions_db: DbHarness
) -> None:
    client = make_client()
    token = login(client, actions_db, FINANCE)
    board = user_id(actions_db, "niletech/board-member")
    schedule = create_schedule(client, token, board)
    occ = run_schedule(client, actions_db, schedule["schedule_id"])
    assert occ.status == "blocked" and occ.status_reason == "recipient_not_authorized"
    assert occ.action_id is None


def test_briefings_accept_report_questions_only(
    make_client: Callable[..., TestClient], actions_db: DbHarness, recipient: str
) -> None:
    client = make_client()
    token = login(client, actions_db, FINANCE)
    r = client.post(
        "/api/v1/actions/briefings",
        json={
            "question": "What does the leave policy say about notice?",
            "recipient_user_id": recipient,
            "interval_seconds": 86400,
            "first_run_at": datetime.now(UTC).isoformat(),
        },
        headers=auth(token),
    )
    assert r.status_code == 422 and r.json()["error"]["code"] == "unsupported_question"


# -- scheduled tasks (ADR 0603): clock rules, auto-send, "my manager", run now ----------

ADMIN = "niletech/access-admin"


def create_task(client: TestClient, token: str, **over: Any) -> httpx2.Response:
    body: dict[str, Any] = {
        "title": "Daily Q1 numbers",
        "question": Q1,
        "run_time": "08:00",
        "weekdays": 127,
        "timezone": "Africa/Cairo",
        **over,
    }
    return client.post("/api/v1/actions/briefings", json=body, headers=auth(token))


def make_due(db: DbHarness, schedule_id: str) -> None:
    owner_exec(
        db,
        "UPDATE briefing_schedules SET next_run_at = clock_timestamp() - interval '1 second'"
        " WHERE id = :s",
        {"s": schedule_id},
    )


def set_manager(db: DbHarness, ref: str, manager: str | None) -> None:
    owner_exec(
        db,
        "UPDATE users SET manager_user_id = :m WHERE id = :u",
        {"m": manager, "u": user_id(db, ref)},
    )


def test_clock_rule_runs_at_the_next_local_time(
    make_client: Callable[..., TestClient], actions_db: DbHarness, recipient: str
) -> None:
    client = make_client()
    token = login(client, actions_db, FINANCE)
    r = create_task(client, token, recipient_user_id=recipient, weekdays=1 | 2 | 4 | 8 | 64)
    assert r.status_code == 201, r.text
    task = r.json()
    assert task["rule"] == "Sun-Thu at 08:00" and task["timezone"] == "Africa/Cairo"
    assert task["auto_send"] is False and task["title"] == "Daily Q1 numbers"
    from zoneinfo import ZoneInfo

    nxt = datetime.fromisoformat(task["next_run_at"]).astimezone(ZoneInfo("Africa/Cairo"))
    assert (nxt.hour, nxt.minute) == (8, 0) and nxt.weekday() not in (4, 5)
    assert timedelta(0) < nxt - datetime.now(UTC) <= timedelta(days=3)

    # After a run, the next time is again the next 08:00 on a working day.
    make_due(actions_db, task["schedule_id"])
    occ = run_schedule(client, actions_db, task["schedule_id"])
    assert occ.status == "review" and occ.status_reason == "awaiting_human_approval"
    (listed,) = [
        t
        for t in client.get("/api/v1/actions/briefings", headers=auth(token)).json()
        if t["schedule_id"] == task["schedule_id"]
    ]
    again = datetime.fromisoformat(listed["next_run_at"]).astimezone(ZoneInfo("Africa/Cairo"))
    assert (again.hour, again.minute) == (8, 0) and again > datetime.now(UTC)
    assert listed["occurrences"][0]["email_status"] == "draft"


def test_auto_send_task_emails_the_report_without_a_review(
    make_client: Callable[..., TestClient],
    actions_db: DbHarness,
    recipient: str,
    mailpit: tuple[str, int, str],
) -> None:
    client = make_client()
    token = login(client, actions_db, FINANCE)
    r = create_task(client, token, recipient_user_id=recipient, auto_send=True)
    assert r.status_code == 201, r.text
    task = r.json()
    assert task["auto_send"] is True
    make_due(actions_db, task["schedule_id"])
    occ = run_schedule(client, actions_db, task["schedule_id"])
    assert occ.status == "sent" and occ.status_reason == "queued_auto_send"
    action = str(occ.action_id)
    # The standing approval: bound to the task, not to a session, already consumed.
    approval = owner_exec(
        actions_db,
        "SELECT session_id, schedule_id, status, actor_user_id FROM email_approvals"
        " WHERE action_id = :a",
        {"a": action},
    ).one()
    assert approval.session_id is None and str(approval.schedule_id) == task["schedule_id"]
    assert approval.status == "consumed"
    assert str(approval.actor_user_id) == user_id(actions_db, FINANCE)
    app_state(client).action_worker.tick()
    row = wait_outbox(actions_db, action, {"delivered"})
    (message,) = mailpit_messages(mailpit[2], row.message_id)
    assert message["To"][0]["Address"] == recipient_email(actions_db)
    ((_, content),) = mailpit_attachments(mailpit[2], message["ID"])
    assert Q1_NET in pdf_text(content)
    assert "email.send:allow:queued_auto_send" in audit_reasons(actions_db, action)
    # Saving the task was recorded as the owner's approval, with the session it came from.
    given = owner_exec(
        actions_db,
        "SELECT details FROM audit_events WHERE action = 'briefing.auto_send'"
        " AND details->>'schedule_id' = :s",
        {"s": task["schedule_id"]},
    ).scalar_one()
    assert given["session_id"]


def test_auto_send_stops_at_review_when_sending_is_no_longer_allowed(
    make_client: Callable[..., TestClient], actions_db: DbHarness, recipient: str
) -> None:
    client = make_client()
    token = login(client, actions_db, FINANCE)
    task = create_task(client, token, recipient_user_id=recipient, auto_send=True).json()
    tenant = actions_db.foundation.tenants["niletech"].id
    connectors = owner_exec(
        actions_db,
        "SELECT enabled_connectors FROM tenant_settings WHERE tenant_id = :t",
        {"t": tenant},
    ).scalar_one()
    owner_exec(
        actions_db,
        "UPDATE tenant_settings SET enabled_connectors = array_remove(enabled_connectors,"
        " 'mailpit') WHERE tenant_id = :t",
        {"t": tenant},
    )
    try:
        make_due(actions_db, task["schedule_id"])
        occ = run_schedule(client, actions_db, task["schedule_id"])
    finally:
        owner_exec(
            actions_db,
            "UPDATE tenant_settings SET enabled_connectors = :c WHERE tenant_id = :t",
            {"c": list(connectors), "t": tenant},
        )
    assert occ.status == "review"
    assert occ.status_reason == "auto_send_stopped:connector_disabled"
    assert outbox(actions_db, str(occ.action_id)) is None
    assert (
        owner_exec(
            actions_db,
            "SELECT count(*) FROM email_approvals WHERE action_id = :a",
            {"a": str(occ.action_id)},
        ).scalar_one()
        == 0
    )


def test_standing_approval_cannot_be_used_by_the_send_endpoint(
    make_client: Callable[..., TestClient], actions_db: DbHarness, recipient: str
) -> None:
    """The token of a standing approval is never handed out; a session send of an
    auto-sent draft finds nothing to use."""

    client = make_client()
    token = login(client, actions_db, FINANCE)
    task = create_task(client, token, recipient_user_id=recipient, auto_send=True).json()
    make_due(actions_db, task["schedule_id"])
    occ = run_schedule(client, actions_db, task["schedule_id"])
    draft = client.get(f"/api/v1/actions/email-drafts/{occ.action_id}", headers=auth(token)).json()
    assert draft["status"] in {"queued", "sending", "delivered"}
    assert send(client, token, draft, secrets.token_urlsafe(32)).status_code == 409


def test_my_manager_is_resolved_at_each_run(
    make_client: Callable[..., TestClient], actions_db: DbHarness, recipient: str
) -> None:
    client = make_client()
    token = login(client, actions_db, FINANCE)
    set_manager(actions_db, FINANCE, None)
    r = create_task(client, token, to_manager=True)
    assert r.status_code == 422 and r.json()["error"]["code"] == "no_manager"

    board = user_id(actions_db, "niletech/board-member")
    set_manager(actions_db, FINANCE, board)
    try:
        listed = client.get("/api/v1/actions/recipients", headers=auth(token)).json()
        assert [p["user_id"] for p in listed if p["is_my_manager"]] == [board]
        task = create_task(client, token, to_manager=True).json()
        assert task["to_manager"] is True and task["recipient"]["user_id"] == board
        # The manager changes after the task was saved: the run uses the current one.
        set_manager(actions_db, FINANCE, recipient)
        make_due(actions_db, task["schedule_id"])
        occ = run_schedule(client, actions_db, task["schedule_id"])
        assert occ.status == "review", occ.status_reason
        draft = client.get(
            f"/api/v1/actions/email-drafts/{occ.action_id}", headers=auth(token)
        ).json()
        assert draft["recipient"]["user_id"] == recipient

        # No manager at run time: blocked, with the reason.
        set_manager(actions_db, FINANCE, None)
        r = client.post(f"/api/v1/actions/briefings/{task['schedule_id']}/run", headers=auth(token))
        assert r.status_code == 202, r.text
        worker = app_state(client).action_worker
        worker.tick()
        latest = owner_exec(
            actions_db,
            "SELECT * FROM briefing_occurrences WHERE schedule_id = :s AND manual",
            {"s": task["schedule_id"]},
        ).one()
        if latest.run_id is not None:
            wait_for_run(actions_db, str(latest.run_id))
            worker.tick()
        latest = owner_exec(
            actions_db,
            "SELECT * FROM briefing_occurrences WHERE id = :o",
            {"o": latest.id},
        ).one()
        assert latest.status == "blocked" and latest.status_reason == "no_manager"
    finally:
        set_manager(actions_db, FINANCE, None)


def test_run_now_pause_resume_edit_and_delete(
    make_client: Callable[..., TestClient], actions_db: DbHarness, recipient: str
) -> None:
    client = make_client()
    token = login(client, actions_db, FINANCE)
    task = create_task(client, token, recipient_user_id=recipient).json()
    sid, base = task["schedule_id"], f"/api/v1/actions/briefings/{task['schedule_id']}"
    due = task["next_run_at"]

    # Run now: one manual occurrence, the next due time unchanged; a second waits.
    r = client.post(f"{base}/run", headers=auth(token))
    assert r.status_code == 202 and r.json()["next_run_at"] == due
    assert client.post(f"{base}/run", headers=auth(token)).status_code == 409
    occ = run_schedule(client, actions_db, sid)
    assert occ.manual and occ.status == "review"

    # Pause: not picked up when due. Resume: from the next future time.
    paused = client.post(f"{base}/deactivate", headers=auth(token)).json()
    assert paused["active"] is False
    make_due(actions_db, sid)
    app_state(client).action_worker.tick()
    assert len(occurrences(actions_db, sid)) == 1
    resumed = client.post(f"{base}/activate", headers=auth(token)).json()
    assert resumed["active"] is True
    assert datetime.fromisoformat(resumed["next_run_at"]) > datetime.now(UTC)

    # Edit: new time and title; the question must still be a sales report.
    r = client.patch(
        base,
        json={"title": "Weekly", "run_time": "17:30", "weekdays": 1, "timezone": "Africa/Cairo"},
        headers=auth(token),
    )
    assert r.status_code == 200, r.text
    assert r.json()["rule"] == "Mon at 17:30" and r.json()["title"] == "Weekly"
    r = client.patch(base, json={"question": "What is the leave policy?"}, headers=auth(token))
    assert r.status_code == 422 and r.json()["error"]["code"] == "unsupported_question"
    r = client.patch(base, json={"auto_send": True}, headers=auth(token))
    assert r.status_code == 200 and r.json()["auto_send"] is True

    # Delete: gone from the list, never runs, rows kept for the audit trail.
    assert client.delete(base, headers=auth(token)).status_code == 204
    listed = client.get("/api/v1/actions/briefings", headers=auth(token)).json()
    assert sid not in {t["schedule_id"] for t in listed}
    assert client.post(f"{base}/run", headers=auth(token)).status_code == 404
    make_due(actions_db, sid)
    app_state(client).action_worker.tick()
    assert len(occurrences(actions_db, sid)) == 1


def test_tasks_belong_to_their_owner(
    make_client: Callable[..., TestClient], actions_db: DbHarness, recipient: str
) -> None:
    client = make_client()
    token = login(client, actions_db, FINANCE)
    task = create_task(client, token, recipient_user_id=recipient).json()
    base = f"/api/v1/actions/briefings/{task['schedule_id']}"
    other = login(client, actions_db, ADMIN)
    assert client.post(f"{base}/run", headers=auth(other)).status_code == 404
    assert client.patch(base, json={"title": "x"}, headers=auth(other)).status_code == 404
    assert client.delete(base, headers=auth(other)).status_code == 404
    assert task["schedule_id"] not in {
        t["schedule_id"]
        for t in client.get("/api/v1/actions/briefings", headers=auth(other)).json()
    }


def test_task_requests_are_validated(
    make_client: Callable[..., TestClient], actions_db: DbHarness, recipient: str
) -> None:
    client = make_client()
    token = login(client, actions_db, FINANCE)
    bad: list[dict[str, Any]] = [
        {"recipient_user_id": recipient, "to_manager": True},  # both recipients
        {"recipient_user_id": recipient, "timezone": None},  # half a clock rule
        {"recipient_user_id": recipient, "weekdays": 0},
        {"recipient_user_id": recipient, "run_time": "08:00+02:00"},
        {"recipient_user_id": recipient, "title": "two\nlines"},
        {"recipient_user_id": recipient, "recipient_email": "x@example.com"},
    ]
    for over in bad:
        assert create_task(client, token, **over).status_code == 422, over
    r = create_task(client, token, recipient_user_id=recipient, timezone="Mars/Olympus")
    assert r.status_code == 422 and r.json()["error"]["code"] == "invalid_timezone"


def test_admin_sets_a_manager(
    make_client: Callable[..., TestClient], actions_db: DbHarness
) -> None:
    client = make_client()
    token = login(client, actions_db, ADMIN)
    finance, board = user_id(actions_db, FINANCE), user_id(actions_db, "niletech/board-member")
    try:
        r = client.patch(
            f"/api/v1/admin/users/{finance}",
            json={"manager_user_id": finance},
            headers=auth(token),
        )
        assert r.status_code == 422 and r.json()["error"]["code"] == "manager_is_self"
        r = client.patch(
            f"/api/v1/admin/users/{finance}",
            json={"manager_user_id": board},
            headers=auth(token),
        )
        assert r.status_code == 200, r.text
        assert r.json()["manager_user_id"] == board
        r = client.patch(
            f"/api/v1/admin/users/{finance}", json={"manager_user_id": None}, headers=auth(token)
        )
        assert r.status_code == 200 and r.json()["manager_user_id"] is None
    finally:
        set_manager(actions_db, FINANCE, None)


def test_migration_0026_upgrades_and_downgrades_cleanly() -> None:
    from alembic import command
    from alembic.config import Config

    from tests.integration.conftest import migrate

    with disposable_database(seed=True, revision="0025_sales_coverage_and_sources") as db:
        migrate(db, "head")
        columns = set(
            owner_exec(
                db,
                "SELECT column_name FROM information_schema.columns"
                " WHERE table_name = 'briefing_schedules'",
            ).scalars()
        )
        assert {"run_time", "weekdays", "timezone", "to_manager", "auto_send"} <= columns
        config = Config("alembic.ini")
        config.attributes["url"] = db.owner_url
        with pytest.MonkeyPatch.context() as env:
            env.setenv("EAIOS_APP_DB_ROLE", db.app_role)
            env.setenv("EAIOS_REPORT_DB_ROLE", db.report_role)
            command.downgrade(config, "0025_sales_coverage_and_sources")
            columns = set(
                owner_exec(
                    db,
                    "SELECT column_name FROM information_schema.columns"
                    " WHERE table_name IN ('briefing_schedules', 'users', 'email_approvals')",
                ).scalars()
            )
            assert not {"run_time", "auto_send", "manager_user_id", "schedule_id"} & columns
            command.upgrade(config, "head")


def test_migration_0012_upgrades_and_downgrades_cleanly() -> None:
    """From M5 (0011) with seeded data to head and back: M6 tables appear and go, and
    tenant settings keep their M5 values on the way down."""

    from alembic import command
    from alembic.config import Config

    from tests.integration.conftest import migrate

    with disposable_database(seed=True, revision="0011_m5_wave2") as db:
        migrate(db, "head")
        tables = owner_exec(
            db, "SELECT count(*) FROM pg_tables WHERE tablename LIKE 'email_%'"
        ).scalar_one()
        assert tables == 6  # actions, versions, approvals, outbox, smtp_attempts, attachments
        owner_exec(
            db,
            "UPDATE tenant_settings SET enabled_packs = enabled_packs || ARRAY['actions'],"
            " enabled_connectors = enabled_connectors || ARRAY['mailpit']",
        )
        config = Config("alembic.ini")
        config.attributes["url"] = db.owner_url
        # Downgrades grant to this database's own app role, as upgrades do.
        with pytest.MonkeyPatch.context() as env:
            env.setenv("EAIOS_APP_DB_ROLE", db.app_role)
            env.setenv("EAIOS_REPORT_DB_ROLE", db.report_role)
            command.downgrade(config, "0011_m5_wave2")
        assert (
            owner_exec(
                db, "SELECT count(*) FROM pg_tables WHERE tablename LIKE 'email_%'"
            ).scalar_one()
            == 0
        )
        packs = owner_exec(db, "SELECT enabled_packs FROM tenant_settings").scalars().all()
        assert all("actions" not in p for p in packs)
        migrate(db, "head")


def test_upgrade_treats_pre_0014_attempts_as_possibly_sent(
    stub_http_url: str, mailpit: tuple[str, int, str]
) -> None:
    """Attempts made by workers older than 0014 left no SMTP-start record. After the
    upgrade they must count as possibly sent: delivered if Mailpit still has the
    receipt, otherwise uncertain with no further SMTP call. A send that never had an
    attempt is still delivered normally."""

    from app.business_data.loader import import_sales_dataset
    from app.business_data.model import normalize
    from app.business_data.source import verify_vendored
    from tests.integration.conftest import migrate

    host, port, api = mailpit
    with disposable_database(seed=True, revision="0013_mail_receipt_canaries") as db:
        source = verify_vendored()
        import_sales_dataset(db.owner_engine, source, normalize(source), environment="test")
        to = user_id(db, RECIPIENT)
        owner_exec(db, "UPDATE users SET status = 'active' WHERE id = :u", {"u": to})
        settings = report_settings(
            db,
            stub_http_url,
            SMTP_HOST=host,
            SMTP_PORT=port,
            MAILPIT_API_URL=api,
            EMAIL_DISPATCH_LEASE_SECONDS=1,
        )

        # Before the upgrade: real drafts, approvals and queued sends (schema 0013).
        rows: dict[str, Any] = {}
        with pre_0023_drafts(), TestClient(create_app(settings)) as old:
            # Schema 0013 predates chat history (0017): this phase stands in for the old
            # workers, so the chat's history store is replaced by one that saves nothing.
            old.app.state.chat_history = _NoChatHistory()  # type: ignore[attr-defined]
            for case in (
                "dispatching",
                "requeued",
                "uncertain_received",
                "uncertain_lost",
                "fresh",
            ):
                _, _, rows[case] = queued(old, db, to)

        # What pre-0014 workers left behind (no email_smtp_attempts rows exist).
        def leave(case: str, sql: str) -> None:
            owner_exec(db, sql, {"k": rows[case].execution_key})

        leave(
            "dispatching",
            "UPDATE email_outbox SET status = 'dispatching', attempts = 1,"
            " claimed_at = now() - interval '1 hour' WHERE execution_key = :k",
        )
        # The old reconciliation re-queued an ambiguous attempt it could not find.
        leave(
            "requeued",
            "UPDATE email_outbox SET status = 'pending', attempts = 1,"
            " status_reason = 'reconciled_absent_retry', dispatched_at = NULL,"
            " claimed_at = now() - interval '1 hour' WHERE execution_key = :k",
        )
        for case in ("uncertain_received", "uncertain_lost"):
            leave(
                case,
                "UPDATE email_outbox SET status = 'uncertain', attempts = 1,"
                " status_reason = 'smtp_ambiguous', uncertain_since = now(),"
                " claimed_at = now() - interval '1 hour' WHERE execution_key = :k",
            )
        # Mailpit accepted that one before the old worker could record it.
        SmtpMailer(host, port, 5).send(
            build_message(
                sender="Enterprise AI OS <no-reply@eaios.local>",
                recipient=recipient_email(db),
                subject="pre-0014 attempt",
                body="accepted by Mailpit, never confirmed by the app",
                message_id=rows["uncertain_received"].message_id,
            ),
            "no-reply@eaios.local",
            recipient_email(db),
        )
        possibly_sent = ("dispatching", "requeued", "uncertain_received", "uncertain_lost")
        for case in possibly_sent:
            if case != "uncertain_received":
                assert mailpit_messages(api, rows[case].message_id) == []

        migrate(db, "head")

        def state(case: str) -> Any:
            return owner_exec(
                db,
                "SELECT status, status_reason, attempts FROM email_outbox WHERE execution_key = :k",
                {"k": rows[case].execution_key},
            ).one()

        migrated = {case: state(case) for case in possibly_sent}
        records = {case: smtp_attempts(db, rows[case].execution_key) for case in rows}
        assert state("fresh").status == "pending"

        mailer = CountingMailer(SmtpMailer(host, port, 5))
        with TestClient(create_app(settings, mailer=mailer)) as new:
            worker = app_state(new).action_worker
            for _ in range(3):
                worker.tick()
        assert mailer.calls == 1  # only the send that never had an attempt
        assert state("fresh").status == "delivered"
        assert len(mailpit_messages(api, rows["fresh"].message_id)) == 1
        received = state("uncertain_received")
        assert (received.status, received.status_reason) == ("delivered", "reconciled_found")
        assert len(mailpit_messages(api, rows["uncertain_received"].message_id)) == 1
        for case in ("dispatching", "requeued", "uncertain_lost"):
            final = state(case)
            assert final.status == "uncertain", case
            assert final.status_reason == "receipt_missing_after_smtp", case
            assert final.attempts == 1, case  # no new attempt
            assert mailpit_messages(api, rows[case].message_id) == [], case
        # What the migration itself did (checked after the behaviour above).
        for case in possibly_sent:
            assert records[case] == [1], case
            assert migrated[case].status == "uncertain", case
            assert migrated[case].status_reason == "pre_0014_attempt_possibly_sent", case
        assert records["fresh"] == []
        actions = owner_exec(
            db,
            "SELECT a.status FROM email_actions a JOIN email_outbox o ON o.action_id = a.id"
            " WHERE o.execution_key = :k",
            {"k": rows["requeued"].execution_key},
        ).scalar_one()
        assert actions == "uncertain"


# -- reconciliation fairness (migration 0020) ----------------------------------------------

SCAN_LIMIT = 50  # uncertain sends per action_work_due() call


class RecordingLookup:
    """Mailpit lookups in call order. ``on_find`` may hide a receipt or fail."""

    def __init__(self, inner: MailpitLookup, on_find: Callable[[str], bool]) -> None:
        self.inner, self.on_find, self.seen = inner, on_find, list[str]()

    def find(self, message_id: str, recipient: str) -> str | None:
        self.seen.append(message_id)
        return self.inner.find(message_id, recipient) if self.on_find(message_id) else None

    def take(self) -> list[str]:
        seen, self.seen = self.seen, []
        return seen


@contextmanager
def resolved_afterwards(db: DbHarness) -> Iterator[None]:
    """Resolve this test's uncertain sends so later scheduler passes are not affected."""

    clean = "SELECT count(*) FROM email_outbox WHERE status = 'uncertain'"
    assert owner_exec(db, clean).scalar_one() == 0
    try:
        yield
    finally:
        owner_exec(
            db,
            "UPDATE email_outbox SET status = 'failed', status_reason = 'test_cleanup'"
            " WHERE status IN ('pending', 'uncertain')",
        )


def add_uncertain(db: DbHarness, template: Any, count: int) -> list[str]:
    """``count`` sends that reached SMTP and have no receipt, copied from a real queued
    send, oldest first. All are newer than any uncertain send already there. Returns
    their Message-IDs in order."""

    message_ids = []
    with db.owner_engine.begin() as conn:
        for _ in range(count):
            p = {
                "k0": template.execution_key,
                "k": uuid.uuid4(),
                "a": uuid.uuid4(),
                "ap": uuid.uuid4(),
                "tok": secrets.token_hex(32),
            }
            p["m"] = f"<{p['k']}@eaios.local>"
            for sql in (
                "INSERT INTO email_actions (id, tenant_id, owner_user_id, source_run_id, version,"
                " status) SELECT :a, a.tenant_id, a.owner_user_id, a.source_run_id, a.version,"
                " 'uncertain' FROM email_actions a JOIN email_outbox o ON o.action_id = a.id"
                " WHERE o.execution_key = :k0",
                "INSERT INTO email_draft_versions (tenant_id, action_id, version,"
                " recipient_user_id, recipient_email, subject, body, source_sha256, draft_sha256)"
                " SELECT v.tenant_id, :a, v.version, v.recipient_user_id, v.recipient_email,"
                " v.subject, v.body, v.source_sha256, v.draft_sha256 FROM email_draft_versions v"
                " JOIN email_outbox o ON (o.action_id, o.version) = (v.action_id, v.version)"
                " WHERE o.execution_key = :k0",
                "INSERT INTO email_approvals (id, tenant_id, action_id, version, draft_sha256,"
                " actor_user_id, session_id, token_sha256, status, expires_at)"
                " SELECT :ap, p.tenant_id, :a, p.version, p.draft_sha256, p.actor_user_id,"
                " p.session_id, :tok, 'consumed', clock_timestamp() + interval '1 hour'"
                " FROM email_approvals p JOIN email_outbox o ON o.approval_id = p.id"
                " WHERE o.execution_key = :k0",
                "INSERT INTO email_outbox (execution_key, tenant_id, action_id, version,"
                " approval_id, message_id, status, status_reason, attempts, claimed_at,"
                " uncertain_since) SELECT :k, tenant_id, :a, version, :ap, :m, 'uncertain',"
                " 'smtp_ambiguous', 1, clock_timestamp(), clock_timestamp()"
                " FROM email_outbox WHERE execution_key = :k0",
                "INSERT INTO email_smtp_attempts (tenant_id, execution_key, attempt)"
                " SELECT tenant_id, :k, 1 FROM email_outbox WHERE execution_key = :k0",
            ):
                assert conn.execute(text(sql), p).rowcount == 1
            message_ids.append(p["m"])
    return message_ids


def template_send(client: TestClient, db: DbHarness, to: str) -> Any:
    """A real queued send to copy from, itself closed so no worker picks it up."""

    _, _, row = queued(client, db, to)
    owner_exec(
        db,
        "UPDATE email_outbox SET status = 'failed', status_reason = 'test_template'"
        " WHERE execution_key = :k",
        {"k": row.execution_key},
    )
    return row


def test_uncertain_sends_beyond_the_first_batch_are_reconciled_and_never_resent(
    make_client: Callable[..., TestClient],
    actions_db: DbHarness,
    recipient: str,
    mailpit: tuple[str, int, str],
) -> None:
    """60 emails that Mailpit really accepted but whose outcome the app lost. The receipts
    of the 50 oldest stay missing, which used to fill every scan for good."""

    host, port, api = mailpit
    total, tail_size = SCAN_LIMIT + 10, 10
    mailer = CountingMailer(SmtpMailer(host, port, 15))
    client = make_client(mailer=AcceptThenTimeout(mailer))  # type: ignore[arg-type]
    state = app_state(client)
    state.actions.dispatch = None
    worker, delivery = state.action_worker, state.email_delivery
    token = login(client, actions_db, FINANCE)
    run_id = publish_q1(client, token)

    with resolved_afterwards(actions_db):
        rows = []
        for _ in range(total):
            draft = create_draft(client, token, run_id, recipient)
            approval = approve(client, token, draft)
            assert send(client, token, draft, approval["approval_token"]).status_code == 202
            row = outbox(actions_db, draft["action_id"])
            result = delivery.deliver(row.execution_key, row.tenant_id)
            assert result == "ambiguous", (mailer.calls, result, mailer.last_failure)
            rows.append(row)
        assert mailer.calls == total
        ids = [row.message_id for row in rows]
        first, tail = ids[:SCAN_LIMIT], ids[SCAN_LIMIT:]
        missing = set(first)
        lookup = RecordingLookup(MailpitLookup(api), lambda m: m not in missing)
        delivery.lookup = lookup

        # Scan 1: exactly one batch, the oldest sends, all without a receipt.
        assert worker.tick() == {"reconcile": ["receipt_missing"] * SCAN_LIMIT}
        assert lookup.take() == first
        # Scan 2: the tail goes first and is resolved; the rest of the batch is retries.
        assert worker.tick() == {
            "reconcile": ["delivered"] * tail_size + ["receipt_missing"] * (SCAN_LIMIT - tail_size)
        }
        assert lookup.take() == tail + first[: SCAN_LIMIT - tail_size]
        # Scan 3: the misses keep rotating, starting with those scan 2 had no room for.
        worker.tick()
        assert lookup.take() == first[-tail_size:] + first[:-tail_size]

        finals = [outbox(actions_db, str(row.action_id)) for row in rows]
        for final in finals[:SCAN_LIMIT]:
            assert final.status == "uncertain"
            assert final.status_reason == "receipt_missing_after_smtp"
        for final in finals[SCAN_LIMIT:]:
            assert (final.status, final.status_reason) == ("delivered", "reconciled_found")
            assert final.reconcile_checks == 1
        # Receipts that turn up later are still found.
        missing.clear()
        assert worker.tick() == {"reconcile": ["delivered"] * SCAN_LIMIT}
        assert worker.tick() == {}

        # No email was handed to SMTP a second time.
        assert mailer.calls == total
        for row in rows:
            assert outbox(actions_db, str(row.action_id)).attempts == 1
            assert smtp_attempts(actions_db, row.execution_key) == [1]
            assert len(mailpit_messages(api, row.message_id)) == 1


@pytest.mark.parametrize("failure", [RuntimeError("bad row"), MailpitUnavailable("down")])
def test_failing_lookups_do_not_hold_the_front_of_the_scan(
    make_client: Callable[..., TestClient],
    actions_db: DbHarness,
    recipient: str,
    mailpit: tuple[str, int, str],
    failure: Exception,
) -> None:
    client = make_client()
    worker = app_state(client).action_worker
    template = template_send(client, actions_db, recipient)
    with resolved_afterwards(actions_db):
        ids = add_uncertain(actions_db, template, SCAN_LIMIT + 5)
        failing = set(ids[:SCAN_LIMIT])

        def fail(message_id: str) -> bool:
            if message_id in failing:
                raise failure
            return True

        worker.delivery.lookup = lookup = RecordingLookup(MailpitLookup(mailpit[2]), fail)
        outcome = "unavailable" if isinstance(failure, MailpitUnavailable) else "error"
        assert worker.tick() == {"reconcile": [outcome] * SCAN_LIMIT}
        assert lookup.take() == ids[:SCAN_LIMIT]
        assert worker.tick()["reconcile"][:5] == ["receipt_missing"] * 5
        assert lookup.take() == ids[SCAN_LIMIT:] + ids[: SCAN_LIMIT - 5]


def test_new_uncertain_sends_do_not_starve_older_ones(
    make_client: Callable[..., TestClient],
    actions_db: DbHarness,
    recipient: str,
    mailpit: tuple[str, int, str],
) -> None:
    """A full batch of new arrivals before every scan: a send already tried once is still
    tried again, because arrivals queue behind it."""

    client = make_client()
    worker = app_state(client).action_worker
    template = template_send(client, actions_db, recipient)
    with resolved_afterwards(actions_db):
        worker.delivery.lookup = lookup = RecordingLookup(MailpitLookup(mailpit[2]), lambda _: True)
        (old,) = add_uncertain(actions_db, template, 1)
        worker.tick()
        assert lookup.take() == [old]
        for _ in range(2):
            arrivals = add_uncertain(actions_db, template, SCAN_LIMIT)
            worker.tick()
            assert lookup.take() == [old, *arrivals[:-1]]
            owner_exec(
                actions_db,
                "UPDATE email_outbox SET status = 'failed' WHERE message_id = ANY(:m)",
                {"m": arrivals},
            )


def test_interrupted_reconciliation_resumes_after_the_row_it_died_on(
    make_client: Callable[..., TestClient],
    actions_db: DbHarness,
    recipient: str,
    mailpit: tuple[str, int, str],
) -> None:
    client = make_client()
    worker = app_state(client).action_worker
    template = template_send(client, actions_db, recipient)
    with resolved_afterwards(actions_db):
        ids = add_uncertain(actions_db, template, SCAN_LIMIT + 5)
        deadly = {ids[2]}

        def die(message_id: str) -> bool:
            if message_id in deadly:
                raise SimulatedCrash(message_id)
            return True

        worker.delivery.lookup = lookup = RecordingLookup(MailpitLookup(mailpit[2]), die)
        with pytest.raises(SimulatedCrash):
            worker.tick()
        assert lookup.take() == ids[:3]
        # The next pass carries on behind the row that killed the worker.
        worker.tick()
        assert lookup.take() == ids[3 : 3 + SCAN_LIMIT]
        deadly.clear()
        worker.tick()
        assert lookup.take()[:5] == ids[3 + SCAN_LIMIT :] + ids[:3]


def test_overlapping_reconciliation_passes_do_not_repeat_each_others_lookups(
    make_client: Callable[..., TestClient],
    actions_db: DbHarness,
    recipient: str,
    mailpit: tuple[str, int, str],
) -> None:
    """Beat starts a second pass while the first is still in its first lookup."""

    client = make_client()
    worker = app_state(client).action_worker
    template = template_send(client, actions_db, recipient)
    with resolved_afterwards(actions_db):
        ids = add_uncertain(actions_db, template, SCAN_LIMIT + 5)
        second: list[dict[str, list[str]]] = []

        def overlap(_: str) -> bool:
            if not second:
                second.append({})  # only once, not for the second pass's own lookups
                second[0] = worker.tick()
            return True

        worker.delivery.lookup = lookup = RecordingLookup(MailpitLookup(mailpit[2]), overlap)
        outcomes = worker.tick()
        # The second pass took over the 49 rows the first had not reached, plus the next.
        assert second == [{"reconcile": ["receipt_missing"] * SCAN_LIMIT}]
        assert outcomes == {
            "reconcile": ["receipt_missing"] + ["already_attempted"] * (SCAN_LIMIT - 1)
        }
        assert lookup.take() == ids[: SCAN_LIMIT + 1]  # each looked up once
        worker.tick()
        assert lookup.take()[:5] == [*ids[SCAN_LIMIT + 1 :], ids[0]]


def test_a_pass_overtaken_after_its_claim_does_not_look_the_receipt_up(
    make_client: Callable[..., TestClient],
    actions_db: DbHarness,
    recipient: str,
    mailpit: tuple[str, int, str],
) -> None:
    """Scan A commits its claim and pauses. Scan B, started later, claims the same row and
    finds no receipt. A then resumes: its claim is stale, so only B reaches Mailpit."""

    host, port, api = mailpit
    mailer = CountingMailer(SmtpMailer(host, port, 5))
    client = make_client(mailer=mailer)
    worker = app_state(client).action_worker
    template = template_send(client, actions_db, recipient)

    def row() -> Any:
        return owner_exec(
            actions_db, "SELECT * FROM email_outbox WHERE message_id = :m", {"m": message_id}
        ).one()

    with resolved_afterwards(actions_db):
        (message_id,) = add_uncertain(actions_db, template, 1)
        running = "A"
        looked_up_by: list[str] = []
        scan_b: list[dict[str, list[str]]] = []

        def record(_: str) -> bool:
            looked_up_by.append(running)
            return True

        def pause_a(_: Any) -> None:
            nonlocal running
            worker.delivery.hooks.clear()  # B itself is not paused
            assert row().reconcile_checks == 1  # A's claim is committed
            running = "B"
            scan_b.append(worker.tick())
            assert row().reconcile_checks == 2
            running = "A"

        worker.delivery.lookup = RecordingLookup(MailpitLookup(api), record)
        worker.delivery.hooks["reconcile_claimed"] = pause_a
        scan_a = worker.tick()

        assert scan_b == [{"reconcile": ["receipt_missing"]}]
        assert scan_a == {"reconcile": ["superseded"]}
        assert looked_up_by == ["B"]
        final = row()
        assert (final.status, final.reconcile_checks) == ("uncertain", 2)
        assert final.status_reason == "receipt_missing_after_smtp"

        # A worker that dies right after its claim does not block the next pass.
        worker.delivery.hooks["reconcile_claimed"] = _crash
        with pytest.raises(SimulatedCrash):
            worker.tick()
        worker.delivery.hooks.clear()
        assert looked_up_by == ["B"]
        assert worker.tick() == {"reconcile": ["receipt_missing"]}
        assert looked_up_by == ["B", "A"]

        assert mailer.calls == 0 and row().attempts == 1
        assert smtp_attempts(actions_db, final.execution_key) == [1]


def due_function(db: DbHarness) -> dict[str, Any]:
    """Definition and privileges of ``action_work_due``, without database-specific names."""

    row = owner_exec(
        db,
        "SELECT pg_get_functiondef(p.oid) AS definition, p.proowner::regrole::text AS owner,"
        " p.prosecdef, p.provolatile::text AS volatility,"
        " ARRAY(SELECT CASE WHEN x.grantee = 0 THEN 'PUBLIC' ELSE x.grantee::regrole::text END"
        "       || ':' || x.privilege_type FROM aclexplode(p.proacl) x ORDER BY 1) AS acl"
        " FROM pg_proc p WHERE p.proname = 'action_work_due'",
    ).one()
    names = {db.owner_role: "owner", db.app_role: "app"}
    return {
        "definition": row.definition,
        "owner": names[row.owner],
        "security_definer": row.prosecdef,
        "volatility": row.volatility,
        "acl": sorted(
            f"{names.get(role, role)}:{privilege}"
            for role, privilege in (entry.split(":") for entry in row.acl)
        ),
    }


def test_migration_0020_from_its_predecessor_keeps_sends_grants_and_function_boundary(
    actions_db: DbHarness, stub_http_url: str, mailpit: tuple[str, int, str]
) -> None:
    from alembic import command
    from alembic.config import Config

    from app.business_data.loader import import_sales_dataset
    from app.business_data.model import normalize
    from app.business_data.source import verify_vendored
    from tests.integration.conftest import migrate

    host, port, api = mailpit
    predecessor = "0018_manual_sync_recovery"
    with disposable_database(seed=True, revision=predecessor) as db:
        source = verify_vendored()
        import_sales_dataset(db.owner_engine, source, normalize(source), environment="test")
        to = user_id(db, RECIPIENT)
        owner_exec(db, "UPDATE users SET status = 'active' WHERE id = :u", {"u": to})
        settings = report_settings(
            db, stub_http_url, SMTP_HOST=host, SMTP_PORT=port, MAILPIT_API_URL=api
        )
        with pre_0023_drafts(), TestClient(create_app(settings)) as old:
            template = template_send(old, db, to)
        ids = add_uncertain(db, template, SCAN_LIMIT + 5)
        before = due_function(db)
        assert before["acl"] == ["app:EXECUTE", "owner:EXECUTE"]
        assert before["security_definer"] and before["volatility"] == "s"
        rows_sql = (
            "SELECT to_jsonb(o) - 'reconcile_attempted_at' FROM email_outbox o"
            " ORDER BY execution_key"
        )
        rows = owner_exec(db, rows_sql).scalars().all()

        migrate(db, "0020_email_reconcile_fairness")

        after = due_function(db)
        assert "ORDER BY coalesce" in after["definition"]
        assert {**after, "definition": ""} == {**before, "definition": ""}
        # A database created at head (the module's own) ends up the same.
        assert due_function(actions_db) == after
        assert owner_exec(db, rows_sql).scalars().all() == rows  # no send state changed

        # As the application role: sends that were uncertain before the upgrade are all
        # reached within two scans, oldest first, and nothing is sent.
        migrate(db, "head")
        mailer = CountingMailer(SmtpMailer(host, port, 5))
        lookup = RecordingLookup(MailpitLookup(api), lambda _: True)
        with TestClient(create_app(settings, mailer=mailer, mail_lookup=lookup)) as new:
            worker = app_state(new).action_worker
            worker.tick()
            assert lookup.take() == ids[:SCAN_LIMIT]
            worker.tick()
            assert lookup.take()[:5] == ids[SCAN_LIMIT:]
        assert mailer.calls == 0

        # The app role writes the new column only inside the row's own tenant.
        engine = create_app_engine(db.app_url, pool_size=1)
        update = text("UPDATE email_outbox SET reconcile_attempted_at = clock_timestamp()")
        try:
            with tenant_transaction(engine, db.foundation.tenants["isolation-test"].id) as conn:
                assert conn.execute(update).rowcount == 0
            with tenant_transaction(engine, template.tenant_id) as conn:
                assert conn.execute(update).rowcount == len(rows)
        finally:
            engine.dispose()
        assert not owner_exec(
            db,
            "SELECT has_function_privilege(:r, 'action_work_due(integer, integer)', 'EXECUTE')",
            {"r": db.report_role},
        ).scalar_one()

        config = Config("alembic.ini")
        config.attributes["url"] = db.owner_url
        with pytest.MonkeyPatch.context() as env:
            env.setenv("EAIOS_APP_DB_ROLE", db.app_role)
            env.setenv("EAIOS_REPORT_DB_ROLE", db.report_role)
            command.downgrade(config, predecessor)
        assert due_function(db) == before
        migrate(db, "head")
        assert due_function(db) == after


# -- PDF attachments: retries, render failures, older drafts, tampering --------------------


class FirstAttemptNotSent:
    """Records every message it is handed; the first attempt fails before DATA."""

    def __init__(self, real: SmtpMailer) -> None:
        self.real = real
        self.messages: list[EmailMessage] = []

    def send(self, message: EmailMessage, sender: str, recipient: str) -> Accepted:
        self.messages.append(message)
        if len(self.messages) == 1:
            raise NotSent("connect: simulated")
        return self.real.send(message, sender, recipient)


def _pdf_parts(message: EmailMessage) -> list[tuple[str | None, bytes]]:
    return [
        (part.get_filename(), part.get_content())
        for part in message.iter_attachments()
        if part.get_content_type() == "application/pdf"
    ]


def test_a_retry_sends_the_same_approved_attachment_bytes(
    make_client: Callable[..., TestClient],
    actions_db: DbHarness,
    recipient: str,
    mailpit: tuple[str, int, str],
) -> None:
    mailer = FirstAttemptNotSent(SmtpMailer(mailpit[0], mailpit[1], 5))
    client = make_client(mailer=mailer)
    app_state(client).actions.dispatch = None
    token, draft, approval = flow_to_approval(client, actions_db, recipient)
    assert send(client, token, draft, approval["approval_token"]).status_code == 202
    worker = app_state(client).action_worker
    assert worker.tick()["deliver"] == ["not_sent"]
    assert worker.tick()["deliver"] == ["delivered"]

    first, second = mailer.messages
    assert first["Message-ID"] == second["Message-ID"]
    ((name_1, bytes_1),) = _pdf_parts(first)
    ((name_2, bytes_2),) = _pdf_parts(second)
    assert name_1 == name_2 == draft["attachment"]["filename"]
    assert bytes_1 == bytes_2
    assert hashlib.sha256(bytes_2).hexdigest() == draft["attachment"]["sha256"]
    row = outbox(actions_db, draft["action_id"])
    (message,) = mailpit_messages(mailpit[2], row.message_id)
    ((_, content),) = mailpit_attachments(mailpit[2], message["ID"])
    assert content == bytes_2


def _failing_pdf(*_args: Any, **_kwargs: Any) -> Any:
    from app.actions.pdf import PdfRenderError

    raise PdfRenderError("simulated")


def test_a_pdf_that_cannot_be_rendered_is_reported_before_any_draft_exists(
    make_client: Callable[..., TestClient],
    actions_db: DbHarness,
    recipient: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = make_client()
    token = login(client, actions_db, FINANCE)
    run_id = publish_q1(client, token)
    before = owner_exec(actions_db, "SELECT count(*) FROM email_actions").scalar_one()
    monkeypatch.setattr("app.actions.service.render_report_pdf", _failing_pdf)
    r = client.post(
        "/api/v1/actions/email-drafts",
        json={"source_run_id": run_id, "recipient_user_id": recipient},
        headers=auth(token),
    )
    assert r.status_code == 422, r.text
    error = r.json()["error"]
    assert error["code"] == "attachment_render_failed"
    assert "PDF attachment" in error["message"] and "nothing was sent" in error["message"]
    assert owner_exec(actions_db, "SELECT count(*) FROM email_actions").scalar_one() == before
    assert "email.draft:deny:attachment_render_failed" in audit_reasons(actions_db, run_id)

    # A scheduled briefing records the same reason on its occurrence, with no draft.
    schedule = create_schedule(client, token, recipient)
    occ = run_schedule(client, actions_db, schedule["schedule_id"])
    assert occ.status == "blocked" and occ.status_reason == "attachment_render_failed"
    assert occ.action_id is None


def test_a_draft_from_before_attachments_is_still_sent_exactly_as_reviewed(
    make_client: Callable[..., TestClient],
    actions_db: DbHarness,
    recipient: str,
    mailpit: tuple[str, int, str],
) -> None:
    """A version stored before migration 0023 has no attachment: its hash still verifies
    and it is delivered as the plain-text message it always was, with no PDF added."""

    from app.actions.render import draft_sha256, render_report

    client = make_client()
    token = login(client, actions_db, FINANCE)
    run_id = publish_q1(client, token)
    result = owner_exec(
        actions_db, "SELECT result FROM report_runs WHERE id = :r", {"r": run_id}
    ).scalar_one()
    subject, body = render_report(result, "Finance Reader")  # the pre-0023 long body
    tenant = actions_db.foundation.tenants["niletech"].id
    action_id = uuid.uuid4()
    template = create_draft(client, token, run_id, recipient)  # for owner and source sha
    src = owner_exec(
        actions_db,
        "SELECT source_sha256, recipient_email FROM email_draft_versions WHERE action_id = :a",
        {"a": template["action_id"]},
    ).one()
    sha = draft_sha256(
        tenant_id=tenant,
        action_id=action_id,
        version=1,
        recipient_user_id=uuid.UUID(recipient),
        recipient_email=src.recipient_email,
        subject=subject,
        body=body,
        source_sha=src.source_sha256,
    )
    params = {
        "a": action_id,
        "t": tenant,
        "o": user_id(actions_db, FINANCE),
        "r": run_id,
        "ru": recipient,
        "re": src.recipient_email,
        "s": subject,
        "b": body,
        "src": src.source_sha256,
        "d": sha,
    }
    owner_exec(
        actions_db,
        "INSERT INTO email_actions (id, tenant_id, owner_user_id, source_run_id)"
        " VALUES (:a, :t, :o, :r)",
        params,
    )
    owner_exec(
        actions_db,
        "INSERT INTO email_draft_versions (tenant_id, action_id, version, recipient_user_id,"
        " recipient_email, subject, body, source_sha256, draft_sha256)"
        " VALUES (:t, :a, 1, :ru, :re, :s, :b, :src, :d)",
        params,
    )
    legacy = client.get(f"/api/v1/actions/email-drafts/{action_id}", headers=auth(token)).json()
    assert legacy["draft_sha256"] == sha
    assert not legacy["has_attachment"] and legacy["attachment"] is None
    assert open_attachment(client, token, legacy).status_code == 404
    approval = approve(client, token, legacy)
    assert send(client, token, legacy, approval["approval_token"]).status_code == 202
    row = wait_outbox(actions_db, str(action_id), {"delivered"})
    (message,) = mailpit_messages(mailpit[2], row.message_id)
    full = mailpit_body(mailpit[2], message["ID"])
    assert Q1_NET in full["Text"] and not full.get("Attachments")


def test_stored_attachments_cannot_be_changed_and_a_mismatch_blocks_delivery(
    make_client: Callable[..., TestClient],
    actions_db: DbHarness,
    recipient: str,
    mailpit: tuple[str, int, str],
) -> None:
    client = make_client()
    app_state(client).actions.dispatch = None
    token, draft, approval = flow_to_approval(client, actions_db, recipient)
    sha = draft["attachment"]["sha256"]
    with pytest.raises(Exception, match=r"immutable|not allowed|reject"):
        owner_exec(
            actions_db,
            "UPDATE email_attachments SET filename = 'other.pdf' WHERE action_id = :a",
            {"a": draft["action_id"]},
        )
    # The database refuses bytes whose digest is not the stored one, and non-PDF bytes.
    tenant = actions_db.foundation.tenants["niletech"].id
    for content, digest in (
        (b"%PDF-1.7 something else", sha),
        (b"<html>not a pdf</html>", hashlib.sha256(b"<html>not a pdf</html>").hexdigest()),
    ):
        with pytest.raises(Exception, match="check constraint"):
            owner_exec(
                actions_db,
                "INSERT INTO email_attachments (tenant_id, action_id, sha256, filename,"
                " content_type, size_bytes, content) VALUES (:t, :a, :s, 'x.pdf',"
                " 'application/pdf', :n, :c)",
                {
                    "t": tenant,
                    "a": draft["action_id"],
                    "s": digest,
                    "n": len(content),
                    "c": content,
                },
            )
    # The app role can read and add attachments, never change them.
    engine = create_app_engine(actions_db.app_url, pool_size=1)
    try:
        with (
            pytest.raises(Exception, match="permission denied"),
            tenant_transaction(engine, tenant) as conn,
        ):
            conn.execute(
                text("UPDATE email_attachments SET filename = 'x.pdf' WHERE action_id = :a"),
                {"a": draft["action_id"]},
            )
    finally:
        engine.dispose()

    # Even a change made around the trigger (by the database owner) is caught before SMTP.
    assert send(client, token, draft, approval["approval_token"]).status_code == 202
    owner_exec(actions_db, "ALTER TABLE email_attachments DISABLE TRIGGER USER")
    try:
        owner_exec(
            actions_db,
            "UPDATE email_attachments SET filename = 'renamed.pdf' WHERE action_id = :a",
            {"a": draft["action_id"]},
        )
    finally:
        owner_exec(actions_db, "ALTER TABLE email_attachments ENABLE TRIGGER USER")
    assert app_state(client).action_worker.tick()["deliver"] == ["blocked"]
    row = outbox(actions_db, draft["action_id"])
    assert row.status == "blocked" and row.status_reason == "attachment_integrity"
    assert mailpit_messages(mailpit[2], row.message_id) == []


def test_recipients_for_a_report_mark_who_may_see_it(
    make_client: Callable[..., TestClient], actions_db: DbHarness
) -> None:
    """Review Dec 10 (F8): ?run_id= marks each person with the send check's decision."""

    client = make_client()
    token = login(client, actions_db, FINANCE)
    run_id = publish_q1(client, token)
    plain = client.get("/api/v1/actions/recipients", headers=auth(token))
    assert plain.status_code == 200
    assert all(r["can_receive"] is None for r in plain.json())
    marked = client.get(f"/api/v1/actions/recipients?run_id={run_id}", headers=auth(token))
    assert marked.status_code == 200
    can = {r["user_id"]: r["can_receive"] for r in marked.json()}
    assert can[user_id(actions_db, FINANCE)] is True
    assert can[user_id(actions_db, "niletech/board-member")] is False
    assert can[user_id(actions_db, "niletech/denied-reader")] is False
    # Someone else's report is not found, and reveals nothing.
    sales = login(client, actions_db, "niletech/sales-reader")
    r = client.get(f"/api/v1/actions/recipients?run_id={run_id}", headers=auth(sales))
    assert r.status_code == 404
