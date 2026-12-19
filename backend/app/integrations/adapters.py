"""Provider adapters (ADR 1001). One bounded read per operation, typed parsing only.

Adapters never see a request's tenant or user; they get a ``ProviderContext`` the
service built after every policy check, with the allowlisted object references already
narrowed. All provider text is untrusted evidence: it is returned as display text and
never interpreted. Fields outside each adapter's fixed list are never requested.

PR 0 ships these against the offline fakes. Live checks per provider (consent, identity
mapping, membership rechecks) land in PRs 2-6; each adapter marks what is still pending.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from email.utils import parsedate_to_datetime
from typing import Any
from urllib.parse import quote, urlsplit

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
        # Compute once, before clipping. A budget change on another tab must
        # invalidate the revision even when the quoted paragraph hasn't changed.
        revision = (
            str(doc.get("revisionId") or "")
            or hashlib.sha256(
                json.dumps(doc, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
            ).hexdigest()
        )
        items: list[Evidence] = []
        url = f"https://docs.google.com/document/d/{request.document}/edit"
        truncated = False
        # Iterative depth-first traversal avoids relying on Python's recursion limit.
        pending = list(reversed(doc.get("tabs") or []))
        while pending:
            tab = pending.pop()
            props = tab.get("tabProperties") or {}
            tab_id = str(props.get("tabId") or "")
            tab_url = f"{url}?tab={quote(tab_id, safe='')}" if tab_id else url
            tab_title = _clip(str(props.get("title") or ""), 100)
            heading = ""
            content = ((tab.get("documentTab") or {}).get("body") or {}).get("content") or []
            for element in content:
                for excerpt, style, metadata in _doc_excerpts(element):
                    if len(items) >= MAX_ITEMS:
                        return ReadResult(
                            Outcome.TRUNCATED,
                            tuple(items),
                            Completeness.PARTIAL,
                            provider_calls=self.http.calls,
                        )
                    if style.startswith("HEADING") or style == "TITLE":
                        heading = _clip(excerpt, 160)
                    detail = {
                        "tab_id": tab_id,
                        "tab": tab_title,
                        "heading": heading,
                        "start_index": str(element.get("startIndex", "")),
                        "end_index": str(element.get("endIndex", "")),
                        **metadata,
                    }
                    clipped = len(" ".join(excerpt.split())) > MAX_TEXT
                    truncated |= clipped
                    items.append(
                        self._evidence(
                            ctx,
                            locator=Locator(request.document, detail, tab_url),
                            classification="internal",
                            title=title,
                            text=_clip(excerpt),
                            revision=revision,
                            completeness=Completeness.PARTIAL if clipped else Completeness.COMPLETE,
                        )
                    )
            pending.extend(reversed(tab.get("childTabs") or []))
        if not items:
            return ReadResult(Outcome.EMPTY, provider_calls=self.http.calls)
        return ReadResult(
            Outcome.TRUNCATED if truncated else Outcome.OK,
            tuple(items),
            Completeness.PARTIAL if truncated else Completeness.COMPLETE,
            provider_calls=self.http.calls,
        )


def _doc_excerpts(element: dict[str, Any]) -> Iterator[tuple[str, str, dict[str, str]]]:
    """Yield one paragraph or table row at a time, preserving source order."""
    if "sectionBreak" in element:
        return  # Layout marker, not an unreadable piece of document content.
    if "paragraph" in element:
        text, style = _paragraph(element["paragraph"])
        if text:
            yield text, style, {}
        if any("textRun" not in run for run in element["paragraph"].get("elements") or []):
            yield "[unsupported content]", "", {"unsupported": "inline"}
    elif "table" in element:
        for index, row in enumerate(element["table"].get("tableRows") or []):
            cells = []
            metadata = {"table_row": str(index)}
            for cell in row.get("tableCells") or []:
                parts = []
                for part in cell.get("content") or []:
                    if "paragraph" in part:
                        parts.append(_paragraph(part["paragraph"])[0])
                    else:
                        parts.append("[unsupported content]")
                        metadata["unsupported"] = "cell"
                cells.append(" ".join(parts))
            yield " | ".join(cells), "", metadata
    else:
        yield "[unsupported content]", "", {"unsupported": "element"}


def _paragraph(paragraph: dict[str, Any]) -> tuple[str, str]:
    text = "".join(
        (e.get("textRun") or {}).get("content", "") for e in paragraph.get("elements") or []
    ).strip()
    style = str((paragraph.get("paragraphStyle") or {}).get("namedStyleType", ""))
    return text, style


# -- Odoo ----------------------------------------------------------------------------------

# Fixed models, fields and domains (checked against the Odoo 19 sandbox with fields_get on
# 17 Dec 2026). No partner, contact or line data is requested.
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
            "invoice_origin",
        ],
        "invoice_date",
    ),
}
# Customer documents only: invoices and their refunds, never vendor bills or entries.
ODOO_MOVE_KINDS = {"out_invoice": "invoice", "out_refund": "refund"}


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
    """Odoo 19 JSON-2 ``search_read`` on fixed models, fields and domains.

    The integration user is read-only in Odoo; the application still enforces its own
    tenant, company, operation and field restrictions. Nothing a request names becomes a
    model, method, domain or context: the request only carries a date range and a limit.
    """

    provider = Provider.ODOO
    operations = (Operation.ODOO_SALES, Operation.ODOO_INVOICES)
    # Odoo returns exactly ``limit`` rows unless the result ends: a short page is the end.
    page_size = 40

    def _headers(self, ctx: ProviderContext) -> dict[str, str]:
        return {**self._bearer(ctx), "X-Odoo-Database": str(ctx.config.get("database", ""))}

    def test(self, ctx: ProviderContext, budget: Budget) -> TestResult:
        """Check the key, the database, both models' fields and the company, without
        reading business values. The reporting user cannot read ``res.company`` (by design),
        so the company is confirmed through a record it owns."""

        company = ctx.config.get("company_id")
        if not ctx.credential or not ctx.config.get("database") or not company:
            return TestResult(False, "not_configured")
        deadline = Deadline.start(budget)
        try:
            for model, fields, _ in _ODOO.values():
                found = self.http.request(
                    "POST",
                    f"/json/2/{model}/fields_get",
                    deadline=deadline,
                    headers=self._headers(ctx),
                    json_body={"allfields": fields, "attributes": ["type"]},
                )
                if not isinstance(found, dict) or set(fields) - set(found):
                    return TestResult(False, "schema_mismatch")
            label = None
            for model, _, _ in _ODOO.values():
                rows = self.http.request(
                    "POST",
                    f"/json/2/{model}/search_read",
                    deadline=deadline,
                    headers=self._headers(ctx),
                    json_body={
                        "domain": [["company_id", "=", int(company)]],
                        "fields": ["company_id"],
                        "limit": 1,
                    },
                )
                if not isinstance(rows, list):
                    return TestResult(False, "invalid_response")
                if rows:
                    found_id, label = _m2o(rows[0].get("company_id"))
                    if found_id != int(company):
                        return TestResult(False, "company_not_visible")
                    break
        except ProviderError as exc:
            return TestResult(False, exc.code)
        database = _clip(str(ctx.config.get("database")), 60)
        shown = f"{_clip(label, 80)} · {database}" if label else f"company {company} · {database}"
        return TestResult(True, "ok", shown)

    def read(self, ctx: ProviderContext, request: OdooReadRequest, budget: Budget) -> ReadResult:
        company = int(ctx.config.get("company_id") or 0)
        if str(company) not in ctx.allowed_refs:
            return ReadResult(Outcome.DENIED, detail_code="company_not_allowed")
        model, fields, date_field = _ODOO[Operation(request.operation)]
        domain: list[list[Any]] = [["company_id", "=", company]]
        if model == "sale.order":
            # date_order is a datetime: the whole last day is included.
            domain += [
                ["state", "=", "sale"],
                [date_field, ">=", f"{request.date_from.isoformat()} 00:00:00"],
                [date_field, "<", f"{(request.date_to + timedelta(days=1)).isoformat()} 00:00:00"],
            ]
        else:
            domain += [
                ["move_type", "in", sorted(ODOO_MOVE_KINDS)],
                ["state", "=", "posted"],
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
            if not more and seen:
                # A short page can also be a server-side page cap: only a matching count
                # proves the read complete (Codex review: never total a partial read).
                ctx.checkpoint()
                count = self.http.request(
                    "POST",
                    f"/json/2/{model}/search_count",
                    deadline=deadline,
                    headers=self._headers(ctx),
                    json_body={"domain": domain, "context": {"allowed_company_ids": [company]}},
                )
                if not isinstance(count, int) or isinstance(count, bool):
                    raise ProviderError("invalid_response")
                more = count > len(seen)
            items = [self._record(ctx, model, row, company) for row in seen.values()]
        except ProviderError as exc:
            return _failure(exc, self.http.calls)
        except (KeyError, TypeError, ValueError, InvalidOperation):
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
        if row_company != company or not currency or not re.fullmatch(r"[A-Z]{3}", currency):
            return None  # defence in depth: the domain is fixed
        if model == "sale.order" and state != "sale":
            return None
        kind = ODOO_MOVE_KINDS.get(str(row.get("move_type"))) if model == "account.move" else None
        if model == "account.move" and (state != "posted" or kind is None):
            return None
        untaxed, tax, total = (
            _money(row.get("amount_untaxed")),
            _money(row.get("amount_tax")),
            _money(row.get("amount_total")),
        )
        if untaxed + tax != total:
            raise ValueError("amounts do not add up")
        facts: dict[str, str | int | bool | None] = {
            "record": _clip(str(row.get("name", "")), 64),
            "state": str(state),
            "currency": currency,
            "amount_untaxed": str(untaxed),
            "amount_tax": str(tax),
            "amount_total": str(total),
            "company_id": str(company),
        }
        if model == "sale.order":
            effective = date.fromisoformat(str(row.get("date_order", ""))[:10])
            facts.update({"document": "sales_order", "date_order": effective.isoformat()})
            title = f"Sales order {facts['record']}"
        else:
            effective = date.fromisoformat(str(row.get("invoice_date", ""))[:10])
            residual = _money(row.get("amount_residual"))
            if residual < 0 or residual > total:
                raise ValueError("residual outside the document total")
            due = str(row.get("invoice_date_due") or "")[:10] or None
            facts.update(
                {
                    "document": "customer_" + str(kind),
                    "invoice_date": effective.isoformat(),
                    "due_date": due,
                    "amount_residual": str(residual),
                    # What was applied (paid or reconciled), as Odoo reports it now.
                    "amount_settled": str(total - residual),
                    "payment_state": _clip(str(row.get("payment_state", "")), 20),
                    "origin": _clip(str(row.get("invoice_origin") or ""), 64) or None,
                    "residual_observed_at": ctx.now.astimezone(UTC).isoformat(),
                }
            )
            label = "Customer refund" if kind == "refund" else "Customer invoice"
            title = f"{label} {facts['record']}"
        return self._evidence(
            ctx,
            locator=Locator(f"{model}:{int(row['id'])}", {"company_id": str(company)}),
            classification="confidential",
            title=title,
            facts=facts,
            money=(Money(total, currency),),
            effective_from=effective,
            effective_to=effective,
        )


def odoo_summary(evidence: list[dict[str, Any]] | tuple[Evidence, ...], complete: bool) -> Any:
    """Per-document-kind, per-currency sums of a COMPLETE Odoo read, or ``None``.

    Currencies are never added together; refunds are kept apart from invoices; the open
    (outstanding) amount is Odoo's residual, which is a receivable, not revenue and not cash.
    A truncated or partial read has no totals at all.
    """

    if not complete:
        return None
    groups: dict[tuple[str, str], dict[str, Any]] = {}
    for item in evidence:
        facts = item["facts"] if isinstance(item, dict) else item.facts
        key = (str(facts["document"]), str(facts["currency"]))
        g = groups.setdefault(
            key,
            {
                "document": key[0],
                "currency": key[1],
                "count": 0,
                "amount_untaxed": Decimal(0),
                "amount_tax": Decimal(0),
                "amount_total": Decimal(0),
                "amount_residual": Decimal(0),
            },
        )
        g["count"] += 1
        for name in ("amount_untaxed", "amount_tax", "amount_total", "amount_residual"):
            if facts.get(name) is not None:
                g[name] += Decimal(str(facts[name]))
    out = []
    for key in sorted(groups):
        g = groups[key]
        row = {k: (f"{v:.2f}" if isinstance(v, Decimal) else v) for k, v in g.items()}
        if g["document"] == "sales_order":
            row.pop("amount_residual")
        out.append(row)
    return out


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

    def disconnect(self, ctx: ProviderContext) -> str:
        # Atlassian has no token revocation call for 3LO apps: the employee removes the
        # app's access from their Atlassian account (shown as "pending").
        return "local_only" if ctx.fake else "remote_pending"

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
    """One allowlisted public channel, read for one mapped employee (consultant PR 5).

    Before every read (and before a citation opens) the bot and the employee are checked
    at Slack, fail closed:

    * ``auth.test``: the bot token belongs to the configured workspace.
    * ``users.info``: the mapped member exists in that workspace and is an active full
      member (not deleted, not a guest, not external, not a bot).
    * ``conversations.info``: the channel is a public, unarchived channel of this workspace,
      not shared with another organization, not a DM or group DM.
    * ``conversations.members``: both the bot and the employee are members now.

    Then ``conversations.history`` for at most 14 days and 50 messages, cursor-paginated.
    Only people's top-level messages are kept: no bots, joins, files, thread replies or
    deleted messages. Edited messages are marked. Permalinks are built from the verified
    workspace URL. Slack text is untrusted conversation, never approval or status.
    """

    provider = Provider.SLACK
    operations = (Operation.SLACK_HISTORY,)
    MEMBER_PAGES = 5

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
                "user_not_found": "not_found",
                "missing_scope": "forbidden",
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

    def verify(self, ctx: ProviderContext, deadline: Deadline) -> tuple[str, str]:
        """Raise ``Refused`` (with a safe code) unless the bot and the employee may read
        the one allowlisted channel now. Returns (channel, workspace URL)."""

        if len(ctx.allowed_refs) != 1:
            raise Refused("channel_not_allowed")
        channel = next(iter(ctx.allowed_refs))
        workspace = str(ctx.config.get("workspace_id") or "")
        member = str(ctx.config.get("member_id") or "")
        if not workspace or not member:
            raise Refused("identity_not_mapped")
        auth = self._call(ctx, "auth.test", deadline)
        bot = str(auth.get("user_id") or "")
        url = str(auth.get("url") or "")
        if auth.get("team_id") != workspace or not bot:
            raise Refused("wrong_workspace")
        if not re.fullmatch(r"https://[a-z0-9][a-z0-9-]{0,62}\.slack\.com/", url):
            raise Refused("invalid_response")
        try:
            user = self._call(ctx, "users.info", deadline, {"user": member}).get("user") or {}
        except ProviderError as exc:
            if exc.code == "not_found":
                raise Refused("member_not_eligible") from exc
            raise
        if (
            user.get("id") != member
            or user.get("deleted")
            or user.get("is_bot")
            or user.get("is_restricted")
            or user.get("is_ultra_restricted")
            or user.get("is_stranger")
            or user.get("team_id") != workspace
        ):
            raise Refused("member_not_eligible")
        try:
            info = self._call(ctx, "conversations.info", deadline, {"channel": channel})
        except ProviderError as exc:
            if exc.code == "not_found":
                raise Refused("channel_not_eligible") from exc
            raise
        ch = info.get("channel") or {}
        team = ch.get("context_team_id") or ch.get("shared_team_ids", [workspace])[0]
        if (
            ch.get("id") != channel
            or not ch.get("is_channel")
            or ch.get("is_private")
            or ch.get("is_archived")
            or ch.get("is_im")
            or ch.get("is_mpim")
            or ch.get("is_group")
            or ch.get("is_shared")
            or ch.get("is_ext_shared")
            or ch.get("is_org_shared")
            or ch.get("is_pending_ext_shared")
            or team != workspace
        ):
            raise Refused("channel_not_eligible")
        found: set[str] = set()
        cursor = ""
        for _ in range(self.MEMBER_PAGES):
            params = {"channel": channel, "limit": 200}
            if cursor:
                params["cursor"] = cursor
            page = self._call(ctx, "conversations.members", deadline, params)
            found |= {str(m) for m in page.get("members") or []} & {bot, member}
            cursor = str((page.get("response_metadata") or {}).get("next_cursor") or "")
            if found == {bot, member} or not cursor:
                break
        if bot not in found:
            raise Refused("bot_not_in_channel")
        if member not in found:
            raise Refused("not_a_member")
        return channel, url

    def read(
        self, ctx: ProviderContext, request: SlackHistoryRequest, budget: Budget
    ) -> ReadResult:
        deadline = Deadline.start(budget)
        try:
            channel, url = self.verify(ctx, deadline)
        except Refused as exc:
            return ReadResult(Outcome.DENIED, provider_calls=self.http.calls, detail_code=exc.code)
        except ProviderError as exc:
            return _failure(exc, self.http.calls)
        oldest = (ctx.now - timedelta(days=request.days)).timestamp()
        messages: dict[str, dict[str, Any]] = {}
        cursor, pages, more = "", 0, True
        try:
            while more and pages < budget.max_pages and len(messages) < request.limit:
                ctx.checkpoint()
                params: dict[str, Any] = {
                    "channel": channel,
                    "oldest": f"{oldest:.6f}",
                    "limit": request.limit - len(messages),
                    "inclusive": "true",
                }
                if cursor:
                    params["cursor"] = cursor
                body = self._call(ctx, "conversations.history", deadline, params)
                pages += 1
                for m in body.get("messages") or []:
                    if isinstance(m, dict) and m.get("ts"):
                        messages.setdefault(str(m["ts"]), m)  # dedupe across pages
                cursor = str((body.get("response_metadata") or {}).get("next_cursor") or "")
                more = bool(body.get("has_more")) and bool(cursor)
        except ProviderError as exc:
            return _failure(exc, self.http.calls)
        items = []
        dropped = 0
        for ts, m in messages.items():
            # People's top-level messages only: no bots, joins, files, thread replies or
            # deleted messages (tombstones).
            if (
                m.get("subtype")
                or m.get("bot_id")
                or not m.get("user")
                or m.get("files")
                or (m.get("thread_ts") and m.get("thread_ts") != ts)
                or not str(m.get("text") or "").strip()
            ):
                dropped += 1
                continue
            try:
                posted = datetime.fromtimestamp(float(ts), UTC)
            except (ValueError, OverflowError):
                dropped += 1
                continue
            if posted.timestamp() < oldest:
                continue
            author = str(m.get("user"))
            items.append(
                self._evidence(
                    ctx,
                    locator=Locator(
                        f"{channel}:{ts}",
                        {"channel": channel, "ts": ts},
                        f"{url}archives/{channel}/p{ts.replace('.', '')}",
                    ),
                    classification="internal",
                    title=f"Slack message {posted:%Y-%m-%d %H:%M} UTC",
                    text=_clip(str(m.get("text", "")), 500),
                    facts={
                        "edited": bool(m.get("edited")),
                        "author": author,
                        "author_is_reader": author == ctx.config.get("member_id"),
                        "posted_at": posted.isoformat(),
                    },
                    effective_from=posted.date(),
                )
            )
        items.sort(key=lambda e: e.locator.detail["ts"], reverse=True)
        if not items:
            return ReadResult(Outcome.EMPTY, provider_calls=self.http.calls)
        truncated = more
        return ReadResult(
            Outcome.TRUNCATED if truncated else Outcome.OK,
            tuple(items[: request.limit]),
            Completeness.PARTIAL if truncated else Completeness.COMPLETE,
            provider_calls=self.http.calls,
        )


class Refused(Exception):
    """A Slack eligibility check failed (fail closed). ``code`` is safe to show."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


