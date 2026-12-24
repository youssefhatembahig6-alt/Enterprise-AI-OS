"""Finding a question's own words in the passages an employee may search.

The nearest passages by meaning miss a fact that one of a hundred similar sections states:
"muster point" stands in one of them, and nothing else about that section is near the
question. This looks for the words themselves, in the stored text, with one statement over
the point ids the search is allowed to use. It adds passages; it never decides that one is
relevant, and it reads nothing the search could not have returned.
"""

from __future__ import annotations

import math
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Literal
from uuid import UUID

from sqlalchemy import Connection, text

from app.documents.language import FOLD_FROM, FOLD_TO, Term, search_terms

MATCHES = 12  # passages considered for their words
ADDED = 2  # passages that may take a place among the nearest ones
PHRASE = 0.5  # what a two-word phrase counts beside its words
MIN_GAIN = 0.2  # of the question's weight, that no chosen passage has yet
# How much of the question a passage must have to be added for its words. One shared word
# ("reference", "date") is no evidence: a passage that far from the question would be shown to
# someone whose question no readable document answers. Two words side by side in both ("muster
# point") may be one part of a longer question.
TELLING = 0.5
TELLING_PHRASE = 0.3


@dataclass(frozen=True, slots=True)
class Found:
    """Which of the question's terms each passage has, best passage first."""

    terms: tuple[Term, ...] = ()
    frequency: tuple[int, ...] = ()  # passages that have each term
    searched: int = 0
    matched: dict[UUID, frozenset[int]] = field(default_factory=dict)

    def weight(self, terms: frozenset[int] | set[int]) -> float:
        """How much of the question these terms are: a word few passages have says more."""

        return sum(
            math.log1p(self.searched / (1 + self.frequency[n]))
            * (PHRASE if self.terms[n].phrase else 1)
            for n in terms
        )

    @property
    def whole(self) -> float:
        return self.weight({n for n, t in enumerate(self.terms) if not t.phrase}) or 1.0

    def coverage(self, point_id: UUID) -> float:
        return self.weight(self.matched.get(point_id, frozenset())) / self.whole

    def telling(self) -> list[UUID]:
        """The passages that have enough of the question to be added, best first."""

        phrases = {n for n, t in enumerate(self.terms) if t.phrase}
        return [
            p
            for p, terms in self.matched.items()
            if self.coverage(p) >= (TELLING_PHRASE if terms & phrases else TELLING)
        ]

    def nowhere(self) -> list[str]:
        """The question's words that no passage has."""

        return [
            t.text
            for t, n in zip(self.terms, self.frequency, strict=True)
            if n == 0 and not t.phrase
        ]


def search(
    conn: Connection,
    point_ids: Sequence[UUID],
    question: str,
    original: str | None = None,
    *,
    keep: Sequence[UUID] = (),
    limit: int = MATCHES,
) -> Found:
    """The passages with the most telling words of the question, and what the passages in
    ``keep`` have of them. Only ``point_ids`` are looked at."""

    terms = search_terms(question, original)
    if not terms or not point_ids:
        return Found()
    rows = conn.execute(
        text(
            """
            WITH body AS MATERIALIZED (
              SELECT c.point_id,
                     -- The folding only changes Arabic letters and digits, and is slow.
                     CASE WHEN c.text ~ :arabic THEN translate(lower(c.text), :fold_from, :fold_to)
                          ELSE lower(c.text) END AS body
                FROM document_chunks c WHERE c.point_id = ANY(:ids)
            ), hit AS MATERIALIZED (
              SELECT b.point_id, t.n, t.share
                FROM body b
                JOIN unnest(CAST(:parts AS text[]), CAST(:patterns AS text[]),
                            CAST(:shares AS float8[])) WITH ORDINALITY AS t(part, pattern, share, n)
                  ON strpos(b.body, t.part) > 0 AND b.body ~ t.pattern
            ), freq AS (
              SELECT n, count(*) AS passages FROM hit GROUP BY n
            ), scored AS (
              SELECT h.point_id, array_agg(CAST(h.n AS int)) AS terms,
                     sum(h.share * ln(1 + :total / (1.0 + f.passages))) AS weight
                FROM hit h JOIN freq f USING (n) GROUP BY h.point_id
            ), best AS (
              SELECT *, row_number() OVER (ORDER BY weight DESC, point_id) AS place FROM scored
            )
            SELECT point_id, terms, weight,
                   (SELECT jsonb_object_agg(n, passages) FROM freq) AS frequency
              FROM best WHERE place <= :limit OR point_id = ANY(:keep)
             ORDER BY place
            """
        ),
        {
            "ids": list(point_ids),
            "keep": list(keep),
            "parts": [t.contains for t in terms],
            "patterns": [t.pattern for t in terms],
            "shares": [PHRASE if t.phrase else 1.0 for t in terms],
            "arabic": "[\u0600-\u06ff]",
            "fold_from": FOLD_FROM,
            "fold_to": FOLD_TO,
            "total": float(len(point_ids)),
            "limit": limit,
        },
    ).all()
    counts = {int(n): int(c) for n, c in (rows[0].frequency if rows else {}).items()}
    return Found(
        terms,
        tuple(counts.get(n, 0) for n in range(1, len(terms) + 1)),
        len(point_ids),
        {r.point_id: frozenset(n - 1 for n in r.terms) for r in rows},
    )


