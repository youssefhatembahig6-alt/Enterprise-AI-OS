"""Local feature reranking over a tenant-filtered semantic shortlist."""

import math
import re
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from uuid import UUID

from app.documents import access, reconciliations, record_facts, store
from app.documents.evidence import requested_source
from app.documents.identifiers import kind_identifiers
from app.documents.qdrant import Hit


@dataclass(frozen=True)
class Candidate:
    document: str
    title: str
    text: str
    bound: bool
    score: float


_MONTHS = [
    "january",
    "february",
    "march",
    "april",
    "may",
    "june",
    "july",
    "august",
    "september",
    "october",
    "november",
    "december",
]
_ORDINALS = ["first", "second", "third", "fourth"]


def quarters(text: str) -> set[int]:
    lower = text.lower()
    result = {int(n) for n in re.findall(r"\bq([1-4])\b", lower)}
    for i, word in enumerate(_ORDINALS):
        if re.search(rf"\b{word} quarter\b", lower):
            result.add(i + 1)
        start, end = _MONTHS[i * 3], _MONTHS[i * 3 + 2]
        if re.search(rf"\b{start}\s*(?:-|\u2013|to|through)\s*{end}\b", lower):
            result.add(i + 1)
    return result


def _period(question: str, candidate: Candidate, bounds: tuple[date, date] | None) -> float:
    title = candidate.title.split("] ", 1)[-1]
    if (
        bounds
        and reconciliations.compares_bounds(question)
        and candidate.bound
        and reconciliations.aggregate(title, candidate.text)
    ):
        # A regional breakdown or monthly close cannot stand in for the entire period.
        return 0.5 if any(reconciliations.quarter(d) in title for d in bounds) else 0
    requested = quarters(question)
    if not requested:
        return 0
    years = set(re.findall(r"\b(?:19|20)\d{2}\b", question))
    dated = set(re.findall(r"\b(?:19|20)\d{2}\b", title))
    if years and dated and not years & dated:
        return -0.2
    if requested & quarters(title):
        return 0.16 if not years or years & dated else 0.05
    return -0.1 if quarters(title) else 0


_ARABIC_SCRIPT = re.compile(r"[\u0600-\u06FF]")


def rank(
    question: str,
    candidates: list[Candidate],
    terms: Callable[[str], set[str]],
    bounds: tuple[date, date] | None = None,
    prefer_arabic: bool = False,
) -> list[int]:
    """Keep dense similarity for paraphrases, favour rare shared terms and identifiers.
    Deduplicate repeated evidence before taking the prompt budget. Retain secondary
    chunks for narrower searches and let the caller expand tables after selection.
    """
    query = terms(question)
    ids = set(re.findall(r"\b[a-z]+-\d+\b", question.lower()))
    matches = [query & terms(c.title.split("] ", 1)[-1] + " " + c.text) for c in candidates]
    freq = Counter(t for match in matches for t in match)
    weights = {t: math.log1p(len(candidates) / (1 + freq[t])) for t in query}
    total = sum(weights[t] for t in sorted(query)) or 1
    scores = []
    field_lookup = record_facts.needs_field(question)
    for c, match in zip(candidates, matches, strict=True):
        surface = c.title + " " + c.text
        lexical = sum(weights[t] for t in sorted(match)) / total
        exact = ids & set(re.findall(r"\b[a-z]+-\d+\b", surface.lower()))
        score = c.score + 0.22 * lexical + (0.24 if exact else 0)
        score += _period(question, c, bounds)
        if field_lookup:
            # A table of related deadlines can otherwise displace the named rule.
            field = record_facts.field_pattern(question, c.title, c.bound)
            if field and field.search(c.text):
                score += 0.4
        if re.search(r"\b(?:causes?|caused|why)\b", question, re.I) and match:
            if re.search(r"\b(?:common|likely|root) cause\b", c.text, re.I):
                score += 0.15
            if re.search(r"<[a-z]+>", c.text, re.I):
                score -= 0.15
        if any(f not in question for f in kind_identifiers(question, surface)):
            # "the support ticket number": a passage giving a SUP-... identifier.
            score += 0.15
        if not requested_source(question, c.title):
            # "stated in the quarterly sales report": another document is never the answer
            # (the evidence filter drops it later), so it must not take the named one's place.
            score -= 1.0
        if (
            c.bound
            and re.search(r"\b(?:rank\w*|top|highest)\b", question, re.I)
            and (m := re.search(r"\brank ([1-9]\d{0,5})\b", c.text, re.I))
        ):
            score += 0.12 + 0.08 / int(m[1])
        # For a list request, prefer a catalogue with several distinct codes
        # over a single item's detail card. Specific code lookups keep their exact boost.
        if not ids and re.search(r"\b(?:codes|skus|identifiers|part numbers)\b", question, re.I):
            codes = set(re.findall(r"\b[A-Z]{2,}-\d+\b", c.text))
            if len(codes) > 1 and match:
                score += 0.12
        if (
            prefer_arabic
            and match
            and ("/ar]" in c.title.lower() or _ARABIC_SCRIPT.search(c.title + " " + c.text[:200]))
        ):
            # Bounded tie-breaker between similarly relevant passages; never override a
            # materially more relevant English source solely because the query is Arabic.
            score += 0.025
        scores.append(score)
    order = sorted(range(len(scores)), key=lambda i: -scores[i])
    # Repeated forms with only a few values changed can crowd out a
    # complementary source. Allow two representatives for comparisons.
    bodies = [terms(c.text) for c in candidates]
    seen: set[str] = set()
    primary: list[int] = []
    secondary: list[int] = []
    for i in order:
        key = candidates[i].document
        siblings = sum(
            len(bodies[i] & bodies[j]) > 0.5 * len(bodies[i] | bodies[j]) for j in primary
        )
        (secondary if key in seen or siblings >= 2 else primary).append(i)
        seen.add(key)
    return primary + secondary


def select(
    question: str,
    hits: list[Hit],
    chunks: dict[UUID, store.ChunkRow],
    eligible: access.Eligibility,
    terms: Callable[[str], set[str]],
    bounds: tuple[date, date] | None,
    limit: int,
    fused: list[Hit],
    prefer_arabic: bool = False,
) -> list[Hit]:
    allowed = set(eligible.point_ids)
    prior = {h.point_id: 0.8 / (10 + i) for i, h in enumerate(fused)}
    candidates = []
    valid = []
    for hit in hits:
        chunk = chunks.get(UUID(hit.point_id))
        if chunk is None or chunk.point_id not in allowed:
            continue
        doc = eligible.candidates.get(chunk.document_id)
        if doc is None or chunk.generation != doc.active_generation:
            continue
        candidates.append(
            Candidate(
                str(doc.id),
                doc.title,
                chunk.text,
                doc.required_dataset_id is not None,
                hit.score + prior.get(hit.point_id, 0),
            )
        )
        valid.append(hit)
    return [
        valid[i]
        for i in rank(question, candidates, terms, bounds, prefer_arabic=prefer_arabic)[:limit]
    ]
