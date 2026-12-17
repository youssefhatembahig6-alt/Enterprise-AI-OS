"""Provider adapters (ADR 1001). One bounded read per operation, typed parsing only.

Adapters never see a request's tenant or user; they get a ``ProviderContext`` the
service built after every policy check, with the allowlisted object references already
narrowed. All provider text is untrusted evidence: it is returned as display text and
never interpreted. Fields outside each adapter's fixed list are never requested.

PR 0 ships these against the offline fakes. Live checks per provider (consent, identity
mapping, membership rechecks) land in PRs 2-6; each adapter marks what is still pending.
"""

from __future__ import annotations

import ipaddress
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any
from urllib.parse import urlsplit

import httpx

from app.config import Settings
from app.integrations import fakes
from app.integrations.contracts import (
    PROVIDER_EVIDENCE_KIND,
    Budget,
    Completeness,
    DocsReadRequest,
    Evidence,
    JiraSearchRequest,
    Locator,
    Money,
    OdooReadRequest,
    Operation,
    Outcome,
    Provider,
    ProviderContext,
    ReadResult,
    SlackHistoryRequest,
    TestResult,
    WebSearchRequest,
)
from app.integrations.http import Deadline, ProviderError, ProviderHttp

MAX_TEXT = 600
MAX_ITEMS = 120
CENT = Decimal("0.01")


def _clip(text: str, limit: int = MAX_TEXT) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _failure(exc: ProviderError, calls: int) -> ReadResult:
    if exc.code == "rate_limited":
        return ReadResult(
            Outcome.RATE_LIMITED,
            retry_after_seconds=exc.retry_after,
            provider_calls=calls,
            detail_code="rate_limited",
        )
    if exc.code in ("unauthorized", "forbidden", "not_found"):
        return ReadResult(Outcome.DENIED, provider_calls=calls, detail_code=exc.code)
    return ReadResult(Outcome.UNAVAILABLE, provider_calls=calls, detail_code=exc.code)


class _Base:
    provider: Provider
    operations: tuple[Operation, ...]

    def __init__(self, http: ProviderHttp) -> None:
        self.http = http

    def reauthorize(self, ctx: ProviderContext) -> str:
        return "start_again"

    def disconnect(self, ctx: ProviderContext) -> str:
        return "local_only"  # remote revocation is reported separately per provider

    def _bearer(self, ctx: ProviderContext) -> dict[str, str]:
        if not ctx.credential:
            raise ProviderError("not_configured")
        return {"Authorization": f"Bearer {ctx.credential}"}

    def _evidence(self, ctx: ProviderContext, **kwargs: Any) -> Evidence:
        return Evidence(
            source=self.provider,
            kind=PROVIDER_EVIDENCE_KIND[self.provider],
            observed_at=ctx.now.astimezone(UTC),
            **kwargs,
        )


# -- Google Docs ---------------------------------------------------------------------------


