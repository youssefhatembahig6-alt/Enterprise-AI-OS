"""Does a file the employee may open answer a question that names nothing of the company?

"What does the vending machine in Alexandria accept?" has no company word, so it was sent to
General, which wrote a likely answer while the employee's own file had the right one. Before
such a question leaves the company's sources, the passages the employee may search are
checked once: for a row of a table that the question asks for, or for a passage that has most
of the question's telling words, a name among them, and is also near it in meaning. Files the
employee may not open are never looked at, so they change nothing, and the answer itself is
still made, checked and refused by the document workflow.
"""

from __future__ import annotations

import logging
import re
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy import Connection, Engine

from app.config import Settings
from app.db.engine import tenant_transaction
from app.documents import access, language, table_rows, text_search
from app.documents.ingest import collection_name
from app.documents.qdrant import QdrantClient, QdrantError
from app.reporting.model_client import CancelToken, ModelClient, ModelError
from app.security.context import AccessContext

log = logging.getLogger("eaios.chat")

CLOSEST = 3  # passages compared by meaning
NAMED = 0.5  # of the question's weight a passage has to have, with a name of the question
UNNAMED = 0.8  # and without one, of at least three words
STRONGER = 0.1  # how much nearer a passage must be that shares no words, or no name


class FileProbe:
    def __init__(
        self, engine: Engine, settings: Settings, model: ModelClient, qdrant: QdrantClient
    ) -> None:
        self._engine = engine
        self._settings = settings
        self._model = model
        self._qdrant = qdrant

    def matches(
        self,
        ctx: AccessContext,
        question: str,
        original: str | None = None,
        *,
        rows_only: bool = False,
        cancel: CancelToken | None = None,
    ) -> bool:
        """One short read transaction and at most one embedding call; no text is returned.
        ``rows_only``: only a row that the whole question describes counts."""

        settings = self._settings
        near: dict[UUID, float] = {}  # the least nearness each passage needs
        with tenant_transaction(self._engine, ctx.tenant_id, ctx.user_id) as conn:
            asks_row = settings.document_row_views and any(
                (want := table_rows.asked(q)) is not None and want.form == "row"
                for q in (question, original)
                if q
            )
            words = settings.document_text_search and not rows_only
            if not asks_row and not words:
                return False
            elig = access.eligible(conn, ctx.user_id)
            if not elig.point_ids:
                return False
            if asks_row:
                found = table_rows.plan(conn, ctx.user_id, elig, question, original)
                if found is not None and (found[0].statements or found[0].refusal):
                    return True  # the row is there, also when its column has to be asked for
            if words:
                near = self._by_words(conn, elig, question, original)
        if not near:
            return False
        try:
            questions = [question, *([original] if original else [])]
            vectors = self._model.embed_text(questions, cancel=cancel)
            hits = self._qdrant.query_nearest(
                collection_name(settings, self._model),
                [v.dense for v in vectors],
                access.search_filter(ctx.tenant_id, tuple(near)),
                CLOSEST,
            )
        except (ModelError, QdrantError):
            log.warning("file_probe_unavailable")
            return False  # the question goes where it went before
        return any(h.score >= near.get(UUID(h.point_id), 1.0) for h in hits)

    def _by_words(
        self, conn: Connection, elig: access.Eligibility, question: str, original: str | None
    ) -> dict[UUID, float]:
        least = self._settings.file_match_min_score
        near: dict[UUID, float] = {}
        for asked in filter(None, (question, original)):
            found = text_search.search(conn, elig.point_ids, asked, limit=CLOSEST)
            named = _names(asked)
            for point_id, terms in found.matched.items():
                words = {found.terms[n].text for n in terms if not found.terms[n].phrase}
                share = found.coverage(point_id)
                if len(words) >= 2 and words & named and share >= NAMED:
                    near[point_id] = least
                elif len(words) >= 3 and share >= UNNAMED:
                    near.setdefault(point_id, least + STRONGER)
        if not near and original is None and _names(question):
            # An Arabic file shares no words with an English question: only its meaning can
            # speak for it, and then it has to be clear.
            near = dict.fromkeys(_arabic_passages(conn, elig.point_ids), least + STRONGER)
        return near


_WORD = re.compile(r"[^\W_]+")


def _names(question: str) -> set[str]:
    """The words of a question that name something: written with a capital inside a sentence,
    or with a digit. Arabic has no capitals, so there every word that is not common counts."""

    out = set()
    for m in _WORD.finditer(question):
        word = m.group(0)
        inside = m.start() > 0 and not re.search(r"[.!?]\s*$", question[: m.start()])
        if language.has_arabic(word) or (
            len(word) > 1 and (any(c.isdigit() for c in word) or (inside and word[0].isupper()))
        ):
            out.add(language.fold(word))
    return out


def _arabic_passages(conn: Connection, point_ids: tuple[UUID, ...]) -> list[UUID]:
    return list(
        conn.execute(
            sa.text(
                "SELECT point_id FROM document_chunks"
                " WHERE point_id = ANY(:ids) AND text ~ '[\u0621-\u064a]{3}'"
            ),
            {"ids": list(point_ids)},
        ).scalars()
    )
