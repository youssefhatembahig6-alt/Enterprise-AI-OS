import json
import os
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest

from app.business_data.model import normalize
from app.business_data.pilot import (
    TABLES,
    build,
    catalogue,
    financial,
    scenario,
    validate,
)
from app.business_data.pilot_import import inspect_edition, run, title
from app.business_data.review_pack import TENANT, check_access, index, permitted, select
from app.business_data.source import verify_vendored, verify_zip
from app.fixtures import subject_for

SOURCE = verify_vendored()
DATA = normalize(SOURCE)
DOCS = financial(SOURCE, DATA) + scenario(DATA, "Example account")
ARCHIVE = Path(
    os.environ.get(
        "EAIOS_REFERENCE_ZIP",
        Path(__file__).resolve().parents[4] / "reference-data/niletech-0.1.6.zip",
    )
)


def test_catalogue_control_and_translation() -> None:
    products = catalogue(DATA)
    assert len({p["sku"] for p in products}) == 25
    assert len({p["family"] for p in products}) == 6
    assert sum(Decimal(p["fulfilled_net"]) for p in products) == sum(
        o.subtotal for o in DATA.orders if o.status == "FULFILLED"
    )
    validate(financial(SOURCE, DATA))
    ar = next(d for d in DOCS if d.key == "aging" and d.language == "ar")
    en = next(d for d in DOCS if d.key == "aging" and d.language == "en")
    for body in (
        ar.body.replace("548", "549"),
        ar.body.replace("548", "1548"),
        ar.body.replace("و178", "و179"),
        ar.body + " 548",
    ):
        with pytest.raises(ValueError, match="numeric"):
            validate([en, replace(ar, body=body)])
    for changed in (replace(ar, effective="2026-05-01"), replace(ar, status="draft")):
        with pytest.raises(ValueError, match="metadata"):
            validate([en, changed])
    with pytest.raises(ValueError, match="metadata"):
        validate([ar])
    with pytest.raises(ValueError, match="Duplicate"):
        validate([DOCS[0], DOCS[0]])
    with pytest.raises(ValueError, match="Incomplete"):
        validate([replace(DOCS[0], links=("unknown",))])


def test_versions_and_current_access() -> None:
    user = subject_for(TENANT, TENANT.users["finance-reader"])
    old = replace(DOCS[0], effective="2025-01-01", status="approved")
    new = replace(old, version="2", effective="2026-01-01")
    draft = replace(new, version="3", status="draft", effective="2026-03-01")
    docs = [old, new, draft]
    assert select(docs, old.key, "en", date(2025, 9, 1), user) == old
    assert select(docs, old.key, "en", date(2026, 6, 30), user) == new
    assert not permitted(replace(user, group_ids=frozenset()), new)
    assert not permitted(replace(user, country="AE"), new)
    assert not permitted(replace(user, clearance="internal"), new)
    with pytest.raises(ValueError, match="Conflicting"):
        select([old, new, new], old.key, "en", date(2026, 6, 30), user)


@pytest.mark.skipif(not ARCHIVE.is_file(), reason="Private source ZIP unavailable")
def test_rebuild_from_owner_archive(tmp_path: Path) -> None:
    source = verify_zip(ARCHIVE, TABLES)
    docs = build(source, tmp_path / "first")
    assert len(docs) == 29 and len({d.key for d in docs}) == 27
    assert check_access(docs) == 754
    build(source, tmp_path / "next")
    assert index(tmp_path / "first") == index(tmp_path / "next")
    file = next((tmp_path / "next" / "candidate").iterdir())
    file.write_bytes(b"stale")
    with pytest.raises(ValueError, match="digest"):
        index(tmp_path / "next")


def test_import_replay_and_grant_drift() -> None:
    doc = next(d for d in DOCS if d.key == "incident")
    uploads: list[dict[str, Any]] = []
    acl: dict[str, Any] = {
        "document_id": "id",
        "managed_by_connector": False,
        "permissions_current": True,
        "department": doc.department,
        **doc.permissions(),
        "grants": ["allow:group:engineering-team"],
    }

    def respond(req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("/login"):
            return httpx.Response(200, json={"access_token": "fake"})
        if req.url.path.endswith("admin/documents"):
            return httpx.Response(200, json=[acl] if uploads else [])
        if req.method == "GET":
            return httpx.Response(200, json=uploads)
        body = json.loads(req.content)
        assert body["permissions"] == doc.permissions()
        uploads.append(
            {
                "document_id": "id",
                "title": title(doc),
                "current_version": 1,
                "versions": [
                    {
                        "version": 1,
                        "filename": body["filename"],
                        "byte_sha256": doc.metadata()["sha256"],
                    }
                ],
                "status": "ready",
                "searchable": True,
                "requires_dataset": False,
            }
        )
        return httpx.Response(202, json={})

    creds = {"engineering.admin@niletech.example": "fake"}
    with httpx.Client(transport=httpx.MockTransport(respond), base_url="http://test/") as client:
        run(client, [doc], creds, False)
        assert not uploads
        run(client, [doc], creds, True)
        run(client, [doc], creds, True)
        assert len(uploads) == 1
        assert inspect_edition(replace(doc, body="edited"), uploads, {"id": acl}) == "changed"
        for drift in (True, None):
            uploads[0]["requires_dataset"] = drift
            with pytest.raises(ValueError, match="drift"):
                run(client, [doc], creds, True)
        uploads[0]["requires_dataset"] = False
        acl["grants"] = []
        with pytest.raises(ValueError, match="drift"):
            run(client, [doc], creds, True)


def test_missing_dataset_and_revoked_document_both_fail_closed() -> None:
    from app.business_data.pilot_import import payload
    from app.business_data.review_pack import meta
    from app.documents.access import document_decision
    from app.fixtures import resource_for

    user = subject_for(TENANT, TENANT.users["finance-reader"])
    doc = meta(DOCS[0])
    dataset = resource_for(TENANT, TENANT.resources["sales-reporting"])
    key = dataset.resource_id
    assert payload(DOCS[0])["required_report_key"] == "sales.fulfilled"
    assert not document_decision(user, doc, key, {}).allowed
    assert not document_decision(user, replace(doc, grants=()), key, {key: dataset}).allowed
    assert not document_decision(user, doc, key, {key: replace(dataset, active=False)}).allowed
    assert document_decision(user, doc, key, {key: dataset}).allowed
