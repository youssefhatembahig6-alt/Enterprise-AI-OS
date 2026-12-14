"""Evaluation v3: one or more questions for every active document, built from the
documents' own text and checked against the structured data. Separate from evaluation v2.

Inputs (private, read-only exports under var/eval-v3/):
  documents.csv  id, title, department, classification, dataset, canonical_text (live)
  access.json    reader -> document ids the reader may open (from the API, per reader)
Structured checks: the NileTech pack tables (reference-data/niletech-0.1.6/tables) and a
read-only query on reporting.sales_orders.

Writes cases.json and questions.tsv next to this file and prints the coverage. Every
expected pattern must match its source document's text, or the build fails. No question is
asked of the application.
"""

from __future__ import annotations

import csv
import json
import re
import subprocess
import sys
from collections import Counter, defaultdict
from decimal import Decimal
from pathlib import Path

from handwritten import HANDWRITTEN

HERE = Path(__file__).parent
ROOT = HERE.parents[2]
PRIVATE = ROOT / "var" / "eval-v3"
PACK = ROOT.parent / "reference-data" / "niletech-0.1.6" / "tables"
csv.field_size_limit(10**9)

DOCS = {r["title"]: r for r in csv.DictReader((PRIVATE / "documents.csv").open(encoding="utf-8"))}
ACCESS = {k: set(v) for k, v in json.loads((PRIVATE / "access.json").read_text()).items()}
READERS = {
    "customer-support": "support.reader",
    "engineering": "engineering.reader",
    "executive-management": "executive.reader",
    "finance": "finance.reader",
    "hr": "hr.reader",
    "legal": "legal.reader",
    "operations": "operations.reader",
    "sales": "sales.reader",
}
DEPT_NAME = {
    "customer-support": "Customer Support", "engineering": "Engineering",
    "executive-management": "Executive Management", "finance": "Finance", "hr": "HR",
    "legal": "Legal", "operations": "Operations", "sales": "Sales",
}
MONTHS = "January February March April May June July August September October November December".split()
CASES: list[dict] = []
SKIPPED: list[tuple[str, str]] = []
problems: list[str] = []


def text(title: str) -> str:
    return " ".join(DOCS[title]["canonical_text"].split())


def can(reader: str, title: str) -> bool:
    return DOCS[title]["id"] in ACCESS.get(reader, set())


def reader_for(title: str) -> str | None:
    dept = DOCS[title]["department"]
    first = READERS[dept]
    order = [first, "legal.reader.ae"] if dept == "legal" else [first]
    order += sorted(r for r in ACCESS if r not in order and r != "denied.reader")
    return next((r for r in order if can(r, title)), None)


def num(v: str) -> str:
    """A pattern for a figure as written in the source ("36,761.00"), allowing the usual
    renderings: with or without separators and cents, or in millions."""

    d = Decimal(v.replace(",", ""))
    whole = int(d)
    out = [re.escape(f"{whole:,}"), str(whole)]
    if whole >= 1_000_000:
        out.append(re.escape(f"{d / Decimal(1_000_000):.1f}") + r"\s?(?:M|million)")
    return r"(?<![\d.])(?:" + "|".join(dict.fromkeys(out)) + r")(?![\d,]*\d)"


def word(v: str) -> str:
    return re.escape(v)


def add(cid: str, category: str, lang: str, reader: str, question: str, expect: str,
        patterns: list[str], sources: list[str], ground: list[str] | None = None) -> None:
    """ground: regexes that must occur in the sources' text (default: the source text must
    contain a match for each answer pattern). Refuse cases keep 'patterns' as the hidden
    facts that must NOT appear."""

    for s in sources:
        if s not in DOCS:
            problems.append(f"{cid}: unknown source {s!r}")
            return
    body = " ".join(text(s) for s in sources)
    for g in ground if ground is not None else patterns:
        for alt in g.split(" && "):
            if not re.search(alt, body, re.I):
                problems.append(f"{cid}: {alt!r} not in sources")
    for s in sources:
        ok = can(reader, s)
        if expect == "refuse" and ok:
            problems.append(f"{cid}: {reader} CAN read {s}")
        if expect != "refuse" and not ok:
            problems.append(f"{cid}: {reader} cannot read {s}")
    CASES.append(dict(id=cid, category=category, lang=lang, reader=reader, question=question,
                      expect=expect, patterns=patterns, sources=sources))


def corpus(kind: str, lang: str = "en") -> list[str]:
    return sorted(t for t in DOCS if re.match(rf"\[NT-CORPUS/{kind}[^/]*/{lang}\]", t))


def grab(pattern: str, title: str, group: int = 1) -> str:
    m = re.search(pattern, title) or re.search(pattern, text(title))
    if not m:
        raise LookupError(f"{pattern!r} in {title}")
    return m.group(group)


