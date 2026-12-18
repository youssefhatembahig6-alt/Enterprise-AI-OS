"""Atlassian Personal Data Reporting for Jira account IDs.

The app stores Atlassian account IDs (``integration_connections.external_identity`` and
``integration_identity_mappings.external_user_id``) and the account label from ``/me``
for longer than 24 hours, so Atlassian requires it to report those accounts every cycle
(7 days by default) and to erase an account's data when Atlassian says it is closed.

* ``jira_account_reports``: when each stored account was last reported and Atlassian's
  answer. One row per tenant and account. Tenant row-level security. ``closed`` marks an
  erasure Atlassian asked for that has not completed yet: the erasure transaction deletes
  the row with everything else, so a failed erasure is retried by the next run.
* ``jira_report_state``: one app-wide row (no tenant data): the earliest time the next
  report may be sent (``Retry-After``) and the cycle period Atlassian last gave in its
  ``Cycle-Period`` header (7 days until it gives one). App-wide because both apply to
  the app's client, not to one tenant.
* ``jira_account_report_tenants()``: the tenants that store at least one Jira account ID
  or have an erasure pending (ids only, never content), for the beat task that has no
  tenant of its own.

Revision ID: 0039_jira_account_reports
Revises: 0038_web_approvals
Create Date: 2026-12-18
"""

from alembic import op

from app.db.roles import app_role_name

revision = "0039_jira_account_reports"
down_revision = "0038_web_approvals"
branch_labels = None
depends_on = None

JIRA_ID = "^[A-Za-z0-9][A-Za-z0-9:_-]{5,127}$"


def upgrade() -> None:
    app = app_role_name()
    op.execute(
        """
CREATE TABLE jira_account_reports (
    tenant_id       uuid NOT NULL REFERENCES tenants (id) ON DELETE CASCADE,
    account_id      text NOT NULL CHECK (account_id ~ '"""
        + JIRA_ID
        + """'),
    reported_at     timestamptz NOT NULL,
    status          text NOT NULL CHECK (status IN ('ok', 'updated', 'closed')),
    -- for 'closed' (erasure pending): the connections that held the account when
    -- Atlassian answered, so the erasure finds them even after a later change
    connection_ids  uuid[] NOT NULL DEFAULT '{}',
    PRIMARY KEY (tenant_id, account_id)
);
ALTER TABLE jira_account_reports ENABLE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON jira_account_reports
    USING (tenant_id = app_current_tenant_id())
    WITH CHECK (tenant_id = app_current_tenant_id());

CREATE TABLE jira_report_state (
    id              boolean PRIMARY KEY DEFAULT true CHECK (id),
    not_before      timestamptz,
    cycle_seconds   integer NOT NULL DEFAULT 604800
                    CHECK (cycle_seconds BETWEEN 3600 AND 31536000),
    cycle_from_header boolean NOT NULL DEFAULT false,
    updated_at      timestamptz NOT NULL DEFAULT now()
);
INSERT INTO jira_report_state (id) VALUES (true);

CREATE FUNCTION jira_account_report_tenants()
    RETURNS TABLE(tenant_id uuid)
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public AS $$
    SELECT c.tenant_id FROM public.integration_connections c
     WHERE c.provider = 'jira' AND c.external_identity IS NOT NULL
    UNION
    SELECT m.tenant_id FROM public.integration_identity_mappings m
     WHERE m.provider = 'jira'
    UNION
    SELECT r.tenant_id FROM public.jira_account_reports r
     WHERE r.status = 'closed'
$$;
REVOKE ALL ON FUNCTION jira_account_report_tenants() FROM PUBLIC;
"""
    )
    op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON jira_account_reports TO {app}")
    op.execute(f"GRANT SELECT, UPDATE ON jira_report_state TO {app}")
    op.execute(f"GRANT EXECUTE ON FUNCTION jira_account_report_tenants() TO {app}")


def downgrade() -> None:
    op.execute("DROP FUNCTION jira_account_report_tenants()")
    op.execute("DROP TABLE jira_report_state")
    op.execute("DROP TABLE jira_account_reports")
