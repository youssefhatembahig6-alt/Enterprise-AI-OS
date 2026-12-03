"""Durable dispatch of manual sync runs.

The ``queued`` row the API commits is the source of truth; the broker message is only a
hint. If publishing fails (or the API dies between commit and publish), the row keeps
``last_dispatched_at IS NULL`` and the beat task ``recover_manual_syncs`` publishes the
same run id again. A message lost after it was published is sent again once
``REDISPATCH_AFTER`` has passed and the run is still queued.

Duplicate and late messages are safe: the claim (``FencedSyncBase._claim``) locks the
run and continues it only while it is queued. The scan does not look at the source, so
a run whose source was paused, deleted or disabled meanwhile also reaches the claim,
which closes it as ``skipped`` with the reason.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import timedelta
from uuid import UUID

from sqlalchemy import Engine, text

from app.db.engine import contextless_transaction, tenant_transaction

logger = logging.getLogger("eaios.connectors.dispatch")

SYNC_TASK = "app.tasks.connectors.sync_source"
RECOVERY_BATCH = 20
# Longer than the scan interval, so a run waiting behind a long sync in a healthy queue
# collects a few duplicate messages at most, not one per scan.
REDISPATCH_AFTER = timedelta(minutes=5)

Send = Callable[[str, list[str | None]], None]


class ManualSyncDispatcher:
    def __init__(self, engine: Engine, send: Send) -> None:
        self._engine = engine
        self._send = send

    def dispatch(
        self, run_id: UUID, tenant_id: UUID, source_id: UUID, requested_by: UUID | None
    ) -> bool:
        """Publish a committed run. Never raises: an unpublished run stays queued."""

        user = str(requested_by) if requested_by else None
        ids = {"run_id": str(run_id), "source_id": str(source_id)}
        try:
            self._send(SYNC_TASK, [str(source_id), str(tenant_id), "manual", user, str(run_id)])
        except Exception:
            logger.warning("manual_sync_publish_failed", extra=ids)
            return False
        try:
            with tenant_transaction(self._engine, tenant_id) as conn:
                conn.execute(
                    text(
                        "UPDATE connector_sync_runs SET last_dispatched_at = clock_timestamp()"
                        " WHERE id = :r AND status = 'queued'"
                    ),
                    {"r": run_id},
                )
        except Exception:  # published; an unmarked run is at worst published once more
            logger.warning("manual_sync_mark_failed", extra=ids)
        return True

    def recover(self, limit: int = RECOVERY_BATCH) -> int:
        """Publish up to ``limit`` due runs; returns how many were published. Stops at the
        first publish failure: the broker is down, and the next scan starts over."""

        with contextless_transaction(self._engine) as conn:
            due = conn.execute(
                text(
                    "SELECT run_id, tenant_id, source_id, requested_by"
                    " FROM connector_manual_runs_due(:n, :after)"
                ),
                {"n": limit, "after": REDISPATCH_AFTER},
            ).all()
        published = 0
        for row in due:
            if not self.dispatch(row.run_id, row.tenant_id, row.source_id, row.requested_by):
                break
            published += 1
        if due:
            logger.info("manual_sync_recovery", extra={"due": len(due), "published": published})
        return published
