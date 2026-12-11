# ADR 0603 — Scheduled tasks: clock times, "my manager", and sending without a review

Status: Accepted (Dec 11 2026). Amends [ADR 0602](0602-scheduled-briefings.md) item 5 and extends items 1 and 3. Relates to: FR-08. Implementation: `backend/app/actions/briefings.py`, `service.py` (`queue_standing_send`), `schedule_time.py`, migration 0026, `apps/web/src/ScheduledTasksPanel.tsx`.

## Context

Employees asked for tasks like "every day at 9, send my manager yesterday's sales". Scheduled briefings (ADR 0602) ran on an interval and always stopped at a draft that the owner approved and sent by hand each time, so a daily email needed a daily click. They also had no notion of a manager.

## Decision

1. **Clock rules.** A task runs at a local clock time (`run_time`) in an IANA time zone (`timezone`, from the browser) on chosen weekdays (`weekdays` bitmask, Monday = 1 … Sunday = 64). After each due run the next time is the first slot strictly in the future, so missed times are skipped, not replayed, as before. A local time that does not exist (spring forward) runs after the gap; one that happens twice runs once. Interval schedules created before 0026 keep working.
2. **Standing approval (`auto_send`), opt-in per task.** The owner turns it on when saving or editing the task, in a signed-in session. The page says, before saving, that this approves sending each run's verified report to the named recipient without a review. The audit log records `briefing.auto_send` with that session id, and records its withdrawal the same way.
3. **What an auto-send run does.** Everything in ADR 0602 items 1, 3 and 4 still applies: the owner is reloaded, the report run authorizes the data at every step, and the draft is built through the usual code path. Then, in the scheduler's transaction under the tenant policy-epoch lock, the send checks run again from current state: sender, `actions` pack, `mailpit` connector, source access and recipient access. Only if they pass does the scheduler write an approval row bound to the task (`email_approvals.schedule_id`; `session_id` is null; exactly one of the two is set) and consume it at once, together with the outbox row. The approval's token is random and never returned, so the send endpoint cannot use it. From the outbox onwards delivery is unchanged (ADR 0601: re-check at dispatch, uncertain state, reconciliation). If a check fails, nothing is sent. The draft stays for review, and the occurrence shows `review` with `auto_send_stopped:<reason>`.
4. **"My manager".** `users.manager_user_id` is set by an identity administrator. A scoped administrator can choose only people inside their own scope. A user cannot be their own manager, and the manager must be active. A task "to my manager" (`to_manager`) resolves the manager at every run, so it follows changes. With no manager recorded, the run is `blocked: no_manager`, and creating such a task is refused (`422 no_manager`).
5. **Owner controls.** Edit (`PATCH`), pause and resume (`/deactivate`, `/activate`), run now (`/run`) and delete (`DELETE`). Resuming starts from the next future slot. Run now adds a `manual` occurrence: the next due time is unchanged, and only one run per task can be in progress at a time. Delete sets `deleted` and `active = false`. The rows stay for the audit trail, and a deleted task is hidden and never runs. Every control is limited to the owner; another user gets 404.
6. **Still sales reports only.** Questions must route to the verified sales report (ADR 0602 item 2). General, document, legal and code answers cannot be emailed (ADR 0601).
7. **Chat.** A message such as "every day at 9 send my manager yesterday's sales report" (English or Arabic) gets a **Set up a scheduled task** button under its answer. The button only fills the form. Nothing is scheduled until the employee saves it, and auto-send is always off in the suggestion.

## Consequences

An auto-send task can send without the owner seeing that day's email. The safeguards are the opt-in recorded with its session, the full current-state checks at each run and at dispatch, and the task page, which shows each run's result and why a run was not sent. Pausing or turning off auto-send stops it at the next run.

## Evidence

`test_m6_actions.py::test_clock_rule_runs_at_the_next_local_time`, `::test_auto_send_task_emails_the_report_without_a_review`, `::test_auto_send_stops_at_review_when_sending_is_no_longer_allowed`, `::test_standing_approval_cannot_be_used_by_the_send_endpoint`, `::test_my_manager_is_resolved_at_each_run`, `::test_run_now_pause_resume_edit_and_delete`, `::test_tasks_belong_to_their_owner`, `::test_task_requests_are_validated`, `::test_admin_sets_a_manager`, `::test_migration_0026_upgrades_and_downgrades_cleanly`; `tests/unit/test_schedule_time.py`; web `test/scheduledTasks.test.ts`.
