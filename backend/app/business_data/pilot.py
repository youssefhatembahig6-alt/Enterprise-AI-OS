"""Generate a private review pack from the pinned export. Never write to the tenant."""

import argparse
import csv
import json
import re
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import UUID

from app.business_data.baseline import aging, summary
from app.business_data.model import REGION_COUNTRIES, Order, SalesDataset, normalize
from app.business_data.source import SALES_TABLES, VerifiedSource, sha256_hex, verify_zip
from app.documents.chunker import chunk_document
from app.documents.parsers import parse_markdown

TABLES = (*SALES_TABLES, "documents", "contracts", "document_acl")
REFERENCE = "2026-06-30"
REVISION = "1.0"
FINANCE = "finance"
SUPPORT = "customer-support"
EXEC = "executive-management"


@dataclass(frozen=True)
class Document:
    key: str
    department: str
    title: str
    purpose: str
    question: str
    body: str
    links: tuple[str, ...] = ()
    language: str = "en"
    effective: str = REFERENCE
    version: str = REVISION
    status: str = "candidate"

    @property
    def identity(self) -> str:
        return f"{self.key}-{self.language}-{self.version}"

    def permissions(self) -> dict[str, Any]:
        if self.department == FINANCE:
            # Never turn a group membership into an alternative to dataset.query.
            return {
                "classification": "confidential",
                "department_restricted": True,
                "allowed_countries": ["EG"],
                "grants": [
                    {"effect": "allow", "user_email": "finance.reader@niletech.example"},
                    {"effect": "deny", "user_email": "denied.reader@niletech.example"},
                ],
            }
        return {
            "classification": "confidential" if self.department == "legal" else "internal",
            "department_restricted": True,
            "allowed_countries": ["*"],
            "grants": [{"effect": "allow", "group": f"{self.department}-team"}],
        }

    def render(self) -> bytes:
        notice = "بيانات تدريبية افتراضية" if self.language == "ar" else "Synthetic training data"
        return (
            f"# {self.title}\n\n{notice} · {self.effective} · {self.identity}\n\n{self.body}\n"
        ).encode()

    def metadata(self) -> dict[str, Any]:
        fields = asdict(self)
        fields.pop("body")
        return {
            **fields,
            "source": "niletech-0.1.6",
            "author": f"{self.department} lead",
            "review_date": "2026-12-31",
            "id": self.identity,
            "permissions": self.permissions(),
            "sha256": sha256_hex(self.render()),
        }


def family(name: str) -> str:
    return re.sub(r" \d+$", "", name)


def catalogue(ds: SalesDataset) -> list[dict[str, Any]]:
    totals: defaultdict[UUID, Decimal] = defaultdict(Decimal)
    fulfilled = {o.id for o in ds.orders if o.status == "FULFILLED"}
    for line in ds.order_lines:
        if line.order_id in fulfilled:
            totals[line.product_id] += line.line_total
    return [
        {
            "sku": p.sku,
            "source_id": str(p.id),
            "family": family(p.name),
            "name": p.name,
            "tier": p.tier,
            "currency": p.currency,
            "price": str(p.unit_price),
            "billing_unit": None,
            "effective_from": None,
            "effective_until": None,
            "approved_name": None,
            "confirmed_aliases": [],
            "fulfilled_net": str(totals[p.id]),
        }
        for p in sorted(ds.products, key=lambda p: p.sku)
    ]


