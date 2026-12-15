"""Bind an existing local identity to one immutable Google subject."""
from alembic import op

from app.db.roles import app_role_name

revision = "0029_google_signin"
down_revision = "0028_document_dataset"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE google_signin_identities (
            tenant_id uuid NOT NULL,
            user_id uuid NOT NULL,
            google_subject text NOT NULL CHECK (length(google_subject) BETWEEN 1 AND 255),
            PRIMARY KEY (tenant_id, user_id),
            UNIQUE (tenant_id, google_subject),
            FOREIGN KEY (tenant_id, user_id) REFERENCES users (tenant_id, id) ON DELETE CASCADE
        );
        ALTER TABLE google_signin_identities ENABLE ROW LEVEL SECURITY;
        CREATE POLICY tenant_isolation ON google_signin_identities
            USING (tenant_id = app_current_tenant_id())
            WITH CHECK (tenant_id = app_current_tenant_id());
    """)
    op.execute(f"GRANT SELECT, INSERT ON google_signin_identities TO {app_role_name()}")


def downgrade() -> None:
    op.execute("DROP TABLE google_signin_identities")
