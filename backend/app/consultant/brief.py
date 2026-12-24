"""Stage 8: assemble the decision brief and verify it against the typed decision.

``compose`` writes the brief from the rules' ``Draft``: the recommendation headline, the
option preferred, feasibility, amounts, policy outcome, missing information, conflicts and
scenarios all come from typed values (``render``), in English and, for an Arabic question,
in Arabic. The model's validated explanation is added only as labelled judgment (option
points, risks, counterarguments, next steps).

``check_brief`` then re-derives every decision-critical part from the decision and refuses
the brief if anything disagrees: the status and action, the headline (English and Arabic),
the option preferred and its evidence basis, each option's feasibility against its own
budget calculation, the amounts in the headline, and every model-written sentence (and its
translation). It runs after composing, after translating and again before publishing. A
brief that fails is recomposed without model text; if that fails too the run fails rather
than publish a contradiction.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from pydantic import ValidationError

from app.consultant import amounts, calc, guard, owners, render
from app.consultant import authority as auth
from app.consultant.decide import Draft, SalesFact, Stmt
from app.consultant.evidence import Conflict, Item
from app.consultant.findings import shown_amounts
from app.consultant.intent import FACT_OPERATIONS
from app.consultant.judge import Judgment
from app.consultant.schemas import Brief
from app.consultant.understand import MONEY, Assumption, Frame, parse_money
from app.consultant.words import ARABIC


class BriefInconsistent(ValueError):
    """The composed brief disagrees with the typed decision."""

    def __init__(self, problems: list[str]) -> None:
        super().__init__("; ".join(problems[:4]))
        self.problems = problems


@dataclass
class SqlEvidence:
    id: str
    evidence_uuid: str
    label: str
    retrieved_at: str
    authorization: str
    facts: dict[str, str] = field(default_factory=dict)  # its period, currency and filters
    partial: bool = False  # days or orders it asks for are not in the records


@dataclass
class Composed:
    brief: dict[str, Any]
    cited: dict[str, dict[str, Any]]
    templates: dict[str, str]  # path -> the rules' own Arabic (with «names»)
    model_paths: dict[str, str]  # path -> English model text (translatable)


def cap(text: str) -> str:
    return text[:1].upper() + text[1:] if text else text


def path(*parts: object) -> str:
    return "/".join(str(p) for p in parts)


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


def _evidence(
    items: list[Item],
    cited: dict[str, dict[str, Any]],
    sql: list[SqlEvidence],
    frame: Frame,
    now: str,
    external: list[Item] | None = None,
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
                "status": i.status if i.status in auth.AUTHORITIES else "unknown",
                "nature": i.nature if i.nature in ("target", "actual") else "unknown",
            }
        )
    for i in external or []:
        # Live connector evidence: typed facts and short permitted text, re-checked on
        # publication, replay and before its link opens.
        out.append(
            {
                "id": i.id,
                "source_type": i.source_type,
                "title": i.title,
                "quote": i.shown,
                "facts": i.facts,
                "effective_date": i.effective_date,
                "retrieved_at": i.retrieved_at,
                "currency": i.money[0][1] if i.money else None,
                "unit": "money" if i.money else None,
                "authorization": i.authorization,
                "completeness": "partial" if i.completeness == "partial" else "complete",
                "freshness": "current",
                "verification": i.verification,
                "nature": "actual" if i.source_type == "odoo" else "unknown",
            }
        )
    for s in sql:
        out.append(
            {
                "id": s.id,
                "source_type": "sql_report",
                "title": "Verified sales report",
                "quote": s.label,
                "facts": {"query_evidence": s.evidence_uuid, **s.facts},
                "retrieved_at": s.retrieved_at,
                "authorization": s.authorization,
                "verification": "verified_query",
                "completeness": "partial" if s.partial else "complete",
                "freshness": "current",
                "nature": "actual",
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


class _Lists:
    """Statement lists with their paths, so each sentence's Arabic is keyed exactly."""

    def __init__(self) -> None:
        self.templates: dict[str, str] = {}
        self.model: dict[str, str] = {}

    def put(self, key: tuple[object, ...], stmts: list[Stmt]) -> list[dict[str, object]]:
        out = []
        for n, s in enumerate(stmts):
            if s.kind == "model_judgment":
                self.model[path(*key, n, "text")] = s.text
            elif s.ar is not None:
                self.templates[path(*key, n, "text")] = s.ar
            out.append(s.as_dict())
        return out


