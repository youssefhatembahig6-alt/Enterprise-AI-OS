"""Stage 8: assemble and validate the decision brief.

``compose`` builds the ``Brief`` from the rules' draft and, when it passed its checks, the
model's judgment. Pydantic validates the whole brief; if that fails, ``fallback`` publishes
only the verified facts, the calculations and what is missing (status
``insufficient_evidence`` or ``conditional``), never a model conclusion.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from pydantic import ValidationError

from app.consultant.decide import Draft, SalesFact, Stmt
from app.consultant.evidence import Conflict, Item
from app.consultant.judge import Judgment
from app.consultant.schemas import Brief
from app.consultant.understand import Frame


@dataclass
class SqlEvidence:
    id: str
    evidence_uuid: str
    label: str
    retrieved_at: str
    authorization: str


def _cap(text: str) -> str:
    return text[:1].upper() + text[1:] if text else text


def citations(items: list[Item]) -> dict[str, dict[str, Any]]:
    """One document citation per document evidence item, in the documents' shape."""

    out: dict[str, dict[str, Any]] = {}
    for item in items:
        if item.document_id is None:
            continue
        cid = f"c{len(out) + 1}"
        out[cid] = {
            "citation_id": cid,
            "evidence_id": item.id,
            "document_id": item.document_id,
            "title": item.title,
            "version": item.version,
            "generation": item.generation,
            "point_id": item.point_id,
            "page": item.page,
            "heading_path": item.heading_path,
            "char_start": item.char_start,
            "char_end": item.char_end,
            "text_sha256": item.text_sha256,
            "quote": item.quote,
        }
    return out


def _stmts(items: list[Stmt]) -> list[dict[str, object]]:
    return [s.as_dict() for s in items]


def _evidence(
    items: list[Item],
    cited: dict[str, dict[str, Any]],
    sql: list[SqlEvidence],
    frame: Frame,
    now: str,
) -> list[dict[str, object]]:
    by_item = {c["evidence_id"]: cid for cid, c in cited.items()}
    out: list[dict[str, object]] = []
    for i in items:
        money = i.money[0][1] if i.money else None
        out.append(
            {
                "id": i.id,
                "source_type": i.source_type,
                "title": i.title,
                "citation_id": by_item.get(i.id),
                "quote": i.shown,
                "facts": i.facts,
                "effective_date": i.effective_date,
                "retrieved_at": i.retrieved_at,
                "currency": money,
                "unit": "money" if i.money else ("percent" if i.percents else None),
                "authorization": i.authorization,
                "completeness": "complete",
                "freshness": "current",
                "verification": "exact_quote",
                "status": i.status if i.status in ("approved", "proposed", "draft") else "unknown",
            }
        )
    for s in sql:
        out.append(
            {
                "id": s.id,
                "source_type": "sql_report",
                "title": "Verified sales report",
                "quote": s.label,
                "facts": {"query_evidence": s.evidence_uuid},
                "retrieved_at": s.retrieved_at,
                "authorization": s.authorization,
                "verification": "verified_query",
                "completeness": "complete",
                "freshness": "current",
            }
        )
    for a in frame.assumptions:
        out.append(
            {
                "id": a.id,
                "source_type": "user_assumption",
                "title": "Your figure",
                "quote": f"{a.label}: {a.value}"
                + (f" {a.currency}" if a.currency else "")
                + ("%" if a.unit == "percent" else ""),
                "retrieved_at": now,
                "currency": a.currency,
                "unit": a.unit,
                "authorization": "supplied by you",
                "verification": "user_supplied",
                "completeness": "unknown",
            }
        )
    return out


