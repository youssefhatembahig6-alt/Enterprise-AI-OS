"""Private, persistent chat history (M8).

Every operation runs in a tenant transaction bound to the signed-in employee and filters
on ``owner_user_id`` explicitly; the database's RESTRICTIVE ``owner_only`` policy enforces
the same rule underneath (migration 0017). A conversation that does not exist, belongs to
another employee or to another organization is reported as ``ConversationNotFound``, and
the API answers all of them with the same 404.

Only the question (with the text it quoted, if any), the chosen handler and the answering
run's id are stored (plus the text of a clarifying question, which has no run). Answers
are replayed from the run, so the employee's current access is checked again every time a
conversation is reopened. A quote is text the employee chose to send, kept as typed.

Quotes taken from answers (2026-12-08 review): a quote that is text of one of the
employee's own earlier answers keeps a reference to that answer's run
(``chat_turns.quote_run_id``, migration 0025). Reopening the conversation, or sending
the quote again, checks the run's content policy (``content_decision``: its dataset,
cited documents and source files) for the caller now; when access has been revoked the
quoted text is hidden like the answer it came from. Text the employee wrote themselves
matches no answer and stays usable as typed.
"""

from __future__ import annotations

import json
import re
import uuid
from dataclasses import dataclass, replace
from datetime import datetime
from uuid import UUID

from sqlalchemy import Engine, text
from sqlalchemy.engine import Connection

from app.db.engine import tenant_transaction
from app.reporting.asked import read_fixed
from app.reporting.store import RunRow, duration_ms
from app.repositories.audit import record_audit_event
from app.security.context import AccessContext

MAX_LISTED = 200
MAX_FOUND = 50
TITLE_MAX = 80


class ConversationNotFound(Exception):
    """Unknown, foreign-employee and foreign-organization conversations alike."""


@dataclass(frozen=True, slots=True)
class ConversationRow:
    id: UUID
    title: str
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class TurnRow:
    id: UUID
    question: str
    handler: str
    run_id: UUID | None
    reply: str | None
    created_at: datetime
    quote: str | None = None
    quote_hidden: bool = False  # quoted from an answer the caller may no longer see
    finished_at: datetime | None = None
    duration_ms: int | None = None


# A quote is matched to an answer when it is a part of the answer's text, or when most of
# its five-word runs are (a selection across a table or several sentences).
_SHINGLE = 5
_MATCHED_SHARE = 0.8
_RUNS_SEARCHED = 200


def _normal(value: str) -> str:
    return " ".join(re.sub(r"[\u201c\u201d\"'`*_|]", " ", value).lower().split())


def _strings(value: object) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [s for v in value.values() for s in _strings(v)]
    if isinstance(value, list):
        return [s for v in value for s in _strings(v)]
    return []


def _shingles(words: list[str]) -> set[str]:
    return {" ".join(words[i : i + _SHINGLE]) for i in range(max(len(words) - _SHINGLE + 1, 1))}


def quoted_from(quote: str, result: object) -> bool:
    """Whether ``quote`` is text of a published result (its sentences, table, citations)."""

    wanted = _normal(quote)
    if not wanted:
        return False
    body = _normal(" ".join(_strings(result)))
    if wanted in body:
        return True
    words = wanted.split()
    if len(words) < _SHINGLE:
        return False
    runs = _shingles(words)
    found = _shingles(body.split())
    return len(runs & found) >= _MATCHED_SHARE * len(runs)


def quote_source(conn: Connection, ctx: AccessContext, quote: str) -> UUID | None:
    """The newest of the caller's own answers that ``quote`` was taken from: published ones,
    and refusals that speak of documents ("Which report do you mean: ...")."""

    rows = conn.execute(
        text(
            "SELECT r.id, coalesce(r.result, (SELECT e.payload -> 'abstention'"
            "   FROM report_run_events e WHERE e.tenant_id = r.tenant_id AND e.run_id = r.id"
            "    AND e.event_type = 'done')) AS result"
            " FROM report_runs r"
            " WHERE r.tenant_id = :t AND r.owner_user_id = :u AND (r.result IS NOT NULL"
            "   OR (r.status = 'abstained' AND EXISTS (SELECT 1 FROM report_run_sources s"
            "       WHERE s.tenant_id = r.tenant_id AND s.run_id = r.id)))"
            " ORDER BY r.created_at DESC LIMIT :n"
        ),
        {"t": ctx.tenant_id, "u": ctx.user_id, "n": _RUNS_SEARCHED},
    ).all()
    for row in rows:
        result = row.result if not isinstance(row.result, str) else json.loads(row.result)
        if quoted_from(quote, result):
            return UUID(str(row.id))
    return None


