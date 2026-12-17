"""Compare private pilot releases and exercise the actual policy and parser offline."""

import argparse
import json
from dataclasses import replace
from datetime import date
from pathlib import Path
from typing import Any

from app.business_data.baseline import Records, difference, digest
from app.business_data.pilot import FINANCE, TABLES, Document, build
from app.business_data.source import sha256_hex, verify_zip
from app.documents.access import document_decision
from app.fixtures import fixture_id, load_foundation, resource_for, subject_for
from app.security.policy import Grant, ResourceMeta, Subject

FOUNDATION = load_foundation()
TENANT = FOUNDATION.tenants["niletech"]


def meta(doc: Document) -> ResourceMeta:
    permissions = doc.permissions()
    users = {u.email: u.id for u in TENANT.users.values()}
    grants = tuple(
        Grant(
            g["effect"],
            "resource.read",
            user_id=users[g["user_email"]] if "user_email" in g else None,
            group_id=TENANT.groups[g["group"]].id if "group" in g else None,
        )
        for g in permissions["grants"]
    )
    return ResourceMeta(
        TENANT.id,
        fixture_id("pilot", doc.key, doc.language),
        permissions["classification"],
        doc.department,
        permissions["department_restricted"],
        tuple(permissions["allowed_countries"]),
        grants=grants,
    )


def permitted(user: Subject, doc: Document) -> bool:
    dataset = resource_for(TENANT, TENANT.resources["sales-reporting"])
    required = dataset.resource_id if doc.department == FINANCE else None
    return document_decision(user, meta(doc), required, {dataset.resource_id: dataset}).allowed


def select(
    docs: list[Document], key: str, language: str, as_of: date, user: Subject
) -> Document | None:
    visible = [
        d
        for d in docs
        if d.key == key
        and d.language == language
        and d.status == "approved"
        and date.fromisoformat(d.effective) <= as_of
    ]
    if not visible:
        return None
    latest = max(d.effective for d in visible)
    current = [d for d in visible if d.effective == latest]
    if len(current) != 1:
        raise ValueError("Conflicting editions")
    return current[0] if permitted(user, current[0]) else None


def check_access(docs: list[Document]) -> int:
    checks = 0
    for tenant in FOUNDATION.tenants.values():
        for login in tenant.users.values():
            user = subject_for(tenant, login)
            for doc in docs:
                reader = {"customer-support": "support", "executive-management": "executive"}.get(
                    doc.department, doc.department
                )
                expected = tenant.id == TENANT.id and login.key == f"{reader}-reader"
                if permitted(user, doc) != expected:
                    raise ValueError(f"Policy discrepancy on {doc.identity} for {login.key}")
                checks += 1
    return checks


def index(root: Path) -> Records:
    """Only the declared candidate folder is eligible. Never scan evaluation files."""
    entries = json.loads((root / "manifest.json").read_bytes())
    files = root / "candidate"
    expected = {d["id"] + ".md" for d in entries}
    if {p.name for p in files.iterdir()} != expected:
        raise ValueError("Missing or unexpected file")
    result: Records = {}
    for d in entries:
        path = files / (d["id"] + ".md")
        if path.is_symlink() or sha256_hex(path.read_bytes()) != d["sha256"]:
            raise ValueError("Candidate digest mismatch")
        key = d["key"] + "/" + d["language"]
        if key in result:
            raise ValueError("Duplicate business key")
        permissions = d.pop("permissions")
        result[key] = {"record": digest(d), "access": digest([d["department"], permissions])}
    return result


def exercises(root: Path) -> None:
    """Isolated fictional lifecycle and connector fixtures, never imported as current."""
    revisions = []
    for key, dept, old, new in [
        ("shadowing", "hr", "Three days of shadowing.", "Five days of shadowing."),
        ("training-agreement", "legal", "Notice period is 20 days.", "Notice extended to 30 days."),
        ("release", "executive-management", "Hold pilot deployment.", "Resume after replay tests."),
    ]:
        original = Document(
            key,
            dept,
            key,
            "Edition test",
            "Which version applies?",
            old,
            effective="2026-01-01",
            status="approved",
        )
        revised = replace(original, version="2.0", effective="2026-05-01", body=new)
        draft = replace(
            revised, version="3.0", effective="2026-06-01", body="Pending review", status="draft"
        )
        revisions.extend([original, revised, draft])
    fixtures: dict[str, Any] = {
        "synthetic": True,
        "editions": [{**d.metadata(), "body": d.body} for d in revisions],
        "email_draft": {
            "to": "pilot@example.test",
            "subject": "SUP-617 follow-up",
            "messages": ["Can we retry B17?", "Wait for the duty lead to close observation."],
            "delivery": "approval required, offline only",
        },
        "minutes": "June 10. Hold R17 for a parallel replay test. Owner: Engineering.",
        "drive": {
            "filename": "r17-checkpoint.md",
            "text": "Synthetic rehearsal. Check receipt uniqueness.",
            "scope": "operator-managed sandbox only, not PDF-only OAuth",
        },
        "github": {
            "path": "runbooks/replay.md",
            "text": "Synthetic issue reference #617: replay B17.",
            "scope": "repository file only, no issue lookup",
        },
    }
    (root / "isolated-exercises.json").write_text(json.dumps(fixtures, indent=2))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--previous", type=Path)
    args = parser.parse_args()
    docs = build(verify_zip(args.archive, TABLES), args.output)
    checks = check_access(docs)
    exercises(args.output)
    after = index(args.output)
    changes = (
        difference(index(args.previous), after)
        if args.previous
        else {"added": sorted(after), "permissions": [], "removed": [], "changed": []}
    )
    (args.output / "changes.json").write_text(json.dumps(changes, indent=2))
    print(f"Candidate editions {len(after)}, offline access decisions {checks}")
    print({k: len(v) for k, v in changes.items()})
    if changes["removed"] or changes["permissions"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
