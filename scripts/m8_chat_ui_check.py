#!/usr/bin/env python3
"""M8 browser check of the chat UI with automatic routing (Playwright, headless Chromium).

The composer has no source picker: every question is routed by the server's orchestrator,
and each answer must carry the label of the handler that replied. Checks:

  status_badge     the header shows Connected · Qwen3-8B-AWQ (gateway) or FAKE model.
  no_source_picker the composer has no Source control.
  hello            "hello" gets a natural General reply (label General, no citations).
  general          a fresh open-ended question: label General, published, uncited.
  documents_leave  a fresh annual-leave question: label Documents, published with a
                   citation whose passage opens ("text hash verified") through
                   GET /api/v1/runs/{id}/citations/{cid} (access re-checked).
  sales_report     a sales question: label Sales report (SQL) and a verified table.
  email_draft      "Send email" under that report, a recipient, "Prepare draft for
                   approval": Approvals opens on a draft for exactly that report's run,
                   labelled Pending approval, with nothing sent; Approvals has no question
                   form (questions start in chat). With --mailpit: Approve this version,
                   Send now, the draft is delivered and Mailpit has exactly one new
                   message with that report's subject.
  clarify          a vague request ("the numbers?") gets one short clarifying question,
                   labelled as such, with no run.
  revalidation     same session, no reload: finance.reader gets a cited answer from the
                   finance commentary and opens the citation, switches to a new chat, an
                   administrator removes finance.reader from finance-team, and the chat is
                   reopened from Recents. While the replay is held open the old answer, its
                   citation and its passage are hidden ("Re-checking your access…"); after
                   it, the answer ends with access_revoked and the citation endpoint
                   returns 404. Membership is restored (also on failure) and a further
                   reopen shows the answer again: revalidation runs on every reopen.
  sales_refusal    sales.reader asks for restricted finance commentary: the documents
                   handler's no-sources refusal, no restricted figures on the page.
  history          the chats survive a reload and a new sign-in under Recents; a chat
                   reopens with its answers replayed (labels intact); Delete asks for
                   confirmation, removes it, and it stays gone after another reload; a
                   second employee cannot list, open or delete the first one's chat
                   (API 404) and does not see it in Recents.

For every run the script reads GET /api/v1/runs/{id} with the user's own token and
records ``inference_mode`` and the served chat model. With ``--expect-inference gateway``
the published answers must say ``gateway`` with the pinned revision and an actual model
call; with ``fake`` they must say ``fake`` (local plumbing check only, never model
evidence).

    python scripts/m8_chat_ui_check.py --web http://127.0.0.1:13000 \\
        --api http://127.0.0.1:18000 --credentials <dev-credentials.json> \\
        --out <new empty dir> --run-id <id> --expect-inference gateway

Passwords come from the credentials file and are typed into the page; they are never
printed or written to the evidence. Exit status 0 only if every check passes. ``--out``
must be new or empty (exit 2 otherwise), and the report records ``--run-id``, so a caller
accepts a run only on exit 0 plus a passing report carrying its own run id.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import sys
import time
import urllib.error
import urllib.request
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from playwright.sync_api import Page, Response, sync_playwright

TENANT = "niletech"
FINANCE = "finance.reader@niletech.example"
SALES = "sales.reader@niletech.example"
ADMIN = "access.admin@niletech.example"
PINNED_CHAT = ("Qwen/Qwen3-8B-AWQ", "4da05a8edb55c6046cce958586c33b61da07bb79")
LEAVE_Q = "If I don't use all my vacation this year, how many days can I roll over, and until when?"
RESTRICTED_Q = "Why did collections lag revenue in Q1 2026?"
RESTRICTED_MARKERS = ("370 open invoices", "NILETECH-FINANCE-SECRET")
GENERAL_Q = (
    "Suggest three practical ways a small team can make its weekly status meeting shorter "
    "and more useful."
)
REFUSAL = "I couldn't find information in documents you can access that answers this."
HELLO = "hello"
SALES_Q = "What were fulfilled sales in Q1 2026?"
VAGUE_Q = "the numbers?"
OFFLINE_CHECKS = ("offline_badge", "send_blocked", "history_available")


class _Done(Exception):
    """The offline gate ran; skip the answering checks."""


CHECKS = (
    "status_badge",
    "no_source_picker",
    "hello",
    "general",
    "documents_leave",
    "sales_report",
    "email_draft",
    "clarify",
    "revalidation",
    "sales_refusal",
    "history",
)


def api_json(api: str, path: str, token: str | None = None, body: Any = None) -> Any:
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(  # noqa: S310 - local stack
        api + path, data=data, headers=headers, method="POST" if data else "GET"
    )
    with urllib.request.urlopen(req, timeout=30) as resp:  # noqa: S310
        return json.loads(resp.read() or b"null")


def api_status(api: str, path: str, token: str, method: str = "GET") -> int:
    req = urllib.request.Request(  # noqa: S310 - local stack
        api + path, headers={"Authorization": f"Bearer {token}"}, method=method
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:  # noqa: S310
            return int(resp.status)
    except urllib.error.HTTPError as exc:
        return int(exc.code)


def api_put(api: str, path: str, token: str, body: Any) -> Any:
    req = urllib.request.Request(  # noqa: S310 - local stack
        api + path,
        data=json.dumps(body).encode(),
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        method="PUT",
    )
    with urllib.request.urlopen(req, timeout=30) as resp:  # noqa: S310
        return json.loads(resp.read() or b"null")


def set_groups(api: str, admin_token: str, email: str, change: Any) -> list[str]:
    """Change a user's groups through the admin API; returns the groups before."""

    users = api_json(api, "/api/v1/admin/users", admin_token)
    user = next(u for u in users if u["email"] == email)
    before = list(user["groups"])
    api_put(
        api,
        f"/api/v1/admin/users/{user['user_id']}/groups",
        admin_token,
        {"groups": change(before)},
    )
    return before


