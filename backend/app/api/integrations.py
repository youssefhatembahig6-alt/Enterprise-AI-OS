"""Consultant integration routes (ADR 1001).

* ``GET  /api/v1/connectors/status``                   every provider's card
* ``GET  /api/v1/connectors/{provider}/status``        one provider's card
* ``POST /api/v1/connectors/{provider}/test``          connection check (no business data)
* ``POST /api/v1/connectors/{provider}/preview``       one bounded, typed read
* ``POST /api/v1/connectors/{provider}/start``         personal binding (Docs, Jira)
* ``POST /api/v1/connectors/{provider}/disconnect``    local unlink (new generation)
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
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Body, Depends, Request, Response
from pydantic import ValidationError

from app.api.deps import CurrentContext
from app.api.errors import ApiError
from app.consultant.docs import CompareDocument, compare
from app.integrations.admin import (
    DocumentSelectionIn,
    IntegrationAdmin,
    IntegrationPolicyIn,
    IntegrationSourceIn,
    IntegrationSwitchIn,
    SlackMappingIn,
)
from app.integrations.contracts import Provider
from app.integrations.service import IntegrationError, IntegrationService

router = APIRouter(prefix="/api/v1", tags=["integrations"])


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
