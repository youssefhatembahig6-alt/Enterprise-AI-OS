"""Current-state checks shared by drafting, approval, send and worker dispatch.

Every check reads PostgreSQL now (tenant RLS in force); nothing is taken from the
request, the approval or an earlier snapshot. Returns a reason code or ``None``.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any
from uuid import UUID

from sqlalchemy import Connection, text

from app.actions import store
from app.actions.render import source_sha256
from app.config import Settings
from app.google.mailbox import grant_sql, mailbox_owner
from app.reporting import store as report_store
from app.reporting.contracts import RunStatus
from app.reporting.service import content_decision
from app.repositories.identity import load_subject
from app.security.google_accounts import load_google_emails_by_local
from app.tenancy.config import load_settings

ACTIONS_PACK = "actions"
MAIL_CONNECTOR = "mailpit"
GMAIL_CONNECTOR = "gmail"
SUPPORTED_SOURCE_KINDS = frozenset({"report"})
# ADR 0604 item 5: a separately gated source, a published Drive-only document answer.
DRIVE_ANSWER_KIND = "documents"
GMAIL_SCOPE = "https://www.googleapis.com/auth/gmail.send"


@dataclass(frozen=True, slots=True)
class DeliveryBinding:
    """What a Gmail draft version binds: provider, connected sender, generation."""

    provider: str
    sender_email: str
    connection_generation: int


def source_kind(run: report_store.RunRow) -> str:
    return "drive_answer" if run.kind == DRIVE_ANSWER_KIND else "report"


def drive_answer_problem(conn: Connection, run: report_store.RunRow) -> str | None:
    """A Drive answer is an email source only while it is a published, fully cited
    answer from OAuth Drive PDFs whose cited versions are still current. Every cited
    span must have its immutable ``answer_sources`` row (fail closed otherwise)."""

    if run.source_scope != "drive" or not isinstance(run.result, dict):
        return "unsupported_source"
    answer: list[Any] = run.result.get("answer") or []
    citations: list[Any] = run.result.get("citations") or []
    if not answer or not citations:
        return "unsupported_source"  # uncited or abstained
    if any(not (sentence.get("citations") or []) for sentence in answer):
        return "unsupported_source"  # partly uncited ("not stated") answers are excluded
    cited_ids = {str(c.get("citation_id")) for c in citations}
    rows = conn.execute(
        text(
            """
            SELECT a.citation_id, a.document_id, a.version, a.generation,
                   d.current_version, d.active_generation, d.deleted_at, d.source,
                   cs.auth_mode, cs.content_filter
              FROM answer_sources a
              LEFT JOIN documents d ON d.tenant_id = a.tenant_id AND d.id = a.document_id
              LEFT JOIN resources r ON r.tenant_id = a.tenant_id AND r.id = a.document_id
              LEFT JOIN connector_sources cs ON cs.tenant_id = r.tenant_id AND cs.id = r.source_id
             WHERE a.run_id = :run
            """
        ),
        {"run": run.id},
    ).all()
    if {r.citation_id for r in rows} != cited_ids:
        return "evidence_incomplete"
    by_id = {str(c.get("citation_id")): c for c in citations}
    for r in rows:
        if (
            r.source != "google_drive"
            or r.auth_mode != "google_oauth"
            or (r.content_filter != "pdf_only")
        ):
            return "unsupported_source"  # mixed or non-PDF evidence
        cited = by_id[r.citation_id]
        if int(cited.get("version", -1)) != r.version or str(cited.get("document_id")) != str(
            r.document_id
        ):
            return "evidence_incomplete"
        if (
            r.deleted_at is not None
            or r.current_version != r.version
            or r.active_generation != r.generation
        ):
            return "evidence_changed"
    return None


def provider_problem(
    conn: Connection,
    settings: Settings | None,
    *,
    binding: DeliveryBinding | None,
    owner_user_id: UUID,
    origin: str,
    recipient_email: str | None,
    delivery: bool,
) -> str | None:
    """Gmail (ADR 0604 item 4): manual sends by the bound sender to allowlisted
    recipients, on the same connection generation, behind the deployment kill switch."""

    if binding is None:
        return None
    if binding.provider != "gmail" or settings is None:
        return "provider_unavailable"
    if GMAIL_CONNECTOR not in load_settings(conn).enabled_connectors:
        return "gmail_connector_disabled"
    if delivery and not settings.gmail_live_send_enabled:
        return "gmail_live_send_disabled"
    if origin != "user":
        return "gmail_manual_only"
    personal = mailbox_owner(settings, owner_user_id)
    connection = conn.execute(
        grant_sql(
            conn,
            personal,
            "SELECT status, gmail_enabled, granted_scopes, generation, google_email,"
            " authorized_by FROM google_connections",
        )
    ).one_or_none()
    if (
        connection is None
        or connection.status != "active"
        or not connection.gmail_enabled
        or GMAIL_SCOPE not in (connection.granted_scopes or [])
    ):
        return "gmail_not_connected"
    if (
        connection.generation != binding.connection_generation
        or connection.google_email != binding.sender_email
    ):
        return "gmail_sender_changed"
    account = (settings.google_demo_account or "").strip().lower()
    owner = store.load_user(conn, owner_user_id)
    if personal:
        mapped = load_google_emails_by_local(settings.google_signin_client_file)
        if (
            owner is None
            or connection.authorized_by != owner_user_id
            or mapped.get(owner.email.lower()) != binding.sender_email
        ):
            return "gmail_sender_not_authorized"
        if recipient_email is not None and (
            recipient_email.lower() not in mapped.values()
            or recipient_email.lower() == binding.sender_email
        ):
            return "recipient_not_allowlisted"
        return None
    if (
        owner is None
        or connection.authorized_by != owner_user_id
        or owner.email.lower() != account
        or binding.sender_email != account
    ):
        return "gmail_sender_not_authorized"
    if recipient_email is not None and recipient_email.lower() not in (
        settings.gmail_demo_recipients
    ):
        return "recipient_not_allowlisted"
    return None


@dataclass(frozen=True, slots=True)
class GateResult:
    reason: str | None
    run: report_store.RunRow | None = None
    recipient: store.UserRow | None = None

    @property
    def ok(self) -> bool:
        return self.reason is None


def capability(conn: Connection, *, delivery: bool, provider: str = "mailpit") -> str | None:
    settings = load_settings(conn)
    if ACTIONS_PACK not in settings.enabled_packs:
        return "pack_disabled"
    if delivery and provider == "mailpit" and MAIL_CONNECTOR not in settings.enabled_connectors:
        return "connector_disabled"
    return None


def resolve_recipient(recipient: store.UserRow, settings: Settings | None) -> store.UserRow | None:
    """When 19-account Google sign-in is configured, replace the internal role email
    with the configured Google address and exclude unmapped legacy/demo accounts."""

    if settings is None or not settings.google_signin_client_file:
        return recipient
    mapped = load_google_emails_by_local(settings.google_signin_client_file)
    if not mapped:
        return recipient
    google_email = mapped.get(recipient.email.lower())
    if google_email is None:
        return None
    return replace(recipient, email=google_email)


def check(
    conn: Connection,
    *,
    owner_user_id: UUID,
    source_run_id: UUID,
    recipient_user_id: UUID,
    delivery: bool,
    expected_source_sha: str | None = None,
    expected_email: str | None = None,
    binding: DeliveryBinding | None = None,
    settings: Settings | None = None,
    origin: str = "user",
) -> GateResult:
    """Sender, tenant configuration, source, recipient and (Gmail) provider, in that
    order. A Drive answer source also proves its evidence is complete and current."""

    sender = load_subject(conn, owner_user_id)
    if sender is None or not sender.active:
        return GateResult("sender_inactive")
    provider = binding.provider if binding is not None else "mailpit"
    if reason := capability(conn, delivery=delivery, provider=provider):
        return GateResult(reason)
    run = report_store.load_run(conn, source_run_id, owner_user_id)
    if run is None or run.status is not RunStatus.PUBLISHED or run.result is None:
        return GateResult("source_unavailable")
    if run.kind == DRIVE_ANSWER_KIND:
        if reason := drive_answer_problem(conn, run):
            return GateResult(reason, run)
    elif run.kind not in SUPPORTED_SOURCE_KINDS:
        return GateResult("unsupported_source", run)
    if not content_decision(conn, owner_user_id, run).allowed:
        return GateResult("source_access_revoked", run)
    if expected_source_sha is not None and source_sha256(run.result) != expected_source_sha:
        return GateResult("source_changed", run)
    recipient = store.load_user(conn, recipient_user_id)
    if recipient is None:
        return GateResult("recipient_not_found", run)
    if not recipient.active:
        return GateResult("recipient_inactive", run, recipient)
    resolved = resolve_recipient(recipient, settings)
    if resolved is None:
        return GateResult("recipient_not_found", run, recipient)
    recipient = resolved
    if expected_email is not None and recipient.email.lower() != expected_email.lower():
        return GateResult("recipient_changed", run, recipient)
    if not content_decision(conn, recipient_user_id, run).allowed:
        return GateResult("recipient_not_authorized", run, recipient)
    if reason := provider_problem(
        conn,
        settings,
        binding=binding,
        owner_user_id=owner_user_id,
        origin=origin,
        recipient_email=recipient.email,
        delivery=delivery,
    ):
        return GateResult(reason, run, recipient)
    return GateResult(None, run, recipient)
