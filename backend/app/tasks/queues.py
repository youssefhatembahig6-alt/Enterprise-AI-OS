"""Which Celery queue each task uses (2026-12-08 review: worker contention).

Every task used to share one ``default`` queue on one worker with two slots, so two long
connector syncs or document ingestions could hold both slots while chat answers and
reports waited behind them. Interactive work now has its own queue and worker:

* ``interactive``: chat answers and reports (``run_report``) and email delivery: a person
  is waiting. Consumed by the ``worker`` service (with ``default``).
* ``background``: connector syncs and document ingestion, which may run for minutes.
  Consumed only by the ``worker-background`` service, so a backlog there never takes an
  interactive slot.
* ``default``: the short beat tasks (re-dispatch, purge), on the interactive worker.
"""

from __future__ import annotations

INTERACTIVE = "interactive"
BACKGROUND = "background"
DEFAULT = "default"

_ROUTES = {
    "app.tasks.reports.run_report": INTERACTIVE,
    "app.tasks.actions.deliver_email": INTERACTIVE,
    "app.tasks.documents.ingest_document": BACKGROUND,
    "app.tasks.connectors.sync_source": BACKGROUND,
}


def queue_for(task: str) -> str:
    """The queue a task is sent to (``default`` for any task not named above)."""

    return _ROUTES.get(task, DEFAULT)


def task_routes() -> dict[str, dict[str, str]]:
    return {task: {"queue": queue} for task, queue in _ROUTES.items()}
