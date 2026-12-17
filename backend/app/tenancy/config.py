"""Tenant configuration: enabled packs, enabled connectors and the sync schedule
(ADR 0403, FR-12).

Packs and connectors are code; ``tenant_settings`` only switches them on per tenant.
Every backend entry point that uses a pack or connector calls ``require_pack`` /
``require_connector`` against the *current* row (never a cached copy, never a value
from the browser). A tenant without a row has nothing enabled.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import Connection, text

# Pack -> what it switches on. Run kinds map to the pack that owns them.
PACKS: dict[str, str] = {
    "documents": "Document answers with citations (M3)",
    "sales_reports": "Verified sales reports over SQL (M2)",
    "legal": "Contract clause comparison and expiry answers with exact citations (M5)",
    "code": "Code answers over synced repositories with file, revision and line citations (M5)",
    "actions": "Approved email, scheduled briefings and Calendar invitations",
    "general": "General questions answered by the model alone, without company data (M8)",
    "consultant": "AI Business Consultant: advisory decision briefs from authorized sources",
}
CONNECTORS: dict[str, str] = {
    "upload": "Manual upload with explicit sharing",
    "google_drive": "Google Drive folder sync",
    "github": "GitHub repository sync (code)",
    "local_folder": "Desktop local folder with backend-assigned sharing",
    "sheets": "Read Google Sheets targets",
    "calendar": "Google Calendar availability and approved invitations",
    "gmail": "Approved email through the connected Google account (Gmail API, send only)",
    # Consultant integrations (ADR 1001): live, user-initiated reads only. Each one is
    # independent; operations are switched separately in integration_policies.
    "google_docs": "Read selected Google Docs with your own Google account",
    "odoo": "Read confirmed sales orders and posted invoices from Odoo",
    "jira": "Read Jira Cloud issues with your own Atlassian account",
    "slack": "Read one designated Slack channel through the workspace bot",
    "web_search": "Public web search with per-run approval of the exact query",
}
SYNC_MODES: tuple[str, ...] = ("demo", "nightly")
RUN_KIND_PACK: dict[str, str] = {
    "report": "sales_reports",
    "documents": "documents",
    "legal": "legal",
    "code": "code",
    "general": "general",
    "consultant": "consultant",
}
# Run kinds whose published content is document citations (re-authorized per document).
DOCUMENT_RUN_KINDS: frozenset[str] = frozenset({"documents", "legal", "code"})


class CapabilityDisabled(Exception):
    """The tenant has not enabled the pack or connector this request needs."""

    def __init__(self, kind: str, name: str) -> None:
        super().__init__(f"{kind}:{name}")
        self.kind = kind
        self.name = name


@dataclass(frozen=True, slots=True)
class TenantSettings:
    enabled_packs: frozenset[str]
    enabled_connectors: frozenset[str]
    sync_mode: str
    sync_interval_seconds: int
    max_staleness_seconds: int
    version: int
    updated_at: datetime | None

    def as_dict(self) -> dict[str, Any]:
        return {
            "enabled_packs": sorted(self.enabled_packs),
            "enabled_connectors": sorted(self.enabled_connectors),
            "sync_mode": self.sync_mode,
            "sync_interval_seconds": self.sync_interval_seconds,
            "max_staleness_seconds": self.max_staleness_seconds,
            "version": self.version,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
            "available_packs": PACKS,
            "available_connectors": CONNECTORS,
        }


NOTHING_ENABLED = TenantSettings(frozenset(), frozenset(), "nightly", 86400, 108000, 0, None)


def load_settings(conn: Connection) -> TenantSettings:
    """Current settings of the caller's tenant (row-level security scopes the row)."""

    row = conn.execute(
        text(
            "SELECT enabled_packs, enabled_connectors, sync_mode, sync_interval_seconds,"
            " max_staleness_seconds, version, updated_at FROM tenant_settings"
        )
    ).one_or_none()
    if row is None:
        return NOTHING_ENABLED
    return TenantSettings(
        enabled_packs=frozenset(row.enabled_packs),
        enabled_connectors=frozenset(row.enabled_connectors).intersection(CONNECTORS),
        sync_mode=row.sync_mode,
        sync_interval_seconds=int(row.sync_interval_seconds),
        max_staleness_seconds=int(row.max_staleness_seconds),
        version=int(row.version),
        updated_at=row.updated_at,
    )


