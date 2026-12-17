"""Live business sources in the AI Business Consultant (PRs 3-6, ADR 1003).

The consultant reads a connector only when the employee selected it for this run. Every
read goes through ``IntegrationService.read``: the tenant switch, the employee's account,
the operation policy, the connection, any identity mapping and the object allowlist are
checked before the read, between provider pages and after it, from the database at that
moment. A source that is off, denied, broken or busy is reported as ``unavailable`` and
never as zero, and the brief never says which of those it was (no access-sensitive
detail).

What the rules take from each source (all deterministic, no model):

* Google Docs: option cost estimates from a labelled cost table (``Cost (USD)``), the
  document's own figures only. A document is never budget authority.
* Odoo: posted customer invoices, refunds and confirmed sales orders. Open (residual)
  amounts are summed per currency only from a complete read; refunds are kept apart. They
  are receivables of the business, not costs of the decision, and are excluded from
  option costs unless the employee links them explicitly.

Connector evidence is kept apart from the document evidence the explanation model sees:
its text is never sent to the model and never becomes an instruction. Each item keeps the
opaque ID of its stored integration evidence, which is re-checked at publication, on
replay and before a citation opens; when access ends the whole brief is withheld.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import Connection, text

from app.consultant import calc
from app.consultant.docs import _estimates
from app.consultant.evidence import Item
from app.integrations.contracts import (
    DocsReadRequest,
    OdooReadRequest,
    Operation,
    Provider,
)
from app.integrations.policy import Denied, allowed_sources, load_principal
from app.integrations.service import IntegrationError, IntegrationService

logger = logging.getLogger(__name__)

# The consultant's source keys for live connectors (the brief's coverage uses them too).
CONNECTOR_KEYS: tuple[str, ...] = ("google_docs", "odoo", "jira", "slack", "web_search")
MAX_DOCS = 3
ODOO_WINDOW_DAYS = 365


@dataclass(frozen=True, slots=True)
class Caller:
    """What the integration service needs to act for the run's owner (never a browser
    value): the same identity the run was started with, re-read from the database."""

    tenant_id: UUID
    user_id: UUID
    request_id: str | None
    session_id: UUID
    tenant_slug: str
    tenant_name: str
    email: str
    display_name: str


def load_caller(conn: Connection, user_id: UUID, tenant_id: UUID, request_id: str) -> Caller:
    row = conn.execute(
        text(
            "SELECT u.email, u.display_name, t.slug, t.name FROM users u"
            " JOIN tenants t ON t.id = u.tenant_id WHERE u.id = :u"
        ),
        {"u": user_id},
    ).one()
    return Caller(
        tenant_id=tenant_id,
        user_id=user_id,
        request_id=request_id,
        # Docs citations bind to a browser session; a run has none, so opening one from
        # a brief asks for a fresh preview (never another person's session).
        session_id=UUID(int=0),
        tenant_slug=str(row.slug),
        tenant_name=str(row.name),
        email=str(row.email),
        display_name=str(row.display_name or ""),
    )


@dataclass
class Signal:
    """A rule's statement from connector evidence, in English and Arabic."""

    text: str
    ar: str
    kind: str  # verified_fact / calculated / rule_judgment
    refs: list[str]
    calcs: list[str] = field(default_factory=list)
    where: str = "facts"  # facts / risks / next_steps / reconsider_if / counterarguments


@dataclass
class Gathered:
    items: list[Item] = field(default_factory=list)  # connector evidence (never to the model)
    coverage: dict[str, str] = field(default_factory=dict)
    evidence_ids: list[str] = field(default_factory=list)  # stored integration evidence
    costs: list[calc.Input] = field(default_factory=list)  # Docs option estimates
    calculations: list[calc.Calculation] = field(default_factory=list)
    signals: list[Signal] = field(default_factory=list)
    conflicts: list[tuple[str, str, str, tuple[str, ...]]] = field(default_factory=list)
    missing: list[tuple[str, str]] = field(default_factory=list)
    fake: bool = False


def _state(outcomes: list[str]) -> str:
    """One coverage word for a provider from the outcomes of its reads."""

    if not outcomes or all(o == "unavailable" for o in outcomes):
        return "unavailable"
    if any(o in ("truncated", "unavailable") for o in outcomes):
        return "partial"
    if all(o == "empty" for o in outcomes):
        return "none"
    return "complete"


