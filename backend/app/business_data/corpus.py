"""Build the expanded NileTech corpus privately from the pinned export. Never write to a tenant.

Each business record is counted once, in one of three collections:

* ``pack``: the 70 archive documents, byte for byte, shared as the original application
  shares them (``scripts/reference_pack_documents.py``);
* ``pilot``: the 27 candidate records of :mod:`app.business_data.pilot`, unchanged;
* ``corpus``: new records computed only from the archive's tables.

Every figure in a new record is computed from source rows, and every narrative sentence
restates a source field or a limit of the data. No salary, personal review text or
individual leave is published. Sales-derived finance records are bound to the
``sales.fulfilled`` dataset, so they disappear when ``dataset.query`` is revoked. The
output is a private review pack. It is not approved content.
"""

import argparse
import json
import re
import statistics
from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import UUID

from app.business_data.baseline import digest, summary
from app.business_data.model import REGION_COUNTRIES, Order, SalesDataset, normalize
from app.business_data.pilot import (
    EXEC,
    FINANCE,
    REFERENCE,
    SUPPORT,
    Document,
    family,
    validate,
)
from app.business_data.pilot import TABLES as PILOT_TABLES
from app.business_data.pilot import build as build_pilot
from app.business_data.source import VerifiedSource, sha256_hex, verify_zip
from app.documents.access import document_decision
from app.fixtures import (
    TenantFx,
    UserFx,
    fixture_id,
    load_foundation,
    resource_for,
    subject_for,
)
from app.security.policy import CLASSIFICATION_RANK, Grant, ResourceMeta

TABLES = (
    *PILOT_TABLES,
    "departments",
    "offices",
    "users",
    "employee_profiles",
    "budgets",
    "monthly_revenue",
    "expenses",
    "sales_targets",
    "training_records",
    "leave_requests",
    "leave_balances",
    "performance_reviews",
    "attendance_records",
    "vacancies",
    "news_items",
    "services",
    "public_products",
    "leadership_profiles",
    "roles",
    "permissions",
    "role_permissions",
    "user_roles",
)
TARGET = 400
BATCH = 40
DATASET_KEY = "sales.fulfilled"
REGIONS = ("EMEA", "EUROPE", "GULF", "NORTH_AFRICA")
CITY_AR = {"Cairo": "القاهرة", "Alexandria": "الإسكندرية", "Dubai": "دبي"}
DEPARTMENT_AR = {
    "customer-support": "دعم العملاء",
    "engineering": "الهندسة",
    "executive-management": "الإدارة التنفيذية",
    "finance": "المالية",
    "hr": "الموارد البشرية",
    "legal": "الشؤون القانونية",
    "operations": "العمليات",
    "sales": "المبيعات",
}
# Written translations of the six service lines in the services table.
SERVICE_AR = {
    "Business Process Automation": (
        "أتمتة العمليات التجارية",
        "استبدال الخطوات اليدوية في المكاتب الخلفية بسير عمل خاضع للحوكمة.",
    ),
    "Custom Software Engineering": (
        "هندسة البرمجيات المخصصة",
        "بناء أنظمة الأعمال وصيانتها من البداية إلى النهاية.",
    ),
    "Data Platform Engineering": (
        "هندسة منصات البيانات",
        "توحيد البيانات المتفرقة في طبقة تحليلات خاضعة للحوكمة.",
    ),
    "Systems Integration": (
        "تكامل الأنظمة",
        "ربط الأنظمة القائمة دون استبدالها.",
    ),
    "Cloud Migration": (
        "الترحيل إلى السحابة",
        "نقل أحمال العمل مع مسار تراجع موثق في كل مرحلة.",
    ),
    "Managed Support": (
        "الدعم المُدار",
        "تشغيل الأنظمة المسلّمة وتحسينها بشكل مستمر.",
    ),
}
FOUNDATION = load_foundation()
TENANT = FOUNDATION.tenants["niletech"]


@dataclass(frozen=True)
class Edition(Document):
    """A document with its collection, audience and provenance.

    ``audience``: ``department`` (the owning team), ``company`` (all staff), ``finance``
    (the finance reader, explicit deny kept), ``dataset`` (as ``finance`` and bound to the
    sales dataset) or ``nobody`` (no grant, as the archive's restricted payroll register).
    """

    collection: str = "corpus"
    audience: str = "department"
    classification: str = ""
    restricted: bool = True
    countries: tuple[str, ...] = ("*",)
    sources: tuple[str, ...] = ()
    raw: bytes | None = field(default=None, repr=False)

    @property
    def bound(self) -> bool:
        if self.collection == "pilot":
            return self.department == FINANCE
        return self.audience == "dataset"

    @property
    def label(self) -> str:
        return f"[NT-{self.collection.upper()}/{self.key}/{self.language}] {self.title}"

    def permissions(self) -> dict[str, Any]:
        if self.collection == "pilot":
            return super().permissions()
        if self.audience in ("finance", "dataset"):
            # The pilot's finance sharing: the finance reader, with the explicit deny kept.
            return Document(self.key, FINANCE, "", "", "", "").permissions()
        grants: list[dict[str, str]]
        if self.audience == "nobody":
            grants = []
        elif self.audience == "company":
            grants = [{"effect": "allow", "group": "all-staff"}]
        else:
            grants = [{"effect": "allow", "group": f"{self.department}-team"}]
        return {
            "classification": self.classification
            or ("confidential" if self.department == "legal" else "internal"),
            "department_restricted": self.restricted,
            "allowed_countries": list(self.countries),
            "grants": grants,
        }

    def render(self) -> bytes:
        return self.raw if self.raw is not None else super().render()

    def metadata(self) -> dict[str, Any]:
        fields = super().metadata()
        fields.pop("raw", None)
        return {
            **fields,
            "label": self.label,
            "dataset_bound": self.bound,
            "sources": list(self.sources),
            "sha256": sha256_hex(self.render()),
        }


def quarter(day: date) -> str:
    return f"{day.year}-Q{(day.month - 1) // 3 + 1}"


def fiscal_year(day: date) -> str:
    """NileTech's fiscal year runs July to June, as the budget periods do."""
    return f"FY{day.year + 1 if day.month >= 7 else day.year}"


def usd(value: Decimal) -> str:
    return f"USD {value:,.2f}"


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def listing(items: Iterable[str]) -> str:
    values = list(items)
    if len(values) < 2:
        return "".join(values)
    return ", ".join(values[:-1]) + " and " + values[-1]


