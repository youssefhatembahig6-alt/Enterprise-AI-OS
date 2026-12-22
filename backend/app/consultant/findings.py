"""The lead of a factual brief: the value, the order, the change or what a source says.

``decide`` answers a factual question (``intent.FACT_OPERATIONS``) without options or a
budget. Once the live sources and calculations are in the draft, ``conclude`` writes the
brief's first sentences from them. Every figure in a lead is a calculation of this brief or
a verified query's amount; every source that was needed and could not be read, was not
selected or held no match is said so; and what the brief does not calculate yet is named as
missing instead of being replaced by something else. The model has no part in it.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from decimal import Decimal

from app.consultant import asked, calc, render
from app.consultant.asked import MEASURES, owed_order, states_measure
from app.consultant.connectors import CONNECTOR_KEYS, ODOO_WINDOW_DAYS, Gathered
from app.consultant.decide import Draft, SalesFact, Stmt
from app.consultant.evidence import Item
from app.consultant.intent import asks_issues, asks_orders, asks_overdue, asks_sales
from app.consultant.understand import Frame

# These gaps concern the sales records, so an ungrouped or other-period query is not run.
SALES_GAPS = frozenset(
    {"grouped_sales", "register_receivables", "target", "periods", "sales_scope"}
)
# With these the open invoices do not answer the question: their total is not stated.
_NOT_THE_OPEN_TOTAL = frozenset({"odoo_orders", "odoo_other", "owed_scope"})
_AFTER = (
    "owed_customers",
    "owed_age",
    "register_receivables",
)  # said after the figures they qualify


def skips_sales(frame: Frame) -> bool:
    """Whether the sales records cannot give what is asked of them, so no query is run. A
    second request that is not calculated ("... and which product sold most") does not take
    the first one's answer away."""

    gaps = SALES_GAPS & set(frame.gaps)
    if frame.operation != "ranking":
        gaps -= {"grouped_sales"}
    if asks_sales(frame.question):
        gaps -= {"register_receivables"}
    return bool(gaps)


def _measured(frame: Frame, passages: tuple[Item, ...], external: Gathered) -> set[str]:
    """The measures a passage found does state, with a number and about the same subject, or
    that a priced table of a document about it gives (``Gathered.costs``)."""

    items = [*passages, *external.items]
    priced = bool(external.costs) and asked.asks_estimate(frame.question)
    written = [i for i in items if i.source_type in ("document", "policy", "google_docs")]
    return {
        key
        for key in set(frame.gaps) & set(MEASURES)
        if (key == "spending" and priced)
        or any(states_measure(key, frame.question, f"{i.title}: {i.shown}") for i in written)
    }


def of_subject(frame: Frame, passages: list[Item]) -> list[Item]:
    """The document passages for a question about a figure no record holds: those that mention
    its subject. The nearest passage to "the marketing budget" may be another project's
    budget, which is not an answer and is not quoted as one."""

    if not frame.factual or "documents" in frame.named or not set(frame.gaps) & set(MEASURES):
        return passages
    return [i for i in passages if asked.on_subject(frame.question, f"{i.title} {i.quote}")]


def on_subject(frame: Frame, found: Gathered) -> Gathered:
    """What was found, without the Jira issues, Slack messages and Google Docs passages about
    something else. These sources return what is recent or open whatever is asked, so for a
    factual question that names neither them nor their issues, only what mentions its subject
    is evidence. A decision weighs everything that was selected."""

    if not frame.factual or asks_issues(frame.question):
        return found
    unnamed = {"jira", "slack", "google_docs"} - set(frame.named)
    other = {
        i.id
        for i in found.items
        if i.source_type in unnamed and not asked.on_subject(frame.question, f"{i.title} {i.quote}")
    }
    if not other:
        return found
    items = [i for i in found.items if i.id not in other]
    kept = {i.source_type for i in items}
    dropped = {i.source_type for i in found.items if i.id in other}
    calculations = [c for c in found.calculations if not other & set(c.refs)]
    calc_ids = {c.id for c in calculations}
    return replace(
        found,
        items=items,
        calculations=calculations,
        signals=[
            replace(s, refs=[r for r in s.refs if r not in other])
            for s in found.signals
            if set(s.calcs) <= calc_ids and (not s.refs or set(s.refs) - other)
        ],
        conflicts=[c for c in found.conflicts if not other & set(c[3])],
        coverage={
            k: "none" if v == "complete" and k in dropped - kept else v
            for k, v in found.coverage.items()
        },
        narrowed=frozenset(dropped),
    )


