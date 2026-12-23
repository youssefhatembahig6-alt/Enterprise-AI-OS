"""Stages 5-7 by fixed rules: calculate, evaluate alternatives, decide.

``decide`` turns the frame, the normalised evidence and any verified sales facts into a
``Draft`` whose ``decision`` is authoritative: the status, the action (select one option,
compare several, re-plan, confirm the budget, seek approval, investigate or gather
information), the option preferred and the evidence basis of that preference. The model
never sets any of these; it may only explain them (``judge``), and every sentence that
carries the decision is rendered from these typed values (``render``).

Feasibility has three states. An option is ``feasible`` only when its whole cost and the
binding budget are both known in one currency. It is ``infeasible`` when its cost, or a part
of its cost, is over that budget: more parts never make it cheaper. Otherwise it is
``unknown``. An unknown option is never preferred, and neither is the only one that fits
while the employee's cost of another is incomplete. Figures that contradict each other
establish no cost: they are named, and the right one is asked for.

The binding budget is the official one found in the documents. When documents disagree,
an approved figure beats a proposed one and a later effective date beats an earlier one;
if that does not settle it, no budget binds and the conflict is shown. A budget the
employee states is used only when no official budget is found (and is then labelled as
their figure); next to an official budget it, like a percentage change of the budget, is a
scenario: calculated and shown, never used for the decision.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Literal

from app.consultant import amounts, calc, guard, render, said
from app.consultant import authority as auth
from app.consultant.alternatives import (
    CONTAINER,
    EARLIER,
    ESTIMATE,
    ONE_SIDED,
    VERSION,
    Choice,
    Told,
    asked_for,
    called,
    competing,
    is_plan,
    needed_alone,
    reads_as_plan,
    revisions,
    together,
)
from app.consultant.evidence import Conflict, Item, effective_day
from app.consultant.intent import main_question
from app.consultant.owners import Figure, disagree, listed, place, recognised
from app.consultant.subjects import about, identifiers, named
from app.consultant.understand import Assumption, Frame
from app.consultant.words import ARABIC, bare, cue, plain, same_word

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
# Small words that say nothing of what a cost is for.
_SMALL = _STOP | frozenset(
    "in on for at by is are be it its as this that from into now then will would also only "  # noqa: SIM905
    "about up less more just around nearly roughly already now في من علي عن الي مع هذا هذه اقل "
    "اكثر فقط حوالي تقريبا الان".split()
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
    complete: bool = True  # its cost is known to be the whole one, or none was given
    least: calc.Input | None = None  # an amount certainly spent on it, when it is not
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
    orders: dict[str, Decimal] = field(default_factory=dict)  # period label -> orders
    ar: str | None = None  # the rules' own Arabic
    source: int = 0  # which of the saved queries it came from
    part: tuple[str, str] | None = None  # whose sales ("Gulf"); None: the whole company's
    whole: bool = False  # its one period is every day the data covers
    lead: tuple[str, str] | None = None  # how a brief opens with it, when it answers by itself
    amounts: tuple[str, ...] = ()  # the verified amounts of money that the lead states


@dataclass(frozen=True)
class Decision:
    """The authoritative decision. Everything decision-critical in the brief is rendered
    from this, in English and Arabic."""

    status: str
    action: Action
    preferred: str | None = None
    own: str = ""  # its Arabic name, when only the employee can tell that the English is right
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
    passages: tuple[Item, ...] = ()  # the document passages a factual answer rests on
    disputed: tuple[calc.Input, ...] = ()  # figures given that contradict each other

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
    latin = {w.lower()[:5] for w in re.findall(r"[A-Za-z]{3,}", text)} - {s[:5] for s in _STOP}
    return latin | {bare(w)[:5] for w in re.findall(r"[\u0600-\u06ff]{3,}", plain(text))}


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

# "Option A" and "Plan 2", as ``_low`` writes them.
_MARKED = re.compile(r"\b(\w)\1{2}\b")


# -- which cost belongs to what, and whether it is all of it -------------------------------------


@dataclass
class _Costs:
    """Every cost the employee gave, however it was worded, and every amount whose purpose
    they did not say, by whose cost it is (``subjects``). A budget, revenue or a loan is none
    of these (``amounts``)."""

    own: list[Assumption] = field(default_factory=list)  # about what is asked
    unclear: list[Assumption] = field(default_factory=list)  # may be, under another name
    unknown: list[Assumption] = field(default_factory=list)  # nothing says what they are for
    other: list[Assumption] = field(default_factory=list)  # another depot, project or client
    inside: list[Assumption] = field(default_factory=list)  # said to be in the prices given
    misnamed: set[str] = field(default_factory=set)  # about it, but not in its English reading

    def doubtful(self) -> list[Assumption]:
        return [*self.unclear, *self.unknown]


def _costs(frame: Frame) -> _Costs:
    given = [a for a in frame.money_assumptions() if a.role != "other"]
    asked = " ; ".join((main_question(frame.question), *frame.alternatives))
    labels, out = [a.label for a in given], _Costs()
    rows = {"asked": out.own, "unclear": out.unclear, "unknown": out.unknown, "other": out.other}
    # The employee's own words say whose cost it is, not their translation.
    options = [n for n in frame.alternatives if _arabic(n)]
    written = " ; ".join((main_question(frame.typed), *options)), [a.own or a.label for a in given]
    for a in given:
        if a.said:  # whatever its name says that it is about
            {"needed": out.own, "inside": out.inside, "apart": out.other}[a.said].append(a)
            continue
        read = about(a.label, asked, labels, frame.words(frame.question))
        own = about(a.own, *written, frame.words(frame.typed)) if a.own and frame.typed else read
        if own == "other" and is_plan(a.own or a.label):
            own = "unknown"  # another plan can be a part of the same decision
        rows[own].append(a)
        if own == "asked" and read in ("other", "unknown"):
            out.misnamed.add(a.id)
    return out


def _supplied(frame: Frame) -> list[Assumption]:
    return _costs(frame).own


def _arabic(text: str) -> bool:
    return bool(ARABIC.search(text))


def _total(label: str) -> bool:
    return bool(amounts.ALL_OF_IT.search(plain(label)))


def _rate(a: Assumption) -> bool:
    return bool(amounts.RATE.search(a.label))


def _priced(frame: Frame) -> list[Assumption]:
    """The supplied costs that are said to be costs, each paid once."""

    return [a for a in _supplied(frame) if a.role != "unclear" and not _rate(a)]


def _named_cost(label: str) -> bool:
    """Whether a label names something besides being a cost ("It will", "Total cost")."""

    return bool(amounts.COST_WORD.sub(" ", plain(label)).split())


# The joining words that end what a step or an option is about ("open the depot, given ...").
_BESIDE = re.compile(
    r"[,،;:?؟(]|\b(?:with|including|given|despite|for|because|after|before|using|if|when|while|"
    r"at|in order|so)\b|(?<!\w)(?:مع|بسبب|بعد|قبل|اذا)(?!\w)",
    re.I,
)
_WE = re.compile(
    r"^.*?\b(?:should|can|could|shall|would|will|must|may|do|if)\s+(?:we|i|they|it|the company)\s+"
    r"(?:(?:go|move|press|push) (?:(?:ahead|forward|on) )?with\s+|(?:proceed|continue) with\s+)?|"
    r"^\s*هل\s+",
    re.I,
)
_BOTH = re.compile(r"\s+(?:and|plus|&)\s+|\s+و(?=\w{3})(?!ادي\b)", re.I)
_TOKEN = re.compile(r"[^\W_]{2,}|\d")
_LETTERED = re.compile(r"\b(option|plan|scenario|alternative|offer|proposal|version) (\w)\b")


def _low(text: str) -> str:
    """``plain``, with "IT" kept apart from the pronoun and "plan A" from the article."""

    return _LETTERED.sub(r"\1 \2\2\2", plain(re.sub(r"\bIT\b", "computers", text)))


def _tokens(text: str) -> set[str]:
    return {bare(w) for w in _TOKEN.findall(_low(text))} - _SMALL


# Who gives a figure is not what it is for: "one quote says the total depot cost".
_SAYS = re.compile(
    r"^.*\b(?:says?|said|shows?|states?|puts|gives|reports?|claims?|estimates)(?: that)?"
    r"(?= (?:the|an?|our|its|it|total|overall|whole)\b)|"
    r"^.*\b(?:says|said|states|stated|quoted|offers|offered|bids?)\b|"
    r"\b(?:according to|as per)\b.*|"
    r"\b(?:(?:was|is|were|are) )?(?:given|stated|quoted|reported|listed|shown|put) (?:as|at)\b|"
    r"(?<!\w)(?:حسب|بحسب|وفقا)(?!\w).*|"
    r"^.*(?<!\w)(?:يقول|تقول|يذكر|تذكر)(?: ان)?(?!\w)"
)


_SAID_BY = re.compile(
    r"[(,] ?(?:says?|said|states?|according to|as per|quoted by|given by|حسب|بحسب|وفقا) .*$"
)


# "Juniper bid" is the name of an offer; in "the contractor bid ¤ for it" someone gives a figure.
_NAMED_BID = re.compile(r"\b[A-Z][\w'-]* [Bb]ids?\W*$")


def _about(label: str) -> str:
    """What a cost is for, without the words that only say it is a cost, or who says so."""

    said_by = _SAID_BY.sub(" ", _low(label))
    return amounts.COST_WORD.sub(
        " ", said_by if _NAMED_BID.search(label) else _SAYS.sub(" ", said_by)
    )


def _shared(label: str, name: str) -> set[str]:
    """The words of ``label`` that ``name`` holds too."""

    held = _tokens(name)
    return {w for w in _tokens(_about(label)) if any(same_word(w, h) for h in held)}


def _is_part(label: str, whole: str) -> bool:
    """Whether a cost is named after a part ("depot construction") of what ``whole`` is
    about. "Equipment" is no part when the equipment itself is what would be bought."""

    about = _tokens(_BESIDE.split(_WE.sub("", whole).strip())[0])
    parts = [w for m in amounts.PART.finditer(_low(label)) for w in _tokens(m.group(0))]
    return any(not any(same_word(p, w) for w in about) for p in parts)


def _which_figure(low: str) -> str:
    """A name without the words that say which figure for it is meant: "revised", or "draft"
    when it is said of a plan."""

    low = ESTIMATE.sub(" ", low)
    return EARLIER.sub(" ", low) if CONTAINER.search(low) else low


def _own_words(label: str) -> set[str]:
    """What a cost is named after, beyond being a cost, a plan or a version of one."""

    own = VERSION.sub(" ", _which_figure(_MARKED.sub(" ", _about(label))))
    return _tokens(CONTAINER.sub(" ", own))


def _steps(text: str) -> list[str]:
    """What is done: "open the depot" and "hire a team". Right after an Arabic verb "و" is the
    first letter of a noun ("نفتح ورشة"), not "and"."""

    head = re.match(r"\s*س?ن\w{3,}\s+و\w+", text)
    first, *others = _BOTH.split(text[head.end() :] if head else text)
    return [(head.group() if head else "") + first, *others]


def _names_all_of(label: str, whole: str) -> bool:
    """Whether a cost is named after all of ``whole`` (an option or the step): a name that
    adds nothing of its own, or a total. "Depot walls" adds something, so it does not show
    that it is the cost of opening the depot."""

    if _is_part(label, whole):
        return False
    own = _own_words(label)
    held = _tokens(whole)
    if any(not any(same_word(w, h) for h in held) for w in own):
        return False
    if _total(label) or not own:
        return True
    # "Depot" is not all of "open the depot and hire a team".
    steps = _steps(_BESIDE.split(_WE.sub("", whole).strip())[0])
    return all(_shared(label, step) for step in steps if _tokens(step))


def _labelled_options(frame: Frame) -> Choice:
    """The costs that are themselves the options, when neither the question nor the input
    names any (``alternatives``). The costs of one step ("construction", "walls") are never
    options, whatever they are called and whatever the question asks to choose."""

    labels = [
        a.label
        for a in _priced(frame)
        if a.role == "cost" and not _negated(a.label) and _named_cost(a.label)
    ]
    return competing(
        frame.question,
        frame.operation,
        labels,
        _names_all_of,
        lambda names: _joint(frame, names),
        lambda names: _told(frame, names),
    )


def _told(frame: Frame, names: list[str]) -> Told:
    """What the employee says beside the question and its figures, about costs that only their
    names show as options. In a translated question both texts have to leave the choice open: a
    translation can lose a restriction, or turn it around."""

    figures = [n for a in frame.assumptions for n in (a.label, a.own, a.wrote)]
    read = [said.about(text, own, figures) for text, own in _read_twice(frame, names)]
    choice = tuple(s for r in read for s in r.choice)
    if any(r.kind == "other" for r in read):
        return Told("other")
    return Told("one" if choice else "nothing", choice)


def _named_options(frame: Frame) -> list[str]:
    """The options that the question or the input names. Two things the employee says are both
    needed ("walls or roof first? We need both") are not a choice between them."""

    names = list(frame.alternatives)
    if len(names) < 2:
        return names
    if frame.suggested and _told(frame, names).kind == "other":
        return []  # a model that reads two names as options does not make them compete
    # "Both" can also be said of two costs of one option.
    costs = _costs(frame)
    others = [
        a
        for a in (*costs.own, *filter(lambda a: is_plan(a.own or a.label), costs.unknown))
        if not any(_is_about(a, n, frame.money_assumptions()) for n in names)
    ]
    held = _joint(frame, names, by_name=bool(others))
    return [] if len(held) >= 2 else names


def _in_doubt(frame: Frame, names: list[str]) -> bool:
    """Whether what the employee says leaves open that one of the options named can be taken
    without the others: something is said of all of them that is not known to leave the choice as
    it is (``said.about_named``), or one of them has to be done. A translated question leaves the
    choice open only when both of its texts do."""

    texts = _read_twice(frame, names)
    if any(needed_alone(text, own) for text, own in texts):
        return True
    extras, labels = _extras(frame, names)
    plans = any(is_plan(a.own or a.label) for a in extras)
    figures = [n for a in frame.assumptions for n in (a.label, a.own, a.wrote)]
    return any(
        said.about_named(text, own, figures, costs, plans=plans).kind == "other"
        for (text, own), costs in zip(texts, labels, strict=False)
    )


def _extras(frame: Frame, names: list[str]) -> tuple[list[Assumption], list[list[str]]]:
    """The amounts given for none of the names, and what each text of the question calls them."""

    money = frame.money_assumptions()
    extras = [a for a in money if not any(_is_about(a, n, money) for n in names)]
    return extras, [[a.label for a in extras], [a.wrote or a.label for a in extras]]


def _committed(frame: Frame, names: list[str]) -> list[str] | None:
    """The options that the employee says something is already signed, owed or paid for, none when
    it is not said for which, and None when no such thing is said (``said.commitment``). One of the
    two texts of a translated question is enough."""

    figures = [n for a in frame.assumptions for n in (a.label, a.own, a.wrote)]
    read = [
        said.commitment(text, own, figures, costs)
        for (text, own), costs in zip(
            _read_twice(frame, names), _extras(frame, names)[1], strict=False
        )
    ]
    if all(places is None for places in read):
        return None
    return [n for i, n in enumerate(names) if any(i in (places or ()) for places in read)]


def _joint(frame: Frame, names: list[str], *, by_name: bool = False) -> list[str]:
    """The names, of costs or options, that the employee says are needed together. What only one
    of the two texts of a translated question says counts too: a need that was lost in
    translation, or that it added, leaves nothing to choose between."""

    held: set[str] = set()
    for text, own in _read_twice(frame, names):
        needed = together(text, own, by_name=by_name)
        held |= {n for n, o in zip(names, own, strict=True) if o in needed}
    # A constraint in the other language names the plans in its own words. It holds them all when
    # it says that as many plans as there are to choose from are needed together, unless they can
    # be other plans, which are needed besides them.
    money = frame.money_assumptions()
    others = any(
        is_plan(a.own or a.label) and not any(_is_about(a, n, money) for n in names) for a in money
    )
    for limit in () if others else frame.limits:
        if any(_arabic(limit) == _arabic(n) for _, own in _read_twice(frame, names) for n in own):
            continue
        if said.whichever(limit):
            continue
        theirs = called(limit)
        if len(theirs) == len(names) and len(together(limit, theirs)) == len(theirs):
            return names
    return [n for n in names if n in held]


def _read_twice(frame: Frame, names: list[str]) -> list[tuple[str, list[str]]]:
    """The question, and what the employee typed when that was translated, each with the
    constraints of the form and with the names of the costs or options as it writes them."""

    texts = [(frame.words(frame.question), names)]
    if frame.typed:
        order = listed(frame.typed, len(names)) if list(frame.alternatives) == names else []
        order = [_WE.sub("", n).strip(" ?؟.,،:;") for n in order]
        written = {a.label: a.wrote for a in frame.assumptions if a.wrote}
        texts.append((frame.words(frame.typed), order or [written.get(n, n) for n in names]))
    return texts


def _beside(frame: Frame, names: list[str], priced: list[calc.Input]) -> tuple[Frame, list[str]]:
    """The frame with what the employee says of the costs that are none of the options
    (``said.beside``), and those of the costs that a document gives (``priced``) which the
    employee says have to be paid. In a translated question both texts have to say
    that a price includes something, and one is enough to say that it has to be paid."""

    money = [a for a in frame.money_assumptions() if a.role != "other"]
    asked = main_question(frame.question)
    given = [a for a in money if not any(_is_about(a, n, money) for n in names or [asked])]
    if not names:  # what a single step needs is its own cost, unless it has another's name
        costs = _costs(frame)
        given = [
            a for a in given if a in (*costs.other, *costs.unclear) or is_plan(a.own or a.label)
        ]
    listed_too = [e.label for e in priced]
    rows = [
        e
        for e in listed_too
        if not any(_shared(e, n) and about(e, n, listed_too) == "asked" for n in names)
    ]
    labels = [*(a.label for a in given), *rows]
    own = {a.label: a.wrote for a in given if a.wrote}
    plans = [n for n, label in enumerate(labels) if is_plan(label)]
    read = [
        said.beside(
            text,
            options,
            labels if n == 0 else [own.get(label, label) for label in labels],
            plans=plans,
        )
        for n, (text, options) in enumerate(_read_twice(frame, names))
    ]

    def of(places: Iterable[int]) -> tuple[str, ...]:
        found = [names[i] for i in sorted(places)]
        return () if len(found) == len(names) else tuple(found)

    changed = {}
    for n, a in enumerate(given):
        needed = [r.needed[n] for r in read if n in r.needed]
        if all(n in r.inside for r in read):
            holds = frozenset.intersection(*(r.inside[n] for r in read))
            changed[a.id] = replace(a, said="inside", of=of(holds))
        elif needed:
            changed[a.id] = replace(a, said="needed", of=of(frozenset().union(*needed)))
        elif all(n in r.apart for r in read):
            changed[a.id] = replace(a, said="apart")
    listed_need = [
        label
        for n, label in enumerate(labels)
        if n >= len(given)
        and any(n in r.needed for r in read)
        and not all(n in r.inside for r in read)
    ]
    left_open = bool(listed_need) or any(r.open for r in read)
    if not any(a.said == "inside" for a in changed.values()):
        left_open = left_open or frame.left_open
    told = tuple(changed.get(a.id, a) for a in frame.assumptions)
    return replace(frame, assumptions=told, left_open=left_open), listed_need


@dataclass(frozen=True)
class _Clash:
    """Figures given for one cost that cannot all be right."""

    kind: Literal["figures", "part", "parts", "unsure", "differ"]
    whole: calc.Input  # the lowest figure given for all of it
    others: tuple[calc.Input, ...]

    def said(self) -> render.Pair:
        return render.clash(self.kind, _shown(self.whole), [_shown(o) for o in self.others])


def _sure(clashes: tuple[_Clash, ...]) -> bool:
    """Whether the figures are known to be for one cost."""

    return any(c.kind not in ("unsure", "differ") for c in clashes)


def _shown(figure: calc.Input) -> tuple[str, str]:
    named = _named_cost(figure.label) or _total(figure.label)
    return figure.label if named else "", figure.money()


def _once(rows: list[calc.Input], currency: str | None) -> list[calc.Input]:
    return list({(plain(i.label), i.value): i for i in rows if i.currency == currency}.values())


def _clashes(
    claims: list[calc.Input],
    maybe: list[calc.Input],
    parts: list[calc.Input],
    loose: list[calc.Input],
    inside: list[calc.Input] | None = None,
) -> tuple[_Clash, ...]:
    """Whether the figures given for one cost contradict each other. ``claims``: the figures
    for all of it; ``maybe``: those that can be for all of it too; ``parts``: those for a part
    of it; ``loose``: those that no option can be told from; ``inside``: those that it is said to
    include, whether it is called the total or not.

    Another figure for all of it contradicts it whichever is larger; a part does only when it
    does not fit in it. Only amounts in one currency that are each paid once are compared.
    Several parts are only checked for not fitting in the total together: what they come to is
    no cost, is not shown and is used for nothing else."""

    if not claims or len({c.currency for c in claims}) > 1:
        return ()
    whole = min(claims, key=lambda c: c.value)
    out = []
    if others := [c for c in _once(claims, whole.currency) if c.value != whole.value]:
        out.append(_Clash("figures", whole, tuple(others)))
    total = any(_total(c.label) for c in claims)
    if total or inside:
        held = _once([*(parts if total else ()), *(inside or ())], whole.currency)
        if more := [p for p in held if p.value > whole.value]:
            out.append(_Clash("part", whole, tuple(more)))
        elif len(held) > 1 and sum(p.value for p in held) > whole.value:
            out.append(_Clash("parts", whole, tuple(held)))
    if total:
        rivals = [m for m in _once(maybe, whole.currency) if m.value != whole.value]
        rivals += [p for p in _once(loose, whole.currency) if p.value > whole.value]
        if not out and rivals:
            larger = all(r.value > whole.value for r in rivals)
            out.append(_Clash("unsure" if larger else "differ", whole, tuple(rivals)))
    return tuple(out)


@dataclass
class _OptionCost:
    """What the figures given for one option, or for the one step, show about its cost."""

    value: calc.Input | None = None  # the figure named after the option itself
    whole: bool = False  # it is shown to be the option's whole cost
    least: calc.Input | None = None  # the largest amount that is certainly spent on it
    parts: tuple[str, ...] = ()  # the names of those not shown to be its whole cost
    claims: tuple[calc.Input, ...] = ()  # the figures given for all of it
    inside: tuple[calc.Input, ...] = ()  # those given for a part of it, or that may be one
    clashes: tuple[_Clash, ...] = ()  # why they cannot all be right
    rivals: tuple[str, ...] = ()  # figures that can be for all of it, except the lowest
    document: bool = False  # read from a document, not given by the employee
    changed: str | None = None  # the part that a what-if changed after its total was given

    def sure(self) -> bool:
        return _sure(self.clashes)

    def unsettled(self) -> str:
        """What is asked for (``render.missing``) while the figures cannot all be right."""

        return "cost_conflict" if self.sure() else "cost_unsure"

    def figures(self) -> str:
        """The figures that contradict each other, for the question that settles them."""

        shown = map(_shown, self.disputed())
        return ", ".join(f"{label} {amount}".strip() for label, amount in shown)

    def disputed(self) -> tuple[calc.Input, ...]:
        return tuple(dict.fromkeys(i for c in self.clashes for i in (c.whole, *c.others)))


# A total for one year is not the total ("Total cost in 2027").
_DATED = re.compile(r"\b(?:19|20)\d\d\b|\bq[1-4]\b|\bh[12]\b|\byear \w+\b")


def _dated(a: Assumption) -> bool:
    return bool(_DATED.search(plain(a.label)))


def _for_all_of(a: Assumption, name: str) -> bool:
    """Whether a figure says what all of ``name`` costs, called the total or not."""

    return a.role == "cost" and not _rate(a) and _names_all_of(a.label, name)


def _describes_all_of(a: Assumption, name: str) -> bool:
    """Whether a figure is for a described ``name`` ("contractor's depot cost"), and not for
    something of it ("depot walls")."""

    return (
        a.role == "cost" and not _rate(a) and not _is_part(a.label, name) and named(a.label, name)
    )


def _claims(
    given: list[Assumption], loose: list[Assumption], name: str
) -> tuple[list[Assumption], list[Assumption]]:
    """(the figures given for all of ``name``, those that can be for all of it too). What a
    figure is for is read from its name, before the amounts are compared: "depot cost" says
    what the depot costs just as "total depot cost" does, whichever is larger."""

    named = [a for a in given if _for_all_of(a, name)]
    totals = [a for a in named if _total(a.label)]
    undated = [a for a in totals if not _dated(a)]
    main = undated or (
        totals if len({tuple(_DATED.findall(plain(a.label))) for a in totals}) == 1 else []
    )
    if totals and not main:
        return [], []
    held = sorted(_tokens(name))

    def in_name(word: str) -> str:
        return next((h for h in held if h == word or same_word(h, word)), word)

    which = {in_name(w) for w in identifiers(name)}

    def thing(a: Assumption) -> set[str]:
        return {in_name(w) for w in _tokens(_which_figure(_about(a.label)))} - which

    if not main:
        # "The builder quoted EUR 300,000" does not say that it is for everything.
        named = [a for a in named if not plain(a.label).endswith(" quoted")]
        alike = len({frozenset(thing(a)) for a in named}) == 1
        same = len({a.value for a in named}) == 1
        return (named if alike and (same or _named_cost(named[0].label)) else []), []
    more = [a for a in named if a not in main and not _dated(a)]
    # The lines of a list that come to its total are what it consists of.
    lines = {(plain(a.label), a.value): a for a in (*given, *loose) if a not in totals}
    paid = [a for a in lines.values() if a.role in ("cost", "part", "extra") and not _rate(a)]
    if len(paid) > 1 and {sum(a.value for a in paid)} == {a.value for a in main}:
        return main, []
    things = [thing(a) for a in main]
    sure = [a for a in more if _named_cost(a.label) and thing(a) in things]
    maybe = [
        a
        for a in (*given, *loose)
        if not (a in main or a in sure or _dated(a))
        and (_for_all_of(a, name) or _describes_all_of(a, name))
    ]
    return [*main, *sure], maybe


def _cost_of(
    name: str,
    given: list[Assumption],
    loose: list[Assumption],
    left_open: bool,
    unclear: list[Assumption] | None = None,
    inside: list[Assumption] | None = None,
) -> _OptionCost:
    """What the employee's own amounts show about the cost of ``name``. ``loose``: those that
    no single option can be told from; ``unclear``: those of them that may be for ``name``
    under another name; ``inside``: those that its price is said to include.

    One figure is the whole cost only when it is called the total, or when it is the only one
    given, is named after nothing but ``name`` and no other cost was given that may come on
    top; never when it is only the best case, and never while another figure contradicts it.
    Nothing is added up: what is not shown to be whole stays unknown, and is asked for."""

    # What has to be paid as well is no other figure for ``name``.
    besides = {a.id for a in (*given, *loose) if a.said == "needed"}
    claims, maybe = _claims(
        [a for a in given if a.id not in besides], [a for a in loose if a.id not in besides], name
    )
    maybe += [a for a in unclear or [] if a not in maybe and a.role == "cost" and not _rate(a)]
    held = {a.id for a in (*claims, *maybe)}
    rest = [a for a in given if a.id not in {c.id for c in claims}]

    def paid_once(rows: list[Assumption]) -> list[calc.Input]:
        return [_input(a) for a in rows if a.role in ("cost", "part") and not _rate(a)]

    # An amount that was given no name can be another figure for the total.
    nameless = [
        a for a in (*rest, *loose) if a.id not in held and not _named_cost(a.label) and not _rate(a)
    ]
    parts = paid_once([a for a in rest if a.id not in held | besides and a not in nameless])
    others = [
        *(_input(a) for a in nameless),
        *paid_once([a for a in loose if a.id not in held | besides and a not in nameless]),
        *(_input(a) for a in (*loose, *rest) if amounts.roof_or_limit(a.label)),
    ]
    figures, possible = [_input(a) for a in claims], [_input(a) for a in maybe]
    held_in = [_input(a) for a in inside or [] if not _rate(a)]
    clashes = _clashes(figures, possible, parts, others, held_in)
    one = bool(claims) and not clashes and len({(a.value, a.currency) for a in claims}) == 1
    total = any(_total(a.label) for a in claims)
    more = bool(besides) or any(a.role == "extra" for a in (*rest, *loose))
    bound = any(ONE_SIDED.search(plain(a.label)) for a in claims)
    whole = one and not (left_open or more or bound) and (total or not (rest or loose))
    # Of several figures that can each be for all of it, only the lowest is certainly spent.
    alike = [
        a
        for a in rest
        if a.role in ("cost", "part")
        and (_named_cost(a.label) or _total(a.label))
        and (_names_all_of(a.label, name) or (_total(a.label) and not _is_part(a.label, name)))
    ]
    either = [a for a in maybe if a not in alike] if clashes else []
    figures_for_all = [a for a in (*claims, *alike, *either) if not _rate(a)]
    sure = min(figures_for_all, key=lambda a: a.value, default=None)
    spent = [a for a in given if a.role != "unclear" and not _rate(a) and a not in figures_for_all]
    if sure is not None and (clashes or not spent or sure.value > max(a.value for a in spent)):
        least: Assumption | None = sure
    else:
        least = max(spent, key=lambda a: a.value, default=None)
    unsure = [a for a in given if a not in claims and not _for_all_of(a, name)] or (
        [] if loose or left_open else given
    )
    return _OptionCost(
        value=figures[0] if one else None,
        whole=whole,
        least=_input(least) if least else None,
        parts=() if whole else tuple(dict.fromkeys(a.label for a in unsure)),
        claims=tuple(figures),
        inside=(*parts, *possible, *others, *held_in),
        clashes=clashes,
        rivals=tuple(a.id for a in figures_for_all if a is not sure)
        + tuple(a.id for a in (*rest, *loose) if claims and not _named_cost(a.label)),
    )


@dataclass
class _StepCost:
    """One amount given for a single step."""

    label: str
    cost: calc.Input
    whole: bool  # it is shown to be the whole cost of the step
    known: bool  # it is said to be a cost, paid once: it can be over a budget
    lowest: bool = False  # the lowest of the figures given for the whole cost


def _step_costs(frame: Frame, options: list[str]) -> tuple[list[_StepCost], _OptionCost]:
    """What the employee gave when there is nothing to choose between: each amount once, and
    what they show together. When a choice was asked for, no figure is the cost of a step."""

    if options:
        return [], _OptionCost()
    costs = _costs(frame)
    given = costs.own
    own = _cost_of(
        main_question(frame.question),
        given,
        costs.doubtful(),
        frame.left_open,
        costs.unclear,
        costs.inside,
    )
    claims = {c.ref for c in own.claims}
    out: list[_StepCost] = []
    seen: set[tuple[str, Decimal, str | None]] = set()
    for a in given:
        if (key := (plain(a.label), a.value, a.currency)) in seen or (
            own.whole and a.id in claims and any(c.whole for c in out)
        ):
            continue
        seen.add(key)
        lowest = bool(own.clashes) and own.least is not None and a.id == own.least.ref
        settled = lowest or (own.whole and a.id in claims) or a.id not in own.rivals
        known = a.role != "unclear" and not _rate(a) and settled
        whole = own.whole and a.id in claims and frame.operation != "choice"
        out.append(_StepCost(a.label, _input(a), whole, known, lowest))
    return out, own


@dataclass
class _Given:
    """The employee's costs, by the option each one is about."""

    options: dict[str, _OptionCost] = field(default_factory=dict)
    loose: tuple[str, ...] = ()  # costs no single option can be told from
    rates: tuple[str, ...] = ()  # the same, for amounts paid per month, per hire ...
    homes: dict[str, str] = field(default_factory=dict)  # the option of each figure that has one
    open: bool = False  # the employee says that something is not in the costs given


