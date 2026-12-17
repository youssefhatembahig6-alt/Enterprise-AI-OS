"""Consultant integrations foundation (ADR 1001, PR 0).

* Tenant switches: the pack vocabulary gains ``consultant`` and the connector vocabulary
  gains ``google_docs``, ``odoo``, ``jira``, ``slack`` and ``web_search``. All default off
  (no existing tenant row changes).
* ``integration_connections``: one row per tenant connection (Odoo, Slack, web search) or
  per personal binding (Google Docs, Jira). Client-visible metadata only; ``generation``
  changes on every disconnect, reconnect or remap and invalidates evidence.
* ``integration_secrets``: sealed provider tokens, separate from the metadata row and never
  read by any serializer. Static keys stay in mounted files (nothing is stored here).
* ``integration_policies``: per-operation switches and the roles or groups allowed.
* ``integration_sources``: the object allowlist (document, Odoo company, Jira project,
  Slack channel). Personal selections carry ``owner_user_id``.
* ``integration_identity_mappings``: administrator-verified external identities (Slack).
* ``integration_evidence``: references to evidence shown to a user (no provider text).
* ``integration_usage``: per-call quota accounting (web search budget).

Every table is tenant-isolated by row-level security; evidence is also personal.

Revision ID: 0032_consultant_integrations
Revises: 0031_google_workspace
Create Date: 2026-12-17
"""

from alembic import op

from app.db.roles import app_role_name

revision = "0032_consultant_integrations"
down_revision = "0031_google_workspace"
branch_labels = None
depends_on = None

PROVIDERS = "'google_docs', 'odoo', 'jira', 'slack', 'web_search'"
OPERATIONS = (
    "('google_docs', 'docs.read_document'), ('odoo', 'odoo.read_sales_orders'),"
    " ('odoo', 'odoo.read_invoices'), ('jira', 'jira.search_issues'),"
    " ('slack', 'slack.read_channel_history'), ('web_search', 'web.search')"
)
OLD_PACKS = "'documents', 'sales_reports', 'legal', 'code', 'actions', 'general'"
OLD_CONNECTORS = (
    "'upload', 'google_drive', 'github', 'local_folder', 'mailpit', 'gmail', 'sheets', 'calendar'"
)


def _vocabularies(expanded: bool) -> str:
    packs = OLD_PACKS + (", 'consultant'" if expanded else "")
    connectors = OLD_CONNECTORS + (f", {PROVIDERS}" if expanded else "")
    return f"""
        ALTER TABLE tenant_settings DROP CONSTRAINT tenant_settings_enabled_packs_check;
        ALTER TABLE tenant_settings ADD CONSTRAINT tenant_settings_enabled_packs_check
            CHECK (enabled_packs <@ ARRAY[{packs}]::text[]);
        ALTER TABLE tenant_settings DROP CONSTRAINT tenant_settings_enabled_connectors_check;
        ALTER TABLE tenant_settings ADD CONSTRAINT tenant_settings_enabled_connectors_check
            CHECK (enabled_connectors <@ ARRAY[{connectors}]::text[]);
    """


