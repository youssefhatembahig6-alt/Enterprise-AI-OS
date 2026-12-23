"""Resource metadata and grants (metadata only; no content in M0)."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import Connection, text

from app.security.policy import Grant, ResourceMeta

# M4 (ADR 0401): a resource imported from a connector source has current permissions
# only while the source is active, its connector is enabled for the tenant, the last
# sync verified every item's permissions and that verification is not older than the
# tenant's staleness bound. Every content path (eligibility, reads, publication,
# citation reopen, replay) loads resources through these two functions.
SOURCE_JOIN_SQL = """FROM resources r
              LEFT JOIN connector_sources cs ON cs.tenant_id = r.tenant_id AND cs.id = r.source_id
              LEFT JOIN tenant_settings ts ON ts.tenant_id = r.tenant_id"""
#
# M5 (ADR 0503): a local-folder source has no external permission system to go stale;
# its readers are assigned by the backend (owner + ``source_grants``), so only the
# source status and the tenant's connector switch apply.
#
# ADR 0604: an OAuth-backed Drive source is current only while the tenant's Google
# connection is active with Drive enabled and has the generation that verified the
# source. A disconnect, a Drive switch-off or an account change therefore denies its
# content at the next authorization point, before any new sync.
#
# The source's root must also still be the process's allowed root for this tenant
# (``app.db.engine.GoogleScope``): changing or clearing GOOGLE_DRIVE_ALLOWED_ROOT denies
# documents indexed from the old root at once. Unset settings match nothing.
GOOGLE_CONNECTION_SQL = """
                       AND (cs.auth_mode = 'operator' OR (
                            cs.external_root
                              = NULLIF(current_setting('eaios.google_drive_root', true), '')
                            AND EXISTS (
                            SELECT 1 FROM tenants gt
                             WHERE gt.id = r.tenant_id
                               AND gt.slug
                                 = NULLIF(current_setting('eaios.google_tenant', true), ''))
                            AND EXISTS (
                            SELECT 1 FROM google_connections gc
                             WHERE gc.tenant_id = r.tenant_id AND gc.status = 'active'
                               AND gc.drive_enabled
                               AND gc.generation = cs.connection_generation)))"""
PERMISSIONS_CURRENT_SQL = (
    """(r.permission_state = 'verified' AND (r.source_id IS NULL OR (
                       cs.status = 'active'
                       AND cs.kind = ANY (ts.enabled_connectors)"""
    + GOOGLE_CONNECTION_SQL
    + """
                       AND (cs.kind = 'local_folder' OR (cs.permissions_current
                            AND cs.last_verified_sync_at
                                > now() - make_interval(secs => ts.max_staleness_seconds))))))
                   AS permissions_current"""
)


# M4 (ADR 0401): a Drive group share becomes an allow only while the Google group is
# still linked to the internal group *and* the user is still in that internal group.
# Removing either inside the application takes effect at the next authorization point.
DRIVE_GROUP_GRANTS_SQL = """
    SELECT dg.resource_id, dg.user_id, NULL::uuid AS group_id FROM drive_group_grants dg
      JOIN external_group_links l
        ON l.tenant_id = dg.tenant_id AND l.provider = 'google'
       AND l.external_email = dg.external_email AND l.group_id = dg.group_id
      JOIN group_memberships gm
        ON gm.tenant_id = dg.tenant_id AND gm.group_id = dg.group_id AND gm.user_id = dg.user_id
     WHERE dg.resource_id = ANY(:ids)
"""


# M5 (ADR 0502): a GitHub repository's read-capable logins (as of the last verified
# sync) become allows only through a current link to a tenant user. Unlinking applies at
# the next authorization point, without a sync.
GITHUB_GRANTS_SQL = """
    SELECT r.id AS resource_id, ea.user_id, NULL::uuid AS group_id FROM resources r
      JOIN connector_sources cs ON cs.tenant_id = r.tenant_id AND cs.id = r.source_id
                               AND cs.kind = 'github'
      JOIN github_collaborators gc ON gc.tenant_id = r.tenant_id AND gc.source_id = cs.id
      JOIN external_accounts ea ON ea.tenant_id = r.tenant_id AND ea.provider = 'github'
                               AND ea.login = gc.login
     WHERE r.id = ANY(:ids)
"""

# M5 (ADR 0503): a local-folder source is readable by its owner and by the users and
# groups the backend recorded in ``source_grants``; operating-system permissions on the
# owner's machine are never mapped.
LOCAL_FOLDER_GRANTS_SQL = """
    SELECT r.id AS resource_id, cs.owner_user_id AS user_id, NULL::uuid AS group_id
      FROM resources r
      JOIN connector_sources cs ON cs.tenant_id = r.tenant_id AND cs.id = r.source_id
                               AND cs.kind = 'local_folder'
     WHERE r.id = ANY(:ids)
    UNION ALL
    SELECT r.id, sg.user_id, sg.group_id FROM resources r
      JOIN connector_sources cs ON cs.tenant_id = r.tenant_id AND cs.id = r.source_id
                               AND cs.kind = 'local_folder'
      JOIN source_grants sg ON sg.tenant_id = r.tenant_id AND sg.source_id = cs.id
     WHERE r.id = ANY(:ids)
"""


# The grants recorded on the resource itself, then the allows derived from connector state
# (Drive groups, GitHub collaborators, local folder owner and sharing), in one statement:
# they are loaded at every authorization point. Every content path uses this one.
_GRANTS_SQL = f"""
    SELECT resource_id, user_id, group_id, effect::text AS effect, action::text AS action
      FROM resource_grants WHERE resource_id = ANY(:ids)
    UNION ALL
    SELECT derived.resource_id, derived.user_id, derived.group_id, 'allow', 'resource.read'
      FROM ({DRIVE_GROUP_GRANTS_SQL} UNION ALL {GITHUB_GRANTS_SQL}
            UNION ALL {LOCAL_FOLDER_GRANTS_SQL}) derived
"""  # noqa: S608 - constant statements


def load_resource_meta(conn: Connection, resource_id: UUID) -> ResourceMeta | None:
    return load_resource_metas(conn, [resource_id]).get(resource_id)


def load_resource_metas(conn: Connection, resource_ids: list[UUID]) -> dict[UUID, ResourceMeta]:
    """The metadata and current grants of several resources, with two statements."""

    if not resource_ids:
        return {}
    rows = conn.execute(
        text(
            "SELECT r.id, r.tenant_id, r.classification, r.department,"
            " r.department_restricted, r.allowed_countries, r.status, "
            + PERMISSIONS_CURRENT_SQL
            + " "
            + SOURCE_JOIN_SQL
            + " WHERE r.id = ANY(:ids)"
        ),
        {"ids": resource_ids},
    ).all()
    if not rows:
        return {}
    grants: dict[UUID, list[Grant]] = {}
    for g in conn.execute(text(_GRANTS_SQL), {"ids": resource_ids}).all():
        grants.setdefault(g.resource_id, []).append(
            Grant(effect=g.effect, action=g.action, user_id=g.user_id, group_id=g.group_id)
        )
    return {
        row.id: ResourceMeta(
            tenant_id=row.tenant_id,
            resource_id=row.id,
            classification=row.classification,
            department=row.department,
            department_restricted=row.department_restricted,
            allowed_countries=tuple(row.allowed_countries),
            active=row.status == "active",
            permissions_verified=bool(row.permissions_current),
            grants=tuple(grants.get(row.id, ())),
        )
        for row in rows
    }
