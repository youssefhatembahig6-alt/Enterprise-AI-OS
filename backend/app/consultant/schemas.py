"""Typed contracts of the AI Business Consultant (PR 1).

``ConsultantInput`` is what the client may send with a consultant question; everything in it
is optional, so a plain question works. Tenant, user, role and credentials never come from
here or from the model. ``Brief`` is what a run publishes; every item says which kind of
statement it is, so a recommendation can never look like a verified fact.
"""

from __future__ import annotations

import re
from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

SourceKey = Literal[
    "documents",
    "policies",
    "sales_reports",
    # Live business sources (PRs 3-6): read only when the employee selects them.
    "google_docs",
    "odoo",
    "jira",
    "slack",
    "web_search",
]
# The default when a question names no sources: company documents and data only.
SOURCE_KEYS: tuple[SourceKey, ...] = ("documents", "policies", "sales_reports")
Status = Literal["recommend", "conditional", "insufficient_evidence", "clarify"]
StatementKind = Literal[
    "verified_fact", "calculated", "user_assumption", "model_judgment", "rule_judgment", "missing"
]
EvidenceType = Literal[
    "document",
    "policy",
    "sql_report",
    "user_assumption",
    "google_docs",
    "odoo",
    "jira",
    "slack",
    "web_search",
]
MAX_TEXT = 300
# What the question asked for (``intent.Operation``), kept with the brief.
OperationKey = Literal[
    "figure",
    "ranking",
    "comparison",
    "policy_check",
    "choice",
    "explanation",
    "scenario",
    "source_summary",
    "clarify",
]
SecondaryKey = Literal["advice", "explanation", "ranking", "comparison", "policy_check"]


class AssumptionIn(BaseModel):
    """A figure the employee supplies (``Full expansion: USD 1,950,000``)."""

    model_config = ConfigDict(extra="forbid")

    label: str = Field(min_length=1, max_length=120)
    value: Decimal = Field(ge=Decimal("-1e15"), le=Decimal("1e15"))
    unit: Literal["money", "percent", "months", "count"] = "money"
    currency: str | None = Field(default=None, pattern=r"^[A-Z]{3}$")

    @field_validator("value", mode="before")
    @classmethod
    def _no_float(cls, value: object) -> object:
        # JSON numbers arrive as floats; read them through their text, never binary floats.
        return str(value) if isinstance(value, float) else value

    @field_validator("label")
    @classmethod
    def _plain(cls, value: str) -> str:
        return " ".join(value.split())


class ConsultantInput(BaseModel):
    """Optional structure for a consultant question. Sources can only narrow what the
    server would use; live connectors are read only when listed here, and only through
    the employee's own access."""

    model_config = ConfigDict(extra="forbid")

    alternatives: list[str] = Field(default_factory=list, max_length=5)
    constraints: list[str] = Field(default_factory=list, max_length=6)
    horizon: str | None = Field(default=None, max_length=60)
    sources: list[SourceKey] | None = Field(default=None, max_length=8)
    assumptions: list[AssumptionIn] = Field(default_factory=list, max_length=8)
    # Public web search (PR 6): the exact query the employee approved.
    # Sent only when "web_search" is a selected source; the server recomputes the digest
    # and screens the text again. Nothing else from the run is ever sent.
    web_query: str | None = Field(default=None, min_length=3, max_length=200)
    # The single-use approval the server issued for exactly this text (purpose
    # "consultant"); it is consumed by this run's one search.
    web_approval_id: UUID | None = None
    overrides: dict[str, Decimal] = Field(
        default_factory=dict,
        max_length=8,
        description="New values for the run's assumptions by id (a1, a2, ...): a "
        "recalculation. They are the employee's own figures, like any assumption.",
    )

    @field_validator("overrides", mode="before")
    @classmethod
    def _override_keys(cls, value: object) -> object:
        if isinstance(value, dict):
            for key in value:
                if not isinstance(key, str) or not re.fullmatch(r"a\d{1,2}", key):
                    raise ValueError("override keys are assumption ids such as a1")
            return {k: str(v) if isinstance(v, float) else v for k, v in value.items()}
        return value

    @field_validator("alternatives", "constraints")
    @classmethod
    def _items(cls, value: list[str]) -> list[str]:
        out = [" ".join(v.split()) for v in value]
        if any(not v or len(v) > 160 for v in out):
            raise ValueError("each item must have 1 to 160 characters")
        return out


class AssumptionChange(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=r"^a\d{1,2}$")
    value: Decimal = Field(ge=Decimal("-1e15"), le=Decimal("1e15"))

    @field_validator("value", mode="before")
    @classmethod
    def _no_float(cls, value: object) -> object:
        return str(value) if isinstance(value, float) else value