def pack_enabled(conn: Connection, run_kind: str) -> bool:
    """Whether the pack owning ``run_kind`` is enabled right now (runner checks)."""

    pack = RUN_KIND_PACK.get(run_kind)
    return pack is not None and pack in load_settings(conn).enabled_packs


def require_pack(conn: Connection, pack: str) -> TenantSettings:
    settings = load_settings(conn)
    if pack not in settings.enabled_packs:
        raise CapabilityDisabled("pack", pack)
    return settings


def set_connector(conn: Connection, *, tenant_id: Any, connector: str, enabled: bool,
                  updated_by: Any) -> TenantSettings:  # fmt: skip
    """Turn one connector on or off as a single statement on the locked row: concurrent
    switches of other connectors, packs or the sync mode are never overwritten."""

    if connector not in CONNECTORS:
        raise ValueError(f"unknown connector: {connector}")
    lock_settings(conn)
    conn.execute(
        text(
            """
            INSERT INTO tenant_settings (tenant_id, enabled_packs, enabled_connectors, sync_mode,
                                         version, updated_by, updated_at)
            VALUES (:t, '{}', CASE WHEN :on THEN ARRAY[:c]::text[] ELSE '{}'::text[] END,
                    'nightly', 1, :u, now())
            ON CONFLICT (tenant_id) DO UPDATE SET
                enabled_connectors = CASE WHEN :on
                    THEN array_append(array_remove(tenant_settings.enabled_connectors, :c), :c)
                    ELSE array_remove(tenant_settings.enabled_connectors, :c) END,
                version = tenant_settings.version + 1,
                updated_by = EXCLUDED.updated_by,
                updated_at = now()
            """
        ),
        {"t": tenant_id, "c": connector, "on": enabled, "u": updated_by},
    )
    return load_settings(conn)


def require_connector(conn: Connection, connector: str) -> TenantSettings:
    settings = load_settings(conn)
    if connector not in settings.enabled_connectors:
        raise CapabilityDisabled("connector", connector)
    return settings


class StaleSettings(Exception):
    """The caller edited an older settings version than the one stored now."""

    def __init__(self, current: int) -> None:
        super().__init__(f"settings changed (now version {current})")
        self.current = current


def lock_settings(conn: Connection) -> None:
    """Serialize settings writers of this tenant until the transaction ends (row lock)."""

    conn.execute(text("SELECT 1 FROM tenant_settings FOR UPDATE"))


def update_settings(
    conn: Connection,
    *,
    tenant_id: Any,
    packs: list[str] | None,
    connectors: list[str] | None,
    sync_mode: str | None,
    updated_by: Any,
    expected_version: int | None = None,
) -> TenantSettings:
    """Validate against the code vocabularies and store a new settings version.

    Writers are serialized by a row lock, so a read-modify-write never loses a concurrent
    change; with ``expected_version`` a caller editing a stale copy is refused instead of
    overwriting (for example re-enabling a connector another operator just turned off)."""

    lock_settings(conn)
    current = load_settings(conn)
    if expected_version is not None and current.version != expected_version:
        raise StaleSettings(current.version)
    new_packs = sorted(set(packs)) if packs is not None else sorted(current.enabled_packs)
    new_conns = (
        sorted(set(connectors)) if connectors is not None else sorted(current.enabled_connectors)
    )
    mode = sync_mode or current.sync_mode
    if unknown := [p for p in new_packs if p not in PACKS]:
        raise ValueError(f"unknown pack: {', '.join(unknown)}")
    if unknown := [c for c in new_conns if c not in CONNECTORS]:
        raise ValueError(f"unknown connector: {', '.join(unknown)}")
    if mode not in SYNC_MODES:
        raise ValueError(f"unknown sync mode: {mode}")
    conn.execute(
        text(
            """
            INSERT INTO tenant_settings (tenant_id, enabled_packs, enabled_connectors, sync_mode,
                                         version, updated_by, updated_at)
            VALUES (:t, :packs, :conns, :mode, 1, :u, now())
            ON CONFLICT (tenant_id) DO UPDATE SET
                enabled_packs = EXCLUDED.enabled_packs,
                enabled_connectors = EXCLUDED.enabled_connectors,
                sync_mode = EXCLUDED.sync_mode,
                version = tenant_settings.version + 1,
                updated_by = EXCLUDED.updated_by,
                updated_at = now()
            """
        ),
        {"t": tenant_id, "packs": new_packs, "conns": new_conns, "mode": mode, "u": updated_by},
    )
    return load_settings(conn)
