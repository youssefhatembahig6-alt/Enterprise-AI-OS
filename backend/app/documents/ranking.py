"""Local feature reranking over a tenant-filtered semantic shortlist."""

import hashlib
import math
import re
from collections import Counter
from collections.abc import Callable
from collections.abc import Set as AbstractSet
from dataclasses import dataclass
from datetime import date
from uuid import UUID

from app.documents import access, language, numeric, reconciliations, record_facts, store
from app.documents.evidence import requested_source
from app.documents.identifiers import kind_identifiers
from app.documents.numeric import ID_RE as _ID_RE
from app.documents.numeric import PassageEvidence as _PassageEvidence
from app.documents.numeric import extract_evidence as _extract_evidence
from app.documents.qdrant import Hit


@dataclass(frozen=True)
class Candidate:
    document: str
    title: str
    text: str
    bound: bool
    score: float
    ordinal: int | None = None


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
_LATIN_SCRIPT = re.compile(r"[A-Za-z]")
_EDITION_TAG = re.compile(r"^\[([^\]]+?)/(ar|en)\]", re.I)
_ARABIC_TIE_BOOST = 0.025


def _passage_anchors(text: str) -> set[str]:
    """Normalized anchor strings preserving percentage semantics and Arabic numerals."""

    ev = numeric.extract_evidence(text)
    out: set[str] = set()
    out.update(ev.ids)
    out.update(ev.dates)
    out.update(ev.percentages)
    out.update(f"{c} {v}" for c, v in ev.amounts)
    out.update(ev.quantities)
    out.update(ev.years)
    return out


def _sets_conflict[T](a: AbstractSet[T], b: AbstractSet[T]) -> bool:
    """Whether two non-empty evidence sets diverge symmetrically (each has at least one
    value absent from the other), distinguishing explicit contradiction from a subset."""

    return bool(a) and bool(b) and bool(a - b) and bool(b - a)


def _has_substantive_conflict(
    ar_ev: _PassageEvidence,
    en_ev: _PassageEvidence,
    ar_count_for_base: int,
    ar_item_freq: Counter[tuple[str, str]],
) -> bool:
    """Whether two passages contradict each other on any typed evidence category."""

    if _sets_conflict(ar_ev.ids, en_ev.ids):
        return True
    if _sets_conflict(ar_ev.dates, en_ev.dates):
        return True
    if _sets_conflict(ar_ev.percentages, en_ev.percentages):
        return True
    if _sets_conflict(ar_ev.amounts, en_ev.amounts):
        return True
    # Cross-check when one side writes a currency and the other writes a bare amount.
    if en_ev.amounts and not ar_ev.amounts and ar_ev.quantities:
        en_vals = {v for _c, v in en_ev.amounts}
        if _sets_conflict(en_vals, ar_ev.quantities):
            return True
    if ar_ev.amounts and not en_ev.amounts and en_ev.quantities:
        ar_vals = {v for _c, v in ar_ev.amounts}
        if _sets_conflict(ar_vals, en_ev.quantities):
            return True
    ar_qty = {
        q for q in ar_ev.quantities if not (ar_count_for_base > 1 and ar_item_freq[("qty", q)] > 1)
    }
    en_qty = {
        q for q in en_ev.quantities if not (ar_count_for_base > 1 and ar_item_freq[("qty", q)] > 1)
    }
    if _sets_conflict(ar_qty, en_qty):
        return True
    return _sets_conflict(ar_ev.years, en_ev.years)


def _passage_corresponds(
    ar: Candidate,
    en: Candidate,
    ar_ev: _PassageEvidence,
    en_ev: _PassageEvidence,
    ar_count_for_base: int,
    ar_item_freq: Counter[tuple[str, str]],
) -> bool:
    """Whether an Arabic chunk reliably corresponds to an English chunk of the same
    bilingual document base without any typed evidence conflict."""

    if _has_substantive_conflict(ar_ev, en_ev, ar_count_for_base, ar_item_freq):
        return False

    ar_items = {
        item
        for item in ar_ev.typed_items()
        if not (item[0] == "qty" and ar_count_for_base > 1 and ar_item_freq[item] > 1)
    }
    en_items = {
        item
        for item in en_ev.typed_items()
        if not (item[0] == "qty" and ar_count_for_base > 1 and ar_item_freq[item] > 1)
    }
    shared = ar_items & en_items
    # Allow bare-quantity match to a currency-tagged amount when one side omits currency.
    if en_ev.amounts and not ar_ev.amounts:
        for _c, v in en_ev.amounts:
            if v in ar_ev.quantities:
                shared.add(("qty", v))
    elif ar_ev.amounts and not en_ev.amounts:
        for _c, v in ar_ev.amounts:
            if v in en_ev.quantities:
                shared.add(("qty", v))

    if ar_count_for_base > 1 and en_items and not shared:
        return False
    # If one side has percentages and the other does not (e.g., 15% vs bare 15), do not match
    # when multiple Arabic chunks exist.
    if ar_count_for_base > 1 and bool(en_ev.percentages) != bool(ar_ev.percentages):
        return False

    distinctive = {
        item
        for item in shared
        if ar_item_freq[item] == 1 and item not in {("qty", "1"), ("qty", "2")}
    }
    if ar.ordinal is not None and en.ordinal is not None:
        if ar.ordinal == en.ordinal:
            return True
        if ar_ev.ids and en_ev.ids and (ar_ev.ids & en_ev.ids):
            return True
        return bool(distinctive) and abs(ar.ordinal - en.ordinal) <= 2

    if ar_count_for_base > 1:
        return bool(distinctive)
    return True


