"""Who may use which integration, on which objects (ADR 1001 permission matrix).

Every decision is made from the database *now*, inside the caller's tenant transaction:
never from the request body, the model, the browser or a request-time snapshot. The same
function runs before a read, between provider pages, after the read and before any
evidence is reopened, so a disabled switch, a removed role, a disconnect or a removed
source takes effect mid-run.

Layers, all required:

1. Tenant switch      the provider is in ``tenant_settings.enabled_connectors``
2. Active user        the user and tenant are active (re-read)
3. Operation          ``integration_policies`` enables the operation for one of the
                      user's current roles or groups (default: nobody)
4. Connection         the tenant connection, or the user's own binding, is ``connected``
5. Identity mapping   Slack: an administrator-verified member mapping exists. Jira: an
                      administrator-approved mapping names exactly the Atlassian account
                      the connection verified with ``/me``
6. Object allowlist   shared sources whose groups include the user, or the user's own
                      personal selections; a request may only narrow this set
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import Connection, text

from app.integrations.contracts import (
    OPERATION_PROVIDER,
    PROVIDER_SCOPE,
    SOURCE_KINDS,
    Operation,
    Provider,
    Scope,
)
from app.repositories.identity import load_groups, load_role_capabilities
from app.security.policy import Capability
from app.tenancy.config import load_settings


class Denied(Exception):
    """A layer failed. ``code`` is safe to show; it never names a restricted object."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True, slots=True)
class Principal:
    user_id: UUID
    active: bool
    role_keys: frozenset[str]
    group_keys: frozenset[str]
    tenant_config: bool  # tenant-wide tenant.config (operator)


@dataclass(frozen=True, slots=True)
class ConnectionRow:
    id: UUID
    provider: Provider
    owner_user_id: UUID | None
    state: str
    generation: int
    external_account: str | None
    external_identity: str | None
    metadata: dict[str, Any]
    fake: bool


@dataclass(frozen=True, slots=True)
class Grant:
    principal: Principal
    connection: ConnectionRow
    # external_ref -> (source_id, classification)
    sources: dict[str, tuple[UUID, str]]
    external_user_id: str | None = None

    @property
    def refs(self) -> frozenset[str]:
        return frozenset(self.sources)


def load_principal(conn: Connection, user_id: UUID) -> Principal:
    row = conn.execute(
        text(
            "SELECT u.status, t.status AS tenant_status FROM users u"
            " JOIN tenants t ON t.id = u.tenant_id WHERE u.id = :u"
        ),
        {"u": user_id},
    ).one_or_none()
    caps = load_role_capabilities(conn, user_id)
    active = row is not None and row.status == "active" and row.tenant_status == "active"
    return Principal(
        user_id=user_id,
        active=active,
        role_keys=frozenset(key for key, _, _ in caps),
        group_keys=frozenset(key for _, key in load_groups(conn, user_id)),
        tenant_config=active
        and any(c == Capability.TENANT_CONFIG.value and s is None for _, c, s in caps),
    )


_CONNECTION_BASE = (
    "SELECT id, provider, owner_user_id, state, generation, external_account,"
    " external_identity, metadata, fake FROM integration_connections WHERE provider = :p AND "
)
_CONNECTION_SQL = {
    (personal, lock): _CONNECTION_BASE
    + ("owner_user_id = :u" if personal else "owner_user_id IS NULL")
    + (" FOR UPDATE" if lock else "")
    for personal in (True, False)
    for lock in (True, False)
}


def load_connection(
    conn: Connection, provider: Provider, user_id: UUID, *, for_update: bool = False
) -> ConnectionRow | None:
    personal = PROVIDER_SCOPE[provider] is Scope.USER
    sql = _CONNECTION_SQL[(personal, for_update)]
    row = conn.execute(
        text(sql),
        {"p": provider.value, "u": user_id},
    ).one_or_none()
    if row is None:
        return None
    return ConnectionRow(
        row.id,
        Provider(row.provider),
        row.owner_user_id,
        row.state,
        int(row.generation),
        row.external_account,
        row.external_identity,
        dict(row.metadata or {}),
        bool(row.fake),
    )


def operation_allowed(conn: Connection, principal: Principal, operation: Operation) -> bool:
    row = conn.execute(
        text(
            "SELECT enabled, allowed_roles, allowed_groups FROM integration_policies"
            " WHERE operation = :o"
        ),
        {"o": operation.value},
    ).one_or_none()
    if row is None or not row.enabled:
        return False
    return bool(
        principal.role_keys & set(row.allowed_roles)
        or principal.group_keys & set(row.allowed_groups)
    )


def tenant_enabled(conn: Connection, provider: Provider) -> bool:
    return provider.value in load_settings(conn).enabled_connectors


