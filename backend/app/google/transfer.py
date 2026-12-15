"""Verify a restricted replacement Drive folder before changing operators."""

from collections import Counter

from sqlalchemy import Connection, text

from app.connectors.drive import DriveError, HttpDriveClient


def verify_folder(
    client: HttpDriveClient, root: str, operator: str, expected: list[tuple[str, str]]
) -> bool:
    """Only an exact, private copy of the old PDF set is eligible for migration."""
    try:
        folder = client.get_file(root)
        if folder.trashed or not folder.is_folder or not expected:
            return False
        files = client.list_children(root)
        if any(f.mime_type != "application/pdf" or not f.md5 for f in files):
            return False
        if Counter((f.name, f.content_fingerprint) for f in files) != Counter(expected):
            return False
        for item in [folder, *files]:
            perms = client.list_permissions(item.id)
            if (
                len(perms) != 1
                or perms[0].deleted
                or perms[0].type != "user"
                or perms[0].role != "owner"
                or (perms[0].email or "").lower() != operator
            ):
                return False
        return True
    except DriveError:
        return False
    finally:
        client.close()


def retire_verified_source(
    conn: Connection, client: HttpDriveClient, old: str, new: str, operator: str
) -> bool:
    """Lock the old source, then fence out its workers only if verification succeeds."""
    source = conn.execute(
        text(
            "SELECT id FROM connector_sources WHERE auth_mode='google_oauth' AND status<>'deleted'"
            " AND external_root=:old FOR UPDATE"
        ),
        {"old": old},
    ).scalar_one_or_none()
    if not source or old == new:
        client.close()
        return False
    rows = conn.execute(
        text(
            "SELECT name, content_fingerprint FROM drive_items WHERE source_id=:id"
            " AND state='active'"
        ),
        {"id": source},
    )
    if not verify_folder(client, new, operator, [(r.name, r.content_fingerprint) for r in rows]):
        return False
    conn.execute(
        text(
            "UPDATE connector_sources SET status='deleted', permissions_current=false,"
            " policy_version=policy_version+1, claim_run_id=NULL, sync_claimed_until=NULL,"
            " updated_at=now() WHERE id=:id"
        ),
        {"id": source},
    )
    return True
