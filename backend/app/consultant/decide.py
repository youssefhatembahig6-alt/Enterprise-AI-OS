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
    conflict: bool = False
    conflicts: list[Conflict] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


_STATUS_RANK = {"approved": 2, "unknown": 1, "proposed": 0, "draft": 0}


def choose_budget(frame: Frame, items: list[Item]) -> BudgetChoice:
    out = BudgetChoice()
    mine = [a for a in frame.money_assumptions() if "budget" in a.label.lower()]
    asked = {a.currency for a in frame.money_assumptions() if a.currency}
    # One figure per document: its first budget line's first amount.
    per_doc: dict[str, tuple[Decimal, str, Item]] = {}
    for item in items:
        if not item.is_budget or item.nature == "target":
            continue
        value, currency = item.money[0]
        if asked and currency not in asked:
            out.notes.append("budget_currency_differs")
            continue
        per_doc.setdefault(str(item.document_id or item.id), (value, currency, item))
    found = list(per_doc.values())
    chosen: tuple[Decimal, str, Item] | None = None
    if len({(v, c) for v, c, _ in found}) == 1:
        chosen = max(found, key=lambda f: _STATUS_RANK.get(f[2].status, 1))
    elif found:
        best = max(_STATUS_RANK.get(i.status, 1) for _, _, i in found)
        top = [f for f in found if _STATUS_RANK.get(f[2].status, 1) == best]
        why = ("approved", "المعتمد") if best == 2 and len(top) < len(found) else None
        if len({(v, c) for v, c, _ in top}) > 1:
            dated = [(effective_day(f[2].effective_date), f) for f in top]
            if all(d for d, _ in dated):
                latest = max(d for d, _ in dated if d)
                newest = [f for d, f in dated if d == latest]
                if len({(v, c) for v, c, _ in newest}) == 1:
                    top, why = newest, ("most recent", "الأحدث")
        if len({(v, c) for v, c, _ in top}) == 1 and why is not None:
            chosen = top[0]
            en, ar = render.conflict(
                "value_resolved",
                currency=chosen[1],
                why=why[0],
                why_ar=why[1],
                chosen=calc.show(chosen[0], "money", chosen[1]),
            )
            out.conflicts.append(Conflict("value", en, tuple(f[2].id for f in found), ar))
        else:
            en, ar = render.conflict("value_unresolved", currency=found[0][1])
            out.conflicts.append(Conflict("value", en, tuple(f[2].id for f in found), ar))
            out.conflict = True
    if chosen is not None:
        value, currency, item = chosen
        out.binding = calc.Input(
            render.BUDGET_LABELS["official"][0], value, "money", currency, item.id
        )
        out.kind = "official"
        if mine:
            out.hypothetical = _input(mine[0], render.BUDGET_LABELS["hypothetical"][0])
    elif mine and not out.conflict:
        out.binding = _input(mine[0], render.BUDGET_LABELS["assumption"][0])
        out.kind = "assumption"
    elif mine:
        out.hypothetical = _input(mine[0], render.BUDGET_LABELS["hypothetical"][0])
    return out


# -- policies -------------------------------------------------------------------------------


def _current_tiers(items: list[Item], today: date) -> tuple[list[Item], list[Conflict]]:
    """The tier rows of the policy version in force: one document, the latest effective
    date not in the future. Different versions that cannot be ordered are a conflict."""

    by_doc: dict[str, list[Item]] = {}
    for item in items:
        if item.tier or item.extension:
            by_doc.setdefault(str(item.document_id or item.id), []).append(item)
    if len(by_doc) <= 1:
        return [i for rows in by_doc.values() for i in rows], []
    dated = {doc: effective_day(rows[0].effective_date) for doc, rows in by_doc.items()}
    in_force = {doc: d for doc, d in dated.items() if d is not None and d <= today}
    tiers = {doc: {i.tier for i in rows if i.tier} for doc, rows in by_doc.items()}
    if len({frozenset(t) for t in tiers.values()}) == 1:
        doc = next(iter(by_doc))
        return by_doc[doc], []
    if in_force and len(in_force) == len(dated):
        latest = max(in_force.values())
        docs = [doc for doc, d in in_force.items() if d == latest]
        if len(docs) == 1:
            en, ar = render.conflict("policy_version", date=latest.isoformat())
            ids = tuple(i.id for rows in by_doc.values() for i in rows)
            return by_doc[docs[0]], [Conflict("period", en, ids, ar)]
    en, ar = render.conflict("policy_unresolved")
    ids = tuple(i.id for rows in by_doc.values() for i in rows)
    return [], [Conflict("period", en, ids, ar)]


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


def _cost_inputs(frame: Frame, names: list[str]) -> tuple[dict[str, calc.Input], list[str]]:
    """Attach each costed assumption to the alternative it names. A word shared by several
    assumption labels ("expansion") counts less than one only this label has ("phased"),
    and each alternative takes at most one cost."""

    priced = [
        a
        for a in frame.money_assumptions()
        if "budget" not in a.label.lower() and a.label not in ("proposed investment", "amount")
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
    costs: dict[str, calc.Input] = {}
    extra: list[str] = []
    for a in priced:
        target = taken.get(a.id)
        if target is None:
            target = a.label
            extra.append(a.label)
        costs[target] = _input(a)
    return costs, extra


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


def decide(  # noqa: PLR0915 - one pass over the decision rules
    frame: Frame,
    items: list[Item],
    conflicts: list[Conflict],
    sales: list[SalesFact],
    today: date | None = None,
) -> Draft:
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
    options = [OptionDraft(n, costs.get(n), defer=bool(_DEFER.search(n))) for n in names]

    choice = choose_budget(frame, items)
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
                _stmt(render.scenario(hypothetical.money(), s), "calculated", list(s.refs), [s.id])
            )

    # -- policy rules -------------------------------------------------------------------------
    policy: Stmt | None = None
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
    elif frame.decision_type == "policy":
        missing.add("policy")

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
                missing.add("options")
            for o in options:
                if o.cost is None:
                    missing.add("option_cost", name=o.name)
        elif need == "costed alternatives":
            continue
        elif need == "applicable company policy":
            if policy is None:
                missing.add("policy")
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
        frame.decision_type in ("strategic", "financial")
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
    if nothing or blind or (frame.decision_type == "policy" and policy is None):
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
