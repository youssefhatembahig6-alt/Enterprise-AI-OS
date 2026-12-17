"""Server-side, single-use approvals for public web search (Codex review, PR 6).

A web query leaves the company only with an approval the server issued to that tenant
and user, for that exact text (SHA-256), that provider and destination and that purpose
(the connector preview or one consultant run), before it expires. Using it marks it
consumed in the same transaction that reserves quota, so one approval allows at most
one outbound query, also under concurrent use. The query text itself is not stored.
"""

from alembic import op

from app.db.roles import app_role_name

revision = "0038_web_approvals"
down_revision = "0037_slack_one_channel"


def upgrade() -> None:
    app = app_role_name()
    op.execute(f"""
        CREATE TABLE integration_web_approvals (
            id              uuid PRIMARY KEY,
            tenant_id       uuid NOT NULL,
            user_id         uuid NOT NULL,
            query_sha256    text NOT NULL CHECK (query_sha256 ~ '^[0-9a-f]{{64}}$'),
            provider        text NOT NULL CHECK (provider = 'web_search'),
            destination     text NOT NULL CHECK (destination = 'api.tavily.com'),
            purpose         text NOT NULL CHECK (purpose IN ('preview', 'consultant')),
            created_at      timestamptz NOT NULL DEFAULT clock_timestamp(),
            expires_at      timestamptz NOT NULL,
            consumed_at     timestamptz,
            CHECK (expires_at > created_at),
            FOREIGN KEY (tenant_id, user_id) REFERENCES users (tenant_id, id) ON DELETE CASCADE
        );
        CREATE INDEX integration_web_approvals_owner
            ON integration_web_approvals (tenant_id, user_id, created_at);
        ALTER TABLE integration_web_approvals ENABLE ROW LEVEL SECURITY;
        CREATE POLICY tenant_isolation ON integration_web_approvals
            USING (tenant_id = app_current_tenant_id())
            WITH CHECK (tenant_id = app_current_tenant_id());
        CREATE POLICY personal ON integration_web_approvals AS RESTRICTIVE
            USING (user_id = nullif(current_setting('app.user_id', true), '')::uuid)
            WITH CHECK (user_id = nullif(current_setting('app.user_id', true), '')::uuid);
        GRANT SELECT, INSERT ON integration_web_approvals TO {app};
        GRANT UPDATE (consumed_at) ON integration_web_approvals TO {app};
    """)


def downgrade() -> None:
    op.execute("DROP TABLE integration_web_approvals")
