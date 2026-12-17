"""Remote re-verification of stored connector evidence (Codex review, PR 3).

``verified_at`` is when the provider last confirmed that the evidence owner may still see
the object. For providers whose access is decided remotely (Google Docs, Jira, Slack)
stored briefs are shown only while this is recent; the application refreshes it by asking
the provider before replay, export or a citation opens, and leaves it unchanged (so the
content stays hidden) when the provider refuses or cannot be reached.
"""

from alembic import op

from app.db.roles import app_role_name

revision = "0035_evidence_verification"
down_revision = "0034_personal_docs"


def upgrade() -> None:
    app = app_role_name()
    op.execute(f"""
        ALTER TABLE integration_evidence ADD COLUMN verified_at timestamptz;
        UPDATE integration_evidence SET verified_at = observed_at;
        ALTER TABLE integration_evidence
            ALTER COLUMN verified_at SET NOT NULL,
            ALTER COLUMN verified_at SET DEFAULT clock_timestamp();
        GRANT UPDATE (verified_at) ON integration_evidence TO {app};
    """)


def downgrade() -> None:
    # Dropping the column drops its grant too. No role name here: a downgrade must not
    # depend on EAIOS_APP_DB_ROLE (later downgrades and their tests run without it).
    op.execute("ALTER TABLE integration_evidence DROP COLUMN verified_at")
