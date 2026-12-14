"""Local-only, additive import of the expanded corpus into a disposable stack, by batch.

Rebuilds the corpus from the pinned archive, so no file in a user-editable directory is
trusted. A preflight lists every edition's state. Applying needs the exact fingerprint of
the selected batch, printed by the preflight. Never replace an existing document or
change its permissions, and use a single writer. Changes, duplicates, pending ingestion
and permission drift outside the selected batch stop the import.

    python -m app.business_data.corpus_import ARCHIVE --credentials FILE [--batch N]
    python -m app.business_data.corpus_import ARCHIVE --credentials FILE --batch N \\
        --apply-reviewed-hash HASH [--wait]
"""

import argparse
import base64
import json
import time
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import httpx

from app.business_data.baseline import digest
from app.business_data.corpus import DATASET_KEY, TABLES, Edition, batches, build
from app.business_data.pilot import EXEC, SUPPORT
from app.business_data.source import verify_zip
from app.schemas.documents import UploadIn

type Row = dict[str, Any]


def filename(doc: Edition) -> str:
    return f"{doc.identity}.md"


def _current(row: Row) -> list[Row]:
    return [v for v in row["versions"] if v["version"] == row["current_version"]]


def inspect(doc: Edition, existing: list[Row], sharing: dict[str, Row]) -> str:
    """One edition's state against the tenant's documents. An existing document whose
    current version has the same bytes is the same record under the title it already has
    (an archive file uploaded before the corpus existed): it is counted once, never added
    again and never renamed."""

    prefix = doc.label.split("]")[0] + "]"
    sha = doc.metadata()["sha256"]
    named = [
        d
        for d in existing
        if d["title"].startswith(prefix)
        or any(v["filename"] == filename(doc) for v in d["versions"])
    ]
    same_bytes = [
        d for d in existing if d not in named and any(v["byte_sha256"] == sha for v in _current(d))
    ]
    matches = named + same_bytes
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
        row.get("requires_dataset") is not doc.bound
        or acl["department"] != doc.department
        or acl["grants"] != grants
        or any(
            acl[field] != perms[field]
            for field in ("classification", "department_restricted", "allowed_countries")
        )
    ):
        return "permissions"
    current = _current(row)
    if (
        len(current) != 1
        or current[0]["byte_sha256"] != sha
        or (
            not same_bytes
            and (row["title"] != doc.label or current[0]["filename"] != filename(doc))
        )
    ):
        return "changed"
    return "present" if row["searchable"] and row["status"] == "ready" else "pending"


def payload(doc: Edition) -> Row:
    return UploadIn(
        required_report_key=DATASET_KEY if doc.bound else None,
        filename=filename(doc),
        title=doc.label,
        department=doc.department,
        content_base64=base64.b64encode(doc.render()).decode(),
        permissions=doc.permissions(),
    ).model_dump(exclude_none=True)


def admin(department: str) -> str:
    local = {SUPPORT: "support", EXEC: "executive"}.get(department, department)
    return f"{local}.admin@niletech.example"


def selected(docs: list[Edition], plan: list[list[str]], batch: int | None) -> list[Edition]:
    if batch is None:
        return docs
    if not 1 <= batch <= len(plan):
        raise SystemExit(f"Batch must be 1 to {len(plan)}")
    records = set(plan[batch - 1])
    return [d for d in docs if f"{d.collection}/{d.key}" in records]