def compose(
    *,
    frame: Frame,
    items: list[Item],
    sales: list[SalesFact],
    sql: list[SqlEvidence],
    draft: Draft,
    judgment: Judgment | None,
    conflicts: list[Conflict],
    coverage: dict[str, str],
    as_of: str,
    now: str,
    language: str,
    external: list[Item] | None = None,
    odoo_scope: str | None = None,
) -> Composed:
    del sales  # the sales facts are already the draft's verified facts
    cited = citations(items)
    d = draft.decision
    lists = _Lists()
    lists.templates[path("recommendation", "text")] = render.headline(d, "ar")
    options = []
    for n, o in enumerate(draft.options):
        trade = list(o.tradeoffs) + (judgment.points.get(o.name, []) if judgment else [])
        if o.reason_calc is not None:
            c = next(c for c in draft.calculations if c.id == o.reason_calc)
            lists.templates[path("options", n, "reason")] = render.calc_ar(c)
        options.append(
            {
                "name": cap(o.name),
                "feasible": o.feasible,
                "feasibility": o.feasibility,
                "reason": o.reason,
                "reason_calc": o.reason_calc,
                "cost": o.cost.money() if o.cost else None,
                "cost_ref": o.cost.ref if o.cost else None,
                "tradeoffs": lists.put(("options", n, "tradeoffs"), trade),
                "preferred": o.name == d.preferred,
            }
        )
    for n, c in enumerate(draft.calculations):
        lists.templates[path("calculations", n, "label")] = render.calc_ar(c)
    for n, text in enumerate(draft.missing_ar):
        lists.templates[path("missing", n)] = text
    every_conflict = list(dict.fromkeys([*conflicts, *draft.conflicts]))
    for n, conflict in enumerate(every_conflict):
        if conflict.ar:
            lists.templates[path("conflicts", n, "text")] = conflict.ar
    facts = ([draft.policy] if draft.policy else []) + list(draft.facts)
    extra = judgment or Judgment()
    constraints = []
    if draft.budget is not None:
        constraints.append(
            {
                "role": d.budget_kind,
                "label": draft.budget.label,
                "shown": draft.budget.money(),
                "ref": draft.budget.ref,
            }
        )
    if draft.hypothetical is not None:
        constraints.append(
            {
                "role": "hypothetical",
                "label": draft.hypothetical.label,
                "shown": draft.hypothetical.money(),
                "ref": draft.hypothetical.ref,
            }
        )
    brief: dict[str, Any] = {
        "status": d.status,
        "objective": frame.objective,
        "decision_type": frame.decision_type,
        "operation": frame.operation,
        "also": list(frame.also),
        "as_of": as_of,
        "language": language,
        "recommendation": {
            "text": cap(draft.recommendation),
            "kind": "rule_judgment",
            "action": d.action,
            "basis": list(d.basis),
            "preferred_option": cap(d.preferred) if d.preferred else None,
        },
        "clarification": None,
        "facts": lists.put(("facts",), facts),
        "options": options,
        "calculations": [c.as_dict() for c in draft.calculations],
        "financial_impact": [
            c.id for c in draft.calculations if c.unit == "money" and "scenario" not in c.notes
        ],
        "constraints": constraints,
        "scenarios": lists.put(("scenarios",), draft.scenarios),
        "risks": lists.put(("risks",), (list(draft.risks) + extra.risks)[:8]),
        "counterarguments": lists.put(
            ("counterarguments",), (list(draft.counterarguments) + extra.counterarguments)[:6]
        ),
        "assumptions": [a.as_dict() for a in frame.assumptions],
        "missing": draft.missing,
        "next_steps": lists.put(("next_steps",), (list(draft.next_steps) + extra.next_steps)[:6]),
        "reconsider_if": lists.put(("reconsider_if",), list(draft.reconsider_if)[:6]),
        "conflicts": [
            {"kind": c.kind, "text": c.text, "evidence_ids": list(c.evidence_ids)}
            for c in every_conflict
        ],
        "coverage": [
            {"source": k, "state": v, "odoo_scope": odoo_scope if k == "odoo" else None}
            for k, v in coverage.items()
        ],
        "evidence": _evidence(items, cited, sql, frame, now, external),
        "authored_by": "model" if lists.model else "rules",
    }
    if language == "ar":
        brief["arabic"] = arabic_table(lists.templates, {}, {})
    brief = validate(brief)
    check_brief(brief, draft, lists.templates)
    return Composed(brief, cited, lists.templates, lists.model)


