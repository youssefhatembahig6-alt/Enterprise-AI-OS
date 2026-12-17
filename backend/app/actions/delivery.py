"""Durable Gmail delivery. Only retry when no provider acceptance was possible."""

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
    # Test-only fault injection points: "claim_locked" (claim holds the action and
    # outbox locks), "before_smtp" (after the claim committed, before the handoff
    # recheck), "smtp_started" (the provider-start record committed, nothing sent yet),
    # "after_accept" (Gmail accepted the message, confirmation not committed) and
    # "reconcile_claimed" (reconciliation claim committed, nothing looked up yet).
    hooks: dict[str, Hook] = field(default_factory=dict)
    # the provider-start records are written while the handoff holds a pooled connection and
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
                application_name="eaios-delivery-markers",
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
        """Claim, then hand off under a recheck that holds the locks through the provider.

        1. ``_claim`` commits ``dispatching`` before any provider traffic, so a crash at any
           later point leaves a row recovery can see.
        2. ``_handoff`` opens a new transaction, takes the tenant policy-epoch share lock
           and the action and outbox row locks, re-runs every check, and only then
           calls the provider and records the outcome in that same transaction. An
           authorization change (it raises the policy epoch) therefore either commits
           before the recheck and blocks the send, or waits until the handoff is over:
           access lost after the claim can never be missed. A process that dies during
           the handoff releases the locks and rolls back to ``dispatching``.
        """

        claim = self._claim(execution_key, tenant_id)
        if isinstance(claim, str):
            return claim
        claimed, owner = claim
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
            # Durable proof that this attempt may reach the provider, committed on a separate
            # connection before the first byte is sent (the handoff transaction itself
            # rolls back if the worker dies). Without it, recovery knows the attempt
            # never reached the provider and may retry; with it, a missing receipt is never
            # taken as proof of non-delivery.
            attachment = None
            if version.attachment_sha256 is not None:
                stored = store.load_attachment(conn, version.action_id, version.attachment_sha256)
                assert stored is not None  # noqa: S101 - checked by _still_allowed
                attachment = MailAttachment(stored.filename, stored.content)
            self._record_smtp_start(row)
            return self._send_gmail(conn, row, action, version, attachment, token)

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
            return self._retry(conn, row, action, str(exc))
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
        if row.provider != "gmail" or version.provider != row.provider:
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

    def _retry(self, conn: Any, row: store.OutboxRow, action: store.ActionRow, detail: str) -> str:
        store.update_outbox(
            conn,
            row.execution_key,
            status="pending",
            status_reason="not_sent_retry",
            dispatched_at=None,
        )
        store.set_action(conn, action.id, status="queued", reason="retrying")
        self._audit(conn, row, action.owner_user_id, "info", "gmail_not_sent", detail=detail[:200])
        return "not_sent"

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
        Gmail accepted the message: mark it uncertain (never pending). A live handoff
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
        """Retry only if the durable marker proves handoff never began."""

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
            if row.provider != "gmail":
                return "receipt_missing"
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
            # Send-only authorization cannot read the Sent folder.
            reason = "gmail_outcome_unknown"
            if row.status_reason != reason:
                store.update_outbox(conn, execution_key, status_reason=reason)
                store.set_action(conn, action.id, status="uncertain", reason=reason)
                self._audit(conn, row, action.owner_user_id, "info", reason)
            return "receipt_missing"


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
