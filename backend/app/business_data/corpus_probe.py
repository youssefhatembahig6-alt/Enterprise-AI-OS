"""Read-only access probe: what each NileTech identity sees and cannot open.

For every reader, the corpus editions the API lists must be exactly those the independent
expectation (app.business_data.corpus.expected) allows. An edition is recognised by its
label or, for a document uploaded before the corpus existed, by identical bytes. Every
document a reader cannot list must answer 404, as an unknown one does. Documents outside
the corpus (department demos, Drive files, uploads) are counted, not judged.

    python -m app.business_data.corpus_probe ARCHIVE --credentials FILE [--out FILE]
"""

import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import httpx

from app.business_data.corpus import TABLES, TENANT, Edition, build, expected
from app.business_data.corpus_import import admin
from app.business_data.source import verify_zip

type Row = dict[str, Any]


def editions_of(rows: list[Row], docs: list[Edition]) -> dict[str, str]:
    """document_id -> edition label, by label or by the bytes of the current version."""

    by_label = {d.label: d.label for d in docs}
    by_sha = {d.metadata()["sha256"]: d.label for d in docs}
    found: dict[str, str] = {}
    for row in rows:
        if row["title"] in by_label:
            found[row["document_id"]] = row["title"]
            continue
        current = [v for v in row.get("versions", []) if v["version"] == row["current_version"]]
        if len(current) == 1 and current[0].get("byte_sha256") in by_sha:
            found[row["document_id"]] = by_sha[current[0]["byte_sha256"]]
    return found


def login(client: httpx.Client, email: str, credentials: dict[str, str]) -> dict[str, str]:
    response = client.post(
        "auth/login", json={"tenant": "niletech", "email": email, "password": credentials[email]}
    )
    return {"Authorization": f"Bearer {response.raise_for_status().json()['access_token']}"}


def probe(client: httpx.Client, docs: list[Edition], credentials: dict[str, str]) -> Row:
    rows: dict[str, Row] = {}
    for department in sorted({d.department for d in docs}):
        headers = login(client, admin(department), credentials)
        for row in client.get("documents", headers=headers).raise_for_status().json():
            rows[row["document_id"]] = row
        for row in client.get("admin/documents", headers=headers).raise_for_status().json():
            rows.setdefault(row["document_id"], {**row, "versions": []})
    edition = editions_of(list(rows.values()), docs)
    report: Row = {"documents": len(rows), "corpus_documents": len(set(edition.values()))}
    for user in TENANT.users.values():
        if not (user.key.endswith("-reader") or user.key == "board-member"):
            continue
        if user.email not in credentials:
            report[user.key] = "no credentials"
            continue
        try:
            headers = login(client, user.email, credentials)
        except httpx.HTTPStatusError as exc:
            report[user.key] = f"sign-in refused {exc.response.status_code}"
            continue
        listed = {r["document_id"] for r in client.get("documents", headers=headers).json()}
        visible = {edition[i] for i in listed if i in edition}
        allowed = {d.label for d in docs if expected(d, user, TENANT)}
        hidden = [i for i in rows if i not in listed]
        refused = sum(
            client.get(f"documents/{i}", headers=headers).status_code == 404 for i in hidden
        )
        report[user.key] = {
            "corpus_listed": len(visible),
            "corpus_expected": len(allowed),
            "missing": sorted(allowed - visible)[:5],
            "unexpected": sorted(visible - allowed)[:5],
            "other_listed": len([i for i in listed if i not in edition]),
            "hidden_checked": len(hidden),
            "hidden_404": refused,
        }
    report["pass"] = passed(report, len(docs))
    return report


def passed(report: Row, expected_count: int) -> bool:
    """Missing credentials, failed active sign-ins and incomplete imports are failures."""
    if not expected_count or report.get("corpus_documents") != expected_count:
        return False
    for user in TENANT.users.values():
        if not (user.key.endswith("-reader") or user.key == "board-member"):
            continue
        row = report.get(user.key)
        if user.status != "active":
            if row != "sign-in refused 401":
                return False
            continue
        if not isinstance(row, dict) or row["missing"] or row["unexpected"]:
            return False
        if row["hidden_404"] != row["hidden_checked"]:
            return False
    return True


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--credentials", type=Path, required=True)
    parser.add_argument("--base-url", default="http://127.0.0.1:8000/api/v1/")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    with TemporaryDirectory() as tmp:
        docs = build(verify_zip(args.archive, TABLES), Path(tmp) / "corpus")
    credentials = json.loads(args.credentials.read_bytes())["niletech"]
    with httpx.Client(base_url=args.base_url, timeout=120, trust_env=False) as client:
        report = probe(client, docs, credentials)
    text = json.dumps(report, indent=1)
    if args.out:
        args.out.write_text(text)
    for key, value in report.items():
        print(key, value)
    if not report["pass"]:
        raise SystemExit("ACCESS PROBE FAIL")
    print("ACCESS PROBE PASS")


if __name__ == "__main__":
    main()