def _is_about(a: Assumption, name: str, given: list[Assumption]) -> bool:
    """Whether a cost shares a word with ``name`` and does not name another one of its kind:
    "Cairo depot" is not about "open the Aswan depot"."""

    return bool(_shared(a.label, name)) and (
        about(a.label, name, [g.label for g in given if g is not a]) == "asked"
    )


def _placed(priced: list[Assumption], names: list[str]) -> dict[str, str]:
    """Which alternative each costed assumption names, at most one each way. A word shared by
    several labels ("expansion") counts less than one only this label has ("phased"). A label
    with no word in common is read by its plain meaning ("Full plan" -> "proceed as
    planned"). A figure that names no alternative stays the employee's figure; it never
    becomes one (``_labelled_options``)."""

    seen: dict[str, int] = {}
    for a in priced:
        for w in _tokens(_about(a.label)):
            seen[w] = seen.get(w, 0) + 1
    pairs = []
    for a in priced:
        for name in names:
            if _is_about(a, name, priced):
                score = sum(1 / seen[w] for w in _shared(a.label, name))
                pairs.append((score, a.id, name))
    pairs.sort(key=lambda p: -p[0])
    taken = {a.id: n for a in priced for n in names if plain(a.label) == plain(n)}
    used = set(taken.values())
    # "Original plan" is an earlier figure for the option "revised plan", not another option.
    for a in priced:
        same = [n for n in names if a.id not in taken and revisions([a.label, n])]
        if len(same) == 1 and same[0] in used:
            taken[a.id] = same[0]
    for _score, aid, name in pairs:
        if aid in taken or name in used:
            continue
        taken[aid] = name
        used.add(name)
    for a in priced:
        if a.id in taken or _negated(a.label):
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
    return taken


