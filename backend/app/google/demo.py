"""Synthetic demo material for the Google connectors (ADR 0604, development only).

* ``demo_pdfs`` writes the two text-layer PDFs the owner uploads to the allowed Drive
  folder for the live demo (and the tests sync through the fake Google): a Travel Policy
  with the claim deadline and an Expense Guide with the receipt threshold. Each fact is
  on page 2, so a citation must name the page.
* ``provision_demo_users`` adds dedicated demo users whose emails exactly match the
  owner's Google accounts, so a Drive share and a Gmail recipient map to tenant users.
  It never changes an existing user and never prints a password.
"""

from __future__ import annotations

import io
import secrets
from dataclasses import dataclass

from sqlalchemy import Connection, Engine, text

from app.security.passwords import hash_password

TRAVEL_TITLE = "NileTech Travel Policy"
EXPENSE_TITLE = "NileTech Expense Guide"


def travel_pages(deadline_days: int = 14) -> list[str]:
    return [
        f"{TRAVEL_TITLE}\n\nScope\n\nThis policy covers business travel by NileTech staff.\n"
        "Bookings are made through the finance travel desk.",
        "Claims\n\n"
        f"Travel expense claims must be submitted within {deadline_days} days of the trip"
        " end date.\nLate claims need written approval from the finance manager.",
    ]


def expense_pages(threshold_egp: int = 750) -> list[str]:
    return [
        f"{EXPENSE_TITLE}\n\nPurpose\n\nThis guide explains how employees record business"
        " expenses.\nUse the finance portal for every expense.",
        "Receipts\n\n"
        f"An original receipt is required for any single expense above {threshold_egp} EGP.\n"
        "Smaller expenses may be claimed with a written note.",
    ]


def text_pdf(pages: list[str]) -> bytes:
    """A small PDF with a real text layer (TrueType fonts), one string per page."""

    import matplotlib  # noqa: PLC0415 - only the demo and tests need a PDF writer

    matplotlib.use("Agg")
    from matplotlib import pyplot as plt  # noqa: PLC0415
    from matplotlib.backends.backend_pdf import PdfPages  # noqa: PLC0415

    buffer = io.BytesIO()
    with (
        matplotlib.rc_context({"pdf.fonttype": 42, "font.family": "DejaVu Sans"}),
        PdfPages(buffer, metadata={"Creator": "EAIOS demo", "CreationDate": None}) as pdf,
    ):
        for page in pages:
            fig = plt.figure(figsize=(8.27, 11.69))
            fig.text(0.08, 0.92, page, va="top", ha="left", fontsize=12, wrap=True)
            pdf.savefig(fig)
            plt.close(fig)
    return buffer.getvalue()


@dataclass(frozen=True)
class DemoPdf:
    filename: str
    content: bytes


def demo_pdfs(deadline_days: int = 14, threshold_egp: int = 750) -> list[DemoPdf]:
    return [
        DemoPdf("NileTech Travel Policy.pdf", text_pdf(travel_pages(deadline_days))),
        DemoPdf("NileTech Expense Guide.pdf", text_pdf(expense_pages(threshold_egp))),
    ]


@dataclass(frozen=True)
class Provisioned:
    email: str
    role: str  # "operator", "recipient" or "manager"
    created: bool
    note: str


# The operator gets exactly what connecting and setting up the folder need, nothing more:
# tenant.config tenant-wide (connect, switch, disconnect Google) and resource.admin for the
# Drive department only (create and sync the folder's source). No identity.admin or
# audit.read (unlike access_admin).
# What the --like template may hold: content reading only. Its roles and groups are copied.
TEMPLATE_CAPABILITIES = frozenset({"resource.read", "dataset.query"})
OPERATOR_ROLES = (
    ("google_operator", "Google connector operator", "tenant.config", False),
    ("google_sources_admin", "Google Drive source administrator", "resource.admin", True),
)


