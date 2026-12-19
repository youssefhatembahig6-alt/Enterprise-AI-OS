"""Atlassian Personal Data Reporting for the Jira connector (OAuth 2.0 3LO apps).

The app stores Atlassian account IDs for longer than 24 hours: the account ``/me``
verified on each personal connection (``integration_connections.external_identity``,
with its label in ``external_account``) and the account an administrator approved for
each employee (``integration_identity_mappings``). Atlassian requires such apps to report
those accounts once per cycle and to act on the answer (user privacy developer guide,
checked 18 Dec 2026):

* ``POST https://api.atlassian.com/app/report-accounts/`` with
  ``{"accounts": [{"accountId", "updatedAt"}]}``, at most 90 accounts per request.
  ``updatedAt`` is the oldest time the app retrieved that account's data.
* ``204``: nothing to do. ``200``: ``{"accounts": [{"accountId", "status"}]}`` where
  ``closed`` means erase the account's personal data and ``updated`` means the stored
  copy is stale. ``429``: wait ``Retry-After`` seconds before calling again.
* An account is reported at most once per cycle: 7 days by default, or the period the
  ``Cycle-Period`` response header gives, which the app must follow instead.

Answers are validated strictly. A ``200`` whose body is not exactly that shape (not an
object with a non-empty ``accounts`` list of ``{accountId, status}`` entries; a status
other than ``closed``/``updated``; an account that was not in the request; the same
account with two different statuses) marks nothing reported and acts on nothing: the
batch is tried again by a later run. Any other success status is treated the same way.

On ``closed`` the account is first marked ``closed`` in ``jira_account_reports`` (with the
connections that held it), in its own committed transaction. One erasure transaction
then removes, in every connection and mapping of that account: the sealed tokens, the
account ID and label, the site list, the approved mapping, the Jira evidence the
connections produced (as each evidence owner, for the per-user row-level policy) and
the ``closed`` mark itself. Either all of it is gone or none of it is: a failure leaves
the mark, and every later run finishes pending erasures first, before (and regardless
of) any call to Atlassian. The connection ends ``disconnected`` with a new generation,
so saved briefs that cited it stop opening. On ``updated`` the stored label is dropped
(the next connect stores a fresh one); the account ID itself is unchanged.

``Retry-After`` (on 429, and on 5xx when sent) and the ``Cycle-Period`` are kept in the
app-wide ``jira_report_state`` row, so they survive worker restarts and apply to every
tenant (both concern the app's client). No report is sent before ``not_before``; the
hourly beat resumes on its first run after it. Only one run reports at a time (a
PostgreSQL advisory lock held for the run; a crashed worker releases it with its
connection). An account answered for one tenant is not sent again for another tenant
in the same run: the same answer is applied there.

The call needs a bearer token of the app. The beat task uses the access token of one
connected Jira employee in the tenant (refreshed through ``JiraConnect`` like a read),
because a 3LO app has no app-level token. A tenant whose stored accounts have no
connected employee to report with is skipped and logged. Nothing here logs a token or an
account ID.
"""

from __future__ import annotations

import logging
import re
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from typing import TYPE_CHECKING, Any
from uuid import UUID

from sqlalchemy import Connection, text

from app.db.engine import contextless_transaction, tenant_transaction
from app.integrations.http import Deadline, ProviderError, ProviderHttp, Reply
from app.integrations.jira_oauth import (
    ACCOUNT_ID,
    API_ORIGIN,
    JiraUnavailable,
    delete_jira_evidence,
)
from app.repositories.audit import record_audit_event

if TYPE_CHECKING:
    from app.integrations.service import IntegrationService

logger = logging.getLogger("eaios.integrations.jira_reporting")