def compose(
    *,
    frame: Frame,
    items: list[Item],
    sales: list[SalesFact],
    sql: list[SqlEvidence],
    draft: Draft,
    judgment: Judgment | None,
    review: Judgment | None,
    conflicts: list[Conflict],
    coverage: dict[str, str],
    as_of: str,
    now: str,
    language: str,
) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    cited = citations(items)
    preferred = draft.preferred
    recommendation_text = draft.recommendation
    kind = "rule_judgment"
    if judgment is not None and judgment.recommendation:
        recommendation_text = judgment.recommendation
        kind = "model_judgment"
        preferred = judgment.preferred if draft.preferred is None else draft.preferred
    options = []
    for o in draft.options:
        trade = list(o.tradeoffs)
        if judgment is not None:
            trade += judgment.tradeoffs.get(o.name, [])
        options.append(
            {
                "name": _cap(o.name),
                "feasible": o.feasible,
                "reason": o.reason,
                "cost": o.cost.money() if o.cost else None,
                "cost_ref": o.cost.ref if o.cost else None,
                "tradeoffs": _stmts(trade),
                "preferred": preferred is not None and o.name == preferred,
            }
        )
    facts = list(draft.facts)
    if draft.policy is not None:
        facts.insert(0, draft.policy)
    risks = list(draft.risks) + (review.risks if review else [])
    counter = list(draft.counterarguments) + (review.counterarguments if review else [])
    reconsider = list(draft.reconsider_if) + (review.reconsider_if if review else [])
    steps = list(draft.next_steps) + (judgment.next_steps if judgment else [])
    status = draft.status
    brief = {
        "status": status,
        "objective": frame.objective,
        "decision_type": frame.decision_type,
        "as_of": as_of,
        "language": language,
        "recommendation": {
            "text": _cap(recommendation_text),
            "kind": kind,
            "basis": draft.basis,
            "preferred_option": _cap(preferred) if preferred else None,
        },
        "clarification": None,
        "facts": _stmts(facts),
        "options": options,
        "calculations": [c.as_dict() for c in draft.calculations],
        "financial_impact": [c.id for c in draft.calculations if c.unit == "money"],
        "risks": _stmts(risks[:8]),
        "counterarguments": _stmts(counter[:6]),
        "assumptions": [a.as_dict() for a in frame.assumptions],
        "missing": draft.missing,
        "next_steps": _stmts(steps[:6]),
        "reconsider_if": _stmts(reconsider[:6]),
        "conflicts": [
            {"kind": c.kind, "text": c.text, "evidence_ids": list(c.evidence_ids)}
            for c in conflicts
        ],
        "coverage": [{"source": k, "state": v} for k, v in coverage.items()],
        "evidence": _evidence(items, cited, sql, frame, now),
        "authored_by": "model" if kind == "model_judgment" else "rules",
    }
    return validate(brief), cited


def validate(brief: dict[str, Any]) -> dict[str, Any]:
    """The brief as published JSON, or ``ValidationError``."""

    return Brief.model_validate(brief).model_dump(mode="json")


def fallback(brief: dict[str, Any]) -> dict[str, Any]:
    """Only the supported facts, calculations and missing items: no judgment beyond the
    fixed statement that the brief could not be completed."""

    keep = {
        **brief,
        "status": "insufficient_evidence"
        if brief.get("status") != "conditional"
        else "conditional",
        "recommendation": {
            "text": "A full recommendation could not be prepared. The verified facts, "
            "calculations and missing information are shown below.",
            "kind": "rule_judgment",
            "basis": [],
            "preferred_option": None,
        },
        "options": [{**o, "preferred": False, "tradeoffs": []} for o in brief.get("options", [])],
        "counterarguments": [],
        "reconsider_if": [],
        "authored_by": "rules",
    }
    return validate(keep)


def clarify_brief(frame: Frame, question: str, as_of: str, language: str) -> dict[str, Any]:
    return validate(
        {
            "status": "clarify",
            "objective": frame.objective,
            "decision_type": frame.decision_type,
            "as_of": as_of,
            "language": language,
            "recommendation": None,
            "clarification": question,
            "facts": [],
            "options": [],
            "calculations": [],
            "financial_impact": [],
            "risks": [],
            "counterarguments": [],
            "assumptions": [a.as_dict() for a in frame.assumptions],
            "missing": [],
            "next_steps": [],
            "reconsider_if": [],
            "conflicts": [],
            "coverage": [],
            "evidence": [],
            "authored_by": "rules",
        }
    )


def translatable(brief: dict[str, Any]) -> list[tuple[tuple[Any, ...], str]]:
    """(path, English text) of every sentence the brief writes itself. Quotes of documents
    stay as written (they are the evidence), so verified facts are not translated."""

    out: list[tuple[tuple[Any, ...], str]] = []
    if brief.get("recommendation"):
        out.append((("recommendation", "text"), brief["recommendation"]["text"]))
    if brief.get("clarification"):
        out.append((("clarification",), brief["clarification"]))
    for key in ("risks", "counterarguments", "next_steps", "reconsider_if", "facts"):
        for n, s in enumerate(brief.get(key, [])):
            if s["kind"] != "verified_fact":
                out.append(((key, n, "text"), s["text"]))
    for n, text in enumerate(brief.get("missing", [])):
        out.append((("missing", n), text))
    for n, c in enumerate(brief.get("calculations", [])):
        out.append((("calculations", n, "label"), str(c["label"])))
    for n, o in enumerate(brief.get("options", [])):
        if o.get("reason"):
            out.append((("options", n, "reason"), o["reason"]))
    for n, c in enumerate(brief.get("conflicts", [])):
        out.append((("conflicts", n, "text"), c["text"]))
    return out


def with_arabic(
    brief: dict[str, Any], paths: list[tuple[Any, ...]], arabic: list[str]
) -> dict[str, Any]:
    """The Arabic sentences, keyed by their path, beside the English brief."""

    table = {"/".join(str(p) for p in path): text for path, text in zip(paths, arabic, strict=True)}
    return validate({**brief, "language": "ar", "arabic": table})


__all__ = [
    "SqlEvidence",
    "ValidationError",
    "citations",
    "clarify_brief",
    "compose",
    "fallback",
    "translatable",
    "validate",
    "with_arabic",
]