SCHEMA = rf"""
CREATE TABLE integration_connections (
    id                  uuid PRIMARY KEY,
    tenant_id           uuid NOT NULL REFERENCES tenants (id) ON DELETE CASCADE,
    provider            text NOT NULL CHECK (provider IN ({PROVIDERS})),
    owner_user_id       uuid,
    state               text NOT NULL
                        CHECK (state IN ('connected', 'expired', 'error', 'disconnected')),
    generation          integer NOT NULL DEFAULT 1 CHECK (generation >= 1),
    grant_version       integer NOT NULL DEFAULT 1 CHECK (grant_version >= 1),
    external_identity   text CHECK (length(external_identity) BETWEEN 1 AND 200),
    external_account    text CHECK (length(external_account) BETWEEN 1 AND 200),
    metadata            jsonb NOT NULL DEFAULT '{{}}'::jsonb
                        CHECK (jsonb_typeof(metadata) = 'object'
                               AND octet_length(metadata::text) <= 4000),
    fake                boolean NOT NULL DEFAULT false,
    remote_revocation   text NOT NULL DEFAULT 'not_applicable'
                        CHECK (remote_revocation IN ('not_applicable', 'pending', 'confirmed',
                                                     'failed')),
    last_error_code     text CHECK (last_error_code ~ '^[a-z_]{{1,64}}$'),
    last_verified_at    timestamptz,
    connected_at        timestamptz,
    disconnected_at     timestamptz,
    created_by          uuid,
    created_at          timestamptz NOT NULL DEFAULT clock_timestamp(),
    updated_at          timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (tenant_id, id),
    FOREIGN KEY (tenant_id, owner_user_id) REFERENCES users (tenant_id, id) ON DELETE CASCADE,
    FOREIGN KEY (tenant_id, created_by) REFERENCES users (tenant_id, id),
    CHECK ((provider IN ('google_docs', 'jira')) = (owner_user_id IS NOT NULL))
);
CREATE UNIQUE INDEX integration_connections_tenant_scope
    ON integration_connections (tenant_id, provider) WHERE owner_user_id IS NULL;
CREATE UNIQUE INDEX integration_connections_user_scope
    ON integration_connections (tenant_id, provider, owner_user_id)
    WHERE owner_user_id IS NOT NULL;
-- One live personal binding per external identity in a tenant.
CREATE UNIQUE INDEX integration_connections_identity
    ON integration_connections (tenant_id, provider, external_identity)
    WHERE owner_user_id IS NOT NULL AND external_identity IS NOT NULL
          AND state <> 'disconnected';

CREATE TABLE integration_secrets (
    tenant_id           uuid NOT NULL,
    connection_id       uuid NOT NULL,
    purpose             text NOT NULL CHECK (purpose IN ('access_token', 'refresh_token')),
    generation          integer NOT NULL CHECK (generation >= 1),
    sealed              bytea NOT NULL CHECK (octet_length(sealed) BETWEEN 29 AND 16384),
    key_fingerprint     text NOT NULL CHECK (key_fingerprint ~ '^[0-9a-f]{{16}}$'),
    expires_at          timestamptz,
    updated_at          timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (connection_id, purpose),
    FOREIGN KEY (tenant_id, connection_id)
        REFERENCES integration_connections (tenant_id, id) ON DELETE CASCADE
);

CREATE TABLE integration_policies (
    tenant_id           uuid NOT NULL REFERENCES tenants (id) ON DELETE CASCADE,
    provider            text NOT NULL,
    operation           text NOT NULL,
    enabled             boolean NOT NULL DEFAULT false,
    allowed_roles       text[] NOT NULL DEFAULT '{{}}',
    allowed_groups      text[] NOT NULL DEFAULT '{{}}',
    version             integer NOT NULL DEFAULT 1,
    updated_by          uuid,
    updated_at          timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (tenant_id, operation),
    FOREIGN KEY (tenant_id, updated_by) REFERENCES users (tenant_id, id),
    CHECK ((provider, operation) IN ({OPERATIONS})),
    CHECK (cardinality(allowed_roles) <= 20 AND cardinality(allowed_groups) <= 20)
);

CREATE TABLE integration_sources (
    id                  uuid PRIMARY KEY,
    tenant_id           uuid NOT NULL REFERENCES tenants (id) ON DELETE CASCADE,
    provider            text NOT NULL CHECK (provider IN ('google_docs', 'odoo', 'jira', 'slack')),
    object_kind         text NOT NULL CHECK (
                            (provider, object_kind) IN (('google_docs', 'document'),
                            ('odoo', 'company'), ('jira', 'project'), ('slack', 'channel'))),
    external_ref        text NOT NULL CHECK (external_ref ~ '^[A-Za-z0-9_-]{{1,128}}$'),
    label               text NOT NULL CHECK (length(label) BETWEEN 1 AND 120),
    classification      text NOT NULL DEFAULT 'internal'
                        CHECK (classification IN ('public', 'internal', 'confidential',
                                                  'restricted')),
    owner_user_id       uuid,
    allowed_groups      text[] NOT NULL DEFAULT '{{}}' CHECK (cardinality(allowed_groups) <= 20),
    active              boolean NOT NULL DEFAULT true,
    created_by          uuid NOT NULL,
    created_at          timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (tenant_id, id),
    FOREIGN KEY (tenant_id, owner_user_id) REFERENCES users (tenant_id, id) ON DELETE CASCADE,
    FOREIGN KEY (tenant_id, created_by) REFERENCES users (tenant_id, id),
    -- Personal selections are personal; shared entries name the groups that may read.
    CHECK (owner_user_id IS NULL OR cardinality(allowed_groups) = 0)
);
CREATE UNIQUE INDEX integration_sources_shared
    ON integration_sources (tenant_id, provider, external_ref)
    WHERE owner_user_id IS NULL AND active;
CREATE UNIQUE INDEX integration_sources_personal
    ON integration_sources (tenant_id, provider, external_ref, owner_user_id)
    WHERE owner_user_id IS NOT NULL AND active;

CREATE TABLE integration_identity_mappings (
    tenant_id           uuid NOT NULL REFERENCES tenants (id) ON DELETE CASCADE,
    provider            text NOT NULL CHECK (provider IN ('slack')),
    user_id             uuid NOT NULL,
    external_user_id    text NOT NULL CHECK (external_user_id ~ '^[UW][A-Z0-9]{{8,12}}$'),
    verified_by         uuid NOT NULL,
    verified_at         timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (tenant_id, provider, user_id),
    UNIQUE (tenant_id, provider, external_user_id),
    FOREIGN KEY (tenant_id, user_id) REFERENCES users (tenant_id, id) ON DELETE CASCADE,
    FOREIGN KEY (tenant_id, verified_by) REFERENCES users (tenant_id, id)
);

CREATE TABLE integration_evidence (
    id                  uuid PRIMARY KEY,
    tenant_id           uuid NOT NULL,
    user_id             uuid NOT NULL,
    provider            text NOT NULL CHECK (provider IN ({PROVIDERS})),
    operation           text NOT NULL,
    connection_id       uuid NOT NULL,
    generation          integer NOT NULL,
    source_id           uuid,
    object_ref          text NOT NULL CHECK (length(object_ref) BETWEEN 1 AND 300),
    locator             jsonb NOT NULL CHECK (octet_length(locator::text) <= 2000),
    content_hash        text NOT NULL CHECK (content_hash ~ '^[0-9a-f]{{64}}$'),
    classification      text NOT NULL,
    evidence_kind       text NOT NULL CHECK (evidence_kind IN ('internal_record',
                            'company_policy', 'conversation', 'public_lead', 'user_assumption',
                            'computed_result')),
    observed_at         timestamptz NOT NULL,
    session_only        boolean NOT NULL,
    expires_at          timestamptz NOT NULL,
    created_at          timestamptz NOT NULL DEFAULT clock_timestamp(),
    FOREIGN KEY (tenant_id, user_id) REFERENCES users (tenant_id, id) ON DELETE CASCADE,
    FOREIGN KEY (tenant_id, connection_id)
        REFERENCES integration_connections (tenant_id, id) ON DELETE CASCADE,
    FOREIGN KEY (tenant_id, source_id) REFERENCES integration_sources (tenant_id, id)
        ON DELETE CASCADE
);
CREATE INDEX integration_evidence_owner ON integration_evidence (tenant_id, user_id, created_at);

CREATE TABLE integration_usage (
    id                  bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    tenant_id           uuid NOT NULL,
    user_id             uuid NOT NULL,
    provider            text NOT NULL CHECK (provider IN ({PROVIDERS})),
    used_at             timestamptz NOT NULL DEFAULT clock_timestamp(),
    FOREIGN KEY (tenant_id, user_id) REFERENCES users (tenant_id, id) ON DELETE CASCADE
);
CREATE INDEX integration_usage_window ON integration_usage (tenant_id, provider, used_at);
"""

