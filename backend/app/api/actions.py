"""M6 action routes: email drafts from verified reports, human approval, send through
the outbox, cancellation, and scheduled tasks (briefing schedules).

Foreign, unknown and other tenants' drafts, approvals and schedules return the same 404
or the same generic approval rejection. Identity always comes from the session.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Annotated, Any
from urllib.parse import quote
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response, status

from app.actions.contracts import (
    ApprovalOut,
    DraftCreate,
    DraftEdit,
    DraftOut,
    RecipientOut,
    ScheduleCreate,
    ScheduleOut,
    ScheduleUpdate,
    SendRequest,
    VersionRef,
)
from app.actions.service import ActionError, ActionService, Denied
from app.api.deps import CurrentContext
from app.api.errors import ApiError
from app.api.reports import choose_kind
from app.schemas.auth import ErrorResponse
from app.security.context import AccessContext
from app.tenancy.config import CapabilityDisabled

router = APIRouter(prefix="/api/v1/actions", tags=["actions"])

_ERRORS: dict[int | str, dict[str, Any]] = {
    401: {"model": ErrorResponse},
    404: {"model": ErrorResponse},
    409: {"model": ErrorResponse},
    422: {"model": ErrorResponse},
}


def get_action_service(request: Request) -> ActionService:
    service: ActionService = request.app.state.actions
    return service


Service = Annotated[ActionService, Depends(get_action_service)]


def _api(error: ActionError) -> ApiError:
    return ApiError(error.status, error.code, error.message)


def _call[T](service: ActionService, ctx: AccessContext, fn: Callable[[], T]) -> T:
    try:
        return fn()
    except Denied as denied:
        service.record_denial(ctx, denied)
        raise _api(denied.error) from None
    except ActionError as exc:
        raise _api(exc) from None


@router.get("/recipients", response_model=list[RecipientOut], responses=_ERRORS)
def recipients(
    ctx: CurrentContext,
    service: Service,
    run_id: Annotated[
        UUID | None,
        Query(description="Your published report: mark who may see it (can_receive)."),
    ] = None,
) -> list[RecipientOut]:
    """Active users of the caller's organization (the only recipients allowed)."""

    return _call(service, ctx, lambda: service.recipients(ctx, run_id))


@router.post(
    "/email-drafts",
    response_model=DraftOut,
    status_code=status.HTTP_201_CREATED,
    responses=_ERRORS,
)
def create_draft(body: DraftCreate, ctx: CurrentContext, service: Service) -> DraftOut:
    """Draft an email from one of the caller's published verified reports."""

    return _call(service, ctx, lambda: service.create_draft(ctx, body))


@router.get("/email-drafts", response_model=list[DraftOut], responses=_ERRORS)
def list_drafts(ctx: CurrentContext, service: Service) -> list[DraftOut]:
    return _call(service, ctx, lambda: service.list_drafts(ctx))


@router.get("/email-drafts/{action_id}", response_model=DraftOut, responses=_ERRORS)
def get_draft(action_id: UUID, ctx: CurrentContext, service: Service) -> DraftOut:
    return _call(service, ctx, lambda: service.get_draft(ctx, action_id))


@router.get(
    "/email-drafts/{action_id}/attachment",
    response_class=Response,
    responses={
        **_ERRORS,
        200: {
            "description": "The PDF bound to the draft version, byte for byte as it will be sent.",
            "content": {"application/pdf": {}},
        },
    },
)
def open_attachment(
    action_id: UUID,
    ctx: CurrentContext,
    service: Service,
    version: Annotated[int | None, Query(ge=1)] = None,
) -> Response:
    """The PDF attachment of a draft version (the current one by default), for review
    before approval. Owner only; access to the source report is checked on every open.
    ``X-Content-SHA256`` is the digest the draft hash and approval bind."""

    row = _call(service, ctx, lambda: service.attachment(ctx, action_id, version))
    return Response(
        row.content,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f"inline; filename*=UTF-8''{quote(row.filename, safe='')}",
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
            "X-Content-SHA256": row.sha256,
        },
    )


@router.put("/email-drafts/{action_id}", response_model=DraftOut, responses=_ERRORS)
def edit_draft(action_id: UUID, body: DraftEdit, ctx: CurrentContext, service: Service) -> DraftOut:
    """Save an edit as a new immutable version. Any earlier approval stops being valid."""

    return _call(service, ctx, lambda: service.edit(ctx, action_id, body))


