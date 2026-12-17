"""Stages 5-7 by fixed rules: calculate, evaluate alternatives, review.

``decide`` turns the frame, the normalised evidence and any verified sales facts into a
``Draft``: options with costs and feasibility (hard constraints first), calculations with
their inputs, the policy rule that applies, the status, what is missing, risks, counter-
arguments and what would change the outcome. It never invents a figure, a weight or a
probability. The model may later reword the recommendation and add trade-offs (validated),
but the status, feasibility and numbers come from here.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from decimal import Decimal

from app.consultant import calc
from app.consultant.evidence import Conflict, Item
from app.consultant.understand import Assumption, Frame

_STOP = frozenset(
    "the a an of to with and or our we project option plan cost costs".split()  # noqa: SIM905
)
_DEFER = re.compile(r"\b(postpone|delay|defer|wait|pause|keep|status quo|do nothing|hold)\w*", re.I)
_RISK = re.compile(
    r"\b(risks?|delays?|uncertain\w*|depend\w*|registration|shortfall|churn)\b", re.I
)


@dataclass
class Stmt:
    text: str
    kind: str
    evidence_ids: list[str] = field(default_factory=list)
    calculation_ids: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, object]:
        return {
            "text": self.text,
            "kind": self.kind,
            "evidence_ids": self.evidence_ids,
            "calculation_ids": self.calculation_ids,
        }


@dataclass
class OptionDraft:
    name: str
    cost: calc.Input | None = None
    feasible: bool | None = None
    reason: str | None = None
    preferred: bool = False
    defer: bool = False
    tradeoffs: list[Stmt] = field(default_factory=list)


@dataclass
class SalesFact:
    """One verified sentence of the existing sales analysis, with its SQL evidence."""

    text: str
    evidence_id: str
    values: dict[str, tuple[Decimal, str | None]]  # period label -> (net sales, currency)


@dataclass
class Draft:
    status: str
    options: list[OptionDraft]
    calculations: list[calc.Calculation]
    facts: list[Stmt]
    risks: list[Stmt]
    counterarguments: list[Stmt]
    missing: list[str]
    next_steps: list[Stmt]
    reconsider_if: list[Stmt]
    recommendation: str
    preferred: str | None
    basis: list[str]
    budget: calc.Input | None = None
    policy: Stmt | None = None
    notes: list[str] = field(default_factory=list)

    def numbers(self) -> set[Decimal]:
        """Every figure the brief may state: calculation inputs and results."""

        out: set[Decimal] = set()
        for c in self.calculations:
            out.add(c.result)
            out.update(i.value for i in c.inputs)
        return out


def _words(text: str) -> set[str]:
    return {w.lower()[:5] for w in re.findall(r"[A-Za-z]{3,}", text)} - {s[:5] for s in _STOP}


def _input(a: Assumption) -> calc.Input:
    unit = a.unit if a.unit in ("money", "percent", "months", "count") else "money"
    return calc.Input(a.label, a.value, unit, a.currency, a.id)  # type: ignore[arg-type]


def _budget(frame: Frame, items: list[Item]) -> tuple[calc.Input | None, list[str]]:
    notes: list[str] = []
    for a in frame.money_assumptions():
        if "budget" in a.label.lower():
            return _input(a), notes
    currencies = {a.currency for a in frame.money_assumptions() if a.currency}
    for item in items:
        if not item.is_budget:
            continue
        for value, currency in item.money:
            if not currencies or currency in currencies:
                return calc.Input("the approved budget", value, "money", currency, item.id), notes
            notes.append("budget_currency_differs")
    return None, notes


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


def decide(  # noqa: PLR0915 - one pass over the decision rules
    frame: Frame,
    items: list[Item],
    conflicts: list[Conflict],
    sales: list[SalesFact],
) -> Draft:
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
    missing: list[str] = []
    next_steps: list[Stmt] = []
    counter: list[Stmt] = []
    reconsider: list[Stmt] = []
    notes: list[str] = []

    # -- options and costs -------------------------------------------------------------
    names = list(frame.alternatives)
    costs, extra = _cost_inputs(frame, names)
    names += [e for e in extra if e not in names]
    options = [OptionDraft(n, costs.get(n), defer=bool(_DEFER.search(n))) for n in names]

    budget, budget_notes = _budget(frame, items)
    notes += budget_notes
    for change in frame.changes():
        what = change.label.lower()
        sign = Decimal(-1) if change.change == "decrease" else Decimal(1)
        if "budget" in what and budget is not None:
            what_if = calc.scaled(cid(), budget, sign * change.value, "Budget after the change")
            calcs.append(what_if)
            budget = calc.Input(
                "the changed budget", what_if.result, "money", budget.currency, what_if.id
            )
            continue
        hit = [o for o in options if o.cost and _words(change.label) & _words(o.name)]
        if not hit and "cost" in what:
            hit = [o for o in options if o.cost]
        if not hit:
            missing.append(f"which costs the {change.value}% change applies to")
            continue
        for option in hit:
            assert option.cost is not None  # noqa: S101 - filtered above
            what_if = calc.scaled(
                cid(), option.cost, sign * change.value, f"{option.name} after the change"
            )
            calcs.append(what_if)
            option.cost = calc.Input(
                f"{option.name} (changed)",
                what_if.result,
                "money",
                option.cost.currency,
                what_if.id,
            )

    # -- hard constraints first -----------------------------------------------------------
    for option in options:
        if option.cost is None:
            continue
        if budget is None:
            continue
        try:
            v = calc.variance(cid(), option.cost, budget)
        except calc.CurrencyMismatch:
            option.reason = "its currency differs from the budget's"
            notes.append("currency_mismatch")
            continue
        calcs.append(v)
        over = v.kind == "budget_variance"
        option.feasible = not over
        option.reason = v.label
        if over:
            counter.append(
                Stmt(
                    f"{option.name} becomes affordable only if the budget rises by {v.shown()}.",
                    "calculated",
                    list(v.refs),
                    [v.id],
                )
            )
        else:
            reconsider.append(
                Stmt(
                    f"The cost of {option.name} rises by more than {v.shown()} "
                    f"(the headroom left in {budget.label}).",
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
                s = calc.savings(cid(), option.cost, dearest.cost)
            except calc.CalculationError:
                continue
            calcs.append(s)

    # -- policy rules -------------------------------------------------------------------
    policy: Stmt | None = None
    percent = frame.discount_pct
    if frame.free_months is not None:
        term = frame.term_months or Decimal(12)
        f = calc.free_months_discount(
            cid(),
            calc.Input("free months", frame.free_months, "months"),
            calc.Input("term", term, "months"),
        )
        calcs.append(f)
        percent = (percent or Decimal(0)) + f.result
    if percent is not None and any(i.tier for i in items):
        found = _tier_for(items, percent, frame.multi_year)
        ext = next((i for i in items if i.extension), None)
        if found is not None:
            item, who = found
            refs = [item.id] + ([ext.id] if frame.multi_year and ext else [])
            permitted = not re.search(r"\bnot permitted\b", who, re.I)
            text = (
                f"A {calc.show(percent, 'percent')} discount falls in the policy tier "
                f"“{item.shown}”: {who}."
            )
            if frame.multi_year and ext:
                text += (
                    " The multi-year exception was applied as written in the policy; "
                    "confirm its reading with the policy owner."
                )
            policy = Stmt(text, "calculated", refs)
            if permitted:
                next_steps.append(
                    Stmt(
                        f"Record the required approval ({who}) before any quote is sent.",
                        "rule_judgment",
                        refs,
                    )
                )
            else:
                counter.append(
                    Stmt(f"The policy does not permit it: {who}.", "verified_fact", refs)
                )
        else:
            missing.append("a policy tier that covers this discount")
    elif frame.decision_type == "policy":
        missing.append("the company policy that applies to this decision")

    # -- what the decision still needs ------------------------------------------------------
    have_text = (
        " ".join(i.shown for i in items).lower()
        + " "
        + " ".join(a.label.lower() for a in frame.assumptions)
    )
    for need in frame.needs:
        if need == "approved budget or constraint":
            if budget is None:
                missing.append("the approved budget or another spending limit")
        elif need == "cost of each option":
            uncosted = [o.name for o in options if o.cost is None]
            if not options:
                missing.append("the options being considered and the cost of each")
            for name in uncosted:
                missing.append(f"the cost (or saving) of “{name}”")
        elif need == "costed alternatives":
            continue
        elif need == "applicable company policy":
            if policy is None and "the company policy that applies to this decision" not in missing:
                missing.append("the company policy that applies to this decision")
        elif need == "cost and margin of the deal":
            if not re.search(r"\b(margin|cost)\b", have_text):
                missing.append(
                    "the deal's cost and margin, to judge whether the discount is profitable"
                )
        elif need == "verified sales figures for the periods compared":
            if not sales:
                missing.append("verified sales figures for the periods you named")
        elif need in ("expected revenue", "total costs", "market demand", "available budget"):
            key = need.split()[-1][:5]
            if key not in have_text or (need == "available budget" and budget is None):
                missing.append(need)
        elif not re.search(need.split()[0][:5], have_text):
            missing.append(need)
    if (
        frame.decision_type in ("strategic", "financial")
        and options
        and not frame.needs.count("expected revenue")
        and not re.search(r"\b(revenue|benefit|return|profit)\b", have_text)
    ):
        missing.append("the expected revenue or benefit of each option")
    if frame.decision_type == "historical":
        missing.append("the causes of the change (the sales data records what happened, not why)")
    for a in frame.assumptions:
        if a.change is None:
            shown = calc.show(a.value, a.unit, a.currency)  # type: ignore[arg-type]
            risks.append(
                Stmt(
                    f"“{a.label}” ({shown}) is your figure, not a verified company record.",
                    "user_assumption",
                    [a.id],
                )
            )
    for c in conflicts:
        risks.append(Stmt(c.text, "rule_judgment", list(c.evidence_ids)))

    # -- status and the rule recommendation -------------------------------------------------
    feasible = [o for o in options if o.feasible]
    infeasible = [o for o in options if o.feasible is False]
    preferred: OptionDraft | None = None
    evidence_count = len(items) + len(sales)
    critical = [m for m in missing if not m.startswith("the expected revenue")]
    nothing = evidence_count == 0 and not frame.money_assumptions() and policy is None
    unknown = any(n in missing for n in ("expected revenue", "total costs", "market demand"))
    if nothing or unknown or (frame.decision_type == "policy" and policy is None):
        status = "insufficient_evidence"
    else:
        status = "conditional"
    if status != "insufficient_evidence" and len(feasible) == 1 and costed:
        preferred = feasible[0]
    if (
        status == "conditional"
        and preferred is not None
        and not missing
        and not conflicts
        and preferred.cost is not None
        and preferred.cost.ref
        and preferred.cost.ref.startswith("e")
    ):
        status = "recommend"
    if preferred is not None:
        preferred.preferred = True

    basis: list[str] = []
    if status == "insufficient_evidence":
        recommendation = (
            "Do not commit yet: the evidence needed to judge this decision is missing. "
            "Provide the missing information listed below."
        )
    elif preferred is not None:
        basis = [
            r
            for r in (
                preferred.cost.ref if preferred.cost else None,
                budget.ref if budget else None,
            )
            if r
        ]
        recommendation = (
            f"{preferred.name} is the only costed option that fits "
            f"{budget.label if budget else 'the limit'}"
            + (
                ", so it is preferred, subject to the conditions below."
                if status != "recommend"
                else "."
            )
        )
    elif costed and budget is not None and not feasible:
        recommendation = (
            f"None of the costed options fits {budget.label}. Do not commit to any of them "
            "until the budget or the costs change"
            + (" or the deferral option is costed." if any(o.defer for o in options) else ".")
        )
    elif len(feasible) > 1:
        recommendation = (
            "Several options fit the budget; the evidence does not settle which is better. "
            "Compare them on the criteria below before choosing."
        )
    elif policy is not None:
        recommendation = (
            "The policy allows this only with the approval shown; approval does not show the "
            "deal is profitable, so decide once its cost and margin are known."
            if not re.search(r"\bnot permitted\b", policy.text, re.I)
            else "The policy does not permit this without an Executive Committee decision."
        )
    elif sales:
        recommendation = (
            "The verified figures show what changed, not why. Investigate the drivers before "
            "acting on the trend."
        )
    else:
        recommendation = (
            "The evidence found supports the facts below but not a choice between options; "
            "decide once the missing information is available."
        )
    for o in infeasible:
        o.tradeoffs.append(Stmt(o.reason or "Over budget.", "calculated", [], []))

    for m in missing[:4]:
        next_steps.append(Stmt(f"Obtain {m}.", "rule_judgment"))
    if critical and status == "conditional":
        reconsider.append(
            Stmt("The missing information changes the cost or benefit picture.", "rule_judgment")
        )
    return Draft(
        status=status,
        options=options,
        calculations=calcs,
        facts=facts,
        risks=risks,
        counterarguments=counter,
        missing=list(dict.fromkeys(missing)),
        next_steps=next_steps,
        reconsider_if=reconsider,
        recommendation=recommendation,
        preferred=preferred.name if preferred else None,
        basis=basis,
        budget=budget,
        policy=policy,
        notes=notes,
    )


__all__ = ["Draft", "OptionDraft", "SalesFact", "Stmt", "decide"]
