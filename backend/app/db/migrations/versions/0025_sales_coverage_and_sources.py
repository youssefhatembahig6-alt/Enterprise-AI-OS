"""Verified coverage for uploaded sales files, and the source files of each result.

* ``sales_upload_imports.coverage``: ``verified`` only when the file states its period
  and its control totals (the register's order count, and the fulfilled orders' count
  and net amount) reconcile with the rows loaded. Only a verified upload moves the
  sales data's coverage cutoff on: first and last order dates alone cannot show that a
  month is complete. Imports made before this migration are ``unverified`` until the
  file is reindexed (their orders stay loaded; the cutoff no longer counts them).
* ``sales_upload_set_coverage``: the only way to set it (SECURITY DEFINER, like the
  other upload functions; the application role still cannot write the table).
* ``report_run_sources``: the uploaded files whose orders a published sales result may
  include. Reopening the result (replay, evidence, PDF, email draft or send) checks
  that the reader may still read every one of them, so revoking a file's access or
  deleting it hides old figures built from it.
* ``chat_turns.quote_run_id``: the answer a chat quote was taken from (null for text
  the employee wrote), so a reopened conversation withholds the quote once that answer
  is no longer visible to them (``app.chat.history``).

Revision ID: 0025_sales_coverage_and_sources
Revises: 0024_uploaded_sales_orders
Create Date: 2026-12-08
"""

from alembic import op

from app.db.roles import app_role_name

revision = "0025_sales_coverage_and_sources"
down_revision = "0024_uploaded_sales_orders"
branch_labels = None
depends_on = None

SCHEMA = r"""
ALTER TABLE sales_upload_imports
    ADD COLUMN coverage text NOT NULL DEFAULT 'unverified'
        CHECK (coverage IN ('verified', 'unverified')),
    ADD COLUMN coverage_note text;

CREATE FUNCTION sales_upload_set_coverage(p_document uuid, p_coverage text, p_note text)
RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE
    t uuid := app_current_tenant_id();
BEGIN
    IF t IS NULL THEN
        RAISE EXCEPTION 'no tenant bound';
    END IF;
    UPDATE sales_upload_imports
       SET coverage = p_coverage, coverage_note = left(p_note, 300)
     WHERE tenant_id = t AND document_id = p_document AND status = 'imported';
END $$;

ALTER TABLE chat_turns ADD COLUMN quote_run_id uuid;

CREATE TABLE report_run_sources (
    tenant_id    uuid NOT NULL REFERENCES tenants (id) ON DELETE CASCADE,
    run_id       uuid NOT NULL,
    document_id  uuid NOT NULL,
    PRIMARY KEY (tenant_id, run_id, document_id),
    FOREIGN KEY (tenant_id, run_id) REFERENCES report_runs (tenant_id, id) ON DELETE CASCADE
);
"""


def _run(sql: str) -> None:
    op.get_bind().execution_options(no_parameters=True).exec_driver_sql(sql)


def upgrade() -> None:
    app = app_role_name()
    _run(SCHEMA)
    _run("ALTER TABLE report_run_sources ENABLE ROW LEVEL SECURITY")
    _run(
        "CREATE POLICY tenant_isolation ON report_run_sources"
        " USING (tenant_id = app_current_tenant_id())"
        " WITH CHECK (tenant_id = app_current_tenant_id())"
    )
    _run(f"GRANT SELECT, INSERT ON report_run_sources TO {app}")
    fn = "sales_upload_set_coverage(uuid, text, text)"
    _run(f"REVOKE ALL ON FUNCTION {fn} FROM PUBLIC")
    _run(f"GRANT EXECUTE ON FUNCTION {fn} TO {app}")


def downgrade() -> None:
    _run("DROP TABLE IF EXISTS report_run_sources")
    _run("ALTER TABLE chat_turns DROP COLUMN quote_run_id")
    _run("DROP FUNCTION IF EXISTS sales_upload_set_coverage(uuid, text, text)")
    _run("ALTER TABLE sales_upload_imports DROP COLUMN coverage_note, DROP COLUMN coverage")
