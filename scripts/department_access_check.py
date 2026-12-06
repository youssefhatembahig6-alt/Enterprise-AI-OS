"""Check the department demo logins against a running development stack, through the API.

    python3 scripts/department_access_check.py            everything (chat needs the model)
    python3 scripts/department_access_check.py --no-chat  sign-ins, listings, direct access
                                                          and administration only

For each of the 16 designated logins (a Reader and a department Admin per department):

* the account signs in and ``/me`` names it;
* a Reader lists and opens its department's private document and a document another
  department shares company-wide, and gets the same 404 as an unknown document for
  another department's private document (listing and direct access);
* an Admin lists only its own department's users and documents, makes a no-op change to
  its own department's Reader (allowed), is refused the same change for another
  department's Reader and a permission change on another department's document, and
  opens its own private document only as metadata (``can_read`` false);
* with chat: each Reader's documents question is answered from its own private document
  with a citation to it; the same question from another department's Reader, and from
  the department's Admin, yields no citation of that document and not its fact. The
  Engineering example ("What triggers rollback for this service?") is run in auto mode
  for Engineering Reader and Sales Reader.

Passwords are read from var/dev-credentials.json and never printed. Exit status 1 when a
check fails.
"""

from __future__ import annotations

import argparse
import json
import sys
import tomllib
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "backend" / "fixtures" / "departments" / "documents.toml"
TENANT = "niletech"
ENGINEERING_QUESTION = "What triggers rollback for this service?"

# department -> (email local part, private document title the Reader reads; None = a
# contract in the Reader's country, found at run time)
DEPARTMENTS: dict[str, tuple[str, str | None]] = {
    "engineering": (
        "engineering",
        "Invoice Sync Service — Release and Rollback Runbook",
    ),
    "sales": ("sales", "Sales Discount Approval Policy"),
    "customer-support": ("support", "Customer Support — Ticket Triage Guide"),
    "operations": ("operations", "Operations Shift Handover Procedure"),
    "finance": ("finance", "Finance Month-End Close Checklist"),
    "hr": ("hr", "HR Recruitment and Onboarding Checklist"),
    "executive-management": (
        "executive",
        "Executive Decision Brief EXEC-2026-09 — Riyadh sales office",
    ),
    "legal": ("legal", None),
}
# A document another department shares with all-staff (pack policies).
SHARED = {"hr": "Travel Policy"}
SHARED_DEFAULT = "Leave Policy"
# The agreements name the other party "Counterparty", never "customer": the checker does
# not accept "customer" from the title alone, so the question uses the document's word.
LEGAL_CHECK = {"question": "Who is the counterparty in the agreement {title}?"}


class Api:
    def __init__(self, base: str) -> None:
        self.base = base

    def call(
        self, method: str, path: str, token: str | None = None, body: object = None
    ) -> tuple[int, Any]:
        data = json.dumps(body).encode() if body is not None else None
        headers = {"Content-Type": "application/json"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        request = urllib.request.Request(
            f"{self.base}/api/v1{path}", data=data, headers=headers, method=method
        )
        try:
            with urllib.request.urlopen(request, timeout=300) as response:  # noqa: S310
                raw = response.read()
                return response.status, json.loads(raw) if raw else None
        except urllib.error.HTTPError as exc:
            raw = exc.read()
            try:
                return exc.code, json.loads(raw) if raw else None
            except json.JSONDecodeError:
                return exc.code, None

    def chat(self, token: str, question: str, mode: str) -> dict[str, Any]:
        """Run one chat question; returns the answer text, citations and outcome."""

        body = {
            "question": question,
            "mode": mode,
            "client_request_id": uuid.uuid4().hex[:24],
        }
        request = urllib.request.Request(
            f"{self.base}/api/v1/chat",
            data=json.dumps(body).encode(),
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {token}",
            },
            method="POST",
        )
        text, citations, done, error, event = [], [], None, None, None
        with urllib.request.urlopen(request, timeout=600) as response:  # noqa: S310
            for raw in response:
                line = raw.decode("utf-8").rstrip("\n")
                if line.startswith("event:"):
                    event = line[6:].strip()
                elif line.startswith("data:"):
                    data = json.loads(line[5:].strip())
                    if event == "token" and data.get("part") == "text":
                        text.append(data.get("text", ""))
                    elif event == "citation":
                        citations.append(data)
                    elif event == "done":
                        done = data
                    elif event == "error":
                        error = data
        return {
            "text": " ".join(text),
            "citations": citations,
            "done": done,
            "error": error,
        }


