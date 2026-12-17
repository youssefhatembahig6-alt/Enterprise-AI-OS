"""PR 1: AI Business Consultant runs.

Adds ``consultant`` to the report run kinds and to the chat turn handlers, and one table:

``consultant_requests``: the structured part of a consultant question (alternatives,
constraints, horizon, chosen sources and user assumptions) for one run, and the run it
recalculates, if any. One row per run, written in the transaction that creates the run.
The row holds only what the employee typed; evidence is never copied here. Rows are
tenant-isolated and personal (a user never sees another user's requests).

Downgrade removes consultant runs (their events, jobs, answer sources, turns and request
rows cascade), then restores both checks. The ``consultant`` pack itself belongs to 0032.
"""

from alembic import op

from app.db.roles import app_role_name

revision = "0033_consultant_runs"
down_revision = "0032_consultant_integrations"
branch_labels = None
depends_on = None

KINDS = "'report', 'documents', 'legal', 'code', 'general'"
HANDLERS = "'general', 'documents', 'report', 'legal', 'code', 'clarify'"


def _checks(extra: str) -> str:
    return "".join(
        [
            "ALTER TABLE report_runs DROP CONSTRAINT report_runs_kind_check;",
            " ALTER TABLE report_runs ADD CONSTRAINT report_runs_kind_check CHECK (kind IN (",
            KINDS,
            extra,
            "));",
            " ALTER TABLE chat_turns DROP CONSTRAINT chat_turns_handler_check;",
            " ALTER TABLE chat_turns ADD CONSTRAINT chat_turns_handler_check CHECK (handler IN (",
            HANDLERS,
            extra,
            "));",
        ]
    )


SCHEMA = """
CREATE TABLE consultant_requests (
    run_id          uuid PRIMARY KEY,
    tenant_id       uuid NOT NULL,
    owner_user_id   uuid NOT NULL,
    request         jsonb NOT NULL CHECK (jsonb_typeof(request) = 'object'
                                          AND octet_length(request::text) <= 16384),
    parent_run_id   uuid,
    created_at      timestamptz NOT NULL DEFAULT clock_timestamp(),
    FOREIGN KEY (tenant_id, run_id) REFERENCES report_runs (tenant_id, id) ON DELETE CASCADE,
    FOREIGN KEY (tenant_id, parent_run_id) REFERENCES report_runs (tenant_id, id)
        ON DELETE SET NULL (parent_run_id),
    FOREIGN KEY (tenant_id, owner_user_id) REFERENCES users (tenant_id, id) ON DELETE CASCADE,
    CHECK (parent_run_id IS NULL OR parent_run_id <> run_id)
);
CREATE INDEX consultant_requests_parent ON consultant_requests (tenant_id, parent_run_id);
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(_checks(", 'consultant'") + SCHEMA)
    app = app_role_name()
    op.execute("ALTER TABLE consultant_requests ENABLE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY tenant_isolation ON consultant_requests"
        " USING (tenant_id = app_current_tenant_id())"
        " WITH CHECK (tenant_id = app_current_tenant_id())"
    )
    op.execute(
        "CREATE POLICY personal ON consultant_requests AS RESTRICTIVE"
        " USING (owner_user_id = nullif(current_setting('app.user_id', true), '')::uuid)"
        " WITH CHECK (owner_user_id = nullif(current_setting('app.user_id', true), '')::uuid)"
    )
    op.execute(f"GRANT SELECT, INSERT ON consultant_requests TO {app}")


def downgrade() -> None:
    op.get_bind().exec_driver_sql(
        "DROP TABLE consultant_requests;"
        " DELETE FROM chat_turns WHERE handler = 'consultant';"
        " DELETE FROM report_runs WHERE kind = 'consultant';" + _checks("")
    )
