"""Cross-check the offline audit without going through the reporting engine."""

import json
import sys
from collections import Counter
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from app.business_data.baseline import aging, difference, inventory, main, summary
from app.business_data.source import verify_vendored

SOURCE = verify_vendored()
SNAPSHOT = date(2026, 6, 30)


def test_published_baseline() -> None:
    path = Path(__file__).resolve().parents[3] / "docs/data/niletech-baseline.json"
    report = summary(SOURCE)
    assert report == json.loads(path.read_bytes())
    assert report["stored_by_aging"] == {
        "OPEN": {"past_due": 370, "current": 24},
        "OVERDUE": {"past_due": 178, "current": 11},
        "PAID": {"paid": 1817},
    }
    assert report["past_due_all_order_statuses"] == "178299557.94"
    assert report["fulfilled"]["2026-Q1"] == {"orders": 291, "net": "80934385.00"}


def test_independent_line_and_invoice_controls() -> None:
    # Use raw lines and ISO strings, independent of normalization and subtotal sums.
    orders = {o["id"]: o for o in SOURCE.records("orders") if o["status"] == "FULFILLED"}
    totals: Counter[str] = Counter()
    for line in SOURCE.records("order_lines"):
        if order := orders.get(line["order_id"]):
            day = order["order_date"]
            quarter = day[:4] + "-Q" + str((int(day[5:7]) + 2) // 3)
            totals[quarter] += int(Decimal(line["unit_price"]) * 100) * line["quantity"]
    report = summary(SOURCE)
    assert len(totals) == 8
    assert totals == {q: int(Decimal(v["net"]) * 100) for q, v in report["fulfilled"].items()}
    due = [
        i
        for i in SOURCE.records("invoices")
        if i["status"] != "PAID" and i["due_date"] < "2026-06-30"
    ]
    assert len(due) == 548
    assert sum(Decimal(i["amount"]) for i in due) == Decimal(report["past_due_all_order_statuses"])


def test_due_boundary_and_unknown_status() -> None:
    assert aging("OVERDUE", SNAPSHOT, SNAPSHOT) == "current"
    assert aging("OPEN", SNAPSHOT, date(2026, 7, 1)) == "past_due"
    assert aging("PAID", SNAPSHOT, date(2026, 7, 1)) == "paid"
    with pytest.raises(ValueError):
        aging("UNKNOWN", SNAPSHOT, SNAPSHOT)


def test_private_document_comparison() -> None:
    def snapshot(owner: str, grants: bytes) -> dict[str, dict[str, str]]:
        doc = {
            "id": "d",
            "owner_id": owner,
            "department_id": "a",
            "classification": "internal",
            "country": "EG",
            "title": "private",
        }
        tables = dict.fromkeys(SOURCE.tables, b"")
        tables.update(documents=json.dumps(doc).encode(), document_acl=grants)
        return inventory(replace(SOURCE, tables=tables))

    original = snapshot("a", b"")
    assert "private" not in json.dumps(original)
    for other in (snapshot("b", b""), snapshot("a", b'{"document_id":"d","permission":"read"}')):
        assert difference(original, other) == {
            "added": [],
            "removed": [],
            "changed": [],
            "permissions": ["documents/d"],
        }
    with pytest.raises(ValueError, match="missing document"):
        snapshot("a", b'{"document_id":"missing"}')


@pytest.mark.parametrize("kind", ["removed", "permissions", "changed", "added"])
def test_diff_exit_status(
    kind: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    before = {"a": {"record": "1", "access": "2"}, "b": {"record": "3", "access": "4"}}
    after = {k: v.copy() for k, v in before.items()}
    if kind == "removed":
        del after["a"]
    elif kind == "added":
        del before["a"]
    else:
        after["a"]["access" if kind == "permissions" else "record"] = "5"
    paths = [tmp_path / "old", tmp_path / "new"]
    for path, data in zip(paths, (before, after), strict=True):
        path.write_text(json.dumps(data))
    monkeypatch.setattr(sys, "argv", ["baseline", "--diff", *map(str, paths)])
    assert main() == int(kind in {"removed", "permissions"})
    assert json.loads(capsys.readouterr().out)[kind] == ["a"]