REPORT_PATH = "/app/report-accounts/"
CYCLE = timedelta(days=7)  # Atlassian's default cycle period
MIN_CYCLE = timedelta(hours=1)  # the beat's own period; also the table's CHECK range
MAX_CYCLE = timedelta(days=365)
DEFAULT_RETRY_AFTER = timedelta(hours=1)  # a 429 without a usable Retry-After
MAX_RETRY_AFTER = timedelta(days=7)
BATCH = 90
STATUSES = frozenset({"closed", "updated"})
NO_SESSION = UUID(int=0)
LOCK_KEY = 0x4A495241_50445201  # "JIRAPDR" + 1: one reporting run at a time, app-wide


class InvalidReport(Exception):
    """Atlassian's answer is not the documented shape. ``code`` is safe to log."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True, slots=True)
class _System:
    """The ``Caller`` the token refresh needs: the connection's own owner, acting for
    the reporting job (no browser, no session)."""

    tenant_id: UUID
    user_id: UUID
    request_id: str | None
    session_id: UUID = NO_SESSION
    tenant_slug: str = ""
    tenant_name: str = ""
    email: str = ""
    display_name: str = "Jira account reporting"


@dataclass(frozen=True)
class _State:
    not_before: datetime | None
    cycle: timedelta


@dataclass
class ReportOutcome:
    tenants: int = 0
    reported: int = 0
    closed: int = 0
    updated: int = 0
    recovered: int = 0  # pending erasures finished from an earlier run
    erase_failed: int = 0
    skipped_no_token: int = 0
    rate_limited: bool = False
    deferred: bool = False  # Retry-After from an earlier answer still applies
    overlapping: bool = False  # another run held the lock
    invalid: bool = False
    failed: int = 0


class JiraAccountReporter:
    def __init__(self, service: IntegrationService) -> None:
        self.service = service

    def _now(self) -> datetime:
        return self.service.clock()

    # -- entry point -----------------------------------------------------------------

    def run(self) -> ReportOutcome:
        outcome = ReportOutcome()
        if not self.service.jira.configured():
            return outcome
        with self.service.engine.connect() as lock:
            got = lock.execute(text("SELECT pg_try_advisory_lock(:k)"), {"k": LOCK_KEY})
            held = bool(got.scalar_one())
            lock.commit()
            if not held:
                outcome.overlapping = True
                logger.info("jira_report_overlap")
                return outcome
            try:
                self._run(outcome)
            finally:
                lock.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": LOCK_KEY})
                lock.commit()
        return outcome

    def _run(self, outcome: ReportOutcome) -> None:
        with contextless_transaction(self.service.engine) as conn:
            tenants = [
                r.tenant_id
                for r in conn.execute(text("SELECT tenant_id FROM jira_account_report_tenants()"))
            ]
        # Erasures Atlassian already asked for need no call: finish them even while a
        # Retry-After holds the next report back.
        for tenant_id in tenants:
            self._finish_pending(tenant_id, outcome)
        state = self._state()
        if state.not_before is not None and self._now() < state.not_before:
            outcome.deferred = True
            return
        answered: dict[str, str] = {}
        visited: list[UUID] = []
        for tenant_id in tenants:
            outcome.tenants += 1
            visited.append(tenant_id)
            if not self._tenant(tenant_id, state.cycle, answered, outcome):
                break
        # A tenant visited before another tenant's answer for the same account (say one
        # with no token to report with) gets that answer too, in this run.
        for tenant_id in visited:
            self._apply_answered(tenant_id, state.cycle, answered, outcome)

    # -- app-wide state ----------------------------------------------------------------

    def _state(self) -> _State:
        with contextless_transaction(self.service.engine) as conn:
            row = conn.execute(
                text("SELECT not_before, cycle_seconds FROM jira_report_state WHERE id")
            ).one()
        return _State(row.not_before, timedelta(seconds=row.cycle_seconds))

    def _hold_until(self, not_before: datetime) -> None:
        with contextless_transaction(self.service.engine) as conn:
            conn.execute(
                text(
                    "UPDATE jira_report_state SET not_before = GREATEST("
                    " COALESCE(not_before, :t), :t), updated_at = now() WHERE id"
                ),
                {"t": not_before},
            )

    def _take_cycle(self, headers: dict[str, str]) -> None:
        raw = headers.get("cycle-period")
        if raw is None:
            return  # keep the period last given (7 days until Atlassian gives one)
        cycle = parse_cycle_period(raw)
        if cycle is None:
            logger.warning("jira_report_cycle_period_invalid")
            return
        with contextless_transaction(self.service.engine) as conn:
            conn.execute(
                text(
                    "UPDATE jira_report_state SET cycle_seconds = :s,"
                    " cycle_from_header = true, updated_at = now() WHERE id"
                ),
                {"s": int(cycle.total_seconds())},
            )

    # -- one tenant ------------------------------------------------------------------

    def _due(self, tenant_id: UUID, cycle: timedelta) -> dict[str, datetime]:
        """Stored account IDs not reported in the last cycle, with the oldest time each
        one's data was retrieved. Accounts with an erasure pending are not reported."""

        cutoff = self._now() - cycle
        with tenant_transaction(self.service.engine, tenant_id) as conn:
            # An account no longer stored anywhere needs no report row either (a pending
            # erasure keeps its row until the erasure has run).
            conn.execute(
                text(
                    "DELETE FROM jira_account_reports r WHERE r.status <> 'closed'"
                    " AND NOT EXISTS (SELECT 1 FROM integration_connections c"
                    "  WHERE c.provider = 'jira' AND c.external_identity = r.account_id)"
                    " AND NOT EXISTS (SELECT 1 FROM integration_identity_mappings m"
                    "  WHERE m.provider = 'jira' AND m.external_user_id = r.account_id)"
                )
            )
            rows = conn.execute(
                text(
                    "WITH stored AS ("
                    " SELECT external_identity AS account_id,"
                    "  COALESCE(connected_at, created_at) AS seen"
                    "  FROM integration_connections"
                    "  WHERE provider = 'jira' AND external_identity IS NOT NULL"
                    " UNION ALL"
                    " SELECT external_user_id, verified_at FROM integration_identity_mappings"
                    "  WHERE provider = 'jira')"
                    " SELECT s.account_id, min(s.seen) AS seen FROM stored s"
                    " LEFT JOIN jira_account_reports r ON r.account_id = s.account_id"
                    " WHERE r.account_id IS NULL"
                    "  OR (r.status <> 'closed' AND r.reported_at <= :cutoff)"
                    " GROUP BY s.account_id ORDER BY s.account_id"
                ),
                {"cutoff": cutoff},
            ).all()
        return {r.account_id: r.seen for r in rows if ACCOUNT_ID.fullmatch(r.account_id)}

    def _token(self, tenant_id: UUID) -> str | None:
        with tenant_transaction(self.service.engine, tenant_id) as conn:
            candidates = conn.execute(
                text(
                    "SELECT id, owner_user_id, generation FROM integration_connections"
                    " WHERE provider = 'jira' AND state = 'connected'"
                    " ORDER BY connected_at NULLS LAST, id"
                )
            ).all()
        for row in candidates:
            caller = _System(tenant_id, row.owner_user_id, f"jira-report-{uuid.uuid4()}")
            try:
                return self.service.jira.access_token(caller, row.id, row.generation)
            except JiraUnavailable:
                continue
        return None

    def _tenant(
        self,
        tenant_id: UUID,
        cycle: timedelta,
        answered: dict[str, str],
        outcome: ReportOutcome,
    ) -> bool:
        """Report this tenant's due accounts. False stops the whole run."""

        due = self._apply_answered(tenant_id, cycle, answered, outcome)
        if not due:
            return True
        token = self._token(tenant_id)
        if token is None:
            outcome.skipped_no_token += 1
            logger.warning(
                "jira_report_no_token", extra={"tenant_id": str(tenant_id), "accounts": len(due)}
            )
            return True
        accounts = sorted(due)
        for start in range(0, len(accounts), BATCH):
            batch = accounts[start : start + BATCH]
            body = {"accounts": [{"accountId": a, "updatedAt": _rfc3339(due[a])} for a in batch]}
            try:
                reply = self._post(token, body)
            except ProviderError as exc:
                return self._failed(tenant_id, exc, len(batch), outcome)
            try:
                statuses = parse_report(reply, set(batch))
            except InvalidReport as exc:
                outcome.invalid = True
                outcome.failed += len(batch)
                logger.warning(
                    "jira_report_invalid_answer",
                    extra={"code": exc.code, "status": reply.status, "tenant_id": str(tenant_id)},
                )
                return False  # nothing marked or acted on; a later run sends it again
            # A closure is app-wide, independent of the next report date or token
            # in each tenant. Persist all access cuts before any cleanup or later POST.
            closed = [a for a in batch if statuses.get(a) == "closed"]
            if closed:
                self._close_everywhere(closed, outcome)
            self._take_cycle(reply.headers)
            for account in batch:
                status = statuses.get(account, "ok")
                answered[account] = status
                if status != "closed":
                    self._apply(tenant_id, account, status, outcome)
                outcome.reported += 1
        return True

    def _apply_answered(
        self,
        tenant_id: UUID,
        cycle: timedelta,
        answered: dict[str, str],
        outcome: ReportOutcome,
    ) -> dict[str, datetime]:
        """Apply answers this run already has (the same account stored by another
        tenant) instead of reporting it twice in one cycle; return what is still due."""

        due = self._due(tenant_id, cycle)
        if not answered:
            return due
        for account in [a for a in due if a in answered]:
            self._apply(tenant_id, account, answered[account], outcome)
            del due[account]
        return due

    def _failed(
        self, tenant_id: UUID, exc: ProviderError, accounts: int, outcome: ReportOutcome
    ) -> bool:
        outcome.failed += accounts
        if exc.status == 429:
            outcome.rate_limited = True
            delay = parse_retry_after(exc.retry_after_raw, self._now()) or DEFAULT_RETRY_AFTER
            self._hold_until(self._now() + delay)
            logger.warning(
                "jira_report_rate_limited", extra={"retry_after_s": int(delay.total_seconds())}
            )
            return False  # Retry-After applies to the app, not to one tenant
        if exc.status is not None and exc.status >= 500:
            asked = parse_retry_after(exc.retry_after_raw, self._now())
            if asked is not None:
                self._hold_until(self._now() + asked)
            logger.warning("jira_report_failed", extra={"code": exc.code, "status": exc.status})
            return False  # Atlassian is failing: do not try the other tenants now
        logger.warning(
            "jira_report_failed",
            extra={"code": exc.code, "status": exc.status, "tenant_id": str(tenant_id)},
        )
        return True  # a token or request problem of this tenant only

    def _post(self, token: str, body: dict[str, Any]) -> Reply:
        s = self.service.settings
        http = ProviderHttp(
            API_ORIGIN,
            transport=self.service.transport,
            allow_local_http=False,
            max_bytes=min(s.integration_max_response_bytes, 256_000),
        )
        return http.exchange(
            "POST",
            REPORT_PATH,
            deadline=Deadline.start(self.service._budget()),
            headers={"Authorization": f"Bearer {token}"},
            json_body=body,
            retry=False,  # one attempt per run; the hourly beat is the retry
        )

    # -- actions on Atlassian's answer -----------------------------------------------

    def _apply(self, tenant_id: UUID, account: str, status: str, outcome: ReportOutcome) -> None:
        if status == "closed":
            self._mark_closed(tenant_id, account)
            self._finish_closed(tenant_id, account, outcome)
            return
        if status == "updated":
            self._refresh_label(tenant_id, account)
            outcome.updated += 1
        self._mark(tenant_id, account, status)

    def _finish_closed(self, tenant_id: UUID, account: str, outcome: ReportOutcome) -> None:
        outcome.closed += 1
        try:
            self._erase(tenant_id, account)
        except Exception:
            # The mark stays: the next run finishes the erasure before anything else.
            outcome.erase_failed += 1
            logger.exception("jira_account_erase_failed", extra={"tenant_id": str(tenant_id)})

    def _finish_pending(self, tenant_id: UUID, outcome: ReportOutcome) -> None:
        with tenant_transaction(self.service.engine, tenant_id) as conn:
            pending = [
                r.account_id
                for r in conn.execute(
                    text(
                        "SELECT account_id FROM jira_account_reports WHERE status = 'closed'"
                        " ORDER BY account_id"
                    )
                )
            ]
        for account in pending:
            try:
                self._erase(tenant_id, account)
                outcome.recovered += 1
            except Exception:
                outcome.erase_failed += 1
                logger.exception("jira_account_erase_failed", extra={"tenant_id": str(tenant_id)})

    def _mark(self, tenant_id: UUID, account: str, status: str) -> None:
        with tenant_transaction(self.service.engine, tenant_id) as conn:
            conn.execute(
                text(
                    "INSERT INTO jira_account_reports (tenant_id, account_id, reported_at,"
                    " status) VALUES (:t, :a, :now, :s) ON CONFLICT (tenant_id, account_id)"
                    " DO UPDATE SET reported_at = EXCLUDED.reported_at,"
                    " status = EXCLUDED.status, connection_ids = '{}'"
                    " WHERE jira_account_reports.status <> 'closed'"
                ),
                {"t": tenant_id, "a": account, "now": self._now(), "s": status},
            )

    def _mark_closed(self, tenant_id: UUID, account: str) -> None:
        """Commit the erasure request first, with the connections that hold the account
        now, so the erasure can always be found and finished later. The same transaction
        already cuts access (tokens deleted, connection disconnected with a new
        generation), so a failed erasure never leaves a closed account readable; the
        account ID stays until the erasure has removed everything else."""

        with tenant_transaction(self.service.engine, tenant_id) as conn:
            self._cut_access(conn, tenant_id, account)

    def _close_everywhere(self, accounts: list[str], outcome: ReportOutcome) -> None:
        pending: list[tuple[UUID, str]] = []
        with contextless_transaction(self.service.engine) as conn:
            tenants = (
                conn.execute(
                    text("SELECT tenant_id FROM jira_account_report_tenants() ORDER BY tenant_id")
                )
                .scalars()
                .all()
            )
            for tenant in tenants:
                # Tenant IDs come exclusively from the restricted reporting lookup.
                conn.execute(
                    text("SELECT set_config('app.tenant_id', :t, true)"), {"t": str(tenant)}
                )
                stored = (
                    conn.execute(
                        text(
                            "SELECT external_identity FROM integration_connections"
                            " WHERE provider = 'jira' AND external_identity = ANY(:ids)"
                            " UNION SELECT external_user_id FROM integration_identity_mappings"
                            " WHERE provider = 'jira' AND external_user_id = ANY(:ids)"
                        ),
                        {"ids": accounts},
                    )
                    .scalars()
                    .all()
                )
                for account in stored:
                    self._cut_access(conn, tenant, account)
                    pending.append((tenant, account))
        for tenant, account in pending:
            self._finish_closed(tenant, account, outcome)

    def _cut_access(self, conn: Connection, tenant_id: UUID, account: str) -> None:
        cut = conn.execute(
            text(
                "UPDATE integration_connections SET state = 'disconnected',"
                " generation = generation + 1, last_error_code = 'account_closed',"
                " disconnected_at = COALESCE(disconnected_at, now()), updated_at = now()"
                " WHERE provider = 'jira' AND external_identity = :a"
                " AND state <> 'disconnected' RETURNING id"
            ),
            {"a": account},
        ).all()
        if cut:
            conn.execute(
                text(
                    "DELETE FROM integration_secrets"
                    " WHERE connection_id = ANY(CAST(:ids AS uuid[]))"
                ),
                {"ids": [str(r.id) for r in cut]},
            )
        conn.execute(
            text(
                "INSERT INTO jira_account_reports (tenant_id, account_id, reported_at,"
                " status, connection_ids) SELECT :t, :a, :now, 'closed',"
                " COALESCE(array_agg(c.id), '{}') FROM integration_connections c"
                " WHERE c.provider = 'jira' AND c.external_identity = :a"
                " ON CONFLICT (tenant_id, account_id) DO UPDATE SET status = 'closed',"
                " reported_at = EXCLUDED.reported_at, connection_ids = ARRAY("
                "  SELECT DISTINCT unnest(jira_account_reports.connection_ids"
                "   || EXCLUDED.connection_ids))"
            ),
            {"t": tenant_id, "a": account, "now": self._now()},
        )

    def _erase(self, tenant_id: UUID, account: str) -> None:
        """Atlassian closed the account: remove everything stored about it, in one
        transaction (idempotent: a second run over the same account changes nothing)."""

        with tenant_transaction(self.service.engine, tenant_id) as conn:
            marked = conn.execute(
                text(
                    "SELECT connection_ids FROM jira_account_reports"
                    " WHERE account_id = :a AND status = 'closed' FOR UPDATE"
                ),
                {"a": account},
            ).scalar_one_or_none()
            owners = conn.execute(
                text(
                    "SELECT id, owner_user_id, external_identity FROM integration_connections"
                    " WHERE provider = 'jira' AND (external_identity = :a"
                    "  OR id = ANY(CAST(:ids AS uuid[]))) ORDER BY id FOR UPDATE"
                ),
                {"a": account, "ids": [str(i) for i in (marked or [])]},
            ).all()
            mapped = conn.execute(
                text(
                    "DELETE FROM integration_identity_mappings WHERE provider = 'jira'"
                    " AND external_user_id = :a RETURNING user_id"
                ),
                {"a": account},
            ).all()
            for row in owners:
                if row.external_identity not in (None, account):
                    # Reconnected with another account since the mark: that account's
                    # connection and evidence stay (the reconnect already deleted the
                    # closed account's evidence, see ``JiraConnect._bind``).
                    continue
                delete_jira_evidence(conn, row.owner_user_id, [row.id])
                conn.execute(
                    text("DELETE FROM integration_secrets WHERE connection_id = :id"),
                    {"id": row.id},
                )
                conn.execute(
                    text(
                        "UPDATE integration_connections SET state = 'disconnected',"
                        " generation = generation + 1, external_identity = NULL,"
                        " external_account = NULL, metadata = '{}'::jsonb,"
                        " last_error_code = 'account_closed',"
                        " disconnected_at = COALESCE(disconnected_at, now()),"
                        " updated_at = now() WHERE id = :id"
                    ),
                    {"id": row.id},
                )
            users = sorted({r.owner_user_id for r in owners} | {r.user_id for r in mapped})
            for user_id in users:
                record_audit_event(
                    conn,
                    request_id=None,
                    tenant_id=tenant_id,
                    user_id=user_id,
                    event_type="integration.jira_account_closed",
                    action="integration.jira_account_closed",
                    decision="allow",
                    reason="atlassian_account_closed",
                    details={"provider": "jira"},
                )
            # Last, in the same transaction: the account ID is not kept here either.
            conn.execute(
                text("DELETE FROM jira_account_reports WHERE account_id = :a"), {"a": account}
            )

    def _refresh_label(self, tenant_id: UUID, account: str) -> None:
        """Atlassian says the stored copy is stale: drop the stored label. The next
        connect reads a fresh one from ``/me``."""

        with tenant_transaction(self.service.engine, tenant_id) as conn:
            conn.execute(
                text(
                    "UPDATE integration_connections SET external_account = NULL,"
                    " updated_at = now() WHERE provider = 'jira' AND external_identity = :a"
                ),
                {"a": account},
            )