def conversation_ids(api: str, token: str) -> set[str]:
    listed = api_json(api, "/api/v1/conversations", token)["conversations"]
    return {c["conversation_id"] for c in listed}


class Ui:
    def __init__(self, page: Page, web: str, out: Path) -> None:
        self.page = page
        self.web = web
        self.out = out
        self.chats: list[dict[str, str | None]] = []
        self.citation_calls: list[tuple[str, int]] = []
        page.on("response", self._on_response)

    def _on_response(self, response: Response) -> None:
        url = response.url
        if url.endswith("/api/v1/chat") and response.request.method == "POST":
            self.chats.append(
                {
                    "run_id": response.headers.get("x-run-id"),
                    "handler": response.headers.get("x-handler"),
                    "conversation_id": response.headers.get("x-conversation-id"),
                }
            )
        elif "/citations/" in url and response.request.method == "GET":
            self.citation_calls.append((url.split("/api/v1", 1)[-1], response.status))

    def shot(self, name: str) -> str:
        path = self.out / f"{name}.png"
        self.page.screenshot(path=str(path), full_page=False)
        return path.name

    def sign_in(self, email: str, password: str) -> None:
        p = self.page
        p.goto(self.web)
        p.get_by_label("Organization").fill(TENANT)
        p.get_by_label("Email").fill(email)
        p.get_by_label("Password").fill(password)
        p.get_by_role("button", name="Sign in").click()
        p.get_by_text("What can I find for you today").wait_for(timeout=30_000)

    def sign_out(self) -> None:
        p = self.page
        p.get_by_role("button", name="Account menu").click()
        p.get_by_role("menuitem", name="Sign out").click()
        p.get_by_role("button", name="Sign in").wait_for(timeout=15_000)

    def ask(self, question: str, timeout_s: float) -> dict[str, Any]:
        """Type into the visible composer and press Enter (no source is chosen: the server
        routes the question); wait until the answer has finished."""

        p = self.page
        before = len(self.chats)
        composer = p.locator("form.composer").last  # the chat composer, not the report form
        box = composer.get_by_label("Your question")
        box.fill(question)
        box.press("Enter")
        deadline = time.monotonic() + timeout_s
        answer = p.locator(".convo .a").last
        while time.monotonic() < deadline:
            if (
                answer.locator(".verify").count()
                or answer.locator(".errbox").count()
                or answer.locator("p.clarify").count()
            ):
                break
            time.sleep(0.5)
        else:
            raise TimeoutError(f"no finished answer after {timeout_s:.0f} s")
        chat = self.chats[before] if len(self.chats) > before else {}
        return {
            "run_id": chat.get("run_id"),
            "handler_header": chat.get("handler"),
            "conversation_id": chat.get("conversation_id"),
            "label": answer.locator(".chip.handler").all_inner_texts(),
            "text": answer.inner_text(),
            "reply": answer.locator(".body > p:not(.note):not(.refuse)").all_inner_texts(),
            "pills": answer.locator(".vpill").all_inner_texts(),
            "error": answer.locator(".errbox").all_inner_texts(),
            "citations": answer.locator("button.cite").count(),
        }

    def recents(self) -> list[str]:
        rows = self.page.locator(".side .recent[data-conversation]")
        return [rows.nth(i).get_attribute("data-conversation") or "" for i in range(rows.count())]


def labelled(ui: dict[str, Any], want: str) -> list[str]:
    return (
        [] if ui.get("label") == [want] else [f"answer labelled {ui.get('label')!r}, not {want!r}"]
    )


def run_record(api: str, token: str, run_id: str | None) -> dict[str, Any]:
    if not run_id:
        return {"error": "no run id captured"}
    run = api_json(api, f"/api/v1/runs/{run_id}", token)
    diag = run.get("diagnostics") or {}
    served = (diag.get("served_models") or {}).get("models", {}).get("chat")
    calls = diag.get("model_calls") or []
    return {
        "run_id": run_id,
        "status": run.get("status"),
        "inference_mode": run.get("inference_mode"),
        "outcome_code": run.get("outcome_code"),
        "served_chat": served,
        "model_calls": calls,
    }


