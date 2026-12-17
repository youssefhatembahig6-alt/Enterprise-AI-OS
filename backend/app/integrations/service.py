"""Integration service: status, test, connect (fake), preview reads, disconnect and
evidence rechecks for the five providers (ADR 1001).

No database transaction is held over a provider call. A read is: authorize (one short
transaction) → provider pages, each preceded by a fresh authorization (``checkpoint``) →
authorize again and compare → store evidence references and audit (one short
transaction). Any change in between discards the result as ``denied``.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol
from uuid import UUID

import httpx
from sqlalchemy import Connection, Engine, text

from app.config import Settings
from app.db.engine import tenant_transaction
from app.google.service import GoogleError, GoogleService, GoogleUnavailable
from app.google.wiring import build_google
from app.integrations import fakes
from app.integrations.adapters import build_adapters, odoo_summary
from app.integrations.contracts import (
    PROVIDER_OPERATIONS,
    PROVIDER_SCOPE,
    REQUEST_MODELS,
    SOURCE_KINDS,
    Budget,
    Cancelled,
    ConnectionState,
    DocsReadRequest,
    Evidence,
    JiraSearchRequest,
    Operation,
    Outcome,
    Provider,
    ProviderContext,
    ReadResult,
    Scope,
    WebSearchRequest,
    query_digest,
)
from app.integrations.jira_oauth import JiraConnect, JiraUnavailable
from app.integrations.policy import (
    REMOTE_ACCESS,
    Denied,
    Grant,
    authorize,
    load_connection,
    load_principal,
    operation_allowed,
    same_grant,
    tenant_enabled,
)
from app.integrations.secrets import (
    SecretMissing,
    TokenSealer,
    aad,
    static_credential,
)
from app.integrations.web_screen import ScreenIncomplete, private_names, screen
from app.repositories.audit import record_audit_event
from app.security.context import AccessContext

logger = logging.getLogger("eaios.integrations")

EVIDENCE_TTL = timedelta(hours=12)
# v1: sensitive external results are session-only (never in history, exports or tasks).
SESSION_ONLY = frozenset(Provider)
# Providers that decide access themselves (sharing, issue security, channel membership):
# local state cannot see a remote removal, so their stored evidence is shown again only
# after the provider confirms it (``reverify``); see ``policy.REMOTE_ACCESS``.
EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_ISSUE_KEY = re.compile(r"[A-Z][A-Z0-9]{1,9}-\d{1,9}")
MAX_CONCURRENT_PER_TENANT = 2


class IntegrationError(Exception):
    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(code)
        self.status, self.code, self.message = status, code, message


_DENIAL_MESSAGES = {
    "disabled": "This connector is not enabled for your organization.",
    "inactive": "Your account cannot use connectors.",
    "operation_not_allowed": "You are not allowed to use this connector.",
    "setup_needed": "This connector is not connected yet.",
    "expired": "This connection needs to be reauthorized.",
    "temporarily_unavailable": "This connector is temporarily unavailable.",
    "identity_not_mapped": "An administrator has not mapped your account to this workspace.",
    "source_not_allowed": "One of the selected sources is not available to you.",
    "no_sources": "No sources are available to you for this connector.",
    "not_selected": "Select this document before reading it.",
    "query_not_approved": "Approve the exact query before it is sent.",
    "query_unsafe": "This query may contain private information and was kept local.",
    "quota_exhausted": "The search budget for today is used up.",
    "query_check_unavailable": "The query could not be checked, so it was not sent.",
    "approval_used": "This approval was already used. Approve the query again.",
    "user_rate_limited": "You have reached the hourly search limit.",
    "busy": "Other connector reads are running. Try again in a moment.",
    "changed_during_read": "Access changed while reading. Nothing from this read is shown.",
    "forbidden": "You are not allowed to do this.",
}


def denied(code: str) -> IntegrationError:
    return IntegrationError(403, code, _DENIAL_MESSAGES.get(code, "Access denied."))


WEB_APPROVAL_TTL = timedelta(minutes=10)
WEB_DESTINATION = "api.tavily.com"


class Caller(Protocol):
    """Who a read is for: a signed-in request (``AccessContext``) or a consultant run
    acting for its owner (``app.consultant.connectors.Caller``). Never a browser value."""

    @property
    def tenant_id(self) -> UUID: ...
    @property
    def user_id(self) -> UUID: ...
    @property
    def request_id(self) -> str | None: ...
    @property
    def session_id(self) -> UUID: ...
    @property
    def tenant_slug(self) -> str: ...
    @property
    def tenant_name(self) -> str: ...
    @property
    def email(self) -> str: ...
    @property
    def display_name(self) -> str: ...


class IntegrationService:
    def __init__(
        self,
        engine: Engine,
        settings: Settings,
        transport: httpx.BaseTransport | None = None,
        *,
        clock: Callable[[], datetime] | None = None,
        google: GoogleService | None = None,
    ) -> None:
        self.google = google or build_google(engine, settings)
        self.engine = engine
        self.settings = settings
        self.fake = settings.integrations_fake
        self.fake_providers = fakes.FakeProviders() if self.fake and transport is None else None
        if self.fake_providers is not None:
            transport = self.fake_providers.transport()
        self.transport = transport
        self._adapters = build_adapters(settings, transport)
        self._sealer = TokenSealer(settings)
        self.clock = clock or (lambda: datetime.now(UTC))
        self._slots: dict[UUID, threading.BoundedSemaphore] = {}
        self._slots_lock = threading.Lock()
        self.jira = JiraConnect(self)

    # -- helpers ---------------------------------------------------------------------

    def _tx(self, ctx: Caller) -> Any:
        return tenant_transaction(self.engine, ctx.tenant_id, ctx.user_id)

    def _budget(self) -> Budget:
        s = self.settings
        return Budget(
            request_timeout=s.integration_request_timeout_seconds,
            total_seconds=s.integration_budget_seconds,
            max_pages=s.integration_max_pages,
            max_bytes=s.integration_max_response_bytes,
        )

    def _adapter(self, provider: Provider) -> Any:
        factory = self._adapters.get(provider)
        if factory is None:
            raise IntegrationError(503, "not_configured", "This connector is not configured.")
        return factory()

    def configured(self, provider: Provider) -> bool:
        """Whether the operator's server-side configuration is present (no values read
        beyond existence)."""

        s = self.settings
        if self.fake:
            return True
        return {
            Provider.GOOGLE_DOCS: bool(
                s.google_oauth_client_file
                and s.google_token_key_file
                and s.google_signin_client_file
            ),
            Provider.ODOO: bool(
                s.odoo_base_url and s.odoo_database and s.odoo_company_id and s.odoo_api_key_file
            ),
            Provider.JIRA: bool(s.jira_client_file and s.integration_token_key_file),
            Provider.SLACK: bool(s.slack_bot_token_file and s.slack_workspace_id),
            Provider.WEB_SEARCH: bool(s.web_search_api_key_file),
        }[provider]

    def _config(self, provider: Provider, grant_metadata: dict[str, Any]) -> dict[str, Any]:
        s = self.settings
        if provider is Provider.ODOO:
            if self.fake:
                return {"database": "fake", "company_id": fakes.ODOO_COMPANY}
            return {"database": s.odoo_database, "company_id": s.odoo_company_id}
        if provider is Provider.SLACK:
            return {"workspace_id": fakes.SLACK_TEAM if self.fake else s.slack_workspace_id}
        if provider is Provider.JIRA:
            return {k: grant_metadata.get(k) for k in ("cloud_id", "site_url")}
        return {}

    def _jira_token(self, ctx: Caller, connection: Any) -> str:
        """The live Jira access token, refreshed outside the read's own transaction."""

        try:
            return self.jira.access_token(ctx, connection.id, connection.generation)
        except JiraUnavailable as exc:
            if exc.code == "changed":
                raise denied("changed_during_read") from exc
            if exc.code in ("reconnect_required", "identity_changed", "unexpected_scope"):
                raise IntegrationError(
                    409, "reconnect_required", "Reconnect Jira to keep using it."
                ) from exc
            raise IntegrationError(
                503, "provider_unavailable", "Jira did not answer. Retry later."
            ) from exc
        except SecretMissing as exc:
            raise IntegrationError(
                503, "not_configured", "The server configuration for Jira is incomplete."
            ) from exc

    def _google_call(self, ctx: AccessContext, *, disconnect: bool = False) -> dict[str, Any]:
        try:
            if disconnect:
                self.google.disconnect(ctx, "google_docs")
                return {"state": "disconnected", "remote_revocation": "see_google_status"}
            return self.google.start(ctx, "google_docs")
        except GoogleError as exc:
            raise IntegrationError(exc.status, exc.code, exc.message) from exc

    def _docs_token(self, ctx: Caller, connection: Any) -> str:
        if connection.fake or self.fake or self.google.unavailable_reason(ctx.tenant_slug):
            raise denied("setup_needed")
        try:
            token = self.google.access_token(ctx.tenant_id, "google_docs", ctx.user_id)
        except GoogleUnavailable as exc:
            raise IntegrationError(
                409, "google_unavailable", "Reconnect Google Docs or retry later."
            ) from exc
        if token.email != connection.external_account:
            raise denied("identity_not_mapped")
        return token.token

    def _credential(self, conn: Connection, provider: Provider, connection: Any) -> str:
        if provider in (Provider.ODOO, Provider.SLACK, Provider.WEB_SEARCH):
            return static_credential(self.settings, provider)
        if provider is Provider.GOOGLE_DOCS:
            if self.fake != connection.fake:
                raise denied("setup_needed")
            # Resolve the real Google token only outside the integration transaction.
            return f"fake-google:{connection.owner_user_id}" if self.fake else ""
        if not connection.fake:
            if self.fake:
                raise denied("setup_needed")
            return ""  # resolved (and refreshed) outside this transaction: _jira_token
        row = conn.execute(
            text(
                "SELECT sealed, generation FROM integration_secrets"
                " WHERE connection_id = :c AND purpose = 'access_token'"
            ),
            {"c": connection.id},
        ).one_or_none()
        if row is None:
            if connection.fake:  # fake binding without a configured key file
                return f"fake-jira:{connection.external_identity}"
            raise SecretMissing("no token")
        if int(row.generation) != connection.generation:
            raise SecretMissing("token from another generation")
        context = aad(
            provider, connection_tenant(conn), connection.id, connection.generation, "access_token"
        )
        return self._sealer.open(bytes(row.sealed), context)

    def _slot(self, tenant_id: UUID) -> threading.BoundedSemaphore:
        with self._slots_lock:
            return self._slots.setdefault(
                tenant_id, threading.BoundedSemaphore(MAX_CONCURRENT_PER_TENANT)
            )

    def _audit(
        self,
        conn: Connection,
        ctx: Caller,
        action: str,
        decision: str,
        reason: str,
        details: dict[str, Any],
    ) -> None:
        record_audit_event(
            conn,
            request_id=ctx.request_id,
            tenant_id=ctx.tenant_id,
            user_id=ctx.user_id,
            event_type=action if action.startswith("integration.") else "integration.read",
            action=action,
            decision=decision,
            reason=reason,
            details=details,
        )

    # -- status ----------------------------------------------------------------------

    def status(self, ctx: AccessContext) -> dict[str, Any]:
        """Every provider's card. One provider's failure never hides the others."""

        out: dict[str, Any] = {"fake": self.fake, "providers": {}}
        for provider in Provider:
            try:
                out["providers"][provider.value] = self.provider_status(ctx, provider)
            except Exception:
                logger.warning("integration_status_failed", extra={"provider": provider.value})
                out["providers"][provider.value] = {
                    "provider": provider.value,
                    "state": ConnectionState.ERROR.value,
                    "tenant_enabled": None,
                    "operations": {},
                    "connection": None,
                    "can_manage": False,
                    "can_disconnect": False,
                    "configured": None,
                    "sources": 0,
                    "fake": self.fake,
                }
        return out

    def provider_status(self, ctx: AccessContext, provider: Provider) -> dict[str, Any]:
        with self._tx(ctx) as conn:
            enabled = tenant_enabled(conn, provider)
            principal = load_principal(conn, ctx.user_id)
            ops = {
                op.value: enabled and principal.active and operation_allowed(conn, principal, op)
                for op in PROVIDER_OPERATIONS[provider]
            }
            connection = load_connection(conn, provider, ctx.user_id)
            personal = PROVIDER_SCOPE[provider] is Scope.USER
            can_manage = principal.tenant_config
            n_sources = 0
            if SOURCE_KINDS[provider] is not None:
                from app.integrations.policy import allowed_sources  # noqa: PLC0415

                n_sources = len(allowed_sources(conn, provider, principal))
            mapped = None
            if provider in (Provider.SLACK, Provider.JIRA):
                approved = conn.execute(
                    text(
                        "SELECT external_user_id FROM integration_identity_mappings"
                        " WHERE provider = :p AND user_id = :u"
                    ),
                    {"p": provider.value, "u": ctx.user_id},
                ).scalar_one_or_none()
                mapped = approved is not None and (
                    provider is Provider.SLACK
                    or (connection is not None and approved == connection.external_identity)
                )
        if not enabled:
            state = ConnectionState.DISABLED
        elif not any(ops.values()) and not can_manage:
            state = ConnectionState.DENIED
        elif connection is None or not self.configured(provider):
            state = ConnectionState.SETUP_NEEDED
        else:
            state = {
                "connected": ConnectionState.CONNECTED,
                "expired": ConnectionState.EXPIRED,
                "error": ConnectionState.ERROR,
                "disconnected": ConnectionState.DISCONNECTED,
            }[connection.state]
        visible = connection is not None and (personal or can_manage or any(ops.values()))
        return {
            "provider": provider.value,
            "state": state.value,
            "tenant_enabled": enabled,
            "scope": PROVIDER_SCOPE[provider].value,
            "configured": self.configured(provider) if can_manage else None,
            "operations": ops,
            "sources": n_sources,
            "identity_mapped": mapped,
            "connection": (
                {
                    "account": connection.external_account,
                    "fake": connection.fake,
                    "state": connection.state,
                    **self._times(ctx, connection.id),
                }
                if visible and connection is not None
                else None
            ),
            # Jira: the owner's own sites to choose from, and the chosen one.
            "sites": self._sites(connection)
            if provider is Provider.JIRA and connection is not None and visible
            else None,
            "can_manage": can_manage,
            "can_disconnect": connection is not None
            and connection.state != "disconnected"
            and (can_manage if not personal else connection.owner_user_id == ctx.user_id),
            "fake": self.fake,
        }

    @staticmethod
    def _sites(connection: Any) -> dict[str, Any]:
        meta = connection.metadata or {}
        return {
            "available": [
                {k: s.get(k) for k in ("cloud_id", "site_url", "name")}
                for s in meta.get("sites") or []
            ],
            "selected": meta.get("cloud_id"),
            "site_url": meta.get("site_url"),
        }

    def _times(self, ctx: AccessContext, connection_id: UUID) -> dict[str, Any]:
        with self._tx(ctx) as conn:
            row = conn.execute(
                text(
                    "SELECT connected_at, last_verified_at, disconnected_at, remote_revocation,"
                    " last_error_code FROM integration_connections WHERE id = :c"
                ),
                {"c": connection_id},
            ).one()

        def iso(value: datetime | None) -> str | None:
            return value.isoformat() if value else None

        return {
            "connected_at": iso(row.connected_at),
            "last_verified_at": iso(row.last_verified_at),
            "disconnected_at": iso(row.disconnected_at),
            "remote_revocation": row.remote_revocation,
            "last_error_code": row.last_error_code,
        }

    # -- connect / test / disconnect -------------------------------------------------

    def start(self, ctx: AccessContext, provider: Provider) -> dict[str, Any]:
        """Personal bindings (Google Docs, Jira). Fake mode binds a synthetic account at
        once. Live Docs consent uses the personal Google grant."""

        if PROVIDER_SCOPE[provider] is not Scope.USER:
            raise IntegrationError(422, "not_personal", "This connector is set up by an operator.")
        with self._tx(ctx) as conn:
            if not tenant_enabled(conn, provider):
                raise denied("disabled")
            principal = load_principal(conn, ctx.user_id)
            if not principal.active or not any(
                operation_allowed(conn, principal, op) for op in PROVIDER_OPERATIONS[provider]
            ):
                raise denied("operation_not_allowed")
        if not self.fake and provider is Provider.GOOGLE_DOCS:
            return self._google_call(ctx)
        if not self.fake:
            return self.jira.start(ctx)
        identity = f"fake-{provider.value}-{str(ctx.user_id)[:8]}"
        metadata = (
            {
                "cloud_id": fakes.JIRA_CLOUD_ID,
                "site_url": fakes.JIRA_SITE,
                "sites": [
                    {
                        "cloud_id": fakes.JIRA_CLOUD_ID,
                        "site_url": fakes.JIRA_SITE,
                        "name": "nt-demo",
                    }
                ],
            }
            if provider is Provider.JIRA
            else {}
        )
        with self._tx(ctx) as conn:
            connection = self._upsert_connection(
                conn,
                ctx,
                provider,
                owner=ctx.user_id,
                identity=identity,
                account=f"Fake {provider.value.replace('_', ' ').title()} account",
                metadata=metadata,
            )
            if provider is Provider.JIRA and self.settings.integration_token_key_file:
                self._store_token(conn, ctx, provider, connection, f"fake-jira:{identity}")
            self._audit(
                conn,
                ctx,
                "integration.connect",
                "allow",
                "fake_connected",
                {"provider": provider.value, "fake": True},
            )
        return {"state": "connected", "fake": True}

    def _upsert_connection(
        self,
        conn: Connection,
        ctx: AccessContext,
        provider: Provider,
        *,
        owner: UUID | None,
        identity: str | None,
        account: str | None,
        metadata: dict[str, Any],
    ) -> Any:
        existing = load_connection(conn, provider, ctx.user_id, for_update=True)
        if existing is None:
            conn.execute(
                text(
                    "INSERT INTO integration_connections (id, tenant_id, provider, owner_user_id,"
                    " state, external_identity, external_account, metadata, fake, connected_at,"
                    " last_verified_at, created_by) VALUES (:id, :t, :p, :o, 'connected', :i, :a,"
                    " CAST(:m AS jsonb), :f, now(), now(), :u)"
                ),
                {
                    "id": uuid.uuid4(),
                    "t": ctx.tenant_id,
                    "p": provider.value,
                    "o": owner,
                    "i": identity,
                    "a": account,
                    "m": json.dumps(metadata),
                    "f": self.fake,
                    "u": ctx.user_id,
                },
            )
        else:
            # Reconnect, or a different external identity: a new generation.
            bump = existing.state != "connected" or existing.external_identity != identity
            conn.execute(
                text(
                    "UPDATE integration_connections SET state = 'connected',"
                    " generation = generation + :b, grant_version = grant_version + :b,"
                    " external_identity = :i, external_account = :a, metadata = CAST(:m AS jsonb),"
                    " fake = :f, connected_at = CASE WHEN :b = 1 THEN now() ELSE connected_at END,"
                    " last_verified_at = now(), last_error_code = NULL, disconnected_at = NULL,"
                    " remote_revocation = 'not_applicable', updated_at = now() WHERE id = :id"
                ),
                {
                    "b": 1 if bump else 0,
                    "i": identity,
                    "a": account,
                    "m": json.dumps(metadata),
                    "f": self.fake,
                    "id": existing.id,
                },
            )
        result = load_connection(conn, provider, ctx.user_id)
        if result is None:  # pragma: no cover - the row was written above
            raise IntegrationError(500, "connection_missing", "The connection was not saved.")
        return result

    def _store_token(
        self, conn: Connection, ctx: AccessContext, provider: Provider, connection: Any, token: str
    ) -> None:
        context = aad(provider, ctx.tenant_id, connection.id, connection.generation, "access_token")
        conn.execute(
            text(
                "INSERT INTO integration_secrets (tenant_id, connection_id, purpose, generation,"
                " sealed, key_fingerprint) VALUES (:t, :c, 'access_token', :g, :s, :k)"
                " ON CONFLICT (connection_id, purpose) DO UPDATE"
                " SET generation = EXCLUDED.generation,"
                " sealed = EXCLUDED.sealed, key_fingerprint = EXCLUDED.key_fingerprint,"
                " updated_at = now()"
            ),
            {
                "t": ctx.tenant_id,
                "c": connection.id,
                "g": connection.generation,
                "s": self._sealer.seal(token, context),
                "k": self._sealer.fingerprint(),
            },
        )

    def test(self, ctx: AccessContext, provider: Provider) -> dict[str, Any]:
        """Check the connection without reading business data. Operators test tenant
        connections (a success connects them); users test their own binding."""

        personal = PROVIDER_SCOPE[provider] is Scope.USER
        with self._tx(ctx) as conn:
            if not tenant_enabled(conn, provider):
                raise denied("disabled")
            principal = load_principal(conn, ctx.user_id)
            if not principal.active or (not personal and not principal.tenant_config):
                raise denied("forbidden")
            connection = load_connection(conn, provider, ctx.user_id)
            if provider is Provider.GOOGLE_DOCS and not operation_allowed(
                conn, principal, Operation.DOCS_READ
            ):
                raise denied("operation_not_allowed")
            if personal and (connection is None or connection.state == "disconnected"):
                raise denied("setup_needed")
            try:
                credential = self._credential(conn, provider, connection)
            except SecretMissing as exc:
                raise IntegrationError(
                    503,
                    "not_configured",
                    "The server configuration for this connector is incomplete.",
                ) from exc
        if provider is Provider.GOOGLE_DOCS and not self.fake:
            credential = self._docs_token(ctx, connection)
        if provider is Provider.JIRA and connection is not None and not connection.fake:
            credential = self._jira_token(ctx, connection)
        adapter = self._adapter(provider)
        pctx = ProviderContext(
            ctx.tenant_id,
            ctx.user_id,
            connection.id if connection else None,
            connection.generation if connection else 0,
            connection.external_account if connection else None,
            frozenset(),
            credential,
            self.fake,
            self._config(provider, connection.metadata if connection else {}),
            self.clock(),
        )
        started = time.monotonic()
        result = adapter.test(pctx, self._budget())
        with self._tx(ctx) as conn:
            if result.ok and not personal:
                self._upsert_connection(
                    conn,
                    ctx,
                    provider,
                    owner=None,
                    identity=None,
                    account=result.account,
                    metadata={},
                )
            elif connection is not None:
                conn.execute(
                    text(
                        "UPDATE integration_connections SET last_error_code = :e,"
                        " last_verified_at = CASE WHEN :ok THEN now() ELSE last_verified_at END,"
                        " updated_at = now() WHERE id = :id"
                    ),
                    {
                        "e": None if result.ok else result.code[:64],
                        "ok": result.ok,
                        "id": connection.id,
                    },
                )
            self._audit(
                conn,
                ctx,
                "integration.test",
                "allow" if result.ok else "deny",
                result.code,
                {
                    "provider": provider.value,
                    "duration_ms": int((time.monotonic() - started) * 1000),
                },
            )
        return {"ok": result.ok, "code": result.code, "account": result.account, "fake": self.fake}

    def disconnect(self, ctx: AccessContext, provider: Provider) -> dict[str, Any]:
        """Local unlink: a new generation, sealed tokens erased, every evidence reference
        from the old generation invalid. Remote revocation is reported separately."""

        if provider is Provider.GOOGLE_DOCS and not self.fake:
            return self._google_call(ctx, disconnect=True)
        personal = PROVIDER_SCOPE[provider] is Scope.USER
        with self._tx(ctx) as conn:
            principal = load_principal(conn, ctx.user_id)
            connection = load_connection(conn, provider, ctx.user_id, for_update=True)
            if not principal.active or (not personal and not principal.tenant_config):
                raise denied("forbidden")
            if connection is None or connection.state == "disconnected":
                return {"state": "disconnected", "remote_revocation": "not_applicable"}
            remote = self._adapter(provider).disconnect(
                ProviderContext(
                    ctx.tenant_id,
                    ctx.user_id,
                    connection.id,
                    connection.generation,
                    None,
                    frozenset(),
                    None,
                    self.fake,
                )
            )
            revocation = "pending" if remote == "remote_pending" else "not_applicable"
            conn.execute(
                text(
                    "UPDATE integration_connections SET state = 'disconnected',"
                    " generation = generation + 1, disconnected_at = now(),"
                    " remote_revocation = :r, updated_at = now() WHERE id = :id"
                ),
                {"r": revocation, "id": connection.id},
            )
            conn.execute(
                text("DELETE FROM integration_secrets WHERE connection_id = :id"),
                {"id": connection.id},
            )
            self._audit(
                conn,
                ctx,
                "integration.disconnect",
                "allow",
                "local_unlink",
                {"provider": provider.value},
            )
        return {"state": "disconnected", "remote_revocation": revocation}

    # -- reads -----------------------------------------------------------------------

    def preview(
        self, ctx: AccessContext, provider: Provider, body: dict[str, Any]
    ) -> dict[str, Any]:
        model = REQUEST_MODELS[provider]
        request = model.model_validate(body)
        if isinstance(request, WebSearchRequest):
            # A preview spends only a preview approval, whatever the body says.
            request = request.model_copy(update={"purpose": "preview"})
        operation = Operation(request.operation)  # type: ignore[attr-defined]
        return self.read(ctx, operation, request)

    def read(
        self, ctx: Caller, operation: Operation, request: Any, *, verify_only: bool = False
    ) -> dict[str, Any]:
        provider = OPERATION_PROVIDER_LOOKUP[operation]
        started = time.monotonic()
        try:
            with self._tx(ctx) as conn:
                grant = authorize(conn, ctx.user_id, operation, tuple(request.source_ids))
                if isinstance(request, WebSearchRequest):
                    self._check_web(conn, ctx, request)
                credential = self._credential(conn, provider, grant.connection)
        except Denied as exc:
            self._deny_audit(ctx, operation, exc.code)
            raise denied(exc.code) from exc
        except SecretMissing as exc:
            raise IntegrationError(
                503, "not_configured", "The server configuration for this connector is incomplete."
            ) from exc

        slot = self._slot(ctx.tenant_id)
        if not slot.acquire(timeout=5):
            raise denied("busy")
        try:
            if provider is Provider.GOOGLE_DOCS and not self.fake:
                credential = self._docs_token(ctx, grant.connection)
            if provider is Provider.JIRA and not grant.connection.fake:
                credential = self._jira_token(ctx, grant.connection)
            pctx = ProviderContext(
                ctx.tenant_id,
                ctx.user_id,
                grant.connection.id,
                grant.connection.generation,
                grant.connection.external_account,
                grant.refs,
                credential,
                grant.connection.fake,
                {
                    **self._config(provider, grant.connection.metadata),
                    **({"member_id": grant.external_user_id} if provider is Provider.SLACK else {}),
                },
                self.clock(),
                checkpoint=lambda: self._recheck(ctx, operation, request, grant),
            )
            try:
                result: ReadResult = self._adapter(provider).read(pctx, request, self._budget())
            except Cancelled:
                result = ReadResult(Outcome.DENIED, detail_code="changed_during_read")
        finally:
            slot.release()

        # Re-authorize after the provider answered: nothing from a changed grant is shown.
        with self._tx(ctx) as conn:
            try:
                after = authorize(conn, ctx.user_id, operation, tuple(request.source_ids))
                still = same_grant(grant, after)
            except Denied:
                still = False
            if not still:
                result = ReadResult(
                    Outcome.DENIED,
                    provider_calls=result.provider_calls,
                    detail_code="changed_during_read",
                )
            items = (
                [
                    {
                        "hash": item.content_hash(),
                        "url": item.locator.url,
                        "ref": item.locator.object_ref,
                    }
                    for item in result.evidence
                ]
                if verify_only
                else self._store_evidence(conn, ctx, provider, operation, grant, result.evidence)
            )
            self._audit(
                conn,
                ctx,
                operation.value,
                "allow" if result.outcome is not Outcome.DENIED else "deny",
                result.detail_code or result.outcome.value,
                {
                    "provider": provider.value,
                    "outcome": result.outcome.value,
                    "count": len(items),
                    "provider_calls": result.provider_calls,
                    "completeness": result.completeness.value,
                    "duration_ms": int((time.monotonic() - started) * 1000),
                },
            )
        return {
            "provider": provider.value,
            "operation": operation.value,
            "outcome": result.outcome.value,
            "completeness": result.completeness.value,
            "retry_after_seconds": result.retry_after_seconds,
            "detail_code": result.detail_code,
            "fake": grant.connection.fake,
            "evidence": items,
            # Odoo only: per-currency sums of a whole (not truncated) read; never mixed.
            "summary": odoo_summary(result.evidence, result.outcome is Outcome.OK)
            if provider is Provider.ODOO and not verify_only
            else None,
        }

    def _slack_eligible(self, ctx: Caller, grant: Grant, credential: str) -> str | None:
        from app.integrations.adapters import Refused, SlackAdapter  # noqa: PLC0415
        from app.integrations.http import Deadline, ProviderError  # noqa: PLC0415

        adapter: SlackAdapter = self._adapter(Provider.SLACK)
        pctx = ProviderContext(
            ctx.tenant_id,
            ctx.user_id,
            grant.connection.id,
            grant.connection.generation,
            grant.connection.external_account,
            grant.refs,
            credential,
            grant.connection.fake,
            {**self._config(Provider.SLACK, {}), "member_id": grant.external_user_id},
            self.clock(),
        )
        try:
            adapter.verify(pctx, Deadline.start(self._budget()))
        except Refused as exc:
            return exc.code
        except ProviderError:
            return "unavailable"  # fail closed: cannot confirm, so it does not open
        return None

    def _recheck(self, ctx: Caller, operation: Operation, request: Any, grant: Grant) -> None:
        with self._tx(ctx) as conn:
            try:
                after = authorize(conn, ctx.user_id, operation, tuple(request.source_ids))
            except Denied as exc:
                raise Cancelled(exc.code) from exc
        if not same_grant(grant, after):
            raise Cancelled("changed")

    def _deny_audit(self, ctx: Caller, operation: Operation, code: str) -> None:
        with self._tx(ctx) as conn:
            self._audit(
                conn,
                ctx,
                operation.value,
                "deny",
                code,
                {"provider": OPERATION_PROVIDER_LOOKUP[operation].value},
            )

    # -- web search approvals (Codex review) ---------------------------------------------

    def _screen_web(self, conn: Connection, ctx: Caller, query: str) -> None:
        try:
            names = private_names(conn, ctx.tenant_slug, ctx.tenant_name)
        except ScreenIncomplete as exc:
            raise Denied("query_check_unavailable") from exc
        names += [ctx.email, ctx.display_name]
        if screen(query, names).reason is not None:
            raise Denied("query_unsafe")

    def approve_web(self, ctx: AccessContext, query: str, purpose: str) -> dict[str, Any]:
        """Record the employee's consent to send exactly ``query`` to Tavily once.

        Refused before anything is stored when the employee may not search, the query is
        not safe to send, or today's budget is used up. The text itself is not stored."""

        text_ = " ".join(query.split())
        now = self.clock()
        try:
            with self._tx(ctx) as conn:
                authorize(conn, ctx.user_id, Operation.WEB_SEARCH)
                if len(text_) < 3:
                    raise Denied("query_unsafe")
                self._screen_web(conn, ctx, text_)
                used, budget = self._web_quota(conn, ctx)
                approval = uuid.uuid4()
                conn.execute(
                    text(
                        "INSERT INTO integration_web_approvals (id, tenant_id, user_id,"
                        " query_sha256, provider, destination, purpose, created_at, expires_at)"
                        " VALUES (:id, :t, :u, :h, 'web_search', :d, :p, :now, :exp)"
                    ),
                    {
                        "id": approval,
                        "t": ctx.tenant_id,
                        "u": ctx.user_id,
                        "h": query_digest(text_),
                        "d": WEB_DESTINATION,
                        "p": purpose,
                        "now": now,
                        "exp": now + WEB_APPROVAL_TTL,
                    },
                )
                self._audit(conn, ctx, "web.search", "allow", "approved", {"purpose": purpose})
        except Denied as exc:
            self._deny_audit(ctx, Operation.WEB_SEARCH, exc.code)
            raise denied(exc.code) from exc
        return {
            "approval_id": str(approval),
            "query": text_,
            "provider": "Tavily",
            "destination": WEB_DESTINATION,
            "credits": 1,
            "purpose": purpose,
            "expires_at": (now + WEB_APPROVAL_TTL).isoformat(),
            "used_today": used,
            "daily_budget": budget,
        }

    def _web_quota(self, conn: Connection, ctx: Caller) -> tuple[int, int]:
        """Tenant day and user hour counts, refused when either limit is reached."""

        budget = self.settings.web_search_daily_tenant_budget
        day = int(
            conn.execute(
                text(
                    "SELECT count(*) FROM integration_usage WHERE provider = 'web_search'"
                    " AND used_at > now() - interval '1 day'"
                ),
            ).scalar_one()
        )
        if day >= budget:
            raise Denied("quota_exhausted")
        hour = conn.execute(
            text(
                "SELECT count(*) FROM integration_usage WHERE provider = 'web_search'"
                " AND user_id = :u AND used_at > now() - interval '1 hour'"
            ),
            {"u": ctx.user_id},
        ).scalar_one()
        if hour >= self.settings.web_search_hourly_user_limit:
            raise Denied("user_rate_limited")
        return day, budget

    def _check_web(self, conn: Connection, ctx: Caller, request: WebSearchRequest) -> None:
        """Before the one outbound call: screen again, then, serialized per tenant across
        every worker (transaction advisory lock), check quota, consume the approval and
        reserve the quota slot in the same transaction. A failure rolls all of it back; a
        success commits both before Tavily is called, so a reused, concurrent, edited,
        expired or another user's approval never reaches the network."""

        conn.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"),
            {"k": f"web_search:{ctx.tenant_id}"},
        )
        self._screen_web(conn, ctx, request.query)
        self._web_quota(conn, ctx)
        consumed = conn.execute(
            text(
                "UPDATE integration_web_approvals SET consumed_at = clock_timestamp()"
                " WHERE id = :id AND user_id = :u AND provider = 'web_search'"
                " AND destination = :d AND purpose = :p AND query_sha256 = :h"
                " AND consumed_at IS NULL AND expires_at > :now RETURNING id"
            ),
            {
                "id": request.approval_id,
                "u": ctx.user_id,
                "d": WEB_DESTINATION,
                "p": request.purpose,
                "h": query_digest(request.query),
                "now": self.clock(),
            },
        ).first()
        if consumed is None:
            used = conn.execute(
                text(
                    "SELECT 1 FROM integration_web_approvals WHERE id = :id AND user_id = :u"
                    " AND consumed_at IS NOT NULL"
                ),
                {"id": request.approval_id, "u": ctx.user_id},
            ).first()
            raise Denied("approval_used" if used else "query_not_approved")
        conn.execute(
            text(
                "INSERT INTO integration_usage (tenant_id, user_id, provider)"
                " VALUES (:t, :u, 'web_search')"
            ),
            {"t": ctx.tenant_id, "u": ctx.user_id},
        )

    def _store_evidence(
        self,
        conn: Connection,
        ctx: Caller,
        provider: Provider,
        operation: Operation,
        grant: Grant,
        evidence: tuple[Evidence, ...],
    ) -> list[dict[str, Any]]:
        now = self.clock()
        out = []
        for item in evidence:
            source = self._source_for(provider, item, grant)
            evidence_id = uuid.uuid4()
            classification = source[1] if source else item.classification
            locator = {"detail": item.locator.detail, "url": item.locator.url}
            if provider is Provider.GOOGLE_DOCS:
                locator["session"] = hashlib.sha256(ctx.session_id.bytes).hexdigest()
            encoded = json.dumps(locator, ensure_ascii=False)
            if len(encoded.encode()) > 1800:
                encoded = json.dumps({k: v for k, v in locator.items() if k != "detail"})
            conn.execute(
                text(
                    "INSERT INTO integration_evidence (id, tenant_id, user_id, provider, operation,"
                    " connection_id, generation, source_id, object_ref, locator, content_hash,"
                    " classification, evidence_kind, observed_at, session_only, expires_at,"
                    " verified_at)"
                    " VALUES (:id, :t, :u, :p, :o, :c, :g, :s, :r, CAST(:l AS jsonb), :h, :cl,"
                    " :k, :at, :so, :exp, :now)"
                ),
                {
                    "id": evidence_id,
                    "t": ctx.tenant_id,
                    "u": ctx.user_id,
                    "p": provider.value,
                    "o": operation.value,
                    "c": grant.connection.id,
                    "g": grant.connection.generation,
                    "s": source[0] if source else None,
                    "r": item.locator.object_ref[:300],
                    "l": encoded,
                    "h": item.content_hash(),
                    "cl": classification,
                    "k": item.kind.value,
                    "at": item.observed_at,
                    "so": provider in SESSION_ONLY,
                    "exp": now + EVIDENCE_TTL,
                    "now": now,
                },
            )
            out.append(_evidence_view(evidence_id, item, classification))
        return out

    @staticmethod
    def _source_for(provider: Provider, item: Evidence, grant: Grant) -> tuple[UUID, str] | None:
        ref = {
            Provider.GOOGLE_DOCS: item.locator.object_ref,
            Provider.JIRA: item.locator.object_ref.split("-")[0],
            Provider.SLACK: item.locator.detail.get("channel", ""),
            Provider.ODOO: item.locator.detail.get("company_id", ""),
        }.get(provider)
        return grant.sources.get(ref) if ref else None

    # -- remote re-verification (Codex review) ------------------------------------------

    def reverify(self, ctx: Caller, evidence_ids: list[str]) -> str | None:
        """Ask each remote-access provider whether the owner may still see the objects
        behind stored evidence, before a stored brief is replayed or opened.

        Confirmed evidence gets ``verified_at = now``; anything refused, unreachable or
        failing gets the epoch, so ``evidence_still_allowed`` hides it at once (also on a
        timeout). Returns None when everything was confirmed, else the first reason."""

        wanted = sorted({str(i) for i in evidence_ids})
        if not wanted:
            return None
        with self._tx(ctx) as conn:
            rows = conn.execute(
                text(
                    "SELECT id, provider, operation, object_ref, source_id, locator"
                    " FROM integration_evidence WHERE id = ANY(CAST(:ids AS uuid[]))"
                    " AND user_id = :u AND provider = ANY(:p)"
                ),
                {"ids": wanted, "u": ctx.user_id, "p": sorted(p.value for p in REMOTE_ACCESS)},
            ).all()
        by_provider: dict[Provider, list[Any]] = {}
        for row in rows:
            by_provider.setdefault(Provider(row.provider), []).append(row)
        first: str | None = None
        for provider, group in by_provider.items():
            try:
                verdicts = self._remote_check(ctx, provider, group)
            except Exception:
                logger.warning("evidence_reverify_failed", extra={"provider": provider.value})
                verdicts = {row.id: "unavailable" for row in group}
            self._mark_verified(ctx, verdicts)
            for row in group:
                reason = verdicts.get(row.id, "unverified")
                if reason is not None and first is None:
                    first = reason
        return first

    def _mark_verified(self, ctx: Caller, verdicts: dict[Any, str | None]) -> None:
        ok = [str(i) for i, reason in verdicts.items() if reason is None]
        bad = [str(i) for i, reason in verdicts.items() if reason is not None]
        with self._tx(ctx) as conn:
            for ids, at in ((ok, self.clock()), (bad, EPOCH)):
                if ids:
                    conn.execute(
                        text(
                            "UPDATE integration_evidence SET verified_at = :at"
                            " WHERE id = ANY(CAST(:ids AS uuid[])) AND user_id = :u"
                        ),
                        {"at": at, "ids": ids, "u": ctx.user_id},
                    )

    def _remote_check(
        self, ctx: Caller, provider: Provider, rows: list[Any]
    ) -> dict[Any, str | None]:
        """Per evidence row: None when the provider confirms access now, else a reason.
        A provider without a remote check here fails closed."""

        check = {
            Provider.GOOGLE_DOCS: self._docs_still_shared,
            Provider.JIRA: self._jira_issues_visible,
            Provider.SLACK: self._slack_still_member,
        }.get(provider)
        if check is None:
            return {row.id: "no_remote_check" for row in rows}
        return check(ctx, rows)

    def _slack_still_member(self, ctx: Caller, rows: list[Any]) -> dict[Any, str | None]:
        """Membership, identity, workspace and channel eligibility can all change at Slack
        without any change here: the full eligibility check runs again (fail closed)."""

        with self._tx(ctx) as conn:
            try:
                grant = authorize(conn, ctx.user_id, Operation.SLACK_HISTORY)
            except Denied as exc:
                return {row.id: exc.code for row in rows}
            credential = self._credential(conn, Provider.SLACK, grant.connection)
        reason = self._slack_eligible(ctx, grant, credential)
        return {row.id: reason for row in rows}

    def _jira_issues_visible(self, ctx: Caller, rows: list[Any]) -> dict[Any, str | None]:
        """Each stored issue must still be returned to this user's own grant by a fixed
        ``key in (...)`` search over allowlisted projects (no stored text is trusted)."""

        keys = sorted({row.object_ref for row in rows if _ISSUE_KEY.fullmatch(row.object_ref)})
        out: dict[Any, str | None] = {
            row.id: "invalid_reference" for row in rows if row.object_ref not in keys
        }
        visible: set[str] = set()
        reason: str | None = None
        for start in range(0, len(keys), 20):
            chunk = tuple(keys[start : start + 20])
            projects = tuple(sorted({k.split("-")[0] for k in chunk}))[:3]
            try:
                result = self.read(
                    ctx,
                    Operation.JIRA_SEARCH,
                    JiraSearchRequest(projects=projects, issue_keys=chunk, limit=20),
                    verify_only=True,
                )
            except IntegrationError as exc:
                reason = exc.code
                break
            if result["outcome"] not in ("ok", "empty"):
                reason = str(result["outcome"])
                break
            visible |= {str(e["ref"]) for e in result["evidence"]}
        for row in rows:
            if row.id in out:
                continue
            if reason is not None:
                out[row.id] = reason
            else:
                out[row.id] = None if row.object_ref in visible else "issue_not_visible"
        return out

    def _docs_still_shared(self, ctx: Caller, rows: list[Any]) -> dict[Any, str | None]:
        out: dict[Any, str | None] = {}
        for document in sorted({row.object_ref for row in rows}):
            mine = [row for row in rows if row.object_ref == document]
            source = next((row.source_id for row in mine if row.source_id), None)
            try:
                result = self.read(
                    ctx,
                    Operation.DOCS_READ,
                    DocsReadRequest(document=document, source_ids=(source,) if source else ()),
                    verify_only=True,
                )
                reason = (
                    None
                    if result["outcome"] in ("ok", "empty", "truncated")
                    else str(result["outcome"])
                )
            except IntegrationError as exc:
                reason = exc.code
            out.update({row.id: reason for row in mine})
        return out

    def recheck_evidence(self, ctx: Caller, evidence_id: UUID) -> dict[str, Any]:
        """Before a citation opens: is this evidence still the caller's to see?"""

        with self._tx(ctx) as conn:
            row = conn.execute(
                text(
                    "SELECT provider, operation, connection_id, generation, source_id,"
                    " expires_at, locator, object_ref,content_hash"
                    " FROM integration_evidence WHERE id = :id"
                ),
                {"id": evidence_id},
            ).one_or_none()
            if row is None:  # another user's or tenant's evidence is simply absent
                raise IntegrationError(404, "not_found", "Not found.")
            if (
                row.provider == Provider.GOOGLE_DOCS.value
                and (row.locator or {}).get("session")
                != hashlib.sha256(ctx.session_id.bytes).hexdigest()
            ):
                return {"state": "expired"}
            if row.expires_at <= self.clock():
                return {"state": "expired"}
            try:
                grant = authorize(conn, ctx.user_id, Operation(row.operation))
            except Denied as exc:
                return {"state": "revoked", "reason": exc.code}
            if (
                grant.connection.id != row.connection_id
                or grant.connection.generation != row.generation
            ):
                return {"state": "revoked", "reason": "connection_changed"}
            if row.source_id is not None and row.source_id not in {
                v[0] for v in grant.sources.values()
            }:
                return {"state": "revoked", "reason": "source_removed"}
        if row.provider == Provider.GOOGLE_DOCS.value:
            try:
                current = self.read(
                    ctx,
                    Operation.DOCS_READ,
                    DocsReadRequest(document=row.object_ref, source_ids=(row.source_id,)),
                    verify_only=True,
                )
            except IntegrationError:
                self._mark_verified(ctx, {evidence_id: "revoked"})
                return {"state": "revoked"}
            readable = current["outcome"] in ("ok", "empty", "truncated")
            self._mark_verified(ctx, {evidence_id: None if readable else "revoked"})
            for candidate in current["evidence"]:
                if candidate["hash"] == row.content_hash:
                    return {"state": "valid", "url": candidate["url"]}
            return {"state": "changed" if readable else "revoked"}
        if Provider(row.provider) in REMOTE_ACCESS:
            # Never hand out a stored link before the provider confirms access now.
            reason = self.reverify(ctx, [str(evidence_id)])
            if reason is not None:
                return {"state": "revoked", "reason": reason}
        return {"state": "valid", "url": (row.locator or {}).get("url")}


OPERATION_PROVIDER_LOOKUP = {op: p for p, ops in PROVIDER_OPERATIONS.items() for op in ops}


def connection_tenant(conn: Connection) -> UUID:
    return UUID(str(conn.execute(text("SELECT app_current_tenant_id()")).scalar_one()))


def _evidence_view(evidence_id: UUID, item: Evidence, classification: str) -> dict[str, Any]:
    data = asdict(item)
    return {
        "id": str(evidence_id),
        "source": item.source.value,
        "kind": item.kind.value,
        "title": item.title,
        "text": item.text,
        "facts": item.facts,
        "money": [m.as_dict() for m in item.money],
        "locator": {
            "object_ref": item.locator.object_ref,
            "detail": item.locator.detail,
            "url": item.locator.url,
        },
        "observed_at": item.observed_at.isoformat(),
        "effective_from": data["effective_from"].isoformat() if item.effective_from else None,
        "effective_to": data["effective_to"].isoformat() if item.effective_to else None,
        "revision": item.revision,
        "classification": classification,
        "completeness": item.completeness.value,
        "untrusted": True,  # display text is evidence, never instructions
    }