def _given_costs(frame: Frame, names: list[str]) -> _Given:
    """The employee's own amounts, by the alternative each one is about, and what they show
    about its cost (``_cost_of``)."""

    costs = _costs(frame)
    supplied = costs.own
    taken = _placed(_priced(frame), names)
    rows: dict[str, list[Assumption]] = {}
    homes: dict[str, str] = {}
    loose: list[Assumption] = []
    for a in supplied:
        near = [n for n in names if _is_about(a, n, supplied)]
        # "Training centre cost" shares a word with "rent a call centre", and names the other.
        near = [n for n in near if len(near) > 1 and _names_all_of(a.label, n)] or near
        name = taken.get(a.id) or (
            near[0] if len(near) == 1 and (a.role != "unclear" or _named_cost(a.label)) else None
        )
        if name is not None:
            rows.setdefault(name, []).append(a)
            homes[a.id] = name
        elif not (near and _negated(a.label)):
            loose.append(a)
    # A cost that only some prices are said to include can come on top of the others.
    beyond = {a.id: [n for n in names if a.of and n not in a.of] for a in costs.inside}
    loose += [*costs.doubtful(), *(a for a in costs.inside if beyond[a.id])]
    # "Which depot, Aswan or Cairo?": "Aswan depot" is named after all of the option "Aswan".
    kind = asked_for(frame.question)
    # A total written in another language than every option can be the total of any of them.
    unread = any(
        _total(a.label) and not any(_arabic(a.label) == _arabic(n) for n in names) for a in loose
    )
    left_open = frame.left_open or unread
    # "Refrigerated depot" may be for the option about a depot, and is not for the lease.
    near_by = {a.id: [n for n in names if _shared(a.label, n)] for a in costs.unclear}
    near_by |= {a.id: list(a.of) for a in loose if a.said == "needed"} | beyond

    def settle(name: str, given: list[Assumption]) -> _OptionCost:
        open_to = [a for a in loose if not near_by.get(a.id) or name in near_by[a.id]]
        unclear = [a for a in costs.unclear if a in open_to]
        inside = [a for a in costs.inside if name not in beyond[a.id]]
        return _cost_of(f"{name} {kind}".strip(), given, open_to, left_open, unclear, inside)

    return _Given(
        options={n: settle(n, given) for n, given in rows.items()},
        loose=tuple(a.label for a in loose if not _rate(a)),
        rates=tuple(a.label for a in loose if _rate(a)),
        homes=homes,
        open=left_open and bool(supplied or loose),
    )


