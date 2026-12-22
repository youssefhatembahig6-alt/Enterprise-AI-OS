"""``consultant_requests``: the structured part of a consultant question, per run."""

from __future__ import annotations

import json
from typing import Any
from uuid import UUID

from sqlalchemy import Connection, text


def save(
    conn: Connection,
    *,
    tenant_id: UUID,
    run_id: UUID,
    owner_user_id: UUID,
    request: dict[str, Any],
    parent_run_id: UUID | None = None,
) -> None:
    conn.execute(
        text(
            "INSERT INTO consultant_requests (run_id, tenant_id, owner_user_id, request,"
            " parent_run_id) VALUES (:r, :t, :u, CAST(:q AS jsonb), :p)"
            " ON CONFLICT (run_id) DO NOTHING"
        ),
        {
            "r": run_id,
            "t": tenant_id,
            "u": owner_user_id,
            "q": json.dumps(request, default=str),
            "p": parent_run_id,
        },
    )


def load(conn: Connection, run_id: UUID) -> dict[str, Any] | None:
    row = conn.execute(
        text("SELECT request FROM consultant_requests WHERE run_id = :r"), {"r": run_id}
    ).one_or_none()
    return dict(row.request) if row is not None else None


def parent(conn: Connection, run_id: UUID) -> UUID | None:
    return conn.execute(
        text("SELECT parent_run_id FROM consultant_requests WHERE run_id = :r"), {"r": run_id}
    ).scalar_one_or_none()


def first_run(conn: Connection, run_id: UUID) -> UUID:
    """The run in which the question was asked, for a brief that was calculated again."""

    while (above := parent(conn, run_id)) is not None:
        run_id = above
    return run_id


def typed_question(conn: Connection, run_id: UUID, user_id: UUID) -> str:
    """The question as its owner typed it. The run of an Arabic question holds its English
    reading (``app.chat.history``)."""

    found = conn.execute(
        text("SELECT question FROM chat_turns WHERE run_id = :r AND owner_user_id = :u"),
        {"r": run_id, "u": user_id},
    ).scalar()
    return str(found or "")


__all__ = ["first_run", "load", "parent", "save", "typed_question"]