def completed(
    chosen: Sequence[UUID], found: Found, limit: int, there: Sequence[UUID] = ()
) -> list[UUID]:
    """``chosen`` (the nearest passages, best first) with the passages ``there``, at the
    place the question names, and up to ``ADDED`` passages that have telling words of the
    question which none of the chosen has. A passage gives up its place only from the end of
    the list, and never the first one."""

    out = [p for p in chosen if p not in there]
    out[1:1] = there
    added: set[UUID] = set(there)
    covered: set[int] = set().union(*(found.matched.get(p, frozenset()) for p in out))
    for point_id in found.telling():
        terms = found.matched[point_id]
        if len(added) - len(there) == ADDED:
            break
        if point_id in out or found.weight(terms - covered) < MIN_GAIN * found.whole:
            continue
        best = max((found.coverage(p) for p in out), default=0.0)
        # The passage that has the most of the question's words must survive a short prompt.
        out.insert(1 if found.coverage(point_id) > best else len(out), point_id)
        added.add(point_id)
        covered |= terms
    while len(out) > limit:
        droppable = [p for p in out[1:] if p not in added]
        if not droppable:
            break
        out.remove(min(reversed(droppable), key=found.coverage))
    return out


# -- "near the end of the manual" ------------------------------------------------------------

Place = Literal["start", "middle", "end"]
# Of a document: "by the end of the month" is a time.
_OF = (
    r"\s+(?:part\s+)?(?:of|in)\s+(?:the|this|that|our|my)\s+(?:[\w-]+\s+){0,3}?"
    r"(?:manual|document|file|report|guide|handbook|policy|procedure|text|memo|log|note)\b"
)
_PLACES: tuple[tuple[Place, re.Pattern[str]], ...] = (
    ("end", re.compile(rf"\b(?:end|bottom|last\s+(?:part|pages?|sections?)){_OF}", re.I)),
    ("start", re.compile(rf"\b(?:start|beginning|top|first\s+(?:part|pages?)){_OF}", re.I)),
    ("middle", re.compile(rf"\b(?:middle|halfway\s+point){_OF}", re.I)),
)
PLACE_PASSAGES = 5  # all are shown: where a fact stands says nothing about its words


def asked_place(question: str) -> Place | None:
    return next((place for place, pattern in _PLACES if pattern.search(question)), None)


def at_place(
    conn: Connection, point_ids: Sequence[UUID], found: Sequence[UUID], place: Place
) -> list[UUID]:
    """The passages at that place of the document that most of the ``found`` ones are from.
    Only ``point_ids`` are looked at."""

    rows = conn.execute(
        text(
            """
            WITH asked AS (
              SELECT document_id, generation FROM document_chunks
               WHERE point_id = ANY(:found) AND point_id = ANY(:ids)
               GROUP BY 1, 2 ORDER BY count(*) DESC, 1 LIMIT 1
            )
            SELECT c.point_id FROM document_chunks c JOIN asked USING (document_id, generation)
             WHERE c.point_id = ANY(:ids) ORDER BY c.ordinal
            """
        ),
        {"ids": list(point_ids), "found": list(found)},
    ).scalars()
    size = len(every := list(rows))
    first = {"start": 0, "middle": (size - PLACE_PASSAGES) // 2, "end": size - PLACE_PASSAGES}
    begin = max(first[place], 0)
    return every[begin : begin + PLACE_PASSAGES]