def _str_facts(facts: dict[str, Any]) -> dict[str, str]:
    return {k: str(v) for k, v in facts.items() if v is not None and v != ""}


_VERIFICATION = {
    "google_docs": "provider_record",
    "odoo": "provider_record",
    "jira": "provider_record",
    "slack": "conversation",
    "web_search": "public_lead",
}


def _item(provider: str, view: dict[str, Any], shown: str | None = None) -> Item:
    facts = _str_facts(view.get("facts") or {})
    facts["integration_evidence"] = str(view["id"])
    money = [(Decimal(m["amount"]), str(m["currency"])) for m in view.get("money") or []]
    item = Item(
        id="",
        source_type=provider,
        title=str(view.get("title") or "")[:200],
        quote=str(view.get("text") or view.get("title") or "")[:600],
        shown=(shown or str(view.get("text") or view.get("title") or ""))[:600],
        money=money,
        effective_date=view.get("effective_from") or view.get("effective_to"),
        facts=facts,
        retrieved_at=str(view.get("observed_at") or ""),
        authorization=f"{provider} read with your access at {view.get('observed_at', '')}",
        verification=_VERIFICATION[provider],
    )
    item.completeness = "partial" if view.get("completeness") == "partial" else "complete"
    return item


class _Ids:
    """Evidence and calculation IDs continue after the internal ones."""

    def __init__(self, evidence_start: int, calc_start: int) -> None:
        self.e = evidence_start
        self.k = calc_start

    def evidence(self) -> str:
        self.e += 1
        return f"e{self.e}"

    def calc(self) -> str:
        self.k += 1
        return f"k{self.k}"


Read = Callable[[Operation, Any], dict[str, Any]]


def gather(
    service: IntegrationService,
    caller: Caller,
    selected: tuple[str, ...],
    today: date,
    *,
    evidence_start: int,
    calc_start: int,
    cancelled: Callable[[], bool] = lambda: False,
) -> Gathered:
    """Read each selected connector once, within the service's own budgets."""

    out = Gathered()
    ids = _Ids(evidence_start, calc_start)

    def read(operation: Operation, request: Any) -> dict[str, Any]:
        try:
            result = service.read(caller, operation, request)
        except IntegrationError as exc:
            logger.info("consultant_connector_unavailable", extra={"code": exc.code})
            return {"outcome": "unavailable", "evidence": [], "fake": False}
        out.fake = out.fake or bool(result.get("fake"))
        return result

    for key in CONNECTOR_KEYS:
        if key not in selected:
            out.coverage[key] = "not_requested"
            continue
        if cancelled():
            out.coverage[key] = "unavailable"
            continue
        reader = _READERS.get(key)
        if reader is None:  # wired by a later PR
            out.coverage[key] = "unavailable"
            continue
        out.coverage[key] = reader(service, caller, read, out, ids, today)
    out.evidence_ids = [i.facts["integration_evidence"] for i in out.items]
    return out


# -- Google Docs -----------------------------------------------------------------------------


def _docs(
    service: IntegrationService,
    caller: Caller,
    read: Read,
    out: Gathered,
    ids: _Ids,
    today: date,
) -> str:
    del today
    with service._tx(caller) as conn:
        try:
            principal = load_principal(conn, caller.user_id)
            mine = allowed_sources(conn, Provider.GOOGLE_DOCS, principal)
        except Denied:
            mine = {}
    if not mine:
        return "unavailable"
    outcomes = []
    for ref, (source_id, _) in sorted(mine.items())[:MAX_DOCS]:
        result = read(Operation.DOCS_READ, DocsReadRequest(document=ref, source_ids=(source_id,)))
        outcomes.append(str(result["outcome"]))
        if result["outcome"] != "ok":
            continue  # a partial document cannot supply option costs
        rows = result["evidence"]
        by_uuid: dict[str, str] = {}
        for view in rows:
            item = _item("google_docs", view)
            item.id = ids.evidence()
            by_uuid[str(view["id"])] = item.id
            out.items.append(item)
        for estimate in _estimates(rows):
            out.costs.append(
                calc.Input(
                    estimate.label,
                    estimate.value,
                    "money",
                    estimate.currency,
                    by_uuid.get(str(estimate.ref)),
                )
            )
    return _state(outcomes)


# -- Odoo ------------------------------------------------------------------------------------


def _money_text(value: str, currency: str) -> str:
    return calc.show(Decimal(value), "money", currency)


