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
    role: str  # "operator" or "recipient"
    created: bool
    note: str


OPERATOR_ROLE = "access_admin"  # holds tenant.config tenant-wide: the Google operator


def provision_demo_users(
    engine: Engine,
    tenant: str,
    operator: str | None,
    recipients: list[str],
    like: str,
) -> tuple[list[Provisioned], dict[str, str]]:
    """Add the demo users (never changing an existing one) and enable the Google Drive and
    Gmail connectors for the tenant. New users copy the ``like`` user's attributes, roles
    and groups; the operator also gets the tenant access-admin role. Returns what was
    done and the new users' generated passwords (for the owner-only credentials file)."""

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
                role_id = conn.execute(
                    text("SELECT id FROM roles WHERE tenant_id = :t AND key = :key"),
                    {"t": template.tenant_id, "key": OPERATOR_ROLE},
                ).scalar()
                if role_id is None:
                    raise ValueError(f"the tenant has no {OPERATOR_ROLE} role")
                conn.execute(
                    text(
                        "INSERT INTO user_roles (tenant_id, user_id, role_id)"
                        " VALUES (:t, :new, :r) ON CONFLICT DO NOTHING"
                    ),
                    {"t": template.tenant_id, "new": new_id, "r": role_id},
                )
            out.append(Provisioned(email, role, True, f"added like {like}"))
        conn.execute(
            text(
                "UPDATE tenant_settings SET enabled_connectors = ARRAY(SELECT DISTINCT c FROM"
                " unnest(enabled_connectors || ARRAY['google_drive', 'gmail']) AS c ORDER BY c)"
                " WHERE tenant_id = :t"
            ),
            {"t": template.tenant_id},
        )
    return out, passwords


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