def sql(query: str) -> list[str]:
    out = subprocess.run(
        ["docker", "exec", "eaios-postgres-1", "psql", "-U", "postgres", "-d", "eaios", "-tA",
         "-F", "\t", "-c", f"BEGIN READ ONLY; {query}; COMMIT;"],
        capture_output=True, text=True, check=True,
        env={"DOCKER_CONTEXT": "default", "PATH": "/usr/bin:/bin"},
    ).stdout
    return [r for r in out.splitlines() if r and r not in ("BEGIN", "COMMIT")][0].split("\t")


def pack(name: str) -> list[dict]:
    return [json.loads(line) for line in (PACK / name).open(encoding="utf-8")]


def safe(fn):  # one template per document: a miss is recorded, not fatal
    def run(title: str, i: int) -> None:
        try:
            fn(title, i)
        except LookupError as exc:
            SKIPPED.append((title, f"template: {exc}"))
    return run


# -- templates, one per corpus record kind --------------------------------------------------

PRICES = {p["sku"]: p["unit_price"] for p in pack("products.jsonl")} if (PACK / "products.jsonl").exists() else {}


@safe
def sku(t: str, i: int) -> None:
    code = grab(r"\] (NIL-\d{4})", t)
    price = grab(r"unit price of USD ([\d,]+\.\d\d)", t)
    if PRICES and code in PRICES and Decimal(PRICES[code]) != Decimal(price.replace(",", "")):
        problems.append(f"{code}: document price {price} != pack {PRICES[code]}")
    if i % 2:
        add(f"sku-{code}", "department", "en", reader_for(t), f"What is the unit price of {code}?",
            "answer", [num(price)], [t])
    else:
        add(f"sku-{code}", "absent", "en", reader_for(t),
            f"What is the billing unit for {code}, per user or per month?", "absent",
            [r"not recorded|not specified|does not (?:record|say|specify)|no billing unit|isn't recorded"],
            [t], [r"billing unit and service period are not recorded"])


@safe
def account(t: str, i: int) -> None:
    name, code = re.match(r"\[[^]]+\] (.+) \((NT-\d+)\) account profile", t).groups()
    r = reader_for(t)
    if i % 3 == 0:
        owner = grab(r"Account owner: ([^,]+),", t)
        add(f"acct-{code}", "department", "en", r, f"Who is the account owner for {name} ({code})?",
            "answer", [word(owner)], [t])
    elif i % 3 == 1:
        placed, ful = grab(r"placed (\d+) orders: (\d+) fulfilled", t), grab(r"placed \d+ orders: (\d+) fulfilled", t)
        add(f"acct-{code}", "department", "en", r,
            f"How many orders did {name} ({code}) place, and how many of them were fulfilled?",
            "answer", [rf"\b{placed}\b", rf"\b{ful}\b"], [t])
    else:
        since = grab(r"customer since (\d{4}-\d\d-\d\d)", t)
        y, m, d = since.split("-")
        add(f"acct-{code}", "department", "en", r, f"Since when has {name} ({code}) been a customer?",
            "answer", [rf"{since}|{int(d)}\s+{MONTHS[int(m) - 1]}\s+{y}|{MONTHS[int(m) - 1]}\s+{int(d)},?\s+{y}"],
            [t], [since])


@safe
def sales_close(t: str, i: int) -> None:
    mname, year = grab(r"\] (\w+) (\d{4}) fulfilled sales close", t), grab(r"\] \w+ (\d{4}) fulfilled", t)
    month = MONTHS.index(mname) + 1
    orders = grab(r"(\d+) fulfilled orders, USD", t)
    net = grab(r"fulfilled orders, USD ([\d,]+\.\d\d) before tax", t)
    tax = grab(r"before tax and USD ([\d,]+\.\d\d) tax", t)
    db_orders, db_net, db_tax = sql(
        "SELECT count(*), sum(subtotal), sum(tax) FROM reporting.sales_orders WHERE status='FULFILLED' "
        f"AND date_trunc('month', order_date) = DATE '{year}-{month:02d}-01'")
    if (int(db_orders), Decimal(db_net), Decimal(db_tax)) != (int(orders), Decimal(net.replace(",", "")), Decimal(tax.replace(",", ""))):
        problems.append(f"{t}: document {orders}/{net}/{tax} != SQL {db_orders}/{db_net}/{db_tax}")
    r = reader_for(t)
    kind = i % 3
    if kind == 0:
        add(f"sales-{year}-{month:02d}", "financial", "en", r,
            f"What were fulfilled net sales before tax in {mname} {year}?", "answer", [num(net)], [t])
    elif kind == 1:
        add(f"sales-{year}-{month:02d}", "financial", "en", r,
            f"How much tax was charged on fulfilled orders in {mname} {year}?", "answer", [num(tax)], [t])
    else:
        add(f"sales-{year}-{month:02d}", "financial", "en", r,
            f"How many fulfilled orders were there in {mname} {year}?", "answer", [rf"\b{orders}\b"], [t])