def account_records(
    ds: SalesDataset, source: VerifiedSource
) -> tuple[list[Document], list[dict[str, Any]]]:
    orders: defaultdict[UUID, list[Order]] = defaultdict(list)
    totals: defaultdict[UUID, Decimal] = defaultdict(Decimal)
    for order in ds.orders:
        orders[order.customer_id].append(order)
        if order.status == "FULFILLED":
            totals[order.customer_id] += order.subtotal
    customers = sorted(ds.customers, key=lambda c: (-totals[c.id], str(c.id)))
    contracts = source.records("contracts")
    documents = {d["id"] for d in source.records("documents")}
    if any(c["document_id"] not in documents for c in contracts):
        raise ValueError("Contract without a source document")
    invoices = {i.order_id: i for i in ds.invoices}
    products = {p.id: p.sku for p in ds.products}
    records = []
    docs = []
    for rank, c in enumerate(customers, 1):
        group = orders[c.id]
        if any(o.region != c.region for o in group):
            raise ValueError("Order territory drift")
        related = [
            r["id"]
            for r in contracts
            if r["contract_type"] == "CUSTOMER"
            and r["counterparty_name"].casefold() == c.name.casefold()
        ]
        records.append(
            {
                "customer_id": str(c.id),
                "customer": c.name,
                "country": c.country,
                "sales_region": c.region,
                "review": c.country not in REGION_COUNTRIES.get(c.region, ()),
                "orders": len(group),
                "different_rep": sum(
                    o.sales_rep_source_id != c.account_owner_source_id for o in group
                ),
                "fulfilled_net": str(totals[c.id]),
                "contract_candidates": related,
            }
        )
        if rank > 5:
            continue
        example = max(
            (o for o in group if o.status == "FULFILLED"), key=lambda o: (o.total, str(o.id))
        )
        skus = sorted(
            {products[line.product_id] for line in ds.order_lines if line.order_id == example.id}
        )
        inv = invoices[example.id]
        key = f"account-{rank}"
        docs.append(
            Document(
                key,
                FINANCE,
                f"{c.name} account reconciliation",
                "Trace fulfilled sales",
                f"Which invoice corresponds to {example.order_number}?",
                f"July 2024 through June 2026. Fulfilled net sales rank {rank}, "
                f"USD {totals[c.id]:,.2f}. Country {c.country}, recorded region {c.region}.\n\n"
                f"Largest fulfilled order {example.order_number} on {example.order_date} included "
                f"{', '.join(skus)}. Invoice {inv.invoice_number}, issued {inv.issue_date}, "
                f"USD {inv.amount:,.2f} with tax, status {inv.status}, due {inv.due_date}. "
                "An invoice does not prove a renewal or receipt date.",
                ("aging", "products"),
            )
        )
        if rank <= 2:
            finding = (
                "Candidate match requires signed-party verification."
                if related
                else "No exact customer counterparty match in the 60-contract register."
            )
            docs.append(
                Document(
                    f"renewal-{rank}",
                    "legal",
                    f"{c.name} renewal evidence review",
                    "Avoid unsupported renewal notices",
                    f"Is a renewal date verified for {c.name}?",
                    f"{finding} No verified renewal date. Request the executed agreement "
                    f"and entity identifier from the {c.country} account team before scheduling "
                    "notice. Do not infer terms from invoice dates.",
                    (key,),
                )
            )
    return docs, records


def financial(source: VerifiedSource, ds: SalesDataset) -> list[Document]:
    report = summary(source)
    result = []
    for quarter, control in sorted(report["fulfilled"].items()):
        orders = [
            o
            for o in ds.orders
            if o.status == "FULFILLED"
            and f"{o.order_date.year}-Q{(o.order_date.month - 1) // 3 + 1}" == quarter
        ]
        largest = max(orders, key=lambda o: (o.total, str(o.id)))
        inv = next(i for i in ds.invoices if i.order_id == largest.id)
        net = Decimal(control["net"])
        key = "sales-" + quarter.lower()
        result.append(
            Document(
                key,
                FINANCE,
                f"{quarter} fulfilled sales",
                "Quarter close tie-out",
                f"What was the largest fulfilled order in {quarter}?",
                f"By order date, {len(orders)} fulfilled orders, USD {net:,.2f} before tax. "
                "Pending and cancelled orders are excluded.\n\n"
                f"Largest fulfilled order {largest.order_number}, {largest.order_date}, "
                f"net USD {largest.subtotal:,.2f}. Invoice {inv.invoice_number} issued "
                f"{inv.issue_date}. The source does not establish the customer's city or industry.",
            )
        )
        if quarter == "2026-Q1":
            result.append(
                Document(
                    key,
                    FINANCE,
                    "المبيعات المنفذة للربع الأول من 2026",
                    "مراجعة المبيعات",
                    "ما قيمة المبيعات المنفذة قبل الضريبة؟",
                    f"بلغ صافي المبيعات المنفذة قبل الضريبة {net:,.2f} دولار أمريكي (USD) "
                    f"لعدد {len(orders)} طلبًا حسب تاريخ الطلب. استبعدت الطلبات المعلقة والملغاة. "
                    f"أكبر طلب منفذ {largest.order_number} بتاريخ {largest.order_date} "
                    f"بصافي {largest.subtotal:,.2f} دولار. صدرت الفاتورة {inv.invoice_number} "
                    f"بتاريخ {inv.issue_date}.",
                    language="ar",
                )
            )
    matrix = report["stored_by_aging"]
    opened = matrix["OPEN"]["past_due"]
    late = matrix["OVERDUE"]["past_due"]
    labels = late + matrix["OVERDUE"]["current"]
    amount = Decimal(report["past_due_all_order_statuses"])
    result.extend(
        [
            Document(
                "aging",
                FINANCE,
                "Invoice aging reconciliation",
                "Reconcile source labels",
                "How many open invoices were past due?",
                f"Across all order statuses, {opened + late} unpaid invoices were due before "
                f"{REFERENCE}, totaling USD {amount:,.2f}. Of these {opened} were OPEN and "
                f"{late} OVERDUE. The stored OVERDUE count is {labels}. Due today stays current. "
                "Gross exposure includes cancelled orders. Cash receipts and credits are unknown.",
            ),
            Document(
                "aging",
                FINANCE,
                "مراجعة أعمار الفواتير",
                "تسوية الحالات",
                "كم عدد الفواتير المتأخرة؟",
                f"لكل الطلبات، استحقت قبل {REFERENCE} فواتير غير مدفوعة عددها {opened + late} "
                f"بإجمالي {amount:,.2f} دولار أمريكي (USD). منها {opened} مفتوحة و{late} متأخرة "
                f"حسب التصنيف المسجل. عدد المصنفة OVERDUE هو {labels}. ما يستحق اليوم غير متأخر. "
                "يشمل الإجمالي الطلبات الملغاة ولا يثبت التحصيل.",
                language="ar",
            ),
        ]
    )
    return result