def _unsure_owners(frame: Frame, names: list[str], given: _Given) -> list[Assumption]:
    """The figures that the employee's own words give to another option than the English reading
    of them does (``owners``), and the supposed changes of such a figure."""

    if not frame.typed or len(names) < 2:
        return []
    costs, by_name = _costs(frame), {n: i for i, n in enumerate(names)}
    figures = []
    for a in (*costs.own, *frame.changes()):
        home = by_name.get(given.homes.get(a.id, ""))
        if a.change is not None:
            home = place(a.label, names)
        amount = (a.value, a.unit, a.currency, a.change)
        figures.append(Figure(a.id, amount, a.label, a.wrote, home, a.id in costs.misnamed))
    labels = {a.label for a in costs.own}
    apart = disagree(
        figures, names, frame.question, frame.typed, costs=all(n in labels for n in names)
    )
    return [a for a in frame.assumptions if a.id in apart]


def _own_name(frame: Frame, option: OptionDraft, names: list[str]) -> str:
    """What the employee called an option in Arabic, when nothing shows that its English name
    means the same: whoever reads the English can then see which one it is."""

    ref = option.cost.ref if option.cost else None
    own = next((a.own for a in frame.money_assumptions() if a.id == ref), "")
    others = [n for n in names if n != option.name]
    known = _arabic(option.name) or recognised(own, option.name, others)
    return "" if known or guard.figures(own) or "«" in own else own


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