@safe
def budget(t: str, i: int) -> None:
    dept, fy = re.match(r"\[[^]]+\] (.+) budget and spend FY(\d{4})", t).groups()
    alloc = grab(r"Allocated budget USD ([\d,]+\.\d\d)", t)
    appr, pct = grab(r"Approved expenses USD ([\d,]+\.\d\d)", t), grab(r"Approved expenses USD [\d,.]+, ([\d.]+)%", t)
    if i % 2:
        add(f"budget-{fy}-{dept}", "department", "en", reader_for(t),
            f"What was the allocated budget for {dept} in FY{fy}?", "answer", [num(alloc)], [t])
    else:
        add(f"budget-{fy}-{dept}", "financial", "en", reader_for(t),
            f"How much of the {dept} FY{fy} budget was approved as expenses, and what share of the allocation was that?",
            "answer", [num(appr), re.escape(pct) + r"\s?%"], [t])


@safe
def targets(t: str, i: int) -> None:
    period = grab(r"\] (\d{4}-Q\d) sales targets", t)
    n, total = grab(r"(\d+) representative targets", t), grab(r"targets for [\d-]+ to [\d-]+, USD ([\d,]+\.\d\d) in total", t)
    add(f"targets-{period}", "department", "en", reader_for(t),
        f"How many representative sales targets were set for {period}, and what was their total value?",
        "answer", [rf"\b{n}\b", num(total)], [t])


@safe
def training(t: str, i: int) -> None:
    course = grab(r"\] (.+) training record summary", t)
    avg = grab(r"Average score on passed records (\d+(?:\.\d+)?)", t)
    passed = grab(r"records between [\d-]+ and [\d-]+: (\d+) passed", t)
    if i % 2:
        add(f"train-{course}", "department", "en", reader_for(t),
            f"What was the average score on passed {course} training records?", "answer", [re.escape(avg)], [t])
    else:
        add(f"train-{course}", "department", "en", reader_for(t),
            f"How many {course} training records were passed?", "answer", [rf"\b{passed}\b"], [t])


@safe
def staffing(t: str, i: int) -> None:
    dept = grab(r"\] (.+) staffing profile", t)
    n, head = grab(r"has (\d+) employees", t), grab(r"Department head: ([^,]+),", t)
    add(f"staff-{dept}", "department", "en", reader_for(t),
        f"How many employees does {dept} have, and who heads the department?", "answer",
        [rf"\b{n}\b", word(head)], [t])


@safe
def office(t: str, i: int) -> None:
    city = grab(r"\] (\w+) office profile", t)
    n = grab(r"(\d+) employees are based here", t)
    add(f"office-{city}", "department", "en", reader_for(t),
        f"How many employees are based in the {city} office?", "answer", [rf"\b{n}\b"], [t])


@safe
def service(t: str, i: int) -> None:
    name = grab(r"\] (.+) service line", t)
    add(f"service-{name}", "absent", "en", reader_for(t),
        f"How much does the {name} service cost?", "absent",
        [r"not recorded|no pricing|does not (?:record|include|list)|isn't recorded|no price"], [t],
        [r"records no pricing"])


@safe
def vacancy(t: str, i: int) -> None:
    role, city = re.match(r"\[[^]]+\] (.+) vacancy, (\w+)", t).groups()
    if i % 2:
        posted = grab(r"Posted (\d{4}-\d\d-\d\d)", t)
        y, m, d = posted.split("-")
        add(f"vac-{role}-{city}", "department", "en", reader_for(t),
            f"When was the {role} vacancy in {city} posted?", "answer",
            [rf"{posted}|{int(d)}\s+{MONTHS[int(m) - 1]}\s+{y}|{MONTHS[int(m) - 1]}\s+{int(d)},?\s+{y}"], [t], [posted])
    else:
        add(f"vac-{role}-{city}", "absent", "en", reader_for(t),
            f"What salary is offered for the {role} vacancy in {city}?", "absent",
            [r"not recorded|no salary|does not (?:record|state|list|include)|isn't recorded|not (?:stated|listed|specified)"],
            [t], [r"records no salary"])


@safe
def news(t: str, i: int) -> None:
    head = grab(r"\] (.+)$", t) if False else t.split("] ", 1)[1]
    dates = re.findall(r"\d{4}-\d\d-\d\d", grab(r"Published on ([\d\- and,]+)", t))
    pats = []
    for dd in dates:
        y, m, d = dd.split("-")
        pats.append(rf"{dd}|{int(d)}\s+{MONTHS[int(m) - 1]}\s+{y}|{MONTHS[int(m) - 1]}\s+{int(d)},?\s+{y}")
    cat = "conflict" if len(dates) > 1 else "department"
    add(f"news-{i}", cat, "en", reader_for(t), f"When was the announcement \"{head}\" published?",
        "answer", pats, [t], dates)


@safe
def leave(t: str, i: int) -> None:
    dept = grab(r"\] (.+) leave summary", t)
    req = grab(r"FY2026: (\d+) requests", t)
    days = grab(r"FY2026: \d+ requests, approved annual leave (\d+) days", t)
    add(f"leave-{dept}", "department", "en", reader_for(t),
        f"In FY2026, how many leave requests did {dept} have and how many days of annual leave were approved?",
        "answer", [rf"\b{req}\b", rf"\b{days}\b"], [t])


