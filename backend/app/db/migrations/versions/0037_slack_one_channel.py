"""One active shared Slack channel per tenant, enforced by the database (Codex review).

The admin service counted active channels before inserting, so two concurrent adds of
different channels could both succeed. This partial unique index makes the second insert
fail whatever the timing; the service answers it as ``one_channel_only``.

The upgrade refuses to run while a tenant already has more than one active shared Slack
channel: an operator removes the extra channel first (nothing is changed silently).
"""

from alembic import op

revision = "0037_slack_one_channel"
down_revision = "0036_jira_oauth"


def upgrade() -> None:
    op.execute("""
        DO $$
        BEGIN
            IF EXISTS (
                SELECT 1 FROM integration_sources
                 WHERE provider = 'slack' AND active AND owner_user_id IS NULL
                 GROUP BY tenant_id HAVING count(*) > 1
            ) THEN
                RAISE EXCEPTION 'a tenant has more than one active Slack channel; remove the '
                    'extra channel before upgrading';
            END IF;
        END $$;
        CREATE UNIQUE INDEX integration_sources_one_slack_channel
            ON integration_sources (tenant_id)
            WHERE provider = 'slack' AND active AND owner_user_id IS NULL;
    """)


def downgrade() -> None:
    op.execute("DROP INDEX integration_sources_one_slack_channel")