def quote_visible(conn: Connection, ctx: AccessContext, run_id: UUID) -> bool:
    """Whether the caller may still see the answer a quote was taken from."""

    from app.reporting import store as runs  # noqa: PLC0415 - avoid an import cycle
    from app.reporting.service import content_decision  # noqa: PLC0415

    run = runs.load_run(conn, run_id, ctx.user_id)
    return run is not None and content_decision(conn, ctx.user_id, run).allowed


def _dated(question: str, periods: list[str]) -> str:
    """A fixed sales question with the period its report showed: "the latest full month" was
    June 2026, so "and the month before?" is May."""

    asked = read_fixed(question)
    if asked is None or len(asked.periods) != len(periods):
        return question
    return replace(asked, periods=tuple(periods)).question()


def title_for(question: str) -> str:
    flat = " ".join(question.split())
    return flat if len(flat) <= TITLE_MAX else f"{flat[: TITLE_MAX - 1]}…"


def _owned(conn: Connection, ctx: AccessContext, conversation_id: UUID) -> ConversationRow:
    row = conn.execute(
        text(
            "SELECT id, title, created_at, updated_at FROM chat_conversations"
            " WHERE id = :id AND tenant_id = :t AND owner_user_id = :u"
        ),
        {"id": conversation_id, "t": ctx.tenant_id, "u": ctx.user_id},
    ).one_or_none()
    if row is None:
        raise ConversationNotFound
    return ConversationRow(row.id, row.title, row.created_at, row.updated_at)


_INSERT_TURN = (
    "INSERT INTO chat_turns (id, tenant_id, owner_user_id, conversation_id,"
    " question, handler, run_id, reply)"
    " VALUES (:id, :t, :u, :c, :q, :h, :r, :reply)"
)
_INSERT_QUOTED = (
    "INSERT INTO chat_turns (id, tenant_id, owner_user_id, conversation_id,"
    " question, handler, run_id, reply, quote, quote_run_id)"
    " VALUES (:id, :t, :u, :c, :q, :h, :r, :reply, :quote, :quote_run)"
)


def _append(
    conn: Connection,
    ctx: AccessContext,
    conversation_id: UUID | None,
    question: str,
    handler: str,
    *,
    run_id: UUID | None = None,
    reply: str | None = None,
    quote: str | None = None,
) -> UUID:
    """Insert one turn in the caller's transaction, creating the conversation first when
    ``conversation_id`` is None."""

    if conversation_id is None:
        conversation_id = uuid.uuid4()
        conn.execute(
            text(
                "INSERT INTO chat_conversations (id, tenant_id, owner_user_id, title)"
                " VALUES (:id, :t, :u, :title)"
            ),
            {
                "id": conversation_id,
                "t": ctx.tenant_id,
                "u": ctx.user_id,
                "title": title_for(question),
            },
        )
    else:
        touched = conn.execute(
            text(
                "UPDATE chat_conversations SET updated_at = clock_timestamp()"
                " WHERE id = :id AND tenant_id = :t AND owner_user_id = :u"
            ),
            {"id": conversation_id, "t": ctx.tenant_id, "u": ctx.user_id},
        ).rowcount
        if touched != 1:
            raise ConversationNotFound
    # The quote column is written only when there is a quote, so a turn without one is
    # saved the same way it was before migration 0022 added the column.
    conn.execute(
        text(_INSERT_QUOTED if quote is not None else _INSERT_TURN),
        {
            "id": uuid.uuid4(),
            "t": ctx.tenant_id,
            "u": ctx.user_id,
            "c": conversation_id,
            "q": question,
            "h": handler,
            "r": run_id,
            "reply": reply,
            "quote": quote,
            # Migration 0025: the answer the quote was taken from (None: the employee's own text).
            "quote_run": quote_source(conn, ctx, quote) if quote is not None else None,
        },
    )
    return conversation_id


