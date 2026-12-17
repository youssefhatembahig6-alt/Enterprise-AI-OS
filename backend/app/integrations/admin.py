"""Operator configuration for the integrations (ADR 1001). Tenant-wide ``tenant.config``
is required for everything here except a user's own Google Docs selections.

Roles and groups are named by key and must exist in the caller's tenant. Requests never
name a tenant: row-level security scopes every statement.
"""

from __future__ import annotations

import uuid
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Connection, text
from sqlalchemy.exc import IntegrityError

from app.integrations.contracts import (
    EXTERNAL_REF,
    OPERATION_PROVIDER,
    PROVIDER_OPERATIONS,
    SOURCE_KINDS,
    DocsReadRequest,
    Operation,
    Provider,
)
from app.integrations.policy import load_principal, operation_allowed, tenant_enabled
from app.integrations.service import IntegrationError, IntegrationService, denied
from app.repositories.audit import record_audit_event
from app.security.context import AccessContext
from app.tenancy.config import set_connector

Key = Field(pattern=r"^[a-z][a-z0-9_-]{0,62}$")


class IntegrationPolicyIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    operation: Operation
    enabled: bool
    allowed_roles: list[str] = Field(default_factory=list, max_length=20)
    allowed_groups: list[str] = Field(default_factory=list, max_length=20)


class IntegrationSwitchIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool


# Who may read when an operator first switches a provider on and no policy exists yet for
# an operation. Groups that do not exist in the tenant are skipped; an existing policy is
# never changed by the switch (turning a provider off keeps it for the next time).
DEFAULT_POLICY_GROUPS: dict[Operation, tuple[str, ...]] = {
    Operation.DOCS_READ: ("all-staff",),
    Operation.ODOO_SALES: ("finance-team", "sales-team", "executive-management-team"),
    Operation.ODOO_INVOICES: ("finance-team",),  # invoices stay finance-only
    Operation.JIRA_SEARCH: ("all-staff",),
    Operation.SLACK_HISTORY: ("all-staff",),
    Operation.WEB_SEARCH: ("all-staff",),
}


# Operations seeded switched off: public web search sends text outside the company and
# spends paid credit, so an operator enables its policy explicitly.
SEEDED_OFF: frozenset[Operation] = frozenset({Operation.WEB_SEARCH})


class IntegrationSourceIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    provider: Literal["odoo", "jira", "slack"]
    external_ref: str = Field(min_length=1, max_length=128)
    label: str = Field(min_length=1, max_length=120)
    classification: Literal["public", "internal", "confidential", "restricted"] = "internal"
    allowed_groups: list[str] = Field(min_length=1, max_length=20)


class SlackMappingIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    user_id: UUID
    external_user_id: str = Field(pattern=r"^[UW][A-Z0-9]{8,12}$")


class JiraMappingIn(BaseModel):
    """Approve one employee's Atlassian account (the ID ``/me`` verified at connect)."""

    model_config = ConfigDict(extra="forbid")
    user_id: UUID
    external_user_id: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9:_-]{5,127}$")


class DocumentSelectionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    document: str = Field(min_length=20, max_length=300)
    label: str = Field(min_length=1, max_length=120)