def real(record: dict[str, Any], expect: str, purpose: str) -> list[str]:
    """The run was answered by the expected inference. For the real gateway: the pinned
    Qwen revision was verified for this run and an actual model call with ``purpose``
    is recorded (measured duration and completion tokens)."""

    problems = []
    if record.get("inference_mode") != expect:
        problems.append(f"inference_mode={record.get('inference_mode')!r}, expected {expect!r}")
    calls = [c for c in record.get("model_calls") or [] if c.get("purpose") == purpose]
    if not calls:
        problems.append(f"no {purpose!r} model call recorded")
    if expect == "gateway":
        chat = record.get("served_chat") or {}
        if (chat.get("model"), chat.get("revision")) != PINNED_CHAT:
            problems.append(f"served chat {chat!r} is not the pinned {PINNED_CHAT}")
        if calls and not any((c.get("seconds") or 0) > 0 and c.get("tokens") for c in calls):
            problems.append(f"{purpose!r} call has no measured duration or token count")
    return problems


def mailpit_messages(mailpit: str) -> list[dict[str, Any]]:
    with urllib.request.urlopen(f"{mailpit}/api/v1/messages?limit=200", timeout=30) as resp:  # noqa: S310
        data = json.loads(resp.read())
    return list(data.get("messages") or [])


def email_workflow(  # noqa: PLR0915 - one scripted scenario
    page: Page, ui: Ui, args: argparse.Namespace, tokens: dict[str, str], run_id: str | None
) -> dict[str, Any]:
    problems: list[str] = []
    answer = page.locator(".convo .a").last
    send_email = answer.get_by_role("button", name="Send email")
    if not run_id or not send_email.count():
        return {"problems": ["no 'Send email' action under the report"], "pass": False}
    before = {
        d["action_id"] for d in api_json(args.api, "/api/v1/actions/email-drafts", tokens[FINANCE])
    }
    mail_before = len(mailpit_messages(args.mailpit)) if args.mailpit else None
    send_email.click()
    form = answer.get_by_role("group", name="Email")
    form.get_by_label("Recipient").select_option(label=f"Finance Reader ({FINANCE})")
    form.get_by_role("button", name="Prepare draft for approval").click()
    page.get_by_role("heading", name="Approvals").wait_for(timeout=15_000)
    drafts = api_json(args.api, "/api/v1/actions/email-drafts", tokens[FINANCE])
    new = [d for d in drafts if d["action_id"] not in before]
    draft = new[0] if len(new) == 1 else None
    result: dict[str, Any] = {"report_run_id": run_id, "new_drafts": len(new)}
    if draft is None:
        problems.append(f"expected exactly one new draft, found {len(new)}")
        return {**result, "problems": problems, "pass": False}
    row = page.locator(f"li[data-draft='{draft['action_id']}']")
    row.wait_for(timeout=15_000)
    pill = row.locator("button").first.inner_text()
    result.update(
        {
            "draft_id": draft["action_id"],
            "source_run_id": draft["source_run_id"],
            "status": draft["status"],
            "delivery": draft["delivery"],
            "subject": draft["subject"],
            "approvals_row": pill,
            "approvals_buttons": row.get_by_role("button").all_inner_texts(),
            "question_forms_on_approvals": page.locator(
                "section.view:not([hidden]) #question, section.view:not([hidden]) #ask-mode"
            ).count(),
            "screenshot": ui.shot("5-email-pending-approval"),
        }
    )
    if draft["source_run_id"] != run_id:
        problems.append(f"draft is for run {draft['source_run_id']}, not the report {run_id}")
    if draft["status"] != "draft" or draft["delivery"] is not None:
        problems.append(f"draft not pending: {draft['status']} {draft['delivery']}")
    if "Pending approval" not in pill:
        problems.append(f"Approvals does not show Pending approval: {pill!r}")
    if "Approve this version" not in result["approvals_buttons"]:
        problems.append("no 'Approve this version' button")
    if result["question_forms_on_approvals"]:
        problems.append("Approvals still has a question form")
    if args.mailpit:
        row.get_by_role("button", name="Approve this version").click()
        row.get_by_role("button", name="Send now").click()
        deadline = time.monotonic() + 90
        status = draft["status"]
        while time.monotonic() < deadline:
            current = api_json(
                args.api, f"/api/v1/actions/email-drafts/{draft['action_id']}", tokens[FINANCE]
            )
            status = current["status"]
            if status in ("delivered", "failed", "blocked", "cancelled"):
                break
            time.sleep(1)
        time.sleep(3)  # a duplicate send would land by now
        mails = mailpit_messages(args.mailpit)
        mine = [m for m in mails if (m.get("Subject") or "") == draft["subject"]]
        result.update(
            {
                "after_send_status": status,
                "mailpit_before": mail_before,
                "mailpit_after": len(mails),
                "mailpit_matching_subject": len(mine),
                "delivered_screenshot": ui.shot("5b-email-delivered"),
            }
        )
        if status != "delivered":
            problems.append(f"draft ended {status!r}, not delivered")
        if mail_before is None or len(mails) != mail_before + 1:
            problems.append(f"Mailpit went {mail_before} -> {len(mails)}, expected exactly +1")
    page.locator(".rail button[aria-label='Ask']").click()
    return {**result, "problems": problems, "pass": not problems}


