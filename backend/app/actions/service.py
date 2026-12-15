"""Email drafts, edits, approvals, sends and briefing schedules (request side).

Invariants (ADR 0601):

* A draft is built only from a published verified report owned by the caller. Its
  versions are immutable; an edit inserts a new version and invalidates approvals.
* A new draft carries a PDF of the report, rendered once when the draft is created and
  stored immutably. Each version names it by file name and SHA-256, both bound into the
  draft hash, so the approved version is sent with exactly the bytes that were reviewed.
  If the PDF cannot be rendered, no draft is created and the caller sees why.
* An approval binds tenant (RLS), actor, session, action, version and draft hash, has a
  short expiry, is stored only as a token hash and can be consumed once.
* Sending re-checks sender, tenant configuration, source access and recipient access
  from current PostgreSQL state inside the transaction that consumes the approval and
  writes the outbox row, under the tenant policy-epoch share lock.
"""

from __future__ import annotations

import dataclasses
import hashlib
import secrets
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import Engine, text

from app.actions import gate, store
from app.actions.contracts import (
    ApprovalOut,
    AttachmentOut,
    DeliveryOut,
    DraftCreate,
    DraftEdit,
    DraftOut,
    OccurrenceOut,
    RecipientOut,
    ScheduleCreate,
    ScheduleOut,
    ScheduleUpdate,
    SendRequest,
    VersionRef,
)
from app.actions.integrity import attachment_problem, version_sha
from app.actions.pdf import (
    CONTENT_TYPE,
    PdfRenderError,
    attachment_filename,
    render_report_pdf,
)
from app.actions.render import (
    UnsupportedSource,
    render_document_email,
    render_short_email,
    source_sha256,
)
from app.actions.schedule_time import BadTimezone, describe, next_slot, zone
from app.config import Settings
from app.db.engine import tenant_transaction
from app.google.mailbox import grant_sql, mailbox_owner
from app.reporting import store as report_store
from app.reporting.service import content_decision
from app.repositories.audit import record_audit_event
from app.security.context import AccessContext

EDITABLE = frozenset({"draft", "approved"})
TERMINAL = frozenset({"delivered", "blocked", "failed", "cancelled"})


class ActionError(Exception):
    def __init__(self, status: int, code: str, message: str, reason: str | None = None) -> None:
        super().__init__(code)
        self.status, self.code, self.message, self.reason = status, code, message, reason


class Denied(Exception):
    """A refused operation. The transaction that found it rolls back; the denial is then
    audited in its own transaction so the record survives."""

    def __init__(self, op: str, subject_id: UUID | None, reason: str, error: ActionError) -> None:
        super().__init__(reason)
        self.op, self.subject_id, self.reason, self.error = op, subject_id, reason, error


def not_found() -> ActionError:
    return ActionError(404, "not_found", "Not found.")


_GATE_MESSAGES = {
    "sender_inactive": "Your account can no longer send email.",
    "pack_disabled": "Email actions are not enabled for this organization.",
    "connector_disabled": "Email delivery is not enabled for this organization.",
    "source_unavailable": "The source report is not available.",
    "unsupported_source": (
        "Only published verified reports, and fully cited answers from Google Drive PDFs,"
        " can be emailed."
    ),
    "source_access_revoked": "You no longer have access to the source report.",
    "source_changed": "The source report changed; create a new draft.",
    "recipient_not_found": "The recipient is not a user in your organization.",
    "recipient_inactive": "The recipient's account is not active.",
    "recipient_changed": "The recipient's address changed; review and approve again.",
    "recipient_not_authorized": "The recipient is not authorized to see this report.",
    "evidence_changed": (
        "A cited document changed, was removed or was re-synced since this answer. Ask the"
        " question again and prepare a new draft."
    ),
    "evidence_incomplete": "The answer's citations could not be verified; nothing was sent.",
    "gmail_connector_disabled": "Gmail delivery is not enabled for this organization.",
    "gmail_live_send_disabled": (
        "Live Gmail sending is switched off for this deployment (GMAIL_LIVE_SEND_ENABLED)."
    ),
    "gmail_manual_only": "Gmail is used only for drafts you approve yourself.",
    "gmail_not_connected": "Gmail is not connected. Connect it from New Chat first.",
    "gmail_sender_changed": (
        "The connected Gmail account changed since this draft was made. Create a new draft."
    ),
    "gmail_sender_not_authorized": "Connect your own Google account before sending through Gmail.",
    "recipient_not_allowlisted": "Gmail can only send to the deployment's demo recipients.",
    "attachment_render_failed": (
        "The PDF attachment for this report could not be created, so no draft was saved and"
        " nothing was sent. Try again; if it keeps failing, ask an administrator to check the"
        " server log."
    ),
}

_APPROVAL_MESSAGES = {
    "approval_unknown": "The approval is not valid for this draft.",
    "approval_mismatch": "The approval is not valid for this draft.",
    "approval_actor": "The approval is not valid for this draft.",
    "approval_expired": "The approval has expired. Approve the draft again.",
    "approval_used": "The approval was already used.",
    "approval_superseded": "The draft changed after approval. Review and approve it again.",
}


def gate_error(reason: str) -> ActionError:
    if reason in ("source_unavailable",):
        return not_found()
    if reason == "attachment_render_failed":
        return ActionError(422, reason, _GATE_MESSAGES[reason], reason)
    return ActionError(422, "action_blocked", _GATE_MESSAGES.get(reason, "Blocked."), reason)


def binding_of(v: store.VersionRow) -> gate.DeliveryBinding | None:
    if v.provider is None:
        return None
    assert v.sender_email is not None and v.connection_generation is not None  # noqa: S101
    return gate.DeliveryBinding(v.provider, v.sender_email, v.connection_generation)