class Source:
    """The verified tables, indexed once."""

    def __init__(self, source: VerifiedSource) -> None:
        self.raw = source
        self.ds: SalesDataset = normalize(source)
        rec = source.records
        self.departments = {d["id"]: d for d in rec("departments")}
        self.dept_key = {
            i: d["name"].lower().replace(" ", "-") for i, d in self.departments.items()
        }
        self.offices = {o["id"]: o for o in rec("offices")}
        self.users = {u["id"]: u for u in rec("users")}
        self.profiles = {p["user_id"]: p for p in rec("employee_profiles")}
        self.salaries = {p["salary_amount"] for p in rec("employee_profiles")}
        self.invoices = {i.order_id: i for i in self.ds.invoices}
        self.products = {p.id: p for p in self.ds.products}
        self.customers = {c.id: c for c in self.ds.customers}
        self.lines: defaultdict[UUID, list[Any]] = defaultdict(list)
        for line in self.ds.order_lines:
            self.lines[line.order_id].append(line)

    def rows(self, table: str) -> list[dict[str, Any]]:
        return self.raw.records(table)

    def person(self, user_id: str | None) -> str:
        if not user_id or user_id not in self.users:
            return "not recorded"
        user = self.users[user_id]
        title = self.profiles.get(user_id, {}).get("job_title", "role not recorded")
        city = self.offices[user["office_id"]]["city"] if user.get("office_id") else "no"
        return f"{user['full_name']}, {title}, {city} office"

    def fulfilled(self) -> list[Order]:
        return [o for o in self.ds.orders if o.status == "FULFILLED"]


def pack_documents(src: Source) -> list[Edition]:
    """The archive's own documents, shared exactly as the original application shares them."""

    docs = []
    for row in sorted(src.rows("documents"), key=lambda r: r["storage_key"]):
        data = src.raw.files["documents/" + row["storage_key"]]
        if sha256_hex(data) != row["content_sha256"]:
            raise ValueError(f"Archive document digest mismatch: {row['storage_key']}")
        classification = row["classification"].lower()
        contract = row["document_type"] == "CONTRACT"
        restricted = classification == "restricted"
        docs.append(
            Edition(
                Path(row["storage_key"]).stem,
                src.dept_key[row["department_id"]],
                row["title"],
                row["document_type"].lower(),
                f"What does {row['title']} say?",
                data.decode(),
                collection="pack",
                audience="nobody" if restricted else "company",
                classification=classification,
                restricted=contract or restricted,
                countries=(row["country"],) if contract and row["country"] else ("*",),
                sources=(f"documents/{row['id']}",),
                raw=data,
                effective=REFERENCE,
                status="source",
            )
        )
    return docs


def account_profiles(src: Source, contracts: dict[str, str]) -> list[Edition]:
    orders: defaultdict[UUID, list[Order]] = defaultdict(list)
    for order in src.ds.orders:
        orders[order.customer_id].append(order)
    docs = []
    for c in sorted(src.ds.customers, key=lambda c: c.name):
        code = re.search(r"\((NT-\d+)\)", c.name)
        if code is None:
            raise ValueError(f"Customer without an account code: {c.name}")
        group = sorted(orders[c.id], key=lambda o: (o.order_date, o.order_number))
        status = Counter(o.status for o in group)
        families: defaultdict[str, set[str]] = defaultdict(set)
        for o in group:
            for line in src.lines[o.id]:
                p = src.products[line.product_id]
                families[family(p.name)].add(p.sku)
        owner = str(c.account_owner_source_id) if c.account_owner_source_id else None
        other_rep = sum(o.sales_rep_source_id != c.account_owner_source_id for o in group)
        match = [k for k, name in contracts.items() if name.casefold() == c.name.casefold()]
        territory = (
            ""
            if c.country in REGION_COUNTRIES.get(c.region, ())
            else " The country is outside the recorded region, so the territory needs review "
            "before any reassignment. Do not remap it from the country alone."
        )
        history = (
            f"Between {group[0].order_date} and {group[-1].order_date} the account placed "
            f"{len(group)} orders: {status['FULFILLED']} fulfilled, {status['PENDING']} pending "
            f"and {status['CANCELLED']} cancelled."
            if group
            else "No orders are recorded between July 2024 and June 2026."
        )
        if other_rep:
            history += (
                f" {other_rep} of them were booked by a representative other than the "
                "account owner."
            )
        products = "; ".join(
            f"{name} ({', '.join(sorted(skus))})" for name, skus in sorted(families.items())
        )
        docs.append(
            Edition(
                f"account-profile-{code.group(1).lower()}",
                "sales",
                f"{c.name} account profile",
                "Brief the account team",
                f"Which products has {c.name} ordered?",
                f"{c.name} has been a customer since {c.since_date}. Recorded country "
                f"{c.country}, recorded sales region {c.region}.{territory}\n\n"
                f"Account owner: {src.person(owner)}.\n\n{history}\n\n"
                f"Products ordered: {products or 'none'}.\n\n"
                + (
                    f"Contract register: exact counterparty match {', '.join(match)}."
                    if match
                    else "Contract register: no exact counterparty match among the 60 "
                    "contracts, so no signed terms or renewal date are on file for this account."
                )
                + " Order values, invoices and balances are held by Finance and are not "
                "part of this profile.",
                links=("products", *match),
                sources=("customers", "orders", "order_lines", "products", "users", "contracts"),
            )
        )
    return docs


def monthly_close(src: Source) -> list[Edition]:
    revenue = {(r["year_month"], r["region"]): r for r in src.rows("monthly_revenue")}
    months = sorted({o.order_date.strftime("%Y-%m") for o in src.ds.orders})
    docs = []
    for month in months:
        group = [o for o in src.ds.orders if o.order_date.strftime("%Y-%m") == month]
        done = [o for o in group if o.status == "FULFILLED"]
        status = Counter(o.status for o in group)
        gross = sum((o.total for o in group), Decimal(0))
        if gross != sum(
            (Decimal(r["revenue_amount"]) for (m, _), r in revenue.items() if m == month),
            Decimal(0),
        ):
            raise ValueError(f"Monthly revenue table does not reconcile for {month}")
        by_region = {
            r: sum((o.subtotal for o in done if o.region == r), Decimal(0)) for r in REGIONS
        }
        issued = [i for i in src.ds.invoices if i.issue_date.strftime("%Y-%m") == month]
        largest = max(done, key=lambda o: (o.subtotal, o.order_number))
        day = date.fromisoformat(month + "-01")
        name = day.strftime("%B %Y")
        docs.append(
            Edition(
                f"sales-{month}",
                FINANCE,
                f"{name} fulfilled sales close",
                "Month-end sales tie-out",
                f"What were fulfilled net sales in {name}?",
                f"By order date in {name}: {len(done)} fulfilled orders, "
                f"{usd(sum((o.subtotal for o in done), Decimal(0)))} before tax and "
                f"{usd(sum((o.tax for o in done), Decimal(0)))} tax. {status['PENDING']} pending "
                f"and {status['CANCELLED']} cancelled orders are excluded from fulfilled sales."
                "\n\nFulfilled net by recorded region: "
                + "; ".join(f"{r} {usd(v)}" for r, v in by_region.items())
                + f".\n\nBooked value across all statuses including tax was {usd(gross)} over "
                f"{len(group)} orders. This matches the source monthly revenue table.\n\n"
                f"Invoices issued in the month: {len(issued)}, "
                f"{usd(sum((i.amount for i in issued), Decimal(0)))} with tax. Largest "
                f"fulfilled order {largest.order_number} on {largest.order_date}, net "
                f"{usd(largest.subtotal)}, invoice {src.invoices[largest.id].invoice_number}. "
                "Cash receipts are not recorded in the source.",
                links=(f"sales-{quarter(day).lower()}",),
                audience="dataset",
                sources=("orders", "invoices", "monthly_revenue"),
            )
        )
    return docs


