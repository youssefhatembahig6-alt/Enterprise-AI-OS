"""Local-only additive import for independently reviewed synthetic editions.

Rebuild from the pinned source so no file in a user-editable directory is trusted.
The review hash binds every edition, link, content digest and grant. Never replace
an existing document or change its permissions. Use a single writer during import.
"""

import argparse
import base64
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import httpx

from app.business_data.baseline import digest
from app.business_data.pilot import EXEC, FINANCE, SUPPORT, TABLES, Document, build
from app.business_data.review_pack import check_access
from app.business_data.source import verify_zip
from app.schemas.documents import UploadIn

type Row = dict[str, Any]


def title(doc: Document) -> str:
    return f"[NT-PILOT/{doc.key}/{doc.language}] {doc.title}"


def inspect_edition(doc: Document, existing: list[Row], sharing: dict[str, Row]) -> str:
    name = f"{doc.identity}.md"
    prefix = title(doc).split("]")[0] + "]"
    matches = [
        d
        for d in existing
        if d["title"].startswith(prefix) or any(v["filename"] == name for v in d["versions"])
    ]
    if not matches:
        return "add"
    if len(matches) != 1:
        return "duplicate"
    row = matches[0]
    acl = sharing.get(row["document_id"])
    if not acl or acl["managed_by_connector"] or not acl["permissions_current"]:
        return "blocked"
    perms = doc.permissions()
    grants = sorted(
        g["effect"] + ":" + ("group:" + g["group"] if "group" in g else "user:" + g["user_email"])
        for g in perms["grants"]
    )
    if (
        row.get("requires_dataset") is not (doc.department == FINANCE)
        or acl["department"] != doc.department
        or acl["grants"] != grants
        or any(
            acl[field] != perms[field]
            for field in ("classification", "department_restricted", "allowed_countries")
        )
    ):
        return "permissions"
    current = [v for v in row["versions"] if v["version"] == row["current_version"]]
    if (
        row["title"] != title(doc)
        or len(current) != 1
        or current[0]["filename"] != name
        or current[0]["byte_sha256"] != doc.metadata()["sha256"]
    ):
        return "changed"
    return "present" if row["searchable"] and row["status"] == "ready" else "pending"


def payload(doc: Document) -> Row:
    return UploadIn(
        required_report_key="sales.fulfilled" if doc.department == FINANCE else None,
        filename=f"{doc.identity}.md",
        title=title(doc),
        department=doc.department,
        content_base64=base64.b64encode(doc.render()).decode(),
        permissions=doc.permissions(),
    ).model_dump(exclude_none=True)


def run(
    client: httpx.Client, docs: list[Document], credentials: dict[str, str], apply: bool
) -> None:
    pending = []
    blocked = []
    for department in sorted({d.department for d in docs}):
        local = {SUPPORT: "support", EXEC: "executive"}.get(department, department)
        email = f"{local}.admin@niletech.example"
        response = client.post(
            "auth/login",
            json={"tenant": "niletech", "email": email, "password": credentials[email]},
        )
        token = response.raise_for_status().json()["access_token"]
        headers = {"Authorization": f"Bearer {token}"}
        rows = client.get("documents", headers=headers).raise_for_status().json()
        acl = client.get("admin/documents", headers=headers).raise_for_status().json()
        sharing = {r["document_id"]: r for r in acl}
        for doc in docs:
            if doc.department != department:
                continue
            state = inspect_edition(doc, rows, sharing)
            print(doc.identity, state)
            if state == "add":
                pending.append((doc, headers))
            elif state != "present":
                blocked.append(doc.identity)
    if blocked:
        raise ValueError("Review pending editions or drift before import")
    if apply:
        for doc, headers in pending:
            client.post("documents", headers=headers, json=payload(doc)).raise_for_status()
            print("queued", doc.identity)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--credentials", type=Path)
    parser.add_argument("--apply-reviewed-hash")
    args = parser.parse_args()
    with TemporaryDirectory() as tmp:
        docs = build(verify_zip(args.archive, TABLES), Path(tmp) / "pack")
    check_access(docs)
    # Dataset grants are checked dynamically on reports. A static document ACL
    # alone cannot track revocation of dataset.query. Keep those files offline.
    eligible = [d for d in docs if d.department != FINANCE]
    fingerprint = digest([d.metadata() for d in eligible])
    print("Eligible non-financial candidate fingerprint", fingerprint)
    if args.apply_reviewed_hash is not None and (
        args.apply_reviewed_hash != fingerprint or not args.credentials
    ):
        raise SystemExit("Review fingerprint and local credentials required")
    if args.credentials:
        credentials = json.loads(args.credentials.read_bytes())["niletech"]
        with httpx.Client(
            base_url="http://127.0.0.1:8000/api/v1/",
            timeout=120,
            trust_env=False,
            follow_redirects=False,
        ) as client:
            run(client, eligible, credentials, args.apply_reviewed_hash is not None)


if __name__ == "__main__":
    main()