def _odoo(
    service: IntegrationService,
    caller: Caller,
    read: Read,
    out: Gathered,
    ids: _Ids,
    today: date,
) -> str:
    del service, caller
    start = today - timedelta(days=ODOO_WINDOW_DAYS)
    outcomes = []
    for operation in (Operation.ODOO_INVOICES, Operation.ODOO_SALES):
        result = read(
            operation,
            OdooReadRequest(operation=operation.value, date_from=start, date_to=today, limit=80),
        )
        outcomes.append(str(result["outcome"]))
        if result["outcome"] not in ("ok", "truncated"):
            continue
        complete = result["outcome"] == "ok"
        open_by_currency: dict[str, list[calc.Input]] = {}
        for view in result["evidence"]:
            f = view["facts"]
            cur = str(f["currency"])
            if f.get("document") == "sales_order":
                shown = (
                    f"Odoo confirmed sales order {f['record']} ({f.get('date_order')}): "
                    f"{_money_text(f['amount_untaxed'], cur)} before tax, "
                    f"{_money_text(f['amount_total'], cur)} with tax"
                )
            else:
                kind = "refund" if f.get("document") == "customer_refund" else "invoice"
                shown = (
                    f"Odoo posted customer {kind} {f['record']} ({f.get('invoice_date')}): "
                    f"{_money_text(f['amount_untaxed'], cur)} before tax, "
                    f"{_money_text(f['amount_tax'], cur)} tax, "
                    f"{_money_text(f['amount_total'], cur)} total, "
                    f"{_money_text(f['amount_settled'], cur)} settled, "
                    f"{_money_text(f['amount_residual'], cur)} open"
                    + (f", due {f['due_date']}" if f.get("due_date") else "")
                )
            item = _item("odoo", view, shown)
            item.id = ids.evidence()
            out.items.append(item)
            if f.get("document") == "customer_invoice" and Decimal(f["amount_residual"]) > 0:
                open_by_currency.setdefault(cur, []).append(
                    calc.Input(
                        f"open amount of {f['record']}",
                        Decimal(f["amount_residual"]),
                        "money",
                        cur,
                        item.id,
                    )
                )
        if operation is not Operation.ODOO_INVOICES:
            continue
        if not complete:
            out.signals.append(
                Signal(
                    "Odoo returned only part of the customer invoices, so no open total is stated.",
                    "أعاد Odoo جزءًا فقط من فواتير العملاء، لذلك لا يُذكر إجمالي للمبالغ المفتوحة.",
                    "rule_judgment",
                    [],
                    where="risks",
                )
            )
            continue
        for cur, parts in sorted(open_by_currency.items()):
            c = calc.total(
                ids.calc(),
                tuple(parts),
                f"Open customer invoices in Odoo ({cur})",
                f"فواتير العملاء المفتوحة في Odoo ({cur})",
            )
            out.calculations.append(c)
            refs = list(c.refs)
            out.signals.append(
                Signal(
                    f"Odoo shows {c.shown()} still open on {len(parts)} posted customer "
                    f"invoice{'s' if len(parts) != 1 else ''} in {cur}. This is money owed "
                    "to the company (a receivable), not revenue, not cash received and not a "
                    "cost of this decision; it is excluded from the option costs.",
                    f"يُظهر Odoo مبلغ {c.shown()} مفتوحًا على {len(parts)} من فواتير العملاء "
                    f"المرحّلة بعملة {cur}. هذا مستحق للشركة وليس إيرادًا ولا نقدًا محصّلًا ولا "
                    "تكلفة لهذا القرار، ولذلك استُبعد من تكاليف الخيارات.",
                    "calculated",
                    refs,
                    [c.id],
                )
            )
        overdue = [
            i
            for i in out.items
            if i.source_type == "odoo"
            and i.facts.get("document") == "customer_invoice"
            and i.facts.get("due_date")
            and Decimal(i.facts.get("amount_residual", "0")) > 0
            and date.fromisoformat(i.facts["due_date"]) < today
        ]
        for i in overdue[:3]:
            c = calc.days_past(
                ids.calc(),
                date.fromisoformat(i.facts["due_date"]),
                today,
                f"Invoice {i.facts['record']}",
                f"الفاتورة {i.facts['record']}",
                i.id,
            )
            out.calculations.append(c)
            out.signals.append(
                Signal(
                    c.label + ".",
                    (c.label_ar or c.label) + ".",
                    "calculated",
                    [i.id],
                    [c.id],
                    where="risks",
                )
            )
    return _state(outcomes)


