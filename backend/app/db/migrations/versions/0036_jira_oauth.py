"""Personal Jira Cloud authorization (Atlassian OAuth 2.0 3LO, consultant PR 4).

* ``jira_oauth_requests``: short-lived, one-use authorization requests bound to the
  tenant, the employee, their sign-in session and the connection generation at the
  start. Only the state's SHA-256 is stored. ``jira_oauth_request_lookup`` finds a
  pending request's tenant for the unauthenticated callback; every other read and write
  runs under tenant row-level security.
* ``integration_identity_mappings`` accepts ``jira``: an administrator approves which
  Atlassian account (the ``account_id`` that ``/me`` verified) belongs to which employee.
  Reads need the approved account to equal the connected one.

Revision ID: 0036_jira_oauth
Revises: 0035_evidence_verification
Create Date: 2026-12-17
"""

from alembic import op

from app.db.roles import app_role_name

revision = "0036_jira_oauth"
down_revision = "0035_evidence_verification"
branch_labels = None
depends_on = None

SLACK_ID = "^[UW][A-Z0-9]{8,12}$"
# Atlassian account IDs: 24 hex characters, or "<number>:<uuid>" for newer accounts.
JIRA_ID = "^[A-Za-z0-9][A-Za-z0-9:_-]{5,127}$"


def upgrade() -> None:
    app = app_role_name()
    op.execute(
        """
CREATE TABLE jira_oauth_requests (
    id              uuid PRIMARY KEY,
    tenant_id       uuid NOT NULL REFERENCES tenants (id) ON DELETE CASCADE,
    state_sha256    text NOT NULL UNIQUE CHECK (state_sha256 ~ '^[0-9a-f]{64}$'),
    actor_user_id   uuid NOT NULL,
    session_id      uuid NOT NULL,
    generation      integer NOT NULL CHECK (generation >= 0),
    status          text NOT NULL DEFAULT 'pending'
                    CHECK (status IN ('pending', 'completed', 'failed', 'expired')),
    error_code      text CHECK (error_code ~ '^[a-z_]{1,64}$'),
    created_at      timestamptz NOT NULL DEFAULT clock_timestamp(),
    expires_at      timestamptz NOT NULL,
    finished_at     timestamptz,
    FOREIGN KEY (tenant_id, actor_user_id) REFERENCES users (tenant_id, id) ON DELETE CASCADE,
    CHECK (expires_at > created_at)
);
CREATE INDEX jira_oauth_requests_actor
    ON jira_oauth_requests (tenant_id, actor_user_id, created_at DESC);
ALTER TABLE jira_oauth_requests ENABLE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON jira_oauth_requests
    USING (tenant_id = app_current_tenant_id())
    WITH CHECK (tenant_id = app_current_tenant_id());

-- The callback has no session: it names its request only by the state it carries.
-- Returns the ids of a still-pending request (never content).
CREATE FUNCTION jira_oauth_request_lookup(p_state_sha256 text)
    RETURNS TABLE(tenant_id uuid, id uuid)
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public AS $$
    SELECT r.tenant_id, r.id FROM public.jira_oauth_requests r
     WHERE r.state_sha256 = p_state_sha256 AND r.status = 'pending'
$$;
REVOKE ALL ON FUNCTION jira_oauth_request_lookup(text) FROM PUBLIC;

ALTER TABLE integration_identity_mappings
    DROP CONSTRAINT integration_identity_mappings_provider_check,
    DROP CONSTRAINT integration_identity_mappings_external_user_id_check,
    ADD CONSTRAINT integration_identity_mappings_provider_check
        CHECK (provider IN ('slack', 'jira')),
    ADD CONSTRAINT integration_identity_mappings_external_user_id_check
        CHECK ((provider = 'slack' AND external_user_id ~ '"""
        + SLACK_ID
        + """')
            OR (provider = 'jira' AND external_user_id ~ '"""
        + JIRA_ID
        + """'));
"""
    )
    op.execute(f"GRANT SELECT, INSERT ON jira_oauth_requests TO {app}")
    op.execute(f"GRANT UPDATE (status, error_code, finished_at) ON jira_oauth_requests TO {app}")
    op.execute(f"GRANT EXECUTE ON FUNCTION jira_oauth_request_lookup(text) TO {app}")


def downgrade() -> None:
    op.execute(
        """
DELETE FROM integration_identity_mappings WHERE provider = 'jira';
ALTER TABLE integration_identity_mappings
    DROP CONSTRAINT integration_identity_mappings_provider_check,
    DROP CONSTRAINT integration_identity_mappings_external_user_id_check,
    ADD CONSTRAINT integration_identity_mappings_provider_check
        CHECK (provider IN ('slack')),
    ADD CONSTRAINT integration_identity_mappings_external_user_id_check
        CHECK (external_user_id ~ '"""
        + SLACK_ID
        + """');
DROP FUNCTION jira_oauth_request_lookup(text);
DROP TABLE jira_oauth_requests;
"""
    )
