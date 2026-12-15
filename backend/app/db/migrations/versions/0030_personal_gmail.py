"""Separate per-user Gmail grants from the workspace Drive connection."""

from alembic import op

from app.db.roles import app_role_name

revision = "0030_personal_gmail"
down_revision = "0029_google_signin"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE gmail_connections (
            LIKE google_connections INCLUDING DEFAULTS INCLUDING CONSTRAINTS,
            PRIMARY KEY (id),
            UNIQUE (tenant_id, authorized_by),
            FOREIGN KEY (tenant_id, authorized_by) REFERENCES users (tenant_id, id) ON DELETE CASCADE,
            CHECK (authorized_by IS NOT NULL AND NOT drive_enabled)
        );
        ALTER TABLE gmail_connections ENABLE ROW LEVEL SECURITY;
        CREATE POLICY mailbox_isolation ON gmail_connections
            USING (tenant_id = app_current_tenant_id()
              AND authorized_by = nullif(current_setting('app.gmail_owner', true), '')::uuid);
        CREATE TRIGGER gmail_policy_change AFTER INSERT OR DELETE ON gmail_connections
            FOR EACH ROW EXECUTE FUNCTION bump_policy_epoch();
        CREATE TRIGGER gmail_policy_update AFTER UPDATE OF status, gmail_enabled, generation
            ON gmail_connections FOR EACH ROW
            WHEN ((OLD.status, OLD.gmail_enabled, OLD.generation)
              IS DISTINCT FROM (NEW.status, NEW.gmail_enabled, NEW.generation))
            EXECUTE FUNCTION bump_policy_epoch();
    """)
    op.execute(f"GRANT SELECT, INSERT, UPDATE ON gmail_connections TO {app_role_name()}")


def downgrade() -> None:
    op.execute("""
        ALTER TABLE gmail_connections ADD CONSTRAINT no_live_grants CHECK (status='disconnected');
        DROP TABLE gmail_connections;
    """)
