"""The provider contract every integration adapter implements (ADR 1001).

Everything here is a closed vocabulary. Adding a provider or an operation means adding it
here, to the migration's CHECK constraints and to the web client's union types; the
``test_integration_contracts`` unit test keeps those lists in step.

Request models are typed and bounded. They never carry a tenant, user, role, credential,
origin, URL, model name, domain, JQL or SQL: the server supplies all of those.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Any, Literal, Protocol
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator


class Provider(StrEnum):
    GOOGLE_DOCS = "google_docs"
    ODOO = "odoo"
    JIRA = "jira"
    SLACK = "slack"
    WEB_SEARCH = "web_search"


# The tenant switch for the agent itself lives with the packs (tenant_settings).
CONSULTANT_PACK = "consultant"


class Operation(StrEnum):
    """Read operations. ``test`` (connection check) is separate and admin-only."""

    DOCS_READ = "docs.read_document"
    ODOO_SALES = "odoo.read_sales_orders"
    ODOO_INVOICES = "odoo.read_invoices"
    JIRA_SEARCH = "jira.search_issues"
    SLACK_HISTORY = "slack.read_channel_history"
    WEB_SEARCH = "web.search"


PROVIDER_OPERATIONS: dict[Provider, tuple[Operation, ...]] = {
    Provider.GOOGLE_DOCS: (Operation.DOCS_READ,),
    Provider.ODOO: (Operation.ODOO_SALES, Operation.ODOO_INVOICES),
    Provider.JIRA: (Operation.JIRA_SEARCH,),
    Provider.SLACK: (Operation.SLACK_HISTORY,),
    Provider.WEB_SEARCH: (Operation.WEB_SEARCH,),
}
OPERATION_PROVIDER: dict[Operation, Provider] = {
    op: provider for provider, ops in PROVIDER_OPERATIONS.items() for op in ops
}


class Scope(StrEnum):
    """Who owns a connection: one per tenant (operator) or one per user (personal)."""

    TENANT = "tenant"
    USER = "user"


PROVIDER_SCOPE: dict[Provider, Scope] = {
    Provider.GOOGLE_DOCS: Scope.USER,  # personal Google identity (PR 2)
    Provider.ODOO: Scope.TENANT,  # read-only integration user, operator-configured (PR 3)
    Provider.JIRA: Scope.USER,  # personal Atlassian 3LO grant (PR 4)
    Provider.SLACK: Scope.TENANT,  # one internal workspace bot plus verified mappings (PR 5)
    Provider.WEB_SEARCH: Scope.TENANT,  # server-held key, per-run opt-in (PR 6)
}

# Object kinds a source allowlist may hold, per provider (web search has none).
SOURCE_KINDS: dict[Provider, str | None] = {
    Provider.GOOGLE_DOCS: "document",
    Provider.ODOO: "company",
    Provider.JIRA: "project",
    Provider.SLACK: "channel",
    Provider.WEB_SEARCH: None,
}
EXTERNAL_REF: dict[Provider, re.Pattern[str]] = {
    Provider.GOOGLE_DOCS: re.compile(r"^[A-Za-z0-9_-]{20,128}$"),
    Provider.ODOO: re.compile(r"^[1-9][0-9]{0,8}$"),
    Provider.JIRA: re.compile(r"^[A-Z][A-Z0-9]{1,9}$"),
    Provider.SLACK: re.compile(r"^C[A-Z0-9]{8,12}$"),
}


class ConnectionState(StrEnum):
    """What a user sees on a connector card."""

    DISABLED = "disabled"  # the tenant switch is off
    SETUP_NEEDED = "setup_needed"  # switch on, operator configuration or connection missing
    CONNECTED = "connected"
    EXPIRED = "expired"  # the grant needs reauthorization
    DENIED = "denied"  # the caller may not use this provider
    ERROR = "error"  # temporary provider or network failure
    DISCONNECTED = "disconnected"  # locally unlinked (remote revocation reported separately)


class Outcome(StrEnum):
    """Explicit read outcomes. An unavailable source is never zero."""

    OK = "ok"
    EMPTY = "empty"
    TRUNCATED = "truncated"
    STALE = "stale"
    UNAVAILABLE = "unavailable"
    DENIED = "denied"
    RATE_LIMITED = "rate_limited"


class EvidenceKind(StrEnum):
    INTERNAL_RECORD = "internal_record"
    COMPANY_POLICY = "company_policy"
    CONVERSATION = "conversation"
    PUBLIC_LEAD = "public_lead"
    USER_ASSUMPTION = "user_assumption"
    COMPUTED_RESULT = "computed_result"


PROVIDER_EVIDENCE_KIND: dict[Provider, EvidenceKind] = {
    Provider.GOOGLE_DOCS: EvidenceKind.INTERNAL_RECORD,
    Provider.ODOO: EvidenceKind.INTERNAL_RECORD,
    Provider.JIRA: EvidenceKind.INTERNAL_RECORD,
    Provider.SLACK: EvidenceKind.CONVERSATION,
    Provider.WEB_SEARCH: EvidenceKind.PUBLIC_LEAD,
}


class Completeness(StrEnum):
    COMPLETE = "complete"
    PARTIAL = "partial"  # truncated by a page or size bound
    NON_ATOMIC = "non_atomic"  # several pages read at different instants


# -- typed requests ------------------------------------------------------------------------

_DOC_ID = r"^[A-Za-z0-9_-]{20,128}$"
_DOC_LINK = re.compile(
    r"^https://docs\.google\.com/document/d/([A-Za-z0-9_-]{20,128})(?:/(?:edit|view|preview)?)?(?:[?#][^\s]*)?$"
)
DocId = Annotated[str, StringConstraints(pattern=_DOC_ID)]
ProjectKey = Annotated[str, StringConstraints(pattern=r"^[A-Z][A-Z0-9]{1,9}$")]
IssueKey = Annotated[str, StringConstraints(pattern=r"^[A-Z][A-Z0-9]{1,9}-[1-9][0-9]{0,6}$")]


class _Request(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    # Users may narrow the sources consulted to these allowlist entries (never widen).
    source_ids: tuple[UUID, ...] = Field(default=(), max_length=10)


class DocsReadRequest(_Request):
    operation: Literal["docs.read_document"] = "docs.read_document"
    # A validated document ID, or a canonical docs.google.com link reduced to its ID.
    # The link itself is never fetched.
    document: str = Field(min_length=20, max_length=300)

    @field_validator("document")
    @classmethod
    def _doc_id(cls, value: str) -> str:
        value = value.strip()
        if re.fullmatch(_DOC_ID, value):
            return value
        match = _DOC_LINK.fullmatch(value)
        if match is None:
            raise ValueError("Enter a Google Docs link (docs.google.com/document/d/…) or ID.")
        return match.group(1)


class OdooReadRequest(_Request):
    operation: Literal["odoo.read_sales_orders", "odoo.read_invoices"]
    date_from: date
    date_to: date
    limit: int = Field(default=20, ge=1, le=80)

    @field_validator("date_to")
    @classmethod
    def _range(cls, value: date, info: Any) -> date:
        start = info.data.get("date_from")
        if start is not None and (value < start or (value - start).days > 400):
            raise ValueError("The date range must run forward and cover at most 400 days.")
        return value


class JiraSearchRequest(_Request):
    operation: Literal["jira.search_issues"] = "jira.search_issues"
    projects: tuple[ProjectKey, ...] = Field(default=("NT",), min_length=1, max_length=3)
    issue_keys: tuple[IssueKey, ...] = Field(default=(), max_length=20)
    statuses: tuple[Literal["open", "done"], ...] = Field(default=(), max_length=2)
    due_before: date | None = None
    limit: int = Field(default=20, ge=1, le=50)


class SlackHistoryRequest(_Request):
    operation: Literal["slack.read_channel_history"] = "slack.read_channel_history"
    days: int = Field(default=7, ge=1, le=14)
    limit: int = Field(default=50, ge=1, le=50)


_QUERY_TEXT = Annotated[str, StringConstraints(min_length=3, max_length=200, strip_whitespace=True)]


class WebSearchRequest(_Request):
    operation: Literal["web.search"] = "web.search"
    query: _QUERY_TEXT
    # A single-use approval the server issued to this user for this exact text, provider,
    # destination and purpose (POST /api/v1/connectors/web_search/approvals).
    approval_id: UUID
    # Set by the server, never by the browser: the preview API always uses "preview".
    purpose: Literal["preview", "consultant"] = "preview"
    count: int = Field(default=5, ge=1, le=5)


ReadRequest = (
    DocsReadRequest | OdooReadRequest | JiraSearchRequest | SlackHistoryRequest | WebSearchRequest
)
REQUEST_MODELS: dict[Provider, type[_Request]] = {
    Provider.GOOGLE_DOCS: DocsReadRequest,
    Provider.ODOO: OdooReadRequest,
    Provider.JIRA: JiraSearchRequest,
    Provider.SLACK: SlackHistoryRequest,
    Provider.WEB_SEARCH: WebSearchRequest,
}


def query_digest(query: str) -> str:
    return hashlib.sha256(query.strip().encode()).hexdigest()


# -- normalized evidence -------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Locator:
    """Where exactly the evidence sits: enough to reopen it, nothing more."""

    object_ref: str  # document ID, issue key, "res.model:id", channel ID, result URL
    detail: dict[str, str] = field(default_factory=dict)  # tab, heading, ts, page …
    url: str | None = None  # authenticated provider link (opened by the user, never fetched)


@dataclass(frozen=True, slots=True)
class Money:
    amount: Decimal
    currency: str  # ISO 4217; never mixed across currencies

    def as_dict(self) -> dict[str, str]:
        return {"amount": str(self.amount), "currency": self.currency}


@dataclass(frozen=True, slots=True)
class Evidence:
    source: Provider
    kind: EvidenceKind
    locator: Locator
    observed_at: datetime  # UTC
    classification: str
    title: str
    text: str | None = None  # permitted display text only (bounded)
    facts: dict[str, str | int | bool | None] = field(default_factory=dict)
    money: tuple[Money, ...] = ()
    effective_from: date | None = None
    effective_to: date | None = None
    revision: str | None = None  # provider revision, or a content hash when none
    completeness: Completeness = Completeness.COMPLETE

    def content_hash(self) -> str:
        body = "|".join(
            [self.locator.object_ref, self.title, self.text or "", repr(sorted(self.facts.items()))]
            + [f"{m.amount}:{m.currency}" for m in self.money]
        )
        if self.source is Provider.GOOGLE_DOCS:
            body = repr((body, self.revision, sorted(self.locator.detail.items())))
        return hashlib.sha256(body.encode()).hexdigest()


@dataclass(frozen=True, slots=True)
class ReadResult:
    outcome: Outcome
    evidence: tuple[Evidence, ...] = ()
    completeness: Completeness = Completeness.COMPLETE
    retry_after_seconds: int | None = None
    provider_calls: int = 0
    # A short, safe code; never provider text, URLs or query strings.
    detail_code: str | None = None


@dataclass(frozen=True, slots=True)
class Budget:
    """Bounds for one read. The service builds it from settings, never from a request."""

    request_timeout: float
    total_seconds: float
    max_pages: int
    max_bytes: int
    retries: int = 1


@dataclass(frozen=True, slots=True)
class ProviderContext:
    """Server-resolved facts an adapter may use. Built after every policy check."""

    tenant_id: UUID
    user_id: UUID
    connection_id: UUID | None
    generation: int
    external_account: str | None
    allowed_refs: frozenset[str]  # allowlisted object references after narrowing
    credential: str | None  # opened secret; never logged, never returned
    fake: bool
    # Non-secret server configuration (Odoo database/company, Jira cloud ID and site).
    config: dict[str, Any] = field(default_factory=dict)
    now: datetime = field(default_factory=lambda: datetime.now(UTC))
    # Raises ``Cancelled`` when the run was cancelled or the connection or the caller's
    # access changed. Adapters call it before every provider page.
    checkpoint: Callable[[], None] = field(default=lambda: None)


class Cancelled(Exception):
    """The read must stop: access changed, the connection changed, or the run ended."""


@dataclass(frozen=True, slots=True)
class TestResult:
    ok: bool
    code: str  # "ok", "unauthorized", "unreachable", "not_configured", "rate_limited"
    account: str | None = None  # workspace/site/database label for the operator


class Adapter(Protocol):
    """``status`` is answered by the service from stored state; adapters implement the
    provider calls. ``reauthorize`` and ``disconnect`` return codes, never secrets."""

    provider: Provider
    operations: tuple[Operation, ...]

    def test(self, ctx: ProviderContext, budget: Budget) -> TestResult: ...

    def read(self, ctx: ProviderContext, request: Any, budget: Budget) -> ReadResult: ...

    def reauthorize(self, ctx: ProviderContext) -> str: ...

    def disconnect(self, ctx: ProviderContext) -> str: ...
