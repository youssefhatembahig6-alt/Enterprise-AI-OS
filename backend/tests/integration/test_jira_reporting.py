"""Atlassian Personal Data Reporting for stored Jira account IDs.

Runs the reporter in the live code path against the offline Atlassian double (which
answers ``POST /app/report-accounts/`` with 204, or 200 and per-account statuses), through
PostgreSQL row-level security. Not a live Atlassian check.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import timedelta
from typing import Any

import pytest

from app.integrations import fakes, jira_reporting
from app.integrations.jira_reporting import JiraAccountReporter
from tests.integration.conftest import DbHarness, owner_exec
from tests.integration.test_jira_oauth import (  # noqa: F401 - fixtures
    ACCOUNT,
    FINANCE,
    OPEN,
    OTHER_ACCOUNT,
    SALES,
    J,
    db,
    j,
)


@pytest.fixture
def r(j: J, db: DbHarness) -> Iterator[J]:  # noqa: F811
    yield j
    owner_exec(db, "DELETE FROM jira_account_reports")


def run(h: J) -> Any:
    return JiraAccountReporter(h.service).run()


def reported(h: J) -> list[str]:
    return [e["accountId"] for batch in h.fake.jira_reports for e in batch]


def report_paths(h: J) -> list[Any]:
    return [x for x in h.fake.requests if x.path == "/app/report-accounts/"]


def test_reports_every_stored_account_once_per_cycle(r: J) -> None:
    r.ready(FINANCE)
    outcome = run(r)
    assert outcome.reported == 1 and outcome.closed == 0
    assert reported(r) == [ACCOUNT]
    call = report_paths(r)[0]
    assert call.method == "POST" and call.headers["authorization"].startswith("Bearer ")
    entry = json.loads(call.body)["accounts"][0]
    assert entry["accountId"] == ACCOUNT and entry["updatedAt"].endswith("Z")
    # 204 marks the account reported: nothing again inside the 7-day cycle ...
    assert run(r).reported == 0 and len(report_paths(r)) == 1
    r.advance(timedelta(days=6, hours=23))
    assert run(r).reported == 0
    # ... and once more after it.
    r.advance(timedelta(hours=2))
    assert run(r).reported == 1 and len(report_paths(r)) == 2


def test_closed_account_is_erased_everywhere(r: J) -> None:
    r.ready(FINANCE)
    assert r.preview(FINANCE, OPEN).status_code == 200
    evidence = "SELECT count(*) FROM integration_evidence WHERE provider = 'jira'"
    assert owner_exec(r.db, evidence).scalar_one() > 0
    r.fake.jira_account_status[ACCOUNT] = "closed"

    outcome = run(r)

    assert outcome.closed == 1
    row = owner_exec(
        r.db,
        "SELECT state, external_identity, external_account, metadata, last_error_code,"
        " (SELECT count(*) FROM integration_secrets s WHERE s.connection_id = c.id) AS secrets"
        " FROM integration_connections c WHERE provider = 'jira'",
    ).one()
    assert row.state == "disconnected" and row.last_error_code == "account_closed"
    assert row.external_identity is None and row.external_account is None
    assert row.metadata == {} and row.secrets == 0
    assert owner_exec(r.db, evidence).scalar_one() == 0
    mappings = "SELECT count(*) FROM integration_identity_mappings WHERE provider = 'jira'"
    assert owner_exec(r.db, mappings).scalar_one() == 0
    # The account ID is not kept in the report table either.
    assert owner_exec(r.db, "SELECT count(*) FROM jira_account_reports").scalar_one() == 0
    audit = owner_exec(
        r.db,
        "SELECT count(*) FROM audit_events WHERE action = 'integration.jira_account_closed'",
    ).scalar_one()
    assert audit >= 1
    # Reads stop; nothing is left to report.
    assert r.preview(FINANCE, OPEN).status_code == 403
    assert r.card(FINANCE)["state"] != "connected"
    r.advance(timedelta(days=8))
    assert run(r).reported == 0


def test_updated_account_drops_the_stored_label_only(r: J) -> None:
    r.ready(FINANCE)
    r.fake.jira_account_status[ACCOUNT] = "updated"
    assert run(r).updated == 1
    row = r.connection()
    assert row.state == "connected" and row.external_identity == ACCOUNT
    label = "SELECT external_account FROM integration_connections WHERE provider = 'jira'"
    assert owner_exec(r.db, label).scalar_one() is None
    assert r.preview(FINANCE, OPEN).status_code == 200


def test_rate_limit_marks_nothing(r: J) -> None:
    r.ready(FINANCE)
    r.fake.fail["jira"] = "rate_limited"
    outcome = run(r)
    r.fake.fail.pop("jira")
    assert outcome.rate_limited and outcome.reported == 0
    assert owner_exec(r.db, "SELECT count(*) FROM jira_account_reports").scalar_one() == 0
    assert run(r).reported == 1  # the next run reports it


def test_batches_and_mapping_only_accounts(r: J, monkeypatch: pytest.MonkeyPatch) -> None:
    r.ready(FINANCE)
    r.approve(SALES, OTHER_ACCOUNT)  # an approved account with no connection yet
    monkeypatch.setattr(jira_reporting, "BATCH", 1)
    assert run(r).reported == 2
    assert [len(b) for b in r.fake.jira_reports] == [1, 1]
    assert sorted(reported(r)) == sorted([ACCOUNT, OTHER_ACCOUNT])


def test_no_connected_token_sends_nothing(r: J) -> None:
    r.approve(FINANCE)  # stored account ID, but nobody is connected
    outcome = run(r)
    assert outcome.skipped_no_token == 1 and report_paths(r) == []


def test_answers_for_unsent_accounts_or_unknown_statuses_are_ignored(r: J) -> None:
    r.ready(FINANCE)
    r.fake.jira_account_status.update({OTHER_ACCOUNT: "closed", ACCOUNT: "suspended"})
    outcome = run(r)
    assert outcome.closed == 0 and outcome.reported == 1
    assert r.connection().state == "connected"


def test_parse_is_strict() -> None:
    sent = {ACCOUNT}
    assert jira_reporting._parse(None, sent) == {}
    assert jira_reporting._parse({"accounts": "x"}, sent) == {}
    assert jira_reporting._parse(
        {"accounts": [{"accountId": ACCOUNT, "status": "closed"}, 3]}, sent
    ) == {ACCOUNT: "closed"}
    assert fakes.JIRA_SCOPES  # the double is the one the app is tested against


def test_beat_runs_the_report_hourly() -> None:
    from app.tasks.worker import celery_app

    entry = celery_app.conf.beat_schedule["report-jira-accounts"]
    assert entry["task"] == "app.tasks.integrations.report_jira_accounts"
    assert entry["schedule"] == 3600.0
    assert timedelta(days=7) == jira_reporting.CYCLE and jira_reporting.BATCH == 90


def test_migration_0039_round_trip() -> None:
    from alembic import command
    from alembic.config import Config

    from tests.integration.conftest import disposable_database, migrate

    table = "SELECT to_regclass('jira_account_reports') IS NOT NULL"
    with disposable_database(seed=True, revision="0038_web_approvals") as harness:
        assert owner_exec(harness, table).scalar_one() is False
        migrate(harness, "0039_jira_account_reports")
        assert owner_exec(harness, table).scalar_one() is True
        config = Config("alembic.ini")
        config.attributes["url"] = harness.owner_url
        with pytest.MonkeyPatch.context() as env:
            env.setenv("EAIOS_APP_DB_ROLE", harness.app_role)
            env.setenv("EAIOS_REPORT_DB_ROLE", harness.report_role)
            command.downgrade(config, "0038_web_approvals")
            assert owner_exec(harness, table).scalar_one() is False
        migrate(harness, "0039_jira_account_reports")
        assert owner_exec(harness, table).scalar_one() is True
