"""Manual sync recovery scenarios shared by Drive and GitHub.

The API runs in Celery mode on the module's database and publishes to ``FakeBroker``,
which can be down and delivers nothing by itself. The real Celery task functions run in
the test process: ``recover_manual_syncs`` with its own engine (as after a restart), and
``sync_source`` on the module's connector services, so on the Drive/GitHub doubles.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any

import pytest
from fastapi.testclient import TestClient
from kombu.exceptions import OperationalError

from app.config import ReportDispatch, Settings
from app.connectors import dispatch
from app.main import create_app
from app.tasks import connectors
from app.tasks.worker import celery_app
from tests.integration.conftest import DbHarness, owner_exec
from tests.integration.document_support import auth


@dataclass
class FakeBroker:
    down: bool = False
    fail_after: int | None = None  # publishes accepted before the broker goes down
    attempts: int = 0
    messages: list[list[Any]] = field(default_factory=list)

    def send_task(self, name: str, args: list[Any], queue: str) -> None:
        self.attempts += 1
        if self.down or (self.fail_after is not None and len(self.messages) >= self.fail_after):
            raise OperationalError("broker unreachable")
        assert (name, queue) == (dispatch.SYNC_TASK, "background")
        self.messages.append(json.loads(json.dumps(args)))


@dataclass
class Recovery:
    """One source and the pieces around it. ``edit`` changes the external content;
    ``calls`` counts requests to the external system."""

    api: TestClient  # Celery mode
    db: DbHarness
    broker: FakeBroker
    token: str
    source_id: str
    edit: Callable[[], None]
    calls: Callable[[], int]

    @property
    def tenant(self) -> uuid.UUID:
        return self.db.foundation.tenants["niletech"].id

    def request(self) -> str:
        response = self.api.post(
            f"/api/v1/admin/sources/{self.source_id}/sync", headers=auth(self.token)
        )
        assert response.status_code == 202, response.text
        body = response.json()
        assert (body["status"], body["error_code"]) == ("queued", None)
        return str(body["run_id"])

    def status(self, run_id: str, source_id: str | None = None) -> Any:
        return self.api.get(
            f"/api/v1/admin/sources/{source_id or self.source_id}/runs/{run_id}",
            headers=auth(self.token),
        )

    def row(self, run_id: str) -> Any:
        return owner_exec(
            self.db, "SELECT * FROM connector_sync_runs WHERE id = :r", {"r": run_id}
        ).one()

    def recover(self) -> int:
        return int(connectors.recover_manual_syncs())

    def deliver(self, message: list[Any]) -> str:
        return str(connectors.sync_source(*message))

    def effects(self) -> tuple[Any, ...]:
        """Everything a sync can change, for "nothing happened" comparisons."""

        def rows(sql: str) -> list[tuple[Any, ...]]:
            return [tuple(r) for r in owner_exec(self.db, sql, {"s": self.source_id}).all()]

        return (
            self.calls(),
            rows("SELECT id, status, error_code, attempt, started_at, finished_at, stats::text"
                 " FROM connector_sync_runs WHERE source_id = :s ORDER BY id"),
            rows("SELECT status, last_sync_status, last_sync_started_at, last_verified_sync_at,"
                 " permissions_current, claim_run_id FROM connector_sources WHERE id = :s"),
            rows("SELECT v.document_id, v.version FROM document_versions v"
                 " JOIN resources r ON r.id = v.document_id WHERE r.source_id = :s ORDER BY 1, 2"),
            rows("SELECT count(*) FROM audit_events WHERE details->>'source_id' = :s"),
        )  # fmt: skip

    def versions(self) -> int:
        return len(self.effects()[3])


@contextmanager
def celery_mode(
    db: DbHarness, settings: Settings, router: Any, **doubles: Any
) -> Iterator[tuple[TestClient, FakeBroker]]:
    broker = FakeBroker()
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(celery_app, "send_task", broker.send_task)
        patch.setattr(connectors, "_service", router)
        patch.setenv("DATABASE_URL", db.app_url)
        celery = settings.model_copy(update={"report_dispatch": ReportDispatch.CELERY})
        with TestClient(create_app(celery, **doubles)) as client:
            yield client, broker


def check_publish_failure_recovery(r: Recovery) -> None:
    """Publish fails after commit; the same run id later succeeds exactly once."""

    r.broker.down = True
    run_id = r.request()  # 202 with the committed id, although nothing was published
    assert r.broker.attempts == 1 and r.broker.messages == []
    row = r.row(run_id)
    assert (row.status, row.trigger, row.last_dispatched_at) == ("queued", "manual", None)
    body = r.status(run_id).json()
    assert (body["run_id"], body["status"], body["terminal"]) == (run_id, "queued", False)
    assert r.recover() == 0  # still down: nothing is lost, nothing is marked
    assert r.row(run_id).last_dispatched_at is None

    # A scheduled run of the same source is another run and does not answer for this one.
    assert r.deliver([r.source_id, str(r.tenant)]) == "succeeded"
    scheduled = owner_exec(
        r.db,
        "SELECT id FROM connector_sync_runs WHERE source_id = :s AND trigger = 'scheduled'"
        " AND status = 'succeeded'",
        {"s": r.source_id},
    ).scalar_one()
    assert str(scheduled) != run_id
    body = r.status(run_id).json()
    assert (body["run_id"], body["trigger"], body["status"]) == (run_id, "manual", "queued")
    assert r.status(run_id, str(uuid.uuid4())).status_code == 404  # only under its source

    r.broker.down = False
    assert r.recover() == 1
    first = r.broker.messages[-1]
    assert first == [
        r.source_id,
        str(r.tenant),
        "manual",
        str(r.db.foundation.tenants["niletech"].users["access-admin"].id),
        run_id,
    ]
    assert r.row(run_id).last_dispatched_at is not None
    assert r.recover() == 0  # published recently
    # The broker lost the message (or it waits a long time): it is published again.
    owner_exec(
        r.db,
        "UPDATE connector_sync_runs SET last_dispatched_at = clock_timestamp() - :age"
        " WHERE id = :r",
        {"r": run_id, "age": dispatch.REDISPATCH_AFTER},
    )
    assert r.recover() == 1 and r.broker.messages[-1] == first

    r.edit()
    before = r.versions()
    assert r.deliver(first) == "succeeded"
    assert r.versions() == before + 1
    body = r.status(run_id).json()
    assert (body["run_id"], body["status"], body["terminal"]) == (run_id, "succeeded", True)

    r.edit()  # a repeated run would have something to import
    done = r.effects()
    assert r.deliver(r.broker.messages[-1]) == "succeeded"  # reports the stored status
    assert r.effects() == done
    assert r.recover() == 0 and len(r.broker.messages) == 2


@contextmanager
def ineligible(r: Recovery, why: str) -> Iterator[None]:
    """Make the source ineligible after the run was queued, then eligible again."""

    params: dict[str, Any] = {"t": r.tenant}
    if why in ("paused", "deleted"):
        response = r.api.patch(
            f"/api/v1/admin/sources/{r.source_id}", json={"status": why}, headers=auth(r.token)
        )
        assert response.status_code == 200, response.text
        restore = "UPDATE connector_sources SET status = 'active' WHERE id = :s"
        params = {"s": r.source_id}
    elif why == "disabled":
        params["c"] = owner_exec(
            r.db, "SELECT enabled_connectors FROM tenant_settings WHERE tenant_id = :t", params
        ).scalar_one()
        restore = "UPDATE tenant_settings SET enabled_connectors = :c WHERE tenant_id = :t"
        owner_exec(r.db, restore, {**params, "c": ["upload"]})
    else:
        restore = "UPDATE tenants SET status = 'active' WHERE id = :t"
        owner_exec(r.db, "UPDATE tenants SET status = 'inactive' WHERE id = :t", params)
    try:
        yield
    finally:
        owner_exec(r.db, restore, params)


INELIGIBLE = {
    "paused": "source_inactive",
    "deleted": "source_inactive",
    "disabled": "capability_disabled",
    "tenant": "tenant_inactive",
}


def check_ineligible_run_is_closed(r: Recovery, why: str) -> None:
    """A queued run whose source can no longer sync ends ``skipped`` with the reason,
    without any external request, and stays so if the source becomes eligible again."""

    r.broker.down = True
    run_id = r.request()
    r.broker.down = False
    calls = r.calls()
    with ineligible(r, why):
        assert r.recover() == 1
        message = r.broker.messages[-1]
        assert message[-1] == run_id
        assert r.deliver(message) == "skipped"
        row = r.row(run_id)
        assert (row.status, row.error_code) == ("skipped", INELIGIBLE[why])
        assert row.finished_at is not None and r.calls() == calls
        if why == "deleted":  # deleted sources, and their runs, stay hidden from the API
            assert r.status(run_id).status_code == 404
    done = r.effects()
    assert r.deliver(message) == "skipped"
    assert r.effects() == done and r.recover() == 0
    body = r.status(run_id).json()
    assert (body["status"], body["terminal"], body["error_code"]) == (
        "skipped",
        True,
        INELIGIBLE[why],
    )
