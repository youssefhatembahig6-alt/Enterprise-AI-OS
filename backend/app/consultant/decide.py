"""Stages 5-7 by fixed rules: calculate, evaluate alternatives, decide.

``decide`` turns the frame, the normalised evidence and any verified sales facts into a
``Draft`` whose ``decision`` is authoritative: the status, the action (select one option,
compare several, re-plan, confirm the budget, seek approval, investigate or gather
information), the option preferred and the evidence basis of that preference. The model
never sets any of these; it may only explain them (``judge``), and every sentence that
carries the decision is rendered from these typed values (``render``).

Feasibility has three states. An option is ``feasible`` or ``infeasible`` only when its
cost and the binding budget are both known in one currency; otherwise it is ``unknown``,
and an unknown option is never preferred.

The binding budget is the official one found in the documents. When documents disagree,
an approved figure beats a proposed one and a later effective date beats an earlier one;
if that does not settle it, no budget binds and the conflict is shown. A budget the
employee states is used only when no official budget is found (and is then labelled as
their figure); next to an official budget it, like a percentage change of the budget, is a
scenario: calculated and shown, never used for the decision.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Literal

from app.consultant import authority as auth
from app.consultant import calc, render
from app.consultant.evidence import Conflict, Item, effective_day
from app.consultant.understand import Assumption, Frame

Feasibility = Literal["feasible", "infeasible", "unknown"]
Action = Literal[
    "select",
    "compare",
    "replan",
    "unbudgeted",
    "seek_approval",
    "not_permitted",
    "investigate",
    "gather",
    "facts_only",
]
_STOP = frozenset(
    "the a an of to with and or our we project option plan cost costs".split()  # noqa: SIM905
)
_DEFER = re.compile(r"\b(postpone|delay|defer|wait|pause|keep|status quo|do nothing|hold)\w*", re.I)
_RISK = re.compile(
    r"\b(risks?|delays?|uncertain\w*|depend\w*|registration|shortfall|churn)\b", re.I
)
_NEEDS_KEYS = (
    "expected revenue",
    "total costs",
    "market demand",
    "available budget",
    "current performance measures",
    "known risks or issues",
)


@dataclass
class Stmt:
    text: str
    kind: str
    evidence_ids: list[str] = field(default_factory=list)
    calculation_ids: list[str] = field(default_factory=list)
    ar: str | None = None  # the rule's own Arabic, with «names»; None for model text
    aspect: str | None = None  # advantage / disadvantage / uncertainty (model points)

    def as_dict(self) -> dict[str, object]:
        out: dict[str, object] = {
            "text": self.text,
            "kind": self.kind,
            "evidence_ids": self.evidence_ids,
            "calculation_ids": self.calculation_ids,
        }
        if self.aspect is not None:
            out["aspect"] = self.aspect
        return out


def _stmt(pair: tuple[str, str], kind: str, refs: list[str] | None = None,
          calcs: list[str] | None = None) -> Stmt:  # fmt: skip
    return Stmt(pair[0], kind, list(refs or []), list(calcs or []), ar=pair[1])


@dataclass
class OptionDraft:
    name: str
    cost: calc.Input | None = None
    feasibility: Feasibility = "unknown"
    reason: str | None = None
    reason_calc: str | None = None  # the variance calculation behind the feasibility
    preferred: bool = False
    defer: bool = False
    tradeoffs: list[Stmt] = field(default_factory=list)

    @property
    def feasible(self) -> bool | None:
        return {"feasible": True, "infeasible": False}.get(self.feasibility)


@dataclass
class SalesFact:
    """One verified sentence of the existing sales analysis, with its SQL evidence."""

    text: str
    evidence_id: str
    values: dict[str, tuple[Decimal, str | None]]  # period label -> (net sales, currency)


@dataclass(frozen=True)
class Decision:
    """The authoritative decision. Everything decision-critical in the brief is rendered
    from this, in English and Arabic."""

    status: str
    action: Action
    preferred: str | None = None
    basis: tuple[str, ...] = ()
    budget_kind: str | None = None  # official / assumption, or None when nothing binds
    budget_conflict: bool = False
    fits: tuple[tuple[str, str], ...] = ()  # (option, headroom shown)
    over: tuple[tuple[str, str], ...] = ()  # (option, excess shown)
    unknown: tuple[str, ...] = ()  # options whose feasibility is unknown
    pause: str | None = None  # a deferral option, never preferred without its cost
    policy_who: str | None = None
    operation: str | None = None  # what was asked, by the rules (``intent.Operation``)
    # The answer to a factual question, as (English, Arabic) sentences the rules wrote from
    # calculations and coverage; empty for a decision (``render.headline``).
    leads: tuple[tuple[str, str], ...] = ()


@dataclass
class Draft:
    decision: Decision
    options: list[OptionDraft]
    calculations: list[calc.Calculation]
    facts: list[Stmt]
    risks: list[Stmt]
    counterarguments: list[Stmt]
    missing: list[str]
    missing_ar: list[str]
    next_steps: list[Stmt]
    reconsider_if: list[Stmt]
    budget: calc.Input | None = None
    hypothetical: calc.Input | None = None
    scenarios: list[Stmt] = field(default_factory=list)
    policy: Stmt | None = None
    conflicts: list[Conflict] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    verified: tuple[str, ...] = ()  # amounts of the verified query a lead may state

    @property
    def status(self) -> str:
        return self.decision.status

    @property
    def preferred(self) -> str | None:
        return self.decision.preferred

    @property
    def basis(self) -> list[str]:
        return list(self.decision.basis)

    @property
    def recommendation(self) -> str:
        return render.headline(self.decision, "en")

    def numbers(self) -> set[Decimal]:
        """Every figure the brief states: calculation inputs and results."""

        out: set[Decimal] = set()
        for c in self.calculations:
            out.add(c.result)
            out.update(i.value for i in c.inputs)
        return out


def _words(text: str) -> set[str]:
    return {w.lower()[:5] for w in re.findall(r"[A-Za-z]{3,}", text)} - {s[:5] for s in _STOP}


def _input(a: Assumption, label: str | None = None) -> calc.Input:
    unit = a.unit if a.unit in ("money", "percent", "months", "count") else "money"
    return calc.Input(label or a.label, a.value, unit, a.currency, a.id)  # type: ignore[arg-type]


# -- the binding budget ------------------------------------------------------------------------


@dataclass
class BudgetChoice:
    binding: calc.Input | None = None
    kind: str | None = None  # official / assumption
    hypothetical: calc.Input | None = None
    hypothetical_source: str = "yours"  # yours / proposed
    conflict: bool = False
    conflicts: list[Conflict] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


def _figures(items: list[Item]) -> list[auth.Figure]:
    out: list[auth.Figure] = []
    for item in items:
        if not item.is_budget or item.nature == "target":
            continue
        out += auth.figures(
            item.shown,
            evidence_id=item.id,
            document=str(item.document_id or item.id),
            title=item.title,
            line=item.line,
            doc=item.context,
        )
    return out


def _resolve(
    found: list[auth.Figure], subject: frozenset[str]
) -> tuple[list[auth.Figure], str | None]:
    """Narrow binding figures that disagree to one amount, only by a rule the evidence
    supports: an explicitly revised figure; a figure about the decision's subject when the
    others are about something else (another department, project or period); the latest
    dated approval. Retrieval order never decides. Returns the remaining figures and the
    reason used (None when nothing applied)."""

    def values(fs: list[auth.Figure]) -> set[tuple[Decimal, str]]:
        return {f.key for f in fs}

    revised = [f for f in found if f.role == "revised"]
    if revised and len(values(revised)) == 1:
        return revised, "revised"
    about = [f for f in found if f.scope & subject]
    elsewhere = [f for f in found if f.scope and not f.scope & subject]
    if (
        about
        and elsewhere
        and len(about) + len(elsewhere) == len(found)
        and len(values(about)) == 1
    ):
        return about, "scope"
    dated = [(f.dates.effective or f.dates.approved, f) for f in found]
    if all(d for d, _ in dated):
        latest = max(d for d, _ in dated if d)
        newest = [f for d, f in dated if d == latest]
        if len(values(newest)) == 1:
            return newest, "most recent"
    return found, None


def _by_authority(
    found: list[auth.Figure], today: date, out: BudgetChoice
) -> tuple[list[auth.Figure], list[auth.Figure]]:
    """Binding figures, and those that may only be scenarios; every figure that does not
    bind is recorded with the reason."""

    binding: list[auth.Figure] = []
    scenario: list[auth.Figure] = []
    for f in found:
        if f.role in ("historical", "component"):
            continue
        ok, why = auth.in_force(f.authority, f.dates, today)
        if ok:
            binding.append(f)
            continue
        state = why or f.authority
        if state in auth.SCENARIO_ONLY or state == "future_approval":
            scenario.append(f)
        when = f.dates.approved if state == "future_approval" else f.dates.expires
        en, ar = render.not_binding(state, f.title, when.isoformat() if when else "")
        out.conflicts.append(Conflict("status", en, (f.evidence_id,), ar))
    return binding, scenario


_WHY = {
    "revised": ("revised", "المعدّل"),
    "scope": ("one for this decision", "الخاص بهذا القرار"),
    "most recent": ("most recent", "الأحدث"),
}


def choose_budget(frame: Frame, items: list[Item], today: date | None = None) -> BudgetChoice:
    """The company budget the options are checked against, from approved evidence only.

    Each amount on each budget line is a candidate (``authority.figures``). Only an
    approved figure, approved no later than ``today`` and not expired, can bind; historical
    and component amounts never do. Proposals, drafts, pending and future-dated approvals
    can only be scenarios; rejected, cancelled, revoked, superseded and expired figures give
    no authority at all. Binding figures that disagree are resolved only by ``_resolve``;
    otherwise the conflict is unresolved and blocks any preference. An employee's figure
    never replaces an official budget."""

    today = today or datetime.now(UTC).date()
    out = BudgetChoice()
    mine = [a for a in frame.money_assumptions() if "budget" in a.label.lower()]
    asked = {a.currency for a in frame.money_assumptions() if a.currency}
    subject = auth.scope_words(" ".join([*frame.topics, *frame.alternatives]))
    found = _figures(items)
    if asked and any(f.currency not in asked for f in found):
        out.notes.append("budget_currency_differs")
        found = [f for f in found if f.currency in asked]
    binding, scenario = _by_authority(found, today, out)
    if len({f.currency for f in binding}) > 1:
        en, ar = render.conflict(
            "currency", codes=", ".join(sorted({f.currency or "?" for f in binding}))
        )
        out.conflicts.append(Conflict("currency", en, tuple(f.evidence_id for f in binding), ar))
        out.conflict = True
        binding = []
    chosen: auth.Figure | None = None
    if binding:
        values = {f.key for f in binding}
        if len(values) == 1:
            chosen = binding[0]
        else:
            narrowed, why = _resolve(binding, subject)
            ids = tuple(dict.fromkeys(f.evidence_id for f in binding))
            if why is not None and len({f.key for f in narrowed}) == 1:
                chosen = narrowed[0]
                en, ar = render.conflict(
                    "value_resolved",
                    currency=chosen.currency,
                    why=_WHY[why][0],
                    why_ar=_WHY[why][1],
                    chosen=calc.show(chosen.value, "money", chosen.currency),
                )
                out.conflicts.append(Conflict("value", en, ids, ar))
            else:
                en, ar = render.conflict("value_unresolved", currency=sorted(values)[0][1] or "?")
                out.conflicts.append(Conflict("value", en, ids, ar))
                out.conflict = True
    if chosen is not None:
        out.binding = calc.Input(
            render.BUDGET_LABELS["official"][0],
            chosen.value,
            "money",
            chosen.currency,
            chosen.evidence_id,
        )
        out.kind = "official"
    elif mine and not out.conflict:
        out.binding = _input(mine[0], render.BUDGET_LABELS["assumption"][0])
        out.kind = "assumption"
    if mine and out.kind != "assumption":
        out.hypothetical = _input(mine[0], render.BUDGET_LABELS["hypothetical"][0])
    elif not mine and len({f.key for f in scenario}) == 1:
        # A proposal (or an approval dated after today) is analysed as a scenario only.
        f = scenario[0]
        out.hypothetical = calc.Input(
            render.BUDGET_LABELS["proposed"][0], f.value, "money", f.currency, f.evidence_id
        )
        out.hypothetical_source = "proposed"
    return out


# -- policies -------------------------------------------------------------------------------


def _policy_in_force(rows: list[Item], today: date) -> tuple[bool, str, str]:
    """Whether a policy document applies on ``today``: not proposed, pending, draft,
    rejected, cancelled, revoked or superseded, not approved or effective after today, and
    not expired. A policy with no status line is a published policy and applies."""

    first = rows[0]
    state = first.status
    dates = first.context.dates
    if state in auth.NOT_BINDING or state in auth.SCENARIO_ONLY:
        return False, state, ""
    if dates.approved is not None and dates.approved > today:
        return False, "future_approval", dates.approved.isoformat()
    effective = effective_day(first.effective_date) or dates.effective
    if effective is not None and effective > today:
        return False, "future_approval", effective.isoformat()
    if dates.expires is not None and dates.expires < today:
        return False, "expired", dates.expires.isoformat()
    return True, "", ""


def _current_tiers(items: list[Item], today: date) -> tuple[list[Item], list[Conflict]]:
    """The tier rows of the policy version in force: only versions that apply today
    (``_policy_in_force``), then one document, the latest effective date. Versions that
    still disagree and cannot be ordered are a conflict, and no tier is applied."""

    by_doc: dict[str, list[Item]] = {}
    for item in items:
        if item.tier or item.extension:
            by_doc.setdefault(str(item.document_id or item.id), []).append(item)
    notes: list[Conflict] = []
    for doc, rows in list(by_doc.items()):
        ok, state, when = _policy_in_force(rows, today)
        if not ok:
            en, ar = render.not_binding(state, rows[0].title, when, what="policy")
            notes.append(Conflict("status", en, tuple(i.id for i in rows), ar))
            del by_doc[doc]
    if len(by_doc) <= 1:
        return [i for rows in by_doc.values() for i in rows], notes
    dated = {doc: effective_day(rows[0].effective_date) for doc, rows in by_doc.items()}
    tiers = {doc: {i.tier for i in rows if i.tier} for doc, rows in by_doc.items()}
    if len({frozenset(t) for t in tiers.values()}) == 1:
        doc = next(iter(by_doc))
        return by_doc[doc], notes
    ids = tuple(i.id for rows in by_doc.values() for i in rows)
    if all(dated.values()):
        latest = max(d for d in dated.values() if d)
        docs = [doc for doc, d in dated.items() if d == latest]
        if len(docs) == 1:
            en, ar = render.conflict("policy_version", date=latest.isoformat())
            return by_doc[docs[0]], [*notes, Conflict("period", en, ids, ar)]
    en, ar = render.conflict("policy_unresolved")
    return [], [*notes, Conflict("period", en, ids, ar)]


def _tier_for(items: list[Item], percent: Decimal, multi_year: bool) -> tuple[Item, str] | None:
    tiers = [i for i in items if i.tier]
    ext = next((i for i in items if i.extension), None)
    for item in tiers:
        assert item.tier is not None  # noqa: S101 - filtered above
        low, high, who = item.tier
        if multi_year and ext and ext.extension and high is not None:
            points, cap = ext.extension
            low = min(low + points, cap) if low is not None else None
            high = min(high + points, cap)
        above = low is None or percent > low
        within = high is None or percent <= high
        if above and within:
            return item, who
    return None


# -- options --------------------------------------------------------------------------------

# "Cost per account executive per year": a rate, never an option of its own.
_RATE = re.compile(
    r"\b(?:per|each|apiece|annual|monthly|yearly|hourly|salary|wage|rate|unit (?:cost|price))\b",
    re.I,
)


def _cost_inputs(frame: Frame, names: list[str]) -> tuple[dict[str, calc.Input], list[str]]:
    """Attach each costed assumption to the alternative it names. A word shared by several
    assumption labels ("expansion") counts less than one only this label has ("phased"),
    and each alternative takes at most one cost. A label with no word in common is read by
    its plain meaning ("Full plan" -> "proceed as planned"). A figure that names no
    alternative is an option of its own only when the question gave none. A rate is neither
    an option nor the whole cost of one."""

    priced = [
        a
        for a in frame.money_assumptions()
        if "budget" not in a.label.lower()
        and a.label not in ("proposed investment", "amount")
        and not _RATE.search(a.label)
    ]
    seen: dict[str, int] = {}
    for a in priced:
        for w in _words(a.label):
            seen[w] = seen.get(w, 0) + 1
    pairs = []
    for a in priced:
        for name in names:
            common = _words(a.label) & _words(name)
            score = sum(1 / seen[w] for w in common)
            if score:
                pairs.append((score, a.id, name))
    pairs.sort(key=lambda p: -p[0])
    taken: dict[str, str] = {}
    used: set[str] = set()
    for _score, aid, name in pairs:
        if aid in taken or name in used:
            continue
        taken[aid] = name
        used.add(name)
    for a in priced:
        if a.id in taken or _NEGATED_OPTION.search(a.label):
            continue
        meaning = _concepts(a.label)
        same = [
            n
            for n in names
            if n not in used and not _NEGATED_OPTION.search(n) and meaning & _concepts(n)
        ]
        if len(same) == 1:
            taken[a.id] = same[0]
            used.add(same[0])
    costs: dict[str, calc.Input] = {}
    extra: list[str] = []
    for a in priced:
        target = taken.get(a.id)
        if target is None:
            if names:
                continue  # stays the employee's figure; it is not an alternative
            target = a.label
            extra.append(a.label)
        costs[target] = _input(a)
    return costs, extra


# Plain words that name the same kind of option in a question and in a cost table.
_CONCEPTS = {
    "full": ("full", "current", "planned", "plan as", "as planned", "original", "proceed",
             "continue", "go ahead",
             "as is", "كامل", "زي ما هي", "كما هي"),
    "phased": ("phase", "phased", "staged", "stage", "gradual", "مراحل", "مرحلي"),
    "delay": ("delay", "defer", "postpone", "pause", "wait", "نأجل", "نأجّل", "تأجيل"),
}  # fmt: skip


_NEGATED_OPTION = re.compile(
    r"\b(?:without|not|no|never|avoid\w*|instead of|rather than|non|بدون|دون|لا|غير)\b", re.I
)


def _concepts(text: str) -> set[str]:
    lowered = text.lower()
    return {k for k, words in _CONCEPTS.items() if any(w in lowered for w in words)}


def _estimate_costs(
    names: list[str], estimates: list[calc.Input]
) -> tuple[dict[str, calc.Input], list[str]]:
    """Attach each cost estimate read from a document (``Current plan`` -> ``Proceed as
    planned``) to at most one option, by its plain meaning first and then by shared words.
    An estimate that matches nothing becomes its own option; an estimate that matches
    several options equally is not used (ambiguous)."""

    out: dict[str, calc.Input] = {}
    extra: list[str] = []
    for est in estimates:
        concepts = _concepts(est.label)
        if _NEGATED_OPTION.search(est.label):
            continue
        free = [n for n in names if n not in out and not _NEGATED_OPTION.search(n)]
        scored = [
            (len(concepts & _concepts(n)) - len(_concepts(n) - concepts) / 2, n)
            for n in free
            if concepts & _concepts(n)
        ]
        if scored:
            best = max(score for score, _ in scored)
            hits = [n for score, n in scored if score == best]
        else:
            hits = [n for n in free if _words(est.label) & _words(n)]
        if len(hits) == 1:
            out[hits[0]] = est
        elif (
            not hits
            and est.label not in names
            and not any(_NEGATED_OPTION.search(n) and concepts & _concepts(n) for n in names)
        ):
            extra.append(est.label)
            out[est.label] = est
    return out, extra


class _Missing:
    def __init__(self) -> None:
        self.en: list[str] = []
        self.ar: list[str] = []

    def add(self, key: str, **p: str) -> None:
        en, ar = render.missing(key, **p)
        if en not in self.en:
            self.en.append(en)
            self.ar.append(ar)

    def __contains__(self, en: str) -> bool:
        return en in self.en


def _findings(
    frame: Frame, items: list[Item], conflicts: list[Conflict], sales: list[SalesFact]
) -> Draft:
    """The draft of a factual question: its facts and what is missing, and no options, no
    budget and no preference. ``findings.conclude`` writes its lead once every source has
    been read."""

    facts = [Stmt(i.shown, "verified_fact", [i.id]) for i in items if not _RISK.search(i.shown)]
    facts = facts[:8] + [Stmt(s.text, "verified_fact", [s.evidence_id]) for s in sales]
    risks = [Stmt(i.shown, "verified_fact", [i.id]) for i in items if _RISK.search(i.shown)][:4]
    missing = _Missing()
    if "sales_reports" in frame.evidence and not frame.gaps and not sales:
        missing.add("sales")
    causal = frame.operation == "explanation" or {"advice", "explanation"} & set(frame.also)
    if sales and causal:
        missing.add("causes")
    for a in frame.assumptions:
        if a.change is None:
            shown = calc.show(a.value, a.unit, a.currency)  # type: ignore[arg-type]
            risks.append(_stmt(render.your_figure(a.label, shown), "user_assumption", [a.id]))
    for c in conflicts:
        risks.append(Stmt(c.text, "rule_judgment", list(c.evidence_ids), ar=c.ar))
    found = bool(items or sales)
    action: Action = "investigate" if sales and causal else "facts_only" if found else "gather"
    return Draft(
        decision=Decision(
            status="conditional" if found else "insufficient_evidence",
            action=action,
            operation=frame.operation,
        ),
        options=[],
        calculations=[],
        facts=facts,
        risks=risks,
        counterarguments=[],
        missing=missing.en,
        missing_ar=missing.ar,
        next_steps=[],
        reconsider_if=[],
        verified=tuple(
            calc.show(value, "money", currency)
            for s in sales[:1]
            for value, currency in s.values.values()
        ),
    )


def decide(  # noqa: PLR0915 - one pass over the decision rules
    frame: Frame,
    items: list[Item],
    conflicts: list[Conflict],
    sales: list[SalesFact],
    today: date | None = None,
    estimates: list[calc.Input] | None = None,
) -> Draft:
    """``estimates``: option costs read from a selected business document (Google Docs),
    each citing its table row. The employee's own figures for an option come first.

    A factual question (a total, a ranking, a summary) is answered with its facts and never
    reaches the investment rules below."""

    if frame.factual:
        return _findings(frame, items, conflicts, sales)
    today = today or datetime.now(UTC).date()
    calcs: list[calc.Calculation] = []

    def cid() -> str:
        return f"k{len(calcs) + 1}"

    facts = [
        Stmt(i.shown, "verified_fact", [i.id])
        for i in items
        if not (i.tier or i.extension) and not _RISK.search(i.shown)
    ][:8]
    facts += [Stmt(s.text, "verified_fact", [s.evidence_id]) for s in sales]
    risks = [Stmt(i.shown, "verified_fact", [i.id]) for i in items if _RISK.search(i.shown)][:4]
    missing = _Missing()
    next_steps: list[Stmt] = []
    counter: list[Stmt] = []
    reconsider: list[Stmt] = []
    scenarios: list[Stmt] = []
    notes: list[str] = []
    found_conflicts: list[Conflict] = []

    # -- options, costs and the budget --------------------------------------------------------
    names = list(frame.alternatives)
    costs, extra = _cost_inputs(frame, names)
    names += [e for e in extra if e not in names]
    if estimates and frame.budgeted:
        found, more = _estimate_costs([n for n in names if n not in costs], estimates)
        costs.update(found)
        names += [m for m in more if m not in names]
    options = [OptionDraft(n, costs.get(n), defer=bool(_DEFER.search(n))) for n in names]

    choice = choose_budget(frame, items, today) if frame.budgeted else BudgetChoice()
    notes += choice.notes
    found_conflicts += choice.conflicts
    budget, hypothetical = choice.binding, choice.hypothetical
    for change in frame.changes():
        what = change.label.lower()
        sign = Decimal(-1) if change.change == "decrease" else Decimal(1)
        if "budget" in what:
            base = budget or hypothetical
            if base is None:
                missing.add("budget")
                continue
            what_if = calc.scaled(cid(), base, sign * change.value, "Budget after the change")
            calcs.append(what_if)
            # A changed budget is the employee's scenario, never the binding budget.
            hypothetical = calc.Input(
                render.BUDGET_LABELS["hypothetical"][0],
                what_if.result,
                "money",
                base.currency,
                what_if.id,
            )
            continue
        hit = [o for o in options if o.cost and _words(change.label) & _words(o.name)]
        if not hit and "cost" in what:
            hit = [o for o in options if o.cost]
        if not hit:
            missing.add("change_target", name=f"{change.value.normalize():f}")
            continue
        for option in hit:
            assert option.cost is not None  # noqa: S101 - filtered above
            what_if = calc.scaled(
                cid(), option.cost, sign * change.value, f"{option.name} after the change"
            )
            calcs.append(what_if)
            option.cost = calc.Input(
                f"{option.name} (changed)", what_if.result, "money", option.cost.currency,
                what_if.id,
            )  # fmt: skip

    # -- hard constraints first: three-state feasibility -------------------------------------
    for option in options:
        if option.cost is None and not frame.budgeted:
            # A word every option has ("agreement") does not show evidence on this one.
            own = _words(option.name) - {
                w for o in options if o is not option for w in _words(o.name)
            }
            if not any(own & _words(i.shown + " " + i.title) for i in items):
                missing.add("option_evidence", name=option.name)
            continue
        if option.cost is None:
            option.tradeoffs.append(
                Stmt(
                    "Its cost is not known, so it was not checked against the budget.",
                    "rule_judgment",
                    ar="تكلفته غير معروفة، لذلك لم تتم مقارنته بالميزانية.",
                )
            )
            continue
        if budget is None or choice.kind is None:
            continue
        try:
            v = calc.variance(cid(), option.cost, budget)
        except calc.CurrencyMismatch:
            option.reason = "its currency differs from the budget's"
            notes.append("currency_mismatch")
            continue
        calcs.append(v)
        over = v.kind == "budget_variance"
        option.feasibility = "infeasible" if over else "feasible"
        option.reason, option.reason_calc = v.label, v.id
        if over:
            option.tradeoffs.append(
                Stmt(v.label, "calculated", list(v.refs), [v.id], ar=render.calc_ar(v))
            )
            counter.append(
                _stmt(
                    render.over_counter(option.name, choice.kind, v.shown()),
                    "calculated",
                    list(v.refs),
                    [v.id],
                )
            )
        else:
            reconsider.append(
                _stmt(
                    render.headroom(option.name, choice.kind, v.shown()),
                    "calculated",
                    list(v.refs),
                    [v.id],
                )
            )
    costed = [o for o in options if o.cost is not None]
    if len(costed) >= 2:
        dearest = max(costed, key=lambda o: o.cost.value if o.cost else Decimal(0))
        for option in costed:
            if option is dearest or option.cost is None or dearest.cost is None:
                continue
            try:
                calcs.append(calc.savings(cid(), option.cost, dearest.cost))
            except calc.CalculationError:
                continue
    if hypothetical is not None:
        for option in costed:
            assert option.cost is not None  # noqa: S101 - costed
            try:
                s = calc.variance(cid(), option.cost, hypothetical)
            except calc.CurrencyMismatch:
                continue
            s = calc.Calculation(**{**s.__dict__, "notes": (*s.notes, "scenario")})
            calcs.append(s)
            scenarios.append(
                _stmt(
                    render.scenario(hypothetical.money(), s, choice.hypothetical_source),
                    "calculated",
                    list(s.refs),
                    [s.id],
                )
            )

    # -- policy rules -------------------------------------------------------------------------
    policy: Stmt | None = None
    asks_policy = frame.decision_type == "policy" or frame.operation == "policy_check"
    policy_who: str | None = None
    permitted: bool | None = None
    percent = frame.discount_pct
    tiers, policy_conflicts = _current_tiers(items, today)
    found_conflicts += policy_conflicts
    if frame.free_months is not None:
        term = frame.term_months or Decimal(12)
        f = calc.free_months_discount(
            cid(),
            calc.Input("free months", frame.free_months, "months"),
            calc.Input("term", term, "months"),
        )
        calcs.append(f)
        percent = (percent or Decimal(0)) + f.result
    if percent is not None and tiers:
        tier = _tier_for(tiers, percent, frame.multi_year)
        ext = next((i for i in tiers if i.extension), None)
        if tier is not None:
            item, who = tier
            refs = [item.id] + ([ext.id] if frame.multi_year and ext else [])
            permitted = not re.search(r"\bnot permitted\b", who, re.I)
            policy_who = who
            pair = render.policy_tier(
                calc.show(percent, "percent"), item.shown, who, bool(frame.multi_year and ext)
            )
            policy = _stmt(pair, "calculated", refs)
            if permitted:
                next_steps.append(_stmt(render.record_approval(who), "rule_judgment", refs))
            else:
                counter.append(_stmt(render.not_permitted(who), "verified_fact", refs))
        else:
            missing.add("tier")
    elif asks_policy and percent is not None:
        missing.add("policy")
    # A policy was found but no fixed rule reads a yes or no from it: unresolved, not absent.
    quoted = [i for i in items if i.source_type == "policy"] if asks_policy else []

    # -- what the decision still needs --------------------------------------------------------
    have_text = (
        " ".join(i.shown for i in items).lower()
        + " "
        + " ".join(a.label.lower() for a in frame.assumptions)
    )
    for need in frame.needs:
        if need == "approved budget or constraint":
            if budget is None:
                missing.add("which_budget" if choice.conflict else "budget")
        elif need == "cost of each option":
            if not options:
                missing.add("options" if frame.operation == "choice" else "step_cost")
            for o in options:
                if o.cost is None:
                    missing.add("option_cost", name=o.name)
        elif need == "costed alternatives":
            continue
        elif need == "evidence on each option":
            if not options and not items:
                missing.add("evidence")
        elif need == "applicable company policy":
            if policy is None:
                missing.add("policy_reading" if quoted else "policy")
        elif need == "cost and margin of the deal":
            if not re.search(r"\b(margin|cost)\b", have_text):
                missing.add("margin")
        elif need == "verified sales figures for the periods compared":
            if not sales:
                missing.add("sales")
        elif need in ("expected revenue", "total costs", "market demand", "available budget"):
            key = need.split()[-1][:5]
            if key not in have_text or (need == "available budget" and budget is None):
                missing.add(need)
        elif need in _NEEDS_KEYS and not re.search(need.split()[0][:5], have_text):
            missing.add(need)
    if (
        frame.budgeted
        and frame.decision_type in ("strategic", "financial")
        and options
        and "expected revenue" not in frame.needs
        and not re.search(r"\b(revenue|benefit|return|profit)\b", have_text)
    ):
        missing.add("benefit")
    if frame.decision_type == "historical":
        missing.add("causes")
    for a in frame.assumptions:
        if a.change is None:
            shown = calc.show(a.value, a.unit, a.currency)  # type: ignore[arg-type]
            risks.append(_stmt(render.your_figure(a.label, shown), "user_assumption", [a.id]))
    all_conflicts = [*conflicts, *found_conflicts]
    for c in all_conflicts:
        risks.append(Stmt(c.text, "rule_judgment", list(c.evidence_ids), ar=c.ar))

    # -- status, action and the preference ---------------------------------------------------
    feasible = [o for o in options if o.feasibility == "feasible"]
    infeasible = [o for o in options if o.feasibility == "infeasible"]
    unknown = [o for o in options if o.feasibility == "unknown"]
    evidence_count = len(items) + len(sales)
    nothing = evidence_count == 0 and not frame.money_assumptions() and policy is None
    blind = any(n in missing for n in ("expected revenue", "total costs", "market demand"))
    unresolved = asks_policy and policy is None
    if nothing or blind or (unresolved and (not quoted or percent is not None)):
        status = "insufficient_evidence"
    else:
        status = "conditional"
    preferred: OptionDraft | None = None
    basis: tuple[str, ...] = ()
    action: Action
    if status == "insufficient_evidence":
        action = "gather"
    elif costed and choice.kind is None:
        action = "unbudgeted"
    elif len(feasible) == 1:
        only = feasible[0]
        needed = (
            only.cost.ref if only.cost else None,
            budget.ref if budget else None,
            only.reason_calc,
        )
        if all(needed):
            preferred, basis, action = only, tuple(r for r in needed if r), "select"
        else:  # no evidence basis: no preference
            action = "facts_only"
    elif len(feasible) > 1:
        action = "compare"
    elif infeasible:
        action = "replan"
    elif policy is not None:
        action = "seek_approval" if permitted else "not_permitted"
    elif sales:
        action = "investigate"
    else:
        action = "facts_only"
    if (
        action == "select"
        and preferred is not None
        and not missing.en
        and not all_conflicts
        and choice.kind == "official"
        and preferred.cost is not None
        and str(preferred.cost.ref or "").startswith("e")
    ):
        status = "recommend"
    if preferred is not None:
        preferred.preferred = True
    if missing.en and status == "conditional" and action in ("select", "compare"):
        reconsider.append(_stmt(render.MISSING_CHANGES, "rule_judgment"))
    for en, ar in list(zip(missing.en, missing.ar, strict=True))[:4]:
        next_steps.append(_stmt(render.obtain(en, ar), "rule_judgment"))
    decision = Decision(
        status=status,
        action=action,
        preferred=preferred.name if preferred else None,
        basis=basis,
        budget_kind=choice.kind,
        budget_conflict=choice.conflict,
        fits=tuple(
            (o.name, next(c.shown() for c in calcs if c.id == o.reason_calc))
            for o in feasible
            if o.reason_calc
        ),
        over=tuple(
            (o.name, next(c.shown() for c in calcs if c.id == o.reason_calc))
            for o in infeasible
            if o.reason_calc
        ),
        unknown=tuple(o.name for o in unknown),
        pause=next((o.name for o in unknown if o.defer), None) if action == "replan" else None,
        policy_who=policy_who,
        operation=frame.operation,
        leads=(render.policy_lead(bool(quoted) and status == "conditional"),)
        if unresolved and percent is None
        else (),
    )
    return Draft(
        decision=decision,
        options=options,
        calculations=calcs,
        facts=facts,
        risks=risks,
        counterarguments=counter,
        missing=missing.en,
        missing_ar=missing.ar,
        next_steps=next_steps,
        reconsider_if=reconsider,
        budget=budget,
        hypothetical=hypothetical,
        scenarios=scenarios,
        policy=policy,
        conflicts=found_conflicts,
        notes=notes,
    )


__all__ = [
    "Action",
    "BudgetChoice",
    "Decision",
    "Draft",
    "Feasibility",
    "OptionDraft",
    "SalesFact",
    "Stmt",
    "choose_budget",
    "decide",
]
