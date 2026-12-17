"""Consultant integration routes (ADR 1001).

* ``GET  /api/v1/connectors/status``                   every provider's card
* ``GET  /api/v1/connectors/{provider}/status``        one provider's card
* ``POST /api/v1/connectors/{provider}/test``          connection check (no business data)
* ``POST /api/v1/connectors/{provider}/preview``       one bounded, typed read
* ``POST /api/v1/connectors/web_search/approvals``  single-use consent to one web query
* ``POST /api/v1/connectors/{provider}/start``         personal binding (Docs, Jira)
* ``POST /api/v1/connectors/{provider}/disconnect``    local unlink (new generation)
* ``PUT  /api/v1/connectors/jira/site``                choose one of the listed Jira sites
* ``GET  /connectors/jira/callback``                   Atlassian's redirect (registered URI)
* ``GET  /api/v1/connectors/evidence/{id}``            recheck before a citation opens
* ``GET|POST /api/v1/connectors/google_docs/documents`` the caller's selected documents
* ``DELETE /api/v1/connectors/sources/{id}``           remove a selection (owner) or entry
* ``PUT  /api/v1/admin/integrations/{provider}/switch`` tenant on/off toggle (operators)
* ``/api/v1/admin/integrations…``                      operator policies, sources, mappings

No route accepts a tenant, user, role, credential, origin, URL to fetch, model, domain,
JQL or SQL. Errors never echo request values.
"""

from __future__ import annotations

from collections.abc import Callable
from html import escape
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Body, Depends, Query, Request, Response
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.api.deps import CurrentContext
from app.api.errors import ApiError
from app.consultant.docs import CompareDocument, compare
from app.integrations.admin import (
    DocumentSelectionIn,
    IntegrationAdmin,
    IntegrationPolicyIn,
    IntegrationSourceIn,
    IntegrationSwitchIn,
    JiraMappingIn,
    SlackMappingIn,
)
from app.integrations.contracts import Provider
from app.integrations.service import IntegrationError, IntegrationService

router = APIRouter(prefix="/api/v1", tags=["integrations"])
callback_router = APIRouter(tags=["integrations"])


class JiraSiteIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    cloud_id: str = Field(pattern=r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")


def get_service(request: Request) -> IntegrationService:
    service: IntegrationService = request.app.state.integrations
    return service


Service = Annotated[IntegrationService, Depends(get_service)]


def _call[T](fn: Callable[[], T]) -> T:
    try:
        return fn()
    except IntegrationError as exc:
        raise ApiError(exc.status, exc.code, exc.message) from exc
    except ValidationError as exc:
        fields = sorted({".".join(str(p) for p in e["loc"]) or "body" for e in exc.errors()})
        raise ApiError(422, "invalid_request", "Check these fields: " + ", ".join(fields)) from exc


@router.get("/connectors/status")
def all_status(ctx: CurrentContext, service: Service) -> dict[str, Any]:
    return _call(lambda: service.status(ctx))


@router.get("/connectors/evidence/{evidence_id}")
def evidence(evidence_id: UUID, ctx: CurrentContext, service: Service) -> dict[str, Any]:
    return _call(lambda: service.recheck_evidence(ctx, evidence_id))


@router.post("/consultant/runs/{run_id}/google-docs")
def compare_document(
    run_id: UUID, body: CompareDocument, ctx: CurrentContext, service: Service, response: Response
) -> dict[str, Any]:
    """Check a published decision against one personal forecast without saving a new turn."""
    response.headers["Cache-Control"] = "private, no-store"
    return _call(lambda: compare(service, ctx, run_id, body))


@router.get("/connectors/google_docs/documents")
def my_documents(ctx: CurrentContext, service: Service) -> list[dict[str, Any]]:
    return _call(lambda: IntegrationAdmin(service).my_documents(ctx))


@router.post("/connectors/google_docs/documents")
def select_document(
    body: DocumentSelectionIn, ctx: CurrentContext, service: Service
) -> dict[str, Any]:
    return _call(lambda: IntegrationAdmin(service).select_document(ctx, body))


@router.delete("/connectors/sources/{source_id}")
def remove_source(source_id: UUID, ctx: CurrentContext, service: Service) -> dict[str, Any]:
    return _call(lambda: IntegrationAdmin(service).remove_source(ctx, source_id))


@router.put("/connectors/jira/site")
def jira_site(body: JiraSiteIn, ctx: CurrentContext, service: Service) -> dict[str, Any]:
    return _call(lambda: service.jira.select_site(ctx, body.cloud_id))


_JIRA_MESSAGES = {
    "connected": "Jira is connected. Return to the app.",
    "choose_site": "Jira is connected. Return to the app and choose your Jira site.",
    "access_denied": "Access was not granted. Return to the app to try again.",
    "state_expired": "This link expired. Return to the app and connect again.",
    "invalid_state": "This link was already used or is not valid. Return to the app.",
    "superseded": "A newer connection request replaced this one. Return to the app.",
    "session_ended": "Your sign-in ended. Sign in again, then connect Jira.",
    "unexpected_scope": "Atlassian granted more access than requested, so it was not used.",
    "scope_not_granted": "Jira read access was not granted. Connect again and allow it.",
    "no_jira_site": "This Atlassian account cannot read any Jira site.",
    "account_in_use": "This Atlassian account is already connected by another employee.",
}


@callback_router.get("/connectors/jira/callback", response_class=HTMLResponse)
def jira_callback(
    request: Request,
    state: Annotated[str | None, Query(max_length=200)] = None,
    code: Annotated[str | None, Query(max_length=2048)] = None,
    error: Annotated[str | None, Query(max_length=100)] = None,
) -> HTMLResponse:
    service: IntegrationService = request.app.state.integrations
    outcome = service.jira.callback(state, code, error)
    message = _JIRA_MESSAGES.get(outcome, "Jira could not be connected. Return to the app.")
    ok = outcome in ("connected", "choose_site")
    page = (
        "<!doctype html><html lang='en'><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width,initial-scale=1'>"
        "<meta name='referrer' content='no-referrer'>"
        "<title>NileTech Assistant · Jira</title>"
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


@router.get("/connectors/{provider}/status")
def provider_status(provider: Provider, ctx: CurrentContext, service: Service) -> dict[str, Any]:
    return _call(lambda: service.provider_status(ctx, provider))


@router.post("/connectors/{provider}/test")
def test(provider: Provider, ctx: CurrentContext, service: Service) -> dict[str, Any]:
    return _call(lambda: service.test(ctx, provider))


@router.post("/connectors/{provider}/preview")
def preview(
    provider: Provider,
    ctx: CurrentContext,
    service: Service,
    body: Annotated[dict[str, Any], Body(max_length=20)],
) -> dict[str, Any]:
    """One typed, bounded read through every policy check. The body is validated against
    the provider's own request model (unknown fields are refused)."""

    return _call(lambda: service.preview(ctx, provider, body))


class WebApprovalIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    query: str = Field(min_length=3, max_length=200)
    purpose: Literal["preview", "consultant"]


@router.post("/connectors/web_search/approvals")
def approve_web_query(body: WebApprovalIn, ctx: CurrentContext, service: Service) -> dict[str, Any]:
    """The employee approves sending exactly this text to Tavily once (1 credit). Refused
    with nothing stored when the query is not safe, search is not allowed or the budget
    is used; otherwise a single-use approval valid for 10 minutes."""

    return _call(lambda: service.approve_web(ctx, body.query, body.purpose))


@router.post("/connectors/{provider}/start")
def start(provider: Provider, ctx: CurrentContext, service: Service) -> dict[str, Any]:
    return _call(lambda: service.start(ctx, provider))


@router.post("/connectors/{provider}/disconnect")
def disconnect(provider: Provider, ctx: CurrentContext, service: Service) -> dict[str, Any]:
    return _call(lambda: service.disconnect(ctx, provider))


# -- operator configuration ----------------------------------------------------------------


@router.get("/admin/integrations")
def admin_overview(ctx: CurrentContext, service: Service) -> dict[str, Any]:
    return _call(lambda: IntegrationAdmin(service).overview(ctx))


@router.put("/admin/integrations/policies")
def admin_policy(
    body: IntegrationPolicyIn, ctx: CurrentContext, service: Service
) -> dict[str, Any]:
    return _call(lambda: IntegrationAdmin(service).set_policy(ctx, body))


@router.put("/admin/integrations/{provider}/switch")
def admin_switch(
    provider: Provider, body: IntegrationSwitchIn, ctx: CurrentContext, service: Service
) -> dict[str, Any]:
    """Turn one provider on or off for the caller's tenant (operators only)."""
    return _call(lambda: IntegrationAdmin(service).set_switch(ctx, provider, body))


@router.post("/admin/integrations/sources")
def admin_add_source(
    body: IntegrationSourceIn, ctx: CurrentContext, service: Service
) -> dict[str, Any]:
    return _call(lambda: IntegrationAdmin(service).add_source(ctx, body))


@router.delete("/admin/integrations/sources/{source_id}")
def admin_remove_source(source_id: UUID, ctx: CurrentContext, service: Service) -> dict[str, Any]:
    return _call(lambda: IntegrationAdmin(service).remove_source(ctx, source_id))


@router.put("/admin/integrations/slack-mappings")
def admin_map(body: SlackMappingIn, ctx: CurrentContext, service: Service) -> dict[str, Any]:
    return _call(lambda: IntegrationAdmin(service).map_identity(ctx, body))


@router.delete("/admin/integrations/slack-mappings/{user_id}")
def admin_unmap(user_id: UUID, ctx: CurrentContext, service: Service) -> dict[str, Any]:
    return _call(lambda: IntegrationAdmin(service).unmap_identity(ctx, user_id))


@router.put("/admin/integrations/jira-mappings")
def admin_jira_map(body: JiraMappingIn, ctx: CurrentContext, service: Service) -> dict[str, Any]:
    return _call(lambda: IntegrationAdmin(service).map_identity(ctx, body, "jira"))


@router.delete("/admin/integrations/jira-mappings/{user_id}")
def admin_jira_unmap(user_id: UUID, ctx: CurrentContext, service: Service) -> dict[str, Any]:
    return _call(lambda: IntegrationAdmin(service).unmap_identity(ctx, user_id, "jira"))
