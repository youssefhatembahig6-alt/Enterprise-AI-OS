"""Choose the personal Google grant only for the authenticated actor or action owner."""

from uuid import UUID

from sqlalchemy import Connection, text
from sqlalchemy.sql.elements import TextClause

from app.config import Settings
from app.security.google_accounts import load_google_emails_by_local


def mailbox_owner(settings: Settings | None, user_id: UUID, service: str = "gmail") -> UUID | None:
    if (
        service in ("gmail", "sheets", "calendar", "google_docs")
        and settings
        and settings.google_signin_client_file
    ):
        return user_id
    return None


def addresses(settings: Settings) -> dict[str, str]:
    return load_google_emails_by_local(settings.google_signin_client_file)


def grant_sql(conn: Connection, owner: UUID | None, statement: str) -> TextClause:
    """Use the same sealed-token lifecycle with separate, owner-restricted storage.

    Only fixed internal SQL is accepted. A transaction-local owner also scopes
    callback and worker transactions which do not have a browser session.
    """
    if owner is not None:
        conn.execute(
            text("SELECT set_config('app.gmail_owner', :owner, true)"), {"owner": str(owner)}
        )
        statement = statement.replace("google_connections", "gmail_connections").replace(
            "ON CONFLICT (tenant_id)", "ON CONFLICT (tenant_id, authorized_by)"
        )
    return text(statement)