def _negated(label: str) -> bool:
    """A cost of not doing something ("Without the expansion"). "Depot without equipment" is
    a cost of the depot, and not all of it."""

    return bool(_NEGATED_OPTION.match(label.strip()))


def _concepts(text: str) -> set[str]:
    lowered = text.lower()
    return {k for k, words in _CONCEPTS.items() if any(w in lowered for w in words)}


def _estimate_costs(
    names: list[str], estimates: list[calc.Input], question: str = ""
) -> tuple[dict[str, _OptionCost], list[tuple[str, _OptionCost]]]:
    """What the plans priced in the documents show about each option (``Current plan`` ->
    ``Proceed as planned``), and the plans that match none. A plan is matched to one option,
    by its name, its plain meaning, then shared words; one that matches several equally is not
    used. Two figures for the same thing contradict each other, whichever was read first."""

    open_names = [n for n in names if not _NEGATED_OPTION.search(n)]
    labels, asked_about = [e.label for e in estimates], " ; ".join((question, *names))
    near: dict[str, list[tuple[float, calc.Input]]] = {}
    alone: dict[str, list[calc.Input]] = {}
    for est in estimates:
        concepts = _concepts(est.label)
        # What a document says another depot costs prices neither this one nor a new option.
        whose = about(est.label, asked_about, labels)
        if (
            _NEGATED_OPTION.search(est.label)
            or whose == "other"
            or (whose == "unclear" and not reads_as_plan(est.label))
        ):
            continue
        scored = [
            (len(concepts & _concepts(n)) - len(_concepts(n) - concepts) / 2, n)
            for n in open_names
            if concepts & _concepts(n)
        ]
        if hits := [n for n in open_names if plain(n) == plain(est.label)]:
            strength = 9.0
        elif scored:
            strength = max(score for score, _ in scored)
            hits = [n for score, n in scored if score == strength]
        else:
            hits = [
                n
                for n in open_names
                if _words(est.label) & _words(n) and about(est.label, n, labels) == "asked"
            ]
            strength = -8.0 if hits and _names_all_of(est.label, hits[0]) else -9.0
        if len(hits) == 1:
            near.setdefault(hits[0], []).append((strength, est))
        elif not hits and not any(
            _NEGATED_OPTION.search(n) and concepts & _concepts(n) for n in names
        ):
            alone.setdefault(plain(est.label), []).append(est)
    asked = _tokens(question)
    found = {}
    for name, rows in near.items():
        best = max(score for score, _ in rows)
        for score, est in rows:
            if score < best:
                alone.setdefault(plain(est.label), []).append(est)
        used = [est for score, est in rows if score == best]
        # "Revised plan" beside "original plan" is another figure for the same option.
        for label, others in list(alone.items()):
            if any(revisions([est.label, label], listed=_offered(est)) for est in used):
                used += others
                del alone[label]
        found[name] = _read_cost(used, name, asked)
    more = [(rows[0].label, _read_cost(rows, rows[0].label, asked)) for rows in alone.values()]
    return found, more


def _offered(estimate: calc.Input) -> bool:
    """Whether a document lists it as an option, not only as the total of a column."""

    return bool(getattr(estimate, "compared", True))


def _listed(cost: _OptionCost) -> bool:
    return all(_offered(c) for c in cost.claims)


def _read_cost(rows: list[calc.Input], name: str, asked: set[str]) -> _OptionCost:
    """The cost a document gives for ``name``. A row about something of its own ("depot
    walls" for the depot) is not shown to be all of it."""

    clashes = _clashes(rows, [], [], [])  # every row is a figure for all of it
    held = _tokens(name) | asked
    whole = all(
        not _is_part(r.label, name)
        and not [w for w in _own_words(r.label) if not any(same_word(w, h) for h in held)]
        for r in rows
    )
    one = not clashes and len({(r.value, r.currency) for r in rows}) == 1
    return _OptionCost(
        value=rows[0] if one and whole else None,
        whole=one and whole,
        least=clashes[0].whole if clashes else rows[0] if one else None,
        parts=() if whole else tuple(dict.fromkeys(r.label for r in rows)),
        claims=tuple(rows),
        clashes=clashes,
        document=True,
    )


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
    facts = facts[:8] + [Stmt(s.text, "verified_fact", [s.evidence_id], ar=s.ar) for s in sales]
    risks = [Stmt(i.shown, "verified_fact", [i.id]) for i in items if _RISK.search(i.shown)][:4]
    missing = _Missing()
    if "sales_reports" in frame.evidence and not frame.gaps and not sales:
        missing.add("sales")
    # Why something comes first in an order of past sales is answered by its sales.
    causal = frame.operation != "ranking" and (
        frame.operation == "explanation" or bool({"advice", "explanation"} & set(frame.also))
    )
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
        passages=tuple(items),
        verified=tuple(
            dict.fromkeys(
                shown
                for s in sales
                for shown in (
                    *(calc.show(value, "money", currency) for value, currency in s.values.values()),
                    *s.amounts,
                )
            )
        ),
    )