def current_binding(conn: Any, provider: str, owner: UUID | None) -> gate.DeliveryBinding | None:
    """The binding of a new draft: Gmail binds the connection as it is now."""

    if provider == "mailpit":
        return None
    row = conn.execute(
        grant_sql(
            conn,
            owner,
            "SELECT generation, google_email FROM google_connections"
            " WHERE status = 'active' AND gmail_enabled",
        )
    ).one_or_none()
    if row is None or row.google_email is None:
        raise Denied("email.draft", None, "gmail_not_connected", gate_error("gmail_not_connected"))
    return gate.DeliveryBinding("gmail", row.google_email, int(row.generation))


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


@dataclass
class ActionService:
    engine: Engine
    settings: Settings
    dispatch: Callable[[UUID, UUID], None] | None
    create_run: Callable[..., report_store.RunRow] | None = None

    # -- helpers -------------------------------------------------------------------

    def _audit(
        self,
        conn: Any,
        ctx: AccessContext | None,
        *,
        tenant_id: UUID,
        user_id: UUID | None,
        action: str,
        decision: str,
        reason: str,
        details: dict[str, Any],
    ) -> None:
        record_audit_event(
            conn,
            request_id=ctx.request_id if ctx else None,
            tenant_id=tenant_id,
            user_id=user_id,
            event_type="action.email" if action.startswith("email.") else "action.briefing",
            action=action,
            decision=decision,
            reason=reason,
            details=details,
        )

    def _draft_out(self, conn: Any, action: store.ActionRow, viewer: UUID) -> DraftOut:
        version = store.load_version(conn, action.id, action.version)
        assert version is not None  # noqa: S101 - FK guarantees the current version
        recipient = store.load_user(conn, version.recipient_user_id)
        run = report_store.load_run(conn, action.source_run_id, action.owner_user_id)
        # The body carries report figures: show it only while the viewer may still see
        # the source content (same rule as run replay and evidence).
        withheld = run is None or not content_decision(conn, viewer, run).allowed
        approval = store.active_approval(conn, action.id)
        outbox = store.outbox_for_action(conn, action.id)
        attachment = None
        if version.attachment_sha256 is not None and not withheld:
            meta = store.load_attachment_meta(conn, action.id, version.attachment_sha256)
            if meta is not None:
                attachment = AttachmentOut(
                    filename=meta[0],
                    content_type=meta[1],
                    sha256=version.attachment_sha256,
                    size_bytes=meta[2],
                )
        return DraftOut(
            action_id=action.id,
            status=action.status,
            status_reason=action.status_reason,
            origin=action.origin,
            source_run_id=action.source_run_id,
            source_kind=gate.source_kind(run) if run is not None else "report",
            provider=version.provider or "mailpit",
            sender=version.sender_email or _address_of(self.settings.mail_from),
            version=action.version,
            draft_sha256=version.draft_sha256,
            recipient=RecipientOut(
                user_id=version.recipient_user_id,
                display_name=recipient.display_name if recipient else "",
                email=version.recipient_email,
            ),
            subject=None if withheld else version.subject,
            body=None if withheld else version.body,
            content_withheld=withheld,
            has_attachment=version.attachment_sha256 is not None,
            attachment=attachment,
            edited=version.edited_by is not None,
            approval_expires_at=approval.expires_at if approval and not approval.expired else None,
            delivery=_delivery(outbox),
            created_at=action.created_at,
            updated_at=action.updated_at,
        )

    # -- recipients ----------------------------------------------------------------

    def recipients(self, ctx: AccessContext, run_id: UUID | None = None) -> list[RecipientOut]:
        """Active users of the organization; with ``run_id`` (the caller's own published
        report, still readable by the caller), each marked with whether they may see it
        now, the same decision the send check makes."""

        with tenant_transaction(self.engine, ctx.tenant_id, ctx.user_id) as conn:
            if reason := gate.capability(conn, delivery=False):
                raise gate_error(reason)
            run = None
            if run_id is not None:
                run = report_store.load_run(conn, run_id, ctx.user_id)
                if (
                    run is None
                    or run.result is None
                    or not content_decision(conn, ctx.user_id, run).allowed
                ):
                    raise not_found()
            manager = store.manager_of(conn, ctx.user_id)
            resolved_users = [
                resolved
                for u in store.list_active_users(conn)
                if (not self.settings.google_signin_client_file or u.id != ctx.user_id)
                if (resolved := gate.resolve_recipient(u, self.settings)) is not None
            ]
            return [
                RecipientOut(
                    user_id=u.id,
                    display_name=u.display_name,
                    email=u.email,
                    can_receive=(
                        None if run is None else content_decision(conn, u.id, run).allowed
                    ),
                    is_my_manager=u.id == manager,
                )
                for u in resolved_users
            ]

    # -- drafts --------------------------------------------------------------------

    def create_draft(self, ctx: AccessContext, body: DraftCreate) -> DraftOut:
        with tenant_transaction(self.engine, ctx.tenant_id, ctx.user_id) as conn:
            action = create_draft_in(
                conn,
                tenant_id=ctx.tenant_id,
                owner_user_id=ctx.user_id,
                source_run_id=body.source_run_id,
                recipient_user_id=body.recipient_user_id,
                origin="user",
                sender_name=ctx.display_name,
                request_id=ctx.request_id,
                provider=body.provider,
                settings=self.settings,
            )
            return self._draft_out(conn, action, ctx.user_id)

    def list_drafts(self, ctx: AccessContext) -> list[DraftOut]:
        with tenant_transaction(self.engine, ctx.tenant_id, ctx.user_id) as conn:
            return [
                self._draft_out(conn, a, ctx.user_id) for a in store.list_actions(conn, ctx.user_id)
            ]

    def get_draft(self, ctx: AccessContext, action_id: UUID) -> DraftOut:
        with tenant_transaction(self.engine, ctx.tenant_id, ctx.user_id) as conn:
            action = store.load_action(conn, action_id, ctx.user_id)
            if action is None:
                raise not_found()
            return self._draft_out(conn, action, ctx.user_id)

    def _locked_current(
        self, conn: Any, ctx: AccessContext, action_id: UUID, ref: VersionRef
    ) -> tuple[store.ActionRow, store.VersionRow]:
        action = store.load_action(conn, action_id, ctx.user_id, lock=True)
        if action is None:
            raise not_found()
        if action.status not in EDITABLE:
            raise ActionError(409, "action_locked", f"The draft is {action.status}.")
        current = store.load_version(conn, action.id, action.version)
        assert current is not None  # noqa: S101
        if ref.version != action.version or ref.draft_sha256 != current.draft_sha256:
            raise ActionError(
                409, "version_conflict", "The draft changed. Reload it and review again."
            )
        if (
            version_sha(ctx.tenant_id, current) != current.draft_sha256
            or attachment_problem(conn, current) is not None
        ):
            raise ActionError(
                409, "draft_integrity", "The stored draft failed its integrity check."
            )
        return action, current

    def edit(self, ctx: AccessContext, action_id: UUID, body: DraftEdit) -> DraftOut:
        with tenant_transaction(self.engine, ctx.tenant_id, ctx.user_id) as conn:
            action, current = self._locked_current(conn, ctx, action_id, body)
            result = gate.check(
                conn,
                owner_user_id=ctx.user_id,
                source_run_id=action.source_run_id,
                recipient_user_id=body.recipient_user_id,
                delivery=False,
                expected_source_sha=current.source_sha256,
                binding=binding_of(current),
                settings=self.settings,
                origin=action.origin,
            )
            if not result.ok or result.recipient is None:
                reason = result.reason or "blocked"
                raise Denied("email.edit", action.id, reason, gate_error(reason))
            new_version = action.version + 1
            # The message and recipient are edited; the reviewed PDF carries over unchanged.
            row = store.VersionRow(
                action.id,
                new_version,
                result.recipient.id,
                result.recipient.email,
                body.subject,
                body.body,
                current.source_sha256,
                "",
                ctx.user_id,
                datetime.now(UTC),
                current.attachment_sha256,
                current.attachment_filename,
                current.provider,
                current.sender_email,
                current.connection_generation,
            )
            row = dataclasses.replace(row, draft_sha256=version_sha(ctx.tenant_id, row))
            store.insert_version(conn, ctx.tenant_id, row)
            invalidated = store.invalidate_approvals(conn, action.id)
            store.set_action(conn, action.id, status="draft", reason=None, version=new_version)
            self._audit(
                conn,
                ctx,
                tenant_id=ctx.tenant_id,
                user_id=ctx.user_id,
                action="email.edit",
                decision="info",
                reason="new_version",
                details={
                    "action_id": str(action.id),
                    "version": new_version,
                    "approvals_invalidated": invalidated,
                },
            )
            refreshed = store.load_action(conn, action.id, ctx.user_id)
            assert refreshed is not None  # noqa: S101
            return self._draft_out(conn, refreshed, ctx.user_id)

    def record_denial(self, ctx: AccessContext, denied: Denied) -> None:
        with tenant_transaction(self.engine, ctx.tenant_id, ctx.user_id) as conn:
            self._audit(
                conn,
                ctx,
                tenant_id=ctx.tenant_id,
                user_id=ctx.user_id,
                action=denied.op,
                decision="deny",
                reason=denied.reason,
                details={"subject_id": str(denied.subject_id) if denied.subject_id else None},
            )

    # -- approval and send -----------------------------------------------------------

    def approve(self, ctx: AccessContext, action_id: UUID, ref: VersionRef) -> ApprovalOut:
        with tenant_transaction(self.engine, ctx.tenant_id, ctx.user_id) as conn:
            action, current = self._locked_current(conn, ctx, action_id, ref)
            result = gate.check(
                conn,
                owner_user_id=ctx.user_id,
                source_run_id=action.source_run_id,
                recipient_user_id=current.recipient_user_id,
                delivery=True,
                expected_source_sha=current.source_sha256,
                expected_email=current.recipient_email,
                binding=binding_of(current),
                settings=self.settings,
                origin=action.origin,
            )
            if not result.ok:
                reason = result.reason or "blocked"
                raise Denied("email.approve", action.id, reason, gate_error(reason))
            store.invalidate_approvals(conn, action.id)
            token = secrets.token_urlsafe(32)
            approval_id = uuid.uuid4()
            expires = store.insert_approval(
                conn,
                approval_id=approval_id,
                tenant_id=ctx.tenant_id,
                action_id=action.id,
                version=current.version,
                draft_sha=current.draft_sha256,
                actor=ctx.user_id,
                session_id=ctx.session_id,
                token_sha=token_hash(token),
                ttl_seconds=self.settings.action_approval_ttl_seconds,
            )
            store.set_action(conn, action.id, status="approved")
            self._audit(
                conn,
                ctx,
                tenant_id=ctx.tenant_id,
                user_id=ctx.user_id,
                action="email.approve",
                decision="allow",
                reason="approved",
                details={
                    "action_id": str(action.id),
                    "approval_id": str(approval_id),
                    "version": current.version,
                    "draft_sha256": current.draft_sha256,
                    "session_id": str(ctx.session_id),
                },
            )
        return ApprovalOut(
            approval_token=token,
            action_id=action.id,
            version=current.version,
            draft_sha256=current.draft_sha256,
            expires_at=expires,
        )

    def send(self, ctx: AccessContext, action_id: UUID, body: SendRequest) -> DraftOut:
        with tenant_transaction(self.engine, ctx.tenant_id, ctx.user_id) as conn:
            # Serialize with authorization changes (policy-epoch trigger) for the checks.
            conn.execute(text("SELECT lock_tenant_policy_epoch()"))
            action = store.load_action(conn, action_id, ctx.user_id, lock=True)
            if action is None:
                raise not_found()
            approval = store.load_approval_by_token(conn, token_hash(body.approval_token))
            reason = self._approval_problem(ctx, action, approval, body)
            if reason is not None:
                raise Denied(
                    "email.send",
                    action.id,
                    reason,
                    ActionError(409, "approval_rejected", _APPROVAL_MESSAGES[reason], reason),
                )
            assert approval is not None  # noqa: S101
            current = store.load_version(conn, action.id, action.version)
            assert current is not None  # noqa: S101
            if action.status != "approved":
                raise ActionError(409, "action_locked", f"The draft is {action.status}.")
            result = gate.check(
                conn,
                owner_user_id=ctx.user_id,
                source_run_id=action.source_run_id,
                recipient_user_id=current.recipient_user_id,
                delivery=True,
                expected_source_sha=current.source_sha256,
                expected_email=current.recipient_email,
                binding=binding_of(current),
                settings=self.settings,
                origin=action.origin,
            )
            if not result.ok:
                # The approval cannot be used for a send that is no longer allowed.
                store.invalidate_approvals(conn, action.id)
                store.set_action(conn, action.id, status="draft", reason=result.reason)
                self._audit(
                    conn,
                    ctx,
                    tenant_id=ctx.tenant_id,
                    user_id=ctx.user_id,
                    action="email.send",
                    decision="deny",
                    reason=result.reason or "blocked",
                    details={"action_id": str(action.id), "approval_invalidated": True},
                )
                blocked = (action.id, result.reason or "blocked")
            else:
                blocked = None
                if not store.consume_approval(conn, approval.id):
                    raise ActionError(409, "approval_rejected", _APPROVAL_MESSAGES["approval_used"])
                key = uuid.uuid4()
                message_id = f"<{key}@{self.settings.mail_message_id_domain}>"
                store.insert_outbox(
                    conn,
                    execution_key=key,
                    tenant_id=ctx.tenant_id,
                    action_id=action.id,
                    version=current.version,
                    approval_id=approval.id,
                    message_id=message_id,
                    provider=current.provider or "mailpit",
                )
                store.set_action(conn, action.id, status="queued")
                self._audit(
                    conn,
                    ctx,
                    tenant_id=ctx.tenant_id,
                    user_id=ctx.user_id,
                    action="email.send",
                    decision="allow",
                    reason="queued",
                    details={
                        "action_id": str(action.id),
                        "approval_id": str(approval.id),
                        "execution_key": str(key),
                        "version": current.version,
                    },
                )
        if blocked is not None:
            raise gate_error(blocked[1])
        if self.dispatch is not None:
            self.dispatch(key, ctx.tenant_id)
        return self.get_draft(ctx, action_id)

    @staticmethod
    def _approval_problem(
        ctx: AccessContext,
        action: store.ActionRow,
        approval: store.ApprovalRow | None,
        body: SendRequest,
    ) -> str | None:
        if approval is None:
            return "approval_unknown"  # forged, or another tenant's (RLS hides it)
        if approval.action_id != action.id:
            return "approval_mismatch"
        if approval.actor_user_id != ctx.user_id or approval.session_id != ctx.session_id:
            return "approval_actor"
        if approval.status == "consumed":
            return "approval_used"
        if approval.status == "invalidated":
            return "approval_superseded"
        if approval.expired:
            return "approval_expired"
        if (
            approval.version != action.version
            or body.version != approval.version
            or body.draft_sha256 != approval.draft_sha256
        ):
            return "approval_superseded"
        return None

    def cancel(self, ctx: AccessContext, action_id: UUID) -> DraftOut:
        with tenant_transaction(self.engine, ctx.tenant_id, ctx.user_id) as conn:
            action = store.load_action(conn, action_id, ctx.user_id, lock=True)
            if action is None:
                raise not_found()
            if action.status in EDITABLE:
                store.invalidate_approvals(conn, action.id)
            elif action.status == "queued":
                outbox = store.outbox_for_action(conn, action.id, lock=True)
                if outbox is None or outbox.status != "pending":
                    raise ActionError(409, "too_late", "The email is already being sent.")
                store.update_outbox(
                    conn,
                    outbox.execution_key,
                    status="cancelled",
                    status_reason="cancelled_by_owner",
                )
            else:
                raise ActionError(409, "action_locked", f"The draft is {action.status}.")
            store.set_action(conn, action.id, status="cancelled", reason="cancelled_by_owner")
            self._audit(
                conn,
                ctx,
                tenant_id=ctx.tenant_id,
                user_id=ctx.user_id,
                action="email.cancel",
                decision="info",
                reason="cancelled_by_owner",
                details={"action_id": str(action.id), "previous_status": action.status},
            )
            refreshed = store.load_action(conn, action.id, ctx.user_id)
            assert refreshed is not None  # noqa: S101
            return self._draft_out(conn, refreshed, ctx.user_id)

    # -- attachment ------------------------------------------------------------------

    def attachment(
        self, ctx: AccessContext, action_id: UUID, version: int | None
    ) -> store.AttachmentRow:
        """The PDF of a draft version, for review before approval: owner only, and only
        while the owner may still see the source report (checked now, on every open)."""

        with tenant_transaction(self.engine, ctx.tenant_id, ctx.user_id) as conn:
            action = store.load_action(conn, action_id, ctx.user_id)
            if action is None:
                raise not_found()
            current = store.load_version(conn, action.id, version or action.version)
            if current is None or current.attachment_sha256 is None:
                raise not_found()
            run = report_store.load_run(conn, action.source_run_id, action.owner_user_id)
            if run is None:
                raise not_found()
            if not content_decision(conn, ctx.user_id, run).allowed:
                raise Denied(
                    "email.attachment",
                    action.id,
                    "source_access_revoked",
                    gate_error("source_access_revoked"),
                )
            if attachment_problem(conn, current) is not None:
                raise ActionError(
                    409, "draft_integrity", "The stored attachment failed its integrity check."
                )
            row = store.load_attachment(conn, action.id, current.attachment_sha256)
            assert row is not None  # noqa: S101 - checked by attachment_problem
            return row

    # -- scheduled tasks (briefing schedules) ----------------------------------------

    def _resolve_recipient(
        self, conn: Any, owner: UUID, recipient_user_id: UUID | None, to_manager: bool
    ) -> store.UserRow:
        if to_manager:
            manager = store.manager_of(conn, owner)
            if manager is None:
                raise ActionError(
                    422,
                    "no_manager",
                    "No manager is recorded for you. Ask an administrator to set one, or"
                    " choose the person to send to.",
                    "no_manager",
                )
            recipient_user_id = manager
        assert recipient_user_id is not None  # noqa: S101 - the request model requires one
        recipient = store.load_user(conn, recipient_user_id)
        if recipient is None or not recipient.active:
            raise gate_error("recipient_not_found" if recipient is None else "recipient_inactive")
        resolved = gate.resolve_recipient(recipient, self.settings)
        if resolved is None:
            raise gate_error("recipient_not_found")
        return resolved

    @staticmethod
    def _check_question(question: str, kind_of: Callable[[str], str]) -> None:
        if kind_of(question) != "report":
            raise ActionError(
                422,
                "unsupported_question",
                "Scheduled tasks can send verified sales reports only. Ask for sales"
                ' figures for a period, for example "yesterday\'s sales" or "sales for'
                ' last week".',
            )

    @staticmethod
    def _check_zone(timezone: str | None) -> None:
        if timezone is None:
            return
        try:
            zone(timezone)
        except BadTimezone as exc:
            raise ActionError(422, "invalid_timezone", "Unknown time zone.") from exc

    def _audit_auto_send(self, conn: Any, ctx: AccessContext, schedule_id: UUID, on: bool) -> None:
        """The owner's standing approval (or its withdrawal), given in this session."""

        self._audit(
            conn,
            ctx,
            tenant_id=ctx.tenant_id,
            user_id=ctx.user_id,
            action="briefing.auto_send",
            decision="allow" if on else "info",
            reason="auto_send_approved" if on else "auto_send_withdrawn",
            details={"schedule_id": str(schedule_id), "session_id": str(ctx.session_id)},
        )

    def create_schedule(
        self, ctx: AccessContext, body: ScheduleCreate, kind_of: Callable[[str], str]
    ) -> ScheduleOut:
        with tenant_transaction(self.engine, ctx.tenant_id, ctx.user_id) as conn:
            if reason := gate.capability(conn, delivery=body.auto_send):
                raise gate_error(reason)
            self._check_question(body.question, kind_of)
            self._check_zone(body.timezone)
            recipient = self._resolve_recipient(
                conn, ctx.user_id, body.recipient_user_id, body.to_manager
            )
            now = datetime.now(UTC)
            if body.run_time is not None:
                assert body.weekdays is not None and body.timezone is not None  # noqa: S101
                first = next_slot(now, body.run_time, body.weekdays, body.timezone)
                interval = 86400
            else:
                assert body.first_run_at is not None  # noqa: S101
                assert body.interval_seconds is not None  # noqa: S101
                first, interval = body.first_run_at, body.interval_seconds
            row = store.ScheduleRow(
                uuid.uuid4(),
                ctx.tenant_id,
                ctx.user_id,
                recipient.id,
                body.question.strip(),
                interval,
                first,
                True,
                now,
                title=body.title.strip() if body.title else None,
                run_time=body.run_time,
                weekdays=body.weekdays,
                timezone=body.timezone,
                to_manager=body.to_manager,
                auto_send=body.auto_send,
            )
            store.insert_schedule(conn, row)
            self._audit(
                conn,
                ctx,
                tenant_id=ctx.tenant_id,
                user_id=ctx.user_id,
                action="briefing.create",
                decision="info",
                reason="schedule_created",
                details={
                    "schedule_id": str(row.id),
                    "interval_seconds": row.interval_seconds,
                    "rule": rule_text(row),
                    "to_manager": row.to_manager,
                    "auto_send": row.auto_send,
                },
            )
            if row.auto_send:
                self._audit_auto_send(conn, ctx, row.id, True)
            saved = store.load_schedule(conn, row.id, ctx.user_id)
            assert saved is not None  # noqa: S101
            return _schedule_out(conn, saved, self.settings)

    def list_schedules(self, ctx: AccessContext) -> list[ScheduleOut]:
        with tenant_transaction(self.engine, ctx.tenant_id, ctx.user_id) as conn:
            return [
                _schedule_out(conn, s, self.settings)
                for s in store.list_schedules(conn, ctx.user_id)
            ]

    def _owned(self, conn: Any, ctx: AccessContext, schedule_id: UUID) -> store.ScheduleRow:
        schedule = store.lock_owned_schedule(conn, schedule_id, ctx.user_id)
        if schedule is None:
            raise not_found()
        return schedule

    def update_schedule(
        self,
        ctx: AccessContext,
        schedule_id: UUID,
        body: ScheduleUpdate,
        kind_of: Callable[[str], str],
    ) -> ScheduleOut:
        fields = body.model_fields_set
        with tenant_transaction(self.engine, ctx.tenant_id, ctx.user_id) as conn:
            schedule = self._owned(conn, ctx, schedule_id)
            changes: dict[str, Any] = {}
            if "title" in fields:
                changes["title"] = body.title.strip() if body.title else None
            if body.question is not None:
                self._check_question(body.question, kind_of)
                changes["question"] = body.question.strip()
            if body.to_manager is not None or body.recipient_user_id is not None:
                to_manager = bool(body.to_manager)
                recipient = self._resolve_recipient(
                    conn, ctx.user_id, body.recipient_user_id, to_manager
                )
                changes["recipient_user_id"] = recipient.id
                changes["to_manager"] = to_manager
            if body.run_time is not None:
                assert body.weekdays is not None and body.timezone is not None  # noqa: S101
                self._check_zone(body.timezone)
                changes.update(
                    run_time=body.run_time,
                    weekdays=body.weekdays,
                    timezone=body.timezone,
                    interval_seconds=86400,
                    next_run_at=next_slot(
                        datetime.now(UTC), body.run_time, body.weekdays, body.timezone
                    ),
                )
            if body.auto_send is not None and body.auto_send != schedule.auto_send:
                if body.auto_send and (reason := gate.capability(conn, delivery=True)):
                    raise gate_error(reason)
                changes["auto_send"] = body.auto_send
            if not changes:
                raise ActionError(422, "no_changes", "Nothing to change.")
            store.update_schedule(conn, schedule.id, **changes)
            self._audit(
                conn,
                ctx,
                tenant_id=ctx.tenant_id,
                user_id=ctx.user_id,
                action="briefing.update",
                decision="info",
                reason="schedule_updated",
                details={"schedule_id": str(schedule.id), "fields": sorted(changes)},
            )
            if "auto_send" in changes:
                self._audit_auto_send(conn, ctx, schedule.id, changes["auto_send"])
            saved = store.load_schedule(conn, schedule.id, ctx.user_id)
            assert saved is not None  # noqa: S101
            return _schedule_out(conn, saved, self.settings)

    def set_schedule_active(
        self, ctx: AccessContext, schedule_id: UUID, active: bool
    ) -> ScheduleOut:
        """Pause, or resume from the next future slot (paused slots are not replayed)."""

        with tenant_transaction(self.engine, ctx.tenant_id, ctx.user_id) as conn:
            schedule = self._owned(conn, ctx, schedule_id)
            changes: dict[str, Any] = {"active": active}
            if active and not schedule.active:
                changes["next_run_at"] = upcoming(schedule, datetime.now(UTC))
            store.update_schedule(conn, schedule.id, **changes)
            self._audit(
                conn,
                ctx,
                tenant_id=ctx.tenant_id,
                user_id=ctx.user_id,
                action="briefing.activate" if active else "briefing.deactivate",
                decision="info",
                reason="schedule_resumed" if active else "schedule_deactivated",
                details={"schedule_id": str(schedule.id)},
            )
            saved = store.load_schedule(conn, schedule.id, ctx.user_id)
            assert saved is not None  # noqa: S101
            return _schedule_out(conn, saved, self.settings)

    def deactivate_schedule(self, ctx: AccessContext, schedule_id: UUID) -> ScheduleOut:
        return self.set_schedule_active(ctx, schedule_id, False)

    def delete_schedule(self, ctx: AccessContext, schedule_id: UUID) -> None:
        """Hide and stop the task. The row and its runs stay for the audit trail."""

        with tenant_transaction(self.engine, ctx.tenant_id, ctx.user_id) as conn:
            schedule = self._owned(conn, ctx, schedule_id)
            store.update_schedule(conn, schedule.id, active=False, deleted=True)
            self._audit(
                conn,
                ctx,
                tenant_id=ctx.tenant_id,
                user_id=ctx.user_id,
                action="briefing.delete",
                decision="info",
                reason="schedule_deleted",
                details={"schedule_id": str(schedule.id)},
            )

    def run_now(self, ctx: AccessContext, schedule_id: UUID) -> ScheduleOut:
        """Start one run now, outside the rule (the next due time is unchanged). The
        action worker picks it up within its next pass, as it does a due run."""

        with tenant_transaction(self.engine, ctx.tenant_id, ctx.user_id) as conn:
            schedule = self._owned(conn, ctx, schedule_id)
            if reason := gate.capability(conn, delivery=False):
                raise gate_error(reason)
            if store.has_running_occurrence(conn, schedule.id):
                raise ActionError(
                    409, "already_running", "This task is already running. Wait for it to finish."
                )
            epoch = int(
                conn.execute(
                    text("SELECT policy_epoch FROM tenants WHERE id = :t"), {"t": ctx.tenant_id}
                ).scalar_one()
            )
            occurrence_id = uuid.uuid4()
            conn.execute(
                text(
                    """
                    INSERT INTO briefing_occurrences (id, tenant_id, schedule_id, due_at,
                                                      policy_epoch, status, manual)
                    VALUES (:id, :t, :s, clock_timestamp(), :epoch, 'running', true)
                    """
                ),
                {"id": occurrence_id, "t": ctx.tenant_id, "s": schedule.id, "epoch": epoch},
            )
            self._audit(
                conn,
                ctx,
                tenant_id=ctx.tenant_id,
                user_id=ctx.user_id,
                action="briefing.run_now",
                decision="info",
                reason="manual_run_started",
                details={"schedule_id": str(schedule.id), "occurrence_id": str(occurrence_id)},
            )
            saved = store.load_schedule(conn, schedule.id, ctx.user_id)
            assert saved is not None  # noqa: S101
            return _schedule_out(conn, saved, self.settings)