def scenario(ds: SalesDataset, account: str) -> list[Document]:
    products = "\n".join(
        f"- {p.sku} — {p.name} · {p.tier}" for p in sorted(ds.products, key=lambda p: p.sku)
    )
    return [
        Document(
            "company",
            EXEC,
            "NileTech Solutions company profile",
            "Orient new managers",
            "Which services does NileTech provide?",
            "NileTech Solutions is a synthetic B2B enterprise software and IT consulting firm. "
            "200 employees across eight departments work in Cairo, Alexandria and Dubai. "
            "Reporting currency is USD. Services include business process automation, custom "
            "software engineering, data platform engineering, systems integration, cloud "
            "migration and managed support. Login accounts are separate from headcount.",
        ),
        Document(
            "products",
            "sales",
            "Billable product register",
            "Resolve quote variants",
            "Which SKU identifies each tier?",
            "Quote by exact SKU. A numbered variant does not establish its billing period. "
            "Integration Hub and Analytics Studio are unverified aliases. Obtain written "
            "confirmation of the unit, service period and scope before quoting.\n\n" + products,
        ),
        Document(
            "intake",
            "sales",
            "PRJ-26-17 account handoff",
            "Route customer exceptions",
            "Where did Sales route the duplicate receipt?",
            f"On June 8 the {account} pilot reported two acknowledgements for one batch. "
            "Sales opened SUP-617 and froze the renewal proposal pending Legal review. "
            "Use the project key PRJ-26-17 in updates.",
            ("account-1", "renewal-1", "ticket"),
        ),
        Document(
            "ticket",
            SUPPORT,
            "SUP-617 duplicate acknowledgement",
            "Triage replay complaints",
            "What symptom triggered SUP-617?",
            "On June 8, PRJ-26-17 produced two receipts for a single import after a timeout. "
            "Support recorded batch B17, paused retries and escalated INC-617 to Engineering. "
            "No customer charge was verified.",
            ("incident",),
        ),
        Document(
            "incident",
            "engineering",
            "INC-617 acknowledgement race",
            "Diagnose the retry race",
            "Why was the release delayed?",
            "On June 9 a retry reached a second worker before the receipt was committed. "
            "The race reproduced with concurrent submissions of B17. Release R17 was held "
            "because the importer could acknowledge a single batch twice. Fix PRJ-26-17 "
            "by reserving the batch key before dispatch.",
            ("decision", "verification"),
        ),
        Document(
            "verification",
            "engineering",
            "R17 replay verification",
            "Test concurrency",
            "How was the R17 fix verified?",
            "June 12. Engineering reserved the batch key transactionally. Two concurrent "
            "replays of B17 returned one receipt. A distinct batch returned a separate "
            "receipt. Reopen INC-617 if acknowledgements diverge.",
            ("handover",),
        ),
        Document(
            "handover",
            "operations",
            "PRJ-26-17 release handover",
            "Control deployment",
            "What requires a rollback during R17?",
            "June 13. Operations deployed R17 to the pilot queue after replay verification. "
            "On any duplicate receipt pause dispatch, restore the previous worker image "
            "and preserve queue offsets. Observe for 48 hours.",
            ("delivery",),
        ),
        Document(
            "delivery",
            "operations",
            "R17 delivery checkpoint",
            "Record acceptance limits",
            "When was observation completed?",
            "June 15. The duty lead closed the 48-hour observation window with no duplicate "
            "receipt in the pilot queue. Delivery was reported to Support. This checkpoint "
            "does not establish customer acceptance or payment.",
            ("ticket",),
        ),
        Document(
            "onboarding",
            "hr",
            "Onboarding for pilot support",
            "Assign training safely",
            "Who approves shadowing access?",
            "A new analyst completes privacy training before shadowing a queue. The support "
            "lead approves read-only shadowing for five business days. HR records completion "
            "and schedules an access review on day five. Never copy case files to training.",
        ),
        Document(
            "decision",
            EXEC,
            "R17 release hold decision",
            "Document the release decision",
            "What evidence would lift the R17 hold?",
            "June 10. Management deferred the June 11 release following INC-617. Resumption "
            "required a concurrent replay test and a named Operations owner. This decision "
            "authorizes no contract amendment.",
            ("incident", "verification", "handover"),
        ),
        Document(
            "closure",
            SUPPORT,
            "SUP-617 closure procedure",
            "Confirm customer follow-up",
            "What remains after the operations checkpoint?",
            "June 16. After the R17 observation window, request a customer receipt sample "
            "through the approved support channel. Keep SUP-617 pending until the customer "
            "confirms one acknowledgement. Do not claim a refund.",
            ("delivery",),
        ),
    ]


