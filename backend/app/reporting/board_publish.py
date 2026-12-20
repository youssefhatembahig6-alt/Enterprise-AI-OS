"""Owner-only publication of a reviewed, numeric summary to one named account.

A publication is a snapshot computed with the publisher's own access, limited to the named
aggregate reports in ``board_access.TOPICS``. It carries no evidence, titles or links, and it
stops showing as soon as the tenant's access policy changes or after 30 days. See
docs/contracts/dashboard.md, "Published summaries".
"""

from __future__ import annotations

import json
from datetime import date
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
from app.security.policy import Capability, covers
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


def _reports(
    conn: Connection,
    tenant: UUID,
    source: UUID,
    recipient: UUID,
    topic: str,
    executor: ReportExecutor | None,
) -> list[BoardSection]:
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
    dept = "finance" if topic in LEDGER else target.department
    denied = conn.execute(
        text("""
        SELECT EXISTS (SELECT 1 FROM resource_grants g JOIN resources r ON r.id=g.resource_id
          WHERE g.effect='deny' AND r.department=:dept AND
          (g.user_id=:u OR g.group_id IN (SELECT group_id FROM group_memberships WHERE user_id=:u)))
    """),
        {"dept": dept, "u": recipient},
    ).scalar_one()
    if denied:
        raise Refused("Explicit denial")
    if topic in LEDGER:
        profile = store.load_profile(conn, "sales.fulfilled")
        if (
            not executor
            or not profile
            or profile.included_statuses != ("FULFILLED",)
            or not authorize_dataset(conn, source, profile.resource_id).allowed
        ):
            raise Refused("Publisher needs a verified reporting dataset")
        data = store.dataset_info(conn, source)
        if not data:
            raise Refused("No dataset")
        with executor.snapshot(tenant_id=tenant, user_id=source) as select:
            reports = ledger_sections(
                select,
                data["first_date"],
                cutoff(data["reference_date"], date.today()),
                data["invoice_snapshot"],
                data["dataset"],
            )
    else:
        if publisher.department != target.department or (
            topic == "legal" and publisher.country != target.country
        ):
            raise Refused("Document scope mismatch")
        reports = department_sections(readable(conn, source, publisher.department))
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
    return selected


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
) -> list[BoardSection]:
    with tenant_transaction(app, tenant, source, snapshot=True) as conn:
        epoch = conn.execute(text("SELECT policy_epoch FROM tenants")).scalar_one()
        sections = _reports(conn, tenant, source, recipient, topic, executor)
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
                  (tenant_id,user_id,publisher_id,topic,policy_epoch,sections)
                VALUES (:t,:u,:s,:k,:epoch,CAST(:body AS jsonb))
                ON CONFLICT (tenant_id,user_id,topic) DO UPDATE
                SET publisher_id=excluded.publisher_id,
                policy_epoch=excluded.policy_epoch,sections=excluded.sections,published_at=now()
            """),
                {
                    "t": tenant,
                    "u": recipient,
                    "s": source,
                    "k": topic,
                    "epoch": epoch,
                    "body": json.dumps([s.model_dump(mode="json") for s in sections]),
                },
            )
            record_audit_event(
                conn,
                request_id=None,
                tenant_id=tenant,
                user_id=source,
                event_type="dashboard.publish",
                action="dashboard.publish",
                decision="allow",
                reason="owner_published",
                details={"recipient": str(recipient), "topic": topic, "reports": len(sections)},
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
            details={"recipient": str(recipient), "topic": topic, "removed": count},
        )
    return int(count)