def answer_state(page: Page, index: int = -1) -> dict[str, Any]:
    answers = page.locator(".convo .a")
    answer = answers.last if index == -1 else answers.nth(index)
    return {
        "label": answer.locator(".chip.handler").all_inner_texts(),
        "status": answer.locator(".step.run").all_inner_texts(),
        "reply": answer.locator(".body > p:not(.note):not(.refuse)").all_inner_texts(),
        "citations": answer.locator("button.cite").count(),
        "error": answer.locator(".errbox").all_inner_texts(),
        "passages": page.locator(".panel .pcard blockquote").count(),
    }


def wait_finished(page: Page, index: int, timeout_s: float) -> None:
    answer = page.locator(".convo .a").nth(index)
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline and not (
        answer.locator(".errbox").count() or answer.locator(".verify").count()
    ):
        page.wait_for_timeout(250)


def revalidation(  # noqa: PLR0915 - one scripted scenario
    page: Page, ui: Ui, args: argparse.Namespace, creds: dict[str, str], tokens: dict[str, str]
) -> dict[str, Any]:
    """Same session, no reload: an older cited answer, a newer reply in flight, switch away,
    revoke access, reopen. The older answer stays hidden during and after the re-check; the
    newer reply keeps working and finishes."""

    problems: list[str] = []
    page.get_by_role("button", name="New chat").click()
    cited = ui.ask(RESTRICTED_Q, args.timeout)
    chat, run_id = cited["conversation_id"], cited["run_id"]
    old_reply = [t for t in cited["reply"] if t.strip()]
    if cited["label"] != ["Documents"] or not cited["citations"] or not old_reply:
        problems.append(
            f"no cited Documents answer to start from: {cited['label']} {cited['citations']}"
        )
        return {"ui": cited, "problems": problems, "pass": False}
    page.locator(".convo .a").last.locator("button.cite").first.click()
    page.get_by_text("text hash verified").first.wait_for(timeout=30_000)
    citation_paths = [path for path, code in ui.citation_calls if run_id in path and code == 200]
    before_shot = ui.shot("7a-revalidation-cited")
    page.get_by_role("button", name="Close panel").click()

    # A newer question in the same chat; its request is held, so the reply is in flight.
    live_held: list[Any] = []
    page.route("**/api/v1/chat", lambda route: live_held.append(route))
    box = page.locator("form.composer").last.get_by_label("Your question")
    box.fill(HELLO)
    box.press("Enter")
    deadline = time.monotonic() + 15
    while not live_held and time.monotonic() < deadline:
        page.wait_for_timeout(100)
    if not live_held:
        problems.append("the newer question was not sent")

    page.get_by_role("button", name="New chat").click()  # switch away
    admin = api_json(
        args.api,
        "/api/v1/auth/login",
        body={"tenant": TENANT, "email": ADMIN, "password": creds[ADMIN]},
    )["access_token"]
    original = set_groups(args.api, admin, FINANCE, lambda g: [x for x in g if x != "finance-team"])
    held: list[Any] = []
    pattern = f"**/api/v1/runs/{run_id}/events**"
    during: dict[str, Any] = {}
    after: dict[str, Any] = {}
    live: dict[str, Any] = {}
    restored: dict[str, Any] = {}
    history_held: list[Any] = []
    history_pattern = f"**/api/v1/conversations/{chat}"
    race: dict[str, Any] = {}
    try:
        # Hold the chat's history request and the older answer's replay, so the moments
        # "history loading" and "re-checking" can be inspected.
        page.route(history_pattern, lambda route: history_held.append(route))
        page.route(pattern, lambda route: held.append(route))
        row = page.locator(f".side .recent[data-conversation='{chat}'] button.row")
        row.click()
        deadline = time.monotonic() + 30
        while not history_held and time.monotonic() < deadline:
            page.wait_for_timeout(200)
        during = answer_state(page, 0)
        during["answers"] = page.locator(".convo .a").count()
        during["live_reply"] = answer_state(page, -1)
        during["history_held"] = bool(history_held)
        during["page_has_old_text"] = any(t in page.inner_text("body") for t in old_reply)
        during["screenshot"] = ui.shot("7b-revalidation-during")
        if not history_held:
            problems.append("the reopen did not load the chat's history from the server")
        if during["page_has_old_text"] or during["citations"] or during["passages"]:
            problems.append(f"old answer visible while re-checking: {during}")
        if not any("Re-checking your access" in t for t in during["status"]):
            problems.append(f"no re-checking state shown: {during['status']}")
        if during["answers"] != 2 or not any(
            "Working" in t for t in during["live_reply"]["status"]
        ):
            problems.append(f"the newer reply is not still in flight: {during['live_reply']}")

        # Race: the newer reply finishes while the history is still loading.
        for route in live_held:
            route.continue_()
        live_held.clear()
        page.unroute("**/api/v1/chat")
        wait_finished(page, 1, args.timeout)
        race["live_before_history"] = answer_state(page, 1)
        for route in history_held:
            route.continue_()
        page.unroute(history_pattern)
        deadline = time.monotonic() + 30
        while not held and time.monotonic() < deadline:
            page.wait_for_timeout(200)
        page.wait_for_timeout(500)
        race["replay_held"] = bool(held)
        race["older_after_history"] = answer_state(page, 0)
        race["live_after_history"] = live = answer_state(page, 1)
        race["screenshot"] = ui.shot("7c-revalidation-race")
        if not held:
            problems.append("the reopen did not replay the older answer from the server")
        if live["label"] != ["General"] or not any(t.strip() for t in live["reply"]):
            problems.append(f"the newer reply was lost when the history arrived: {live}")
        if any("Re-checking" in t for t in live["status"]):
            problems.append("the finished newer reply was left re-checking")
        older = race["older_after_history"]
        if older["citations"] or any(t in page.inner_text("body") for t in old_reply):
            problems.append("the older answer appeared before its replay was re-checked")

        # Release the older answer's replay: it ends with access_revoked and stays hidden.
        for route in held:
            route.continue_()
        page.unroute(pattern)
        wait_finished(page, 0, 60)
        after = answer_state(page, 0)
        after["page_has_old_text"] = any(t in page.inner_text("body") for t in old_reply)
        after["leaked_markers"] = [m for m in RESTRICTED_MARKERS if m in page.content()]
        after["screenshot"] = ui.shot("7d-revalidation-after")
        after["citation_status"] = [
            api_status(args.api, f"/api/v1{path}", tokens[FINANCE]) for path in citation_paths
        ]
        if after["page_has_old_text"] or after["citations"] or after["passages"]:
            problems.append(f"old answer came back after re-checking: {after}")
        if after["leaked_markers"]:
            problems.append(f"restricted content on the page: {after['leaked_markers']}")
        if not any("access_revoked" in t or "no longer have access" in t for t in after["error"]):
            problems.append(f"no access_revoked after re-checking: {after['error']}")
        if not citation_paths or any(code != 404 for code in after["citation_status"]):
            problems.append(f"citation endpoint after revocation: {after['citation_status']}")
        final_live = answer_state(page, 1)
        if final_live["reply"] != live["reply"]:
            problems.append("the newer reply changed when the older answer's replay ended")
    finally:
        set_groups(args.api, admin, FINANCE, lambda g: original)
        for route in [*live_held, *history_held, *held]:  # only if it stopped early
            with contextlib.suppress(Exception):
                route.continue_()
    # Reopen again with access restored: revalidation runs every time, so it comes back.
    page.get_by_role("button", name="New chat").click()
    page.locator(f".side .recent[data-conversation='{chat}'] button.row").click()
    wait_finished(page, 0, 60)
    restored = answer_state(page, 0)
    restored["screenshot"] = ui.shot("7e-revalidation-restored")
    if not restored["citations"] or not any(t.strip() for t in restored["reply"]):
        problems.append(f"answer did not come back after access was restored: {restored}")
    return {
        "question": RESTRICTED_Q,
        "newer_question": HELLO,
        "chat": chat,
        "run_id": run_id,
        "cited": {**cited, "screenshot": before_shot},
        "revoked": "finance.reader removed from finance-team by access.admin",
        "during": during,
        "after": after,
        "race": race,
        "live_reply": live,
        "restored": restored,
        "problems": problems,
        "pass": not problems,
    }


