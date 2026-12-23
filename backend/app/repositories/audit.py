"""Audit event persistence (insert-only for the application role)."""

from __future__ import annotations

import json
import logging
from collections.abc import Sequence
from typing import Any
from uuid import UUID

from sqlalchemy import Connection, text

from app.logging_setup import redact_value

logger = logging.getLogger("eaios.audit")

_INSERT = text(
    """
    INSERT INTO audit_events
        (request_id, tenant_id, user_id, event_type, action, resource_id, decision, reason,
         details)
    VALUES (:request_id, :tenant_id, :user_id, :event_type, :action, :resource_id, :decision,
            :reason, CAST(:details AS jsonb))
    """
)
_INSERT_EACH = text(
    """
    INSERT INTO audit_events
        (request_id, tenant_id, user_id, event_type, action, resource_id, decision, reason,
         details)
    SELECT :request_id, :tenant_id, :user_id, :event_type, :action, each.resource_id, :decision,
           :reason, CAST(each.details AS jsonb)
      FROM unnest(CAST(:resources AS uuid[]), CAST(:details AS text[]))
           WITH ORDINALITY AS each(resource_id, details, n)
     ORDER BY each.n
    """
)


def record_audit_event(
    conn: Connection,
    *,
    request_id: str | None,
    event_type: str,
    action: str,
    decision: str,
    reason: str,
    tenant_id: UUID | None = None,
    user_id: UUID | None = None,
    resource_id: UUID | None = None,
    details: dict[str, Any] | None = None,
) -> None:
    """Write an audit row in the caller's transaction and emit a structured log line.

    ``details`` must never contain passwords, tokens, keys or document text; a
    redaction pass is applied as a second line of defence.
    """

    safe_details = redact_value("details", details or {})
    conn.execute(
        _INSERT,
        {
            "request_id": request_id,
            "tenant_id": str(tenant_id) if tenant_id else None,
            "user_id": str(user_id) if user_id else None,
            "event_type": event_type,
            "action": action,
            "resource_id": str(resource_id) if resource_id else None,
            "decision": decision,
            "reason": reason,
            "details": json.dumps(safe_details),
        },
    )
    _log(event_type, action, decision, reason, tenant_id, user_id, resource_id)


def record_audit_events(
    conn: Connection,
    each: Sequence[tuple[UUID, dict[str, Any]]],
    *,
    request_id: str | None,
    event_type: str,
    action: str,
    decision: str,
    reason: str,
    tenant_id: UUID,
    user_id: UUID,
) -> None:
    """The same event for several resources: one row and one log line for each, exactly as
    ``record_audit_event`` writes them, with one statement."""

    if not each:
        return
    conn.execute(
        _INSERT_EACH,
        {
            "request_id": request_id,
            "tenant_id": tenant_id,
            "user_id": user_id,
            "event_type": event_type,
            "action": action,
            "decision": decision,
            "reason": reason,
            "resources": [resource_id for resource_id, _ in each],
            "details": [json.dumps(redact_value("details", details)) for _, details in each],
        },
    )
    for resource_id, _ in each:
        _log(event_type, action, decision, reason, tenant_id, user_id, resource_id)


def _log(
    event_type: str,
    action: str,
    decision: str,
    reason: str,
    tenant_id: UUID | None,
    user_id: UUID | None,
    resource_id: UUID | None,
) -> None:
    logger.info(
        "audit_event",
        extra={
            "event_type": event_type,
            "action": action,
            "decision": decision,
            "reason": reason,
            "tenant_id": str(tenant_id) if tenant_id else None,
            "user_id": str(user_id) if user_id else None,
            "resource_id": str(resource_id) if resource_id else None,
        },
    )