def create_draft_in(
    conn: Any,
    *,
    tenant_id: UUID,
    owner_user_id: UUID,
    source_run_id: UUID,
    recipient_user_id: UUID,
    origin: str,
    sender_name: str,
    request_id: str | None,
    provider: str = "mailpit",
    settings: Settings | None = None,
) -> store.ActionRow:
    """Create version 1 of a draft inside the caller's tenant transaction. Used by the
    API and by scheduled briefings (always Mailpit); never creates an approval."""

    binding = current_binding(conn, provider, mailbox_owner(settings, owner_user_id))
    result = gate.check(
        conn,
        owner_user_id=owner_user_id,
        source_run_id=source_run_id,
        recipient_user_id=recipient_user_id,
        delivery=False,
        binding=binding,
        settings=settings,
        origin=origin,
    )
    if not result.ok or result.run is None or result.recipient is None:
        reason = result.reason or "blocked"
        raise Denied("email.draft", source_run_id, reason, gate_error(reason))
    assert result.run.result is not None  # noqa: S101 - published runs carry a result
    published = result.run.result
    if gate.source_kind(result.run) == "drive_answer":
        # ADR 0604 item 5: a short cited message; no attachment, link or token.
        try:
            subject, body = render_document_email(published, sender_name)
        except UnsupportedSource as exc:
            raise Denied(
                "email.draft", source_run_id, "unsupported_source", gate_error("unsupported_source")
            ) from exc
        return _insert_draft(
            conn,
            tenant_id=tenant_id,
            owner_user_id=owner_user_id,
            source_run_id=source_run_id,
            origin=origin,
            recipient=result.recipient,
            subject=subject,
            body=body,
            published=published,
            pdf=None,
            binding=binding,
            request_id=request_id,
        )
    try:
        # The message first: a result that is not a report is refused as unsupported,
        # not reported as a PDF failure.
        subject, body = render_short_email(published, sender_name, attachment_filename(published))
        pdf = render_report_pdf(published, sender_name)
    except UnsupportedSource as exc:
        raise Denied(
            "email.draft", source_run_id, "unsupported_source", gate_error("unsupported_source")
        ) from exc
    except PdfRenderError as exc:
        raise Denied(
            "email.draft",
            source_run_id,
            "attachment_render_failed",
            gate_error("attachment_render_failed"),
        ) from exc
    return _insert_draft(
        conn,
        tenant_id=tenant_id,
        owner_user_id=owner_user_id,
        source_run_id=source_run_id,
        origin=origin,
        recipient=result.recipient,
        subject=subject,
        body=body,
        published=published,
        pdf=pdf,
        binding=binding,
        request_id=request_id,
    )