@router.post("/email-drafts/{action_id}/approve", response_model=ApprovalOut, responses=_ERRORS)
def approve_draft(
    action_id: UUID, body: VersionRef, ctx: CurrentContext, service: Service
) -> ApprovalOut:
    """Approve the exact version and hash the caller reviewed. Returns a one-time,
    short-lived approval token bound to this user, session, tenant and version."""

    return _call(service, ctx, lambda: service.approve(ctx, action_id, body))


@router.post(
    "/email-drafts/{action_id}/send",
    response_model=DraftOut,
    status_code=status.HTTP_202_ACCEPTED,
    responses=_ERRORS,
)
def send_draft(
    action_id: UUID, body: SendRequest, ctx: CurrentContext, service: Service
) -> DraftOut:
    """Consume the approval and queue the email in the durable outbox."""

    return _call(service, ctx, lambda: service.send(ctx, action_id, body))


@router.post("/email-drafts/{action_id}/cancel", response_model=DraftOut, responses=_ERRORS)
def cancel_draft(action_id: UUID, ctx: CurrentContext, service: Service) -> DraftOut:
    return _call(service, ctx, lambda: service.cancel(ctx, action_id))


def _kind_of(question: str) -> str:
    try:
        return choose_kind(question, "auto", None)
    except CapabilityDisabled:
        return "unsupported"


@router.post(
    "/briefings",
    response_model=ScheduleOut,
    status_code=status.HTTP_201_CREATED,
    responses=_ERRORS,
)
def create_briefing(body: ScheduleCreate, ctx: CurrentContext, service: Service) -> ScheduleOut:
    """Create a scheduled task. Each run asks the question as you, with your access at
    that time, and makes an email of the verified report for the recipient. Without
    ``auto_send`` the email waits for your review; with it, saving the task is your
    approval to send each run's email without a review (ADR 0603)."""

    return _call(service, ctx, lambda: service.create_schedule(ctx, body, _kind_of))


@router.get("/briefings", response_model=list[ScheduleOut], responses=_ERRORS)
def list_briefings(ctx: CurrentContext, service: Service) -> list[ScheduleOut]:
    return _call(service, ctx, lambda: service.list_schedules(ctx))


@router.patch("/briefings/{schedule_id}", response_model=ScheduleOut, responses=_ERRORS)
def update_briefing(
    schedule_id: UUID, body: ScheduleUpdate, ctx: CurrentContext, service: Service
) -> ScheduleOut:
    """Change a scheduled task. Turning ``auto_send`` on here is your approval, in this
    session, to send its emails without a review."""

    return _call(service, ctx, lambda: service.update_schedule(ctx, schedule_id, body, _kind_of))


@router.post("/briefings/{schedule_id}/deactivate", response_model=ScheduleOut, responses=_ERRORS)
def deactivate_briefing(schedule_id: UUID, ctx: CurrentContext, service: Service) -> ScheduleOut:
    """Pause the task."""

    return _call(service, ctx, lambda: service.set_schedule_active(ctx, schedule_id, False))


@router.post("/briefings/{schedule_id}/activate", response_model=ScheduleOut, responses=_ERRORS)
def activate_briefing(schedule_id: UUID, ctx: CurrentContext, service: Service) -> ScheduleOut:
    """Resume the task from its next time (missed times are not made up)."""

    return _call(service, ctx, lambda: service.set_schedule_active(ctx, schedule_id, True))


@router.post(
    "/briefings/{schedule_id}/run",
    response_model=ScheduleOut,
    status_code=status.HTTP_202_ACCEPTED,
    responses=_ERRORS,
)
def run_briefing_now(schedule_id: UUID, ctx: CurrentContext, service: Service) -> ScheduleOut:
    """Run the task once now; its next time is unchanged."""

    return _call(service, ctx, lambda: service.run_now(ctx, schedule_id))


@router.delete(
    "/briefings/{schedule_id}", status_code=status.HTTP_204_NO_CONTENT, responses=_ERRORS
)
def delete_briefing(schedule_id: UUID, ctx: CurrentContext, service: Service) -> Response:
    """Delete the task. Its past runs stay in the audit trail."""

    _call(service, ctx, lambda: service.delete_schedule(ctx, schedule_id))
    return Response(status_code=status.HTTP_204_NO_CONTENT)
