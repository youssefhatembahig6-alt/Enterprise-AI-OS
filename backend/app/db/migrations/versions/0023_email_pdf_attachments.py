"""PDF attachments of report emails, bound to the draft version that was reviewed.

The PDF is rendered once, when the draft is created, from the published report result.
Its bytes are stored here immutably (the database checks that ``sha256`` is the digest of
``content``) and each draft version names the attachment by file name and SHA-256. Both
are part of the draft hash an approval binds, so the delivered bytes are exactly the
reviewed ones, including on retry. Versions created before this migration have no
attachment (both columns NULL) and keep their original hash and plain-text delivery.

Revision ID: 0023_email_pdf_attachments
Revises: 0022_chat_quotes
Create Date: 2026-12-06
"""

from alembic import op

from app.db.roles import app_role_name

revision = "0023_email_pdf_attachments"
down_revision = "0022_chat_quotes"
branch_labels = None
depends_on = None

SCHEMA = r"""
CREATE TABLE email_attachments (
    tenant_id uuid NOT NULL REFERENCES tenants(id),
    action_id uuid NOT NULL,
    sha256 text NOT NULL CHECK (sha256 ~ '^[0-9a-f]{64}$'),
    filename text NOT NULL CHECK (filename ~ '^[A-Za-z0-9][A-Za-z0-9._-]{0,115}\.pdf$'),
    content_type text NOT NULL CHECK (content_type = 'application/pdf'),
    size_bytes integer NOT NULL CHECK (size_bytes BETWEEN 1 AND 5242880),
    content bytea NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (tenant_id, action_id, sha256),
    FOREIGN KEY (tenant_id, action_id) REFERENCES email_actions(tenant_id, id),
    CHECK (octet_length(content) = size_bytes),
    CHECK (encode(sha256(content), 'hex') = sha256),
    CHECK (substring(content FROM 1 FOR 5) = '\x255044462d'::bytea)
);
CREATE TRIGGER email_attachments_immutable BEFORE UPDATE OR DELETE ON email_attachments
    FOR EACH ROW EXECUTE FUNCTION report_reject_mutation();

ALTER TABLE email_draft_versions
    ADD COLUMN attachment_sha256 text,
    ADD COLUMN attachment_filename text,
    ADD CONSTRAINT email_draft_versions_attachment_pair
        CHECK ((attachment_sha256 IS NULL) = (attachment_filename IS NULL)),
    ADD CONSTRAINT email_draft_versions_attachment_fk
        FOREIGN KEY (tenant_id, action_id, attachment_sha256)
        REFERENCES email_attachments(tenant_id, action_id, sha256);
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(SCHEMA)
    app = app_role_name()
    op.execute("ALTER TABLE email_attachments ENABLE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY tenant_isolation ON email_attachments"
        " USING (tenant_id = app_current_tenant_id())"
        " WITH CHECK (tenant_id = app_current_tenant_id())"
    )
    op.execute(f"GRANT SELECT, INSERT ON email_attachments TO {app}")


def downgrade() -> None:
    op.get_bind().exec_driver_sql(
        """
        ALTER TABLE email_draft_versions
            DROP CONSTRAINT email_draft_versions_attachment_fk,
            DROP CONSTRAINT email_draft_versions_attachment_pair,
            DROP COLUMN attachment_filename,
            DROP COLUMN attachment_sha256;
        DROP TABLE email_attachments;
        """
    )