def preflight(client: httpx.Client, docs: list[Edition], credentials: dict[str, str]) -> Row:
    """Each edition's state, as its department administrator sees it."""

    headers: dict[str, dict[str, str]] = {}
    # Every department's documents, so a copy filed under another department is found too.
    rows: dict[str, Row] = {}
    sharing: dict[str, dict[str, Row]] = {}
    for department in sorted({d.department for d in docs}):
        email = admin(department)
        response = client.post(
            "auth/login",
            json={"tenant": "niletech", "email": email, "password": credentials[email]},
        )
        token = response.raise_for_status().json()["access_token"]
        headers[department] = {"Authorization": f"Bearer {token}"}
        listed = client.get("documents", headers=headers[department]).raise_for_status().json()
        rows.update({r["document_id"]: r for r in listed})
        acl = client.get("admin/documents", headers=headers[department]).raise_for_status()
        sharing[department] = {r["document_id"]: r for r in acl.json()}
    existing = list(rows.values())
    states = {
        f"{doc.collection}/{doc.identity}": inspect(doc, existing, sharing[doc.department])
        for doc in docs
    }
    return {"states": states, "headers": headers}


def run(
    client: httpx.Client,
    docs: list[Edition],
    batch: list[Edition],
    credentials: dict[str, str],
    apply: bool,
) -> Counter[str]:
    found = preflight(client, docs, credentials)
    states: dict[str, str] = found["states"]
    chosen = {f"{d.collection}/{d.identity}" for d in batch}
    # Anything but a new edition (this or a later batch) or a current one stops the import.
    blocked = [k for k, s in states.items() if s not in ("present", "add")]
    for key in blocked:
        print(key, states[key])
    if blocked:
        raise SystemExit("Review pending editions or drift before import")
    if apply:
        for doc in batch:
            if states[f"{doc.collection}/{doc.identity}"] == "add":
                client.post(
                    "documents", headers=found["headers"][doc.department], json=payload(doc)
                ).raise_for_status()
                print("queued", doc.collection, doc.identity, flush=True)
    return Counter(states[k] for k in chosen)


def wait(
    client: httpx.Client,
    docs: list[Edition],
    batch: list[Edition],
    credentials: dict[str, str],
    *,
    interval: float = 15,
    attempts: int = 240,
) -> Counter[str]:
    """Check again until every edition of the batch is searchable. A failed or drifted
    edition stops at once; pending ones are waited for."""

    chosen = {f"{d.collection}/{d.identity}" for d in batch}
    for attempt in range(attempts):
        states = preflight(client, docs, credentials)["states"]
        counts = Counter(states[k] for k in chosen)
        stuck = {k: s for k, s in states.items() if k in chosen and s not in ("present", "pending")}
        if stuck:
            raise SystemExit(f"Batch stopped: {stuck}")
        if counts == Counter({"present": len(chosen)}):
            return counts
        if attempt + 1 < attempts:
            time.sleep(interval)
    raise SystemExit(f"Batch still pending: {dict(counts)}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--credentials", type=Path)
    parser.add_argument("--batch", type=int)
    parser.add_argument("--base-url", default="http://127.0.0.1:8000/api/v1/")
    parser.add_argument("--apply-reviewed-hash")
    parser.add_argument(
        "--wait", action="store_true", help="after applying, wait until the batch is searchable"
    )
    args = parser.parse_args()
    with TemporaryDirectory() as tmp:
        docs = build(verify_zip(args.archive, TABLES), Path(tmp) / "corpus")
    plan = batches(docs)
    batch = selected(docs, plan, args.batch)
    fingerprint = digest([d.metadata() for d in batch])
    print(f"Batch {args.batch or 'all'}: {len(batch)} editions, fingerprint {fingerprint}")
    if args.apply_reviewed_hash is not None and (
        args.apply_reviewed_hash != fingerprint or not args.credentials or args.batch is None
    ):
        raise SystemExit("Review fingerprint, one batch and local credentials required")
    if args.credentials:
        credentials = json.loads(args.credentials.read_bytes())["niletech"]
        with httpx.Client(
            base_url=args.base_url, timeout=120, trust_env=False, follow_redirects=False
        ) as client:
            counts = run(client, docs, batch, credentials, args.apply_reviewed_hash is not None)
            if args.wait and args.apply_reviewed_hash is not None:
                counts = wait(client, docs, batch, credentials)
        print(dict(counts))


if __name__ == "__main__":
    main()