def _rfc3339(value: datetime) -> str:
    return value.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def parse_report(reply: Reply, sent: set[str]) -> dict[str, str]:
    """The actions Atlassian asks for, by account. Raises ``InvalidReport`` for anything
    but a ``204`` or a ``200`` of exactly the documented shape."""

    if reply.status == 204:
        return {}
    if reply.status != 200:
        raise InvalidReport("unexpected_status")
    answer = reply.payload
    if not isinstance(answer, dict) or not isinstance(answer.get("accounts"), list):
        raise InvalidReport("not_an_accounts_object")
    entries = answer["accounts"]
    if not entries:
        raise InvalidReport("empty_accounts")  # "nothing to do" is a 204, not an empty 200
    out: dict[str, str] = {}
    for entry in entries:
        if not isinstance(entry, dict):
            raise InvalidReport("entry_not_an_object")
        account, status = entry.get("accountId"), entry.get("status")
        if not isinstance(account, str) or not isinstance(status, str):
            raise InvalidReport("entry_fields_missing")
        if account not in sent:
            raise InvalidReport("unexpected_account")
        if status not in STATUSES:
            raise InvalidReport("unknown_status")
        if out.setdefault(account, status) != status:
            raise InvalidReport("conflicting_entries")
    return out


_ISO_DURATION = re.compile(
    r"P(?:(?P<d>\d{1,4})D)?(?:T(?:(?P<h>\d{1,6})H)?(?:(?P<m>\d{1,8})M)?(?:(?P<s>\d{1,10})S)?)?"
)