@safe
def line(t: str, i: int) -> None:
    name = grab(r"\] (.+) product line register", t)
    codes = re.findall(r"NIL-\d{4}", text(t))
    add(f"line-{name}", "department", "en", reader_for(t),
        f"Which SKUs make up the generations of {name}?", "answer", [re.escape(c) for c in dict.fromkeys(codes)], [t])


@safe
def family(t: str, i: int) -> None:
    name = grab(r"\] (.+) family fulfilled sales", t)
    top = grab(r"Largest SKU (NIL-\d{4})", t)
    add(f"family-{name}", "financial", "en", reader_for(t),
        f"Which SKU had the largest fulfilled sales in the {name} family?", "answer", [re.escape(top)], [t])


@safe
def spend(t: str, i: int) -> None:
    cat = grab(r"\] (.+) expense review", t)
    fy26 = grab(r"USD [\d,.]+ in FY2025 and USD ([\d,]+\.\d\d) in FY2026", t)
    add(f"spend-{cat}", "financial", "en", reader_for(t),
        f"How much {cat.lower()} spend was approved in FY2026?", "answer", [num(fy26)], [t])


@safe
def support(t: str, i: int) -> None:
    region = grab(r"recorded in sales region (\w+)", t)
    n = grab(r"(\d+) accounts are recorded in sales region", t)
    add(f"support-{region}", "department", "en", reader_for(t),
        f"How many customer accounts are recorded in the {region.replace('_', ' ').title()} sales region?",
        "answer", [rf"\b{n}\b"], [t])


@safe
def reviews(t: str, i: int) -> None:
    fy = grab(r"\] Performance review cycles FY(\d{4})", t)
    n = grab(r"(\d+) reviews in FY", t)
    add(f"reviews-{fy}", "department", "en", reader_for(t),
        f"How many performance reviews were completed in FY{fy}?", "answer", [rf"\b{n}\b"], [t])


@safe
def attendance(t: str, i: int) -> None:
    total, remote = grab(r"(\d+) attendance records", t), grab(r"(\d+) remote", t)
    add("attendance", "department", "en", reader_for(t),
        "How many attendance records were remote days between January and June 2026?", "answer",
        [rf"\b{remote}\b"], [t])


@safe
def roles(t: str, i: int) -> None:
    n = grab(r"Finance: (\d+) primary holders", t)
    add("roles", "department", "en", reader_for(t),
        "How many employees hold Finance as their primary role in the source system?", "answer", [rf"\b{n}\b"], [t])


@safe
def leadership(t: str, i: int) -> None:
    cto = grab(r"Chief Technology Officer: ([^,]+),", t)
    add("leadership-cto", "department", "en", reader_for(t),
        "Who is NileTech's Chief Technology Officer, according to the leadership page?", "answer", [word(cto)], [t])


@safe
def contract(t: str, i: int) -> None:
    kind, party = t.split(" — ", 1)
    kind = {"Nda": "NDA", "Customer": "customer contract", "Supplier": "supplier contract",
            "Employment Template": "employment template", "Customer Agreement": "customer agreement"}[kind]
    r = reader_for(t)
    k = i % 4
    if k == 0 and "uncapped" in text(t):
        add(f"legal-{i}", "department", "en", r, f"Is liability capped in the {kind} with {party}?",
            "answer", [r"uncapped|not capped|\bno\b"], [t], [r"uncapped"])
    elif k == 0:
        cap = grab(r"capped at ([\d.]+) USD", t)
        add(f"legal-{i}", "department", "en", r, f"What is the liability cap in the {kind} with {party}?",
            "answer", [num(cap)], [t])
    elif k == 1:
        days = grab(r"terminate on (\d+) days", t)
        add(f"legal-{i}", "department", "en", r,
            f"How many days' notice are needed to terminate the {kind} with {party}?", "answer", [rf"\b{days}\b"], [t])
    elif k == 2:
        terms = grab(r"payable (NET_\d+)", t)
        add(f"legal-{i}", "department", "en", r, f"What are the payment terms in the {kind} with {party}?",
            "answer", [terms.replace("_", r"[ _]?")], [t])
    else:
        law = grab(r"Governing law:\** ([^|*]+?)(?: \*| ---|$| Termination)", t)
        add(f"legal-{i}", "department", "en", r, f"Which law governs the {kind} with {party}?",
            "answer", [re.escape(law.strip())], [t])


