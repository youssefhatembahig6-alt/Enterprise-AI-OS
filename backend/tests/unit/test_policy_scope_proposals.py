"""Check the review text, or run against an extracted export with POLICY_SOURCE_ROOT."""

import os
from pathlib import Path

import pytest

from app.business_data.source import verify_vendored

PROPOSALS = Path(__file__).resolve().parents[3] / "docs/data/proposed-policy-scopes.md"
SUBJECTS = {
    "benefits": "health",
    "code-of-conduct": "conduct",
    "handbook": "employee",
    "expense": "expense",
    "remote-work": "remote",
    "security": "password",
    "travel": "travel",
}


@pytest.mark.parametrize(("policy", "subject"), SUBJECTS.items())
def test_scope_has_a_company_and_policy_subject(policy: str, subject: str) -> None:
    paths = verify_vendored().manifest["file_sha256"]
    (path,) = [p for p in paths if p.endswith(f"/POLICY/policy-{policy}.md")]
    if root := os.environ.get("POLICY_SOURCE_ROOT"):
        body = (Path(root) / path).read_text().split("## Scope\n", 1)[1]
    else:
        body = PROPOSALS.read_text().split(f"## `{path}`\n", 1)[1]
    scope = body.split("\n## ", 1)[0].strip().casefold()
    assert "niletech" in scope and subject in scope and scope.endswith(".")
