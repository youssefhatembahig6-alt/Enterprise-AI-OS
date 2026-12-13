"""The expanded corpus: counts, provenance, sharing, reproducibility and import checks."""

import json
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from app.business_data import corpus
from app.business_data.corpus import TABLES, Edition, batches, build, check_access
from app.business_data.corpus_import import inspect, payload
from app.business_data.source import sha256_hex, verify_zip
from tests.unit.test_pilot_pack import ARCHIVE

needs_archive = pytest.mark.skipif(not ARCHIVE.is_file(), reason="Private source ZIP unavailable")


@pytest.fixture(scope="module")
def built(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, list[Edition]]:
    if not ARCHIVE.is_file():
        pytest.skip("Private source ZIP unavailable")
    root = tmp_path_factory.mktemp("corpus") / "a"
    return root, build(verify_zip(ARCHIVE, TABLES), root)


@needs_archive
def test_four_hundred_distinct_records_counted_once(built: tuple[Path, list[Edition]]) -> None:
    root, docs = built
    report = json.loads((root / "validation.json").read_bytes())
    assert report["records"] == 400 and report["editions"] == len(docs) == 419
    assert report["by_collection"] == {"pack": 70, "pilot": 27, "corpus": 303}
    assert report["arabic_editions"] == 19 and report["dataset_bound"] == 78
    assert set(report["by_department"]) == {
        "customer-support", "engineering", "executive-management", "finance", "hr", "legal",
        "operations", "sales",
    }  # fmt: skip
    assert all(20 < n <= 50 for n in report["batches"])
    sums = (root / "SHA256SUMS").read_text().splitlines()
    assert len(sums) == 419
    for line in sums:
        digest, name = line.split("  ")
        assert sha256_hex((root / name).read_bytes()) == digest


@needs_archive
def test_archive_documents_are_unchanged_and_shared_as_the_application_shares_them(
    built: tuple[Path, list[Edition]],
) -> None:
    _, docs = built
    pack = [d for d in docs if d.collection == "pack"]
    source = verify_zip(ARCHIVE, TABLES)
    assert {d.render() for d in pack} == set(source.files.values())
    payroll = next(d for d in pack if d.key.startswith("payroll"))
    assert payroll.permissions()["grants"] == [] and payroll.permissions()["classification"] == (
        "restricted"
    )
    contract = next(d for d in pack if d.key == "contract-0001")
    assert contract.permissions()["department_restricted"]
    assert contract.permissions()["allowed_countries"] in (["EG"], ["AE"])


@needs_archive
def test_finance_stays_with_finance_and_sales_figures_stay_bound(
    built: tuple[Path, list[Edition]],
) -> None:
    root, docs = built
    readers = json.loads((root / "validation.json").read_bytes())["access"]["readers"]
    assert readers["corpus/dataset"] == {"finance-reader": 62}
    assert readers["corpus/finance"] == {"finance-reader": 23}
    for doc in docs:
        if doc.department == "finance" and doc.collection != "pack":
            # The archive's expense and travel policies are Finance's, shared with all staff.
            assert doc.permissions()["grants"][0]["user_email"] == "finance.reader@niletech.example"
        if doc.key.startswith(("sales-", "family-")) and doc.collection == "corpus":
            assert doc.bound and payload(doc)["required_report_key"] == "sales.fulfilled"
        if doc.key.startswith(("budget-", "spend-")):
            assert not doc.bound and "required_report_key" not in payload(doc)


@needs_archive
def test_rebuild_is_byte_identical(built: tuple[Path, list[Edition]], tmp_path: Path) -> None:
    root, _ = built
    build(verify_zip(ARCHIVE, TABLES), tmp_path / "b")
    for name in ("manifest.json", "SHA256SUMS", "validation.json", "batches.json"):
        assert (root / name).read_bytes() == (tmp_path / "b" / name).read_bytes()


@needs_archive
def test_access_discrepancy_and_overshared_finance_are_refused(
    built: tuple[Path, list[Edition]], monkeypatch: pytest.MonkeyPatch
) -> None:
    _, docs = built
    budget = next(d for d in docs if d.key.startswith("budget-"))
    monkeypatch.setattr(corpus, "expected", lambda *_: False)
    with pytest.raises(ValueError, match="Policy discrepancy"):
        check_access([budget])
    monkeypatch.undo()
    budget = replace(budget, links=())
    shared = replace(budget, audience="company", restricted=False)
    source = verify_zip(ARCHIVE, TABLES)
    with pytest.raises(ValueError, match="shared beyond Finance"):
        corpus.check_content([shared], corpus.Source(source), source)
    with pytest.raises(ValueError, match="distinct records"):
        corpus.check_content([budget], corpus.Source(source), source)


def edition(**changes: Any) -> Edition:
    base = Edition("sales-2026-01", "finance", "January", "p", "q", "body", audience="dataset")
    return replace(base, **changes)


