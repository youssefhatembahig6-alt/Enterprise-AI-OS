"""Owner-approved live and point-in-time numeric summaries. See docs/contracts/dashboard.md."""

from __future__ import annotations

import json
from datetime import date
from typing import Any
from uuid import UUID

from sqlalchemy import Connection, Engine, text

from app.db.engine import tenant_transaction
from app.reporting import store
from app.reporting.access import authorize_dataset
from app.reporting.board_access import LEDGER, TOPICS
from app.reporting.board_documents import department_sections, readable
from app.reporting.board_ledger import ledger_sections
from app.reporting.coverage import cutoff
from app.reporting.executor import ReportExecutor
from app.repositories.audit import record_audit_event
from app.repositories.identity import load_subject
from app.schemas.boards import BoardSection
from app.security.policy import Capability, Subject, covers
from app.tenancy.config import pack_enabled


class Refused(Exception):
    """The publication is not allowed or has nothing to publish; nothing was written."""


DEPARTMENTS = {
    "executive": {"executive-management", "finance"},
    "sales": {"sales"},
    "targets": {"sales"},
    "operations": {"operations"},
    "offices": {"operations"},
    "engineering": {"engineering"},
    "support": {"customer-support"},
    "legal": {"legal"},
    "hr": {"hr"},
}


def _binding(subject: Subject) -> dict[str, str | None]:
    return {
        "department": subject.department,
        "country": subject.country,
        "clearance": subject.clearance,
    }


def _prepare(
    conn: Connection,
    source: UUID,
    recipient: UUID,
    topic: str,
) -> tuple[dict[str, object], dict[str, Any] | None, list[BoardSection]]:
    publisher = load_subject(conn, source)
    target = load_subject(conn, recipient)
    if not (
        publisher
        and publisher.active
        and target
        and target.active
        and source != recipient
        and target.department in DEPARTMENTS[topic]
        and target.country
        and target.clearance
        and (
            covers(target, Capability.IDENTITY_ADMIN, target.department)
            or covers(target, Capability.RESOURCE_READ, target.department)
        )
    ):
        raise Refused("Ineligible source or recipient")
    if not pack_enabled(conn, "report" if topic in LEDGER else "documents"):
        raise Refused("Source pack disabled")
    # A publication never overrides a direct or group denial. Check all grants
    # in the source department, conservatively including unrelated documents.
    departments = ["finance", "sales"] if topic in LEDGER else [target.department]
    binding: dict[str, object] = {"source": _binding(publisher), "recipient": _binding(target)}
    denied = conn.execute(
        text("""
        SELECT EXISTS (SELECT 1 FROM resource_grants g JOIN resources r ON r.id=g.resource_id
          WHERE g.effect='deny' AND r.department=ANY(:departments) AND
          (g.user_id=:u OR g.group_id IN (SELECT group_id FROM group_memberships WHERE user_id=:u)))
    """),
        {"departments": departments, "u": recipient},
    ).scalar_one()
    if denied:
        raise Refused("Explicit denial")
    if topic in LEDGER:
        profile = store.load_profile(conn, "sales.fulfilled")
        if (
            not profile
            or profile.included_statuses != ("FULFILLED",)
            or not authorize_dataset(conn, source, profile.resource_id).allowed
        ):
            raise Refused("Publisher needs a verified reporting dataset")
        binding["dataset"] = str(profile.resource_id)
        data = store.dataset_info(conn, source)
        if not data:
            raise Refused("No dataset")
        return binding, data, []
    if publisher.department != target.department or (
        topic == "legal" and publisher.country != target.country
    ):
        raise Refused("Document scope mismatch")
    return binding, None, department_sections(readable(conn, source, publisher.department))


def _reports(
    app: Engine,
    tenant: UUID,
    source: UUID,
    recipient: UUID,
    topic: str,
    executor: ReportExecutor | None,
    expected: dict[str, object] | None = None,
) -> tuple[list[BoardSection], dict[str, object], int]:
    # Release the app connection before the executor opens its report context.
    with tenant_transaction(app, tenant, source, snapshot=True) as conn:
        epoch = conn.execute(text("SELECT policy_epoch FROM tenants")).scalar_one()
        binding, data, reports = _prepare(conn, source, recipient, topic)
    if expected is not None and expected != binding:
        raise Refused("Account or dataset changed")
    if data is not None:
        if not executor:
            raise Refused("Reporting disabled")
        with executor.snapshot(tenant_id=tenant, user_id=source) as select:
            reports = ledger_sections(
                select,
                data["covered_from"],
                cutoff(data["reference_date"], date.today()),
                data["invoice_snapshot"],
                data["dataset"],
            )
        with tenant_transaction(app, tenant, source, snapshot=True) as conn:
            after, current, _ = _prepare(conn, source, recipient, topic)
            if binding != after or data != current:
                raise Refused("Source changed")
    selected = []
    for report in reports:
        if report.title not in TOPICS[topic] or not report.chart:
            continue
        # Never publish contract names, document titles, individual records,
        # evidence, free-text reports or a link granting source access.
        report.sources = ["Sales orders" if topic in LEDGER else "Department summaries"]
        if topic == "sales":
            report.board = "sales"
            report.title = "Monthly sales"
        selected.append(report)
    if not selected:
        raise Refused("No eligible summary for this topic")
    return selected, binding, epoch