def _insert_draft(
    conn: Any,
    *,
    tenant_id: UUID,
    owner_user_id: UUID,
    source_run_id: UUID,
    origin: str,
    recipient: store.UserRow,
    subject: str,
    body: str,
    published: dict[str, Any],
    pdf: Any,
    binding: gate.DeliveryBinding | None,
    request_id: str | None,
) -> store.ActionRow:
    action_id = uuid.uuid4()
    src = source_sha256(published)
    store.insert_action(
        conn,
        action_id=action_id,
        tenant_id=tenant_id,
        owner=owner_user_id,
        run_id=source_run_id,
        origin=origin,
    )
    if pdf is not None:
        store.insert_attachment(
            conn,
            tenant_id,
            action_id=action_id,
            sha256=pdf.sha256,
            filename=pdf.filename,
            content_type=CONTENT_TYPE,
            content=pdf.content,
        )
    row = store.VersionRow(
        action_id,
        1,
        recipient.id,
        recipient.email,
        subject,
        body,
        src,
        "",
        None,
        datetime.now(UTC),
        pdf.sha256 if pdf is not None else None,
        pdf.filename if pdf is not None else None,
        binding.provider if binding else None,
        binding.sender_email if binding else None,
        binding.connection_generation if binding else None,
    )
    row = dataclasses.replace(row, draft_sha256=version_sha(tenant_id, row))
    sha = row.draft_sha256
    store.insert_version(conn, tenant_id, row)
    record_audit_event(
        conn,
        request_id=request_id,
        tenant_id=tenant_id,
        user_id=owner_user_id,
        event_type="action.email",
        action="email.draft",
        decision="info",
        reason="draft_created",
        details={
            "action_id": str(action_id),
            "source_run_id": str(source_run_id),
            "origin": origin,
            "draft_sha256": sha,
            "attachment_sha256": pdf.sha256 if pdf is not None else None,
            "attachment_bytes": pdf.size if pdf is not None else None,
            "provider": binding.provider if binding else "mailpit",
        },
    )
    action = store.load_action(conn, action_id)
    assert action is not None  # noqa: S101
    return action