class GoogleDocsAdapter(_Base):
    """documents.get with tabs and without suggestions (PR 2: personal OAuth identity)."""

    provider = Provider.GOOGLE_DOCS
    operations = (Operation.DOCS_READ,)

    def test(self, ctx: ProviderContext, budget: Budget) -> TestResult:
        # A real check needs the user's own grant (PR 2). Never borrows Drive's operator.
        ok = bool(ctx.credential)
        return TestResult(ok, "ok" if ok else "not_configured", ctx.external_account)

    def read(self, ctx: ProviderContext, request: DocsReadRequest, budget: Budget) -> ReadResult:
        if request.document not in ctx.allowed_refs:
            return ReadResult(Outcome.DENIED, detail_code="not_selected")
        deadline = Deadline.start(budget)
        try:
            ctx.checkpoint()
            doc = self.http.request(
                "GET",
                f"/v1/documents/{request.document}",
                deadline=deadline,
                headers=self._bearer(ctx),
                params={
                    "includeTabsContent": "true",
                    "suggestionsViewMode": "PREVIEW_WITHOUT_SUGGESTIONS",
                },
            )
        except ProviderError as exc:
            return _failure(exc, self.http.calls)
        if not isinstance(doc, dict) or doc.get("documentId") != request.document:
            return ReadResult(
                Outcome.UNAVAILABLE, provider_calls=self.http.calls, detail_code="invalid_response"
            )
        title = _clip(str(doc.get("title") or "Untitled document"), 200)
        items: list[Evidence] = []
        truncated = False
        url = f"https://docs.google.com/document/d/{request.document}/edit"

        def walk(tabs: Any) -> None:
            nonlocal truncated
            for tab in tabs if isinstance(tabs, list) else []:
                props = tab.get("tabProperties") or {}
                tab_id, tab_title = str(props.get("tabId", "")), str(props.get("title", ""))
                heading = ""
                content = ((tab.get("documentTab") or {}).get("body") or {}).get("content") or []
                for element in content:
                    if len(items) >= MAX_ITEMS:
                        truncated = True
                        return
                    start = str(element.get("startIndex", ""))
                    if "paragraph" in element:
                        text, style = _paragraph(element["paragraph"])
                        if not text:
                            continue
                        if style.startswith("HEADING") or style == "TITLE":
                            heading = text
                        detail = {
                            "tab_id": tab_id,
                            "tab": tab_title,
                            "heading": heading,
                            "start_index": start,
                        }
                    elif "table" in element:
                        for r, row in enumerate(element["table"].get("tableRows") or []):
                            cells = [
                                " ".join(
                                    _paragraph(p.get("paragraph", {}))[0]
                                    for p in cell.get("content") or []
                                )
                                for cell in row.get("tableCells") or []
                            ]
                            items.append(
                                self._doc_item(
                                    ctx,
                                    request.document,
                                    url,
                                    title,
                                    {
                                        "tab_id": tab_id,
                                        "tab": tab_title,
                                        "heading": heading,
                                        "start_index": start,
                                        "table_row": str(r),
                                    },
                                    " | ".join(cells),
                                    doc,
                                )
                            )
                        continue
                    else:
                        items.append(
                            self._doc_item(
                                ctx,
                                request.document,
                                url,
                                title,
                                {
                                    "tab_id": tab_id,
                                    "tab": tab_title,
                                    "unsupported": "element",
                                    "start_index": start,
                                },
                                "[unsupported content]",
                                doc,
                            )
                        )
                        continue
                    items.append(
                        self._doc_item(ctx, request.document, url, title, detail, text, doc)
                    )
                walk(tab.get("childTabs"))

        walk(doc.get("tabs"))
        if not items:
            return ReadResult(Outcome.EMPTY, provider_calls=self.http.calls)
        completeness = Completeness.PARTIAL if truncated else Completeness.COMPLETE
        return ReadResult(
            Outcome.TRUNCATED if truncated else Outcome.OK,
            tuple(items),
            completeness,
            provider_calls=self.http.calls,
        )

    def _doc_item(
        self,
        ctx: ProviderContext,
        doc_id: str,
        url: str,
        title: str,
        detail: dict[str, str],
        text: str,
        doc: dict[str, Any],
    ) -> Evidence:
        tab = detail.get("tab_id", "")
        revision = doc.get("revisionId")
        evidence = self._evidence(
            ctx,
            locator=Locator(doc_id, detail, f"{url}?tab={tab}" if tab else url),
            classification="internal",
            title=title,
            text=_clip(text),
            revision=str(revision) if revision else None,
        )
        if evidence.revision is None:  # no revisionId: the content hash stands in
            return Evidence(**{**_fields(evidence), "revision": evidence.content_hash()})
        return evidence


def _fields(evidence: Evidence) -> dict[str, Any]:
    return {name: getattr(evidence, name) for name in evidence.__dataclass_fields__}


def _paragraph(paragraph: dict[str, Any]) -> tuple[str, str]:
    text = "".join(
        (e.get("textRun") or {}).get("content", "") for e in paragraph.get("elements") or []
    ).strip()
    style = str((paragraph.get("paragraphStyle") or {}).get("namedStyleType", ""))
    return text, style


