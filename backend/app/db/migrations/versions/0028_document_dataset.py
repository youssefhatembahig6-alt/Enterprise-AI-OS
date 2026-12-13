"""Pin a derived document to the original dataset for all subsequent reads."""

from alembic import op

revision = "0028_document_dataset"
down_revision = "0027_google_connections"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        ALTER TABLE documents ADD COLUMN required_dataset_id uuid,
          ADD CONSTRAINT documents_dataset_fk FOREIGN KEY (tenant_id, required_dataset_id)
          REFERENCES resources (tenant_id, id);
    """)


def downgrade() -> None:
    # Fail even under row-level security if any derived documents would lose protection.
    op.execute("""
        ALTER TABLE documents ADD CONSTRAINT documents_unbound CHECK (required_dataset_id IS NULL);
        ALTER TABLE documents DROP COLUMN required_dataset_id;
    """)
