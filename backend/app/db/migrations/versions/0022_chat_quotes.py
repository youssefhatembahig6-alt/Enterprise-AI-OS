"""Keep the text a chat question quoted (Quote) with its turn.

The employee selects text in the chat and quotes it; the question is read with it. The
quote is text the employee chose to send, stored as typed like the question, and deleted
with the conversation. The application role already has INSERT and SELECT on the table.

Revision ID: 0022_chat_quotes
Revises: 0021_session_renewal
Create Date: 2026-12-05
"""

from alembic import op

revision = "0022_chat_quotes"
down_revision = "0021_session_renewal"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE chat_turns ADD COLUMN quote text"
        " CHECK (quote IS NULL OR char_length(quote) BETWEEN 1 AND 2000)"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE chat_turns DROP COLUMN quote")