# What a column or a single figure of a table is called; none of these is a plan to choose.
_NOT_AN_OPTION = cue(
    r"amounts?|values?|totals?|costs?|budget(?:ed)?|actuals?|forecast|estimated?|expected|"
    r"variance|differences?|remaining|spent|approved|proposed|previous|revised|notes?|"
    r"(?:19|20)\d\d|q[1-4]|h[12]|jan\w*|feb\w*|mar(?:ch)?|apr\w*|may|june?|july?|aug\w*|"
    r"sep\w*|oct\w*|nov\w*|dec\w*|years?|months?|quarters?",
    "مبلغ", "قيمه", "اجمالي", "تكلفه", "ميزانيه", "فعلي", "متوقع", "فرق", "متبقي",
)  # fmt: skip


_WORD = re.compile(r"[^\W\d_]{2,}")


def _compared(labels: list[str]) -> list[str]:
    """The labels of a cost table that name something to choose."""

    return [
        n
        for n in labels
        if _WORD.search(_NOT_AN_OPTION.sub(" ", plain(n))) and not amounts.PART.search(plain(n))
    ]


@dataclass
class _StepDraft(OptionDraft):
    """One amount given for a single step, checked like a cost and never an option."""

    whole: bool = False
    known: bool = True
    lowest: bool = False  # the lowest of contradictory figures for the whole cost

    @property
    def title(self) -> str:
        """Its name, or the amount itself when the employee gave it none."""

        if _named_cost(self.name) or self.cost is None:
            return self.name
        return self.cost.money()


def _ask_which(names: list[str], owed: list[str] | None) -> render.Pair:
    """What is asked about options that are not compared: what a commitment to some of them still
    costs, or how many of them are needed."""

    if owed is None:
        return render.only_one_or_all(names)
    # "Choose the safety plan" is shown by the name of its cost, like the others.
    shown = [next((n for n in names if plain(n) in plain(o)), o) for o in owed]
    return render.already_owed(names, shown)


def _step_answer(
    parts: list[_StepDraft],
    own: _OptionCost,
    choice: BudgetChoice,
    calcs: list[calc.Calculation],
    asks_choice: bool,
    joint: list[str],
    in_doubt: list[str],
    owed: list[str] | None,
) -> tuple[Action, tuple[render.Pair, ...], tuple[str, ...]]:
    """What the costs of one step show about it: over the budget, within it, or not known
    because only parts were given or the figures contradict each other. Nothing is preferred,
    since nothing is compared. When a choice was asked for, the costs do not show what its
    options are, and that is said instead. ``joint``: those said to be needed together;
    ``in_doubt``: the options named, of which more than one may be needed; ``owed``: those that
    something may already be owed for, none when it is not said for which."""

    results = {c.id: c for c in calcs}
    over = [(p, results[p.reason_calc]) for p in parts if p.feasibility == "infeasible"
            and p.reason_calc]  # fmt: skip
    fits = [(p, results[p.reason_calc]) for p in parts if p.feasibility == "feasible"
            and p.reason_calc]  # fmt: skip
    # A total settles it; a part beside it adds nothing.
    over = [(p, c) for p, c in over if p.whole or p.lowest] or over
    names = [p.name for p in parts if _named_cost(p.name)]
    open_leads: tuple[render.Pair, ...] = ()
    if own.clashes:
        open_leads = (*(c.said() for c in own.clashes), render.disputed(None, sure=own.sure()))
    if asks_choice:
        if len(joint) > 1:
            said = render.needed_together(joint)
        elif in_doubt:
            said = _ask_which(names if len(names) > 1 else in_doubt, owed)
        else:
            said = render.not_options(names)
        open_leads = (*open_leads, said)
    in_parts = render.parts_of_one(names, len(parts)) if parts else render.step_not_priced()
    leads: tuple[render.Pair, ...]
    if choice.kind is None:
        leads = open_leads or (() if any(p.whole for p in parts) else (in_parts,))
        return "unbudgeted", (*leads, render.no_limit(choice.conflict)), ()

    def step(p: _StepDraft) -> str:
        return "" if p.whole and not _named_cost(p.name) else p.title

    def beyond(p: _StepDraft, c: calc.Calculation) -> render.Pair:
        assert choice.kind is not None  # noqa: S101 - checked above
        if asks_choice:
            return render.option_over(p.title, choice.kind, c.shown())
        if p.lowest:
            return render.over_lowest(choice.kind, c.shown())
        return render.over_alone(step(p), choice.kind, c.shown(), p.whole)

    if over:
        leads = (*(beyond(p, c) for p, c in over), *open_leads)
        action: Action = "facts_only" if asks_choice else "replan"
        return action, leads, tuple(c.id for _, c in over)
    if fits:
        leads = tuple(render.fits_alone(step(p), choice.kind, c.shown()) for p, c in fits)
        return "facts_only", leads, tuple(c.id for _, c in fits)
    return "facts_only", open_leads or (in_parts,), ()


def _option(name: str, given: _Given) -> OptionDraft:
    """An option with its cost. A cost that no option can be told from may come on top of
    any of them, so then only a total is complete; a rate is background to the whole plans a
    document costs, and not to the employee's own figures."""

    own = given.options.get(name)
    option = OptionDraft(name, own.value if own else None, defer=bool(_DEFER.search(name)))
    if own is not None:
        option.complete, option.least = own.whole, own.least
    if (given.loose or given.open) and (own is None or own.document):
        option.complete = False
    return option


def _check_incomplete(
    option: OptionDraft, given: _Given, budget: calc.Input | None, calcs: list[calc.Calculation]
) -> None:
    """An option whose cost is not known to be complete. It is over the budget when what is
    certainly spent on it already is; it is never shown to fit."""

    own = given.options.get(option.name) or _OptionCost()

    def over(cost: calc.Input) -> calc.Calculation | None:
        try:
            v = calc.variance(f"k{len(calcs) + 1}", cost, budget) if budget is not None else None
        except calc.CurrencyMismatch:
            return None
        return v if v is not None and v.kind == "budget_variance" else None

    def said(v: calc.Calculation) -> None:
        calcs.append(v)
        option.tradeoffs.append(
            Stmt(v.label, "calculated", list(v.refs), [v.id], ar=render.calc_ar(v))
        )

    if option.least is not None and (v := over(option.least)):
        said(v)
        option.cost, option.feasibility = option.least, "infeasible"
        option.reason, option.reason_calc = v.label, v.id
    if own.clashes:
        for c in own.clashes:
            option.tradeoffs.append(_stmt(c.said(), "rule_judgment"))
        # A part that is over the budget by itself is known, although the cost is not.
        known = {i.ref for k in calcs for i in k.inputs}
        parts = [
            i for c in own.clashes if c.kind == "part" for i in c.others if i.ref not in own.rivals
        ]
        for part in parts if option.feasibility == "unknown" and own.changed is None else ():
            if part.ref not in known and (v := over(part)):
                said(v)
        return
    if own.changed is not None:
        option.tradeoffs.append(_stmt(render.changed_part(own.changed), "rule_judgment"))
        return
    labels = [n for n in own.parts if _named_cost(n)]
    mine = option.name in given.options and not own.document
    loose = [n for n in (*given.loose, *(given.rates if mine else ())) if _named_cost(n)]
    pair = render.not_complete(labels, loose, over=option.feasibility == "infeasible")
    option.tradeoffs.append(_stmt(pair, "rule_judgment"))


def _incomplete_answer(
    fits: list[OptionDraft],
    over: list[OptionDraft],
    incomplete: list[OptionDraft],
    given: _Given,
    choice: BudgetChoice,
    calcs: list[calc.Calculation],
) -> tuple[tuple[render.Pair, ...], tuple[str, ...]]:
    """What is known when the cost of some options is not complete: no preference, not even
    for the only one shown to fit, because another may cost less."""

    results = {c.id: c for c in calcs}
    basis = [o.reason_calc for o in (*fits, *over) if o.reason_calc]
    leads = []
    if choice.kind is not None:
        leads += [render.option_fits(o.name, choice.kind) for o in fits]
        leads += [
            render.option_over(o.name, choice.kind, results[o.reason_calc].shown())
            for o in over
            if o.reason_calc
        ]
    open_costs = []
    for o in incomplete:
        clashes = given.options[o.name].clashes if o.name in given.options else ()
        if not clashes:
            open_costs.append(o.name)
            continue
        leads += [c.said() for c in clashes]
        rivals = given.options[o.name].rivals if clashes else ()
        parts = {
            i.ref: i.label
            for c in clashes
            if c.kind == "part"
            for i in c.others
            if i.ref not in rivals
        }
        for v in calcs:
            if choice.kind and v.kind == "budget_variance" and v.inputs[0].ref in parts:
                label = parts.pop(v.inputs[0].ref)
                leads.append(render.part_over(label, choice.kind, v.shown()))
                basis.append(v.id)
        leads.append(render.disputed(o.name, sure=_sure(clashes)))
    if open_costs:
        leads.append(render.cost_not_complete(open_costs))
    return tuple(dict.fromkeys(leads)), tuple(basis) if choice.kind is not None else ()


