"""Scheduled tasks: clock-time schedules, sending without a review each time, managers.

Design: docs/adr/0603-scheduled-tasks.md (amends ADR 0602 item 5).

* ``briefing_schedules`` gains a title, a clock-time rule (``run_time`` in
  ``timezone`` on the ``weekdays`` bitmask, Monday = bit 0) beside the older interval
  rule, ``to_manager`` (the recipient is the owner's manager as of each run), a
  ``deleted`` flag (rows are kept for the audit trail; deleted tasks are inactive and
  hidden), and ``auto_send``: the owner approved, when saving the task in a signed-in
  session, that each run's verified report is sent without a review.
* ``email_approvals`` gains *standing* approvals: issued by the scheduler for one
  occurrence of an auto-send task, bound to that schedule instead of a session, and
  consumed in the same transaction that queues the email. Session approvals are
  unchanged (``session_id`` still required for them).
* ``briefing_occurrences.status`` gains ``sent`` (queued for delivery without review)
  and ``manual`` runs (``Run now``) are marked so a due time can repeat.
* ``users.manager_user_id``: the person "my manager" means; set by an identity
  administrator. A user cannot be their own manager.

Revision ID: 0026_scheduled_tasks
Revises: 0025_sales_coverage_and_sources
Create Date: 2026-12-11
"""

from alembic import op

from app.db.roles import app_role_name

revision = "0026_scheduled_tasks"
down_revision = "0025_sales_coverage_and_sources"
branch_labels = None
depends_on = None

SCHEMA = r"""
ALTER TABLE users
    ADD COLUMN manager_user_id uuid,
    ADD CONSTRAINT users_manager_fk FOREIGN KEY (tenant_id, manager_user_id)
        REFERENCES users (tenant_id, id),
    ADD CONSTRAINT users_manager_not_self CHECK (manager_user_id IS DISTINCT FROM id);

ALTER TABLE briefing_schedules
    ADD COLUMN title text CHECK (title IS NULL OR length(title) BETWEEN 1 AND 120),
    ADD COLUMN run_time time,
    ADD COLUMN weekdays smallint CHECK (weekdays IS NULL OR weekdays BETWEEN 1 AND 127),
    ADD COLUMN timezone text CHECK (timezone IS NULL OR timezone ~ '^[A-Za-z_+-]+(/[A-Za-z0-9_+-]+){0,2}$'),
    ADD COLUMN to_manager boolean NOT NULL DEFAULT false,
    ADD COLUMN auto_send boolean NOT NULL DEFAULT false,
    ADD COLUMN deleted boolean NOT NULL DEFAULT false,
    ADD CONSTRAINT briefing_schedules_clock_rule CHECK (
        (run_time IS NULL AND weekdays IS NULL AND timezone IS NULL)
        OR (run_time IS NOT NULL AND weekdays IS NOT NULL AND timezone IS NOT NULL)),
    ADD CONSTRAINT briefing_schedules_deleted_inactive CHECK (NOT deleted OR NOT active);

ALTER TABLE briefing_occurrences
    DROP CONSTRAINT briefing_occurrences_status_check,
    ADD CONSTRAINT briefing_occurrences_status_check
        CHECK (status IN ('running', 'review', 'sent', 'blocked', 'failed')),
    ADD COLUMN manual boolean NOT NULL DEFAULT false;
-- A manual run ("Run now") may share its second with a due time.
ALTER TABLE briefing_occurrences
    DROP CONSTRAINT briefing_occurrences_tenant_id_schedule_id_due_at_key;
CREATE UNIQUE INDEX briefing_occurrences_one_per_due_time
    ON briefing_occurrences (tenant_id, schedule_id, due_at) WHERE NOT manual;
CREATE INDEX briefing_occurrences_recent
    ON briefing_occurrences (tenant_id, schedule_id, created_at DESC);

ALTER TABLE email_approvals
    ALTER COLUMN session_id DROP NOT NULL,
    ADD COLUMN schedule_id uuid,
    ADD CONSTRAINT email_approvals_standing_fk FOREIGN KEY (tenant_id, schedule_id)
        REFERENCES briefing_schedules (tenant_id, id),
    ADD CONSTRAINT email_approvals_session_or_schedule
        CHECK ((session_id IS NULL) <> (schedule_id IS NULL));
"""

UPDATABLE = (
    (
        "briefing_schedules",
        "title, question, recipient_user_id, interval_seconds, run_time, weekdays, timezone,"
        " to_manager, auto_send, deleted",
    ),
    ("briefing_occurrences", "manual"),
)


def upgrade() -> None:
    op.get_bind().exec_driver_sql(SCHEMA)
    app = app_role_name()
    for table, columns in UPDATABLE:
        op.execute(f"GRANT UPDATE ({columns}) ON {table} TO {app}")
    op.execute(f"GRANT SELECT (manager_user_id), UPDATE (manager_user_id) ON users TO {app}")


def downgrade() -> None:
    app = app_role_name()
    op.execute(f"REVOKE SELECT (manager_user_id), UPDATE (manager_user_id) ON users FROM {app}")
    op.get_bind().exec_driver_sql(
        r"""
        DELETE FROM email_approvals WHERE schedule_id IS NOT NULL;
        ALTER TABLE email_approvals
            DROP CONSTRAINT email_approvals_session_or_schedule,
            DROP CONSTRAINT email_approvals_standing_fk,
            DROP COLUMN schedule_id,
            ALTER COLUMN session_id SET NOT NULL;
        DROP INDEX briefing_occurrences_recent;
        DROP INDEX briefing_occurrences_one_per_due_time;
        DELETE FROM briefing_occurrences WHERE manual;
        ALTER TABLE briefing_occurrences
            ADD CONSTRAINT briefing_occurrences_tenant_id_schedule_id_due_at_key
                UNIQUE (tenant_id, schedule_id, due_at);
        UPDATE briefing_occurrences SET status = 'review' WHERE status = 'sent';
        ALTER TABLE briefing_occurrences
            DROP COLUMN manual,
            DROP CONSTRAINT briefing_occurrences_status_check,
            ADD CONSTRAINT briefing_occurrences_status_check
                CHECK (status IN ('running', 'review', 'blocked', 'failed'));
        ALTER TABLE briefing_schedules
            DROP CONSTRAINT briefing_schedules_deleted_inactive,
            DROP CONSTRAINT briefing_schedules_clock_rule,
            DROP COLUMN deleted,
            DROP COLUMN auto_send,
            DROP COLUMN to_manager,
            DROP COLUMN timezone,
            DROP COLUMN weekdays,
            DROP COLUMN run_time,
            DROP COLUMN title;
        ALTER TABLE users
            DROP CONSTRAINT users_manager_not_self,
            DROP CONSTRAINT users_manager_fk,
            DROP COLUMN manager_user_id;
        """
    )