class RecalculateIn(BaseModel):
    """Change one or more assumptions of a published consultant run and run it again."""

    model_config = ConfigDict(extra="forbid")

    changes: list[AssumptionChange] = Field(min_length=1, max_length=8)
    client_request_id: str | None = Field(default=None, min_length=8, max_length=64)


class RecalculateOut(BaseModel):
    run_id: str
    conversation_id: str | None


# -- published brief -------------------------------------------------------------------


class Evidence(BaseModel):
    """One normalised piece of evidence. ``ref`` is opaque; a document citation opens
    through the run's citation (``citation_id``), which re-checks access."""

    model_config = ConfigDict(extra="forbid")

    id: str
    source_type: EvidenceType
    title: str
    citation_id: str | None = None
    quote: str | None = None
    facts: dict[str, str] = Field(default_factory=dict)
    effective_date: str | None = None
    retrieved_at: str
    currency: str | None = None
    unit: str | None = None
    authorization: str
    completeness: Literal["complete", "partial", "unknown"] = "complete"
    freshness: Literal["current", "stale", "unknown"] = "unknown"
    # provider_record: a record read live with the employee's access (Docs, Odoo, Jira);
    # conversation: a chat message, a signal only; public_lead: a search snippet, not read.
    verification: Literal[
        "exact_quote",
        "verified_query",
        "user_supplied",
        "provider_record",
        "conversation",
        "public_lead",
    ]
    status: Literal[
        "approved",
        "proposed",
        "pending",
        "draft",
        "rejected",
        "cancelled",
        "revoked",
        "superseded",
        "unknown",
    ] = "unknown"
    nature: Literal["target", "actual", "unknown"] = "unknown"


class Statement(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str = Field(max_length=600)
    kind: StatementKind
    evidence_ids: list[str] = Field(default_factory=list)
    calculation_ids: list[str] = Field(default_factory=list)
    aspect: Literal["advantage", "disadvantage", "uncertainty"] | None = None


class Option(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    feasible: bool | None  # None: not known from the evidence
    feasibility: Literal["feasible", "infeasible", "unknown"] = "unknown"
    reason: str | None = None
    reason_calc: str | None = None
    cost: str | None = None
    cost_ref: str | None = None
    tradeoffs: list[Statement] = Field(default_factory=list)
    preferred: bool = False


class Conflict(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["currency", "period", "value", "status", "duplicate", "tax", "stale", "target"]
    text: str
    evidence_ids: list[str]


class Coverage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source: str
    odoo_scope: Literal["orders", "invoices", "orders_and_invoices"] | None = None
    state: Literal["complete", "partial", "none", "not_requested", "unavailable"]


Action = Literal[
    "select",
    "compare",
    "replan",
    "unbudgeted",
    "seek_approval",
    "not_permitted",
    "investigate",
    "gather",
    "facts_only",
]


class Recommendation(BaseModel):
    """Written by the rules from the typed decision; never by the model (PR 1 review)."""

    model_config = ConfigDict(extra="forbid")

    text: str
    kind: Literal["model_judgment", "rule_judgment"]
    action: Action | None = None
    basis: list[str] = Field(default_factory=list)
    preferred_option: str | None = None


class Constraint(BaseModel):
    """A budget the brief used: the official one (or your figure when no official budget
    was found), and a hypothetical one you supplied, shown as a scenario only."""

    model_config = ConfigDict(extra="forbid")

    role: Literal["official", "assumption", "hypothetical"]
    label: str
    shown: str
    ref: str | None = None


class Brief(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Status
    objective: str
    decision_type: str
    # Absent from briefs published before questions were read by operation.
    operation: OperationKey | None = None
    also: list[SecondaryKey] = Field(default_factory=list)
    as_of: str
    language: Literal["en", "ar"] = "en"
    recommendation: Recommendation | None
    clarification: str | None = None
    facts: list[Statement]
    options: list[Option]
    calculations: list[dict[str, object]]
    financial_impact: list[str]
    constraints: list[Constraint] = Field(default_factory=list)
    scenarios: list[Statement] = Field(default_factory=list)
    risks: list[Statement]
    counterarguments: list[Statement]
    assumptions: list[dict[str, object]]
    missing: list[str]
    next_steps: list[Statement]
    reconsider_if: list[Statement]
    conflicts: list[Conflict]
    coverage: list[Coverage]
    evidence: list[Evidence]
    authored_by: Literal["model", "rules"]
    arabic: dict[str, object] | None = None


__all__ = [
    "MAX_TEXT",
    "SOURCE_KEYS",
    "Action",
    "AssumptionChange",
    "AssumptionIn",
    "Brief",
    "Conflict",
    "Constraint",
    "ConsultantInput",
    "Coverage",
    "Evidence",
    "Option",
    "RecalculateIn",
    "RecalculateOut",
    "Recommendation",
    "Statement",
    "Status",
]
