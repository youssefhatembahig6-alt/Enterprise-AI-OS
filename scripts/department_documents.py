"""Give every department of the development stack its demo documents.

    python3 scripts/department_documents.py plan    what would change; changes nothing
    python3 scripts/department_documents.py apply   upload what is missing, wait until searchable

The documents are listed in backend/fixtures/departments/documents.toml. Each one is
uploaded through the API's supported ingestion path by its department's admin (for
example engineering.admin@niletech.example, from var/dev-credentials.json, so run
``scripts/dev.py seed`` first). The admin's role is scoped to the department, so the
owning department is enforced by the server, not just stated. Permissions are explicit:
the document's classification, department restricted, every country, and one grant to
the department group ``<department>-team``.

Safe to rerun: a document whose title the department admin already administers is left
as it is (its grants are not added again); only missing ones are uploaded. A document
that exists with different permissions is reported, not changed. One whose ingestion
failed (for example while the model was offline) is queued again with ``reindex``.

An "external" document (the Q3 2026 Sales Report) is read from the ../Grad workspace and
must match its recorded sha256; when the file is absent it is skipped with a warning.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import sys
import time
import tomllib
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "backend" / "fixtures" / "departments" / "documents.toml"
TENANT = "niletech"
INGESTING = ("queued", "parsing", "indexing")
# department key -> the local part of its designated admin's email
ADMINS = {
    "engineering": "engineering",
    "sales": "sales",
    "customer-support": "support",
    "operations": "operations",
    "finance": "finance",
    "hr": "hr",
    "executive-management": "executive",
    "legal": "legal",
}


def default_workspace() -> Path:
    """The ../Grad workspace: the parent of the main checkout, or a sibling of a worktree."""

    for candidate in (ROOT.parent, ROOT.parent / "Grad"):
        if (candidate / "test-docs").is_dir():
            return candidate
    return ROOT.parent


def call(method: str, url: str, token: str | None = None, body: object = None) -> Any:
    data = json.dumps(body).encode() if body is not None else None
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(request, timeout=120) as response:  # noqa: S310 - local API
        raw = response.read()
        return json.loads(raw) if raw else None


def admin_email(department: str) -> str:
    return f"{ADMINS[department]}.admin@niletech.example"


def permissions(doc: dict[str, Any]) -> dict[str, Any]:
    return {
        "classification": doc["classification"],
        "department_restricted": True,
        "allowed_countries": ["*"],
        "grants": [{"effect": "allow", "group": f"{doc['department']}-team"}],
    }


def load(workspace: Path) -> list[dict[str, Any]]:
    """Manifest entries with their bytes; an absent external file has ``data`` None."""

    manifest = tomllib.loads(MANIFEST.read_text("utf-8"))
    sums = {
        name: digest
        for digest, name in (
            line.split("  ", 1)
            for line in (MANIFEST.parent / "SHA256SUMS").read_text().splitlines()
            if line.strip()
        )
    }
    out = []
    for doc in manifest["documents"]:
        if "file" in doc:
            path = MANIFEST.parent / "files" / doc["file"]
            expected = sums[doc["file"]]
        else:
            path = workspace / doc["external"]
            expected = doc["sha256"]
        data = path.read_bytes() if path.is_file() else None
        if data is not None and hashlib.sha256(data).hexdigest() != expected:
            sys.exit(f"{path} does not match its recorded sha256; refusing")
        out.append(dict(doc, path=path, data=data))
    titles = [d["title"] for d in out]
    if len(set(titles)) != len(titles):
        sys.exit("manifest titles are not unique; refusing")
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("command", choices=("plan", "apply"))
    parser.add_argument("--api", default="http://127.0.0.1:8000")
    parser.add_argument(
        "--credentials", type=Path, default=ROOT / "var/dev-credentials.json"
    )
    parser.add_argument("--workspace", type=Path, default=default_workspace())
    parser.add_argument("--timeout", type=float, default=1800.0)
    args = parser.parse_args()

    docs = load(args.workspace)
    creds = json.loads(args.credentials.read_text())[TENANT]
    tokens: dict[str, str] = {}
    for department in sorted({d["department"] for d in docs}):
        email = admin_email(department)
        if email not in creds:
            sys.exit(
                f"no credentials for {email}: run `python3 scripts/dev.py seed` first"
            )
        login = {"tenant": TENANT, "email": email, "password": creds[email]}
        tokens[department] = str(
            call("POST", f"{args.api}/api/v1/auth/login", body=login)["access_token"]
        )

    pending: list[dict[str, Any]] = []
    reindex: list[tuple[dict[str, Any], str]] = []
    for doc in docs:
        token = tokens[doc["department"]]
        listed = call("GET", f"{args.api}/api/v1/documents", token)
        existing = [
            d for d in listed if d["title"] == doc["title"] and d["can_administer"]
        ]
        if existing:
            have = existing[0]
            drift = (have["department"], have["classification"]) != (
                doc["department"],
                doc["classification"],
            )
            print(
                f"present {doc['title']}  [{have['classification']}, {have['department']}]"
                + ("  DIFFERS from the manifest; left unchanged" if drift else "")
            )
            if len(existing) > 1:
                print(f"  WARNING: {len(existing)} documents share this title")
            if have["status"] == "failed" or (
                not have.get("searchable") and have["status"] not in INGESTING
            ):
                # Ingestion gave up (for example the model was offline): queue it again
                # through the supported reindex path; the document and grants stay.
                print(f"  reindex: not searchable ({have['status']})")
                reindex.append((doc, have["document_id"]))
            continue
        if doc["data"] is None:
            print(f"skip    {doc['title']}  (file not found: {doc['path']})")
            continue
        print(
            f"upload  {doc['title']}  [{doc['classification']}, {doc['department']} only,"
            f" group {doc['department']}-team] as {admin_email(doc['department'])}"
        )
        pending.append(doc)
    if args.command == "plan":
        return

    for doc in pending:
        body = {
            "filename": doc["path"].name,
            "title": doc["title"],
            "department": doc["department"],
            "permissions": permissions(doc),
            "content_base64": base64.b64encode(doc["data"]).decode(),
        }
        try:
            call(
                "POST", f"{args.api}/api/v1/documents", tokens[doc["department"]], body
            )
        except urllib.error.HTTPError as exc:
            sys.exit(
                f"upload failed for {doc['title']}: {exc.code} {exc.read()[:300]!r}"
            )
    for doc, document_id in reindex:
        call(
            "POST",
            f"{args.api}/api/v1/documents/{document_id}/reindex",
            tokens[doc["department"]],
        )

    titles = {d["title"]: d["department"] for d in docs if d["data"] is not None}
    deadline = time.monotonic() + args.timeout
    while time.monotonic() < deadline:
        ours = []
        for department, token in tokens.items():
            listed = call("GET", f"{args.api}/api/v1/documents", token)
            ours += [d for d in listed if titles.get(d["title"]) == department]
        waiting = [d for d in ours if d["status"] in INGESTING]
        if not waiting:
            bad = [d for d in ours if not d.get("searchable")]
            print(
                f"done: {len(ours) - len(bad)} of {len(ours)} department documents searchable"
            )
            for d in bad:
                print(f"  NOT searchable: {d['title']} ({d['status']})")
            sys.exit(1 if bad or len(ours) != len(titles) else 0)
        print(f"  waiting: {len(waiting)} still ingesting")
        time.sleep(10)
    sys.exit("timed out while ingesting")


if __name__ == "__main__":
    main()
