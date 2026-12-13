"""Integrity of a stored draft version: its hash and the PDF attachment it names.

Shared by the request side (edit, approve, review) and the worker (claim and handoff).
"""

from __future__ import annotations

import hashlib
from typing import Any
from uuid import UUID

from app.actions import store
from app.actions.pdf import CONTENT_TYPE
from app.actions.render import draft_sha256


def version_sha(tenant_id: UUID, v: store.VersionRow, *, version: int | None = None) -> str:
    """The draft hash of a stored version (or of its content under a new number)."""

    return draft_sha256(
        tenant_id=tenant_id,
        action_id=v.action_id,
        version=v.version if version is None else version,
        recipient_user_id=v.recipient_user_id,
        recipient_email=v.recipient_email,
        subject=v.subject,
        body=v.body,
        source_sha=v.source_sha256,
        attachment_sha=v.attachment_sha256,
        attachment_filename=v.attachment_filename,
        provider=v.provider,
        sender_email=v.sender_email,
        connection_generation=v.connection_generation,
    )


def attachment_problem(conn: Any, v: store.VersionRow) -> str | None:
    """The stored PDF a version names must exist with that name and digest."""

    if v.attachment_sha256 is None:
        return None
    row = store.load_attachment(conn, v.action_id, v.attachment_sha256)
    if (
        row is None
        or row.filename != v.attachment_filename
        or row.content_type != CONTENT_TYPE
        or hashlib.sha256(row.content).hexdigest() != v.attachment_sha256
    ):
        return "attachment_integrity"
    return None
