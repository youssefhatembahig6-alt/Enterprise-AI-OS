"""Google OAuth connection, OAuth-backed Drive sources, Drive-only runs and Gmail delivery.

Design: docs/adr/0604-google-oauth-drive-and-gmail.md.

* ``google_connections``: one Google identity per tenant (verified subject and email,
  authorizing app user, granted scopes, per-service switches, a ``generation`` that
  changes on every disconnect or account replacement, and the AES-GCM sealed refresh
  token). Changes to the switches, status or generation raise the policy epoch.
* ``google_oauth_requests``: short-lived, one-use authorization requests (only the
  state's SHA-256 is stored; the PKCE verifier and nonce are sealed).
  ``google_oauth_request_lookup`` finds a pending request's tenant for the
  unauthenticated callback; every other read and write runs under tenant RLS.
* ``connector_sources``: ``auth_mode`` (operator | google_oauth), the connection
  generation that last verified the source, and a ``content_filter`` (pdf_only for
  OAuth demo sources). Existing sources keep ``operator`` and ``all``.
* ``report_runs.source_scope``: company (default) or drive (Drive-only questions).
* ``email_draft_versions``: provider, sender address and connection generation of a
  Gmail draft (NULL for Mailpit, whose hashes are unchanged).
* ``email_outbox``: provider (existing rows stay ``mailpit``), Gmail message id and
  acceptance time.
* The tenant connector vocabulary gains ``gmail``.

Revision ID: 0027_google_connections
Revises: 0026_scheduled_tasks
Create Date: 2026-12-13
"""

from alembic import op

from app.db.roles import app_role_name

revision = "0027_google_connections"
down_revision = "0026_scheduled_tasks"
branch_labels = None
depends_on = None

