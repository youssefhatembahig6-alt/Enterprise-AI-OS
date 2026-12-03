"""Give every uncertain email its turn in the bounded reconciliation scan.

``action_work_due`` picked up to 50 ``uncertain`` sends in no particular order. A send
whose receipt is missing stays ``uncertain`` for good, so 50 of them could fill every
scan and keep later sends from ever being looked up.

``email_outbox.reconcile_attempted_at`` records when a worker last started to reconcile
the row. The scan now lists uncertain sends by when their current wait began: the last
attempt, or the moment they became uncertain if that is later. That time is fixed until
the row is attempted, and later arrivals and repeated attempts sort behind it, so neither
can starve the other. The batch stays at 50.

``action_work_due`` keeps its signature, owner, grants and read-only identifier-only
result (``CREATE OR REPLACE``); only its ``reconcile`` branch changes. Workers write the
new column under tenant Row-Level Security. No send state is changed: rows that are
already uncertain start with no attempt recorded and are listed oldest first.

Revision ID: 0020_email_reconcile_fairness
Revises: 0018_manual_sync_recovery (0019 was reserved and not used)
Create Date: 2026-12-03
"""

from alembic import op

from app.db.roles import app_role_name

revision = "0020_email_reconcile_fairness"
down_revision = "0018_manual_sync_recovery"
branch_labels = None
depends_on = None

# When the row's current wait began. Also the expression of the partial index.
WAITING_SINCE = "coalesce(greatest({0}reconcile_attempted_at, {0}uncertain_since), {0}created_at)"

FUNCTION = r"""
CREATE OR REPLACE FUNCTION action_work_due(lease_seconds integer, redispatch_seconds integer)
    RETURNS TABLE(tenant_id uuid, id uuid, kind text)
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public AS $$
    (SELECT o.tenant_id, o.execution_key, 'deliver'::text FROM public.email_outbox o
      WHERE o.status = 'pending'
        AND (o.dispatched_at IS NULL
             OR o.dispatched_at < clock_timestamp() - make_interval(secs => redispatch_seconds))
      ORDER BY o.created_at LIMIT 50)
    UNION ALL
    (SELECT o.tenant_id, o.execution_key, 'stale'::text FROM public.email_outbox o
      WHERE o.status = 'dispatching'
        AND o.claimed_at < clock_timestamp() - make_interval(secs => lease_seconds)
      LIMIT 50)
    UNION ALL
    (SELECT o.tenant_id, o.execution_key, 'reconcile'::text FROM public.email_outbox o
      WHERE o.status = 'uncertain'@ORDER@ LIMIT 50)
    UNION ALL
    (SELECT s.tenant_id, s.id, 'schedule'::text FROM public.briefing_schedules s
      WHERE s.active AND s.next_run_at <= clock_timestamp() LIMIT 50)
    UNION ALL
    (SELECT b.tenant_id, b.id, 'briefing'::text FROM public.briefing_occurrences b
      WHERE b.status = 'running' LIMIT 50)
$$;
"""


def _run(sql: str) -> None:
    op.get_bind().execution_options(no_parameters=True).exec_driver_sql(sql)


def upgrade() -> None:
    _run(
        f"""
        ALTER TABLE email_outbox ADD COLUMN reconcile_attempted_at timestamptz;
        CREATE INDEX email_outbox_reconcile_idx
            ON email_outbox (({WAITING_SINCE.format("")}), execution_key)
            WHERE status = 'uncertain';
        GRANT UPDATE (reconcile_attempted_at) ON email_outbox TO {app_role_name()};
        """
    )
    order = f"\n      ORDER BY {WAITING_SINCE.format('o.')}, o.execution_key"
    _run(FUNCTION.replace("@ORDER@", order))


def downgrade() -> None:
    _run(FUNCTION.replace("@ORDER@", ""))  # the 0012 definition
    _run(
        """
        DROP INDEX email_outbox_reconcile_idx;
        ALTER TABLE email_outbox DROP COLUMN reconcile_attempted_at;
        """
    )