def arabic_table(
    templates: dict[str, str], names: dict[str, str], model_ar: dict[str, str]
) -> dict[str, str]:
    """The Arabic of the brief by path: the rules' own sentences with the checked names
    swapped in, plus the checked translations of model sentences and of names."""

    table = {p: render.with_names(t, names) for p, t in templates.items()}
    table.update(model_ar)
    return table


def validate(brief: dict[str, Any]) -> dict[str, Any]:
    """The brief as published JSON, or ``ValidationError``."""

    return Brief.model_validate(brief).model_dump(mode="json")


def _money_in(text: str) -> list[str]:
    return [" ".join(m.group(0).split()) for m in MONEY.finditer(text)]


def _in_row(figure: calc.Input, row: str) -> bool:
    """Whether the row of a document that a figure cites holds its amount. The currency of a
    cost table is in its heading, so a row that names one must name the same."""

    held = {calc.dec(n.replace(",", "")) for n in re.findall(r"\d[\d,]*(?:\.\d+)?", row)}
    named = {currency for _, currency in map(parse_money, MONEY.finditer(row)) if currency}
    return figure.value in held and (not named or figure.currency in named)


def check_brief(  # noqa: PLR0915 - one pass over every decision-critical part
    brief: dict[str, Any],
    draft: Draft,
    templates: dict[str, str] | None = None,
    names: dict[str, str] | None = None,
) -> None:
    """Raise ``BriefInconsistent`` unless the brief says exactly what the decision says."""

    d = draft.decision
    problems: list[str] = []
    rec = brief.get("recommendation") or {}
    if brief.get("status") != d.status:
        problems.append("status differs from the decision")
    if brief.get("operation") != d.operation:
        problems.append("operation differs from the decision")
    if d.operation in FACT_OPERATIONS and (brief.get("options") or d.preferred):
        problems.append("a factual answer weighs no options")
    if rec.get("action") != d.action:
        problems.append("action differs from the decision")
    if rec.get("text") != cap(render.headline(d, "en")):
        problems.append("recommendation text is not the decision's")
    if rec.get("kind") != "rule_judgment":
        problems.append("the recommendation must be the rules' statement")
    if rec.get("basis") != list(d.basis):
        problems.append("recommendation basis differs from the decision")
    want = cap(d.preferred) if d.preferred else None
    if rec.get("preferred_option") != want:
        problems.append("preferred option differs from the decision")
    if d.status in ("insufficient_evidence", "clarify") and (want or d.action != "gather"):
        problems.append("insufficient evidence cannot prefer an option")
    calcs = {c.id: c for c in draft.calculations}
    known = {e["id"] for e in brief.get("evidence", [])} | set(calcs)
    flagged = [o for o in brief.get("options", []) if o.get("preferred")]
    if [o["name"] for o in flagged] != ([want] if want else []):
        problems.append("the options flagged as preferred differ from the decision")
    by_name = {o.name: o for o in draft.options}
    for o in brief.get("options", []):
        src = by_name.get(o["name"]) or next(
            (x for x in draft.options if cap(x.name) == o["name"]), None
        )
        if src is None:
            problems.append(f"unknown option {o['name']}")
            continue
        if o.get("feasibility") != src.feasibility or o.get("feasible") != src.feasible:
            problems.append(f"feasibility of {o['name']} differs from its calculation")
        c = calcs.get(src.reason_calc or "")
        if o.get("cost") != (src.cost.money() if src.cost else None):
            problems.append(f"the cost shown for {o['name']} is not its own")
        if o.get("reason") != src.reason or (c is not None and o.get("reason") != c.label):
            problems.append(f"the budget result shown for {o['name']} is not its own")
        if src.feasibility == "unknown" and c is not None:
            problems.append(f"{o['name']} has a budget result but unknown feasibility")
        if src.feasibility != "unknown":
            if c is None or "scenario" in c.notes:
                problems.append(f"{o['name']} has no budget calculation")
            elif src.feasibility == "feasible" and not (
                c.kind == "remaining_budget" and c.result >= 0
            ):
                problems.append(f"{o['name']} is marked feasible against its calculation")
            elif src.feasibility == "infeasible" and not (
                c.kind == "budget_variance" and c.result > 0
            ):
                problems.append(f"{o['name']} is marked infeasible against its calculation")
            elif (
                src.cost is None
                or draft.budget is None
                or (c.refs != tuple(r for r in (src.cost.ref, draft.budget.ref) if r))
            ):
                problems.append(f"{o['name']}'s budget calculation uses other inputs")
        if o.get("preferred") and src.feasibility != "feasible":
            problems.append(f"{o['name']} is preferred but not feasible")
    if d.leads and any(b not in known for b in d.basis):
        problems.append("the answer cites something that is not in the brief")
    if want:
        if len(d.basis) != 3 or any(b not in known for b in d.basis):
            problems.append("the preference has no complete evidence basis")
        else:
            cost_ref, budget_ref, calc_id = d.basis
            c = calcs[calc_id]
            pref = by_name.get(d.preferred or "")
            if (
                pref is None
                or pref.cost is None
                or pref.cost.ref != cost_ref
                or draft.budget is None
                or draft.budget.ref != budget_ref
                or c.kind != "remaining_budget"
                or "scenario" in c.notes
            ):
                problems.append("the preference's basis does not show it fits the budget")
    # Figures that contradict each other may be named, exactly as they were given or cited,
    # and never used to show that a cost fits or is saved.
    given = {(a["id"], a["label"], a["value"], a["currency"]) for a in brief.get("assumptions", [])}
    cited = {e["id"]: e for e in brief.get("evidence", [])}
    for figure in draft.disputed:
        own = (figure.ref, figure.label, str(figure.value), figure.currency)
        source = cited.get(figure.ref or "")
        # The employee's figures are listed as evidence too: being there shows nothing by itself.
        yours = source is None or source["source_type"] == "user_assumption"
        if (yours and own not in given) or (source and not _in_row(figure, source["quote"])):
            problems.append(f"{figure.money()} is not a figure that was given")
        if any(
            c.kind in ("remaining_budget", "savings") and figure in c.inputs
            for c in draft.calculations
        ):
            problems.append(f"the disputed figure {figure.money()} is used in a calculation")
    allowed_money = shown_amounts(draft) | {i.money() for i in draft.disputed}
    for shown in _money_in(rec.get("text", "")):
        if shown not in allowed_money:
            problems.append(f"amount {shown} in the recommendation is not a calculation's")
    names_en = [o.name for o in draft.options]
    for key in ("risks", "counterarguments", "next_steps", "reconsider_if", "facts", "scenarios"):
        for s in brief.get(key, []):
            if s["kind"] == "model_judgment":
                problems += guard.model_text_problems(s["text"], option=None, options=names_en)
    for o in brief.get("options", []):
        for s in o.get("tradeoffs", []):
            if s["kind"] == "model_judgment":
                problems += guard.model_text_problems(s["text"], option=o["name"], options=names_en)
    arabic = brief.get("arabic")
    if arabic is not None:
        names = names or {}
        expected = render.with_names(render.headline(d, "ar"), names)
        if arabic.get(path("recommendation", "text")) != expected:
            problems.append("the Arabic recommendation is not the decision's")
        for p, t in (templates or {}).items():
            if arabic.get(p) != render.with_names(t, names):
                problems.append(f"Arabic {p} differs from the rules' sentence")
        for english, ar in names.items():
            if guard.figures(ar) or guard.concepts(ar) - guard.concepts(english):
                problems.append("a translated name adds a figure or a conclusion")
        for p, ar in arabic.items():
            if (templates and p in templates) or p == path("recommendation", "text"):
                continue
            source = _at(brief, p)
            if source is None:
                problems.append(f"Arabic {p} has no English sentence")
                continue
            problems += guard.translation_problems(source, str(ar))
            if p.endswith("/text") and _kind_at(brief, p) == "model_judgment":
                problems += [
                    x
                    for x in guard.model_text_problems(str(ar), option=None, options=[])
                    if not x.startswith("a point about")
                ]
    if problems:
        raise BriefInconsistent(list(dict.fromkeys(problems)))