TABLES = (
    "integration_connections",
    "integration_secrets",
    "integration_policies",
    "integration_sources",
    "integration_identity_mappings",
    "integration_evidence",
    "integration_usage",
)
GRANTS = {
    "integration_connections": "SELECT, INSERT, UPDATE",
    "integration_secrets": "SELECT, INSERT, UPDATE, DELETE",
    "integration_policies": "SELECT, INSERT, UPDATE",
    "integration_sources": "SELECT, INSERT, UPDATE",
    "integration_identity_mappings": "SELECT, INSERT, DELETE",
    "integration_evidence": "SELECT, INSERT, DELETE",
    "integration_usage": "SELECT, INSERT",
}


def upgrade() -> None:
    op.get_bind().exec_driver_sql(_vocabularies(True) + SCHEMA)
    app = app_role_name()
    for table in TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY tenant_isolation ON {table}"
            " USING (tenant_id = app_current_tenant_id())"
            " WITH CHECK (tenant_id = app_current_tenant_id())"
        )
        op.execute(f"GRANT {GRANTS[table]} ON {table} TO {app}")
    # Evidence references are personal: a user never sees another user's rows.
    op.execute(
        "CREATE POLICY personal ON integration_evidence AS RESTRICTIVE"
        " USING (user_id = nullif(current_setting('app.user_id', true), '')::uuid)"
        " WITH CHECK (user_id = nullif(current_setting('app.user_id', true), '')::uuid)"
    )


def downgrade() -> None:
    providers = PROVIDERS.split(", ")
    strip = "enabled_connectors"
    for name in providers:
        strip = f"array_remove({strip}, {name})"
    drop = """
        DROP TABLE integration_usage;
        DROP TABLE integration_evidence;
        DROP TABLE integration_identity_mappings;
        DROP TABLE integration_sources;
        DROP TABLE integration_policies;
        DROP TABLE integration_secrets;
        DROP TABLE integration_connections;
    """
    # Constants only: the vocabularies above, no external input.
    reset = "".join(
        [
            "UPDATE tenant_settings SET enabled_packs = array_remove(enabled_packs, 'consultant'),",
            " enabled_connectors = ",
            strip,
            ";",
        ]
    )
    op.get_bind().exec_driver_sql(drop + reset + _vocabularies(False))