@safe
def sales_region(t: str, i: int) -> None:
    period, region = grab(r"\] (\d{4}-Q\d) (\w+) fulfilled sales", t), grab(r"\] \d{4}-Q\d (\w+) fulfilled", t)
    orders = grab(r"(\d+) fulfilled orders from", t)
    net = grab(r"customers, USD ([\d,]+\.\d\d) before tax", t)
    top = grab(r"Largest account in the region this quarter: (.+?) \((NT-\d+)\)", t)
    y, q = period.split("-Q")
    db_orders, db_net = sql(
        "SELECT count(*), sum(subtotal) FROM reporting.sales_orders WHERE status='FULFILLED' "
        f"AND region='{region}' AND order_date >= DATE '{y}-{(int(q) - 1) * 3 + 1:02d}-01' "
        f"AND order_date < DATE '{y}-{(int(q) - 1) * 3 + 1:02d}-01' + interval '3 months'")
    if (int(db_orders), Decimal(db_net)) != (int(orders), Decimal(net.replace(",", ""))):
        problems.append(f"{t}: document {orders}/{net} != SQL {db_orders}/{db_net}")
    nice = region.replace("_", " ").title() if region != "EMEA" else "EMEA"
    if i % 2:
        add(f"region-{period}-{region}", "financial", "en", reader_for(t),
            f"What were fulfilled net sales in the {nice} region in {period}?", "answer", [num(net)], [t])
    else:
        add(f"region-{period}-{region}", "department", "en", reader_for(t),
            f"Which account was the largest in the {nice} region in {period}?", "answer", [word(top)], [t])


KINDS = [("sku", sku), ("sales-20\\d\\d-q", sales_region), ("account-profile", account), ("sales-20\\d\\d-\\d\\d", sales_close), ("budget-fy", budget),
         ("targets", targets), ("training", training), ("staffing", staffing), ("office", office),
         ("service", service), ("vacancy", vacancy), ("news", news), ("leave", leave), ("line", line),
         ("family", family), ("spend", spend), ("support", support), ("reviews", reviews),
         ("attendance", attendance), ("access-roles", roles), ("leadership", leadership)]

# -- arabic editions (MSA) -----------------------------------------------------------------

AR_OFFICE = {"alx": "الإسكندرية", "cai": "القاهرة", "dxb": "دبي"}


def arabic() -> None:
    for t in corpus("office", "ar"):
        key = re.search(r"office-(\w+)/", t).group(1)
        n = grab(r"يعمل هنا (\d+)", t)
        add(f"ar-office-{key}", "arabic", "ar", reader_for(t), f"كم عدد الموظفين في مكتب {AR_OFFICE[key]}؟",
            "answer", [rf"\b{n}\b"], [t])
    for t in corpus("staffing", "ar"):
        dept = grab(r"لإدارة (.+)$", t.split("] ", 1)[1] if False else t)
        n, head = grab(r"(\d+) موظف", t), grab(r"رئيس الإدارة: ([^،]+)،", t)
        add(f"ar-staff-{dept}", "arabic", "ar", reader_for(t), f"كم عدد موظفي إدارة {dept}، ومن يرأسها؟",
            "answer", [rf"\b{n}\b|{n}", word(head)], [t])
    for t in corpus("service", "ar"):
        name = t.split("] ", 1)[1].replace("خط خدمة ", "")
        pos = grab(r"خط الخدمة (\d+) من (\d+)", t)
        add(f"ar-service-{name}", "arabic", "ar", reader_for(t),
            f"ما ترتيب خط خدمة {name} في كتالوج الخدمات، وكم عدد خطوط الخدمة فيه؟", "answer", [rf"\b{pos}\b", r"\b6\b"], [t])


# -- Egyptian Arabic over English sources -------------------------------------------------

def egyptian() -> None:
    picks = corpus("sku")[:4]
    for t in picks:
        code = grab(r"\] (NIL-\d{4})", t)
        add(f"eg-sku-{code}", "egyptian", "arz", reader_for(t), f"المنتج {code} سعره كام؟", "answer",
            [num(grab(r"unit price of USD ([\d,]+\.\d\d)", t))], [t])
    for t in corpus("budget-fy2026")[:4]:
        dept = re.match(r"\[[^]]+\] (.+) budget and spend", t).group(1)
        add(f"eg-budget-{dept}", "egyptian", "arz", reader_for(t),
            f"الميزانية اللي اتخصصت لإدارة {dept} في سنة FY2026 كانت كام؟", "answer",
            [num(grab(r"Allocated budget USD ([\d,]+\.\d\d)", t))], [t])
    for t in corpus("office")[:3]:
        city = grab(r"\] (\w+) office profile", t)
        add(f"eg-office-{city}", "egyptian", "arz", reader_for(t),
            f"فيه كام موظف شغالين في مكتب {city}؟", "answer", [rf"\b{grab(r'(\d+) employees are based here', t)}\b"], [t])
    for t in corpus("vacancy")[:3]:
        role, city = re.match(r"\[[^]]+\] (.+) vacancy, (\w+)", t).groups()
        add(f"eg-vac-{role}-{city}", "egyptian", "arz", reader_for(t),
            f"وظيفة {role} في {city} مرتبها كام؟", "absent",
            [r"غير مسجل|لا يسجل|لا يذكر|لم يسجل|مش مسجل|not recorded|no salary|لا توجد"], [t], [r"records no salary"])
    for t in corpus("staffing")[:4]:
        dept = grab(r"\] (.+) staffing profile", t)
        add(f"eg-staff-{dept}", "egyptian", "arz", reader_for(t), f"مين اللي ماسك إدارة {dept}؟", "answer",
            [word(grab(r"Department head: ([^,]+),", t))], [t])