class _Leads:
    def __init__(self) -> None:
        self.said: list[render.Pair] = []
        self.refs: dict[str, None] = {}
        self.answered = False  # something was found, not only what is missing

    def add(self, pair: render.Pair, refs: tuple[str, ...] | list[str] = ()) -> None:
        if pair not in self.said:
            self.said.append(pair)
        self.refs.update(dict.fromkeys(refs))

    def found(self, pair: render.Pair, refs: tuple[str, ...] | list[str] = ()) -> None:
        self.add(pair, refs)
        self.answered = True


def _past_due(item: Item, today: date) -> bool:
    due = item.facts.get("due_date")
    return bool(due) and date.fromisoformat(str(due)) < today


def _odoo(
    out: _Leads, frame: Frame, draft: Draft, external: Gathered, state: str, today: date
) -> None:
    """The open amounts per currency, or the overdue invoices in order."""

    invoices = [
        i
        for i in external.items
        if i.source_type == "odoo" and i.facts.get("document") == "customer_invoice"
    ]
    names = {i.id: i.facts.get("record", "") for i in invoices}
    in_scope = external.odoo_scope in ("invoices", "orders_and_invoices")
    totals = [c for c in draft.calculations if c.kind == "total"]
    ranking = (
        (frame.operation == "ranking" or "ranking" in frame.also)
        and "ranking" not in frame.gaps
        and owed_order(frame.question)[0]
    )
    if ranking or asks_overdue(frame.question):
        late = [
            c for c in draft.calculations if c.kind == "days_past_due" and set(c.refs) & set(names)
        ]
        ranked = [(names[c.refs[0]], int(c.result)) for c in late]
        overdue = sum(
            1
            for i in invoices
            if _past_due(i, today) and Decimal(i.facts.get("amount_residual", "0")) > 0
        )
        if ranked and state != "partial" and not ranking:
            out.found(render.overdue_count(overdue), [c.refs[0] for c in late])
        elif ranked and state != "partial":
            out.found(
                render.by_days_overdue(ranked, overdue),
                [r for c in late for r in (*c.refs, c.id)],
            )
            if "advice" in frame.also or frame.operation == "ranking":
                record, days = ranked[0]
                en, ar = render.start_with(record, days)
                draft.next_steps.insert(0, Stmt(en, "rule_judgment", list(late[0].refs), ar=ar))
        elif state == "complete" and in_scope and invoices:
            out.found(render.NOTHING_OVERDUE, [i.id for i in invoices[:4]])
    if totals:
        out.found(
            render.open_amounts([(c.shown(), len(c.inputs)) for c in totals], ODOO_WINDOW_DAYS),
            [r for c in totals for r in (*c.refs[:4], c.id)],
        )
    elif state == "partial":
        out.add(render.ODOO_PART)
    elif state in ("complete", "none") and in_scope:
        out.found(render.nothing_open(ODOO_WINDOW_DAYS), [i.id for i in invoices[:4]])


def _sales(out: _Leads, frame: Frame, draft: Draft, sales: list[SalesFact]) -> None:
    if not sales:
        return
    if asks_orders(frame.question):
        if counted := sales[0].orders:
            shown_orders = [(period, f"{int(n):,}") for period, n in counted.items()]
            out.found(render.orders(shown_orders), [sales[0].evidence_id])
        return
    values = [
        (period, calc.show(value, "money", currency))
        for period, (value, currency) in sales[0].values.items()
    ]
    change = next((c for c in draft.calculations if c.kind == "percent_change"), None)
    if change is not None and len(values) == 2 and frame.operation != "figure":
        way = "up" if change.result > 0 else "down" if change.result < 0 else "flat"
        shown = calc.show(abs(change.result), "percent")
        out.found(
            render.net_sales_change(values[0], values[1], shown, way), [*change.refs, change.id]
        )
    elif values:
        out.found(render.net_sales(values), [sales[0].evidence_id])
    if draft.decision.action == "investigate":
        out.add(render.WHAT_NOT_WHY)