class Report:
    def __init__(self) -> None:
        self.failed = 0
        self.passed = 0

    def check(self, ok: bool, label: str, detail: str = "") -> bool:
        if ok:
            self.passed += 1
        else:
            self.failed += 1
        print(
            f"{'PASS' if ok else 'FAIL'}  {label}{('  — ' + detail) if detail else ''}"
        )
        return ok


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--api", default="http://127.0.0.1:8000")
    parser.add_argument(
        "--credentials", type=Path, default=ROOT / "var/dev-credentials.json"
    )
    parser.add_argument(
        "--no-chat", action="store_true", help="skip the model-backed checks"
    )
    args = parser.parse_args()

    api, report = Api(args.api), Report()
    creds = json.loads(args.credentials.read_text())[TENANT]
    manifest = tomllib.loads(MANIFEST.read_text("utf-8"))["documents"]
    checks = {d["title"]: d["check"] for d in manifest}

    tokens: dict[str, str] = {}
    me: dict[str, dict[str, Any]] = {}
    for department, (local, _) in DEPARTMENTS.items():
        for role in ("reader", "admin"):
            email = f"{local}.{role}@niletech.example"
            status, body = api.call(
                "POST",
                "/auth/login",
                body={
                    "tenant": TENANT,
                    "email": email,
                    "password": creds.get(email, ""),
                },
            )
            if not report.check(status == 200, f"sign in {email}", f"HTTP {status}"):
                continue
            tokens[email] = body["access_token"]
            _, who = api.call("GET", "/me", tokens[email])
            who.update(who.get("attributes") or {})
            me[email] = who
            groups = set(who.get("groups") or [])
            expected = (
                {"all-staff", f"{department}-team"} if role == "reader" else set()
            )
            report.check(
                who.get("email") == email
                and who.get("department") == department
                and (groups >= expected if role == "reader" else not groups),
                f"/me {email}",
                f"{department}, groups {sorted(groups)}",
            )
    if report.failed:
        sys.exit(1)

    # Every document's id and sharing, from the tenant access administrator (metadata only).
    status, body = api.call(
        "POST",
        "/auth/login",
        body={
            "tenant": TENANT,
            "email": "access.admin@niletech.example",
            "password": creds["access.admin@niletech.example"],
        },
    )
    _, everything = api.call("GET", "/admin/documents", body["access_token"])
    by_title = {d["title"]: d for d in everything}
    private: dict[str, dict[str, Any]] = {}
    for department, (local, title) in DEPARTMENTS.items():
        if title is None:
            country = me[f"{local}.reader@niletech.example"]["country"]
            title = next(
                d["title"]
                for d in everything
                if d["department"] == department and d["allowed_countries"] == [country]
            )
        private[department] = by_title[title]
    order = list(DEPARTMENTS)

    print("\n== Readers")
    for i, (department, (local, _)) in enumerate(DEPARTMENTS.items()):
        email = f"{local}.reader@niletech.example"
        token = tokens[email]
        own = private[department]
        other_department = order[(i + 1) % len(order)]
        other = private[other_department]
        shared = by_title[SHARED.get(department, SHARED_DEFAULT)]
        _, listed = api.call("GET", "/documents", token)
        titles = {d["title"] for d in listed}
        report.check(
            own["title"] in titles, f"{email} lists own private: {own['title']}"
        )
        report.check(
            shared["title"] in titles,
            f"{email} lists company-wide: {shared['title']} ({shared['department']})",
        )
        report.check(
            other["title"] not in titles,
            f"{email} does not list {other_department} private: {other['title']}",
        )
        status, body = api.call("GET", f"/documents/{own['document_id']}", token)
        report.check(
            status == 200 and body.get("can_read") is True,
            f"{email} opens own private",
            str(status),
        )
        status, body = api.call("GET", f"/documents/{shared['document_id']}", token)
        report.check(
            status == 200 and body.get("can_read") is True,
            f"{email} opens company-wide",
        )
        status, _ = api.call("GET", f"/documents/{other['document_id']}", token)
        report.check(
            status == 404,
            f"{email} direct access to {other_department} private",
            str(status),
        )

    print("\n== Admins")
    for i, (department, (local, _)) in enumerate(DEPARTMENTS.items()):
        email = f"{local}.admin@niletech.example"
        token = tokens[email]
        own = private[department]
        other_department = order[(i + 1) % len(order)]
        other = private[other_department]
        own_reader = me[f"{local}.reader@niletech.example"]
        other_reader = me[f"{DEPARTMENTS[other_department][0]}.reader@niletech.example"]
        status, users = api.call("GET", "/admin/users", token)
        report.check(
            status == 200 and {u["department"] for u in users} == {department},
            f"{email} lists only {department} users",
            f"{len(users or [])} users",
        )
        status, _ = api.call(
            "PATCH",
            f"/admin/users/{own_reader['user_id']}",
            token,
            {"display_name": own_reader["display_name"]},
        )
        report.check(
            status == 200,
            f"{email} updates own department's Reader (no-op)",
            str(status),
        )
        status, _ = api.call(
            "PATCH",
            f"/admin/users/{other_reader['user_id']}",
            token,
            {"display_name": other_reader["display_name"]},
        )
        report.check(
            status in (403, 404),
            f"{email} refused for {other_department} Reader",
            str(status),
        )
        status, docs = api.call("GET", "/admin/documents", token)
        report.check(
            status == 200
            and own["title"] in {d["title"] for d in docs}
            and {d["department"] for d in docs} == {department},
            f"{email} administers only {department} documents",
            f"{len(docs or [])} documents",
        )
        status, body = api.call("GET", f"/documents/{own['document_id']}", token)
        report.check(
            status == 200
            and body["can_administer"] is True
            and body["can_read"] is False,
            f"{email} sees own private document as metadata only (can_read false)",
        )
        # The exact current permissions of the other document, so nothing could change
        # even if the server wrongly accepted the request.
        spec = {
            "classification": other["classification"],
            "department_restricted": other["department_restricted"],
            "allowed_countries": other["allowed_countries"],
            "grants": [
                {"effect": g.split(":")[0], "group": g.split(":", 2)[2]}
                for g in other["grants"]
                if g.split(":")[1] == "group"
            ],
        }
        status, _ = api.call(
            "PUT", f"/documents/{other['document_id']}/permissions", token, spec
        )
        report.check(
            status in (403, 404),
            f"{email} refused permissions on {other_department} document",
            str(status),
        )
        status, _ = api.call("GET", "/admin/audit", token)
        report.check(status == 200, f"{email} reads its audit activity", str(status))

    if not args.no_chat:
        print("\n== Search (chat, documents mode)")
        for i, (department, (local, _)) in enumerate(DEPARTMENTS.items()):
            own = private[department]
            check = checks.get(own["title"]) or {
                "question": LEGAL_CHECK["question"].format(title=own["title"]),
                "expect": own["title"].split("—")[-1].strip(),
            }
            reader = f"{local}.reader@niletech.example"
            res = api.chat(tokens[reader], check["question"], "documents")
            cited = {c.get("title") for c in res["citations"]}
            report.check(
                own["title"] in cited and check["expect"] in res["text"],
                f"{reader}: {check['question']!r} cites {own['title']}",
                res["text"][:160] or str(res["done"] and res["done"].get("abstention")),
            )
            prev = order[(i - 1) % len(order)]
            outsider = f"{DEPARTMENTS[prev][0]}.reader@niletech.example"
            admin = f"{local}.admin@niletech.example"
            for who in (outsider, admin):
                res = api.chat(tokens[who], check["question"], "documents")
                cited = {c.get("title") for c in res["citations"]}
                report.check(
                    own["title"] not in cited and check["expect"] not in res["text"],
                    f"{who}: same question gets nothing from {own['title']}",
                    res["text"][:160]
                    or str(res["done"] and res["done"].get("abstention")),
                )

        print("\n== Engineering example (auto mode)")
        runbook = DEPARTMENTS["engineering"][1]
        res = api.chat(
            tokens["engineering.reader@niletech.example"], ENGINEERING_QUESTION, "auto"
        )
        cited = {c.get("title") for c in res["citations"]}
        report.check(
            runbook in cited and "2%" in res["text"],
            "engineering.reader gets the trigger with a runbook citation",
            res["text"][:300],
        )
        res = api.chat(
            tokens["sales.reader@niletech.example"], ENGINEERING_QUESTION, "auto"
        )
        engineering = {d["title"] for d in manifest if d["department"] == "engineering"}
        cited = {c.get("title") for c in res["citations"]}
        leaked = [
            t
            for t in ("2%", "10,000", "5 consecutive", "invoice-sync")
            if t in res["text"]
        ]
        report.check(
            not (cited & engineering) and not leaked,
            "sales.reader gets no Engineering fact, snippet or citation",
            res["text"][:300] or str(res["done"] and res["done"].get("abstention")),
        )

    print(f"\n{report.passed} passed, {report.failed} failed")
    sys.exit(1 if report.failed else 0)


if __name__ == "__main__":
    main()