@dataclass(frozen=True, slots=True)
class StandingSend:
    """The result of an auto-send attempt: queued (``execution_key``) or a reason."""

    execution_key: UUID | None
    reason: str | None


def queue_standing_send(
    conn: Any,
    settings: Settings,
    *,
    tenant_id: UUID,
    schedule: store.ScheduleRow,
    action_id: UUID,
) -> StandingSend:
    """Send a scheduled task's new draft without a review, on the owner's standing
    approval (``auto_send``, given in a signed-in session when the task was saved or
    edited; ADR 0603). Runs in the scheduler's tenant transaction.

    The same current-state checks as an interactive send run here, under the tenant
    policy-epoch lock: sender, packs and the mail connector, source access and the
    recipient's access. The approval row is bound to the schedule instead of a session,
    is never handed out as a token, and is consumed in this transaction together with the
    outbox row, so delivery treats it exactly as a consumed session approval."""

    conn.execute(text("SELECT lock_tenant_policy_epoch()"))
    action = store.load_action(conn, action_id, schedule.owner_user_id, lock=True)
    if action is None or action.status != "draft":
        return StandingSend(None, "action_unavailable")
    current = store.load_version(conn, action.id, action.version)
    assert current is not None  # noqa: S101
    result = gate.check(
        conn,
        owner_user_id=schedule.owner_user_id,
        source_run_id=action.source_run_id,
        recipient_user_id=current.recipient_user_id,
        delivery=True,
        expected_source_sha=current.source_sha256,
        expected_email=current.recipient_email,
        settings=settings,
    )
    if not result.ok:
        return StandingSend(None, result.reason or "blocked")
    approval_id = uuid.uuid4()
    store.insert_approval(
        conn,
        approval_id=approval_id,
        tenant_id=tenant_id,
        action_id=action.id,
        version=current.version,
        draft_sha=current.draft_sha256,
        actor=schedule.owner_user_id,
        session_id=None,
        # Never handed out: nobody can present it to the send endpoint.
        token_sha=token_hash(secrets.token_urlsafe(32)),
        ttl_seconds=settings.action_approval_ttl_seconds,
        schedule_id=schedule.id,
    )
    if not store.consume_approval(conn, approval_id):
        return StandingSend(None, "approval_rejected")
    key = uuid.uuid4()
    store.insert_outbox(
        conn,
        execution_key=key,
        tenant_id=tenant_id,
        action_id=action.id,
        version=current.version,
        approval_id=approval_id,
        message_id=f"<{key}@{settings.mail_message_id_domain}>",
    )
    store.set_action(conn, action.id, status="queued")
    record_audit_event(
        conn,
        request_id=None,
        tenant_id=tenant_id,
        user_id=schedule.owner_user_id,
        event_type="action.email",
        action="email.send",
        decision="allow",
        reason="queued_auto_send",
        details={
            "action_id": str(action.id),
            "approval_id": str(approval_id),
            "schedule_id": str(schedule.id),
            "execution_key": str(key),
            "version": current.version,
        },
    )
    return StandingSend(key, None)