# -- Odoo ----------------------------------------------------------------------------------

_ODOO = {
    Operation.ODOO_SALES: (
        "sale.order",
        [
            "name",
            "company_id",
            "date_order",
            "state",
            "currency_id",
            "amount_untaxed",
            "amount_tax",
            "amount_total",
        ],
        "date_order",
    ),
    Operation.ODOO_INVOICES: (
        "account.move",
        [
            "name",
            "company_id",
            "move_type",
            "invoice_date",
            "invoice_date_due",
            "state",
            "currency_id",
            "amount_untaxed",
            "amount_tax",
            "amount_total",
            "amount_residual",
            "payment_state",
        ],
        "invoice_date",
    ),
}


def _money(value: Any) -> Decimal:
    try:
        return Decimal(str(value)).quantize(CENT)
    except (InvalidOperation, ValueError) as exc:
        raise ProviderError("invalid_response") from exc


def _m2o(value: Any) -> tuple[int | None, str | None]:
    if isinstance(value, list) and len(value) == 2:
        return int(value[0]), str(value[1])
    return None, None


class OdooAdapter(_Base):
    """JSON-2 search_read on fixed models, fields and domains (PR 3 verifies the sandbox)."""

    provider = Provider.ODOO
    operations = (Operation.ODOO_SALES, Operation.ODOO_INVOICES)
    # Odoo returns exactly ``limit`` rows unless the result ends: a short page is the end.
    page_size = 40

    def _headers(self, ctx: ProviderContext) -> dict[str, str]:
        return {**self._bearer(ctx), "X-Odoo-Database": str(ctx.config.get("database", ""))}

    def test(self, ctx: ProviderContext, budget: Budget) -> TestResult:
        company = ctx.config.get("company_id")
        if not ctx.credential or not ctx.config.get("database") or not company:
            return TestResult(False, "not_configured")
        try:
            rows = self.http.request(
                "POST",
                "/json/2/res.company/search_read",
                deadline=Deadline.start(budget),
                headers=self._headers(ctx),
                json_body={"domain": [["id", "=", int(company)]], "fields": ["name"], "limit": 1},
            )
        except ProviderError as exc:
            return TestResult(False, exc.code)
        if not isinstance(rows, list) or len(rows) != 1:
            return TestResult(False, "company_not_visible")
        return TestResult(True, "ok", _clip(str(rows[0].get("name", "")), 120))

    def read(self, ctx: ProviderContext, request: OdooReadRequest, budget: Budget) -> ReadResult:
        company = int(ctx.config.get("company_id") or 0)
        if str(company) not in ctx.allowed_refs:
            return ReadResult(Outcome.DENIED, detail_code="company_not_allowed")
        model, fields, date_field = _ODOO[Operation(request.operation)]
        domain: list[list[Any]] = [["company_id", "=", company]]
        if model == "sale.order":
            domain.append(["state", "=", "sale"])
        else:
            domain += [["move_type", "=", "out_invoice"], ["state", "=", "posted"]]
        domain += [
            [date_field, ">=", request.date_from.isoformat()],
            [date_field, "<=", request.date_to.isoformat()],
        ]
        deadline = Deadline.start(budget)
        seen: dict[int, dict[str, Any]] = {}
        offset, pages, more = 0, 0, True
        try:
            while more and pages < budget.max_pages and len(seen) < request.limit:
                ctx.checkpoint()
                want = min(self.page_size, request.limit - len(seen))
                rows = self.http.request(
                    "POST",
                    f"/json/2/{model}/search_read",
                    deadline=deadline,
                    headers=self._headers(ctx),
                    json_body={
                        "domain": domain,
                        "fields": fields,
                        "order": "id asc",
                        "offset": offset,
                        "limit": want,
                        "context": {"allowed_company_ids": [company]},
                    },
                )
                if not isinstance(rows, list):
                    raise ProviderError("invalid_response")
                pages += 1
                for row in rows:
                    seen.setdefault(int(row["id"]), row)  # dedupe across pages
                offset += len(rows)
                more = len(rows) == want and len(rows) > 0
                if more and len(seen) >= request.limit:
                    break  # the limit is reached and more rows may exist: truncated
            items = [self._record(ctx, model, row, company) for row in seen.values()]
        except ProviderError as exc:
            return _failure(exc, self.http.calls)
        except (KeyError, TypeError, ValueError):
            return ReadResult(
                Outcome.UNAVAILABLE, provider_calls=self.http.calls, detail_code="invalid_response"
            )
        kept = [e for e in items if e is not None]
        if not kept:
            return ReadResult(Outcome.EMPTY, provider_calls=self.http.calls)
        truncated = more  # never claim a total from a truncated result
        completeness = (
            Completeness.PARTIAL
            if truncated
            else Completeness.NON_ATOMIC
            if pages > 1
            else Completeness.COMPLETE
        )
        return ReadResult(
            Outcome.TRUNCATED if truncated else Outcome.OK,
            tuple(kept),
            completeness,
            provider_calls=self.http.calls,
        )

    def _record(
        self, ctx: ProviderContext, model: str, row: dict[str, Any], company: int
    ) -> Evidence | None:
        row_company, _ = _m2o(row.get("company_id"))
        _, currency = _m2o(row.get("currency_id"))
        state = row.get("state")
        if row_company != company or not currency:  # defence in depth: fixed domain only
            return None
        if model == "sale.order" and state != "sale":
            return None
        if model == "account.move" and (state != "posted" or row.get("move_type") != "out_invoice"):
            return None
        facts: dict[str, str | int | bool | None] = {
            "record": str(row.get("name", "")),
            "state": str(state),
            "currency": currency,
            "amount_untaxed": str(_money(row.get("amount_untaxed"))),
            "amount_tax": str(_money(row.get("amount_tax"))),
            "amount_total": str(_money(row.get("amount_total"))),
        }
        effective = None
        if model == "sale.order":
            effective = date.fromisoformat(str(row.get("date_order", ""))[:10])
            facts["date_order"] = effective.isoformat()
            title = f"Sales order {facts['record']}"
        else:
            effective = date.fromisoformat(str(row.get("invoice_date", ""))[:10])
            facts.update(
                {
                    "invoice_date": effective.isoformat(),
                    "due_date": str(row.get("invoice_date_due") or "") or None,
                    "amount_residual": str(_money(row.get("amount_residual"))),
                    "payment_state": str(row.get("payment_state", "")),
                    "residual_observed_at": ctx.now.astimezone(UTC).isoformat(),
                }
            )
            title = f"Customer invoice {facts['record']}"
        return self._evidence(
            ctx,
            locator=Locator(f"{model}:{int(row['id'])}", {"company_id": str(company)}),
            classification="confidential",
            title=title,
            facts=facts,
            money=(Money(_money(row.get("amount_total")), currency),),
            effective_from=effective,
            effective_to=effective,
        )