# -- Public web search ---------------------------------------------------------------------


def safe_result_url(raw: str) -> str | None:
    """HTTPS links to public hosts only. Never fetched by the server."""

    if "\\" in raw or any(ch.isspace() or ord(ch) < 32 for ch in raw):
        return None
    try:
        parts = urlsplit(raw)
        if parts.scheme != "https" or "@" in parts.netloc or parts.port not in (None, 443):
            return None
        host = (parts.hostname or "").encode("idna").decode("ascii").lower().removesuffix(".")
    except ValueError:
        return None
    # Only DNS names. Browsers also parse shortened, octal and hexadecimal
    # numeric hosts as IP literals, even if an ordinary IPv4 parser rejects them.
    labels = host.split(".")
    if (
        len(labels) < 2
        or len(host) > 253
        or any(not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label) for label in labels)
    ):
        return None
    if re.fullmatch(r"(?:[0-9]+|0x[0-9a-f]*)", labels[-1]):
        return None
    if labels[-1] in {
        "localhost",
        "local",
        "internal",
        "lan",
        "home",
        "corp",
        "intranet",
        "invalid",
    }:
        return None
    return raw


class WebSearchAdapter(_Base):
    """Public web search through Tavily (consultant PR 6; replaces the PR 0 Brave adapter).

    One approved query per call, at most five results, ``search_depth: basic`` (1 API
    credit). The request body carries the query and fixed options only: no answer
    generation, no raw page content, no images, no domains, nothing from the
    conversation. The key travels only to ``https://api.tavily.com`` in the
    ``Authorization`` header (no redirects). Result links are HTTPS public hosts only;
    snippets are public leads, never verified evidence, and pages are never fetched.
    """

    provider = Provider.WEB_SEARCH
    operations = (Operation.WEB_SEARCH,)
    PROVIDER_NAME = "Tavily"
    CREDITS_PER_QUERY = 1
    KEY = re.compile(r"^tvly-[A-Za-z0-9_-]{8,200}$")

    def reauthorize(self, ctx: ProviderContext) -> str:
        return "not_applicable"

    def _key_ok(self, ctx: ProviderContext) -> bool:
        # Only a Tavily-shaped key is ever sent (the offline fake uses its own marker).
        return bool(ctx.credential) and (ctx.fake or bool(self.KEY.fullmatch(str(ctx.credential))))

    def test(self, ctx: ProviderContext, budget: Budget) -> TestResult:
        # A test query would spend quota; only the key's presence and shape are checked.
        if not ctx.credential:
            return TestResult(False, "not_configured")
        if not self._key_ok(ctx):
            return TestResult(False, "invalid_key_format")
        return TestResult(True, "ok", "Tavily Search API")

    def read(self, ctx: ProviderContext, request: WebSearchRequest, budget: Budget) -> ReadResult:
        if not ctx.credential:
            return ReadResult(Outcome.UNAVAILABLE, detail_code="not_configured")
        if not self._key_ok(ctx):
            return ReadResult(Outcome.UNAVAILABLE, detail_code="invalid_key_format")
        try:
            ctx.checkpoint()
            body = self.http.request(
                "POST",
                "/search",
                deadline=Deadline.start(budget),
                headers={"Authorization": f"Bearer {ctx.credential}"},
                json_body={
                    "query": request.query,
                    "max_results": request.count,
                    "search_depth": "basic",
                    "topic": "general",
                    "include_answer": False,
                    "include_raw_content": False,
                    "include_images": False,
                },
                retry=False,  # every call spends quota
            )
        except ProviderError as exc:
            return _failure(exc, self.http.calls)
        if not isinstance(body, dict) or not isinstance(body.get("results"), list):
            return ReadResult(
                Outcome.UNAVAILABLE, provider_calls=self.http.calls, detail_code="invalid_response"
            )
        seen: set[str] = set()
        items = []
        for result in body["results"]:
            if not isinstance(result, dict):
                continue
            url = safe_result_url(str(result.get("url", "")))
            if url is None:
                continue
            key = _dedupe_key(url)
            if key in seen:
                continue
            seen.add(key)
            published = _published(result.get("published_date"))
            host = urlsplit(url).hostname or ""
            items.append(
                self._evidence(
                    ctx,
                    locator=Locator(url, {"domain": host}, url),
                    classification="public",
                    title=_clip(str(result.get("title") or host), 200),
                    text=_clip(str(result.get("content") or ""), 300),
                    facts={
                        "page_read": False,
                        "published": published,
                        "published_known": published is not None,
                        "domain": host,
                        "provider": self.PROVIDER_NAME,
                    },
                )
            )
            if len(items) >= request.count:
                break
        if not items:
            return ReadResult(Outcome.EMPTY, provider_calls=self.http.calls)
        return ReadResult(Outcome.OK, tuple(items), provider_calls=self.http.calls)


def _dedupe_key(url: str) -> str:
    parts = urlsplit(url)
    return f"{(parts.hostname or '').lower().removeprefix('www.')}{parts.path.rstrip('/')}"


def _published(raw: Any) -> str | None:
    """A publication date only when the provider states one that parses."""

    text = str(raw or "").strip()
    for candidate in (text[:10], text):
        try:
            return date.fromisoformat(candidate).isoformat()
        except ValueError:
            continue
    try:
        return parsedate_to_datetime(text).date().isoformat()
    except (TypeError, ValueError, IndexError):
        return None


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
        Provider.WEB_SEARCH: lambda: WebSearchAdapter(http(fakes.TAVILY_ORIGIN)),
    }