def _live(
    out: _Leads,
    frame: Frame,
    external: Gathered,
    coverage: dict[str, str],
    today: date,
    stated: bool,
) -> None:
    """What Jira, Slack and Google Docs returned. A figure asked of one source is not
    answered with the state of the others that were also searched for it."""

    needed = [k for k in frame.evidence if k != "web_search"]
    wanted = set(needed)
    if frame.operation == "figure":
        wanted = set(frame.named) | ({"jira"} & wanted) if len(needed) > 1 else wanted
    if stated:
        wanted.add("google_docs")
    if "issues_scope" in frame.gaps:
        wanted -= {"jira"}
    by_source = {
        k: [i for i in external.items if i.source_type == k and k in wanted]
        for k in ("jira", "slack", "google_docs")
    }
    if jira := by_source["jira"]:
        still = [i for i in jira if i.facts.get("status_category") != "done"]
        late = [i for i in still if _past_due(i, today)]
        out.found(
            render.jira_state(
                len(still),
                len(late),
                coverage.get("jira") == "partial",
                "jira" in external.narrowed,
            ),
            [i.id for i in still[:4]],
        )
    if slack := by_source["slack"]:
        out.found(
            render.slack_read(len(slack), "slack" in external.narrowed), [i.id for i in slack[:4]]
        )
    if docs := by_source["google_docs"]:
        out.found(render.docs_read(len(docs)), [i.id for i in docs[:4]])


def conclude(
    draft: Draft,
    frame: Frame,
    sales: list[SalesFact],
    external: Gathered,
    coverage: dict[str, str],
    today: date,
    default_periods: bool = False,
) -> None:
    """Write the lead, the basis, the status and the gaps of a factual brief."""

    if not frame.factual:
        return
    out = _Leads()
    needed = [k for k in frame.evidence if k != "web_search"]
    selected = set(frame.sources)
    stated = _measured(frame, draft.passages, external)
    gaps = [
        g
        for g in frame.gaps
        if g not in stated
        # The company's own records matter only when they were selected.
        and (
            g not in SALES_GAPS or "sales_reports" in selected or not selected & set(CONNECTOR_KEYS)
        )
    ]
    for gap in (g for g in gaps if g not in _AFTER):
        out.add(render.GAPS[gap][0])
    read = coverage.get("odoo") in ("complete", "partial", "none")
    if "odoo" in needed and read and not _NOT_THE_OPEN_TOTAL & set(gaps):
        _odoo(out, frame, draft, external, coverage["odoo"], today)
    _sales(out, frame, draft, sales)
    _live(out, frame, external, coverage, today, bool(stated))
    if stated and out.answered:
        out.said[:0] = [render.stated(key) for key in MEASURES if key in stated]
    for gap in (g for g in _AFTER if g in gaps):
        out.add(render.GAPS[gap][0])
    if frame.operation == "explanation" and draft.facts and not sales:
        out.found(render.CAUSE_ONLY_IF_STATED)
    elif draft.facts and not out.answered and (not out.said or gaps == ["target"]):
        out.found(render.QUOTED_BELOW)
    for source in needed:
        state = coverage.get(source)
        if source == "sales_reports" and skips_sales(frame):
            continue  # said above
        wanted = source in frame.named or not out.answered
        if source not in selected:
            if source in frame.named:
                out.add(render.not_selected(source))
        elif state == "unavailable" and wanted:
            out.add(render.unavailable(source))
        elif state == "none" and wanted and source in frame.named:
            out.add(render.no_match(source))
    if not out.said:
        out.add(render.NOTHING_FOUND)
    lacking = [render.GAPS[gap][1] for gap in gaps]
    if not (lacking or draft.missing or out.answered or draft.facts):
        lacking = [render.missing("evidence")]
    for en, ar in lacking:
        if en not in draft.missing:
            draft.missing.append(en)
            draft.missing_ar.append(ar)
    if default_periods and sales:
        en, ar = render.DEFAULT_PERIODS
        draft.facts.append(Stmt(en, "rule_judgment", [sales[0].evidence_id], ar=ar))
    answered = out.answered or bool(draft.facts)
    action = draft.decision.action
    draft.decision = replace(
        draft.decision,
        status="conditional" if answered else "insufficient_evidence",
        action="gather" if not answered else action if action == "investigate" else "facts_only",
        leads=tuple(out.said),
        basis=tuple(out.refs),
    )


def shown_amounts(draft: Draft) -> set[str]:
    """Every amount of money a lead may state: this brief's calculations, their inputs and
    the verified query's own figures."""

    return (
        {c.shown() for c in draft.calculations}
        | {i.money() for c in draft.calculations for i in c.inputs if i.unit == "money"}
        | set(draft.verified)
    )


__all__ = ["conclude", "on_subject", "shown_amounts", "skips_sales"]
