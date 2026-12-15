"""Outbox delivery, crash recovery and reconciliation (worker side).

State machine of ``email_outbox.status`` (ADR 0601)::

    pending --claim--> dispatching --250--> delivered
       ^                   |  |
       |                   |  +-- not sent (before DATA) --> pending (retry, same key)
       |                   |  +-- 5xx rejection ----------> failed
       |                   |  +-- ambiguous after DATA ---> uncertain
       |                   +-- lease expired (crash) -----> uncertain
       |                                                        |
       +--- never reached SMTP (no SMTP-start record) <---------+--> delivered (found)
                                                                |
                         SMTP may have been reached and the receipt is missing:
                         stays uncertain (never re-sent automatically)
    pending/dispatching --re-check fails at claim or handoff--> blocked
    pending --owner cancels--> cancelled

The claim commits ``dispatching`` *before* any byte goes to SMTP, so a crash at any
later point leaves a row that recovery can see. The handoff transaction re-checks
access under the tenant policy-epoch lock and keeps that lock through SMTP, so access
lost after the claim blocks the send. An ``uncertain`` row is re-sent only if a durable
SMTP-start record proves its attempt never reached SMTP; otherwise it must be found in
Mailpit by its Message-ID (delivered) or it stays uncertain. A retry re-runs every access check and
reuses the same execution key and Message-ID.

A draft version with a PDF attachment is sent with the stored, reviewed bytes: the file
name and SHA-256 are part of the approved draft hash, and the bytes are re-read and
re-hashed at claim and at handoff (``attachment_integrity`` blocks the send otherwise).
Nothing is re-rendered at send time, so every attempt carries the same attachment.

Lock order everywhere: tenant policy epoch (share) -> email_actions -> email_outbox ->
email_approvals.

Gmail rows (ADR 0604 item 4) follow the same states. The access token is obtained
between the claim and the handoff (never while the handoff holds its locks), and the
handoff re-checks the provider binding: live-send switch, connection, generation,
sender and recipient allowlist. The SMTP-start record doubles as the provider-attempt
marker. A Gmail row is never looked up in Mailpit and never rerouted: an attempt that may
have reached Google stays ``uncertain`` (``gmail_outcome_unknown``) for an operator.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import Engine, text

from app.actions import gate, store
from app.actions.integrity import attachment_problem, version_sha
from app.actions.mail import (
    Ambiguous,
    MailAttachment,
    Mailer,
    MailLookup,
    MailpitUnavailable,
    NotSent,
    Rejected,
    build_message,
)
from app.config import Settings
from app.db.engine import contextless_transaction, create_app_engine, tenant_transaction
from app.google.gmail import AuthFailed, GmailSender
from app.repositories.audit import record_audit_event

logger = logging.getLogger("eaios.actions")

Hook = Callable[[store.OutboxRow], None]


@dataclass
class EmailDelivery:
    engine: Engine
    settings: Settings
    mailer: Mailer
    lookup: MailLookup
    # Test-only fault injection points: "claim_locked" (claim holds the action and
    # outbox locks), "before_smtp" (after the claim committed, before the handoff
    # recheck), "smtp_started" (SMTP-start record committed, nothing sent yet),
    # "after_accept" (Mailpit returned 250, confirmation not committed) and
    # "reconcile_claimed" (reconciliation claim committed, nothing looked up yet).
    hooks: dict[str, Hook] = field(default_factory=dict)
    # SMTP-start records are written while the handoff holds a pooled connection and
    # row locks. A separate small engine keeps that insert (which never waits on row
    # locks) from competing with transactions queued behind those locks for the main
    # pool, which could otherwise exhaust it and stall the handoff.
    marker_engine: Engine | None = None
    # ADR 0604: Gmail delivery. ``google_tokens(tenant_id, owner)`` returns a Gmail access token
    # (raises ``GoogleUnavailable``); ``on_auth_failure(tenant_id, code, owner)`` marks the
    # connection for reconnection after a definitive refusal.
    gmail: GmailSender | None = None
    google_tokens: Callable[[UUID, UUID], Any] | None = None
    on_auth_failure: Callable[[UUID, str, UUID], None] | None = None

    def __post_init__(self) -> None:
        if self.marker_engine is None:
            self.marker_engine = create_app_engine(
                self.engine.url.render_as_string(hide_password=False),
                pool_size=1,
                application_name="eaios-smtp-markers",
            )

    def close(self) -> None:
        if self.marker_engine is not None:
            self.marker_engine.dispose()

    # Dispatcher protocol (InlineDispatcher / Celery task call this).
    def run_job(self, execution_key: UUID, tenant_id: UUID) -> str:
        return self.deliver(execution_key, tenant_id)

    def _audit(
        self,
        conn: Any,
        row: store.OutboxRow,
        owner: UUID | None,
        decision: str,
        reason: str,
        **extra: Any,
    ) -> None:
        record_audit_event(
            conn,
            request_id=None,
            tenant_id=row.tenant_id,
            user_id=owner,
            event_type="action.email",
            action="email.deliver",
            decision=decision,
            reason=reason,
            details={
                "action_id": str(row.action_id),
                "execution_key": str(row.execution_key),
                "attempt": row.attempts,
                **extra,
            },
        )

    # -- delivery ------------------------------------------------------------------

    def deliver(self, execution_key: UUID, tenant_id: UUID) -> str:
        """Claim, then hand off under a recheck that holds the locks through SMTP.

        1. ``_claim`` commits ``dispatching`` before any SMTP traffic, so a crash at any
           later point leaves a row recovery can see.
        2. ``_handoff`` opens a new transaction, takes the tenant policy-epoch share lock
           and the action and outbox row locks, re-runs every check, and only then
           talks SMTP and records the outcome in that same transaction. An
           authorization change (it raises the policy epoch) therefore either commits
           before the recheck and blocks the send, or waits until the handoff is over:
           access lost after the claim can never be missed. A process that dies during
           the handoff releases the locks and rolls back to ``dispatching``.
        """

        claim = self._claim(execution_key, tenant_id)
        if isinstance(claim, str):
            return claim
        claimed, owner = claim
        token: Any = None
        if claimed.provider == "gmail":
            token = self._gmail_token(claimed, owner)
            if isinstance(token, str):
                return token
        if hook := self.hooks.get("before_smtp"):
            hook(claimed)
        outcome = self._handoff(claimed, token)
        if outcome == "gmail_auth_failed" and self.on_auth_failure is not None:
            # After the handoff committed: marking the connection raises the policy epoch,
            # which must not wait on this worker's own share lock.
            self.on_auth_failure(claimed.tenant_id, "gmail_auth_failed", owner)
        return outcome

    def _gmail_token(self, claimed: store.OutboxRow, owner: UUID) -> Any:
        """A Gmail access token, obtained outside the handoff's locks. A refusal blocks
        the send; a transient failure puts it back to ``pending`` (nothing was sent: no
        provider-attempt record exists for this attempt)."""

        from app.google.service import GoogleUnavailable  # noqa: PLC0415 - avoid cycle

        if self.gmail is None or self.google_tokens is None:
            return self._release(claimed, "gmail_not_configured", retry=False)
        try:
            return self.google_tokens(claimed.tenant_id, owner)
        except GoogleUnavailable as exc:
            transient = exc.code in ("google_unavailable",)
            return self._release(claimed, exc.code, retry=transient)

    def _release(self, claimed: store.OutboxRow, reason: str, *, retry: bool) -> str:
        with tenant_transaction(self.engine, claimed.tenant_id) as conn:
            conn.execute(text("SELECT lock_tenant_policy_epoch()"))
            locked = store.lock_action_then_outbox(conn, claimed.execution_key)
            if locked is None or isinstance(locked, str):
                return "missing"
            action, row = locked
            if row.status != "dispatching" or row.attempts != claimed.attempts:
                return "superseded"
            if retry:
                store.update_outbox(
                    conn,
                    row.execution_key,
                    status="pending",
                    status_reason="gmail_token_retry",
                    dispatched_at=None,
                )
                store.set_action(conn, action.id, status="queued", reason="retrying")
                self._audit(conn, row, action.owner_user_id, "info", "gmail_token_retry")
                return "not_sent"
            self._block(conn, row, action, reason)
        return "blocked"

    def _claim(self, execution_key: UUID, tenant_id: UUID) -> str | tuple[store.OutboxRow, UUID]:
        with tenant_transaction(self.engine, tenant_id) as conn:
            conn.execute(text("SELECT lock_tenant_policy_epoch()"))
            locked = store.lock_action_then_outbox(conn, execution_key)
            if locked is None or isinstance(locked, str):
                return "missing"
            action, row = locked
            if hook := self.hooks.get("claim_locked"):
                hook(row)
            if row.status != "pending":
                return f"not_pending:{row.status}"
            version = store.load_version(conn, row.action_id, row.version)
            approval = store.load_approval(conn, row.approval_id)
            assert version is not None  # noqa: S101 - FK
            # A retry after an uncertain outcome must not send a second copy if the
            # first one did arrive.
            if row.attempts > 0 and row.provider == "mailpit":
                try:
                    found = self.lookup.find(row.message_id, version.recipient_email)
                except MailpitUnavailable:
                    return "lookup_unavailable"  # stays pending; retried by the beat
                if found is not None:
                    self._mark_delivered(
                        conn, row, action.owner_user_id, found, "found_before_retry"
                    )
                    return "delivered"
            reason = self._still_allowed(conn, row, action, version, approval)
            if reason is not None:
                self._block(conn, row, action, reason)
                return "blocked"
            if row.attempts >= self.settings.email_max_attempts:
                store.update_outbox(
                    conn, row.execution_key, status="failed", status_reason="attempts_exhausted"
                )
                store.set_action(conn, action.id, status="failed", reason="attempts_exhausted")
                self._audit(conn, row, action.owner_user_id, "info", "attempts_exhausted")
                return "failed"
            store.update_outbox(
                conn,
                row.execution_key,
                status="dispatching",
                attempts=row.attempts + 1,
                claimed_at="now",
                status_reason=None,
            )
            store.set_action(conn, action.id, status="sending", reason=None)
            claimed = store.load_outbox(conn, row.execution_key)
            assert claimed is not None  # noqa: S101
            self._audit(conn, claimed, action.owner_user_id, "allow", "claimed")
        return claimed, action.owner_user_id

    def _block(self, conn: Any, row: store.OutboxRow, action: store.ActionRow, reason: str) -> None:
        store.update_outbox(conn, row.execution_key, status="blocked", status_reason=reason)
        store.set_action(conn, action.id, status="blocked", reason=reason)
        self._audit(conn, row, action.owner_user_id, "deny", reason)

    def _handoff(self, claimed: store.OutboxRow, token: Any = None) -> str:
        with tenant_transaction(self.engine, claimed.tenant_id) as conn:
            conn.execute(text("SELECT lock_tenant_policy_epoch()"))
            locked = store.lock_action_then_outbox(conn, claimed.execution_key)
            if locked is None or isinstance(locked, str):
                return "missing"
            action, row = locked
            if row.status != "dispatching" or row.attempts != claimed.attempts:
                return "superseded"
            version = store.load_version(conn, row.action_id, row.version)
            approval = store.load_approval(conn, row.approval_id)
            assert version is not None  # noqa: S101
            reason = self._still_allowed(conn, row, action, version, approval)
            if reason is not None:
                self._block(conn, row, action, reason)
                return "blocked"
            # Durable proof that this attempt may reach SMTP, committed on a separate
            # connection before the first byte is sent (the handoff transaction itself
            # rolls back if the worker dies). Without it, recovery knows the attempt
            # never reached SMTP and may retry; with it, a missing receipt is never
            # taken as proof of non-delivery.
            attachment = None
            if version.attachment_sha256 is not None:
                stored = store.load_attachment(conn, version.action_id, version.attachment_sha256)
                assert stored is not None  # noqa: S101 - checked by _still_allowed
                attachment = MailAttachment(stored.filename, stored.content)
            self._record_smtp_start(row)
            if row.provider == "gmail":
                return self._send_gmail(conn, row, action, version, attachment, token)
            message = build_message(
                sender=self.settings.mail_from,
                recipient=version.recipient_email,
                subject=version.subject,
                body=version.body,
                message_id=row.message_id,
                attachment=attachment,
            )
            try:
                accepted = self.mailer.send(
                    message, _address(self.settings.mail_from), version.recipient_email
                )
            except NotSent as exc:
                return self._record_failure(conn, row, action, "not_sent", str(exc))
            except Rejected as exc:
                return self._record_failure(conn, row, action, "rejected", str(exc))
            except Ambiguous as exc:
                return self._record_failure(conn, row, action, "ambiguous", str(exc))
            if hook := self.hooks.get("after_accept"):
                hook(row)
            store.update_outbox(
                conn,
                row.execution_key,
                status="delivered",
                status_reason="smtp_accepted",
                smtp_accepted_at="now",
                confirmed_at="now",
            )
            store.set_action(conn, action.id, status="delivered", reason="smtp_accepted")
            self._audit(
                conn,
                row,
                action.owner_user_id,
                "allow",
                "smtp_accepted",
                smtp_reply=accepted.reply[:120],
            )
        return "delivered"

    def _send_gmail(
        self,
        conn: Any,
        row: store.OutboxRow,
        action: store.ActionRow,
        version: store.VersionRow,
        attachment: MailAttachment | None,
        token: Any,
    ) -> str:
        assert self.gmail is not None and version.sender_email is not None  # noqa: S101
        if (
            token is None
            or token.generation != version.connection_generation
            or token.email != version.sender_email
        ):
            # The token belongs to another connection generation: nothing is sent.
            self._block(conn, row, action, "gmail_sender_changed")
            return "blocked"
        message = build_message(
            sender=version.sender_email,
            recipient=version.recipient_email,
            subject=version.subject,
            body=version.body,
            message_id=row.message_id,
            attachment=attachment,
        )
        try:
            accepted = self.gmail.send(message, token.token)
        except NotSent as exc:
            return self._record_failure(conn, row, action, "not_sent", str(exc))
        except Rejected as exc:
            store.update_outbox(
                conn, row.execution_key, status="failed", status_reason="gmail_rejected"
            )
            store.set_action(conn, action.id, status="failed", reason="gmail_rejected")
            self._audit(conn, row, action.owner_user_id, "info", "gmail_rejected", detail=str(exc))
            return "rejected"
        except AuthFailed:
            # Definitive: Google refused the credentials before accepting anything.
            self._block(conn, row, action, "gmail_auth_failed")
            return "gmail_auth_failed"
        except Ambiguous as exc:
            store.update_outbox(
                conn,
                row.execution_key,
                status="uncertain",
                status_reason="gmail_ambiguous",
                uncertain_since="now",
            )
            store.set_action(conn, action.id, status="uncertain", reason="gmail_ambiguous")
            self._audit(
                conn, row, action.owner_user_id, "info", "gmail_ambiguous", detail=str(exc)[:120]
            )
            return "ambiguous"
        if hook := self.hooks.get("after_accept"):
            hook(row)
        store.update_outbox(
            conn,
            row.execution_key,
            status="delivered",
            status_reason="gmail_accepted",
            provider_message_id=accepted.message_id,
            provider_accepted_at="now",
        )
        store.set_action(conn, action.id, status="delivered", reason="gmail_accepted")
        self._audit(
            conn,
            row,
            action.owner_user_id,
            "allow",
            "gmail_accepted",
            provider_message_id=accepted.message_id,
        )
        return "delivered"

    def _still_allowed(
        self,
        conn: Any,
        row: store.OutboxRow,
        action: store.ActionRow,
        version: store.VersionRow,
        approval: store.ApprovalRow | None,
    ) -> str | None:
        """Everything the send depended on, re-checked at claim and again at handoff."""

        if action.status == "cancelled":
            return "cancelled"
        if action.version != row.version:
            return "draft_changed"
        if approval is None or approval.status != "consumed" or approval.version != row.version:
            return "approval_missing"
        if approval.actor_user_id != action.owner_user_id:
            return "approval_actor"
        recomputed = version_sha(row.tenant_id, version)
        if recomputed != version.draft_sha256 or approval.draft_sha256 != version.draft_sha256:
            return "draft_integrity"
        if reason := attachment_problem(conn, version):
            return reason
        if (version.provider or "mailpit") != row.provider:
            return "provider_mismatch"  # never reroute a send to another provider
        result = gate.check(
            conn,
            owner_user_id=action.owner_user_id,
            source_run_id=action.source_run_id,
            recipient_user_id=version.recipient_user_id,
            delivery=True,
            expected_source_sha=version.source_sha256,
            expected_email=version.recipient_email,
            binding=gate.DeliveryBinding(
                version.provider, version.sender_email or "", version.connection_generation or 0
            )
            if version.provider
            else None,
            settings=self.settings,
            origin=action.origin,
        )
        return result.reason

    def _record_failure(
        self, conn: Any, row: store.OutboxRow, action: store.ActionRow, kind: str, detail: str
    ) -> str:
        if kind == "not_sent":
            store.update_outbox(
                conn,
                row.execution_key,
                status="pending",
                status_reason="not_sent_retry",
                dispatched_at=None,
            )
            store.set_action(conn, action.id, status="queued", reason="retrying")
        elif kind == "rejected":
            store.update_outbox(
                conn, row.execution_key, status="failed", status_reason="smtp_rejected"
            )
            store.set_action(conn, action.id, status="failed", reason="smtp_rejected")
        else:
            store.update_outbox(
                conn,
                row.execution_key,
                status="uncertain",
                status_reason="smtp_ambiguous",
                uncertain_since="now",
            )
            store.set_action(conn, action.id, status="uncertain", reason="smtp_ambiguous")
        self._audit(
            conn, row, action.owner_user_id, "info", f"smtp_{kind}", smtp_detail=detail[:200]
        )
        return kind

    def _mark_delivered(
        self, conn: Any, row: store.OutboxRow, owner: UUID, mailpit_id: str, reason: str
    ) -> None:
        store.update_outbox(
            conn,
            row.execution_key,
            status="delivered",
            status_reason=reason,
            confirmed_at="now",
            mailpit_id=mailpit_id,
        )
        store.set_action(conn, row.action_id, status="delivered", reason=reason)
        self._audit(conn, row, owner, "allow", reason, mailpit_id=mailpit_id)

    def _record_smtp_start(self, row: store.OutboxRow) -> None:
        assert self.marker_engine is not None  # noqa: S101 - set in __post_init__
        with tenant_transaction(self.marker_engine, row.tenant_id) as conn:
            store.record_smtp_attempt(
                conn, tenant_id=row.tenant_id, execution_key=row.execution_key, attempt=row.attempts
            )
        if hook := self.hooks.get("smtp_started"):
            hook(row)

    # -- recovery ------------------------------------------------------------------

    def expire_lease(self, execution_key: UUID, tenant_id: UUID) -> str:
        """A claim older than the lease may have crashed at any point, including after
        Mailpit accepted the message: mark it uncertain (never pending). A live handoff
        holds the action lock, so it is skipped rather than waited for."""

        with tenant_transaction(self.engine, tenant_id) as conn:
            locked = store.lock_action_then_outbox(conn, execution_key, skip_locked=True)
            if locked == "busy":
                return "handoff_in_progress"
            if locked is None or isinstance(locked, str):
                return "missing"
            action, row = locked
            if row.status != "dispatching":
                return "not_dispatching"
            expired = conn.execute(
                text(
                    "SELECT clock_timestamp() - claimed_at > make_interval(secs => :s)"
                    " FROM email_outbox WHERE execution_key = :k"
                ),
                {"s": self.settings.email_dispatch_lease_seconds, "k": execution_key},
            ).scalar_one()
            if not expired:
                return "lease_active"
            store.update_outbox(
                conn,
                execution_key,
                status="uncertain",
                status_reason="dispatch_lease_expired",
                uncertain_since="now",
            )
            store.set_action(conn, action.id, status="uncertain", reason="dispatch_lease_expired")
            self._audit(conn, row, action.owner_user_id, "info", "dispatch_lease_expired")
        return "uncertain"

    def reconcile(
        self, execution_key: UUID, tenant_id: UUID, scanned_at: datetime | None = None
    ) -> str:
        """Resolve an uncertain send.

        The attempt is first recorded in its own transaction, so the row goes to the back
        of the scan whatever happens next: receipt still missing, Mailpit unreachable, an
        error, or a worker that dies during the lookup. Beat passes can overlap, so a row
        that another pass started on after this pass's scan (``scanned_at``) is skipped,
        and a pass whose claim was overtaken before it got the row lock back stops there:
        only the latest claim (its ``reconcile_checks`` value) may act on the row.
        This only schedules lookups; it never decides whether an email may be sent.

        * No SMTP-start record for the current attempt: the attempt provably never
          reached SMTP (it died between the claim and the handoff), so it is re-queued
          with the same key and Message-ID. The claim and handoff re-check everything.
        * SMTP may have been reached: look the Message-ID and recipient up in Mailpit.
          Found -> delivered, no resend. Absent -> it stays ``uncertain``
          (``receipt_missing_after_smtp``): a missing receipt does not prove the server
          never accepted it (it may have been deleted or pruned), so it is never re-sent
          automatically. Mailpit unreachable -> stays uncertain.
        """

        with tenant_transaction(self.engine, tenant_id) as conn:
            locked = store.lock_action_then_outbox(conn, execution_key, skip_locked=True)
            if locked == "busy":
                return "handoff_in_progress"
            if locked is None or isinstance(locked, str):
                return "missing"
            if locked[1].status != "uncertain":
                return "not_uncertain"
            claim = store.claim_reconcile(conn, execution_key, scanned_at)
            if claim is None:
                return "already_attempted"
        if hook := self.hooks.get("reconcile_claimed"):
            hook(locked[1])

        with tenant_transaction(self.engine, tenant_id) as conn:
            locked = store.lock_action_then_outbox(conn, execution_key, skip_locked=True)
            if locked == "busy":
                return "handoff_in_progress"
            if locked is None or isinstance(locked, str):
                return "missing"
            action, row = locked
            if row.status != "uncertain":
                return "not_uncertain"
            if row.reconcile_checks != claim:
                return "superseded"
            if not store.smtp_attempted(conn, execution_key, row.attempts):
                store.update_outbox(
                    conn,
                    execution_key,
                    status="pending",
                    status_reason="never_reached_smtp_retry",
                    dispatched_at=None,
                )
                store.set_action(
                    conn, action.id, status="queued", reason="never_reached_smtp_retry"
                )
                self._audit(conn, row, action.owner_user_id, "info", "never_reached_smtp_retry")
                return "requeued"
            if row.provider == "gmail":
                # gmail.send cannot read Sent mail: the outcome stays for an operator.
                reason = "gmail_outcome_unknown"
                if row.status_reason != reason:
                    store.update_outbox(conn, execution_key, status_reason=reason)
                    store.set_action(conn, action.id, status="uncertain", reason=reason)
                    self._audit(conn, row, action.owner_user_id, "info", reason)
                return "receipt_missing"
            version = store.load_version(conn, row.action_id, row.version)
            assert version is not None  # noqa: S101
            try:
                found = self.lookup.find(row.message_id, version.recipient_email)
            except MailpitUnavailable as exc:
                self._audit(
                    conn,
                    row,
                    action.owner_user_id,
                    "info",
                    "reconcile_unavailable",
                    detail=str(exc)[:120],
                )
                return "unavailable"
            if found is not None:
                self._mark_delivered(conn, row, action.owner_user_id, found, "reconciled_found")
                return "delivered"
            reason = "receipt_missing_after_smtp"
            if row.status_reason != reason:
                store.update_outbox(conn, execution_key, status_reason=reason)
                store.set_action(conn, action.id, status="uncertain", reason=reason)
                self._audit(conn, row, action.owner_user_id, "info", reason)
        return "receipt_missing"


def _address(mail_from: str) -> str:
    from email.utils import parseaddr  # noqa: PLC0415

    return parseaddr(mail_from)[1]


@dataclass
class DueWork:
    tenant_id: UUID
    id: UUID
    kind: str
    scanned_at: datetime  # database clock, taken before the scan read any row


def due_work(engine: Engine, settings: Settings, redispatch_seconds: int = 30) -> list[DueWork]:
    with contextless_transaction(engine) as conn:
        rows = conn.execute(
            text(
                "SELECT tenant_id, id, kind, statement_timestamp() AS scanned_at"
                " FROM action_work_due(:lease, :redispatch)"
            ),
            {"lease": settings.email_dispatch_lease_seconds, "redispatch": redispatch_seconds},
        ).all()
    return [DueWork(r.tenant_id, r.id, r.kind, r.scanned_at) for r in rows]