def _edition_info(title: str) -> tuple[str | None, str | None]:
    """Return ``(normalized_base_key, lang)`` for ``[PREFIX/ar]`` or ``[PREFIX/en]`` titles."""

    match = _EDITION_TAG.match(title.strip())
    if match is None:
        return None, None
    return match.group(1).strip().lower(), match.group(2).lower()


def _is_arabic_candidate(candidate: Candidate) -> bool:
    """Whether ``candidate`` is genuinely an Arabic document rather than an English
    document containing incidental Arabic characters or proper nouns."""

    _base, lang = _edition_info(candidate.title)
    if lang == "ar":
        return True
    if lang == "en":
        return False
    sample = candidate.title + " " + candidate.text[:400]
    arabic_letters = sum(1 for ch in _ARABIC_SCRIPT.findall(sample) if ch.isalpha())
    latin_letters = len(_LATIN_SCRIPT.findall(sample))
    return arabic_letters >= 4 and arabic_letters > latin_letters


def _own_words(original: str, candidates: list[Candidate]) -> dict[int, float]:
    """For each passage in Arabic, its share of the words of the question as typed in Arabic."""

    asked = language.arabic_words(original)
    if not asked:
        return {}
    has = {
        i: {
            n
            for n, word in enumerate(asked)
            if word & {form for said in language.arabic_words(c.text) for form in said}
        }
        for i, c in enumerate(candidates)
        if language.is_arabic(c.text)
    }
    freq = Counter(n for found in has.values() for n in found)
    weights = [math.log1p(len(candidates) / (1 + freq[n])) for n in range(len(asked))]
    total = sum(weights) or 1
    return {i: sum(weights[n] for n in sorted(found)) / total for i, found in has.items()}