def offline_gate(
    page: Page, ui: Ui, args: argparse.Namespace, creds: dict[str, str]
) -> dict[str, Any]:
    """Real-model only: with the gateway unavailable (or the server in fake mode) the badge
    reads Real model offline, Send is disabled and nothing is sent; saved chats still open."""

    checks: dict[str, Any] = {}
    ui.sign_in(FINANCE, creds[FINANCE])
    badge = page.locator("button.chip.status")
    label = ""
    for _ in range(120):
        label = badge.inner_text().strip()
        if label not in ("Checking…", ""):
            break
        time.sleep(0.5)
    checks["offline_badge"] = {
        "label": label,
        "title": badge.get_attribute("title"),
        "screenshot": ui.shot("0-offline-badge"),
        "problems": [] if label == "Real model offline" else [f"badge shows {label!r}"],
    }
    composer = page.locator("form.composer").last
    composer.get_by_label("Your question").fill(HELLO)
    send = composer.get_by_role("button", name="Ask")
    before = len(ui.chats)
    composer.get_by_label("Your question").press("Enter")
    page.wait_for_timeout(2000)
    note = page.locator(".offline-note").all_inner_texts()
    blocked = {
        "send_disabled": send.is_disabled(),
        "requests_sent": len(ui.chats) - before,
        "note": note,
        "screenshot": ui.shot("1-offline-send-blocked"),
    }
    problems = []
    if not blocked["send_disabled"]:
        problems.append("Send is enabled")
    if blocked["requests_sent"]:
        problems.append("a question was sent to the server")
    if not any("Real model offline" in t for t in note):
        problems.append("no offline notice")
    checks["send_blocked"] = {**blocked, "problems": problems}
    rows = page.locator(".side .recent[data-conversation]")
    problems = []
    opened: dict[str, Any] = {"saved_chats": rows.count()}
    if rows.count():
        rows.first.locator("button.row").click()
        page.locator(".convo .a").first.wait_for(timeout=15_000)
        wait_finished(page, 0, 60)
        opened.update(answer_state(page, 0))
        opened["screenshot"] = ui.shot("2-offline-history")
        if not (opened["reply"] or opened["error"]):
            problems.append("the saved chat did not open")
    else:
        problems.append("no saved chats to open")
    checks["history_available"] = {**opened, "problems": problems}
    for check in checks.values():
        check["pass"] = not check["problems"]
    ui.sign_out()
    return checks


