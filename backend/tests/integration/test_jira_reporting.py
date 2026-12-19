"""Atlassian Personal Data Reporting for stored Jira account IDs.

Runs the reporter in the live code path against the offline Atlassian double (which
answers ``POST /app/report-accounts/`` with 204, or 200 and per-account statuses), through
PostgreSQL row-level security. Not a live Atlassian check.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterator
from datetime import timedelta
from email.utils import format_datetime
from typing import Any

import pytest
from sqlalchemy import text

from app.integrations import fakes, jira_oauth, jira_reporting
from app.integrations.http import Reply
from app.integrations.jira_reporting import (
    InvalidReport,
    JiraAccountReporter,
    parse_cycle_period,
    parse_report,
    parse_retry_after,
)
from tests.integration.conftest import DbHarness, owner_exec
from tests.integration.report_support import auth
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
    owner_exec(
        db,
        "UPDATE jira_report_state SET not_before = NULL, cycle_seconds = 604800,"
        " cycle_from_header = false",
    )


def run(h: J) -> Any:
    return JiraAccountReporter(h.service).run()


def reported(h: J) -> list[str]:
    return [e["accountId"] for batch in h.fake.jira_reports for e in batch]


def connection_of(h: J, ref: str) -> Any:
    return owner_exec(
        h.db,
        "SELECT state, generation, external_identity FROM integration_connections"
        " WHERE provider = 'jira' AND owner_user_id = :u",
        {"u": h.uid(ref)},
    ).one()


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


def test_rate_limit_marks_nothing_and_holds_until_retry_after(r: J) -> None:
    r.ready(FINANCE)
    r.fake.fail["jira"] = "rate_limited"  # 429 with Retry-After: 17
    outcome = run(r)
    r.fake.fail.pop("jira")
    assert outcome.rate_limited and outcome.reported == 0
    assert owner_exec(r.db, "SELECT count(*) FROM jira_account_reports").scalar_one() == 0
    sent = len(report_paths(r))
    # Stored app-wide: a new reporter (as after a worker restart) also waits.
    held = run(r)
    assert held.deferred and held.reported == 0 and len(report_paths(r)) == sent
    r.advance(timedelta(seconds=16))
    assert run(r).deferred and len(report_paths(r)) == sent
    r.advance(timedelta(seconds=2))
    assert run(r).reported == 1  # resumes on its own once the delay has passed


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


def test_answers_for_unsent_accounts_or_unknown_statuses_reject_the_whole_answer(r: J) -> None:
    # Codex review of PR #110: these used to be skipped and the rest recorded as reported.
    r.ready(FINANCE)
    r.fake.jira_account_status.update({OTHER_ACCOUNT: "closed", ACCOUNT: "suspended"})
    r.fake.jira_report_script.append(
        (
            200,
            {},
            {
                "accounts": [
                    {"accountId": OTHER_ACCOUNT, "status": "closed"},
                    {"accountId": ACCOUNT, "status": "suspended"},
                ]
            },
        )
    )
    outcome = run(r)
    assert outcome.invalid and outcome.closed == 0 and outcome.reported == 0
    assert r.connection().state == "connected"
    assert owner_exec(r.db, "SELECT count(*) FROM jira_account_reports").scalar_one() == 0


def test_parse_report_accepts_only_the_documented_shape() -> None:
    sent = {ACCOUNT, OTHER_ACCOUNT}

    def ok(status: int, body: Any) -> Reply:
        return Reply(status, {}, body)

    assert parse_report(ok(204, None), sent) == {}
    assert parse_report(
        ok(200, {"accounts": [{"accountId": ACCOUNT, "status": "closed"}]}), sent
    ) == {ACCOUNT: "closed"}
    # The same answer twice is still one answer.
    twice = {"accounts": [{"accountId": ACCOUNT, "status": "updated"}] * 2}
    assert parse_report(ok(200, twice), sent) == {ACCOUNT: "updated"}
    bad: list[tuple[int, Any, str]] = [
        (200, None, "not_an_accounts_object"),
        (200, [], "not_an_accounts_object"),
        (200, {}, "not_an_accounts_object"),
        (200, {"accounts": "x"}, "not_an_accounts_object"),
        (200, {"accounts": []}, "empty_accounts"),
        (200, {"accounts": [3]}, "entry_not_an_object"),
        (200, {"accounts": [{"accountId": ACCOUNT}]}, "entry_fields_missing"),
        (200, {"accounts": [{"accountId": 7, "status": "closed"}]}, "entry_fields_missing"),
        (
            200,
            {"accounts": [{"accountId": "someone-else-1", "status": "closed"}]},
            "unexpected_account",
        ),
        (200, {"accounts": [{"accountId": ACCOUNT, "status": "suspended"}]}, "unknown_status"),
        (
            200,
            {
                "accounts": [
                    {"accountId": ACCOUNT, "status": "closed"},
                    {"accountId": ACCOUNT, "status": "updated"},
                ]
            },
            "conflicting_entries",
        ),
        (202, {"accounts": [{"accountId": ACCOUNT, "status": "closed"}]}, "unexpected_status"),
    ]
    for status, body, code in bad:
        with pytest.raises(InvalidReport) as caught:
            parse_report(ok(status, body), sent)
        assert caught.value.code == code, (status, body)
    assert fakes.JIRA_SCOPES  # the double is the one the app is tested against


@pytest.mark.parametrize(
    "answer",
    [
        (200, {}, {"accounts": [{"accountId": ACCOUNT, "status": "closed"}, 3]}),  # Codex repro
        (200, {}, {"accounts": []}),
        (200, {}, {"accounts": [{"accountId": "5b10ac8d82e05b22cc7d4ef6", "status": "closed"}]}),
        (200, {}, {"accounts": [{"accountId": ACCOUNT, "status": "suspended"}]}),
        (200, {}, b"<html>proxy error</html>"),
        (202, {}, None),
    ],
)
def test_malformed_answer_is_never_recorded_or_acted_on(
    r: J, answer: tuple[int, dict[str, str], Any]
) -> None:
    r.ready(FINANCE)
    r.fake.jira_report_script.append(answer)
    outcome = run(r)
    assert outcome.reported == 0 and outcome.closed == 0 and outcome.failed == 1
    assert owner_exec(r.db, "SELECT count(*) FROM jira_account_reports").scalar_one() == 0
    assert r.connection().state == "connected"  # nothing erased on a bad answer
    # The next run sends the same account again and records the valid answer.
    assert run(r).reported == 1
    assert reported(r) == [ACCOUNT, ACCOUNT]
    assert owner_exec(r.db, "SELECT status FROM jira_account_reports").scalar_one() == "ok"


def test_cycle_period_header_sets_the_interval(r: J) -> None:
    r.ready(FINANCE)
    r.fake.jira_report_headers["Cycle-Period"] = "172800"  # two days, in seconds
    assert run(r).reported == 1
    state = "SELECT cycle_seconds, cycle_from_header FROM jira_report_state"
    assert tuple(owner_exec(r.db, state).one()) == (172800, True)
    r.advance(timedelta(days=1, hours=23))
    assert run(r).reported == 0
    r.advance(timedelta(hours=2))
    assert run(r).reported == 1  # shorter than the 7-day default
    # A longer period (ISO-8601 form): 14 days between reports of the same account.
    r.fake.jira_report_headers["Cycle-Period"] = "P14D"
    r.advance(timedelta(days=2, minutes=1))
    assert run(r).reported == 1
    assert owner_exec(r.db, state).one().cycle_seconds == 14 * 86400
    r.advance(timedelta(days=10))
    assert run(r).reported == 0
    r.advance(timedelta(days=4, minutes=1))
    assert run(r).reported == 1


@pytest.mark.parametrize("header", ["", "soon", "-5", "59", "P", "P999999D", "1e9", "7 days"])
def test_missing_or_malformed_cycle_period_keeps_the_stored_interval(r: J, header: str) -> None:
    r.ready(FINANCE)
    r.fake.jira_report_headers["Cycle-Period"] = header
    assert run(r).reported == 1
    state = "SELECT cycle_seconds, cycle_from_header FROM jira_report_state"
    assert tuple(owner_exec(r.db, state).one()) == (604800, False)


def test_parse_cycle_period_and_retry_after() -> None:
    now = fakes.fixed_now()
    assert parse_cycle_period("604800") == timedelta(days=7)
    assert parse_cycle_period("PT36H") == timedelta(hours=36)
    assert parse_cycle_period("p1dt12h") == timedelta(days=1, hours=12)
    assert parse_cycle_period("3599") is None and parse_cycle_period("PT59M") is None
    assert parse_cycle_period(str(366 * 86400)) is None
    assert parse_retry_after("120", now) == timedelta(seconds=120)
    assert parse_retry_after("0", now) == timedelta(seconds=1)
    assert parse_retry_after(str(30 * 86400), now) == timedelta(days=7)  # capped
    date = format_datetime(now + timedelta(minutes=5), usegmt=True)
    assert parse_retry_after(date, now) == timedelta(minutes=5)
    assert parse_retry_after("later", now) is None and parse_retry_after(None, now) is None


def test_rate_limit_without_retry_after_waits_an_hour(r: J) -> None:
    r.ready(FINANCE)
    r.fake.jira_report_script.append((429, {}, None))
    assert run(r).rate_limited
    r.advance(timedelta(minutes=59))
    assert run(r).deferred
    r.advance(timedelta(minutes=2))
    assert run(r).reported == 1


def test_server_error_with_retry_after_is_honoured(r: J) -> None:
    r.ready(FINANCE)
    r.fake.jira_report_script.append((503, {"Retry-After": "600"}, None))
    outcome = run(r)
    assert outcome.failed == 1 and not outcome.rate_limited
    r.advance(timedelta(minutes=9))
    assert run(r).deferred
    r.advance(timedelta(minutes=2))
    assert run(r).reported == 1


def test_overlapping_runs_report_once(r: J) -> None:
    r.ready(FINANCE)
    with r.service.engine.connect() as other:
        assert other.execute(
            text("SELECT pg_try_advisory_lock(:k)"), {"k": jira_reporting.LOCK_KEY}
        ).scalar_one()
        try:
            outcome = run(r)
            assert outcome.overlapping and report_paths(r) == []
        finally:
            other.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": jira_reporting.LOCK_KEY})
            other.commit()
    assert run(r).reported == 1


# -- erasure: atomic, recoverable, idempotent, scoped ---------------------------------------


EVIDENCE = "SELECT count(*) FROM integration_evidence WHERE provider = 'jira' AND user_id = :u"


def _clone_into_other_tenant(h: J) -> tuple[str, str]:
    """A Jira connection (disconnected: no token to report with) and an evidence row in
    the isolation-test tenant, copied with their own ids, holding a different account."""

    tenant = h.db.foundation.tenants["isolation-test"]
    owner = str(tenant.users["finance-admin"].id)
    conn_id, ev_id = str(uuid.uuid4()), str(uuid.uuid4())
    owner_exec(
        h.db,
        "INSERT INTO integration_connections SELECT (jsonb_populate_record("
        " NULL::integration_connections, to_jsonb(c) || jsonb_build_object('id', CAST(:c AS uuid),"
        " 'tenant_id', CAST(:t AS uuid), 'owner_user_id', CAST(:u AS uuid), 'created_by',"
        " CAST(:u AS uuid), 'external_identity', CAST(:a AS text), 'state', 'disconnected'))).*"
        " FROM integration_connections c WHERE c.provider = 'jira' AND c.owner_user_id = :f",
        {
            "c": conn_id,
            "t": tenant.id,
            "u": owner,
            "a": "712020:other-tenant-acct",
            "f": h.uid(FINANCE),
        },
    )
    owner_exec(
        h.db,
        "INSERT INTO integration_evidence SELECT (jsonb_populate_record("
        " NULL::integration_evidence, to_jsonb(e) || jsonb_build_object('id', CAST(:e AS uuid),"
        " 'tenant_id', CAST(:t AS uuid), 'user_id', CAST(:u AS uuid), 'connection_id',"
        " CAST(:c AS uuid), 'source_id', NULL))).* FROM integration_evidence e"
        " WHERE e.provider = 'jira'"
        " AND e.user_id = :f LIMIT 1",
        {"e": ev_id, "t": tenant.id, "u": owner, "c": conn_id, "f": h.uid(FINANCE)},
    )
    return conn_id, ev_id


def _snapshot(h: J, conn_id: str) -> Any:
    return owner_exec(
        h.db,
        "SELECT c.state, c.external_identity, c.generation,"
        " (SELECT count(*) FROM integration_evidence e WHERE e.connection_id = c.id) AS ev"
        " FROM integration_connections c WHERE c.id = :c",
        {"c": conn_id},
    ).one()


def test_failed_erasure_cuts_access_keeps_its_mark_and_the_next_run_finishes_it(
    r: J, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Two employees in NileTech with different accounts, and a third tenant.
    r.ready(FINANCE)
    assert r.connect(SALES, OTHER_ACCOUNT, "code-2").status_code == 200
    r.approve(SALES, OTHER_ACCOUNT)
    assert r.site(SALES, fakes.JIRA_CLOUD_ID).status_code == 200
    assert r.preview(FINANCE, OPEN).status_code == 200
    assert r.preview(SALES, OPEN).status_code == 200
    finance_ev = owner_exec(r.db, EVIDENCE, {"u": r.uid(FINANCE)}).scalar_one()
    sales_ev = owner_exec(r.db, EVIDENCE, {"u": r.uid(SALES)}).scalar_one()
    assert finance_ev > 0 and sales_ev > 0
    evidence_id = owner_exec(
        r.db,
        "SELECT id FROM integration_evidence WHERE provider = 'jira' AND user_id = :u LIMIT 1",
        {"u": r.uid(FINANCE)},
    ).scalar_one()
    other_conn, _ = _clone_into_other_tenant(r)
    other_before = _snapshot(r, other_conn)
    r.fake.jira_account_status[ACCOUNT] = "closed"

    # Fail inside the erasure transaction, after the evidence and connection changes.
    def boom(*_: Any, **__: Any) -> None:
        raise RuntimeError("injected failure")

    monkeypatch.setattr(jira_reporting, "record_audit_event", boom)
    first = run(r)
    assert first.closed == 1 and first.erase_failed == 1
    # Rolled back as a whole: the evidence and the account ID are still there, so the
    # work can be found again; access is already cut by the committed mark.
    assert owner_exec(r.db, EVIDENCE, {"u": r.uid(FINANCE)}).scalar_one() == finance_ev
    mark = owner_exec(
        r.db,
        "SELECT status, cardinality(connection_ids) AS n FROM jira_account_reports"
        " WHERE account_id = :a",
        {"a": ACCOUNT},
    ).one()
    assert mark.status == "closed" and mark.n == 1
    row = connection_of(r, FINANCE)
    assert row.state == "disconnected" and row.external_identity == ACCOUNT
    assert (
        owner_exec(
            r.db,
            "SELECT count(*) FROM integration_secrets s JOIN integration_connections c"
            " ON c.id = s.connection_id WHERE c.owner_user_id = :u",
            {"u": r.uid(FINANCE)},
        ).scalar_one()
        == 0
    )
    assert r.preview(FINANCE, OPEN).status_code == 403
    opened = r.client.get(
        f"/api/v1/connectors/evidence/{evidence_id}", headers=auth(r.token(FINANCE))
    ).json()
    assert opened["state"] == "revoked" and "url" not in opened

    # The next run finishes the erasure without asking Atlassian again.
    monkeypatch.undo()
    posts = len(report_paths(r))
    second = run(r)
    assert second.recovered == 1 and second.erase_failed == 0
    assert len(report_paths(r)) == posts
    assert owner_exec(r.db, EVIDENCE, {"u": r.uid(FINANCE)}).scalar_one() == 0
    assert (
        owner_exec(
            r.db, "SELECT count(*) FROM jira_account_reports WHERE account_id = :a", {"a": ACCOUNT}
        ).scalar_one()
        == 0
    )
    gone = connection_of(r, FINANCE)
    assert gone.external_identity is None and gone.state == "disconnected"
    assert (
        r.client.get(
            f"/api/v1/connectors/evidence/{evidence_id}", headers=auth(r.token(FINANCE))
        ).status_code
        == 404
    )

    # Idempotent: more runs (and a direct repeat) change nothing.
    audits = "SELECT count(*) FROM audit_events WHERE action = 'integration.jira_account_closed'"
    before = owner_exec(r.db, audits).scalar_one()
    JiraAccountReporter(r.service)._erase(r.tenant(), ACCOUNT)
    third = run(r)
    assert third.recovered == 0 and third.closed == 0
    assert owner_exec(r.db, audits).scalar_one() == before

    # Everyone else is untouched: the other employee and the other tenant.
    sales = connection_of(r, SALES)
    assert sales.state == "connected" and sales.external_identity == OTHER_ACCOUNT
    assert owner_exec(r.db, EVIDENCE, {"u": r.uid(SALES)}).scalar_one() == sales_ev
    assert r.preview(SALES, OPEN).status_code == 200
    mappings = "SELECT external_user_id FROM integration_identity_mappings WHERE provider = 'jira'"
    assert [m for (m,) in owner_exec(r.db, mappings).all()] == [OTHER_ACCOUNT]
    assert _snapshot(r, other_conn) == other_before


def test_erasure_failure_at_the_evidence_step_rolls_back(
    r: J, monkeypatch: pytest.MonkeyPatch
) -> None:
    r.ready(FINANCE)
    assert r.preview(FINANCE, OPEN).status_code == 200
    count = owner_exec(r.db, EVIDENCE, {"u": r.uid(FINANCE)}).scalar_one()
    r.fake.jira_account_status[ACCOUNT] = "closed"
    real = jira_oauth.delete_jira_evidence

    def fail_after_delete(conn: Any, owner: Any, ids: list[Any]) -> int:
        real(conn, owner, ids)
        raise RuntimeError("injected failure after the evidence delete")

    monkeypatch.setattr(jira_reporting, "delete_jira_evidence", fail_after_delete)
    assert run(r).erase_failed == 1
    assert owner_exec(r.db, EVIDENCE, {"u": r.uid(FINANCE)}).scalar_one() == count
    assert connection_of(r, FINANCE).external_identity == ACCOUNT
    monkeypatch.undo()
    assert run(r).recovered == 1
    assert owner_exec(r.db, EVIDENCE, {"u": r.uid(FINANCE)}).scalar_one() == 0


def test_pending_erasure_runs_even_while_retry_after_holds(r: J) -> None:
    r.ready(FINANCE)
    assert r.preview(FINANCE, OPEN).status_code == 200
    # A mark left by an earlier failed run, and a Retry-After in force.
    JiraAccountReporter(r.service)._mark_closed(r.tenant(), ACCOUNT)
    owner_exec(
        r.db,
        "UPDATE jira_report_state SET not_before = :t",
        {"t": fakes.fixed_now() + timedelta(hours=3)},
    )
    outcome = run(r)
    assert outcome.deferred and outcome.recovered == 1 and report_paths(r) == []
    assert owner_exec(r.db, EVIDENCE, {"u": r.uid(FINANCE)}).scalar_one() == 0


def test_reconnect_with_another_account_drops_the_old_accounts_evidence(r: J) -> None:
    r.ready(FINANCE)
    assert r.preview(FINANCE, OPEN).status_code == 200
    assert owner_exec(r.db, EVIDENCE, {"u": r.uid(FINANCE)}).scalar_one() > 0
    assert r.connect(FINANCE, OTHER_ACCOUNT, "code-9").status_code == 200
    # The old account ID is no longer stored or reported, so its evidence must not stay.
    assert owner_exec(r.db, EVIDENCE, {"u": r.uid(FINANCE)}).scalar_one() == 0
    assert connection_of(r, FINANCE).external_identity == OTHER_ACCOUNT


@pytest.mark.parametrize("already_reported", [False, True])
def test_same_account_in_two_tenants_is_reported_once_per_run(r: J, already_reported: bool) -> None:
    r.ready(FINANCE)
    assert r.preview(FINANCE, OPEN).status_code == 200
    other_conn, _ = _clone_into_other_tenant(r)
    owner_exec(
        r.db,
        "UPDATE integration_connections SET external_identity = :a, state = 'disconnected'"
        " WHERE id = :c",
        {"a": ACCOUNT, "c": other_conn},
    )
    if already_reported:
        owner_exec(
            r.db,
            "INSERT INTO jira_account_reports(tenant_id,account_id,status,reported_at)"
            " SELECT tenant_id,external_identity,'ok',:dt FROM integration_connections WHERE id=:c",
            {"c": other_conn, "dt": r.service.clock()},
        )
    r.fake.jira_account_status[ACCOUNT] = "closed"
    outcome = run(r)
    assert reported(r) == [ACCOUNT]  # sent once, by the tenant with a token
    assert outcome.closed == 2  # and the answer applied in both tenants
    assert _snapshot(r, other_conn).external_identity is None
    assert _snapshot(r, other_conn).ev == 0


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

    table = (
        "SELECT to_regclass('jira_account_reports') IS NOT NULL"
        " AND to_regclass('jira_report_state') IS NOT NULL"
    )
    with disposable_database(seed=True, revision="0038_web_approvals") as harness:
        assert owner_exec(harness, table).scalar_one() is False
        migrate(harness, "0039_jira_account_reports")
        assert owner_exec(harness, table).scalar_one() is True
        state = "SELECT cycle_seconds, not_before FROM jira_report_state"
        assert tuple(owner_exec(harness, state).one()) == (604800, None)
        config = Config("alembic.ini")
        config.attributes["url"] = harness.owner_url
        with pytest.MonkeyPatch.context() as env:
            env.setenv("EAIOS_APP_DB_ROLE", harness.app_role)
            env.setenv("EAIOS_REPORT_DB_ROLE", harness.report_role)
            command.downgrade(config, "0038_web_approvals")
            assert owner_exec(harness, table).scalar_one() is False
        migrate(harness, "0039_jira_account_reports")
        assert owner_exec(harness, table).scalar_one() is True


def test_the_beat_task_reports_with_its_own_engine(r: J, monkeypatch: pytest.MonkeyPatch) -> None:
    """The task's own engine and pool (not the app's): the run's lock connection and its
    work must fit, or every hourly run times out (found live after the first deploy)."""

    from app.integrations.service import IntegrationService
    from app.tasks import integrations as task

    r.ready(FINANCE)
    monkeypatch.setenv("DATABASE_URL", r.db.app_url)
    monkeypatch.setattr(task, "get_settings", lambda: r.service.settings)
    monkeypatch.setattr(
        task,
        "IntegrationService",
        lambda engine, settings: IntegrationService(engine, settings, transport=r.fake.transport()),
    )
    result = task.report_jira_accounts.run()
    assert result["reported"] == 1 and not result["overlapping"]
    assert reported(r) == [ACCOUNT]
