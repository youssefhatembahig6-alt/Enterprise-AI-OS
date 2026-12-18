"""Atlassian Personal Data Reporting for the Jira connector (OAuth 2.0 3LO apps).

The app stores Atlassian account IDs for longer than 24 hours: the account ``/me``
verified on each personal connection (``integration_connections.external_identity``,
with its label in ``external_account``) and the account an administrator approved for
each employee (``integration_identity_mappings``). Atlassian requires such apps to report
those accounts once per cycle and to act on the answer:

* ``POST https://api.atlassian.com/app/report-accounts/`` with
  ``{"accounts": [{"accountId", "updatedAt"}]}``, at most 90 accounts per request.
  ``updatedAt`` is the oldest time the app retrieved that account's data.
* ``204``: nothing to do. ``200``: ``{"accounts": [{"accountId", "status"}]}`` where
  ``closed`` means erase the account's personal data and ``updated`` means the stored
  copy is stale. ``429``: wait ``Retry-After`` seconds.
* An account is reported at most once per cycle (7 days).

On ``closed`` this module erases, in every connection and mapping of that account: the
sealed tokens, the account ID and label, the site list, the approved mapping and the
Jira evidence the connection produced. The connection ends ``disconnected`` (a new
generation, so saved briefs that cited it stop opening). On ``updated`` it drops the
stored label (the next connect stores a fresh one); the account ID itself is unchanged.

The call needs a bearer token of the app. The beat task uses the access token of one
connected Jira employee in the tenant (refreshed through ``JiraConnect`` like a read),
because a 3LO app has no app-level token. Nothing here logs a token or an account ID.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any
from uuid import UUID

from sqlalchemy import text

from app.db.engine import contextless_transaction, tenant_transaction
from app.integrations.http import Deadline, ProviderError, ProviderHttp
from app.integrations.jira_oauth import ACCOUNT_ID, API_ORIGIN, JiraUnavailable
from app.repositories.audit import record_audit_event

if TYPE_CHECKING:
    from app.integrations.service import IntegrationService

logger = logging.getLogger("eaios.integrations.jira_reporting")

REPORT_PATH = "/app/report-accounts/"
CYCLE = timedelta(days=7)
BATCH = 90
STATUSES = frozenset({"closed", "updated"})
NO_SESSION = UUID(int=0)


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


@dataclass
class ReportOutcome:
    tenants: int = 0
    reported: int = 0
    closed: int = 0
    updated: int = 0
    skipped_no_token: int = 0
    rate_limited: bool = False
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
        with contextless_transaction(self.service.engine) as conn:
            tenants = [
                r.tenant_id
                for r in conn.execute(text("SELECT tenant_id FROM jira_account_report_tenants()"))
            ]
        for tenant_id in tenants:
            outcome.tenants += 1
            self._tenant(tenant_id, outcome)
            if outcome.rate_limited:
                break  # Retry-After applies to the app, not to one tenant
        return outcome

    # -- one tenant ------------------------------------------------------------------

    def _due(self, tenant_id: UUID) -> dict[str, datetime]:
        """Stored account IDs not reported in the last cycle, with the oldest time each
        one's data was retrieved."""

        cutoff = self._now() - CYCLE
        with tenant_transaction(self.service.engine, tenant_id) as conn:
            # An account no longer stored anywhere needs no report row either.
            conn.execute(
                text(
                    "DELETE FROM jira_account_reports r WHERE NOT EXISTS ("
                    " SELECT 1 FROM integration_connections c WHERE c.provider = 'jira'"
                    " AND c.external_identity = r.account_id) AND NOT EXISTS ("
                    " SELECT 1 FROM integration_identity_mappings m WHERE m.provider = 'jira'"
                    " AND m.external_user_id = r.account_id)"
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
                    " WHERE r.reported_at IS NULL OR r.reported_at <= :cutoff"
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

    def _tenant(self, tenant_id: UUID, outcome: ReportOutcome) -> None:
        due = self._due(tenant_id)
        if not due:
            return
        token = self._token(tenant_id)
        if token is None:
            outcome.skipped_no_token += 1
            logger.info("jira_report_no_token", extra={"tenant_id": str(tenant_id)})
            return
        accounts = sorted(due)
        for start in range(0, len(accounts), BATCH):
            batch = accounts[start : start + BATCH]
            body = {"accounts": [{"accountId": a, "updatedAt": _rfc3339(due[a])} for a in batch]}
            try:
                answer = self._post(token, body)
            except ProviderError as exc:
                if exc.status == 429:
                    outcome.rate_limited = True
                    logger.warning(
                        "jira_report_rate_limited", extra={"retry_after": exc.retry_after}
                    )
                    return
                outcome.failed += len(batch)
                logger.warning("jira_report_failed", extra={"code": exc.code, "status": exc.status})
                return  # nothing is marked reported: the next run tries again
            statuses = _parse(answer, set(batch))
            for account in batch:
                status = statuses.get(account, "ok")
                if status == "closed":
                    # No report row either: the account ID is not kept anywhere.
                    self._erase(tenant_id, account)
                    outcome.closed += 1
                else:
                    if status == "updated":
                        self._refresh_label(tenant_id, account)
                        outcome.updated += 1
                    self._mark(tenant_id, account, status)
                outcome.reported += 1

    def _post(self, token: str, body: dict[str, Any]) -> Any:
        s = self.service.settings
        http = ProviderHttp(
            API_ORIGIN,
            transport=self.service.transport,
            allow_local_http=False,
            max_bytes=min(s.integration_max_response_bytes, 256_000),
        )
        return http.request(
            "POST",
            REPORT_PATH,
            deadline=Deadline.start(self.service._budget()),
            headers={"Authorization": f"Bearer {token}"},
            json_body=body,
            retry=False,  # one attempt per run; the hourly beat is the retry
        )

    # -- actions on Atlassian's answer -----------------------------------------------

    def _mark(self, tenant_id: UUID, account: str, status: str) -> None:
        with tenant_transaction(self.service.engine, tenant_id) as conn:
            conn.execute(
                text(
                    "INSERT INTO jira_account_reports (tenant_id, account_id, reported_at,"
                    " status) VALUES (:t, :a, :now, :s) ON CONFLICT (tenant_id, account_id)"
                    " DO UPDATE SET reported_at = EXCLUDED.reported_at,"
                    " status = EXCLUDED.status"
                ),
                {"t": tenant_id, "a": account, "now": self._now(), "s": status},
            )

    def _erase(self, tenant_id: UUID, account: str) -> None:
        """Atlassian closed the account: remove everything stored about it."""

        with tenant_transaction(self.service.engine, tenant_id) as conn:
            conn.execute(
                text("DELETE FROM jira_account_reports WHERE account_id = :a"), {"a": account}
            )
            owners = conn.execute(
                text(
                    "SELECT id, owner_user_id FROM integration_connections"
                    " WHERE provider = 'jira' AND external_identity = :a FOR UPDATE"
                ),
                {"a": account},
            ).all()
            mapped = conn.execute(
                text(
                    "DELETE FROM integration_identity_mappings WHERE provider = 'jira'"
                    " AND external_user_id = :a RETURNING user_id"
                ),
                {"a": account},
            ).all()
            for row in owners:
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
            users = {r.owner_user_id for r in owners} | {r.user_id for r in mapped}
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
        # Evidence rows are personal (row-level security by user): delete as each owner.
        for row in owners:
            with tenant_transaction(self.service.engine, tenant_id, row.owner_user_id) as conn:
                conn.execute(
                    text(
                        "DELETE FROM integration_evidence WHERE provider = 'jira'"
                        " AND connection_id = :id"
                    ),
                    {"id": row.id},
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


def _parse(answer: Any, sent: set[str]) -> dict[str, str]:
    """``None`` (204) means no action. Entries for accounts not sent, or with an unknown
    status, are ignored rather than acted on."""

    if answer is None:
        return {}
    entries = answer.get("accounts") if isinstance(answer, dict) else None
    out: dict[str, str] = {}
    for entry in entries if isinstance(entries, list) else []:
        if not isinstance(entry, dict):
            continue
        account, status = entry.get("accountId"), entry.get("status")
        if account in sent and status in STATUSES:
            out[str(account)] = str(status)
    return out


__all__ = ["BATCH", "CYCLE", "REPORT_PATH", "JiraAccountReporter", "ReportOutcome"]