def allowed_sources(
    conn: Connection, provider: Provider, principal: Principal
) -> dict[str, tuple[UUID, str]]:
    rows = conn.execute(
        text(
            "SELECT id, external_ref, classification FROM integration_sources"
            " WHERE provider = :p AND active"
            " AND (owner_user_id = :u OR (owner_user_id IS NULL AND provider <> 'google_docs'"
            " AND allowed_groups && :g))"
            " ORDER BY external_ref, owner_user_id NULLS LAST"
        ),
        {"p": provider.value, "u": principal.user_id, "g": sorted(principal.group_keys)},
    ).all()
    found: dict[str, tuple[UUID, str]] = {}
    for row in rows:
        found.setdefault(row.external_ref, (row.id, row.classification))
    return found


def authorize(
    conn: Connection,
    user_id: UUID,
    operation: Operation,
    source_ids: tuple[UUID, ...] = (),
) -> Grant:
    """All six layers for one read operation. Raises ``Denied``."""

    provider = OPERATION_PROVIDER[operation]
    if not tenant_enabled(conn, provider):
        raise Denied("disabled")
    principal = load_principal(conn, user_id)
    if not principal.active:
        raise Denied("inactive")
    if not operation_allowed(conn, principal, operation):
        raise Denied("operation_not_allowed")
    connection = load_connection(conn, provider, user_id)
    if connection is None or connection.state == "disconnected":
        raise Denied("setup_needed")
    if connection.state == "expired":
        raise Denied("expired")
    if connection.state != "connected":
        raise Denied("temporarily_unavailable")
    external_user = None
    if provider in (Provider.SLACK, Provider.JIRA):
        external_user = conn.execute(
            text(
                "SELECT external_user_id FROM integration_identity_mappings"
                " WHERE provider = :p AND user_id = :u"
            ),
            {"p": provider.value, "u": user_id},
        ).scalar_one_or_none()
        if external_user is None:
            raise Denied("identity_not_mapped")
        if provider is Provider.JIRA and external_user != connection.external_identity:
            raise Denied("identity_not_mapped")
    sources: dict[str, tuple[UUID, str]] = {}
    if SOURCE_KINDS[provider] is not None:
        sources = allowed_sources(conn, provider, principal)
        if source_ids:  # narrow only; any unknown or foreign ID denies the whole request
            wanted = set(source_ids)
            sources = {ref: v for ref, v in sources.items() if v[0] in wanted}
            if len({v[0] for v in sources.values()}) != len(wanted):
                raise Denied("source_not_allowed")
        if not sources:
            raise Denied("no_sources")
    return Grant(principal, connection, sources, external_user)


def same_grant(before: Grant, after: Grant) -> bool:
    """Whether a recheck still covers what the read used (generation and objects)."""

    return (
        before.connection.id == after.connection.id
        and before.connection.generation == after.connection.generation
        and before.refs <= after.refs
        and before.external_user_id == after.external_user_id
    )


# Providers whose access is decided remotely; their stored evidence needs a recent
# provider confirmation (``IntegrationService.reverify``) to be shown again.
REMOTE_ACCESS = frozenset({Provider.GOOGLE_DOCS, Provider.JIRA, Provider.SLACK})
REVERIFY_WINDOW = timedelta(minutes=5)


def evidence_still_allowed(
    conn: Connection, user_id: UUID, evidence_ids: list[str], now: Any
) -> str | None:
    """None when every stored connector evidence item is still this user's to see now;
    otherwise a short private reason. Database only (no provider call): used when a brief
    built from connector evidence is published, replayed or exported.

    Evidence from a remote-access provider also needs a provider confirmation within
    ``REVERIFY_WINDOW``: callers that show content run ``IntegrationService.reverify``
    first; every other path (and any failed or unreachable check) is refused."""

    wanted = sorted({str(i) for i in evidence_ids})
    if not wanted:
        return None
    rows = conn.execute(
        text(
            "SELECT id, provider, operation, connection_id, generation, source_id,"
            " expires_at, verified_at FROM integration_evidence"
            " WHERE id = ANY(CAST(:ids AS uuid[])) AND user_id = :u"
        ),
        {"ids": wanted, "u": user_id},
    ).all()
    if len(rows) != len(wanted):
        return "evidence_missing"
    grants: dict[str, Grant] = {}
    for row in rows:
        if row.expires_at <= now:
            return "evidence_expired"
        if Provider(row.provider) in REMOTE_ACCESS and row.verified_at < now - REVERIFY_WINDOW:
            return "needs_reverification"
        try:
            grant = grants.get(row.operation) or authorize(conn, user_id, Operation(row.operation))
        except Denied as exc:
            return exc.code
        grants[row.operation] = grant
        if (
            grant.connection.id != row.connection_id
            or grant.connection.generation != row.generation
        ):
            return "connection_changed"
        if row.source_id is not None and row.source_id not in {
            v[0] for v in grant.sources.values()
        }:
            return "source_removed"
    return None
