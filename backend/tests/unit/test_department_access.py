"""Department demo logins: one Reader and one department Admin per department.

A Reader reads a department's private document only through that department's group,
and a document shared company-wide only through all-staff. Department, title or a
public/internal classification alone never grant access. A department Admin
administers its own department and reads no content.
"""

from __future__ import annotations

import pytest

from app.fixtures import load_foundation, subject_for
from app.security.policy import Grant, ResourceMeta, evaluate

FOUNDATION = load_foundation()
TENANT = FOUNDATION.tenants["niletech"]

# department key -> (reader fixture key, admin fixture key)
DEPARTMENTS = {
    "engineering": ("engineering-reader", "engineering-admin"),
    "sales": ("sales-reader", "sales-admin"),
    "customer-support": ("support-reader", "support-admin"),
    "operations": ("operations-reader", "operations-admin"),
    "finance": ("finance-reader", "finance-admin"),
    "hr": ("hr-reader", "hr-admin"),
    "executive-management": ("executive-reader", "executive-admin"),
    "legal": ("legal-reader", "legal-admin"),
}


def _subject(key: str):  # type: ignore[no-untyped-def]
    return subject_for(TENANT, TENANT.users[key])


def _private(department: str, classification: str = "internal") -> ResourceMeta:
    return ResourceMeta(
        tenant_id=TENANT.id,
        resource_id=TENANT.id,
        classification=classification,
        department=department,
        department_restricted=True,
        allowed_countries=("*",),
        grants=(Grant("allow", "resource.read", group_id=TENANT.groups[f"{department}-team"].id),),
    )


def _shared(department: str, *, grants: bool = True, cls: str = "internal") -> ResourceMeta:
    return ResourceMeta(
        tenant_id=TENANT.id,
        resource_id=TENANT.id,
        classification=cls,
        department=department,
        department_restricted=False,
        allowed_countries=("*",),
        grants=(Grant("allow", "resource.read", group_id=TENANT.groups["all-staff"].id),)
        if grants
        else (),
    )


def test_every_department_has_a_reader_and_a_scoped_admin() -> None:
    for department, (reader_key, admin_key) in DEPARTMENTS.items():
        reader, admin = TENANT.users[reader_key], TENANT.users[admin_key]
        assert reader.status == admin.status == "active"
        assert reader.department == admin.department == department
        assert reader.email == f"{reader_key.replace('-', '.')}@niletech.example"
        assert {"all-staff", f"{department}-team"} <= set(reader.groups)
        assert all(r.scope_department is None for r in reader.roles if r.role == "reader")
        assert [(r.role, r.scope_department) for r in admin.roles] == [
            ("department_admin", department)
        ]
        assert admin.groups == ()


@pytest.mark.parametrize("department", DEPARTMENTS)
def test_reader_reads_own_private_and_shared_documents_only(department: str) -> None:
    reader = _subject(DEPARTMENTS[department][0])
    assert evaluate(reader, "resource.read", _private(department)).allowed
    for other in DEPARTMENTS:
        # Every department's company-wide document, whoever owns it.
        assert evaluate(reader, "resource.read", _shared(other)).allowed
        if other != department:
            decision = evaluate(reader, "resource.read", _private(other))
            assert not decision.allowed
            assert decision.reason.value == "deny.attribute_department"


@pytest.mark.parametrize("department", DEPARTMENTS)
def test_department_or_public_class_alone_grants_nothing(department: str) -> None:
    reader = _subject(DEPARTMENTS[department][0])
    for cls in ("public", "internal"):
        decision = evaluate(reader, "resource.read", _shared(department, grants=False, cls=cls))
        assert decision.reason.value == "deny.no_grant"


@pytest.mark.parametrize("department", DEPARTMENTS)
def test_admin_administers_own_department_without_reading(department: str) -> None:
    admin = _subject(DEPARTMENTS[department][1])
    own = _private(department)
    assert evaluate(admin, "resource.admin", own).allowed
    assert evaluate(admin, "resource.read", own).reason.value == "deny.missing_capability"
    for other in DEPARTMENTS:
        if other != department:
            decision = evaluate(admin, "resource.admin", _private(other))
            assert decision.reason.value == "deny.capability_out_of_scope"


def test_only_finance_reader_keeps_report_access() -> None:
    report = TENANT.resources["sales-reporting"]
    allowed = {
        key
        for key, user in TENANT.users.items()
        if any("dataset.query" in TENANT.roles[r.role].capabilities for r in user.roles)
        and any(g.group in user.groups for g in report.grants if g.effect == "allow")
    }
    assert {r for r, _ in DEPARTMENTS.values()} & allowed == {"finance-reader"}