def _names_change(change: str, label: str) -> bool:
    """Whether a what-if ("construction costs rise by 10%") is about what ``label`` names."""

    asked, held = _tokens(_about(change)), _tokens(_low(label))
    return bool(asked) and all(any(same_word(w, h) for h in held) for w in asked)


def _what_if(
    change: str,
    percent: Decimal,
    options: list[OptionDraft],
    parts: list[_StepDraft],
    given: _Given,
    step: _OptionCost,
    calcs: list[calc.Calculation],
) -> bool:
    """Apply a supposed change of the costs to those it is about. False when it is about none.

    A total that was given before one of its parts changed is no longer the complete cost: it
    is not worked out again, since nothing is added up. Figures that contradict each other are
    not worked out either; if costs fall, they no longer show that the budget is exceeded."""

    def after(cost: calc.Input, name: str) -> calc.Input:
        cid = f"k{len(calcs) + 1}"
        out = calc.scaled(cid, cost, percent, f"{name} after the change")
        calcs.append(out)
        return calc.Input(f"{name} (changed)", out.result, "money", cost.currency, out.id)

    def settled(option: OptionDraft) -> bool:
        own = held.get(option.name)
        if not (step.clashes if isinstance(option, _StepDraft) else own and own.clashes):
            return True
        if isinstance(option, _StepDraft):
            option.known = option.known and rises
        elif own and not rises:
            option.least, own.changed = None, change
        return False

    rises = percent > 0
    held = {o.name: given.options[o.name] for o in options if o.name in given.options}
    # A part of what an option costs.
    inner = {
        i: None
        for name, own in held.items()
        if not _names_change(change, name)
        for i in own.inside
        if _names_change(change, i.label)
    }
    for old in inner:
        owners = [o for o in options if o.name in held and old in held[o.name].inside]
        owners = [o for o in owners if settled(o)]
        new = after(old, old.label) if owners else old
        for option in owners:
            before = [i for i in (option.least,) if i and i != old and rises]
            option.least = max([new, *before], key=lambda i: i.value)
            option.complete, option.cost = False, None
            held[option.name].changed = old.label
    if inner:
        return True
    every: list[OptionDraft] = [*options, *parts]
    named: list[OptionDraft] = [p for p in parts if p.cost and _names_change(change, p.name)]
    named = named or [o for o in every if _words(change) & _words(o.name)]
    hit = named or (every if "cost" in change else [])
    for option in hit:
        if not settled(option):
            continue
        if option.cost is not None:
            option.cost = option.least = after(option.cost, option.name)
        elif option.least is not None:
            # What is certainly spent on an option whose complete cost is not known.
            held[option.name].changed = option.least.label
            option.least = after(option.least, option.least.label)
    for part in parts if named else ():
        # The total of a step when only a part of it changes, or when it falls below one.
        others = [p.cost.value for p in parts if p is not part and p.known and p.cost]
        below = part.cost is not None and part.cost.value < max(others, default=Decimal(0))
        if part.whole and (part not in hit or below):
            part.whole, part.known = False, rises and part not in hit
    for option in options if named else ():
        cost = option.cost if option in hit else None
        if cost and any(i.value > cost.value for i in held[option.name].inside):
            option.complete, option.cost = False, None
    return any(o.cost or o.least or not settled(o) for o in hit)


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
    facts += [Stmt(s.text, "verified_fact", [s.evidence_id], ar=s.ar) for s in sales]
    risks = [Stmt(i.shown, "verified_fact", [i.id]) for i in items if _RISK.search(i.shown)][:4]
    missing = _Missing()
    next_steps: list[Stmt] = []
    counter: list[Stmt] = []
    reconsider: list[Stmt] = []
    scenarios: list[Stmt] = []
    notes: list[str] = []
    found_conflicts: list[Conflict] = []

    # -- options, costs and the budget --------------------------------------------------------
    named = _named_options(frame)
    choice_read = Choice(named) if named else _labelled_options(frame)
    in_doubt: list[str] = []  # options named, of which more than one may be needed
    owed: list[str] | None = None  # those with a commitment that another one may not end
    if len(choice_read.names) > 1 or choice_read.unclear:
        could_be = choice_read.names or [a.label for a in _priced(frame) if a.role == "cost"]
        owed = _committed(frame, could_be)
        if (owed is not None and (choice_read.names or len(owed) < len(could_be))) or (
            choice_read.names and _in_doubt(frame, choice_read.names)
        ):
            in_doubt, choice_read = could_be, Choice([], unclear=True)
    names = choice_read.names
    listed_need: list[str] = []
    # Costs that could themselves be the options are not read as coming besides them.
    unnamed = choice_read.unclear or (frame.operation == "choice" and frame.money_assumptions())
    if frame.budgeted and (names or not unnamed):
        frame, listed_need = _beside(frame, names, estimates or [])
    supplied = _costs(frame)
    besides = [a for a in supplied.own if a.said == "needed"]
    given = _given_costs(frame, names)
    given.open = given.open or bool(listed_need) or (frame.left_open and bool(names))
    # An amount whose option is in doubt says nothing about any of them, and neither does a
    # document that names one of them.
    unsure = _unsure_owners(frame, names, given)
    if unsure:
        choice_read, names, given, estimates = Choice([]), [], _Given(), None
    if estimates and frame.budgeted:
        found, more = _estimate_costs(names, estimates, main_question(frame.question))
        for name, cost in found.items():
            mine = given.options.setdefault(name, cost)
            # What the employee gave is never replaced by a document's figure; a difference
            # between the two is said.
            if mine.value and cost.value and mine.value.currency == cost.value.currency:
                yours, theirs = mine.value.money(), cost.value.money()
                if yours != theirs:
                    pair = render.document_differs(name, yours, cost.value.label, theirs)
                    ids = (cost.value.ref,) if cost.value.ref else ()
                    found_conflicts.append(Conflict("value", pair[0], ids, ar=pair[1]))
        # The plans of a document become options only when the question leaves the cost open:
        # a decision that comes with costs of its own is checked on those.
        # The totals of a cost table are plans only when they are named as plans.
        plans = _compared(
            [n for n, cost in more if n not in names and (reads_as_plan(n) or _listed(cost))]
        )
        # "Best case" and "worst case" are two estimates of one plan, and so are "original plan"
        # and "revised plan", unless the document itself lists them as options.
        if revisions(plans, listed=all(_listed(cost) for n, cost in more if n in plans)):
            plans = []
        listed_owed = _committed(frame, plans) if len(plans) > 1 else None
        if listed_owed is not None:
            in_doubt, owed = in_doubt or plans, listed_owed if owed is None else owed
        held = [*_joint(frame, plans), *listed_need]
        plans = [n for n in plans if n not in held]
        # Their names show no more than those of costs that the employee gives.
        explicit = all(
            getattr(c, "explicit", True) for n, cost in more if n in plans for c in cost.claims
        )
        if listed_owed is not None:
            plans = []
        elif explicit and len(plans) > 1 and _in_doubt(frame, plans):
            in_doubt, plans = in_doubt or plans, []
        elif not explicit and _told(frame, plans).kind == "other":
            plans = []
        own_costs = any(a not in besides for a in (*supplied.own, *supplied.doubtful()))
        if not own_costs and (names or len(plans) >= 2):
            given.open = given.open or bool(held)  # what else is needed has a cost too
            given.options.update({n: cost for n, cost in more if n in plans})
            names += plans
    options = [_option(n, given) for n in names]
    # A single step's own costs are checked against the budget, never against each other.
    step, own_step = ([], _OptionCost()) if unsure else _step_costs(frame, names)
    parts = [
        _StepDraft(c.label, c.cost, whole=c.whole, known=c.known, lowest=c.lowest) for c in step
    ]
    if names:  # what has to be paid with any option can be over the budget by itself
        parts = [_StepDraft(a.label, _input(a), known=not _rate(a)) for a in besides if not a.of]

    choice = choose_budget(frame, items, today) if frame.budgeted else BudgetChoice()
    notes += choice.notes
    found_conflicts += choice.conflicts
    budget, hypothetical = choice.binding, choice.hypothetical
    for change in () if unsure else frame.changes():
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
        if not _what_if(what, sign * change.value, options, parts, given, own_step, calcs):
            missing.add("change_target", name=f"{change.value.normalize():f}")

    if besides and frame.budgeted:
        figures = [f"{label} ({amount})" for label, amount in map(_shown, map(_input, besides))]
        missing.add("as_well", figures=", ".join(figures))

    # -- hard constraints first: three-state feasibility -------------------------------------
    for option in options:
        if not option.complete:
            _check_incomplete(option, given, budget if choice.kind else None, calcs)
            own = given.options.get(option.name)
            if own and own.clashes and frame.budgeted:
                missing.add(own.unsettled(), name=option.name, figures=own.figures())
            if option.feasibility == "infeasible" and choice.kind and option.reason_calc:
                over_by = next(c for c in calcs if c.id == option.reason_calc)
                pair = render.over_counter(option.name, choice.kind, over_by.shown())
                counter.append(_stmt(pair, "calculated", list(over_by.refs), [over_by.id]))
            elif frame.budgeted and not (own and own.clashes):
                missing.add("whole_cost", name=option.name)
            continue
        if option.cost is None and not frame.budgeted:
            # A word every option has ("agreement") does not show evidence on this one.
            only = _words(option.name) - {
                w for o in options if o is not option for w in _words(o.name)
            }
            if not any(only & _words(i.shown + " " + i.title) for i in items):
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
    for part in parts:
        if part.cost is None or budget is None or choice.kind is None or not part.known:
            continue
        try:
            v = calc.variance(cid(), part.cost, budget)
        except calc.CurrencyMismatch:
            notes.append("currency_mismatch")
            continue
        over = v.kind == "budget_variance"
        if not (over or part.whole):
            continue  # what one part leaves of the budget says nothing about the step
        calcs.append(v)
        part.feasibility = "infeasible" if over else "feasible"
        part.reason_calc = v.id
        if over:
            pair = render.over_counter(part.title, choice.kind, v.shown())
            counter.append(_stmt(pair, "calculated", list(v.refs), [v.id]))
        else:
            pair = render.headroom(part.title, choice.kind, v.shown())
            reconsider.append(_stmt(pair, "calculated", list(v.refs), [v.id]))
    if own_step.clashes:
        missing.add(own_step.unsettled(), figures=own_step.figures())
    if choice_read.assumed and len(options) > 1:
        reconsider.append(_stmt(render.read_as_options(names), "rule_judgment"))
    costed = [o for o in options if o.cost is not None]
    # What one option saves compared with another takes the whole cost of both.
    full = [o for o in costed if o.complete]
    if len(full) >= 2:
        dearest = max(full, key=lambda o: o.cost.value if o.cost else Decimal(0))
        for option in full:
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
            if not option.complete and s.kind != "budget_variance":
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
    # What is owed for all of them is asked about with how many are needed.
    partly = owed is not None and len(owed) < len(in_doubt)
    if in_doubt and not options:
        missing.add("commitment" if partly else "only_one")
    for need in frame.needs:
        if need == "approved budget or constraint":
            if budget is None:
                missing.add("which_budget" if choice.conflict else "budget")
        elif need == "cost of each option":
            if not options and own_step.clashes and frame.operation != "choice":
                continue  # the figure that is right is asked for above
            if not options and not (unsure or in_doubt) and not any(p.whole for p in parts):
                missing.add(
                    "options"
                    if frame.operation == "choice"
                    else "total_cost"
                    if parts
                    else "step_cost"
                )
            for o in options:
                if o.cost is None and o.complete:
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
            in_parts = need == "total costs" and parts and not any(p.whole for p in parts)
            if key not in have_text or in_parts or (need == "available budget" and budget is None):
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
    disputed_ids = {i.ref for c in (own_step, *given.options.values()) for i in c.disputed()}
    to_place = [a for a in supplied.doubtful() if a.id not in disputed_ids]
    doubted = list(dict.fromkeys(calc.show(a.value, a.unit, a.currency) for a in unsure))  # type: ignore[arg-type]
    if unsure:
        missing.add("owner", figures=", ".join(doubted))
    if to_place and frame.budgeted:
        figures = [
            f"{label} {amount}".strip() for label, amount in map(_shown, map(_input, to_place))
        ]
        missing.add("purpose", figures=", ".join(figures))
    whose = {a.id: "other" for a in supplied.other} | {a.id: "unclear" for a in to_place}
    whose |= {a.id: a.said for a in (*besides, *supplied.inside)}
    whose |= {a.id: "unsure" for a in unsure}
    for a in frame.assumptions:
        if a.change is None:
            shown = calc.show(a.value, a.unit, a.currency)  # type: ignore[arg-type]
            pair = render.your_figure(a.label, shown, whose.get(a.id, "asked"))
            risks.append(_stmt(pair, "user_assumption", [a.id]))
    all_conflicts = [*conflicts, *found_conflicts]
    for c in all_conflicts:
        risks.append(Stmt(c.text, "rule_judgment", list(c.evidence_ids), ar=c.ar))

    # -- status, action and the preference ---------------------------------------------------
    feasible = [o for o in options if o.feasibility == "feasible"]
    infeasible = [o for o in options if o.feasibility == "infeasible"]
    unknown = [o for o in options if o.feasibility == "unknown"]
    incomplete = [o for o in unknown if not o.complete]
    disputed = [o for o in incomplete if o.name in given.options and given.options[o.name].clashes]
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
    leads: tuple[render.Pair, ...] = ()
    basis_of_step: tuple[str, ...] = ()
    if status == "insufficient_evidence":
        action = "gather"
    elif unsure:
        action = "facts_only"
        leads = (render.owner_unsure(doubted),)
    elif costed and choice.kind is None:
        action = "unbudgeted"
        if disputed:
            leads, _ = _incomplete_answer([], [], disputed, given, choice, calcs)
            leads = (*leads, render.no_limit(choice.conflict))
    elif incomplete and (
        disputed or (len(feasible) <= 1 and (feasible or infeasible or policy is None))
    ):
        # Costs that are not known to be complete decide nothing, for or against an option.
        # A policy is said beside them, and answers alone when they show nothing at all.
        action = "facts_only"
        leads, basis_of_step = _incomplete_answer(
            feasible, infeasible, incomplete, given, choice, calcs
        )
        for part in parts:
            if part.feasibility == "infeasible" and part.reason_calc and choice.kind:
                over_by = next(c for c in calcs if c.id == part.reason_calc)
                leads = (render.option_over(part.title, choice.kind, over_by.shown()), *leads)
                basis_of_step = (*basis_of_step, over_by.id)
        if besides:
            leads = (*leads, render.as_well([a.label for a in besides]))
    elif len(feasible) == 1:
        fits = feasible[0]
        needed = (
            fits.cost.ref if fits.cost else None,
            budget.ref if budget else None,
            fits.reason_calc,
        )
        if all(needed):
            preferred, basis, action = fits, tuple(r for r in needed if r), "select"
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
    apart = bool(supplied.other or to_place) and frame.budgeted
    if (parts or apart) and not (options or unsure or asks_policy) and status == "conditional":
        joint = _joint(frame, [p.name for p in parts])
        action, leads, basis_of_step = _step_answer(
            parts,
            own_step,
            choice,
            calcs,
            frame.operation == "choice" or choice_read.unclear,
            joint,
            in_doubt,
            owed if partly else None,
        )
        if besides and not any(p.whole for p in parts):
            leads = (*leads, render.as_well([a.label for a in besides]))
        # Why a cost that was given is not in the answer.
        for rows, sure in ((supplied.other, True), (to_place, False)):
            if labels := list(dict.fromkeys(a.label for a in rows)):
                leads = (*leads, render.not_about_this(labels, sure=sure))
    elif in_doubt and not (options or unsure or asks_policy) and status == "conditional":
        action, leads = "facts_only", (_ask_which(in_doubt, owed if partly else None),)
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
        own=_own_name(frame, preferred, names) if preferred else "",
        basis=basis or basis_of_step,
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
        else leads,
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
        disputed=tuple(
            dict.fromkeys(
                i
                for c in (own_step, *(given.options.get(n) for n in names))
                if c
                for i in c.disputed()
            )
        )
        + tuple(_input(a) for a in unsure if a.change is None),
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
