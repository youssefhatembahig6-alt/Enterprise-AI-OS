"""Google connection routes (ADR 0604).

* ``GET  /api/v1/connectors/google/status``     the caller's view of the connection
* ``POST /api/v1/connectors/google/start``      begin authorization for one service
* ``POST /api/v1/connectors/google/disconnect`` disable one service, or ``all``
* ``POST /api/v1/connectors/google/drive/sync`` set up the allowed folder (once) and sync it
* ``GET  /connectors/google/callback``          Google's redirect (the registered URI)

The callback carries no app credentials and answers with a minimal static page; its
query string (code, state) is never logged. There is no send route here: Gmail is
reached only through the approved-email outbox (``/api/v1/email-drafts``).
"""

from __future__ import annotations

from html import escape
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, ConfigDict

from app.admin.service import AdminService
from app.api.admin import _call as admin_call
from app.api.deps import CurrentContext
from app.api.errors import ApiError
from app.google import calendar, sheets
from app.google.service import GoogleError, GoogleService
from app.google.workspace import Workspace

router = APIRouter(prefix="/api/v1/connectors/google", tags=["google"])
callback_router = APIRouter(tags=["google"])


class StartIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    service: Literal["drive", "gmail", "sheets", "calendar", "google_docs"]


class DisconnectIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    service: Literal["drive", "gmail", "sheets", "calendar", "google_docs", "all"]


def get_google(request: Request) -> GoogleService:
    service: GoogleService = request.app.state.google
    return service


Google = Annotated[GoogleService, Depends(get_google)]


def _call(fn: Any) -> Any:
    try:
        return fn()
    except GoogleError as exc:
        raise ApiError(exc.status, exc.code, exc.message) from exc


@router.get("/status")
def status(ctx: CurrentContext, google: Google) -> dict[str, Any]:
    """Real connection, source and send state for New Chat. Account details are shown
    only to the designated operator and the bound sender."""

    result: dict[str, Any] = google.status(ctx)
    return result


@router.post("/start")
def start(body: StartIn, ctx: CurrentContext, google: Google) -> dict[str, Any]:
    """Create a one-use request and return the Google URL to open in the system
    browser. Poll ``status`` until the service is connected (or the request expires)."""

    result: dict[str, Any] = _call(lambda: google.start(ctx, body.service))
    return result


@router.post("/disconnect")
def disconnect(body: DisconnectIn, ctx: CurrentContext, google: Google) -> dict[str, Any]:
    """``drive`` / ``gmail`` switch one service off here (Google keeps the shared grant);
    ``all`` revokes at Google and erases the stored credentials."""

    result: dict[str, Any] = _call(lambda: google.disconnect(ctx, body.service))
    return result


def get_admin(request: Request) -> AdminService:
    service: AdminService = request.app.state.admin
    return service


@router.post("/drive/sync", status_code=202)
def drive_sync(
    ctx: CurrentContext, google: Google, admin: Annotated[AdminService, Depends(get_admin)]
) -> dict[str, Any]:
    """The operator's one-step folder setup: create the OAuth source for the deployment's
    allowed folder if it does not exist yet (PDFs only), then queue a sync. The answer
    is the run; poll ``status`` for the source state."""

    root = _call(lambda: google.drive_setup_root(ctx))
    source = admin_call(
        lambda: admin.create_source(
            ctx,
            {
                "kind": "google_drive",
                "auth_mode": "google_oauth",
                "name": "Google Drive · company PDFs",
                "external_root": root,
                "department": google.settings.google_drive_department,
                "classification": "internal",
                "department_restricted": False,
                "allowed_countries": ["*"],
            },
        )
    )
    run: dict[str, Any] = admin_call(lambda: admin.sync_source(ctx, UUID(source["source_id"])))
    return {"source_id": source["source_id"], **run}


_MESSAGES = {
    "drive_transfer_unverified": (
        "The previous connection was kept. Check that the new folder and its PDF copies "
        "are private, owned by the designated account and match the original PDFs."
    ),
    "connected": "Google is connected. You can close this tab and return to NileTech Assistant.",
    "access_denied": "Access was not granted. Nothing was connected.",
    "account_mismatch": "This Google account is not the one this workspace allows.",
    "scope_not_granted": "The requested permission was not granted. Nothing was enabled.",
    "missing_refresh_token": (
        "Google did not grant offline access. Remove the app's access in your Google Account"
        " and connect again."
    ),
    "state_expired": "This sign-in link expired. Start again from NileTech Assistant.",
    "superseded": (
        "Google was disconnected after this sign-in started. Nothing was connected; start"
        " again from NileTech Assistant."
    ),
    "session_ended": "Your NileTech session ended. Sign in again and start over.",
}


@callback_router.get("/connectors/google/callback", response_class=HTMLResponse)
def callback(
    google: Google,
    state: Annotated[str | None, Query(max_length=200)] = None,
    code: Annotated[str | None, Query(max_length=2048)] = None,
    error: Annotated[str | None, Query(max_length=100)] = None,
) -> HTMLResponse:
    outcome = google.callback(state, code, error)
    message = _MESSAGES.get(outcome, "Google could not be connected. Return to the app and retry.")
    ok = outcome == "connected"
    page = (
        "<!doctype html><html lang='en'><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width,initial-scale=1'>"
        "<meta name='referrer' content='no-referrer'>"
        "<title>NileTech Assistant · Google</title>"
        "<body style='font:16px/1.5 system-ui,sans-serif;max-width:32rem;margin:15vh auto;"
        "padding:0 1rem;color:#1f2a24;background:#f2efe6'>"
        f"<h1 style='font-size:1.4rem'>{'Connected' if ok else 'Not connected'}</h1>"
        f"<p>{escape(message)}</p><p style='color:#636b63;font-size:.9rem'>"
        f"Reference: {escape(outcome)}</p></body></html>"
    )
    return HTMLResponse(
        page,
        status_code=200 if ok else 400,
        headers={
            "Cache-Control": "no-store",
            "Referrer-Policy": "no-referrer",
            "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'",
        },
    )


@router.post("/sheets/analyze")
def sheet_summary(body: sheets.SheetRequest, ctx: CurrentContext, google: Google) -> dict[str, Any]:
    return dict(_call(lambda: sheets.analyze(Workspace(google, ctx, "sheets"), body)))


@router.post("/calendar/drafts")
def calendar_preview(body: calendar.Meeting, ctx: CurrentContext, google: Google) -> dict[str, Any]:
    return dict(_call(lambda: calendar.propose(Workspace(google, ctx, "calendar"), body)))


@router.post("/calendar/drafts/{draft_id}/approve")
def approve_meeting(draft_id: UUID, ctx: CurrentContext, google: Google) -> dict[str, str]:
    return dict(_call(lambda: calendar.approve(Workspace(google, ctx, "calendar"), draft_id)))


@router.post("/calendar/drafts/{draft_id}/check")
def check_meeting(draft_id: UUID, ctx: CurrentContext, google: Google) -> dict[str, str]:
    """Reconcile uncertain delivery without ever creating an event."""
    return dict(
        _call(
            lambda: calendar.approve(Workspace(google, ctx, "calendar"), draft_id, check_only=True)
        )
    )