SCHEMA = r"""
ALTER TABLE tenant_settings DROP CONSTRAINT tenant_settings_enabled_connectors_check;
ALTER TABLE tenant_settings ADD CONSTRAINT tenant_settings_enabled_connectors_check
    CHECK (enabled_connectors <@ ARRAY['upload', 'google_drive', 'github', 'local_folder',
                                       'mailpit', 'gmail']::text[]);

CREATE TABLE google_connections (
    id                        uuid PRIMARY KEY,
    tenant_id                 uuid NOT NULL UNIQUE REFERENCES tenants (id) ON DELETE CASCADE,
    status                    text NOT NULL
                              CHECK (status IN ('active', 'reconnect_required', 'disconnected')),
    google_subject            text CHECK (google_subject ~ '^[0-9A-Za-z_-]{1,255}$'),
    google_email              text CHECK (google_email = lower(google_email)
                                          AND position('@' in google_email) > 1),
    authorized_by             uuid,
    granted_scopes            text[] NOT NULL DEFAULT '{}',
    drive_enabled             boolean NOT NULL DEFAULT false,
    gmail_enabled             boolean NOT NULL DEFAULT false,
    generation                integer NOT NULL DEFAULT 1 CHECK (generation >= 1),
    -- AES-256-GCM: 12-byte nonce || ciphertext || tag. NULL after a disconnect.
    refresh_token_sealed      bytea,
    access_token_sealed       bytea,
    access_token_expires_at   timestamptz,
    key_fingerprint           text CHECK (key_fingerprint ~ '^[0-9a-f]{16}$'),
    last_error_code           text CHECK (last_error_code ~ '^[a-z_]{1,64}$'),
    revocation_status         text CHECK (revocation_status IN ('revoked', 'failed', 'not_attempted')),
    connected_at              timestamptz,
    last_refreshed_at         timestamptz,
    disconnected_at           timestamptz,
    created_at                timestamptz NOT NULL DEFAULT clock_timestamp(),
    updated_at                timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (tenant_id, id),
    FOREIGN KEY (tenant_id, authorized_by) REFERENCES users (tenant_id, id),
    CHECK (status <> 'active' OR (refresh_token_sealed IS NOT NULL AND google_subject IS NOT NULL
                                  AND google_email IS NOT NULL)),
    CHECK (status <> 'disconnected' OR (refresh_token_sealed IS NULL AND access_token_sealed IS NULL
                                        AND NOT drive_enabled AND NOT gmail_enabled))
);
CREATE TRIGGER google_connections_policy_epoch_update
    AFTER UPDATE OF status, drive_enabled, gmail_enabled, generation ON google_connections
    FOR EACH ROW
    WHEN ((OLD.status, OLD.drive_enabled, OLD.gmail_enabled, OLD.generation)
          IS DISTINCT FROM (NEW.status, NEW.drive_enabled, NEW.gmail_enabled, NEW.generation))
    EXECUTE FUNCTION bump_policy_epoch();
CREATE TRIGGER google_connections_policy_epoch_change
    AFTER INSERT OR DELETE ON google_connections
    FOR EACH ROW EXECUTE FUNCTION bump_policy_epoch();

CREATE TABLE google_oauth_requests (
    id              uuid PRIMARY KEY,
    tenant_id       uuid NOT NULL REFERENCES tenants (id) ON DELETE CASCADE,
    state_sha256    text NOT NULL UNIQUE CHECK (state_sha256 ~ '^[0-9a-f]{64}$'),
    actor_user_id   uuid NOT NULL,
    session_id      uuid NOT NULL,
    service         text NOT NULL CHECK (service IN ('drive', 'gmail')),
    sealed          bytea NOT NULL,
    status          text NOT NULL DEFAULT 'pending'
                    CHECK (status IN ('pending', 'completed', 'failed', 'expired')),
    error_code      text CHECK (error_code ~ '^[a-z_]{1,64}$'),
    created_at      timestamptz NOT NULL DEFAULT clock_timestamp(),
    expires_at      timestamptz NOT NULL,
    finished_at     timestamptz,
    FOREIGN KEY (tenant_id, actor_user_id) REFERENCES users (tenant_id, id) ON DELETE CASCADE,
    CHECK (expires_at > created_at)
);
CREATE INDEX google_oauth_requests_actor ON google_oauth_requests (tenant_id, actor_user_id,
                                                                   created_at DESC);

-- The callback has no session: it names its request only by the state it carries.
-- Returns ids of a still-pending request (never content), for the tenant transaction
-- that then validates and consumes it under RLS.
CREATE FUNCTION google_oauth_request_lookup(p_state_sha256 text)
    RETURNS TABLE(tenant_id uuid, id uuid)
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public AS $$
    SELECT r.tenant_id, r.id FROM public.google_oauth_requests r
     WHERE r.state_sha256 = p_state_sha256 AND r.status = 'pending'
$$;
REVOKE ALL ON FUNCTION google_oauth_request_lookup(text) FROM PUBLIC;

ALTER TABLE connector_sources
    ADD COLUMN auth_mode text NOT NULL DEFAULT 'operator'
        CHECK (auth_mode IN ('operator', 'google_oauth')),
    ADD COLUMN connection_generation integer,
    ADD COLUMN content_filter text NOT NULL DEFAULT 'all'
        CHECK (content_filter IN ('all', 'pdf_only')),
    ADD CONSTRAINT connector_sources_oauth_drive_only
        CHECK (auth_mode = 'operator' OR kind = 'google_drive');
-- A changed verifying generation changes authorization (OAuth Drive content).
CREATE TRIGGER connector_sources_policy_epoch_generation
    AFTER UPDATE OF connection_generation ON connector_sources FOR EACH ROW
    WHEN (OLD.connection_generation IS DISTINCT FROM NEW.connection_generation)
    EXECUTE FUNCTION bump_policy_epoch();

ALTER TABLE report_runs
    ADD COLUMN source_scope text NOT NULL DEFAULT 'company'
        CHECK (source_scope IN ('company', 'drive'));

ALTER TABLE email_draft_versions
    ADD COLUMN provider text CHECK (provider IN ('gmail')),
    ADD COLUMN sender_email text CHECK (sender_email = lower(sender_email)),
    ADD COLUMN connection_generation integer,
    ADD CONSTRAINT email_draft_versions_provider_fields CHECK (
        (provider IS NULL AND sender_email IS NULL AND connection_generation IS NULL)
        OR (provider IS NOT NULL AND sender_email IS NOT NULL
            AND connection_generation IS NOT NULL));

ALTER TABLE email_outbox
    ADD COLUMN provider text NOT NULL DEFAULT 'mailpit' CHECK (provider IN ('mailpit', 'gmail')),
    ADD COLUMN provider_message_id text CHECK (provider_message_id ~ '^[0-9A-Za-z_-]{1,128}$'),
    ADD COLUMN provider_accepted_at timestamptz;
-- The provider is fixed when the send is queued: nothing may reroute a row later.
CREATE FUNCTION email_outbox_provider_fixed() RETURNS trigger
    LANGUAGE plpgsql SET search_path = pg_catalog, public AS $$
BEGIN
    IF NEW.provider IS DISTINCT FROM OLD.provider THEN
        RAISE EXCEPTION 'email_outbox.provider cannot change' USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END
$$;
CREATE TRIGGER email_outbox_provider_fixed BEFORE UPDATE ON email_outbox
    FOR EACH ROW EXECUTE FUNCTION email_outbox_provider_fixed();
"""

