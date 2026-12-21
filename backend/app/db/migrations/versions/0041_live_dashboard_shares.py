"""Explicit live grants. A snapshot is never silently upgraded to ongoing access."""

from alembic import op

revision = "0041_live_dashboard_shares"
down_revision = "0040_dashboard_publications"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        ALTER TABLE dashboard_publications ADD COLUMN live_scope jsonb
        CHECK (live_scope IS NULL OR
            (jsonb_typeof(live_scope)='object' AND sections='[]'::jsonb))
    """)


def downgrade() -> None:
    op.execute("DELETE FROM dashboard_publications WHERE live_scope IS NOT NULL")
    op.execute("ALTER TABLE dashboard_publications DROP COLUMN live_scope")