def provision_demo_users(
    engine: Engine,
    tenant: str,
    operator: str | None,
    recipients: list[str],
    like: str,
    department: str = "finance",
    manager: str | None = None,
) -> tuple[list[Provisioned], dict[str, str]]:
    """Add the demo users (never changing an existing one) and enable the Google Drive and
    Gmail connectors for the tenant. New users copy the ``like`` user's attributes, roles
    and groups; a new operator also gets the two narrow ``OPERATOR_ROLES`` (resource.admin
    limited to ``department``) and, with ``manager``, that user as their manager. Returns
    what was done and the new users' generated passwords (for the owner-only file)."""

    out: list[Provisioned] = []
    passwords: dict[str, str] = {}
    with engine.begin() as conn:
        template = conn.execute(
            text(
                "SELECT u.* FROM users u JOIN tenants t ON t.id = u.tenant_id"
                " WHERE t.slug = :slug AND u.email = :like"
            ),
            {"slug": tenant, "like": like.strip().lower()},
        ).one_or_none()
        if template is None:
            raise ValueError("the --like user was not found in that tenant")
        if template.status != "active":
            raise ValueError("the --like user is not active")
        if not department or not department.strip():
            raise ValueError("a department is required for the Drive sources role")
        # New users copy the template's roles and groups, so it must be a plain reader: any
        # administrative capability would be inherited by every new demo user.
        held = set(
            conn.execute(
                text(
                    "SELECT DISTINCT rc.capability FROM user_roles ur"
                    " JOIN role_capabilities rc ON rc.role_id = ur.role_id"
                    " WHERE ur.user_id = :u"
                ),
                {"u": template.id},
            ).scalars()
        )
        if extra := held - TEMPLATE_CAPABILITIES:
            raise ValueError(
                "the --like user holds administrative capabilities"
                f" ({', '.join(sorted(extra))}); choose a reader account"
            )
        operator_id = None
        wanted = [(operator, "operator")] if operator else []
        wanted += [(r, "recipient") for r in recipients]
        for raw, role in wanted:
            email = raw.strip().lower()
            password = secrets.token_urlsafe(18)
            new_id = conn.execute(
                text(
                    "INSERT INTO users (tenant_id, email, display_name, password_hash, status,"
                    " clearance, country, department) VALUES (:t, :e, :n, :h, 'active', :c,"
                    " :co, :d) ON CONFLICT (tenant_id, email) DO NOTHING RETURNING id"
                ),
                {
                    "t": template.tenant_id,
                    "e": email,
                    "n": "Google demo operator" if role == "operator" else "Gmail demo recipient",
                    "h": hash_password(password),
                    "c": template.clearance,
                    "co": template.country,
                    "d": template.department,
                },
            ).scalar()
            if new_id is None:
                note = _existing_note(conn, template.tenant_id, email, role)
                out.append(Provisioned(email, role, False, note))
                continue
            passwords[email] = password
            conn.execute(
                text(
                    "INSERT INTO user_roles (tenant_id, user_id, role_id, scope_department)"
                    " SELECT tenant_id, :new, role_id, scope_department FROM user_roles"
                    " WHERE user_id = :like"
                ),
                {"new": new_id, "like": template.id},
            )
            conn.execute(
                text(
                    "INSERT INTO group_memberships (tenant_id, group_id, user_id)"
                    " SELECT tenant_id, group_id, :new FROM group_memberships"
                    " WHERE user_id = :like"
                ),
                {"new": new_id, "like": template.id},
            )
            if role == "operator":
                for key, name, capability, scoped in OPERATOR_ROLES:
                    role_id = _ensure_role(conn, template.tenant_id, key, name, capability)
                    conn.execute(
                        text(
                            "INSERT INTO user_roles (tenant_id, user_id, role_id,"
                            " scope_department) VALUES (:t, :new, :r, :d) ON CONFLICT DO NOTHING"
                        ),
                        {
                            "t": template.tenant_id,
                            "new": new_id,
                            "r": role_id,
                            "d": department if scoped else None,
                        },
                    )
                operator_id = new_id
            out.append(Provisioned(email, role, True, f"added like {like}"))
        if manager and operator_id is not None:
            manager_id = conn.execute(
                text("SELECT id FROM users WHERE tenant_id = :t AND email = :e"),
                {"t": template.tenant_id, "e": manager.strip().lower()},
            ).scalar()
            if manager_id is None:
                raise ValueError("the --manager user was not found in that tenant")
            conn.execute(
                text("UPDATE users SET manager_user_id = :m WHERE id = :o"),
                {"m": manager_id, "o": operator_id},
            )
            note = "set as the operator's manager"
            out.append(Provisioned(manager.strip().lower(), "manager", False, note))
        conn.execute(
            text(
                "UPDATE tenant_settings SET enabled_connectors = ARRAY(SELECT DISTINCT c FROM"
                " unnest(enabled_connectors || ARRAY['google_drive', 'gmail']) AS c ORDER BY c)"
                " WHERE tenant_id = :t"
            ),
            {"t": template.tenant_id},
        )
    return out, passwords


def _ensure_role(
    conn: Connection, tenant_id: object, key: str, name: str, capability: str
) -> object:
    """The tenant's role ``key`` with exactly ``capability`` (created when missing). An
    existing role with that key that grants anything else is refused, never widened or
    reused: the operator would inherit whatever it grants."""

    role_id = conn.execute(
        text("SELECT id FROM roles WHERE tenant_id = :t AND key = :k"), {"t": tenant_id, "k": key}
    ).scalar()
    if role_id is not None:
        grants = set(
            conn.execute(
                text("SELECT capability FROM role_capabilities WHERE role_id = :r"),
                {"r": role_id},
            ).scalars()
        )
        if grants - {capability}:
            raise ValueError(
                f"role {key} already exists with other capabilities"
                f" ({', '.join(sorted(grants - {capability}))}); it was not used or changed"
            )
    if role_id is None:
        role_id = conn.execute(
            text("INSERT INTO roles (tenant_id, key, name) VALUES (:t, :k, :n) RETURNING id"),
            {"t": tenant_id, "k": key, "n": name},
        ).scalar_one()
    conn.execute(
        text(
            "INSERT INTO role_capabilities (tenant_id, role_id, capability)"
            " VALUES (:t, :r, :c) ON CONFLICT DO NOTHING"
        ),
        {"t": tenant_id, "r": role_id, "c": capability},
    )
    return role_id


def _existing_note(conn: Connection, tenant_id: object, email: str, role: str) -> str:
    if role != "operator":
        return "already exists; unchanged"
    config = conn.execute(
        text(
            "SELECT EXISTS (SELECT 1 FROM users u JOIN user_roles ur ON ur.user_id = u.id"
            " JOIN role_capabilities rc ON rc.role_id = ur.role_id"
            " WHERE u.tenant_id = :t AND u.email = :e AND rc.capability = 'tenant.config'"
            " AND ur.scope_department IS NULL AND u.status = 'active')"
        ),
        {"t": tenant_id, "e": email},
    ).scalar()
    if config:
        return "already exists; unchanged (holds tenant.config: can be the operator)"
    return "already exists; unchanged. It lacks tenant-wide tenant.config: it cannot connect"