def validate(docs: list[Document]) -> None:
    keys = {d.key for d in docs}
    if len({(d.key, d.language) for d in docs}) != len(docs):
        raise ValueError("Duplicate active document")
    if len({d.body for d in docs}) != len(docs):
        raise ValueError("Duplicate body")
    for doc in docs:
        if set(doc.links) - keys or not all((doc.question, doc.purpose, doc.department, doc.body)):
            raise ValueError(f"Incomplete document {doc.identity}")
        if not chunk_document(parse_markdown(doc.render())):
            raise ValueError("No searchable text")
        if doc.language == "ar":
            original = next((d for d in docs if d.key == doc.key and d.language == "en"), None)
            if (
                original is None
                or original.version != doc.version
                or original.effective != doc.effective
                or original.status != doc.status
                or original.department != doc.department
                or original.permissions() != doc.permissions()
            ):
                raise ValueError(f"Translation metadata drift in {doc.key}")
            # Word boundaries miss digits attached to Arabic conjunctions. Compare
            # complete dates, amounts and repeated identifiers in either word order.
            numbers = re.compile(r"\d{4}-\d{2}-\d{2}|\d+(?:,\d{3})*(?:\.\d+)?")
            if Counter(numbers.findall(original.body)) != Counter(numbers.findall(doc.body)):
                raise ValueError(f"Translation numeric mismatch in {doc.key}")


def build(source: VerifiedSource, root: Path) -> list[Document]:
    ds = normalize(source)
    accounts, registry = account_records(ds, source)
    docs = financial(source, ds) + accounts + scenario(ds, registry[0]["customer"])
    validate(docs)
    root.mkdir(mode=0o700, parents=True, exist_ok=False)
    files = root / "candidate"
    files.mkdir()
    for doc in docs:
        (files / f"{doc.identity}.md").write_bytes(doc.render())
    invoices = {i.order_id: i for i in ds.invoices}
    reconciliation = [
        {
            "order": o.order_number,
            "order_date": o.order_date,
            "order_status": o.status,
            "customer_id": o.customer_id,
            "net": o.subtotal,
            "tax": o.tax,
            "gross": o.total,
            "invoice": i.invoice_number,
            "issue": i.issue_date,
            "due": i.due_date,
            "stored": i.status,
            "aging": aging(i.status, i.due_date, date.fromisoformat(REFERENCE)),
            "currency": i.currency,
            "invoice_amount": i.amount,
        }
        for o in ds.orders
        for i in [invoices[o.id]]
    ]
    for name, rows in (
        ("catalogue", catalogue(ds)),
        ("territories", registry),
        ("invoice-reconciliation", reconciliation),
    ):
        with (root / f"{name}.csv").open("w", newline="", encoding="utf-8") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
    manifest = [d.metadata() for d in docs]
    (root / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2))
    return docs


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    docs = build(verify_zip(args.archive, TABLES), args.output)
    print(f"{len({d.key for d in docs})} records, {len(docs)} editions")
    print(dict(Counter(d.department for d in docs if d.language == "en")))


if __name__ == "__main__":
    main()