def main() -> int:  # noqa: PLR0915
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--web", required=True)
    ap.add_argument("--api", required=True)
    ap.add_argument("--credentials", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument(
        "--expect-inference",
        choices=["gateway", "fake", "offline"],
        required=True,
        help="gateway: real Qwen; fake: an automated-test build (VITE_TEST_ALLOW_FAKE_MODEL) "
        "with the labelled fake double; offline: the real-model-only gate (no question sent)",
    )
    ap.add_argument("--timeout", type=float, default=300.0, help="per question (s)")
    ap.add_argument(
        "--documents-question", default=LEAVE_Q, help="annual-leave question (fresh wording)"
    )
    ap.add_argument("--general-question", default=GENERAL_Q, help="open-ended General question")
    ap.add_argument(
        "--mailpit",
        default=None,
        help="Mailpit base URL: also approve and send the drafted email and check exactly "
        "one delivery (omit where no Mailpit runs, e.g. Colab: stops at Pending approval)",
    )
    ap.add_argument(
        "--run-id",
        default=None,
        help="written into the report so the caller can tell it came from this run",
    )
    args = ap.parse_args()
    out = Path(args.out)
    if out.exists() and any(out.iterdir()):
        # Fresh evidence only: an old report in this folder could be mistaken for this run's.
        print(f"--out {out} is not empty; use a new folder for every check", file=sys.stderr)
        return 2
    out.mkdir(parents=True, exist_ok=True)
    run_id = args.run_id or f"{datetime.now(UTC):%Y%m%dT%H%M%S%fZ}"
    creds = json.loads(Path(args.credentials).read_text())[TENANT]
    tokens = {
        u: api_json(
            args.api,
            "/api/v1/auth/login",
            body={"tenant": TENANT, "email": u, "password": creds[u]},
        )["access_token"]
        for u in (FINANCE, SALES)
    }
    status = api_json(args.api, "/api/v1/model/status", tokens[FINANCE])
    result: dict[str, Any] = {
        "run_id": run_id,
        "started_at": datetime.now(UTC).isoformat(),
        "web": args.web,
        "api": args.api,
        "expect_inference": args.expect_inference,
        "model_status": status,
        "checks": {},
    }
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        ui = Ui(page, args.web, out)
        checks: dict[str, Any] = result["checks"]
        try:
            if args.expect_inference == "offline":
                checks.update(offline_gate(page, ui, args, creds))
                raise _Done
            ui.sign_in(FINANCE, creds[FINANCE])
            result["model_chip"] = page.locator(".scope .chip").all_inner_texts()
            # The header's model status button: Connected only after the backend's
            # authenticated readiness check of the pinned Qwen chat server.
            want = (
                "Connected · Qwen3-8B-AWQ"
                if args.expect_inference == "gateway"
                else "FAKE model (test build)"
            )
            badge = page.locator("button.chip.status")
            label = ""
            for _ in range(120):
                label = badge.inner_text().strip()
                if label == want:
                    break
                time.sleep(0.5)
            checks["status_badge"] = {
                "label": label,
                "title": badge.get_attribute("title"),
                "screenshot": ui.shot("0-status-badge"),
                "problems": [] if label == want else [f"badge shows {label!r}, expected {want!r}"],
                "pass": label == want,
            }
            pickers = page.locator("form.composer select, form.composer [aria-label='Source']")
            checks["no_source_picker"] = {
                "source_controls": pickers.count(),
                "problems": []
                if pickers.count() == 0
                else ["the composer still has a Source control"],
                "pass": pickers.count() == 0,
            }

            # hello, then a fresh general question in the same chat.
            hello = ui.ask(HELLO, args.timeout)
            hello_rec = run_record(args.api, tokens[FINANCE], hello["run_id"])
            hello["screenshot"] = ui.shot("1-hello")
            problems = labelled(hello, "General") + real(
                hello_rec, args.expect_inference, "general"
            )
            if hello["handler_header"] != "general":
                problems.append(f"routed to {hello['handler_header']!r}")
            if not any(t.strip() for t in hello["reply"]):
                problems.append("empty reply")
            if hello["citations"]:
                problems.append("hello reply has citations")
            checks["hello"] = {
                "question": HELLO,
                "ui": hello,
                "run": hello_rec,
                "problems": problems,
                "pass": not problems,
            }
            history_chat = hello["conversation_id"]

            gen = ui.ask(args.general_question, args.timeout)
            gen_rec = run_record(args.api, tokens[FINANCE], gen["run_id"])
            gen["screenshot"] = ui.shot("2-general")
            problems = labelled(gen, "General") + real(gen_rec, args.expect_inference, "general")
            if gen_rec.get("outcome_code") != "general_model_reply_unverified":
                problems.append(f"outcome_code {gen_rec.get('outcome_code')!r}")
            if gen["citations"]:
                problems.append("general reply has citations")
            if not any(t.strip() for t in gen["reply"]):
                problems.append("general reply is empty")
            if args.expect_inference == "gateway" and any("FAKE" in t for t in gen["reply"]):
                problems.append("general reply carries a FAKE label")
            if gen["conversation_id"] != history_chat:
                problems.append("the follow-up was not saved to the same chat")
            checks["general"] = {
                "question": args.general_question,
                "ui": gen,
                "run": gen_rec,
                "problems": problems,
                "pass": not problems,
            }

            # documents: fresh leave question in a new chat, citation opens.
            page.get_by_role("button", name="New chat").click()
            leave = ui.ask(args.documents_question, args.timeout)
            opened: dict[str, Any] = {}
            if leave["citations"]:
                page.locator(".convo .a").last.locator("button.cite").first.click()
                page.get_by_text("text hash verified").first.wait_for(timeout=30_000)
                opened = {
                    "passage": page.locator(".panel .pcard.on blockquote").first.inner_text(),
                    "badge": "text hash verified",
                }
            leave_rec = run_record(args.api, tokens[FINANCE], leave["run_id"])
            leave["screenshot"] = ui.shot("3-documents-leave")
            problems = labelled(leave, "Documents") + real(
                leave_rec, args.expect_inference, "answer"
            )
            if leave_rec.get("status") != "published":
                problems.append(f"run status {leave_rec.get('status')!r}")
            if not leave["citations"]:
                problems.append("no citation in the reply")
            if not opened:
                problems.append("citation passage did not open")
            if not any(code == 200 for _, code in ui.citation_calls):
                problems.append("no 200 from the citation endpoint")
            checks["documents_leave"] = {
                "question": args.documents_question,
                "ui": leave,
                "opened": opened,
                "citation_requests": ui.citation_calls[:],
                "run": leave_rec,
                "problems": problems,
                "pass": not problems,
            }
            page.get_by_role("button", name="Close panel").click()

            # sales report: verified table and the email-for-approval action.
            page.get_by_role("button", name="New chat").click()
            sales = ui.ask(SALES_Q, args.timeout)
            sales_rec = run_record(args.api, tokens[FINANCE], sales["run_id"])
            answer = page.locator(".convo .a").last
            table_rows = answer.locator("table.res tbody tr").count()
            sales["table_rows"] = table_rows
            sales["screenshot"] = ui.shot("4-sales-report")
            problems = labelled(sales, "Sales report (SQL)") + real(
                sales_rec, args.expect_inference, "sql"
            )
            if sales_rec.get("status") != "published":
                problems.append(f"run status {sales_rec.get('status')!r}")
            if not table_rows:
                problems.append("no verified table")
            if not any("Numbers match query rows" in p for p in sales["pills"]):
                problems.append("figures not shown as verified")
            checks["sales_report"] = {
                "question": SALES_Q,
                "ui": sales,
                "run": sales_rec,
                "problems": problems,
                "pass": not problems,
            }

            # email: "Send email" under the report prepares a draft for that exact report;
            # Approvals shows it as Pending approval; delivery only after Approve -> Send now.
            checks["email_draft"] = email_workflow(page, ui, args, tokens, sales["run_id"])

            # clarify: a vague request gets a short question back and starts no run.
            page.get_by_role("button", name="New chat").click()
            vague = ui.ask(VAGUE_Q, args.timeout)
            clarify_text = page.locator(".convo .a").last.locator("p.clarify").all_inner_texts()
            vague["clarifying_question"] = clarify_text
            vague["screenshot"] = ui.shot("6-clarify")
            problems = labelled(vague, "Clarifying question")
            if vague["handler_header"] != "clarify":
                problems.append(f"routed to {vague['handler_header']!r}")
            if vague["run_id"]:
                problems.append("a clarifying question started a run")
            if not clarify_text or "?" not in clarify_text[0]:
                problems.append("no clarifying question shown")
            checks["clarify"] = {
                "question": VAGUE_Q,
                "ui": vague,
                "problems": problems,
                "pass": not problems,
            }

            # revalidation: same session, no reload. Cited answer, switch away, revoke,
            # reopen: the old answer stays hidden while it is re-checked and afterwards.
            checks["revalidation"] = revalidation(page, ui, args, creds, tokens)

            # history: reload (the token is memory-only, so sign in again), reopen, delete.
            problems = []
            page.reload()
            ui.sign_in(FINANCE, creds[FINANCE])
            page.locator(f".side .recent[data-conversation='{history_chat}']").wait_for(
                timeout=15_000
            )
            after_reload = ui.recents()
            for chat in {history_chat, leave["conversation_id"], sales["conversation_id"]}:
                if chat not in after_reload:
                    problems.append(f"chat {chat} missing from Recents after reload")
            row = page.locator(f".side .recent[data-conversation='{history_chat}']")
            row.locator("button.row").click()
            thread = page.locator(".convo .a")
            deadline = time.monotonic() + 60
            while time.monotonic() < deadline and (
                thread.count() < 2 or thread.locator(".verify").count() < 2
            ):
                time.sleep(0.5)
            reopened = {
                "questions": page.locator(".convo .u").all_inner_texts(),
                "labels": thread.locator(".chip.handler").all_inner_texts(),
                "replies": [
                    thread.nth(i).locator(".body > p:not(.note):not(.refuse)").all_inner_texts()
                    for i in range(thread.count())
                ],
                "screenshot": ui.shot("8-history-reopened"),
            }
            if reopened["questions"] != [HELLO, args.general_question]:
                problems.append(f"reopened questions {reopened['questions']!r}")
            if reopened["labels"] != ["General", "General"]:
                problems.append(f"reopened labels {reopened['labels']!r}")
            if not all(any(t.strip() for t in r) for r in reopened["replies"]):
                problems.append("a reopened answer is empty")

            # A second employee cannot list, open or delete it.
            sales_token = tokens[SALES]
            other = {
                "listed": history_chat in conversation_ids(args.api, sales_token),
                "open": api_status(args.api, f"/api/v1/conversations/{history_chat}", sales_token),
                "delete": api_status(
                    args.api, f"/api/v1/conversations/{history_chat}", sales_token, "DELETE"
                ),
            }
            if other != {"listed": False, "open": 404, "delete": 404}:
                problems.append(f"second employee reached the chat: {other}")
            if history_chat not in conversation_ids(args.api, tokens[FINANCE]):
                problems.append("the owner lost the chat after the second employee's attempts")

            # Delete with confirmation; gone now and after another reload.
            row.hover()
            row.get_by_role("button", name="Delete chat:").click()
            confirm = page.get_by_role("group", name="Delete chat:")
            confirm.get_by_role("button", name="Delete", exact=True).click()
            page.locator(f".side .recent[data-conversation='{history_chat}']").wait_for(
                state="detached", timeout=15_000
            )
            ui.shot("9-history-deleted")
            gone_api = history_chat not in conversation_ids(args.api, tokens[FINANCE])
            page.reload()
            ui.sign_in(FINANCE, creds[FINANCE])
            time.sleep(1.5)
            gone_ui = history_chat not in ui.recents()
            if not gone_api:
                problems.append("the deleted chat is still listed by the API")
            if not gone_ui:
                problems.append("the deleted chat came back after reload")
            ui.sign_out()

            # restricted question as an employee without access; finance's chats are not shown.
            ui.sign_in(SALES, creds[SALES])
            time.sleep(1.5)
            sales_recents = ui.recents()
            leaked_chats = {leave["conversation_id"], sales["conversation_id"]} & set(sales_recents)
            if leaked_chats:
                problems.append(f"second employee sees the first one's chats: {leaked_chats}")
            checks["history"] = {
                "chat": history_chat,
                "recents_after_reload": after_reload,
                "reopened": reopened,
                "second_employee": other,
                "deleted": {"api": gone_api, "after_reload": gone_ui},
                "second_employee_recents": sales_recents,
                "problems": problems,
                "pass": not problems,
            }
            refused = ui.ask(RESTRICTED_Q, args.timeout)
            ref_rec = run_record(args.api, tokens[SALES], refused["run_id"])
            refused["screenshot"] = ui.shot("10-sales-refusal")
            problems = labelled(refused, "Documents")
            if REFUSAL not in refused["text"]:
                problems.append("the reply is not the no-sources refusal")
            leaked = [m for m in RESTRICTED_MARKERS if m in page.content()]
            if leaked:
                problems.append(f"restricted content on the page: {leaked}")
            if ref_rec.get("inference_mode") != args.expect_inference:
                problems.append(f"inference_mode={ref_rec.get('inference_mode')!r}")
            checks["sales_refusal"] = {
                "question": RESTRICTED_Q,
                "ui": refused,
                "run": ref_rec,
                "problems": problems,
                "pass": not problems,
            }
            ui.sign_out()
        except _Done:
            pass
        finally:
            browser.close()
    result["finished_at"] = datetime.now(UTC).isoformat()
    expected = OFFLINE_CHECKS if args.expect_inference == "offline" else CHECKS
    result["pass"] = set(result["checks"]) == set(expected) and all(
        c["pass"] for c in result["checks"].values()
    )
    (out / "m8-chat-ui-check.json").write_text(
        json.dumps(result, indent=2, ensure_ascii=False) + "\n"
    )
    for name, check in result["checks"].items():
        print(f"{name}: {'PASS' if check['pass'] else 'FAIL ' + '; '.join(check['problems'])}")
    print(
        "UI check", "PASSED" if result["pass"] else "FAILED", f"-> {out / 'm8-chat-ui-check.json'}"
    )
    return 0 if result["pass"] else 1


if __name__ == "__main__":
    sys.exit(main())
