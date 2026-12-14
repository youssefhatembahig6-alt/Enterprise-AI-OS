"""Offline audit of the pinned export. No database, credentials or network needed."""

import argparse
import json
from collections import Counter, defaultdict
from collections.abc import Iterable
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

from app.business_data.model import dataset_fingerprint, normalize, source_anomalies
from app.business_data.source import (
    SALES_TABLES,
    VerifiedSource,
    sha256_hex,
    verify_vendored,
    verify_zip,
)

type Records = dict[str, dict[str, str]]


def aging(status: str, due: date, snapshot: date) -> str:
    if status not in {"OPEN", "OVERDUE", "PAID"} or not isinstance(due, date):
        raise ValueError("Invalid invoice status or due date")
    if status == "PAID":
        return "paid"
    return "past_due" if due < snapshot else "current"


def span(values: Iterable[date]) -> list[str]:
    dates = list(values)
    return [min(dates).isoformat(), max(dates).isoformat()]


def summary(source: VerifiedSource) -> dict[str, Any]:
    ds = normalize(source)
    snapshot = date.fromisoformat(source.manifest["reference_date"])
    matrix: defaultdict[str, Counter[str]] = defaultdict(Counter)
    gross_due = Decimal("0.00")
    for inv in ds.invoices:
        bucket = aging(inv.status, inv.due_date, snapshot)
        matrix[inv.status][bucket] += 1
        if bucket == "past_due":
            gross_due += inv.amount
    counts: Counter[str] = Counter()
    net: defaultdict[str, Decimal] = defaultdict(Decimal)
    for order in ds.orders:
        if order.status == "FULFILLED":
            day = order.order_date
            quarter = f"{day.year}-Q{(day.month - 1) // 3 + 1}"
            counts[quarter] += 1
            net[quarter] += order.subtotal
    return {
        "snapshot": snapshot.isoformat(),
        "currency": ds.reporting_currency,
        "manifest_sha256": source.manifest_sha256,
        "content_fingerprint": source.manifest["content_fingerprint"],
        "normalized_fingerprint": dataset_fingerprint(ds),
        "export_counts": source.manifest["row_counts"],
        "verified_sales_rows": {t: len(source.records(t)) for t in SALES_TABLES},
        "sales_sha256": {t: sha256_hex(source.tables[t]) for t in SALES_TABLES},
        "order_date": span(o.order_date for o in ds.orders),
        "issue_date": span(i.issue_date for i in ds.invoices),
        "due_date": span(i.due_date for i in ds.invoices),
        "source_anomalies": source_anomalies(ds, snapshot).counts,
        "stored_by_aging": matrix,
        "past_due_all_order_statuses": str(gross_due),
        "gross_all_orders": str(sum(o.total for o in ds.orders)),
        "fulfilled": {q: {"orders": counts[q], "net": str(net[q])} for q in counts},
    }


def digest(value: object) -> str:
    return sha256_hex(json.dumps(value, sort_keys=True, separators=(",", ":")).encode())


def inventory(source: VerifiedSource) -> Records:
    """Private per-record hashes. Keep document access separate from content."""
    result: Records = {}
    grants: defaultdict[str, list[str]] = defaultdict(list)
    for grant in source.records("document_acl"):
        grants[grant["document_id"]].append(digest(grant))
    for table in (*SALES_TABLES, "documents"):
        for row in source.records(table):
            key = f"{table}/{row.pop('id')}"
            if key in result:
                raise ValueError("Duplicate source identity")
            access = {}
            if table == "documents":
                access = {
                    field: row.pop(field)
                    for field in ("owner_id", "department_id", "classification", "country")
                }
                access["grants"] = sorted(grants.pop(key.split("/")[1], []))
            result[key] = {"record": digest(row), "access": digest(access)}
    if grants:
        raise ValueError("Grant references missing document")
    return result


def difference(before: Records, after: Records) -> dict[str, list[str]]:
    for records in (before, after):
        if not records or any(set(v) != {"record", "access"} for v in records.values()):
            raise ValueError("Expected a nonempty record inventory")
    common = before.keys() & after.keys()
    return {
        "added": sorted(after.keys() - before.keys()),
        "removed": sorted(before.keys() - after.keys()),
        "changed": sorted(k for k in common if before[k]["record"] != after[k]["record"]),
        "permissions": sorted(k for k in common if before[k]["access"] != after[k]["access"]),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--inventory", type=Path, help="Verified ZIP to private inventory on stdout")
    modes.add_argument("--diff", type=Path, nargs=2, metavar=("BEFORE", "AFTER"))
    args = parser.parse_args()
    if args.diff:
        before, after = args.diff
        changes = difference(json.loads(before.read_bytes()), json.loads(after.read_bytes()))
        print(json.dumps(changes, indent=2))
        return 1 if changes["removed"] or changes["permissions"] else 0
    if args.inventory:
        source = verify_zip(args.inventory, (*SALES_TABLES, "documents", "document_acl"))
        print(json.dumps(inventory(source), sort_keys=True))
    else:
        print(json.dumps(summary(verify_vendored()), indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
