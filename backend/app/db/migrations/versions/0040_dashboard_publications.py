"""Dashboard summaries an owner published to one named account.

Written only by the owner role (``python -m app.cli publish-dashboard``); the application
role may read its own rows and nothing else. The upgrade publishes nothing.
"""

from alembic import op

from app.db.roles import app_role_name

revision = "0040_dashboard_publications"
down_revision = "0039_jira_account_reports"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
    CREATE TABLE dashboard_publications (
        tenant_id uuid NOT NULL,
        user_id uuid NOT NULL,
        publisher_id uuid NOT NULL,
        topic text NOT NULL,
        policy_epoch bigint NOT NULL,
        published_at timestamptz NOT NULL DEFAULT now(),
        sections jsonb NOT NULL CHECK (jsonb_typeof(sections) = 'array'),
        PRIMARY KEY (tenant_id, user_id, topic),
        FOREIGN KEY (tenant_id, user_id) REFERENCES users (tenant_id, id) ON DELETE CASCADE,
        FOREIGN KEY (tenant_id, publisher_id) REFERENCES users (tenant_id, id) ON DELETE CASCADE
    );
    ALTER TABLE dashboard_publications ENABLE ROW LEVEL SECURITY;
    CREATE POLICY recipient_only ON dashboard_publications FOR SELECT
        USING (
            tenant_id = app_current_tenant_id()
            AND user_id = nullif(current_setting('app.user_id', true), '')::uuid
        );
    """)
    op.execute(f"GRANT SELECT ON dashboard_publications TO {app_role_name()}")


def downgrade() -> None:
    op.execute("DROP TABLE dashboard_publications")