def _delivery(outbox: store.OutboxRow | None) -> DeliveryOut | None:
    if outbox is None:
        return None
    return DeliveryOut(
        execution_key=outbox.execution_key,
        message_id=outbox.message_id,
        status=outbox.status,
        status_reason=outbox.status_reason,
        attempts=outbox.attempts,
        smtp_accepted_at=outbox.smtp_accepted_at,
        confirmed_at=outbox.confirmed_at,
        uncertain_since=outbox.uncertain_since,
        mailpit_id=outbox.mailpit_id,
        provider=outbox.provider,
        provider_message_id=outbox.provider_message_id,
        provider_accepted_at=outbox.provider_accepted_at,
    )


def _address_of(mail_from: str) -> str:
    from email.utils import parseaddr  # noqa: PLC0415

    return parseaddr(mail_from)[1] or mail_from


def rule_text(s: store.ScheduleRow) -> str:
    if s.run_time is not None and s.weekdays is not None:
        return describe(s.run_time, s.weekdays)
    days, rest = divmod(s.interval_seconds, 86400)
    if rest == 0:
        return "Every day" if days == 1 else f"Every {days} days"
    hours = s.interval_seconds // 3600
    return "Every hour" if hours == 1 else f"Every {hours} hours"


def upcoming(s: store.ScheduleRow, now: datetime) -> datetime:
    """The first slot of the schedule's rule strictly after ``now``."""

    if s.run_time is not None and s.weekdays is not None and s.timezone is not None:
        return next_slot(now, s.run_time, s.weekdays, s.timezone)
    step = timedelta(seconds=s.interval_seconds)
    if s.next_run_at > now:
        return s.next_run_at
    behind = (now - s.next_run_at) // step + 1
    return s.next_run_at + step * behind


