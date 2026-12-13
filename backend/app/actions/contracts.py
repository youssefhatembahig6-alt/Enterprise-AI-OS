"""Strict M6 request/response models.

Identity, tenant, sender and recipient addresses are never client supplied: the
recipient is a user id resolved server-side against the tenant's user records, and the
approval binds to the authenticated session. Extra fields are rejected.
"""

from __future__ import annotations

from datetime import datetime, time
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class StrictRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")


class DraftCreate(StrictRequest):
    source_run_id: UUID
    recipient_user_id: UUID
    # ADR 0604: mailpit (default, development) or gmail (the tenant's connected account;
    # manual approval only, allowlisted recipients, behind GMAIL_LIVE_SEND_ENABLED). The
    # provider is bound into the draft hash; changing it means a new draft.
    provider: Literal["mailpit", "gmail"] = "mailpit"


class VersionRef(StrictRequest):
    """What the user saw: the exact version number and its content hash."""

    version: int = Field(ge=1)
    draft_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


class DraftEdit(VersionRef):
    recipient_user_id: UUID
    subject: str = Field(min_length=1, max_length=200)
    body: str = Field(min_length=1, max_length=50000)

    @field_validator("subject")
    @classmethod
    def _one_line(cls, value: str) -> str:
        if "\r" in value or "\n" in value:
            raise ValueError("Subject must be one line")
        return value


class SendRequest(VersionRef):
    approval_token: str = Field(min_length=20, max_length=200, pattern=r"^[A-Za-z0-9_-]+$")


_TIMEZONE = r"^[A-Za-z_+-]+(/[A-Za-z0-9_+-]+){0,2}$"


def _aware(value: datetime | None) -> datetime | None:
    if value is not None and value.tzinfo is None:
        raise ValueError("A timezone is required")
    return value


class ScheduleCreate(StrictRequest):
    """A scheduled task. The rule is either a clock time (``run_time`` in ``timezone`` on
    the ``weekdays`` bitmask, Monday = 1 ... Sunday = 64) or, as for the first scheduled
    briefings, an interval from ``first_run_at``.

    The recipient is a user id, or ``to_manager``: the owner's manager as recorded at
    each run. ``auto_send`` is the owner's standing approval, given in this signed-in
    session, to send each run's verified report without reviewing it (ADR 0603)."""

    title: str | None = Field(default=None, min_length=1, max_length=120)
    question: str = Field(min_length=1, max_length=2000)
    recipient_user_id: UUID | None = None
    to_manager: bool = False
    run_time: time | None = None
    weekdays: int | None = Field(default=None, ge=1, le=127)
    timezone: str | None = Field(default=None, max_length=64, pattern=_TIMEZONE)
    interval_seconds: int | None = Field(default=None, ge=3600, le=2678400)
    first_run_at: datetime | None = None
    auto_send: bool = False

    @field_validator("first_run_at")
    @classmethod
    def _timezone_required(cls, value: datetime | None) -> datetime | None:
        return _aware(value)

    @field_validator("run_time")
    @classmethod
    def _whole_minutes(cls, value: time | None) -> time | None:
        if value is None:
            return None
        if value.tzinfo is not None:
            raise ValueError("run_time is a local clock time; give the zone in 'timezone'")
        return value.replace(second=0, microsecond=0)

    @model_validator(mode="after")
    def _one_rule_one_recipient(self) -> ScheduleCreate:
        clock = (self.run_time, self.weekdays, self.timezone)
        interval = (self.interval_seconds, self.first_run_at)
        if (all(v is not None for v in clock) and all(v is None for v in interval)) or (
            all(v is not None for v in interval) and all(v is None for v in clock)
        ):
            pass
        else:
            raise ValueError(
                "Give run_time, weekdays and timezone, or interval_seconds and first_run_at"
            )
        if self.to_manager == (self.recipient_user_id is not None):
            raise ValueError("Give recipient_user_id or to_manager, not both")
        if self.title is not None and ("\r" in self.title or "\n" in self.title):
            raise ValueError("The title must be one line")
        return self