def rank(  # noqa: PLR0915 - single bounded scoring and deduplication pass
    question: str,
    candidates: list[Candidate],
    terms: Callable[[str], set[str]],
    bounds: tuple[date, date] | None = None,
    prefer_arabic: bool = False,
    original: str | None = None,
) -> list[int]:
    """Keep dense similarity for paraphrases, favour rare shared terms and identifiers.
    Deduplicate repeated evidence before taking the prompt budget. Retain secondary
    chunks for narrower searches and let the caller expand tables after selection.
    """
    query = terms(question)
    ids = set(_ID_RE.findall(question.lower()))
    matches = [query & terms(c.title.split("] ", 1)[-1] + " " + c.text) for c in candidates]
    freq = Counter(t for match in matches for t in match)
    weights = {t: math.log1p(len(candidates) / (1 + freq[t])) for t in query}
    total = sum(weights[t] for t in sorted(query)) or 1
    scores: list[float] = []
    lexical_bonuses: list[float] = []
    nonlexical_deltas: list[float] = []
    exact_sets: list[set[str]] = []
    requested_ok: list[bool] = []
    field_lookup = record_facts.needs_field(question)
    shares = [sum(weights[t] for t in sorted(match)) / total for match in matches]
    if original:
        for i, share in _own_words(original, candidates).items():
            shares[i] = max(shares[i], share)
    elif not prefer_arabic:
        # Typed in English: the words of an Arabic passage cannot be compared with it.
        # It counts like the average of the others, unless its English edition is one of them.
        arabic = {i for i, c in enumerate(candidates) if language.is_arabic(c.text)}
        editions = {_edition_info(c.title) for c in candidates}
        compared = [s for i, s in enumerate(shares) if i not in arabic]
        for i in arabic if compared else ():
            if (_edition_info(candidates[i].title)[0] or "", "en") not in editions:
                shares[i] = max(shares[i], sum(compared) / len(compared))
    for c, match, share in zip(candidates, matches, shares, strict=True):
        surface = c.title + " " + c.text
        lexical_bonus = 0.22 * share
        exact = ids & set(_ID_RE.findall(surface.lower()))
        exact_sets.append(exact)
        nonlexical = 0.24 if exact else 0.0
        nonlexical += _period(question, c, bounds)
        if field_lookup:
            # A table of related deadlines can otherwise displace the named rule.
            field = record_facts.field_pattern(question, c.title, c.bound)
            if field and field.search(c.text):
                nonlexical += 0.4
        if re.search(r"\b(?:causes?|caused|why)\b", question, re.I) and match:
            if re.search(r"\b(?:common|likely|root) cause\b", c.text, re.I):
                nonlexical += 0.15
            if re.search(r"<[a-z]+>", c.text, re.I):
                nonlexical -= 0.15
        if any(f not in question for f in kind_identifiers(question, surface)):
            # "the support ticket number": a passage giving a SUP-... identifier.
            nonlexical += 0.15
        source_ok = requested_source(question, c.title)
        requested_ok.append(source_ok)
        if not source_ok:
            # "stated in the quarterly sales report": another document is never the answer
            # (the evidence filter drops it later), so it must not take the named one's place.
            nonlexical -= 1.0
        if (
            c.bound
            and re.search(r"\b(?:rank\w*|top|highest)\b", question, re.I)
            and (m := re.search(r"\brank ([1-9]\d{0,5})\b", c.text, re.I))
        ):
            nonlexical += 0.12 + 0.08 / int(m[1])
        # For a list request, prefer a catalogue with several distinct codes
        # over a single item's detail card. Specific code lookups keep their exact boost.
        if not ids and re.search(r"\b(?:codes|skus|identifiers|part numbers)\b", question, re.I):
            codes = set(re.findall(r"\b[A-Z]{2,}-\d+\b", c.text))
            if len(codes) > 1 and match:
                nonlexical += 0.12
        lexical_bonuses.append(lexical_bonus)
        nonlexical_deltas.append(nonlexical)
        scores.append(c.score + lexical_bonus + nonlexical)

    if prefer_arabic and candidates:
        # Pre-extract typed evidence once per candidate and track per-base Arabic item frequency.
        evidences = [_extract_evidence(c.text) for c in candidates]
        en_by_base: dict[str, list[int]] = {}
        ar_count_by_base: Counter[str] = Counter()
        ar_item_freq_by_base: dict[str, Counter[tuple[str, str]]] = {}
        for i, c in enumerate(candidates):
            base, lang = _edition_info(c.title)
            if base and lang == "en":
                en_by_base.setdefault(base, []).append(i)
            elif base and lang == "ar":
                ar_count_by_base[base] += 1
                ar_item_freq_by_base.setdefault(base, Counter()).update(evidences[i].typed_items())
        top_dense = max(c.score for c in candidates)
        for i, (c, match) in enumerate(zip(candidates, matches, strict=True)):
            if not requested_ok[i] or not _is_arabic_candidate(c):
                continue
            if nonlexical_deltas[i] < 0:
                # Preserve the Arabic candidate's own period/source/template penalties.
                continue
            base, lang = _edition_info(c.title)
            paired = False
            conflicting_counterpart = False
            if base and lang == "ar" and base in en_by_base:
                item_freq = ar_item_freq_by_base[base]
                ar_count = ar_count_by_base[base]
                matching_en = [
                    j
                    for j in en_by_base[base]
                    if requested_ok[j]
                    and exact_sets[i] >= exact_sets[j]
                    and c.score >= candidates[j].score - _ARABIC_TIE_BOOST
                    and _passage_corresponds(
                        c, candidates[j], evidences[i], evidences[j], ar_count, item_freq
                    )
                ]
                if matching_en:
                    j = max(matching_en, key=lambda idx: lexical_bonuses[idx])
                    # Transfer ONLY English lexical parity; never transfer period, field,
                    # identifier, source, or ranking bonuses, and preserve Arabic's own
                    # non-lexical score.
                    if lexical_bonuses[j] > lexical_bonuses[i]:
                        scores[i] += lexical_bonuses[j] - lexical_bonuses[i]
                    paired = True
                elif ar_count == 1 and any(
                    _has_substantive_conflict(evidences[i], evidences[j], ar_count, item_freq)
                    for j in en_by_base[base]
                ):
                    # Unresolved substantive conflict between the sole Arabic and English
                    # editions of the same record: remain conservative and do not apply an
                    # artificial language boost.
                    conflicting_counterpart = True
            if not conflicting_counterpart and (
                match or paired or c.score >= top_dense - _ARABIC_TIE_BOOST
            ):
                # Bounded tie-breaker between similarly relevant passages; never override a
                # materially more relevant English source solely because the query is Arabic.
                scores[i] += _ARABIC_TIE_BOOST

    order = sorted(
        range(len(scores)),
        key=lambda i: (
            -round(scores[i], 9),
            candidates[i].document,
            candidates[i].title,
            candidates[i].ordinal if candidates[i].ordinal is not None else -1,
            hashlib.sha256(candidates[i].text.encode("utf-8")).hexdigest(),
            i,
        ),
    )
    # Repeated forms with only a few values changed can crowd out a
    # complementary source. Allow two representatives for comparisons.
    bodies = [terms(c.text) for c in candidates]
    seen: set[str] = set()
    primary: list[int] = []
    secondary: list[int] = []
    for i in order:
        base, _lang = _edition_info(candidates[i].title)
        key = base or candidates[i].document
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
    original: str | None = None,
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
                ordinal=chunk.ordinal,
            )
        )
        valid.append(hit)
    return [
        valid[i]
        for i in rank(
            question, candidates, terms, bounds, prefer_arabic=prefer_arabic, original=original
        )[:limit]
    ]
