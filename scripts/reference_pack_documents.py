"""Make the NileTech reference pack the only document set of a running development stack.

    python3 scripts/reference_pack_documents.py plan    what would change; changes nothing
    python3 scripts/reference_pack_documents.py apply   retire the others, upload the pack, wait

The pack's documents never enter this repository (see backend/fixtures/business/
niletech-0.1.6/README.md): they are read from ``--pack`` (default
../Grad/reference-data/niletech-0.1.6, the unpacked archive) and sent to the local API only.

``apply`` signs in as the tenant access administrator (var/dev-credentials.json) and
* deletes every other uploaded NileTech document through the API (a tombstone: the row
  stays with ``deleted_at``, so it can be restored in the database);
* deletes the Google Drive test source, which removes its synced test file (a synced
  file cannot be deleted on its own; the source can be added again later);
* uploads each pack document not yet uploaded, with permissions from its pack metadata.

Permissions from the pack (documents.jsonl, departments.jsonl, document_acl.jsonl):
* classification is the pack's, lower case; department is the pack department's name;
* policies and the public page apply to all personnel: group all-staff, not department
  restricted, every country. The CONFIDENTIAL ones (expense, security) still need
  confidential clearance;
* contracts are the Legal department's, restricted to it and to the contract's country;
* the RESTRICTED payroll register needs "an explicit grant beyond role membership" and
  the pack grants it to no one, so it is uploaded with no grant: no development user can
  read it;
* the pack's two per-user ACL rows name a pack user who is not a development user, so
  they are listed and skipped.

GitHub code sources, the department demo documents (backend/fixtures/departments,
applied by scripts/department_documents.py) and the isolation tenant are left alone.
"""

from __future__ import annotations

import argparse
import base64
import json
import sys
import time
import tomllib
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_PACK = ROOT.parent / "Grad" / "reference-data" / "niletech-0.1.6"
TENANT = "niletech"
ADMIN = "access.admin@niletech.example"
DEPARTMENT_MANIFEST = ROOT / "backend" / "fixtures" / "departments" / "documents.toml"


def department_titles() -> set[str]:
    """Titles of the department demo documents, which this script keeps."""

    manifest = tomllib.loads(DEPARTMENT_MANIFEST.read_text("utf-8"))
    return {d["title"] for d in manifest["documents"]}


def call(method: str, url: str, token: str | None = None, body: object = None) -> Any:
    data = json.dumps(body).encode() if body is not None else None
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(request, timeout=120) as response:  # noqa: S310 - local API
        raw = response.read()
        return json.loads(raw) if raw else None


def rows(pack: Path, table: str) -> list[dict[str, Any]]:
    lines = (pack / "tables" / f"{table}.jsonl").read_text().splitlines()
    return [json.loads(line) for line in lines if line.strip()]


def pack_documents(pack: Path) -> list[dict[str, Any]]:
    """Each pack document with its file bytes and the upload body for the API."""

    departments = {d["id"]: d["name"] for d in rows(pack, "departments")}
    out = []
    for doc in rows(pack, "documents"):
        path = pack / "documents" / doc["storage_key"]
        data = path.read_bytes()
        department = departments[doc["department_id"]].lower().replace(" ", "-")
        classification = doc["classification"].lower()
        contract = doc["document_type"] == "CONTRACT"
        restricted = classification == "restricted"
        permissions: dict[str, Any] = {
            "classification": classification,
            "department_restricted": contract or restricted,
            "allowed_countries": [doc["country"]]
            if contract and doc["country"]
            else ["*"],
            "grants": [] if restricted else [{"effect": "allow", "group": "all-staff"}],
        }
        out.append(
            {
                "id": doc["id"],
                "title": doc["title"],
                "data": data,
                "body": {
                    "filename": path.name,
                    "title": doc["title"],
                    "department": department,
                    "permissions": permissions,
                },
            }
        )
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("command", choices=("plan", "apply"))
    parser.add_argument("--pack", type=Path, default=DEFAULT_PACK)
    parser.add_argument("--api", default="http://127.0.0.1:8000")
    parser.add_argument(
        "--credentials", type=Path, default=ROOT / "var/dev-credentials.json"
    )
    parser.add_argument("--timeout", type=float, default=1800.0)
    args = parser.parse_args()

    docs = pack_documents(args.pack)
    titles = {d["title"] for d in docs}
    if len(titles) != len(docs):
        sys.exit("pack titles are not unique; refusing")
    acl = rows(args.pack, "document_acl")
    names = {d["id"]: d["title"] for d in docs}
    for row in acl:
        print(
            f"skip ACL: {names[row['document_id']]} -> pack user {row['principal_id'][:8]}"
        )

    creds = json.loads(args.credentials.read_text())
    login = {"tenant": TENANT, "email": ADMIN, "password": creds[TENANT][ADMIN]}
    token = str(
        call("POST", f"{args.api}/api/v1/auth/login", body=login)["access_token"]
    )
    current = call("GET", f"{args.api}/api/v1/documents", token)
    sources = call("GET", f"{args.api}/api/v1/admin/sources", token)

    drive = [
        s
        for s in sources
        if s.get("kind") == "google_drive" and s.get("status") != "deleted"
    ]
    # Code files from a GitHub source are titled by their path; they stay.
    others = [
        d
        for d in current
        if d["title"] not in titles
        and d["title"] not in department_titles()
        and not str(d["title"]).endswith((".py", ".ts", ".js"))
    ]
    missing = [d for d in docs if d["title"] not in {c["title"] for c in current}]
    print(f"pack documents: {len(docs)}; already uploaded: {len(docs) - len(missing)}")
    for d in others:
        print(f"retire  {d['title']}")
    for s in drive:
        print(f"remove  Drive source {s.get('name')}")
    for d in missing:
        p = d["body"]["permissions"]
        print(
            f"upload  {d['title']}  [{p['classification']}, {d['body']['department']}"
            f"{', dept only' if p['department_restricted'] else ''}, {','.join(p['allowed_countries'])}]"
        )
    if args.command == "plan":
        return

    for s in drive:
        call(
            "PATCH",
            f"{args.api}/api/v1/admin/sources/{s['source_id']}",
            token,
            {"status": "deleted"},
        )
    drive_files = {"niletech-travel-policy"}  # removed with its source
    for d in others:
        if d["title"] in drive_files:
            continue
        call("DELETE", f"{args.api}/api/v1/documents/{d['document_id']}", token)
    for d in missing:
        body = dict(d["body"], content_base64=base64.b64encode(d["data"]).decode())
        try:
            call("POST", f"{args.api}/api/v1/documents", token, body)
        except urllib.error.HTTPError as exc:
            sys.exit(f"upload failed for {d['title']}: {exc.code} {exc.read()[:300]!r}")

    deadline = time.monotonic() + args.timeout
    while time.monotonic() < deadline:
        listed = call("GET", f"{args.api}/api/v1/documents", token)
        ours = [d for d in listed if d["title"] in titles]
        pending = [d for d in ours if d["status"] in ("queued", "parsing", "indexing")]
        if not pending:
            bad = [d for d in ours if not d.get("searchable")]
            print(
                f"done: {len(ours) - len(bad)} of {len(ours)} pack documents searchable"
            )
            for d in bad:
                print(f"  NOT searchable: {d['title']} ({d['status']})")
            sys.exit(1 if bad else 0)
        print(f"  waiting: {len(pending)} still ingesting")
        time.sleep(10)
    sys.exit("timed out while ingesting")


if __name__ == "__main__":
    main()