class ChatHistory:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def conversations(self, ctx: AccessContext) -> list[ConversationRow]:
        with tenant_transaction(self._engine, ctx.tenant_id, ctx.user_id) as conn:
            rows = conn.execute(
                text(
                    "SELECT id, title, created_at, updated_at FROM chat_conversations"
                    " WHERE tenant_id = :t AND owner_user_id = :u"
                    " ORDER BY updated_at DESC, id LIMIT :n"
                ),
                {"t": ctx.tenant_id, "u": ctx.user_id, "n": MAX_LISTED},
            ).all()
        return [ConversationRow(r.id, r.title, r.created_at, r.updated_at) for r in rows]

    def search(self, ctx: AccessContext, query: str) -> list[tuple[ConversationRow, str]]:
        """The caller's conversations with a question that contains every word of ``query``,
        each with its newest such question. Answers are not stored here, so not searched."""

        words = query.replace("\x00", " ").lower().split()
        if not words:
            return []
        with tenant_transaction(self._engine, ctx.tenant_id, ctx.user_id) as conn:
            rows = conn.execute(
                text(
                    "SELECT c.id, c.title, c.created_at, c.updated_at, q.question"
                    " FROM chat_conversations c CROSS JOIN LATERAL ("
                    "  SELECT question FROM chat_turns t"
                    "  WHERE t.tenant_id = :t AND t.owner_user_id = :u AND t.conversation_id = c.id"
                    "  AND (SELECT bool_and(strpos(lower(t.question), w) > 0)"
                    "       FROM unnest(CAST(:words AS text[])) AS w)"
                    "  ORDER BY t.created_at DESC, t.id LIMIT 1) q"
                    " WHERE c.tenant_id = :t AND c.owner_user_id = :u"
                    " ORDER BY c.updated_at DESC, c.id LIMIT :n"
                ),
                {"t": ctx.tenant_id, "u": ctx.user_id, "words": words, "n": MAX_FOUND},
            ).all()
        return [
            (ConversationRow(r.id, r.title, r.created_at, r.updated_at), r.question) for r in rows
        ]

    def get(
        self, ctx: AccessContext, conversation_id: UUID
    ) -> tuple[ConversationRow, list[TurnRow]]:
        with tenant_transaction(self._engine, ctx.tenant_id, ctx.user_id, snapshot=True) as conn:
            conversation = _owned(conn, ctx, conversation_id)
            rows = conn.execute(
                text(
                    "SELECT t.id, t.question, t.handler, t.run_id, t.reply, t.created_at,"
                    " t.quote, t.quote_run_id,"
                    " r.created_at AS run_started_at, r.finished_at AS run_finished_at"
                    " FROM chat_turns t"
                    " LEFT JOIN report_runs r"
                    "   ON r.id = t.run_id AND r.tenant_id = t.tenant_id"
                    "   AND r.owner_user_id = t.owner_user_id"
                    " WHERE t.tenant_id = :t AND t.owner_user_id = :u AND t.conversation_id = :c"
                    " ORDER BY t.created_at, t.id"
                ),
                {"t": ctx.tenant_id, "u": ctx.user_id, "c": conversation_id},
            ).all()
            # A quote from an answer is shown only while that answer may be (rechecked now).
            visible = {
                r.quote_run_id: quote_visible(conn, ctx, r.quote_run_id)
                for r in rows
                if r.quote is not None and r.quote_run_id is not None
            }
        turns = [
            TurnRow(
                r.id,
                r.question,
                r.handler,
                r.run_id,
                r.reply,
                r.created_at,
                r.quote if visible.get(r.quote_run_id, True) else None,
                not visible.get(r.quote_run_id, True),
                r.run_finished_at,
                duration_ms(r.run_started_at, r.run_finished_at),
            )
            for r in rows
        ]
        return conversation, turns

    def quote_usable(self, ctx: AccessContext, quote: str) -> bool:
        """Whether a quote may be sent: the employee's own text, or text of an answer they
        may still see (checked now, before the model reads it)."""

        with tenant_transaction(self._engine, ctx.tenant_id, ctx.user_id) as conn:
            source = quote_source(conn, ctx, quote)
            return source is None or quote_visible(conn, ctx, source)

    def earlier_questions(
        self, ctx: AccessContext, conversation_id: UUID, limit: int = 3
    ) -> list[str]:
        """The last questions of the employee's own conversation, oldest first, so a new one
        may continue them. As the assistant understood them where it reworded them; never an
        answer, whose access would have to be checked again. ``ConversationNotFound`` before any
        run is created for a foreign id."""

        with tenant_transaction(self._engine, ctx.tenant_id, ctx.user_id) as conn:
            _owned(conn, ctx, conversation_id)
            rows = conn.execute(
                text(
                    "SELECT COALESCE(r.question, t.question) AS question,"
                    " r.result->'period'->>'label' AS period,"
                    " r.result->'table'->'row_labels' AS periods FROM chat_turns t"
                    " LEFT JOIN report_runs r ON r.id = t.run_id AND r.owner_user_id = :u"
                    " WHERE t.tenant_id = :t AND t.owner_user_id = :u AND t.conversation_id = :c"
                    " ORDER BY t.created_at DESC, t.id DESC LIMIT :n"
                ),
                {"t": ctx.tenant_id, "u": ctx.user_id, "c": conversation_id, "n": limit},
            ).all()
        return [
            _dated(r.question, r.periods or ([r.period] if r.period else []))
            for r in reversed(rows)
        ]

    @staticmethod
    def record_clarification(
        conn: Connection,
        ctx: AccessContext,
        conversation_id: UUID | None,
        question: str,
        reply: str,
        quote: str | None = None,
    ) -> UUID | None:
        """Append an exchange that has no run. Returns the conversation id, or None when the
        given conversation is no longer the employee's (deleted meanwhile): the turn is then
        not stored."""

        try:
            return _append(
                conn, ctx, conversation_id, question, "clarify", reply=reply, quote=quote
            )
        except ConversationNotFound:
            return None

    @staticmethod
    def record_run(
        conn: Connection,
        ctx: AccessContext,
        conversation_id: UUID | None,
        run: RunRow,
        question: str,
        *,
        created: bool,
        quote: str | None = None,
    ) -> UUID | None:
        """Save a run's turn in the transaction that creates the run (``created``), or find
        the conversation a retried request was saved to. Returns the conversation id.

        The run's unique request key decides which request is the first one, so only that
        request writes a conversation and a turn. A retry writes nothing, whatever
        conversation it names; it returns None when the owner has deleted the conversation
        since, and does not bring it back. When the first request's conversation is gone by
        now, ``ConversationNotFound`` rolls the run back with the turn.

        ``question`` is what the employee typed; the run of an Arabic question holds its
        English reading instead (``app.chat.translation``).
        """

        if created:
            return _append(
                conn, ctx, conversation_id, question, run.kind, run_id=run.id, quote=quote
            )
        return conn.execute(
            text(
                "SELECT conversation_id FROM chat_turns"
                " WHERE tenant_id = :t AND owner_user_id = :u AND run_id = :r"
            ),
            {"t": ctx.tenant_id, "u": ctx.user_id, "r": run.id},
        ).scalar_one_or_none()

    def delete(self, ctx: AccessContext, conversation_id: UUID) -> None:
        with tenant_transaction(self._engine, ctx.tenant_id, ctx.user_id) as conn:
            deleted = conn.execute(
                text(
                    "DELETE FROM chat_conversations"
                    " WHERE id = :id AND tenant_id = :t AND owner_user_id = :u"
                ),
                {"id": conversation_id, "t": ctx.tenant_id, "u": ctx.user_id},
            ).rowcount
            if deleted != 1:
                raise ConversationNotFound
            record_audit_event(
                conn,
                request_id=ctx.request_id,
                tenant_id=ctx.tenant_id,
                user_id=ctx.user_id,
                event_type="chat.history",
                action="chat.conversation.delete",
                decision="allow",
                reason="owner_deleted",
                details={"conversation_id": str(conversation_id)},
            )
