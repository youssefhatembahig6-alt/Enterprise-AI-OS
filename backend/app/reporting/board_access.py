"""Account metadata and separately approved, read-only aggregate snapshots."""

from uuid import UUID

from sqlalchemy import Connection, text

from app.repositories.identity import load_subject
from app.schemas.boards import BoardSection
from app.security.policy import Capability, capability_scope
from app.tenancy.config import pack_enabled

# Each publication can include only the following named, numeric reports.
TOPICS = {
    "executive": ("Business performance",),
    "sales": ("Business performance",),
    "operations": ("Order fulfillment",),
    "engineering": ("Product portfolio",),
    "support": ("Account coverage",),
    "legal": ("Agreement review",),
    "hr": ("Workforce", "Attendance", "Leave requests"),
    "targets": ("Regional targets",),
    "offices": ("Office staffing",),
}
LEDGER = {"executive", "sales", "operations"}


def account_sections(conn: Connection, user: UUID) -> list[BoardSection]:
    subject = load_subject(conn, user)
    if not subject or not subject.active:
        return []
    sections = []
    # An approval is tied to the exact tenant policy at publication. Any role,
    # group, country, clearance, grant or resource policy change invalidates it.
    rows = conn.execute(
        text("""
        SELECT p.topic,p.sections,p.published_at
        FROM dashboard_publications p JOIN tenants t ON t.id=p.tenant_id
        WHERE p.user_id=:u AND p.live_scope IS NULL AND p.policy_epoch=t.policy_epoch
          AND p.published_at > now()-interval '30 days' ORDER BY p.topic
    """),
        {"u": user},
    )
    for topic, payload, issued in rows:
        if topic not in TOPICS or not pack_enabled(
            conn, "report" if topic in LEDGER else "documents"
        ):
            continue
        for item in payload:
            report = BoardSection.model_validate(item)
            report.published_at = issued
            sections.append(report)

    scope = capability_scope(subject, Capability.IDENTITY_ADMIN)
    if scope is not None and not scope:
        return sections
    # Exactly the departments the caller can list under administration.
    accounts = conn.execute(
        text("""
        SELECT coalesce(department,'Unassigned'), count(*),
            count(*) FILTER (WHERE status='active'), count(*) FILTER (WHERE status<>'active')
        FROM users WHERE (:all_departments OR department=ANY(:scope))
        GROUP BY 1 ORDER BY 2 DESC,1
    """),
        {"all_departments": scope is None, "scope": list(scope or [])},
    ).all()
    if accounts:
        columns = ["Department", "Accounts", "Active", "Inactive"]
        sections.append(
            BoardSection(
                board="administration",
                title="Account status",
                period="Current",
                note="Accounts you administer. One employee may have multiple accounts.",
                metrics={columns[i]: str(sum(r[i] for r in accounts)) for i in range(1, 4)},
                columns=columns,
                rows=[list(map(str, r)) for r in accounts],
                chart=[2, 3, 1],
                sources=["Account directory"],
            )
        )
    return sections
