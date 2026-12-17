#!/usr/bin/env python3
"""Prepare and edit an offline review draft from a verified report. No email is sent."""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
QUESTION = "What were NileTech's net (tax-exclusive) fulfilled sales for Q1 2026, in USD?"
TENANT = "niletech"
SENDER = "finance.reader@niletech.example"
ADMIN = "access.admin@niletech.example"
UNAUTHORIZED = "board.member@niletech.example"


class Http(Exception):
    def __init__(self, status: int, body: Any) -> None:
        super().__init__(f"{status}: {body}")
        self.status, self.body = status, body


def call(method: str, url: str, token: str | None = None, body: object = None) -> Any:
    data = json.dumps(body).encode() if body is not None else None
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=300) as response:  # noqa: S310 - local
            raw = response.read()
            return json.loads(raw) if raw and raw[:1] in b"[{" else raw.decode()
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        raise Http(exc.code, json.loads(raw) if raw else None) from None


def login(api: str, creds: dict[str, Any], email: str) -> str:
    body = {"tenant": TENANT, "email": email, "password": creds[TENANT][email]}
    return str(call("POST", f"{api}/api/v1/auth/login", body=body)["access_token"])


def sse_events(raw: str) -> list[dict[str, Any]]:
    events = []
    for block in raw.split("\n\n"):
        fields = dict(
            line.split(": ", 1) for line in block.split("\n") if ": " in line and line[0] != ":"
        )
        if "event" in fields:
            events.append({"event": fields["event"], "data": json.loads(fields["data"])})
    return events


def expect_error(log: dict[str, Any], key: str, fn: Any, status: int) -> None:
    try:
        fn()
    except Http as exc:
        log[key] = {"status": exc.status, "body": exc.body}
        if exc.status != status:
            raise SystemExit(f"{key}: expected {status}, got {exc.status}") from None
        print(f"  ok  {key}: {exc.status} {exc.body['error']['code']}")
        return
    raise SystemExit(f"{key}: expected HTTP {status}, the call succeeded")


def main() -> None:  # noqa: PLR0915 - a linear script
    parser = argparse.ArgumentParser()
    parser.add_argument("--api", default="http://localhost:8000")
    parser.add_argument("--credentials", default=str(ROOT / "var/dev-credentials.json"))
    args = parser.parse_args()
    api, actions = args.api.rstrip("/"), args.api.rstrip("/") + "/api/v1/actions"
    creds = json.loads(Path(args.credentials).read_text())
    log: dict[str, Any] = {"started_at": datetime.now(UTC).isoformat(), "api": api}

    admin = login(api, creds, ADMIN)
    settings = call("GET", f"{api}/api/v1/tenant/settings", admin)
    packs = sorted({*settings["enabled_packs"], "actions"})
    log["tenant_settings"] = call(
        "PUT",
        f"{api}/api/v1/admin/tenant/settings",
        admin,
        {"enabled_packs": packs},
    )
    print("1. actions pack enabled")

    token = login(api, creds, SENDER)
    started = time.monotonic()
    raw = call("POST", f"{api}/api/v1/chat", token, {"question": QUESTION, "mode": "report"})
    events = sse_events(raw)
    done = next(e["data"] for e in events if e["event"] == "done")
    log["report"] = {"seconds": round(time.monotonic() - started, 2), "events": events}
    if done["outcome"] != "published":
        raise SystemExit(f"report not published: {done}")
    run_id = done["run_id"]
    verification = done["verification"]
    print(f"2. verified report published: run {run_id}, {verification['label']},"
          f" inference={verification['inference_mode']}")

    recipients = {r["email"]: r for r in call("GET", f"{actions}/recipients", token)}
    expect_error(
        log,
        "draft_to_unauthorized_recipient",
        lambda: call("POST", f"{actions}/email-drafts", token,
                     {"source_run_id": run_id,
                      "recipient_user_id": recipients[UNAUTHORIZED]["user_id"]}),
        422,
    )
    print("3. a recipient without dataset access cannot be drafted")

    me = recipients[SENDER]["user_id"]
    v1 = call("POST", f"{actions}/email-drafts", token,
              {"source_run_id": run_id, "recipient_user_id": me})
    log["draft_v1"] = v1
    v2 = call("PUT", f"{actions}/email-drafts/{v1['action_id']}", token, {
        "version": 1, "draft_sha256": v1["draft_sha256"], "recipient_user_id": me,
        "subject": v1["subject"] + " (reviewed)",
        "body": v1["body"] + "\n\nReviewed before sending.",
    })
    log["draft_v2"] = v2
    if v2["provider"] != "draft" or v2["status"] != "draft" or v2["delivery"] is not None:
        raise SystemExit("Expected a review-only draft")
    log["final"] = v2
    print("4. Saved the revised draft for review")
    log["finished_at"] = datetime.now(UTC).isoformat()
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    out = ROOT / "var" / f"m6-demo-{stamp}.json"
    out.write_text(json.dumps(log, indent=2, ensure_ascii=False))
    print(f"evidence: {out.relative_to(ROOT)}")


if __name__ == "__main__":
    try:
        main()
    except Http as exc:
        sys.exit(f"HTTP {exc.status}: {exc.body}")