def regional_quarters(src: Source) -> list[Edition]:
    done = src.fulfilled()
    quarters = sorted({quarter(o.order_date) for o in done})
    docs = []
    for q in quarters:
        in_q = [o for o in done if quarter(o.order_date) == q]
        total = sum((o.subtotal for o in in_q), Decimal(0))
        for region in REGIONS:
            group = [o for o in in_q if o.region == region]
            net = sum((o.subtotal for o in group), Decimal(0))
            per: defaultdict[UUID, list[Order]] = defaultdict(list)
            for o in group:
                per[o.customer_id].append(o)
            top_id, top = max(
                per.items(), key=lambda kv: (sum(o.subtotal for o in kv[1]), str(kv[0]))
            )
            countries = Counter(src.customers[i].country for i in per)
            outside = sum(
                src.customers[i].country not in REGION_COUNTRIES.get(region, ()) for i in per
            )
            docs.append(
                Edition(
                    f"sales-{q.lower()}-{slug(region)}",
                    FINANCE,
                    f"{q} {region} fulfilled sales",
                    "Regional quarter tie-out",
                    f"What were {region} fulfilled sales in {q}?",
                    f"Recorded region {region}, by order date in {q}: {len(group)} fulfilled "
                    f"orders from {len(per)} customers, {usd(net)} before tax, "
                    f"{net / total * 100:.1f}% of the quarter's fulfilled net sales.\n\n"
                    f"Largest account in the region this quarter: "
                    f"{src.customers[top_id].name} with "
                    f"{usd(sum((o.subtotal for o in top), Decimal(0)))} across {len(top)} "
                    f"fulfilled orders.\n\nCustomer countries: "
                    + ", ".join(f"{k} {v}" for k, v in sorted(countries.items()))
                    + f". {outside} of these customers have a country outside the recorded "
                    "region. The region is reported as recorded and is not remapped.",
                    links=(f"sales-{q.lower()}",),
                    audience="dataset",
                    sources=("orders", "customers"),
                )
            )
    return docs