def parse_cycle_period(raw: str) -> timedelta | None:
    """The ``Cycle-Period`` header. Atlassian does not document its format; it is read
    as whole seconds (like ``Retry-After``) or an ISO-8601 duration of days, hours,
    minutes and seconds. Anything else, or a period outside one hour to 365 days, is
    refused (None) and the period last stored stays."""

    value = raw.strip()
    period: timedelta | None = None
    if value.isdigit() and len(value) <= 10:
        period = timedelta(seconds=int(value))
    elif (match := _ISO_DURATION.fullmatch(value.upper())) and any(match.groupdict().values()):
        parts = {k: int(v or 0) for k, v in match.groupdict().items()}
        period = timedelta(
            days=parts["d"], hours=parts["h"], minutes=parts["m"], seconds=parts["s"]
        )
    if period is None or not MIN_CYCLE <= period <= MAX_CYCLE:
        return None
    return period


def parse_retry_after(raw: str | None, now: datetime) -> timedelta | None:
    """``Retry-After`` as delay-seconds (what Atlassian documents) or an HTTP date.
    None when absent or unreadable; capped at seven days."""

    if raw is None:
        return None
    value = raw.strip()
    delay: timedelta | None = None
    if value.isdigit() and len(value) <= 10:
        delay = timedelta(seconds=int(value))
    else:
        try:
            when = parsedate_to_datetime(value)
        except (TypeError, ValueError, IndexError):
            when = None
        if when is not None:
            when = when if when.tzinfo else when.replace(tzinfo=UTC)
            delay = max(timedelta(0), when - now)
    if delay is None:
        return None
    return min(max(delay, timedelta(seconds=1)), MAX_RETRY_AFTER)


__all__ = [
    "BATCH",
    "CYCLE",
    "REPORT_PATH",
    "InvalidReport",
    "JiraAccountReporter",
    "ReportOutcome",
    "parse_cycle_period",
    "parse_report",
    "parse_retry_after",
]