class ScheduleUpdate(StrictRequest):
    """Change a scheduled task: any field of ScheduleCreate's clock form. A change of rule
    gives all three of run_time, weekdays and timezone; a change of recipient gives
    recipient_user_id or to_manager=true."""

    title: str | None = Field(default=None, min_length=1, max_length=120)
    question: str | None = Field(default=None, min_length=1, max_length=2000)
    recipient_user_id: UUID | None = None
    to_manager: bool | None = None
    run_time: time | None = None
    weekdays: int | None = Field(default=None, ge=1, le=127)
    timezone: str | None = Field(default=None, max_length=64, pattern=_TIMEZONE)
    auto_send: bool | None = None

    @field_validator("run_time")
    @classmethod
    def _whole_minutes(cls, value: time | None) -> time | None:
        if value is None:
            return None
        if value.tzinfo is not None:
            raise ValueError("run_time is a local clock time; give the zone in 'timezone'")
        return value.replace(second=0, microsecond=0)

    @model_validator(mode="after")
    def _consistent(self) -> ScheduleUpdate:
        clock = (self.run_time, self.weekdays, self.timezone)
        if any(v is not None for v in clock) and not all(v is not None for v in clock):
            raise ValueError("Change run_time, weekdays and timezone together")
        if self.to_manager is False and self.recipient_user_id is None:
            raise ValueError("to_manager=false needs recipient_user_id")
        if self.to_manager and self.recipient_user_id is not None:
            raise ValueError("Give recipient_user_id or to_manager, not both")
        if self.title is not None and ("\r" in self.title or "\n" in self.title):
            raise ValueError("The title must be one line")
        return self


class RecipientOut(BaseModel):
    user_id: UUID
    display_name: str
    email: str
    # With ?run_id=: whether this person may see that report now (review Dec 10, F8), so
    # the form can mark people the send check would refuse. None without a run.
    can_receive: bool | None = None
    # The caller's manager as recorded now (users.manager_user_id): "my manager".
    is_my_manager: bool = False


class ApprovalOut(BaseModel):
    approval_token: str
    action_id: UUID
    version: int
    draft_sha256: str
    expires_at: datetime


class DeliveryOut(BaseModel):
    execution_key: UUID
    message_id: str
    status: str
    status_reason: str | None = None
    attempts: int
    smtp_accepted_at: datetime | None = None
    confirmed_at: datetime | None = None
    uncertain_since: datetime | None = None
    mailpit_id: str | None = None
    provider: str = "mailpit"
    # Gmail: "Accepted by Gmail" (inbox receipt is verified separately).
    provider_message_id: str | None = None
    provider_accepted_at: datetime | None = None


class AttachmentOut(BaseModel):
    """The PDF bound to this draft version. Open it with
    ``GET /email-drafts/{action_id}/attachment?version=N``; its SHA-256 is part of the
    draft hash an approval names, and the email carries exactly these bytes."""

    filename: str
    content_type: str
    sha256: str
    size_bytes: int


class DraftOut(BaseModel):
    action_id: UUID
    status: str
    status_reason: str | None = None
    origin: str
    source_run_id: UUID
    # report (verified sales report with its PDF) or drive_answer (cited Drive PDFs).
    source_kind: str = "report"
    # Shown before approval: the delivery provider and the From address it will use.
    provider: str = "mailpit"
    sender: str | None = None
    version: int
    draft_sha256: str
    recipient: RecipientOut
    subject: str | None
    body: str | None
    content_withheld: bool = False
    has_attachment: bool = False
    # Withheld (None) with the content when the viewer may no longer see the source.
    attachment: AttachmentOut | None = None
    edited: bool
    approval_expires_at: datetime | None = None
    delivery: DeliveryOut | None = None
    created_at: datetime
    updated_at: datetime


class OccurrenceOut(BaseModel):
    occurrence_id: UUID
    due_at: datetime
    status: str
    status_reason: str | None = None
    run_id: UUID | None = None
    action_id: UUID | None = None
    # A "Run now" run rather than a due one.
    manual: bool = False
    # The email's own state (draft, queued, delivered, ...) when the run made one.
    email_status: str | None = None
    finished_at: datetime | None = None


class ScheduleOut(BaseModel):
    schedule_id: UUID
    title: str | None = None
    question: str
    recipient: RecipientOut
    to_manager: bool = False
    interval_seconds: int
    run_time: time | None = None
    weekdays: int | None = None
    timezone: str | None = None
    # "Every day at 08:00", "Sun-Thu at 09:30", or "Every 7 days" for interval rules.
    rule: str = ""
    auto_send: bool = False
    next_run_at: datetime
    active: bool
    created_at: datetime
    occurrences: list[OccurrenceOut] = []


def as_payload(model: BaseModel) -> dict[str, Any]:
    return model.model_dump(mode="json")