def budgets(src: Source) -> list[Edition]:
    by_quarter: defaultdict[tuple[str, str], Decimal] = defaultdict(Decimal)
    for b in src.rows("budgets"):
        by_quarter[(src.dept_key[b["department_id"]], b["period_start"])] += Decimal(
            b["allocated_amount"]
        )
    spend: defaultdict[tuple[str, str, str], Decimal] = defaultdict(Decimal)
    categories: defaultdict[tuple[str, str], Counter[str]] = defaultdict(Counter)
    for e in src.rows("expenses"):
        day = date.fromisoformat(e["expense_date"])
        dept = src.dept_key[e["department_id"]]
        start = date(day.year, 3 * ((day.month - 1) // 3) + 1, 1).isoformat()
        spend[(dept, start, e["status"])] += Decimal(e["amount"])
        if e["status"] == "APPROVED":
            categories[(dept, fiscal_year(day))][e["category"]] += int(Decimal(e["amount"]))
    docs = []
    for dept_id, dept in sorted(src.dept_key.items(), key=lambda kv: kv[1]):
        name = src.departments[dept_id]["name"]
        for fy in ("FY2025", "FY2026"):
            starts = sorted(
                s for (d, s) in by_quarter if d == dept and fiscal_year(date.fromisoformat(s)) == fy
            )
            alloc = sum((by_quarter[(dept, s)] for s in starts), Decimal(0))
            totals = {
                status: sum((spend[(dept, s, status)] for s in starts), Decimal(0))
                for status in ("APPROVED", "SUBMITTED", "REJECTED")
            }
            over = [
                quarter(date.fromisoformat(s))
                for s in starts
                if spend[(dept, s, "APPROVED")] > by_quarter[(dept, s)]
            ]
            top = categories[(dept, fy)].most_common(3)
            year = int(fy[2:])
            docs.append(
                Edition(
                    f"budget-{fy.lower()}-{dept}",
                    FINANCE,
                    f"{name} budget and spend {fy}",
                    "Department budget review",
                    f"How much of the {name} budget was spent in {fy}?",
                    f"{fy} runs from {year - 1}-07-01 to {year}-06-30. Allocated budget "
                    f"{usd(alloc)}. Approved expenses {usd(totals['APPROVED'])}, "
                    f"{totals['APPROVED'] / alloc * 100:.1f}% of the allocation. Submitted and "
                    f"awaiting approval {usd(totals['SUBMITTED'])}. Rejected "
                    f"{usd(totals['REJECTED'])}.\n\nBy quarter, allocated then approved: "
                    + "; ".join(
                        f"{quarter(date.fromisoformat(s))} {usd(by_quarter[(dept, s)])} / "
                        f"{usd(spend[(dept, s, 'APPROVED')])}"
                        for s in starts
                    )
                    + ".\n\n"
                    + (
                        f"Approved spend exceeded the allocation in {listing(over)}. "
                        if over
                        else "Approved spend stayed within the allocation in every quarter. "
                    )
                    + "Largest approved categories: "
                    + ", ".join(f"{k.replace('_', ' ').lower()} USD {v:,}" for k, v in top)
                    + ". Spend is counted by expense date. Allocations are budgets, not cash.",
                    links=tuple(f"spend-{slug(k)}" for k, _ in top),
                    audience="finance",
                    sources=("budgets", "expenses", "departments"),
                )
            )
    return docs


def spend_categories(src: Source) -> list[Edition]:
    rows = src.rows("expenses")
    docs = []
    for category in sorted({e["category"] for e in rows}):
        group = [e for e in rows if e["category"] == category]
        approved: defaultdict[tuple[str, str], Decimal] = defaultdict(Decimal)
        for e in group:
            if e["status"] == "APPROVED":
                day = date.fromisoformat(e["expense_date"])
                approved[(src.departments[e["department_id"]]["name"], fiscal_year(day))] += (
                    Decimal(e["amount"])
                )
        status = Counter(e["status"] for e in group)
        rejected = sum(
            (Decimal(e["amount"]) for e in group if e["status"] == "REJECTED"), Decimal(0)
        )
        largest = max(
            (e for e in group if e["status"] == "APPROVED"),
            key=lambda e: (Decimal(e["amount"]), e["id"]),
        )
        label = category.replace("_", " ").lower()
        fy = {
            y: sum((v for (_, f), v in approved.items() if f == y), Decimal(0))
            for y in ("FY2025", "FY2026")
        }
        links = ["policy-expense"] + (["policy-travel"] if category == "TRAVEL" else [])
        docs.append(
            Edition(
                f"spend-{slug(category)}",
                FINANCE,
                f"{label.capitalize()} expense review FY2025 and FY2026",
                "Expense category review",
                f"How much {label} spend was approved?",
                f"{len(group)} {label} claims dated 2024-07-01 to 2026-06-30: "
                f"{status['APPROVED']} approved, {status['SUBMITTED']} awaiting approval and "
                f"{status['REJECTED']} rejected ({usd(rejected)}). Approved {label} spend was "
                f"{usd(fy['FY2025'])} in FY2025 and {usd(fy['FY2026'])} in FY2026.\n\n"
                "Approved by department: "
                + "; ".join(
                    f"{d} FY2025 {usd(approved[(d, 'FY2025')])}, FY2026 "
                    f"{usd(approved[(d, 'FY2026')])}"
                    for d in sorted({d for d, _ in approved})
                )
                + f".\n\nLargest approved claim {usd(Decimal(largest['amount']))} on "
                f"{largest['expense_date']} by "
                f"{src.departments[largest['department_id']]['name']}. Claims are counted by "
                "expense date. Individual claimants are not listed here.",
                links=tuple(links),
                audience="finance",
                sources=("expenses", "departments"),
            )
        )
    return docs


def product_sheets(src: Source) -> list[Edition]:
    public = {p["name"]: p for p in src.rows("public_products")}
    by_product: defaultdict[UUID, list[Order]] = defaultdict(list)
    units: Counter[UUID] = Counter()
    for o in src.ds.orders:
        for line in src.lines[o.id]:
            by_product[line.product_id].append(o)
            if o.status == "FULFILLED":
                units[line.product_id] += line.quantity
    docs = []
    for p in sorted(src.ds.products, key=lambda p: p.sku):
        group = sorted({o.id: o for o in by_product[p.id]}.values(), key=lambda o: o.order_date)
        siblings = [
            f"{s.sku} {s.tier}"
            for s in sorted(src.ds.products, key=lambda s: s.sku)
            if s.name == p.name and s.id != p.id
        ]
        pitch = public.get(family(p.name))
        docs.append(
            Edition(
                f"sku-{p.sku.lower()}",
                "sales",
                f"{p.sku} {p.name} {p.tier}",
                "Quote by exact SKU",
                f"What is the list price of {p.sku}?",
                f"{p.sku} is the {p.tier} tier of {p.name}, in the {family(p.name)} family. "
                f"The product table lists a unit price of {usd(p.unit_price)}. The billing unit "
                f"and service period are not recorded. Status: "
                f"{'active' if p.is_active else 'inactive'}.\n\n"
                + (f"Public description of the family: {pitch['description']}\n\n" if pitch else "")
                + (
                    f"Included in {len(group)} orders "
                    f"({sum(o.status == 'FULFILLED' for o in group)} fulfilled) between "
                    f"{group[0].order_date} and {group[-1].order_date}, {units[p.id]} units on "
                    "fulfilled orders."
                    if group
                    else "No orders include this SKU."
                )
                + (f" Other tiers of {p.name}: {', '.join(siblings)}." if siblings else "")
                + "\n\nA numbered variant does not establish its billing period. Quote by "
                "exact SKU and confirm the unit, period and scope in writing.",
                links=("products",),
                sources=("products", "public_products", "orders", "order_lines"),
            )
        )
    return docs


def families(src: Source) -> tuple[list[Edition], list[Edition]]:
    done = src.fulfilled()
    public = {p["name"]: p for p in src.rows("public_products")}
    names = sorted({family(p.name) for p in src.ds.products})
    quarters = sorted({quarter(o.order_date) for o in done})
    overall = sum((o.subtotal for o in done), Decimal(0))
    finance, engineering = [], []
    for name in names:
        members = sorted(
            (p for p in src.ds.products if family(p.name) == name), key=lambda p: p.sku
        )
        ids = {p.id for p in members}
        net: defaultdict[str, Decimal] = defaultdict(Decimal)
        per_sku: defaultdict[str, Decimal] = defaultdict(Decimal)
        qty = 0
        for o in done:
            for line in src.lines[o.id]:
                if line.product_id in ids:
                    if line.quantity * line.unit_price != line.line_total:
                        raise ValueError("Line total does not reconcile")
                    net[quarter(o.order_date)] += line.line_total
                    per_sku[src.products[line.product_id].sku] += line.line_total
                    qty += line.quantity
        total = sum(net.values(), Decimal(0))
        best = max(per_sku.items(), key=lambda kv: (kv[1], kv[0]))
        key = slug(name)
        finance.append(
            Edition(
                f"family-{key}",
                FINANCE,
                f"{name} family fulfilled sales",
                "Product family tie-out",
                f"What were fulfilled sales of the {name} family?",
                f"Fulfilled order lines for the {name} family, July 2024 to June 2026: "
                f"{usd(total)} before tax over {qty} units, {total / overall * 100:.1f}% of all "
                f"fulfilled net sales. Largest SKU {best[0]} with {usd(best[1])}.\n\nBy order "
                "quarter: " + "; ".join(f"{q} {usd(net[q])}" for q in quarters) + ".\n\nEvery "
                "line total equals quantity times unit price. A family total is not a "
                "subscription or contract value.",
                links=tuple(f"sku-{p.sku.lower()}" for p in members),
                audience="dataset",
                sources=("products", "orders", "order_lines"),
            )
        )
        generations: defaultdict[str, list[str]] = defaultdict(list)
        for p in members:
            generations[p.name].append(f"{p.sku} {p.tier}{'' if p.is_active else ' (inactive)'}")
        pitch = public.get(name)
        engineering.append(
            Edition(
                f"line-{key}",
                "engineering",
                f"{name} product line register",
                "Map SKUs to product generations",
                f"Which generations of {name} exist?",
                (f"{pitch['tagline']} " if pitch else "")
                + f"The product table records {len(generations)} generation"
                f"{'s' if len(generations) != 1 else ''} of {name}: "
                + "; ".join(f"{g}: {', '.join(skus)}" for g, skus in generations.items())
                + ".\n\nGenerations are distinguished only by a numeric suffix. The source "
                "holds no release dates, version numbers, support windows or technical "
                "specifications, so none may be inferred from the suffix.",
                links=tuple(f"sku-{p.sku.lower()}" for p in members),
                sources=("products", "public_products"),
            )
        )
    return finance, engineering


def staffing(src: Source) -> list[Edition]:
    vacancies = src.rows("vacancies")
    docs = []
    for dept_id, dept in sorted(src.dept_key.items(), key=lambda kv: kv[1]):
        row = src.departments[dept_id]
        people = [u for u in src.users.values() if u["department_id"] == dept_id]
        kinds = Counter(u["employment_type"] for u in people)
        offices = Counter(src.offices[u["office_id"]]["city"] for u in people)
        titles = Counter(src.profiles[u["id"]]["job_title"] for u in people)
        hires = Counter(src.profiles[u["id"]]["hire_date"][:4] for u in people)
        home = src.offices[row["office_id"]]["city"]
        head = src.users[row["head_user_id"]]
        head_title = src.profiles[head["id"]]["job_title"]
        open_roles = [
            (v["title"], src.offices[v["office_id"]]["city"])
            for v in vacancies
            if v["department_id"] == dept_id and v["is_open"]
        ]
        cities = ("Cairo", "Alexandria", "Dubai")
        en = (
            f"As of {REFERENCE} {row['name']} has {len(people)} employees: "
            f"{kinds['FULL_TIME']} full-time, {kinds['PART_TIME']} part-time and "
            f"{kinds['CONTRACT']} contract. By office: "
            + ", ".join(f"{c} {offices[c]}" for c in cities)
            + f". Department head: {head['full_name']}, {head_title}. Home office: {home}."
            "\n\nJob titles: "
            + ", ".join(f"{t} ({n})" for t, n in sorted(titles.items()))
            + ".\n\nHires by year: "
            + ", ".join(f"{y}: {n}" for y, n in sorted(hires.items()))
            + ".\n\nOpen vacancies: "
            + (", ".join(f"{t} in {c}" for t, c in open_roles) if open_roles else "none")
            + ".\n\nSalary data is held in the restricted payroll records and is not part of "
            "this profile."
        )
        ar = (
            f"حتى {REFERENCE} يعمل في إدارة {DEPARTMENT_AR[dept]} {len(people)} موظفًا: "
            f"{kinds['FULL_TIME']} بدوام كامل و{kinds['PART_TIME']} بدوام جزئي و"
            f"{kinds['CONTRACT']} بعقد. التوزيع حسب المكتب: "
            + "، ".join(f"{CITY_AR[c]} {offices[c]}" for c in cities)
            + f". رئيس الإدارة: {head['full_name']}، {head_title}. المكتب الرئيسي للإدارة: "
            f"{CITY_AR[home]}.\n\n"
            f"المسميات الوظيفية: "
            + "، ".join(f"{t} ({n})" for t, n in sorted(titles.items()))
            + ".\n\n"
            "التعيينات حسب السنة: "
            + "، ".join(f"{y}: {n}" for y, n in sorted(hires.items()))
            + ".\n\n"
            "الوظائف الشاغرة: "
            + (
                "، ".join(f"{t} في {CITY_AR[c]}" for t, c in open_roles)
                if open_roles
                else "لا توجد"
            )
            + ".\n\n"
            "بيانات الرواتب محفوظة في سجلات الرواتب المقيدة وليست جزءًا من هذا الملف."
        )
        english = Edition(
            f"staffing-{dept}",
            "hr",
            f"{row['name']} staffing profile",
            "Plan staffing",
            f"How many people work in {row['name']}?",
            en,
            links=tuple(
                f"vacancy-{slug(v['title'])}-{src.offices[v['office_id']]['code'].lower()}"
                for v in vacancies
                if v["department_id"] == dept_id
            ),
            sources=("users", "employee_profiles", "departments", "offices", "vacancies"),
        )
        docs.append(english)
        docs.append(
            replace(
                english,
                title=f"ملف التوظيف لإدارة {DEPARTMENT_AR[dept]}",
                purpose="تخطيط التوظيف",
                question=f"كم عدد العاملين في إدارة {DEPARTMENT_AR[dept]}؟",
                body=ar,
                language="ar",
            )
        )
    return docs


def training(src: Source) -> list[Edition]:
    rows = src.rows("training_records")
    docs = []
    for course in sorted({r["course_name"] for r in rows}):
        group = [r for r in rows if r["course_name"] == course]
        outcome = Counter(r["outcome"] for r in group)
        providers = Counter(r["provider"] for r in group)
        scores = [r["score"] for r in group if r["outcome"] == "PASSED" and r["score"] is not None]
        depts = Counter(
            src.departments[src.users[r["user_id"]]["department_id"]]["name"] for r in group
        )
        docs.append(
            Edition(
                f"training-{slug(course)}",
                "hr",
                f"{course} training record summary",
                "Track course completion",
                f"How many employees passed {course}?",
                f"{len(group)} {course} records between "
                f"{min(r['completed_on'] for r in group)} and "
                f"{max(r['completed_on'] for r in group)}: {outcome['PASSED']} passed and "
                f"{outcome['ATTENDED']} attended without a pass. Average score on passed "
                f"records {statistics.mean(scores):.1f}.\n\nProviders: "
                + ", ".join(f"{k} {v}" for k, v in sorted(providers.items()))
                + ".\n\nBy department: "
                + ", ".join(f"{k} {v}" for k, v in sorted(depts.items()))
                + ". Individual results stay in the HR system.",
                sources=("training_records", "users", "departments"),
            )
        )
    return docs


def leave(src: Source) -> list[Edition]:
    requests = src.rows("leave_requests")
    balances = src.rows("leave_balances")
    docs = []
    for dept_id, dept in sorted(src.dept_key.items(), key=lambda kv: kv[1]):
        name = src.departments[dept_id]["name"]
        mine = {u for u, row in src.users.items() if row["department_id"] == dept_id}
        rows = [r for r in requests if r["user_id"] in mine]
        parts = []
        for fy in ("FY2025", "FY2026"):
            group = [r for r in rows if fiscal_year(date.fromisoformat(r["start_date"])) == fy]
            days: Counter[str] = Counter()
            for r in group:
                if r["status"] == "APPROVED":
                    days[r["leave_type"]] += r["days_count"]
            status = Counter(r["status"] for r in group)
            parts.append(
                f"{fy}: {len(group)} requests, approved annual leave {days['ANNUAL']} days and "
                f"approved sick leave {days['SICK']} days. {status['PENDING']} pending, "
                f"{status['REJECTED']} rejected and {status['CANCELLED']} cancelled."
            )
        annual = [b for b in balances if b["user_id"] in mine and b["leave_type"] == "ANNUAL"]
        low = sum(b["remaining_days"] <= 2 for b in annual)
        docs.append(
            Edition(
                f"leave-{dept}",
                "hr",
                f"{name} leave summary FY2025 and FY2026",
                "Plan cover and leave",
                f"How much leave did {name} take?",
                " ".join(parts)
                + f"\n\n2026 annual leave balances for {len(annual)} employees: entitlement "
                f"{sum(b['entitlement_days'] for b in annual)} days, used "
                f"{sum(b['used_days'] for b in annual)} days, remaining "
                f"{sum(b['remaining_days'] for b in annual)} days. {low} employees have two days "
                "or fewer remaining. Requests are counted by start date. Entitlements follow "
                "the Leave Policy.",
                links=("policy-leave",),
                sources=("leave_requests", "leave_balances", "users"),
            )
        )
    return docs


def reviews(src: Source) -> list[Edition]:
    rows = src.rows("performance_reviews")
    docs = []
    for fy in ("FY2025", "FY2026"):
        group = [r for r in rows if fiscal_year(date.fromisoformat(r["period_start"])) == fy]
        cycles = Counter(f"{r['period_start']} to {r['period_end']}" for r in group)
        per: defaultdict[str, Counter[int]] = defaultdict(Counter)
        for r in group:
            per[src.departments[src.users[r["user_id"]]["department_id"]]["name"]][r["rating"]] += 1
        overall = Counter(r["rating"] for r in group)
        docs.append(
            Edition(
                f"reviews-{fy.lower()}",
                "hr",
                f"Performance review cycles {fy}",
                "Calibrate review outcomes",
                f"How were ratings distributed in {fy}?",
                f"{len(group)} reviews in {fy}: "
                + "; ".join(f"{c} {n}" for c, n in sorted(cycles.items()))
                + ". Ratings run from 1 to 5. Overall: "
                + ", ".join(f"rating {k} {overall[k]}" for k in range(1, 6))
                + ".\n\nBy department: "
                + "; ".join(
                    f"{d} " + ", ".join(f"{k}: {c[k]}" for k in range(1, 6))
                    for d, c in sorted(per.items())
                )
                + ".\n\nThe source review summaries are placeholder text and must not be quoted "
                "as feedback. Individual ratings stay in the HR system.",
                sources=("performance_reviews", "users", "departments"),
            )
        )
    return docs


def attendance(src: Source) -> Edition:
    rows = src.rows("attendance_records")
    per: defaultdict[str, Counter[str]] = defaultdict(Counter)
    hours: defaultdict[str, list[Decimal]] = defaultdict(list)
    for r in rows:
        dept = src.departments[src.users[r["user_id"]]["department_id"]]["name"]
        per[dept][r["status"]] += 1
        if r["status"] in ("PRESENT", "REMOTE") and r["hours_worked"] is not None:
            hours[dept].append(Decimal(r["hours_worked"]))
    total = Counter(r["status"] for r in rows)
    return Edition(
        "attendance-2026-h1",
        "hr",
        "Attendance and remote work January to June 2026",
        "Review attendance patterns",
        "How many remote days were recorded in 2026?",
        f"{len(rows)} attendance records from {min(r['work_date'] for r in rows)} to "
        f"{max(r['work_date'] for r in rows)}: {total['PRESENT']} present, {total['REMOTE']} "
        f"remote and {total['LEAVE']} leave days.\n\nBy department, present / remote / leave "
        "and average hours on worked days: "
        + "; ".join(
            f"{d} {c['PRESENT']} / {c['REMOTE']} / {c['LEAVE']}, "
            f"{sum(hours[d], Decimal(0)) / len(hours[d]):.2f} hours"
            for d, c in sorted(per.items())
        )
        + ". Remote days follow the Remote Work Policy.",
        links=("policy-remote-work",),
        sources=("attendance_records", "users", "departments"),
    )


def vacancies(src: Source) -> list[Edition]:
    docs = []
    for v in sorted(src.rows("vacancies"), key=lambda v: (v["title"], v["posted_on"])):
        office = src.offices[v["office_id"]]
        dept = src.dept_key[v["department_id"]]
        docs.append(
            Edition(
                f"vacancy-{slug(v['title'])}-{office['code'].lower()}",
                "hr",
                f"{v['title']} vacancy, {office['city']}",
                "Advertise an internal vacancy",
                f"Is there an open {v['title']} role in {office['city']}?",
                f"{v['description']}\n\nDepartment: {src.departments[v['department_id']]['name']}. "
                f"Office: {office['city']}, {office['address']}. Posted {v['posted_on']}. "
                f"Status: {'open' if v['is_open'] else 'closed'}. The source records no salary, "
                "grade or closing date for this vacancy.",
                links=(f"office-{office['code'].lower()}", f"staffing-{dept}"),
                audience="company",
                restricted=False,
                sources=("vacancies", "offices", "departments"),
            )
        )
    return docs


def offices(src: Source) -> list[Edition]:
    docs = []
    for o in sorted(src.offices.values(), key=lambda o: o["code"]):
        people = Counter(
            src.departments[u["department_id"]]["name"]
            for u in src.users.values()
            if u["office_id"] == o["id"]
        )
        based = sorted(d["name"] for d in src.departments.values() if d["office_id"] == o["id"])
        based_ar = sorted(
            DEPARTMENT_AR[src.dept_key[d["id"]]]
            for d in src.departments.values()
            if d["office_id"] == o["id"]
        )
        roles = [v["title"] for v in src.rows("vacancies") if v["office_id"] == o["id"]]
        total = sum(people.values())
        kind = "headquarters" if o["is_headquarters"] else "regional office"
        en = (
            f"The {o['city']} office ({o['code']}) is NileTech's {kind}. Address: "
            f"{o['address']}, country {o['country']}. Home office of "
            + (listing(based) if based else "no department")
            + f".\n\n{total} employees are based here: "
            + ", ".join(f"{d} {n}" for d, n in sorted(people.items()))
            + f".\n\nOpen vacancies in {o['city']}: {len(roles)}"
            + (f" ({', '.join(sorted(roles))})" if roles else "")
            + "."
        )
        kind_ar = "المقر الرئيسي" if o["is_headquarters"] else "مكتب إقليمي"
        ar = (
            f"مكتب {CITY_AR[o['city']]} ({o['code']}) هو {kind_ar} لشركة NileTech. العنوان: "
            f"{o['address']}، الدولة {o['country']}. المكتب الرئيسي لإدارات: "
            + ("، ".join(based_ar) if based_ar else "لا توجد")
            + f".\n\n"
            f"يعمل هنا {total} موظفًا: "
            + "، ".join(
                f"{DEPARTMENT_AR[src.dept_key[i]]} {people[d['name']]}"
                for i, d in sorted(src.departments.items(), key=lambda kv: kv[1]["name"])
                if people[d["name"]]
            )
            + f".\n\n"
            f"الوظائف الشاغرة في {CITY_AR[o['city']]}: {len(roles)}"
            + (f" ({', '.join(sorted(roles))})" if roles else "")
            + "."
        )
        english = Edition(
            f"office-{o['code'].lower()}",
            "operations",
            f"{o['city']} office profile",
            "Orient staff and visitors",
            f"Where is the {o['city']} office?",
            en,
            links=tuple(
                f"vacancy-{slug(v['title'])}-{o['code'].lower()}"
                for v in src.rows("vacancies")
                if v["office_id"] == o["id"]
            ),
            audience="company",
            restricted=False,
            sources=("offices", "users", "departments", "vacancies"),
        )
        docs.append(english)
        docs.append(
            replace(
                english,
                title=f"ملف مكتب {CITY_AR[o['city']]}",
                purpose="تعريف الموظفين والزوار",
                question=f"أين يقع مكتب {CITY_AR[o['city']]}؟",
                body=ar,
                language="ar",
            )
        )
    return docs


def company(src: Source) -> list[Edition]:
    leaders = sorted(src.rows("leadership_profiles"), key=lambda r: r["display_order"])
    docs = [
        Edition(
            "leadership",
            EXEC,
            "NileTech leadership team",
            "Introduce the leadership team",
            "Who leads NileTech's finance function?",
            "The leadership team as published on 2026-06-30:\n\n"
            + "\n".join(
                f"- {r['public_title']}: {src.users[r['user_id']]['full_name']}, "
                f"{src.offices[src.users[r['user_id']]['office_id']]['city']} office. {r['bio']}"
                for r in leaders
            ),
            audience="company",
            restricted=False,
            sources=("leadership_profiles", "users", "offices"),
        )
    ]
    news: defaultdict[str, list[dict[str, Any]]] = defaultdict(list)
    for item in src.rows("news_items"):
        news[re.sub(r" \(\d+\)$", "", item["headline"])].append(item)
    for headline, items in sorted(news.items()):
        items.sort(key=lambda i: i["published_on"])
        bodies = {i["body"] for i in items}
        repeated = (
            f" The source lists this announcement {len(items)} times with the same text, the "
            "later entries marked with a number. Confirm the correct date with the "
            "communications team before citing it."
            if len(items) > 1 and len(bodies) == 1
            else ""
        )
        docs.append(
            Edition(
                f"news-{slug(headline.replace('NileTech Solutions ', ''))}",
                EXEC,
                headline,
                "Company announcement",
                f"When did NileTech announce that it {headline.split(' ', 2)[2]}?",
                f"{items[0]['body']}\n\nPublished on "
                + listing(i["published_on"] for i in items)
                + "."
                + repeated,
                audience="company",
                restricted=False,
                sources=("news_items",),
            )
        )
    for s in sorted(src.rows("services"), key=lambda s: s["display_order"]):
        name_ar, summary_ar = SERVICE_AR[s["name"]]
        rest = s["description"].removeprefix(s["summary"]).strip()
        if rest != "Delivered by a dedicated team, with support continuing after handover.":
            raise ValueError(f"Untranslated service description: {s['name']}")
        english = Edition(
            f"service-{slug(s['name'])}",
            EXEC,
            f"{s['name']} service line",
            "Describe a service line",
            f"What does the {s['name']} service cover?",
            f"{s['description']}\n\nService line {s['display_order'] + 1} of 6 in the "
            "published service catalogue. The catalogue records no pricing, durations or "
            "named delivery teams.",
            links=("company",),
            audience="company",
            restricted=False,
            sources=("services",),
        )
        docs.append(english)
        docs.append(
            replace(
                english,
                title=f"خط خدمة {name_ar}",
                purpose="وصف خط الخدمة",
                question=f"ما الذي تشمله خدمة {name_ar}؟",
                body=f"{summary_ar} يقدّمها فريق مخصص، ويستمر الدعم بعد التسليم.\n\n"
                f"خط الخدمة "
                f"{s['display_order'] + 1} من 6 في كتالوج الخدمات المنشور. لا يسجل الكتالوج "
                "أسعارًا أو مددًا أو فرق تنفيذ محددة.",
                language="ar",
            )
        )
    return docs


def targets(src: Source) -> list[Edition]:
    rows = src.rows("sales_targets")
    docs = []
    for start in sorted({r["period_start"] for r in rows}):
        group = [r for r in rows if r["period_start"] == start]
        q = quarter(date.fromisoformat(start))
        per: defaultdict[str, list[Decimal]] = defaultdict(list)
        for r in group:
            per[r["region"]].append(Decimal(r["target_amount"]))
        docs.append(
            Edition(
                f"targets-{q.lower()}",
                "sales",
                f"{q} sales targets by region",
                "Publish quarterly targets",
                f"What sales targets were set for {q}?",
                f"{len(group)} representative targets for {start} to {group[0]['period_end']}, "
                f"{usd(sum((Decimal(r['target_amount']) for r in group), Decimal(0)))} in total."
                "\n\nBy region: "
                + "; ".join(
                    f"{reg} {len(v)} targets, {usd(sum(v, Decimal(0)))}, largest {usd(max(v))}"
                    for reg, v in sorted(per.items())
                )
                + ".\n\nThe source does not say whether targets are net or gross, booked or "
                "fulfilled. They are far below recorded order values, so attainment must not "
                "be computed from them until Sales confirms the basis.",
                sources=("sales_targets",),
            )
        )
    return docs


def roles(src: Source) -> Edition:
    codes = {p["id"]: p for p in src.rows("permissions")}
    primary = Counter(r["role_id"] for r in src.rows("user_roles") if r["is_primary"])
    granted: defaultdict[str, list[str]] = defaultdict(list)
    for rp in src.rows("role_permissions"):
        granted[rp["role_id"]].append(codes[rp["permission_id"]]["code"])
    return Edition(
        "access-roles",
        "operations",
        "Source system role catalogue",
        "Review role permissions",
        "Which permissions does the Finance role have?",
        "Roles in the source HR and sales system, with their permissions and the number of "
        "employees holding each as their primary role:\n\n"
        + "\n".join(
            f"- {r['name']}: {primary[r['id']]} primary holders. "
            + (", ".join(sorted(granted[r["id"]])) or "no permissions")
            + "."
            for r in sorted(src.rows("roles"), key=lambda r: r["name"])
        )
        + "\n\nThese source roles are separate from the application's own sign-in identities "
        "and grant nothing in the application.",
        sources=("roles", "permissions", "role_permissions", "user_roles"),
    )


def support_regions(src: Source) -> list[Edition]:
    team = [u for u in src.users.values() if src.dept_key[u["department_id"]] == "customer-support"]
    staff = Counter(src.offices[u["office_id"]]["city"] for u in team)
    docs = []
    for region in REGIONS:
        accounts = sorted((c for c in src.ds.customers if c.region == region), key=lambda c: c.name)
        countries = Counter(c.country for c in accounts)
        review = [c for c in accounts if c.country not in REGION_COUNTRIES.get(region, ())]
        docs.append(
            Edition(
                f"support-{slug(region)}",
                SUPPORT,
                f"{region} support coverage",
                "Route customer contacts",
                f"Which accounts does support cover in {region}?",
                f"{len(accounts)} accounts are recorded in sales region {region}. Countries: "
                + ", ".join(f"{k} {v}" for k, v in sorted(countries.items()))
                + f". {len(review)} of them have a country outside the region and are routed "
                "by recorded region until Sales completes the territory review.\n\nCustomer "
                "Support has "
                + ", ".join(f"{n} staff in {c}" for c, n in sorted(staff.items()))
                + ". The source records no support tickets, response targets or contact "
                "channels per account.\n\nAccounts: " + ", ".join(c.name for c in accounts) + ".",
                links=tuple(
                    f"account-profile-{m.group(1).lower()}"
                    for c in accounts
                    if (m := re.search(r"\((NT-\d+)\)", c.name))
                ),
                sources=("customers", "users", "offices"),
            )
        )
    return docs


def generated(src: Source) -> list[Edition]:
    contracts = {
        Path(d["storage_key"]).stem: c["counterparty_name"]
        for c in src.rows("contracts")
        for d in src.rows("documents")
        if d["id"] == c["document_id"]
    }
    fin, eng = families(src)
    return [
        *account_profiles(src, contracts),
        *monthly_close(src),
        *regional_quarters(src),
        *budgets(src),
        *spend_categories(src),
        *product_sheets(src),
        *fin,
        *eng,
        *staffing(src),
        *training(src),
        *leave(src),
        *reviews(src),
        attendance(src),
        *vacancies(src),
        *offices(src),
        *company(src),
        *targets(src),
        roles(src),
        *support_regions(src),
    ]


def pilot_editions(source: VerifiedSource, work: Path) -> list[Edition]:
    return [
        Edition(**{k: getattr(d, k) for k in Document.__dataclass_fields__}, collection="pilot")
        for d in build_pilot(source, work / "pilot")
    ]


# Independent expectations: who may read each document, from the identity facts.
def expected(doc: Edition, login: UserFx, tenant: TenantFx) -> bool:
    if tenant.id != TENANT.id or login.status != "active" or login.clearance is None:
        return False
    perms = doc.permissions()
    if doc.bound or (perms["grants"] and "user_email" in perms["grants"][0]):
        return bool(login.key == "finance-reader")
    if doc.audience == "nobody":
        return False
    group = "all-staff" if doc.audience == "company" else f"{doc.department}-team"
    if group not in login.groups:
        return False
    if perms["department_restricted"] and login.department != doc.department:
        return False
    if perms["allowed_countries"] != ["*"] and login.country not in perms["allowed_countries"]:
        return False
    return bool(
        CLASSIFICATION_RANK[login.clearance] >= CLASSIFICATION_RANK[perms["classification"]]
    )


def meta(doc: Edition) -> ResourceMeta:
    permissions = doc.permissions()
    users = {u.email: u.id for u in TENANT.users.values()}
    grants = tuple(
        Grant(
            g["effect"],
            "resource.read",
            user_id=users[g["user_email"]] if "user_email" in g else None,
            group_id=TENANT.groups[g["group"]].id if "group" in g else None,
        )
        for g in permissions["grants"]
    )
    return ResourceMeta(
        TENANT.id,
        fixture_id("corpus", doc.collection, doc.key, doc.language),
        permissions["classification"],
        doc.department,
        permissions["department_restricted"],
        tuple(permissions["allowed_countries"]),
        grants=grants,
    )


def check_access(docs: list[Edition]) -> dict[str, Any]:
    """Run the application's policy for every identity and document, and compare it with
    the independent expectation above. Returns who can read what, by audience."""

    dataset = resource_for(TENANT, TENANT.resources["sales-reporting"])
    readers: defaultdict[str, Counter[str]] = defaultdict(Counter)
    checks = 0
    for tenant in FOUNDATION.tenants.values():
        for login in tenant.users.values():
            user = subject_for(tenant, login)
            for doc in docs:
                required = dataset.resource_id if doc.bound else None
                allowed = document_decision(
                    user, meta(doc), required, {dataset.resource_id: dataset}
                ).allowed
                if allowed != expected(doc, login, tenant):
                    raise ValueError(f"Policy discrepancy on {doc.identity} for {login.key}")
                if allowed:
                    readers[f"{doc.collection}/{doc.audience}"][login.key] += 1
                checks += 1
    return {"decisions": checks, "readers": {k: dict(v) for k, v in sorted(readers.items())}}


def _amount(pattern: str, text: str) -> Decimal:
    match = re.search(pattern, text)
    if match is None:
        raise ValueError(f"Missing control amount: {pattern}")
    return Decimal(match.group(1).replace(",", ""))


def check_content(docs: list[Edition], src: Source, source: VerifiedSource) -> None:
    base: list[Document] = [*docs]
    validate(base)
    for doc in docs:
        if doc.collection == "corpus":
            numbers = set(re.findall(r"\d+", doc.body.replace(",", "")))
            if any(s.split(".")[0] in numbers for s in src.salaries):
                raise ValueError(f"Salary figure in {doc.identity}")
            if doc.department == FINANCE and doc.audience not in ("finance", "dataset"):
                raise ValueError(f"Finance record shared beyond Finance: {doc.identity}")
        if len(doc.label) > 300:
            raise ValueError(f"Title too long: {doc.identity}")
    records = {(d.collection, d.key) for d in docs}
    if len(records) != TARGET or len({k for _, k in records}) != TARGET:
        raise ValueError(f"Expected {TARGET} distinct records, found {len(records)}")
    # The published amounts, read back from the rendered text, against the pinned controls.
    control = {q: Decimal(v["net"]) for q, v in summary(source)["fulfilled"].items()}
    monthly: defaultdict[str, Decimal] = defaultdict(Decimal)
    regional: defaultdict[str, Decimal] = defaultdict(Decimal)
    families: Decimal = Decimal(0)
    for doc in docs:
        if doc.collection != "corpus" or doc.language != "en":
            continue
        text = doc.render().decode()
        if re.fullmatch(r"sales-\d{4}-\d{2}", doc.key):
            day = date.fromisoformat(doc.key.removeprefix("sales-") + "-01")
            monthly[quarter(day)] += _amount(r"fulfilled orders, USD ([\d,.]+) before tax", text)
        elif re.fullmatch(r"sales-\d{4}-q\d-[a-z-]+", doc.key):
            regional[doc.key[6:13].upper()] += _amount(r"customers, USD ([\d,.]+) before tax", text)
        elif doc.key.startswith("family-"):
            families += _amount(r"June 2026: USD ([\d,.]+) before tax", text)
    if monthly != control or regional != control or families != sum(control.values()):
        raise ValueError("Published sales amounts do not reconcile with the pinned controls")


def batches(docs: list[Edition]) -> list[list[str]]:
    """Import order: the pack and the pilot first, then new records by department."""

    order = {"pack": 0, "pilot": 1, "corpus": 2}
    keys: list[str] = []
    for d in sorted(docs, key=lambda d: (order[d.collection], d.department, d.key)):
        record = f"{d.collection}/{d.key}"
        if record not in keys:
            keys.append(record)
    return [keys[i : i + BATCH] for i in range(0, len(keys), BATCH)]


def build(source: VerifiedSource, root: Path) -> list[Edition]:
    root.mkdir(mode=0o700, parents=True, exist_ok=False)
    src = Source(source)
    docs = [*pack_documents(src), *pilot_editions(source, root / "work"), *generated(src)]
    check_content(docs, src, source)
    access = check_access(docs)
    files = root / "candidate"
    files.mkdir()
    sums = []
    for doc in docs:
        name = f"{doc.collection}-{doc.identity}.md"
        (files / name).write_bytes(doc.render())
        sums.append(f"{doc.metadata()['sha256']}  candidate/{name}")
    manifest = [d.metadata() for d in docs]
    (root / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2))
    (root / "SHA256SUMS").write_text("\n".join(sums) + "\n")
    plan = batches(docs)
    report = {
        "source_manifest_sha256": source.manifest_sha256,
        "records": len({(d.collection, d.key) for d in docs}),
        "editions": len(docs),
        "by_collection": dict(Counter(d.collection for d in docs if d.language == "en")),
        "by_department": dict(
            sorted(Counter(d.department for d in docs if d.language == "en").items())
        ),
        "arabic_editions": sum(d.language == "ar" for d in docs),
        "dataset_bound": sum(d.bound for d in docs),
        "access": access,
        "batches": [len(b) for b in plan],
        "manifest_digest": digest(manifest),
        "status": "candidate, not approved for any tenant",
    }
    (root / "validation.json").write_text(json.dumps(report, indent=2))
    (root / "batches.json").write_text(json.dumps(plan, indent=2))
    return docs


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    docs = build(verify_zip(args.archive, TABLES), args.output)
    report = json.loads((args.output / "validation.json").read_bytes())
    print(json.dumps({k: v for k, v in report.items() if k != "access"}, indent=2))
    print("access decisions", report["access"]["decisions"], "editions", len(docs))


if __name__ == "__main__":
    main()