_READERS: dict[str, Callable[..., str]] = {
    "google_docs": _docs,
    "odoo": _odoo,
}


# -- conflicts with the internal SQL baseline ------------------------------------------------


def sql_conflicts(
    gathered: Gathered, sql_values: dict[str, tuple[Decimal, str | None]]
) -> list[tuple[str, str, str, tuple[str, ...]]]:
    """Odoo sales orders against the internal verified sales for the same quarter.

    The internal SQL dataset stays authoritative for its own baseline; Odoo figures are
    never added to it. When both cover a quarter and differ by more than 0.5%, the
    difference is shown as a conflict and the SQL figure governs."""

    out: list[tuple[str, str, str, tuple[str, ...]]] = []
    orders = [i for i in gathered.items if i.source_type == "odoo" and i.facts.get("date_order")]
    for label, (value, currency) in sql_values.items():
        match = re.fullmatch(r"Q([1-4]) (\d{4})", label)
        if not match or not currency:
            continue
        q, year = int(match[1]), int(match[2])
        inside = [
            i
            for i in orders
            if i.facts.get("currency") == currency
            and (d := date.fromisoformat(i.facts["date_order"])).year == year
            and (d.month - 1) // 3 + 1 == q
        ]
        if not inside:
            continue
        odoo = sum((Decimal(i.facts["amount_untaxed"]) for i in inside), Decimal(0))
        if value and abs(odoo - value) / abs(value) <= Decimal("0.005"):
            continue
        shown_sql = calc.show(value, "money", currency)
        shown_odoo = calc.show(odoo, "money", currency)
        out.append(
            (
                "value",
                f"For {label}, the verified sales report shows {shown_sql} but Odoo's "
                f"confirmed orders add up to {shown_odoo} before tax. The verified report "
                "governs its own baseline; the two are not added together.",
                f"في {label} يُظهر تقرير المبيعات الموثّق {shown_sql} بينما تبلغ طلبات Odoo "
                f"المؤكدة {shown_odoo} قبل الضريبة. التقرير الموثّق هو المرجع لخط الأساس "
                "ولا يُجمع الرقمان.",
                tuple(i.id for i in inside),
            )
        )
    return out


# -- folding connector signals into the rules' draft ----------------------------------------


def apply(draft: Any, gathered: Gathered) -> None:
    """Add the connector calculations, statements, conflicts and gaps to the draft.

    Connector calculation IDs continue after the draft's own. Material connector
    conflicts or gaps keep the brief conditional: a preference can then never be a plain
    recommendation."""

    from dataclasses import replace  # noqa: PLC0415

    from app.consultant.decide import Stmt  # noqa: PLC0415 - avoid a cycle
    from app.consultant.evidence import Conflict  # noqa: PLC0415

    renamed: dict[str, str] = {}
    base = len(draft.calculations)
    for n, c in enumerate(gathered.calculations, start=1):
        new_id = f"k{base + n}"
        renamed[c.id] = new_id
        draft.calculations.append(replace(c, id=new_id))
    lists = {
        "facts": draft.facts,
        "risks": draft.risks,
        "next_steps": draft.next_steps,
        "reconsider_if": draft.reconsider_if,
        "counterarguments": draft.counterarguments,
    }
    for sig in gathered.signals:
        lists[sig.where].append(
            Stmt(sig.text, sig.kind, list(sig.refs), [renamed.get(c, c) for c in sig.calcs], sig.ar)
        )
    for kind, en, ar, refs in gathered.conflicts:
        conflict = Conflict(kind, en, refs, ar)
        draft.conflicts.append(conflict)
        draft.risks.append(Stmt(en, "rule_judgment", list(refs), ar=ar))
    for en, ar in gathered.missing:
        if en not in draft.missing:
            draft.missing.append(en)
            draft.missing_ar.append(ar)
    if (gathered.conflicts or gathered.missing) and draft.decision.status == "recommend":
        draft.decision = replace(draft.decision, status="conditional")


def as_of(now: datetime) -> date:
    return now.astimezone(UTC).date()


__all__ = [
    "CONNECTOR_KEYS",
    "Caller",
    "Gathered",
    "Signal",
    "apply",
    "as_of",
    "gather",
    "load_caller",
    "sql_conflicts",
]
