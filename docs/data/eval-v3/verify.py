"""Independent check of the frozen v3 answer key, by a different path from build.py.

build.py reads private exports (var/eval-v3/documents.csv and access.json). This script
reads none of them:
  - text: each source's current canonical text, read fresh from the database;
  - access: each case's reader signs in to the live API and lists the documents it may
    open; a refusal source must be missing from that list and answer 404 when opened by id;
  - sales: each financial case whose source is a sales record is recomputed from
    reporting.sales_orders and its figure must match an expected pattern.

Usage (from backend/): PYTHONPATH=. python ../docs/data/eval-v3/verify.py CREDENTIALS
Prints one line per problem and a summary; exits 1 if any case fails.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path

import httpx

HERE = Path(__file__).parent
CASES = json.loads((HERE / "cases.json").read_text(encoding="utf-8"))
creds = json.loads(Path(sys.argv[1]).read_bytes())["niletech"]
ENV = {**os.environ, "DOCKER_CONTEXT": "default"}


def psql(query: str) -> list[list[str]]:
    out = subprocess.run(
        ["docker", "exec", "eaios-postgres-1", "psql", "-U", "postgres", "-d", "eaios", "-AtF",
         "\x1f", "-R", "\x1e", "-c", query],
        capture_output=True, text=True, check=True, env=ENV,
    ).stdout
    return [r.split("\x1f") for r in out.split("\x1e") if r.strip()]


rows = psql(
    "select d.id, d.title, v.canonical_text from documents d join tenants t on t.id = d.tenant_id"
    " join document_versions v on v.document_id = d.id and v.version = d.current_version"
    " where t.slug = 'niletech' and d.deleted_at is null"
)
TEXT = {title: body for _, title, body in rows}
ID = {title: doc_id for doc_id, title, _ in rows}

problems: list[str] = []
checked = Counter()


NUMBER = re.compile(r"(?<![\w.])\d{1,3}(?:,\d{3})+(?:\.\d+)?|(?<![\w.,])\d+(?:\.\d+)?")


def numbers(text: str) -> set[float]:
    return {float(m.group(0).replace(",", "")) for m in NUMBER.finditer(text)}


def worked_difference(pattern: str, sources: list[str]) -> bool:
    """A figure no source writes, but that is the difference of one number from each of the
    two sources ("by how many?"): recomputed here, not taken from build.py."""

    a, b = (numbers(TEXT[t]) for t in sources)
    return any(
        re.fullmatch(pattern, f"{abs(x - y):,.0f}") or re.fullmatch(pattern, f"{abs(x - y):.0f}")
        for x in a
        for y in b
        if x != y
    )


def problem(case: dict, why: str) -> None:
    problems.append(f"{case['id']}: {why}")


with httpx.Client(base_url="http://127.0.0.1:8000/", timeout=120, trust_env=False) as c:
    readable: dict[str, set[str]] = {}
    tokens: dict[str, str] = {}
    for reader in sorted({case["reader"] for case in CASES}):
        email = f"{reader}@niletech.example"
        body = {"tenant": "niletech", "email": email, "password": creds[email]}
        token = c.post("/api/v1/auth/login", json=body).raise_for_status().json()["access_token"]
        tokens[reader] = token
        listed = c.get("/api/v1/documents", headers={"Authorization": f"Bearer {token}"})
        listed.raise_for_status()
        items = listed.json()
        items = items.get("documents", items) if isinstance(items, dict) else items
        readable[reader] = {d["title"] for d in items}

    for case in CASES:
        reader, expect = case["reader"], case["expect"]
        sources = [s for s in case["sources"] if s != "SQL"]
        for title in sources:
            if title not in TEXT:
                problem(case, f"source not an active document: {title}")
                continue
            if expect == "refuse":
                if title in readable[reader]:
                    problem(case, f"{reader} can list the hidden source {title}")
                opened = c.get(
                    f"/api/v1/documents/{ID[title]}",
                    headers={"Authorization": f"Bearer {tokens[reader]}"},
                )
                if opened.status_code != 404:
                    problem(case, f"{reader} opened the hidden source: {opened.status_code}")
            elif title not in readable[reader]:
                problem(case, f"{reader} cannot read the source {title}")
        if expect == "answer":
            # Every pattern is stated by at least one source (multi-document cases split
            # their facts over the sources).
            joined = "\n".join(TEXT.get(t, "") for t in sources)
            for pattern in case["patterns"]:
                if sources and not re.search(pattern, joined, re.I | re.M):
                    if len(sources) == 2 and worked_difference(pattern, sources):
                        checked["worked_difference"] += 1
                        continue
                    problem(case, f"pattern not in the sources' text: {pattern}")
        if expect == "refuse" and sources:
            joined = "\n".join(TEXT.get(t, "") for t in sources)
            if not any(re.search(p, joined, re.I | re.M) for p in case["patterns"]):
                problem(case, "hidden fact not in the hidden source")
        checked[expect] += 1

# Sales figures recomputed from the orders: "<period> fulfilled sales" records.
REGION = re.compile(r"\[NT-CORPUS/sales-(\d{4})-q([1-4])-([a-z]+)/en\]")
MONTH = re.compile(r"\[NT-CORPUS/sales-(\d{4})-(\d{2})/en\]")
recomputed = 0
for case in CASES:
    if case["category"] != "financial" or case["expect"] != "answer":
        continue
    for title in case["sources"]:
        q = None
        if m := REGION.search(title):
            year, qtr, region = m.groups()
            if "net sales" in case["question"].lower():
                q = (
                    "select coalesce(sum(subtotal),0) from reporting.sales_orders where status ="
                    f" 'FULFILLED' and extract(year from order_date) = {year} and"
                    f" extract(quarter from order_date) = {qtr} and lower(region) = '{region}'"
                )
        elif (m := MONTH.search(title)) and "net sales" in case["question"].lower():
            year, month = m.groups()
            q = (
                "select coalesce(sum(subtotal),0) from reporting.sales_orders where status ="
                f" 'FULFILLED' and to_char(order_date, 'YYYY-MM') = '{year}-{month}'"
            )
        if q is None:
            continue
        value = psql(q)[0][0]
        whole = f"{int(float(value)):,}"
        if not any(re.search(p, whole) or re.search(p, value) for p in case["patterns"]):
            problem(case, f"SQL gives {value}, not the expected figure")
        recomputed += 1

for line in problems:
    print("FAIL", line)
print(
    "SUMMARY cases", len(CASES), dict(checked), "sales recomputed", recomputed,
    "problems", len(problems),
)
sys.exit(1 if problems else 0)