def _walk(brief: dict[str, Any], p: str) -> Any:
    node: Any = brief
    for part in p.split("/"):
        if isinstance(node, list):
            if not part.isdigit() or int(part) >= len(node):
                return None
            node = node[int(part)]
        elif isinstance(node, dict):
            node = node.get(part)
        else:
            return None
    return node


def _at(brief: dict[str, Any], p: str) -> str | None:
    value = _walk(brief, p)
    return value if isinstance(value, str) else None


def _kind_at(brief: dict[str, Any], p: str) -> str | None:
    parent = _walk(brief, p.rsplit("/", 1)[0])
    return parent.get("kind") if isinstance(parent, dict) else None


def clarify_brief(frame: Frame, question: str, as_of: str, language: str) -> dict[str, Any]:
    return validate(
        {
            "status": "clarify",
            "objective": frame.objective,
            "decision_type": frame.decision_type,
            "operation": frame.operation,
            "also": list(frame.also),
            "as_of": as_of,
            "language": language,
            "recommendation": None,
            "clarification": question,
            "facts": [],
            "options": [],
            "calculations": [],
            "financial_impact": [],
            "constraints": [],
            "scenarios": [],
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


def own_names(frame: Frame, typed: str) -> dict[str, str]:
    """The names of the costs as the employee wrote them in Arabic, by the English reading of
    each one. The amount says which is which: only a name written right before its amount, and
    an amount that was given once, are matched. The others are translated."""

    def once(rows: Sequence[Assumption | amounts.Amount]) -> dict[tuple[Any, ...], str]:
        seen = Counter((r.value, r.currency) for r in rows)
        return {(r.value, r.currency): r.label for r in rows if seen[r.value, r.currency] == 1}

    if not ARABIC.search(typed):
        return {}
    written = once(amounts.read(" ".join(amounts.by_line(typed).split())))
    found: dict[str, set[str]] = {}
    for key, label in once(frame.money_assumptions()).items():
        name = written.get(key, "")
        beside = re.search(rf"{re.escape(name)}\s*[:=(\-\u2013\u2014]", typed) if name else None
        if beside and ARABIC.search(name) and not ARABIC.search(label):
            found.setdefault(label, set()).add(name)
    return {label: names.pop() for label, names in found.items() if len(names) == 1}


def in_own_words(draft: Draft, frame: Frame, names: dict[str, str]) -> dict[str, str]:
    """The employee's own words for the costs, and for the options they are for, where the Arabic
    ``names`` have none or name something else than the employee wrote beside the amount."""

    written = {a.id: a for a in frame.money_assumptions() if a.own}
    labels = Counter(a.label for a in written.values())
    of_option = {o.name: o.cost.ref for o in draft.options if o.cost and o.cost.ref in written}
    listed_ar = owners.listed(frame.typed, len(draft.options))
    fixed = {}
    for english, ref in (*((a.label, a.id) for a in written.values()), *of_option.items()):
        own = written[ref].own
        others = [a.own for a in written.values() if a.id != ref]
        if not ARABIC.search(english) and not (
            english in names and owners.same_name(names[english], own, others)
        ):
            seat = owners.place(own, listed_ar) if english in of_option and listed_ar else None
            if english in of_option or labels[english] == 1:
                fixed[english] = own if seat is None else listed_ar[seat]
    return fixed


def translatable_names(draft: Draft, frame: Frame, templates: dict[str, str]) -> list[str]:
    """The employee's names that appear in the Arabic sentences, to translate (only). A name
    they wrote in Arabic stays as it is."""

    seen: dict[str, None] = {}
    for o in draft.options:
        seen.setdefault(o.name, None)
    for a in frame.assumptions:
        seen.setdefault(a.label, None)
    for t in templates.values():
        for n in render.names_in(t):
            seen.setdefault(n, None)
    fixed = {en for en, _ in render.BUDGET_LABELS.values()}
    return [n for n in seen if n not in fixed and not ARABIC.search(n)]


__all__ = [
    "BriefInconsistent",
    "Composed",
    "SqlEvidence",
    "ValidationError",
    "arabic_table",
    "cap",
    "check_brief",
    "citations",
    "clarify_brief",
    "compose",
    "in_own_words",
    "own_names",
    "path",
    "translatable_names",
    "validate",
]
