"""Extend encrypted Google grants and keep immutable meeting proposals per session."""

from alembic import op
from app.db.roles import app_role_name

revision = "0031_google_workspace"
down_revision = "0030_personal_gmail"


def constraints(expanded: bool) -> None:
    services = ", 'sheets', 'calendar'" if expanded else ""
    op.execute(f"""
        ALTER TABLE tenant_settings DROP CONSTRAINT tenant_settings_enabled_connectors_check;
        ALTER TABLE tenant_settings ADD CONSTRAINT tenant_settings_enabled_connectors_check
          CHECK (enabled_connectors <@ ARRAY['upload','google_drive','github','local_folder',
                                              'mailpit','gmail'{services}]::text[]);
        ALTER TABLE google_oauth_requests DROP CONSTRAINT google_oauth_requests_service_check;
        ALTER TABLE google_oauth_requests ADD CONSTRAINT google_oauth_requests_service_check
          CHECK (service IN ('drive','gmail'{services}));
    """)


def upgrade() -> None:
    constraints(True)
    for table in ("google_connections", "gmail_connections"):
        op.execute(f"""
          ALTER TABLE {table} ADD COLUMN sheets_enabled boolean NOT NULL DEFAULT false,
                              ADD COLUMN calendar_enabled boolean NOT NULL DEFAULT false;
          CREATE TRIGGER workspace_policy AFTER UPDATE OF sheets_enabled, calendar_enabled
            ON {table} FOR EACH ROW
            WHEN ((OLD.sheets_enabled,OLD.calendar_enabled) IS DISTINCT FROM
                  (NEW.sheets_enabled,NEW.calendar_enabled))
            EXECUTE FUNCTION bump_policy_epoch();
        """)
    op.execute(f"""
        GRANT UPDATE(sheets_enabled,calendar_enabled) ON google_connections TO {app_role_name()};
        CREATE TABLE calendar_drafts (
            id uuid PRIMARY KEY, tenant_id uuid NOT NULL, owner_id uuid NOT NULL,
            session_id uuid NOT NULL, generation integer NOT NULL, event jsonb NOT NULL,
            expires_at timestamptz NOT NULL DEFAULT now() + interval '10 minutes',
            state text NOT NULL DEFAULT 'draft' CHECK(state IN ('draft','sending','sent','failed')),
            FOREIGN KEY(tenant_id,owner_id) REFERENCES users(tenant_id,id) ON DELETE CASCADE
        );
        ALTER TABLE calendar_drafts ENABLE ROW LEVEL SECURITY;
        CREATE POLICY personal ON calendar_drafts USING (
            tenant_id=app_current_tenant_id() AND
            owner_id=nullif(current_setting('app.user_id',true),'')::uuid);
        GRANT SELECT, INSERT, UPDATE(state) ON calendar_drafts TO {app_role_name()};
    """)


def downgrade() -> None:
    op.execute("""
        DELETE FROM google_oauth_requests WHERE service IN ('sheets','calendar');
        UPDATE tenant_settings SET enabled_connectors =
          array_remove(array_remove(enabled_connectors,'sheets'),'calendar');
        DROP TABLE calendar_drafts;
    """)
    for table in ("google_connections", "gmail_connections"):
        op.execute(f"""
          DROP TRIGGER workspace_policy ON {table};
          ALTER TABLE {table} DROP COLUMN sheets_enabled, DROP COLUMN calendar_enabled;
        """)
    constraints(False)