# -- Jira Cloud ----------------------------------------------------------------------------


def build_jql(request: JiraSearchRequest, allowed_projects: frozenset[str]) -> str:
    """JQL from validated values only. No user-supplied JQL ever reaches Jira."""

    projects = [p for p in request.projects if p in allowed_projects]
    if not projects:
        raise ValueError("no allowed project")
    clauses = ["project in (" + ", ".join(f'"{p}"' for p in sorted(projects)) + ")"]
    keys = [k for k in request.issue_keys if k.split("-")[0] in projects]
    if request.issue_keys and not keys:
        raise ValueError("issue keys outside the allowed projects")
    if keys:
        clauses.append("key in (" + ", ".join(f'"{k}"' for k in sorted(keys)) + ")")
    statuses = set(request.statuses)
    if statuses == {"open"}:
        clauses.append('statusCategory != "Done"')
    elif statuses == {"done"}:
        clauses.append('statusCategory = "Done"')
    if request.due_before is not None:
        clauses.append(f'duedate < "{request.due_before.isoformat()}"')
    return " AND ".join(clauses) + " ORDER BY key ASC"


class JiraAdapter(_Base):
    """/rest/api/3/search/jql with nextPageToken (PR 4: personal 3LO grant)."""

    provider = Provider.JIRA
    operations = (Operation.JIRA_SEARCH,)
    FIELDS = "summary,status,duedate,updated,issuelinks"

    def test(self, ctx: ProviderContext, budget: Budget) -> TestResult:
        try:
            me = self.http.request(
                "GET", "/me", deadline=Deadline.start(budget), headers=self._bearer(ctx)
            )
        except ProviderError as exc:
            return TestResult(False, exc.code)
        ok = isinstance(me, dict) and bool(me.get("account_id"))
        return TestResult(ok, "ok" if ok else "invalid_response", ctx.external_account)

    def read(self, ctx: ProviderContext, request: JiraSearchRequest, budget: Budget) -> ReadResult:
        cloud = str(ctx.config.get("cloud_id", ""))
        site = str(ctx.config.get("site_url", ""))
        if not cloud or not site.startswith("https://"):
            return ReadResult(Outcome.UNAVAILABLE, detail_code="site_not_selected")
        try:
            jql = build_jql(request, ctx.allowed_refs)
        except ValueError:
            return ReadResult(Outcome.DENIED, detail_code="project_not_allowed")
        deadline = Deadline.start(budget)
        issues: dict[str, dict[str, Any]] = {}
        token: str | None = None
        pages, more = 0, True
        try:
            while more and pages < budget.max_pages and len(issues) < request.limit:
                ctx.checkpoint()
                params: dict[str, Any] = {
                    "jql": jql,
                    "fields": self.FIELDS,
                    "maxResults": request.limit - len(issues),
                }
                if token:
                    params["nextPageToken"] = token
                page = self.http.request(
                    "GET",
                    f"/ex/jira/{cloud}/rest/api/3/search/jql",
                    deadline=deadline,
                    headers=self._bearer(ctx),
                    params=params,
                )
                pages += 1
                for issue in page.get("issues") or []:
                    issues.setdefault(str(issue["key"]), issue)
                token = page.get("nextPageToken")
                more = not page.get("isLast", True) and bool(token)
        except ProviderError as exc:
            return _failure(exc, self.http.calls)
        except (AttributeError, KeyError, TypeError):
            return ReadResult(
                Outcome.UNAVAILABLE, provider_calls=self.http.calls, detail_code="invalid_response"
            )
        visible = set(issues)
        items = [self._issue(ctx, site, issue, visible) for issue in issues.values()]
        if not items:
            return ReadResult(Outcome.EMPTY, provider_calls=self.http.calls)
        truncated = more
        return ReadResult(
            Outcome.TRUNCATED if truncated else Outcome.OK,
            tuple(items),
            Completeness.PARTIAL
            if truncated
            else Completeness.NON_ATOMIC
            if pages > 1
            else Completeness.COMPLETE,
            provider_calls=self.http.calls,
        )

    def _issue(
        self, ctx: ProviderContext, site: str, issue: dict[str, Any], visible: set[str]
    ) -> Evidence:
        fields = issue.get("fields") or {}
        status = fields.get("status") or {}
        key = str(issue["key"])
        # Explicit "is blocked by" links only, and only to issues this caller can see in
        # this same read: an inaccessible issue leaks neither key, title nor count.
        blockers = sorted(
            str((link.get("inwardIssue") or {}).get("key"))
            for link in fields.get("issuelinks") or []
            if (link.get("type") or {}).get("inward") == "is blocked by"
            and (link.get("inwardIssue") or {}).get("key") in visible
        )
        due = fields.get("duedate")
        return self._evidence(
            ctx,
            locator=Locator(
                key, {"cloud_id": str(ctx.config.get("cloud_id"))}, f"{site}/browse/{key}"
            ),
            classification="internal",
            title=key,
            text=_clip(str(fields.get("summary", "")), 300),
            facts={
                "status": str(status.get("name", "")),
                "status_category": str((status.get("statusCategory") or {}).get("key", "")),
                "due_date": str(due) if due else None,
                "updated": str(fields.get("updated", "")),
                "blocked_by": ",".join(blockers) or None,
            },
            effective_to=date.fromisoformat(due) if due else None,
        )


