"""Recover manual connector syncs whose broker message was never published or was lost.

``connector_sync_runs.last_dispatched_at`` records the last successful publish of a
manual run. ``connector_manual_runs_due`` lists, across tenants, only the identifiers of
manual runs that are still ``queued`` and were not published recently. The worker scan
has no tenant context, so the function is SECURITY DEFINER, like the other ``*_due``
functions; the table itself stays behind Row-Level Security.

Due runs are listed by when they became due: the request time of a run that was never
published, the last publish plus the retry delay otherwise. That time is fixed until the
run is published, and later arrivals sort behind it, so neither new runs nor retries can
starve the other.

Runs already stranded as ``queued`` before this upgrade are due at the first scan.

Revision ID: 0018_manual_sync_recovery
Revises: 0017_chat_history
Create Date: 2026-12-03
"""

from alembic import op

from app.db.roles import app_role_name

revision = "0018_manual_sync_recovery"
down_revision = "0017_chat_history"
branch_labels = None
depends_on = None

SCHEMA = r"""
ALTER TABLE connector_sync_runs ADD COLUMN last_dispatched_at timestamptz;
CREATE INDEX connector_sync_runs_manual_queue_idx
    ON connector_sync_runs (last_dispatched_at, requested_at)
    WHERE status = 'queued' AND trigger = 'manual';

CREATE FUNCTION connector_manual_runs_due(p_limit integer, p_redispatch_after interval)
    RETURNS TABLE (run_id uuid, tenant_id uuid, source_id uuid, requested_by uuid)
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path = pg_catalog, public
    AS $$
    SELECT r.id, r.tenant_id, r.source_id, r.requested_by
      FROM public.connector_sync_runs r
     WHERE r.status = 'queued' AND r.trigger = 'manual'
       AND (r.last_dispatched_at IS NULL
            OR r.last_dispatched_at < clock_timestamp() - p_redispatch_after)
     ORDER BY coalesce(r.last_dispatched_at + p_redispatch_after, r.requested_at), r.id
     LIMIT least(greatest(p_limit, 0), 50)
$$;
REVOKE ALL ON FUNCTION connector_manual_runs_due(integer, interval) FROM PUBLIC;
"""


def _run(sql: str) -> None:
    op.get_bind().execution_options(no_parameters=True).exec_driver_sql(sql)


def upgrade() -> None:
    app = app_role_name()
    _run(SCHEMA)
    _run(
        f"""
        GRANT UPDATE (last_dispatched_at) ON connector_sync_runs TO {app};
        GRANT EXECUTE ON FUNCTION connector_manual_runs_due(integer, interval) TO {app};
        """
    )


def downgrade() -> None:
    _run(
        """
        DROP FUNCTION connector_manual_runs_due(integer, interval);
        DROP INDEX connector_sync_runs_manual_queue_idx;
        ALTER TABLE connector_sync_runs DROP COLUMN last_dispatched_at;
        """
    )