def test_import_detects_binding_and_content_drift() -> None:
    doc = edition()
    perms = doc.permissions()
    row: dict[str, Any] = {
        "document_id": "id",
        "title": doc.label,
        "requires_dataset": True,
        "current_version": 1,
        "versions": [
            {
                "version": 1,
                "filename": f"{doc.identity}.md",
                "byte_sha256": doc.metadata()["sha256"],
            }
        ],
        "searchable": True,
        "status": "ready",
    }
    acl = {
        "document_id": "id",
        "managed_by_connector": False,
        "permissions_current": True,
        "department": "finance",
        "grants": sorted(g["effect"] + ":user:" + g["user_email"] for g in perms["grants"]),
        **{k: perms[k] for k in ("classification", "department_restricted", "allowed_countries")},
    }
    assert inspect(doc, [], {}) == "add"
    assert inspect(doc, [row], {"id": acl}) == "present"
    assert inspect(doc, [{**row, "status": "processing"}], {"id": acl}) == "pending"
    assert inspect(doc, [{**row, "requires_dataset": False}], {"id": acl}) == "permissions"
    assert inspect(replace(doc, body="other"), [row], {"id": acl}) == "changed"
    assert inspect(doc, [row, row], {"id": acl}) == "duplicate"
    assert inspect(doc, [row], {"id": {**acl, "permissions_current": False}}) == "blocked"
    assert inspect(replace(doc, audience="finance"), [row], {"id": acl}) == "permissions"

    # The same bytes already uploaded under their own title and file name (an existing
    # tenant's archive file) are that record: counted once, never added again.
    earlier = {
        **row,
        "title": "Expense Policy",
        "versions": [{**row["versions"][0], "filename": "expense_policy.md"}],
    }
    assert inspect(doc, [earlier], {"id": acl}) == "present"
    assert inspect(doc, [{**earlier, "status": "processing"}], {"id": acl}) == "pending"
    assert inspect(doc, [earlier], {"id": {**acl, "department": "sales"}}) == "permissions"
    assert inspect(doc, [earlier], {}) == "blocked"
    assert inspect(doc, [row, earlier], {"id": acl}) == "duplicate"
    older = {
        **earlier,
        "current_version": 2,
        "versions": [
            *earlier["versions"],
            {"version": 2, "filename": "expense_policy.md", "byte_sha256": "0" * 64},
        ],
    }
    assert inspect(doc, [older], {"id": acl}) == "add"


def test_batches_keep_editions_of_a_record_together() -> None:
    docs = [edition(key=f"k{i:03}") for i in range(85)]
    docs.append(replace(docs[0], language="ar", title="ar"))
    plan = batches(docs)
    assert [len(b) for b in plan] == [40, 40, 5]
    assert sum(len(b) for b in plan) == 85


def test_waiting_for_a_batch_stops_on_drift(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.business_data import corpus_import

    batch = [edition(key="k1"), edition(key="k2")]
    keys = [f"{d.collection}/{d.identity}" for d in batch]
    rounds = iter(
        [
            {keys[0]: "pending", keys[1]: "present"},
            {keys[0]: "present", keys[1]: "present", "other/x": "add"},
        ]
    )
    monkeypatch.setattr(corpus_import, "preflight", lambda *a: {"states": next(rounds)})
    counts = corpus_import.wait(None, batch, batch, {}, interval=0)  # type: ignore[arg-type]
    assert counts == {"present": 2}

    monkeypatch.setattr(
        corpus_import, "preflight", lambda *a: {"states": {keys[0]: "changed", keys[1]: "present"}}
    )
    with pytest.raises(SystemExit, match="changed"):
        corpus_import.wait(None, batch, batch, {}, interval=0)  # type: ignore[arg-type]
    monkeypatch.setattr(
        corpus_import, "preflight", lambda *a: {"states": {keys[0]: "pending", keys[1]: "present"}}
    )
    with pytest.raises(SystemExit, match="still pending"):
        corpus_import.wait(None, batch, batch, {}, interval=0, attempts=2)  # type: ignore[arg-type]


def test_probe_recognises_an_earlier_upload_by_its_bytes() -> None:
    from app.business_data.corpus_probe import editions_of

    doc = edition()
    sha = doc.metadata()["sha256"]
    rows = [
        {"document_id": "a", "title": doc.label, "current_version": 1, "versions": []},
        {
            "document_id": "b",
            "title": "Expense Policy",
            "current_version": 2,
            "versions": [
                {"version": 1, "byte_sha256": "0" * 64},
                {"version": 2, "byte_sha256": sha},
            ],
        },
        {
            "document_id": "c",
            "title": "Old copy",
            "current_version": 2,
            "versions": [
                {"version": 1, "byte_sha256": sha},
                {"version": 2, "byte_sha256": "1" * 64},
            ],
        },
        {"document_id": "d", "title": "Department note", "current_version": 1, "versions": []},
    ]
    assert editions_of(rows, [doc]) == {"a": doc.label, "b": doc.label}


def test_probe_requires_every_active_login_and_complete_coverage() -> None:
    from app.business_data.corpus_probe import passed

    ok = {"hidden_404": 2, "hidden_checked": 2, "missing": [], "unexpected": []}
    report: dict[str, Any] = {
        u.key: ok if u.status == "active" else "sign-in refused 401"
        for u in corpus.TENANT.users.values()
    }
    report["corpus_documents"] = 3
    assert passed(report, 3)
    assert not passed(report, 4)
    for result in ("no credentials", "sign-in refused 401", {**ok, "hidden_404": 1}):
        assert not passed({**report, "sales-reader": result}, 3)
    assert not passed({**report, "inactive-reader": ok}, 3)