def publish(
    owner: Engine,
    app: Engine,
    executor: ReportExecutor | None,
    tenant: UUID,
    source: UUID,
    recipient: UUID,
    topic: str,
    *,
    apply: bool = False,
    live: bool = False,
) -> list[BoardSection]:
    sections, binding, epoch = _reports(app, tenant, source, recipient, topic, executor)
    if apply:
        with owner.begin() as conn:
            now = conn.execute(
                text("SELECT policy_epoch FROM tenants WHERE id=:t FOR UPDATE"), {"t": tenant}
            ).scalar_one()
            if epoch != now:
                raise Refused("Policy changed during publication")
            conn.execute(
                text("""
                INSERT INTO dashboard_publications
                  (tenant_id,user_id,publisher_id,topic,policy_epoch,sections,live_scope)
                VALUES (:t,:u,:s,:k,:epoch,CAST(:body AS jsonb),CAST(:scope AS jsonb))
                ON CONFLICT (tenant_id,user_id,topic) DO UPDATE
                SET publisher_id=excluded.publisher_id,live_scope=excluded.live_scope,
                policy_epoch=excluded.policy_epoch,sections=excluded.sections,published_at=now()
            """),
                {
                    "t": tenant,
                    "u": recipient,
                    "s": source,
                    "k": topic,
                    "epoch": epoch,
                    "body": json.dumps(
                        [] if live else [s.model_dump(mode="json") for s in sections]
                    ),
                    "scope": json.dumps(binding) if live else None,
                },
            )
            record_audit_event(
                conn,
                request_id=None,
                tenant_id=tenant,
                user_id=None,
                event_type="dashboard.publish",
                action="dashboard.publish",
                decision="allow",
                reason="owner_published",
                details={
                    "operator": conn.scalar(text("SELECT session_user")),
                    "source": str(source),
                    "recipient": str(recipient),
                    "topic": topic,
                    "reports": len(sections),
                    "live": live,
                },
            )
    return sections


def revoke(owner: Engine, tenant: UUID, recipient: UUID, topic: str) -> int:
    with owner.begin() as conn:
        count = conn.execute(
            text(
                "DELETE FROM dashboard_publications WHERE tenant_id=:t AND user_id=:u AND topic=:k"
            ),
            {"t": tenant, "u": recipient, "k": topic},
        ).rowcount
        record_audit_event(
            conn,
            request_id=None,
            tenant_id=tenant,
            user_id=None,
            event_type="dashboard.publish",
            action="dashboard.revoke",
            decision="allow",
            reason="owner_revoked",
            details={
                "operator": conn.scalar(text("SELECT session_user")),
                "recipient": str(recipient),
                "topic": topic,
                "removed": count,
            },
        )
    return int(count)


def _shares(
    app: Engine, tenant: UUID, user: UUID
) -> list[tuple[UUID, str, dict[str, object], object]]:
    with tenant_transaction(app, tenant, user) as conn:
        return [
            (r.publisher_id, r.topic, r.live_scope, r.published_at)
            for r in conn.execute(
                text("""
            SELECT publisher_id,topic,live_scope,published_at FROM dashboard_publications
            WHERE user_id=:u AND live_scope IS NOT NULL ORDER BY topic
        """),
                {"u": user},
            )
        ]


def live_sections(
    app: Engine, executor: ReportExecutor | None, tenant: UUID, user: UUID
) -> list[BoardSection]:
    """Read grants in recipient RLS context. Never use a caller-supplied source or topic."""
    shares = _shares(app, tenant, user)
    result: list[BoardSection] = []
    for source, topic, binding, _ in shares:
        if topic not in TOPICS:
            continue
        try:
            sections, _, _ = _reports(app, tenant, source, user, topic, executor, binding)
        except Refused:
            continue
        for section in sections:
            section.shared_live = True
        result.extend(sections)
    if result and shares != _shares(app, tenant, user):
        return []
    return result
