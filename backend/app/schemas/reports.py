"""Report API schemas (M2). See docs/contracts/reports.md for event payloads."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import Field, field_validator, model_validator

from app.consultant.schemas import ConsultantInput
from app.reporting.dashboard_scope import MAX_DAYS
from app.schemas.auth import StrictModel
from app.schemas.dashboard import DashboardContext


class ChatRequestState(StrictModel):
    """A question that has no run yet (``/chat/requests/{client_request_id}``)."""

    state: Literal["reading", "waiting", "cancelled"] = Field(
        description="reading: the model is translating or reading the question. waiting: every "
        "slot of the model is in use and the question waits for a free one. cancelled: the "
        "answer to a cancel request."
    )


class ChatRequest(StrictModel):
    question: str = Field(
        min_length=1,
        max_length=1000,
        description="Must contain more than whitespace; a blank question is refused with 422 "
        "and creates nothing.",
    )
    mode: Literal["auto", "report", "documents", "legal", "code", "general", "consultant"] = Field(
        default="auto",
        description="auto (the chat, M8): the server's orchestrator picks one handler: "
        "general for greetings and ordinary questions, documents for company policies and "
        "records, report for sales figures, legal for contract clauses and expiry, code for "
        "company repositories, among the tenant's enabled packs; a question too vague to "
        "route gets one short clarifying question and no run. Each handler keeps its own "
        "permission checks, verification and citations. An explicit mode (API clients and "
        "tests) runs that handler directly. consultant (PR 1): the AI Business Consultant, "
        "explicit only (auto never routes there); it publishes a structured decision brief "
        "from authorized documents, policies and verified sales reports.",
    )
    consultant: ConsultantInput | None = Field(
        default=None,
        description="Optional structure for mode=consultant: alternatives, constraints, "
        "horizon, sources (narrowing only) and figures the employee supplies as assumptions. "
        "Refused with 422 for any other mode.",
    )
    sources: Literal["company", "drive"] = Field(
        default="company",
        description="company (default): the chat's normal routing over every source the caller "
        "may read. drive (ADR 0604): answer from Google Drive PDFs only, with page citations; "
        "the documents handler runs directly, other sources are never searched, and with no "
        "eligible Drive document the run abstains (no_sources). Stored on the run, so retries, "
        "queued turns and replays keep it.",
    )
    dashboard: DashboardContext | None = Field(
        default=None,
        description="Ask within a view of the sales dashboard (mode auto or report, company "
        "sources). The report handler answers and the server holds the answer to the view's "
        "period, comparison, region and currency, read again under the caller's current "
        "permissions; a question that needs anything else is refused, never widened.",
    )
    quote: str | None = Field(
        default=None,
        max_length=2000,
        description="Text the employee selected in the chat and quoted (Quote): the question is "
        "read with it, like an earlier question, and it is saved with the turn. It is text the "
        "employee chose to send, so it cannot widen what they may see.",
    )
    client_request_id: str | None = Field(
        default=None,
        pattern=r"^[A-Za-z0-9_-]{8,64}$",
        description="Idempotency key: retrying with the same key returns the same run and "
        "the conversation the first request was saved to, and saves no second exchange.",
    )
    conversation_id: UUID | None = Field(
        default=None,
        description="Append this exchange to one of the caller's own conversations; omit "
        "to start a new one. The conversation id is returned in X-Conversation-ID. A "
        "conversation that is not the caller's returns 404 and creates no run.",
    )

    @field_validator("question")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("question must not be blank")
        return value

    @model_validator(mode="after")
    def _consultant_only(self) -> ChatRequest:
        if self.consultant is not None and self.mode != "consultant":
            raise ValueError("consultant input applies to mode=consultant only")
        if self.mode == "consultant" and self.sources != "company":
            raise ValueError("the consultant uses company sources only")
        if self.dashboard is not None:
            if self.mode not in ("auto", "report") or self.sources != "company":
                raise ValueError("a dashboard view applies to company sales questions only")
            if self.dashboard.start > self.dashboard.end:
                raise ValueError("the dashboard period is reversed")
            if (self.dashboard.end - self.dashboard.start).days >= MAX_DAYS:
                raise ValueError("the dashboard period is too long")
        return self


class ConversationOut(StrictModel):
    conversation_id: UUID
    title: str
    created_at: datetime
    updated_at: datetime


class ConversationList(StrictModel):
    conversations: list[ConversationOut]


class ConversationSearch(StrictModel):
    query: str = Field(min_length=1, max_length=200)


class FoundConversation(ConversationOut):
    question: str = Field(description="The newest question in the conversation that matches.")


class FoundConversations(StrictModel):
    conversations: list[FoundConversation]


class TurnOut(StrictModel):
    turn_id: UUID
    question: str
    handler: Literal["general", "documents", "report", "legal", "code", "consultant", "clarify"]
    handler_label: str
    run_id: UUID | None = Field(
        description="Replay the answer with GET /api/v1/runs/{run_id}/events: its content "
        "is re-authorized for the caller at that moment. Null for a clarifying question."
    )
    reply: str | None = Field(description="The clarifying question's text; null otherwise.")
    quote: str | None = Field(default=None, description="The text the question quoted, if any.")
    quote_hidden: bool = Field(
        default=False,
        description="True when the question quoted an earlier answer the caller may no longer "
        "see (its access was revoked or its source deleted): the quoted text is withheld.",
    )
    created_at: datetime
    finished_at: datetime | None = Field(
        default=None, description="When the associated run finished, if recorded."
    )
    duration_ms: int | None = Field(
        default=None, description="Actual server-measured run duration in milliseconds, if known."
    )


class ConversationDetail(ConversationOut):
    turns: list[TurnOut]


class RunOut(StrictModel):
    run_id: UUID
    status: Literal["queued", "running", "published", "abstained", "failed", "cancelled"]
    inference_mode: Literal["gateway", "fake"]
    outcome_code: str | None
    created_at: datetime
    finished_at: datetime | None
    last_event_id: int
    diagnostics: dict[str, Any] | None = Field(
        default=None,
        description="Stage timings, attempts, prompt version and served model revisions. "
        "Never contains drafts, rows or private authorization reasons.",
    )
    result: dict[str, Any] | None = Field(
        default=None,
        description="Published verified result; present only while the caller is still "
        "authorized for the report's dataset.",
    )


class RunFigureOut(StrictModel):
    run_id: UUID
    kind: Literal[
        "single_stacked",
        "single_separate",
        "comparison",
        "bars",
        "line",
        "bars_line",
        "grouped_bars",
        "pie",
    ]
    periods: list[str]
    currency: str
    caption: str = Field(description="Numbered caption, the same text the PDF attachment uses.")
    image: str = Field(
        description="The chart as a ``data:image/png;base64,`` URL, drawn from the published "
        "result's cells only (no query, model call or network fetch)."
    )


class EvidenceOut(StrictModel):
    evidence_id: UUID
    run_id: UUID
    report_key: str
    executed_sql: str
    parameters: dict[str, Any]
    columns: list[dict[str, str]]
    rows: list[list[Any]]
    row_count: int
    semantics: dict[str, Any]
    dataset_fingerprint: str
    policy_epoch: int
    executed_at: datetime
    result_sha256: str
    integrity: Literal["verified", "mismatch"]