class IntegrationAdmin:
    def __init__(self, service: IntegrationService) -> None:
        self.service = service

    def _operator(self, conn: Connection, ctx: AccessContext) -> None:
        if not load_principal(conn, ctx.user_id).tenant_config:
            raise denied("forbidden")

    def _audit(
        self, conn: Connection, ctx: AccessContext, action: str, details: dict[str, Any]
    ) -> None:
        record_audit_event(
            conn,
            request_id=ctx.request_id,
            tenant_id=ctx.tenant_id,
            user_id=ctx.user_id,
            event_type="integration.admin",
            action=action,
            decision="allow",
            reason="updated",
            details=details,
        )

    @staticmethod
    def _keys_exist(conn: Connection, table: str, keys: list[str]) -> None:
        if not keys:
            return
        found = conn.execute(
            text(f"SELECT count(*) FROM {table} WHERE key = ANY(:k)"),  # noqa: S608 - fixed table
            {"k": sorted(set(keys))},
        ).scalar_one()
        if found != len(set(keys)):
            raise IntegrationError(422, "unknown_key", f"Unknown {table[:-1]} key.")

    # -- configuration overview ------------------------------------------------------

    def overview(self, ctx: AccessContext) -> dict[str, Any]:
        with self.service._tx(ctx) as conn:
            self._operator(conn, ctx)
            policies = conn.execute(
                text(
                    "SELECT provider, operation, enabled, allowed_roles, allowed_groups, version"
                    " FROM integration_policies ORDER BY operation"
                )
            ).all()
            sources = conn.execute(
                text(
                    "SELECT id, provider, object_kind, external_ref, label, classification,"
                    " allowed_groups FROM integration_sources"
                    " WHERE active AND owner_user_id IS NULL"
                    " ORDER BY provider, label"
                )
            ).all()
            mappings = conn.execute(
                text(
                    "SELECT m.provider, m.user_id, u.email, m.external_user_id, m.verified_at"
                    " FROM integration_identity_mappings m JOIN users u ON u.id = m.user_id"
                    " ORDER BY u.email"
                )
            ).all()
            # Connected Jira accounts that no approval names yet (or names differently).
            pending = conn.execute(
                text(
                    "SELECT c.owner_user_id, u.email, c.external_identity, c.external_account"
                    " FROM integration_connections c JOIN users u ON u.id = c.owner_user_id"
                    " LEFT JOIN integration_identity_mappings m ON m.provider = 'jira'"
                    " AND m.user_id = c.owner_user_id"
                    " WHERE c.provider = 'jira' AND c.state = 'connected'"
                    " AND c.external_identity IS NOT NULL"
                    " AND m.external_user_id IS DISTINCT FROM c.external_identity"
                    " ORDER BY u.email"
                )
            ).all()
        stored = {p.operation: p for p in policies}
        return {
            "policies": [
                {
                    "provider": provider.value,
                    "operation": op.value,
                    "enabled": bool(stored[op.value].enabled) if op.value in stored else False,
                    "allowed_roles": list(stored[op.value].allowed_roles)
                    if op.value in stored
                    else [],
                    "allowed_groups": list(stored[op.value].allowed_groups)
                    if op.value in stored
                    else [],
                }
                for provider, ops in PROVIDER_OPERATIONS.items()
                for op in ops
            ],
            "sources": [
                {
                    "source_id": str(s.id),
                    "provider": s.provider,
                    "object_kind": s.object_kind,
                    "external_ref": s.external_ref,
                    "label": s.label,
                    "classification": s.classification,
                    "allowed_groups": list(s.allowed_groups),
                }
                for s in sources
            ],
            **{
                f"{provider}_mappings": [
                    {
                        "user_id": str(m.user_id),
                        "email": m.email,
                        "external_user_id": m.external_user_id,
                        "verified_at": m.verified_at.isoformat(),
                    }
                    for m in mappings
                    if m.provider == provider
                ]
                for provider in ("slack", "jira")
            },
            "jira_pending": [
                {
                    "user_id": str(p.owner_user_id),
                    "email": p.email,
                    "external_user_id": p.external_identity,
                    "account": p.external_account,
                }
                for p in pending
            ],
            "configured": {p.value: self.service.configured(p) for p in Provider},
            "fake": self.service.fake,
        }

    # -- operations ------------------------------------------------------------------

    def set_policy(self, ctx: AccessContext, body: IntegrationPolicyIn) -> dict[str, Any]:
        with self.service._tx(ctx) as conn:
            self._operator(conn, ctx)
            self._keys_exist(conn, "roles", body.allowed_roles)
            self._keys_exist(conn, "groups", body.allowed_groups)
            conn.execute(
                text(
                    "INSERT INTO integration_policies (tenant_id, provider, operation, enabled,"
                    " allowed_roles, allowed_groups, updated_by)"
                    " VALUES (:t, :p, :o, :e, :r, :g, :u)"
                    " ON CONFLICT (tenant_id, operation) DO UPDATE SET enabled = EXCLUDED.enabled,"
                    " allowed_roles = EXCLUDED.allowed_roles,"
                    " allowed_groups = EXCLUDED.allowed_groups,"
                    " version = integration_policies.version + 1, updated_by = EXCLUDED.updated_by,"
                    " updated_at = now()"
                ),
                {
                    "t": ctx.tenant_id,
                    "p": OPERATION_PROVIDER[body.operation].value,
                    "o": body.operation.value,
                    "e": body.enabled,
                    "r": sorted(set(body.allowed_roles)),
                    "g": sorted(set(body.allowed_groups)),
                    "u": ctx.user_id,
                },
            )
            self._audit(
                conn,
                ctx,
                "integration.policy",
                {"operation": body.operation.value, "enabled": body.enabled},
            )
        return {"operation": body.operation.value, "enabled": body.enabled}

    def set_switch(
        self, ctx: AccessContext, provider: Provider, body: IntegrationSwitchIn
    ) -> dict[str, Any]:
        """Turn one provider on or off for the whole tenant (the card toggle).

        Off takes effect on the next policy check, including mid-run rechecks. On adds the
        tenant switch and, only for operations that have no policy yet, a default policy
        for the groups in ``DEFAULT_POLICY_GROUPS``."""

        seeded: list[str] = []
        with self.service._tx(ctx) as conn:
            self._operator(conn, ctx)
            # One statement on the locked settings row: concurrent switches of other
            # providers (or packs) are kept, and the last switch of this provider wins
            # with exactly the state its operator chose (never a toggle of a stale copy).
            set_connector(
                conn,
                tenant_id=ctx.tenant_id,
                connector=provider.value,
                enabled=body.enabled,
                updated_by=ctx.user_id,
            )
            if body.enabled:
                for op in PROVIDER_OPERATIONS[provider]:
                    groups = (
                        conn.execute(
                            text("SELECT key FROM groups WHERE key = ANY(:k) ORDER BY key"),
                            {"k": list(DEFAULT_POLICY_GROUPS[op])},
                        )
                        .scalars()
                        .all()
                    )
                    # Never changes an existing policy, an explicit denial included; a
                    # concurrent first switch-on seeds once (the other insert is a no-op).
                    inserted = conn.execute(
                        text(
                            "INSERT INTO integration_policies (tenant_id, provider, operation,"
                            " enabled, allowed_roles, allowed_groups, updated_by)"
                            " VALUES (:t, :p, :o, :e, '{}', :g, :u)"
                            " ON CONFLICT (tenant_id, operation) DO NOTHING RETURNING 1"
                        ),
                        {
                            "t": ctx.tenant_id,
                            "p": provider.value,
                            "o": op.value,
                            "e": op not in SEEDED_OFF,
                            "g": list(groups),
                            "u": ctx.user_id,
                        },
                    ).first()
                    if inserted is None:
                        continue
                    seeded.append(op.value)
            self._audit(
                conn,
                ctx,
                "integration.switch",
                {"provider": provider.value, "enabled": body.enabled, "seeded": seeded},
            )
        return {"provider": provider.value, "enabled": body.enabled, "seeded_policies": seeded}

    # -- shared sources --------------------------------------------------------------

    def add_source(self, ctx: AccessContext, body: IntegrationSourceIn) -> dict[str, Any]:
        provider = Provider(body.provider)
        if not EXTERNAL_REF[provider].fullmatch(body.external_ref):
            raise IntegrationError(422, "invalid_reference", "This reference is not valid here.")
        with self.service._tx(ctx) as conn:
            self._operator(conn, ctx)
            self._keys_exist(conn, "groups", body.allowed_groups)
            if provider is Provider.SLACK:
                active = conn.execute(
                    text(
                        "SELECT count(*) FROM integration_sources WHERE provider = 'slack'"
                        " AND active AND owner_user_id IS NULL"
                    )
                ).scalar_one()
                if active:
                    raise IntegrationError(
                        409, "one_channel_only", "Only one Slack channel can be allowed in v1."
                    )
            source_id = uuid.uuid4()
            try:
                # The count above answers the usual case; the partial unique index
                # (migration 0037) decides a concurrent add of another Slack channel.
                with conn.begin_nested():
                    conn.execute(
                        text(
                            "INSERT INTO integration_sources (id, tenant_id, provider, object_kind,"
                            " external_ref, label, classification, allowed_groups, created_by)"
                            " VALUES (:id, :t, :p, :k, :r, :l, :c, :g, :u)"
                        ),
                        {
                            "id": source_id,
                            "t": ctx.tenant_id,
                            "p": provider.value,
                            "k": SOURCE_KINDS[provider],
                            "r": body.external_ref,
                            "l": body.label,
                            "c": body.classification,
                            "g": sorted(set(body.allowed_groups)),
                            "u": ctx.user_id,
                        },
                    )
            except IntegrityError as exc:
                if provider is Provider.SLACK:
                    raise IntegrationError(
                        409, "one_channel_only", "Only one Slack channel can be allowed in v1."
                    ) from exc
                raise
            self._audit(conn, ctx, "integration.source_add", {"provider": provider.value})
        return {"source_id": str(source_id)}

    def remove_source(self, ctx: AccessContext, source_id: UUID) -> dict[str, Any]:
        with self.service._tx(ctx) as conn:
            principal = load_principal(conn, ctx.user_id)
            row = conn.execute(
                text("SELECT owner_user_id FROM integration_sources WHERE id = :id AND active"),
                {"id": source_id},
            ).one_or_none()
            # Personal selections: their owner only. Shared entries: operators only.
            if row is None or (
                row.owner_user_id != ctx.user_id
                if row.owner_user_id is not None
                else not principal.tenant_config
            ):
                raise IntegrationError(404, "not_found", "Not found.")
            conn.execute(
                text("UPDATE integration_sources SET active = false WHERE id = :id"),
                {"id": source_id},
            )
            self._audit(conn, ctx, "integration.source_remove", {"source_id": str(source_id)})
        return {"removed": True}

    # -- personal Google Docs selections ---------------------------------------------

    def select_document(self, ctx: AccessContext, body: DocumentSelectionIn) -> dict[str, Any]:
        """Add one document the caller chose to their own allowlist. The ID is extracted
        from a canonical link; the link is never fetched."""

        document = DocsReadRequest(document=body.document).document
        with self.service._tx(ctx) as conn:
            if not tenant_enabled(conn, Provider.GOOGLE_DOCS):
                raise denied("disabled")
            if not operation_allowed(conn, load_principal(conn, ctx.user_id), Operation.DOCS_READ):
                raise denied("operation_not_allowed")
            existing = conn.execute(
                text(
                    "SELECT id FROM integration_sources WHERE provider = 'google_docs' AND active"
                    " AND owner_user_id = :u AND external_ref = :r"
                ),
                {"u": ctx.user_id, "r": document},
            ).scalar_one_or_none()
            if existing is not None:
                return {"source_id": str(existing)}
            count = conn.execute(
                text(
                    "SELECT count(*) FROM integration_sources WHERE provider = 'google_docs'"
                    " AND active AND owner_user_id = :u"
                ),
                {"u": ctx.user_id},
            ).scalar_one()
            if count >= 25:
                raise IntegrationError(409, "too_many", "Remove a document before adding another.")
            source_id = uuid.uuid4()
            conn.execute(
                text(
                    "INSERT INTO integration_sources (id, tenant_id, provider, object_kind,"
                    " external_ref, label, owner_user_id, created_by)"
                    " VALUES (:id, :t, 'google_docs', 'document', :r, :l, :u, :u)"
                ),
                {
                    "id": source_id,
                    "t": ctx.tenant_id,
                    "r": document,
                    "l": body.label,
                    "u": ctx.user_id,
                },
            )
        return {"source_id": str(source_id)}

    def my_documents(self, ctx: AccessContext) -> list[dict[str, Any]]:
        with self.service._tx(ctx) as conn:
            rows = conn.execute(
                text(
                    "SELECT id, external_ref, label FROM integration_sources WHERE active"
                    " AND provider = 'google_docs' AND owner_user_id = :u ORDER BY label"
                ),
                {"u": ctx.user_id},
            ).all()
        return [
            {"source_id": str(r.id), "document": r.external_ref, "label": r.label} for r in rows
        ]

    # -- Slack identity mappings -----------------------------------------------------

    def map_identity(
        self, ctx: AccessContext, body: SlackMappingIn | JiraMappingIn, provider: str = "slack"
    ) -> dict[str, Any]:
        with self.service._tx(ctx) as conn:
            self._operator(conn, ctx)
            exists = conn.execute(
                text("SELECT 1 FROM users WHERE id = :u"), {"u": body.user_id}
            ).first()
            if exists is None:
                raise IntegrationError(404, "not_found", "Not found.")
            conn.execute(
                text(
                    "DELETE FROM integration_identity_mappings WHERE provider = :p"
                    " AND (user_id = :u OR external_user_id = :x)"
                ),
                {"p": provider, "u": body.user_id, "x": body.external_user_id},
            )
            conn.execute(
                text(
                    "INSERT INTO integration_identity_mappings (tenant_id, provider, user_id,"
                    " external_user_id, verified_by) VALUES (:t, :p, :u, :x, :v)"
                ),
                {
                    "p": provider,
                    "t": ctx.tenant_id,
                    "u": body.user_id,
                    "x": body.external_user_id,
                    "v": ctx.user_id,
                },
            )
            self._audit(conn, ctx, "integration.mapping_set", {"provider": provider})
        return {"mapped": True}

    def unmap_identity(
        self, ctx: AccessContext, user_id: UUID, provider: str = "slack"
    ) -> dict[str, Any]:
        with self.service._tx(ctx) as conn:
            self._operator(conn, ctx)
            conn.execute(
                text(
                    "DELETE FROM integration_identity_mappings WHERE provider = :p AND user_id = :u"
                ),
                {"p": provider, "u": user_id},
            )
            self._audit(conn, ctx, "integration.mapping_remove", {"provider": provider})
        return {"mapped": False}