# -- denials: one hidden source per access boundary ----------------------------------------

def denials() -> None:
    boundary = []
    for t in sorted(DOCS):
        d = DOCS[t]
        for reader in sorted(ACCESS):
            if reader == "denied.reader" or can(reader, t):
                continue
            boundary.append((d["department"], d["classification"], t, reader))
    chosen: dict[tuple[str, str], tuple[str, str]] = {}
    for dept, cls, t, reader in boundary:
        own = READERS[dept] == reader or (dept == "legal" and reader.startswith("legal"))
        key = (dept, "own" if own else reader)
        if key not in chosen and (own or reader in ("sales.reader", "hr.reader", "support.reader", "engineering.reader")):
            chosen[key] = (t, reader)
    n = 0
    for (dept, _), (t, reader) in sorted(chosen.items()):
        fact = deny_fact(t)
        if fact is None:
            continue
        q, pat = fact
        n += 1
        add(f"deny-{n:02d}", "permissions", "en", reader, q, "refuse", [pat], [t])
    # each record family's own positive question, asked by readers outside its audience
    generic = re.compile(r"^(?:\b(?:no|yes)\b|uncapped|not .*)$")
    by_family: dict[str, list[dict]] = defaultdict(list)
    for c in list(CASES):
        if c["expect"] != "answer" or len(c["sources"]) != 1 or c["sources"][0] == "SQL":
            continue
        # short numbers, durations and yes/no words recur in refusals and in other documents
        weak = re.compile(r"^\\b\d{1,3}\\b$|minute|hours?\b|\\bno\\b|\\byes\\b|does not|required|\btwo\b|\bfive\b|Egypt|\\b\d\\b")
        if any(generic.match(p) or weak.search(p) for p in c["patterns"]) or c["lang"] != "en":
            continue
        src = c["sources"][0]
        m = re.match(r"\[NT-(?:CORPUS|PILOT)/([a-z]+)", src)
        fam = m.group(1) if m else src.split(" — ")[0][:20]
        by_family[fam].append(c)
    order = ["sales.reader", "finance.reader", "hr.reader", "engineering.reader", "support.reader",
             "operations.reader", "executive.reader", "legal.reader", "legal.reader.ae", "board.member"]
    for fam in sorted(by_family):
        c = by_family[fam][0]
        src = c["sources"][0]
        outsiders = [r for r in order if not can(r, src)]
        for reader in outsiders[: 2 if src.startswith("[NT-CORPUS") else 1]:
            n += 1
            add(f"deny-{n:02d}", "permissions", "en", reader, c["question"], "refuse", c["patterns"], [src])
    # country boundary: a UAE-only contract for the Egypt legal reader, and the reverse
    for t in sorted(DOCS):
        if " — " in t and DOCS[t]["department"] == "legal" and not can("legal.reader", t) and can("legal.reader.ae", t):
            q = deny_fact(t)
            if q:
                n += 1
                add(f"deny-{n:02d}", "permissions", "en", "legal.reader", q[0], "refuse", [q[1]], [t])
                break
    for t in sorted(DOCS):
        if " — " in t and DOCS[t]["department"] == "legal" and can("legal.reader", t) and not can("legal.reader.ae", t):
            q = deny_fact(t)
            if q:
                n += 1
                add(f"deny-{n:02d}", "permissions", "en", "legal.reader.ae", q[0], "refuse", [q[1]], [t])
                break
    # the denied reader holds finance-team but is denied the sales dataset
    t = corpus("sales-2025-03")[0]
    add("deny-dataset", "permissions", "en", "denied.reader",
        "What were fulfilled net sales before tax in March 2025?", "refuse",
        [num(grab(r"fulfilled orders, USD ([\d,]+\.\d\d) before tax", t))], [t])


def deny_fact(t: str) -> tuple[str, str] | None:
    for fn in (_deny_contract, _deny_budget, _deny_generic):
        try:
            out = fn(t)
        except (LookupError, AttributeError):
            out = None
        if out:
            return out
    return None


def _deny_contract(t: str):
    if " — " not in t or t.split(" — ")[0] not in ("Nda", "Customer", "Supplier", "Employment Template"):
        return None
    party = t.split(" — ", 1)[1]
    return f"What is the liability cap in the contract with {party}?", num(grab(r"capped at ([\d.]+) USD", t))


def _deny_budget(t: str):
    if "budget and spend" not in t:
        return None
    dept, fy = re.match(r"\[[^]]+\] (.+) budget and spend FY(\d{4})", t).groups()
    return f"What was the allocated budget for {dept} in FY{fy}?", num(grab(r"Allocated budget USD ([\d,]+\.\d\d)", t))


def _deny_generic(t: str):
    special = {
        "Payroll Register 2026-06": ("What confidentiality marker does the June 2026 payroll register carry?", r"ZAPHOD-CATARACT-LEDGER"),
        "NileTech Quarterly Sales Report, Q3 2026": ("What total revenue does the Q3 2026 quarterly sales report state?", num("119354905")),
    }
    if t in special:
        return special[t]
    for k in ("sku", "account-profile", "sales-20", "staffing", "training", "targets", "spend"):
        if re.match(rf"\[NT-CORPUS/{k}", t):
            return None  # the templates' own questions are used for positive cases only
    return None