def _schedule_out(conn: Any, s: store.ScheduleRow, settings: Settings | None = None) -> ScheduleOut:
    recipient = store.load_user(conn, s.recipient_user_id)
    if recipient is not None:
        recipient = gate.resolve_recipient(recipient, settings) or recipient
    occurrences = store.list_occurrences(conn, s.id)
    email: dict[UUID, str] = {}
    action_ids = [o.action_id for o in occurrences if o.action_id is not None]
    if action_ids:
        email = {
            r.id: r.status
            for r in conn.execute(
                text("SELECT id, status FROM email_actions WHERE id = ANY(:ids)"),
                {"ids": action_ids},
            ).all()
        }
    return ScheduleOut(
        schedule_id=s.id,
        title=s.title,
        question=s.question,
        recipient=RecipientOut(
            user_id=s.recipient_user_id,
            display_name=recipient.display_name if recipient else "",
            email=recipient.email if recipient else "",
        ),
        to_manager=s.to_manager,
        interval_seconds=s.interval_seconds,
        run_time=s.run_time,
        weekdays=s.weekdays,
        timezone=s.timezone,
        rule=rule_text(s),
        auto_send=s.auto_send,
        next_run_at=s.next_run_at,
        active=s.active,
        created_at=s.created_at,
        occurrences=[
            OccurrenceOut(
                occurrence_id=o.id,
                due_at=o.due_at,
                status=o.status,
                status_reason=o.status_reason,
                run_id=o.run_id,
                action_id=o.action_id,
                manual=o.manual,
                email_status=email.get(o.action_id) if o.action_id else None,
                finished_at=o.updated_at if o.status != "running" else None,
            )
            for o in occurrences
        ],
    )