# -- Slack ---------------------------------------------------------------------------------


class SlackAdapter(_Base):
    """conversations.history on the allowlisted channel (PR 5 adds membership checks)."""

    provider = Provider.SLACK
    operations = (Operation.SLACK_HISTORY,)

    def _call(
        self,
        ctx: ProviderContext,
        method: str,
        deadline: Deadline,
        params: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        body = self.http.request(
            "GET", f"/api/{method}", deadline=deadline, headers=self._bearer(ctx), params=params
        )
        if not isinstance(body, dict):
            raise ProviderError("invalid_response")
        if not body.get("ok"):
            error = str(body.get("error", ""))
            code = {
                "ratelimited": "rate_limited",
                "invalid_auth": "unauthorized",
                "not_authed": "unauthorized",
                "token_revoked": "unauthorized",
                "account_inactive": "unauthorized",
                "not_in_channel": "forbidden",
                "channel_not_found": "not_found",
            }.get(error, "provider_error")
            raise ProviderError(code)
        return body

    def test(self, ctx: ProviderContext, budget: Budget) -> TestResult:
        try:
            body = self._call(ctx, "auth.test", Deadline.start(budget))
        except ProviderError as exc:
            return TestResult(False, exc.code)
        expected = ctx.config.get("workspace_id")
        if expected and body.get("team_id") != expected:
            return TestResult(False, "wrong_workspace")
        return TestResult(True, "ok", _clip(str(body.get("team", "")), 120))

    def read(
        self, ctx: ProviderContext, request: SlackHistoryRequest, budget: Budget
    ) -> ReadResult:
        if len(ctx.allowed_refs) != 1:  # v1: exactly one designated channel
            return ReadResult(Outcome.DENIED, detail_code="channel_not_allowed")
        channel = next(iter(ctx.allowed_refs))
        oldest = (ctx.now - timedelta(days=request.days)).timestamp()
        deadline = Deadline.start(budget)
        messages: list[dict[str, Any]] = []
        cursor, pages, more = "", 0, True
        try:
            while more and pages < budget.max_pages and len(messages) < request.limit:
                ctx.checkpoint()
                params = {
                    "channel": channel,
                    "oldest": f"{oldest:.6f}",
                    "limit": request.limit - len(messages),
                    "inclusive": "true",
                }
                if cursor:
                    params["cursor"] = cursor
                body = self._call(ctx, "conversations.history", deadline, params)
                pages += 1
                messages += [m for m in body.get("messages") or [] if isinstance(m, dict)]
                cursor = str((body.get("response_metadata") or {}).get("next_cursor") or "")
                more = bool(body.get("has_more")) and bool(cursor)
        except ProviderError as exc:
            return _failure(exc, self.http.calls)
        items = []
        for m in messages:
            ts = str(m.get("ts", ""))
            # v1: people's top-level messages only (no bots, joins, files or thread replies).
            if m.get("subtype") or m.get("bot_id") or not m.get("user") or not ts:
                continue
            if m.get("thread_ts") and m.get("thread_ts") != ts:
                continue
            posted = datetime.fromtimestamp(float(ts), UTC)
            items.append(
                self._evidence(
                    ctx,
                    locator=Locator(f"{channel}:{ts}", {"channel": channel, "ts": ts}),
                    classification="internal",
                    title=f"Slack message {posted:%Y-%m-%d %H:%M} UTC",
                    text=_clip(str(m.get("text", "")), 500),
                    facts={"edited": bool(m.get("edited")), "author_mapped": False},
                    effective_from=posted.date(),
                )
            )
        if not items:
            return ReadResult(Outcome.EMPTY, provider_calls=self.http.calls)
        truncated = more
        return ReadResult(
            Outcome.TRUNCATED if truncated else Outcome.OK,
            tuple(items[: request.limit]),
            Completeness.PARTIAL if truncated else Completeness.COMPLETE,
            provider_calls=self.http.calls,
        )


# -- Public web search ---------------------------------------------------------------------


def safe_result_url(raw: str) -> str | None:
    """HTTPS links to public hosts only. Never fetched by the server."""

    try:
        parts = urlsplit(raw)
    except ValueError:
        return None
    host = (parts.hostname or "").lower()
    if parts.scheme != "https" or not host or parts.username or parts.password:
        return None
    if host == "localhost" or host.endswith((".localhost", ".local", ".internal")):
        return None
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return raw if "." in host else None
    return None if not address.is_global else raw


class WebSearchAdapter(_Base):
    """Brave web search: one approved query, at most five results, snippets as leads."""

    provider = Provider.WEB_SEARCH
    operations = (Operation.WEB_SEARCH,)

    def reauthorize(self, ctx: ProviderContext) -> str:
        return "not_applicable"

    def test(self, ctx: ProviderContext, budget: Budget) -> TestResult:
        # A test query would spend quota; only the key's presence is checked.
        ok = bool(ctx.credential)
        return TestResult(ok, "ok" if ok else "not_configured", "Brave Search API")

    def read(self, ctx: ProviderContext, request: WebSearchRequest, budget: Budget) -> ReadResult:
        if not ctx.credential:
            return ReadResult(Outcome.UNAVAILABLE, detail_code="not_configured")
        try:
            ctx.checkpoint()
            body = self.http.request(
                "GET",
                "/res/v1/web/search",
                deadline=Deadline.start(budget),
                headers={"X-Subscription-Token": ctx.credential},
                params={"q": request.query, "count": request.count, "safesearch": "strict"},
                retry=False,  # every call spends quota
            )
        except ProviderError as exc:
            return _failure(exc, self.http.calls)
        seen: set[str] = set()
        items = []
        for result in ((body or {}).get("web") or {}).get("results") or []:
            url = safe_result_url(str(result.get("url", "")))
            if url is None or url in seen:
                continue
            seen.add(url)
            published = str(result.get("page_age") or "")[:10] or None
            items.append(
                self._evidence(
                    ctx,
                    locator=Locator(url, {"domain": urlsplit(url).hostname or ""}, url),
                    classification="public",
                    title=_clip(str(result.get("title", "")), 200),
                    text=_clip(str(result.get("description", "")), 300),
                    facts={
                        "page_read": False,
                        "published": published,
                        "domain": urlsplit(url).hostname,
                    },
                )
            )
            if len(items) >= request.count:
                break
        if not items:
            return ReadResult(Outcome.EMPTY, provider_calls=self.http.calls)
        return ReadResult(Outcome.OK, tuple(items), provider_calls=self.http.calls)


# -- factory -------------------------------------------------------------------------------


def build_adapters(
    settings: Settings, transport: httpx.BaseTransport | None = None
) -> dict[Provider, Any]:
    """One adapter per provider with its fixed origin. ``transport`` is the fakes' (or a
    test's); ``None`` means the real network."""

    allow_local = settings.environment.value != "production"
    size = settings.integration_max_response_bytes

    def http(origin: str) -> ProviderHttp:
        return ProviderHttp(
            origin, transport=transport, allow_local_http=allow_local, max_bytes=size
        )

    odoo_origin = fakes.FAKE_ODOO_ORIGIN if settings.integrations_fake else settings.odoo_base_url
    return {
        Provider.GOOGLE_DOCS: lambda: GoogleDocsAdapter(http(fakes.DOCS_ORIGIN)),
        Provider.ODOO: (lambda: OdooAdapter(http(odoo_origin))) if odoo_origin else None,
        Provider.JIRA: lambda: JiraAdapter(http(fakes.JIRA_ORIGIN)),
        Provider.SLACK: lambda: SlackAdapter(http(fakes.SLACK_ORIGIN)),
        Provider.WEB_SEARCH: lambda: WebSearchAdapter(http(fakes.BRAVE_ORIGIN)),
    }
