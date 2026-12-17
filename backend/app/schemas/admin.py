"""Admin console API schemas (M4)."""

from __future__ import annotations

from typing import Literal
from uuid import UUID

from pydantic import Field

from app.schemas.auth import StrictModel

DEPARTMENT = r"^[a-z][a-z0-9_-]{0,62}$"
CLASSIFICATION = Literal["public", "internal", "confidential", "restricted"]


class TenantSettingsIn(StrictModel):
    enabled_packs: list[str] | None = Field(default=None, max_length=20)
    enabled_connectors: list[str] | None = Field(default=None, max_length=20)
    sync_mode: Literal["demo", "nightly"] | None = None
    # The settings version the caller edited (from GET /tenant/settings). When given, a
    # newer stored version is refused with 409 settings_changed instead of overwritten.
    expected_version: int | None = Field(default=None, ge=1)


class UserPatchIn(StrictModel):
    status: Literal["active", "inactive"] | None = None
    clearance: CLASSIFICATION | None = None
    country: str | None = Field(default=None, pattern=r"^[A-Z]{2}$")
    department: str | None = Field(default=None, pattern=DEPARTMENT)
    display_name: str | None = Field(default=None, min_length=1, max_length=200)
    # The user's manager ("my manager" for scheduled tasks); null clears it.
    manager_user_id: UUID | None = None


class RoleAssignmentIn(StrictModel):
    role: str = Field(pattern=r"^[a-z][a-z0-9_]{0,62}$")
    scope_department: str | None = Field(default=None, pattern=DEPARTMENT)


class UserRolesIn(StrictModel):
    assignments: list[RoleAssignmentIn] = Field(max_length=50)


class UserGroupsIn(StrictModel):
    groups: list[str] = Field(max_length=100)


class RoleIn(StrictModel):
    name: str = Field(min_length=1, max_length=200)
    capabilities: list[str] = Field(max_length=20)


class GroupLinksIn(StrictModel):
    google_groups: list[str] = Field(max_length=20)


class SourceIn(StrictModel):
    kind: Literal["google_drive", "github"] = "google_drive"
    name: str = Field(min_length=1, max_length=200)
    external_root: str = Field(
        pattern=r"^(?:[A-Za-z0-9_-]{5,200}|[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9._-]{1,100})$",
        description="Drive folder id, or owner/repository for GitHub",
    )
    external_ref: str | None = Field(
        default=None,
        pattern=r"^[A-Za-z0-9._/-]{1,200}$",
        description="GitHub branch (default: the repository's default branch)",
    )
    department: str = Field(pattern=DEPARTMENT)
    classification: CLASSIFICATION
    department_restricted: bool = False
    allowed_countries: list[str] = Field(default_factory=lambda: ["*"], min_length=1, max_length=50)
    auth_mode: Literal["operator", "google_oauth"] = Field(
        default="operator",
        description="google_oauth (ADR 0604): the tenant's Google connection reads the folder; "
        "its root must be the deployment's GOOGLE_DRIVE_ALLOWED_ROOT and only PDFs are imported. "
        "Repeating the setup returns the existing source.",
    )


class SourcePatchIn(StrictModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    department: str | None = Field(default=None, pattern=DEPARTMENT)
    classification: CLASSIFICATION | None = None
    department_restricted: bool | None = None
    allowed_countries: list[str] | None = Field(default=None, min_length=1, max_length=50)
    status: Literal["active", "paused", "deleted"] | None = None


class ExternalAccountsIn(StrictModel):
    github: str | None = Field(
        default=None,
        pattern=r"^[A-Za-z0-9][A-Za-z0-9-]{0,38}$",
        description="GitHub login linked to this user (null removes the link)",
    )
