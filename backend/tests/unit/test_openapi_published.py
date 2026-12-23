"""The committed OpenAPI file matches the implemented endpoints (no drift)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.config import Settings
from app.main import create_app

PUBLISHED = Path(__file__).resolve().parents[3] / "docs" / "openapi.json"


@pytest.mark.skipif(not PUBLISHED.exists(), reason="docs/ not present (container build)")
def test_published_openapi_matches_app() -> None:
    settings = Settings(
        DATABASE_URL="postgresql+psycopg://openapi@localhost/none",
        REDIS_URL="redis://localhost:6379/0",
        QDRANT_URL="http://localhost:6333",
        S3_ENDPOINT_URL="http://localhost:8333",
        JWT_SECRET="openapi-export-only-not-a-real-secret-000",
    )
    generated = create_app(settings).openapi()
    assert json.loads(PUBLISHED.read_text()) == generated, (
        "docs/openapi.json is stale: run python scripts/dev.py openapi"
    )
    assert set(generated["paths"]) == {
        "/health",
        "/ready",
        "/api/v1/auth/google/start",
        "/api/v1/auth/google/callback",
        "/api/v1/auth/google/finish",
        "/api/v1/auth/logout",
        "/api/v1/auth/renew",
        "/api/v1/me",
        "/api/v1/chat",
        # A question that has no run yet: whether it waits for a busy model, and Stop
        "/api/v1/chat/requests/{client_request_id}",
        "/api/v1/chat/requests/{client_request_id}/cancel",
        # The sales dashboard (docs/contracts/dashboard.md)
        "/api/v1/dashboard/views",
        "/api/v1/dashboard/sales",
        "/api/v1/dashboard/sales/details",
        "/api/v1/dashboard/sales/evidence",
        "/api/v1/dashboard/sales/export.csv",
        # PR 1: re-run a decision brief with changed assumptions
        "/api/v1/consultant/runs/{run_id}/recalculate",
        # PR 2: check a published brief against one selected Google document
        "/api/v1/consultant/runs/{run_id}/google-docs",
        "/api/v1/runs/{run_id}",
        "/api/v1/runs/{run_id}/events",
        "/api/v1/runs/{run_id}/cancel",
        "/api/v1/runs/{run_id}/figure",
        "/api/v1/runs/{run_id}/report.pdf",
        "/api/v1/evidence/{evidence_id}",
        "/api/v1/model/status",
        "/api/v1/transcriptions",
        # M8: private chat history
        "/api/v1/conversations",
        "/api/v1/conversations/search",
        "/api/v1/conversations/{conversation_id}",
        "/api/v1/documents/{document_id}/jobs/{job_id}",
        "/api/v1/documents",
        "/api/v1/documents/{document_id}",
        "/api/v1/documents/{document_id}/permissions",
        "/api/v1/documents/{document_id}/versions",
        "/api/v1/documents/{document_id}/reindex",
        "/api/v1/runs/{run_id}/citations/{citation_id}",
        "/api/v1/runs/{run_id}/citations/{citation_id}/file",
        # M4
        "/api/v1/tenant/settings",
        "/api/v1/admin/tenant/settings",
        "/api/v1/admin/users",
        "/api/v1/admin/users/{user_id}",
        "/api/v1/admin/users/{user_id}/roles",
        "/api/v1/admin/users/{user_id}/groups",
        "/api/v1/admin/roles",
        "/api/v1/admin/roles/{role_key}",
        "/api/v1/admin/groups",
        "/api/v1/admin/groups/{group_key}/links",
        "/api/v1/admin/documents",
        "/api/v1/admin/sources",
        "/api/v1/admin/sources/{source_id}",
        "/api/v1/admin/sources/{source_id}/sync",
        "/api/v1/admin/sources/{source_id}/runs/{run_id}",
        "/api/v1/admin/audit",
        # M5
        "/api/v1/admin/users/{user_id}/external-accounts",
        "/api/v1/local-folders",
        "/api/v1/local-folders/{source_id}",
        "/api/v1/local-folders/{source_id}/sharing",
        "/api/v1/local-folders/{source_id}/items",
        "/api/v1/local-folders/{source_id}/events",
        # M6
        "/api/v1/actions/recipients",
        "/api/v1/actions/email-drafts",
        "/api/v1/actions/email-drafts/{action_id}",
        "/api/v1/actions/email-drafts/{action_id}/attachment",
        "/api/v1/actions/email-drafts/{action_id}/approve",
        "/api/v1/actions/email-drafts/{action_id}/send",
        "/api/v1/actions/email-drafts/{action_id}/cancel",
        "/api/v1/actions/briefings",
        "/api/v1/actions/briefings/{schedule_id}",
        "/api/v1/actions/briefings/{schedule_id}/deactivate",
        "/api/v1/actions/briefings/{schedule_id}/activate",
        "/api/v1/actions/briefings/{schedule_id}/run",
        # ADR 0604: Google connection (no send route: Gmail only through the outbox)
        "/api/v1/connectors/google/status",
        "/api/v1/connectors/google/start",
        "/api/v1/connectors/google/disconnect",
        "/api/v1/connectors/google/drive/sync",
        "/api/v1/connectors/google/sheets/analyze",
        "/api/v1/connectors/google/calendar/drafts",
        "/api/v1/connectors/google/calendar/drafts/{draft_id}/approve",
        "/api/v1/connectors/google/calendar/drafts/{draft_id}/check",
        "/connectors/google/callback",
        # ADR 1001: consultant integrations (reads only; no generic passthrough route)
        "/api/v1/connectors/status",
        "/api/v1/connectors/{provider}/status",
        "/api/v1/connectors/{provider}/test",
        "/api/v1/connectors/{provider}/preview",
        "/api/v1/connectors/web_search/approvals",
        "/api/v1/connectors/{provider}/start",
        "/api/v1/connectors/{provider}/disconnect",
        "/api/v1/connectors/evidence/{evidence_id}",
        "/api/v1/connectors/google_docs/documents",
        "/api/v1/connectors/sources/{source_id}",
        "/api/v1/admin/integrations",
        "/api/v1/admin/integrations/policies",
        "/api/v1/admin/integrations/sources",
        "/api/v1/admin/integrations/{provider}/switch",
        "/api/v1/admin/integrations/sources/{source_id}",
        "/api/v1/admin/integrations/slack-mappings",
        "/api/v1/admin/integrations/slack-mappings/{user_id}",
        # Consultant PR 4: personal Jira 3LO (read-only scopes)
        "/api/v1/connectors/jira/site",
        "/connectors/jira/callback",
        "/api/v1/admin/integrations/jira-mappings",
        "/api/v1/admin/integrations/jira-mappings/{user_id}",
    }
    chat = generated["paths"]["/api/v1/chat"]["post"]["responses"]["200"]["content"]
    assert "text/event-stream" in chat