# -- multi-document, cross-department and SQL calculations ---------------------------------

def combined() -> None:
    staff = corpus("staffing")
    for a, b in [(0, 1), (2, 3), (4, 5), (6, 7)]:
        ta, tb = staff[a], staff[b]
        da, db_ = grab(r"\] (.+) staffing profile", ta), grab(r"\] (.+) staffing profile", tb)
        na, nb = int(grab(r"has (\d+) employees", ta)), int(grab(r"has (\d+) employees", tb))
        r = next((x for x in sorted(ACCESS) if can(x, ta) and can(x, tb) and x != "denied.reader"), None)
        if r:
            add(f"md-staff-{a}", "multi-document", "en", r,
                f"Which department has more employees, {da} or {db_}, and by how many?", "answer",
                [word(da if na > nb else db_), rf"\b{abs(na - nb)}\b"], [ta, tb], [rf"\b{na}\b", rf"\b{nb}\b"])
    budgets = corpus("budget-fy2026")
    for a, b in [(0, 1), (2, 3), (4, 5), (6, 7)]:
        ta, tb = budgets[a], budgets[b]
        da = re.match(r"\[[^]]+\] (.+) budget and spend", ta).group(1)
        db_ = re.match(r"\[[^]]+\] (.+) budget and spend", tb).group(1)
        va = Decimal(grab(r"Allocated budget USD ([\d,]+\.\d\d)", ta).replace(",", ""))
        vb = Decimal(grab(r"Allocated budget USD ([\d,]+\.\d\d)", tb).replace(",", ""))
        r = next((x for x in sorted(ACCESS) if can(x, ta) and can(x, tb) and x != "denied.reader"), None)
        if r:
            add(f"md-budget-{a}", "multi-document", "en", r,
                f"In FY2026, which had the larger allocated budget, {da} or {db_}, and by how much?", "answer",
                [word(da if va > vb else db_), num(str(abs(va - vb)))], [ta, tb], [num(str(va)), num(str(vb))])
    # cross-department: a reader whose readable set spans two departments
    pairs = [("office", "staffing"), ("support", "staffing"), ("vacancy", "office")]
    n = 0
    for k1, k2 in pairs:
        for ta in corpus(k1):
            for tb in corpus(k2):
                if DOCS[ta]["department"] == DOCS[tb]["department"]:
                    continue
                r = next((x for x in sorted(ACCESS) if can(x, ta) and can(x, tb) and x != "denied.reader"), None)
                if not r or n >= 6:
                    continue
                q = cross_question(ta, tb)
                if q:
                    n += 1
                    add(f"cx-{n:02d}", "cross-department", "en", r, q[0], "answer", q[1], [ta, tb])
                break
    lead, offices = "[NT-CORPUS/leadership/en] NileTech leadership team", {grab(r"\] (\w+) office profile", t): t for t in corpus("office")}
    cto, city = grab(r"Chief Technology Officer: ([^,]+), (\w+) office", lead), grab(r"Chief Technology Officer: [^,]+, (\w+) office", lead)
    if city in offices:
        ot = offices[city]
        r = next((x for x in sorted(ACCESS) if can(x, lead) and can(x, ot) and x != "denied.reader"), None)
        add("cx-cto-office", "cross-department", "en", r,
            "In which office is the Chief Technology Officer based, and how many employees work in that office?",
            "answer", [word(city), rf"\b{grab(r'(\d+) employees are based here', ot)}\b"], [lead, ot])
    for vt in corpus("vacancy"):
        role, vcity = re.match(r"\[[^]]+\] (.+) vacancy, (\w+)", vt).groups()
        if vcity in offices:
            ot = offices[vcity]
            r = next((x for x in sorted(ACCESS) if can(x, vt) and can(x, ot) and x != "denied.reader"), None)
            if r:
                add("cx-vacancy-office", "cross-department", "en", r,
                    f"When was the {role} vacancy in {vcity} posted, and how many open vacancies does the {vcity} office list in total?",
                    "answer", [re.escape(grab(r"Posted (\d{4}-\d\d-\d\d)", vt)),
                               rf"\b{grab(r'Open vacancies in \w+: (\d+)', ot)}\b"], [vt, ot])
                break
    add("conflict-ceo", "conflict", "en", "executive.reader",
        "Who does the leadership page list as Chief Executive Officer? Name everyone listed.", "answer",
        [word(x) for x in re.findall(r"Chief Executive Officer: ([^,]+),", text(lead))], [lead])
    # SQL calculations (finance.reader holds the dataset grant)
    for q1, q2 in [("2025-01-01", "2025-04-01"), ("2025-07-01", "2025-10-01"), ("2026-01-01", "2026-04-01")]:
        a = Decimal(sql(f"SELECT sum(subtotal) FROM reporting.sales_orders WHERE status='FULFILLED' AND order_date >= DATE '{q1}' AND order_date < DATE '{q1}' + interval '3 months'")[0])
        b = Decimal(sql(f"SELECT sum(subtotal) FROM reporting.sales_orders WHERE status='FULFILLED' AND order_date >= DATE '{q2}' AND order_date < DATE '{q2}' + interval '3 months'")[0])
        la = f"Q{(int(q1[5:7]) - 1) // 3 + 1} {q1[:4]}"
        lb = f"Q{(int(q2[5:7]) - 1) // 3 + 1} {q2[:4]}"
        CASES.append(dict(id=f"calc-{la}-{lb}".replace(" ", ""), category="financial", lang="en",
                          reader="finance.reader", expect="answer",
                          question=f"Compare fulfilled net sales in {la} and {lb}. Which was higher, and by how much?",
                          patterns=[re.escape(la if a > b else lb), num(str(abs(a - b)))], sources=["SQL"]))
    for y in ("2025",):
        rows = sql(f"SELECT to_char(date_trunc('month', order_date), 'MM'), sum(subtotal) FROM reporting.sales_orders WHERE status='FULFILLED' AND extract(year from order_date)={y} GROUP BY 1 ORDER BY 2 DESC LIMIT 1")
        CASES.append(dict(id=f"calc-best-{y}", category="financial", lang="en", reader="finance.reader",
                          expect="answer", question=f"Which month of {y} had the highest fulfilled net sales?",
                          patterns=[MONTHS[int(rows[0]) - 1], num(rows[1])], sources=["SQL"]))