TABLES = ("google_connections", "google_oauth_requests")
UPDATABLE = (
    (
        "google_connections",
        "status, google_subject, google_email, authorized_by, granted_scopes, drive_enabled,"
        " gmail_enabled, generation, refresh_token_sealed, access_token_sealed,"
        " access_token_expires_at, key_fingerprint, last_error_code, revocation_status,"
        " connected_at, last_refreshed_at, disconnected_at, updated_at",
    ),
    ("google_oauth_requests", "status, error_code, finished_at"),
    ("connector_sources", "connection_generation"),
    ("email_outbox", "provider_message_id, provider_accepted_at"),
)


def upgrade() -> None:
    op.get_bind().exec_driver_sql(SCHEMA)
    app = app_role_name()
    for table in TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY tenant_isolation ON {table}"
            " USING (tenant_id = app_current_tenant_id())"
            " WITH CHECK (tenant_id = app_current_tenant_id())"
        )
        op.execute(f"GRANT SELECT, INSERT ON {table} TO {app}")
    for table, columns in UPDATABLE:
        op.execute(f"GRANT UPDATE ({columns}) ON {table} TO {app}")
    op.execute(f"GRANT EXECUTE ON FUNCTION google_oauth_request_lookup(text) TO {app}")


def downgrade() -> None:
    # Never silently reroute: unfinished Gmail sends must be resolved first.
    op.get_bind().exec_driver_sql(
        r"""
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM email_outbox WHERE provider = 'gmail'
                       AND status IN ('pending', 'dispatching', 'uncertain')) THEN
                RAISE EXCEPTION 'unfinished Gmail sends exist; resolve them before downgrading';
            END IF;
        END $$;
        DROP TRIGGER email_outbox_provider_fixed ON email_outbox;
        DROP FUNCTION email_outbox_provider_fixed();
        ALTER TABLE email_outbox DROP COLUMN provider_accepted_at,
            DROP COLUMN provider_message_id, DROP COLUMN provider;
        ALTER TABLE email_draft_versions DROP CONSTRAINT email_draft_versions_provider_fields,
            DROP COLUMN connection_generation, DROP COLUMN sender_email, DROP COLUMN provider;
        ALTER TABLE report_runs DROP COLUMN source_scope;
        DROP TRIGGER connector_sources_policy_epoch_generation ON connector_sources;
        UPDATE connector_sources SET status = 'paused', permissions_current = false
         WHERE auth_mode = 'google_oauth';
        ALTER TABLE connector_sources DROP CONSTRAINT connector_sources_oauth_drive_only,
            DROP COLUMN content_filter, DROP COLUMN connection_generation, DROP COLUMN auth_mode;
        DROP FUNCTION google_oauth_request_lookup(text);
        DROP TABLE google_oauth_requests;
        DROP TABLE google_connections;
        UPDATE tenant_settings SET enabled_connectors = array_remove(enabled_connectors, 'gmail');
        ALTER TABLE tenant_settings DROP CONSTRAINT tenant_settings_enabled_connectors_check;
        ALTER TABLE tenant_settings ADD CONSTRAINT tenant_settings_enabled_connectors_check
            CHECK (enabled_connectors <@ ARRAY['upload', 'google_drive', 'github', 'local_folder',
                                               'mailpit']::text[]);
        """
    )
