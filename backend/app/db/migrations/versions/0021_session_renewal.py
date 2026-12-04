"""Let the application renew a session (ADR 0101).

The application role could only set ``sessions.revoked_at``. Renewal also moves
``expires_at``; identity, tenant and sign-in time stay read-only, and Row-Level Security
still limits the role to the current tenant.

Revision ID: 0021_session_renewal
Revises: 0020_email_reconcile_fairness
Create Date: 2026-12-05
"""

from alembic import op

from app.db.roles import app_role_name

revision = "0021_session_renewal"
down_revision = "0020_email_reconcile_fairness"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(f"GRANT UPDATE (expires_at) ON sessions TO {app_role_name()}")


def downgrade() -> None:
    op.execute(f"REVOKE UPDATE (expires_at) ON sessions FROM {app_role_name()}")