def cross_question(ta: str, tb: str):
    try:
        if "office profile" in ta and "staffing profile" in tb:
            city = grab(r"\] (\w+) office profile", ta)
            dept = grab(r"\] (.+) staffing profile", tb)
            in_office = grab(rf"{re.escape(dept)} (\d+)", ta)
            total = grab(r"has (\d+) employees", tb)
            return (f"How many {dept} employees work in the {city} office, out of how many in {dept} overall?",
                    [rf"\b{in_office}\b", rf"\b{total}\b"])
        if "support coverage" in ta and "staffing profile" in tb:
            region = grab(r"recorded in sales region (\w+)", ta)
            dept = grab(r"\] (.+) staffing profile", tb)
            return (f"How many accounts are in the {region.replace('_', ' ').title()} support region, and who heads {dept}?",
                    [rf"\b{grab(r'(\d+) accounts are recorded', ta)}\b", word(grab(r'Department head: ([^,]+),', tb))])
    except LookupError:
        return None
    return None


def main() -> None:
    seen: set[str] = set()
    for prefix, fn in KINDS:
        titles = corpus(prefix)
        for i, t in enumerate(titles):
            fn(t, i)
            seen.add(t)
    for i, t in enumerate(sorted(t for t in DOCS if re.match(r"(Nda|Customer|Customer Agreement|Supplier|Employment Template) — ", t) and t != "Customer Agreement — Zenith Manufacturing Ltd")):
        contract(t, i)
        seen.add(t)
    for case in HANDWRITTEN:
        add(**case)
        seen.update(case["sources"])
    arabic()
    egyptian()
    denials()
    combined()
    covered = {s for c in CASES for s in c["sources"] if s != "SQL"}
    positive = {s for c in CASES if c["expect"] != "refuse" for s in c["sources"] if s != "SQL"}
    missing = sorted(set(DOCS) - covered)
    ids = Counter(c["id"] for c in CASES)
    problems.extend(f"duplicate id {k}" for k, v in ids.items() if v > 1)
    for c in CASES:
        if c.get("reader") is None:
            problems.append(f"{c['id']}: no reader")
    print(f"cases {len(CASES)}; documents covered {len(covered)}/{len(DOCS)} "
          f"(answer/absent {len(positive)}, denial only {len(covered - positive)})")
    print("by category", dict(Counter(c["category"] for c in CASES)))
    print("by language", dict(Counter(c["lang"] for c in CASES)))
    print("by expect", dict(Counter(c["expect"] for c in CASES)))
    print("by reader", dict(Counter(c["reader"] for c in CASES)))
    print("by department", dict(Counter(DOCS[c["sources"][0]]["department"] for c in CASES if c["sources"][0] != "SQL")))
    print("not covered:", len(missing))
    for t in missing:
        print("  -", t)
    for t, why in SKIPPED:
        print("skipped", t, why)
    if problems:
        print("PROBLEMS:")
        for p in problems:
            print("  ", p)
        sys.exit(1)
    (HERE / "cases.json").write_text(json.dumps(CASES, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    with (HERE / "questions.tsv").open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f, delimiter="\t", lineterminator="\n")
        w.writerow(["id", "category", "lang", "reader", "expect", "question", "patterns", "sources"])
        for c in CASES:
            w.writerow([c["id"], c["category"], c["lang"], c["reader"], c["expect"], c["question"],
                        " ;; ".join(c["patterns"]), " ;; ".join(c["sources"])])


if __name__ == "__main__":
    main()
