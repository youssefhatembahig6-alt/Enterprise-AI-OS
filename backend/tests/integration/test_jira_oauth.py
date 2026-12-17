"""Consultant PR 4: personal Jira Cloud authorization (Atlassian OAuth 2.0 3LO).

The service runs in its *live* code path (``INTEGRATIONS_FAKE`` off) against the offline
Atlassian doubles in ``app.integrations.fakes`` (auth.atlassian.com and api.atlassian.com),
through the real API, PostgreSQL row-level security and the sealed token store. This
proves the application's state binding, single use, refresh rotation, identity binding,
site choice and policy behaviour. It is not a live Atlassian check (that needs a person's
browser consent and is listed as pending).
"""

from __future__ import annotations

import threading
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit
from uuid import UUID

import pytest
from fastapi.testclient import TestClient

from app.integrations import fakes
from app.integrations.jira_oauth import JiraUnavailable
from app.main import create_app
from tests.integration.conftest import (
    DbHarness,
    disposable_database,
    login,
    make_settings,
    migrate,
    owner_exec,
)
from tests.integration.report_support import auth

OPERATOR = "niletech/access-admin"
FINANCE = "niletech/finance-reader"
SALES = "niletech/sales-reader"
BASE = "/api/v1/connectors"
ACCOUNT = "5b10ac8d82e05b22cc7d4ef5"
OTHER_ACCOUNT = "712020:2f1f3f4e-aaaa-bbbb-cccc-1234567890ab"
OPEN = {"statuses": ["open"], "due_before": "2027-03-15"}


@dataclass
class J:
    client: TestClient
    db: DbHarness
    fake: fakes.FakeProviders
    offset: list[timedelta]

    @property
    def service(self) -> Any:
        return self.client.app.state.integrations  # type: ignore[attr-defined]

    def token(self, ref: str) -> str:
        return login(self.client, self.db, ref)

    def uid(self, ref: str) -> str:
        slug, key = ref.split("/", 1)
        return str(self.db.foundation.tenants[slug].users[key].id)

    def tenant(self) -> UUID:
        return self.db.foundation.tenants["niletech"].id

    def advance(self, delta: timedelta) -> None:
        self.offset[0] += delta

    def admin(self, method: str, path: str, body: Any = None) -> Any:
        r = self.client.request(
            method,
            "/api/v1/admin/integrations" + path,
            json=body,
            headers=auth(self.token(OPERATOR)),
        )
        assert r.status_code == 200, r.text
        return r.json()

    def start(self, token: str) -> str:
        r = self.client.post(f"{BASE}/jira/start", headers=auth(token))
        assert r.status_code == 200, r.text
        url = r.json()["authorization_url"]
        return str(parse_qs(urlsplit(url).query)["state"][0])

    def callback(self, state: str, code: str | None = None, error: str | None = None) -> Any:
        params = {"state": state}
        if code:
            params["code"] = code
        if error:
            params["error"] = error
        return self.client.get("/connectors/jira/callback", params=params)

    def connect(self, ref: str, account: str = ACCOUNT, code: str = "code-1") -> Any:
        self.fake.jira_codes[code] = account
        return self.callback(self.start(self.token(ref)), code)

    def card(self, ref: str) -> dict[str, Any]:
        r = self.client.get(f"{BASE}/jira/status", headers=auth(self.token(ref)))
        assert r.status_code == 200, r.text
        return dict(r.json())

    def site(self, ref: str, cloud_id: str) -> Any:
        return self.client.put(
            f"{BASE}/jira/site", json={"cloud_id": cloud_id}, headers=auth(self.token(ref))
        )

    def approve(self, ref: str, account: str = ACCOUNT) -> None:
        self.admin("PUT", "/jira-mappings", {"user_id": self.uid(ref), "external_user_id": account})

    def preview(self, ref: str, body: dict[str, Any] | None = None) -> Any:
        return self.client.post(
            f"{BASE}/jira/preview", json=body or {}, headers=auth(self.token(ref))
        )

    def connection(self) -> Any:
        return owner_exec(
            self.db,
            "SELECT state, generation, external_identity, metadata, last_error_code"
            " FROM integration_connections WHERE provider = 'jira'",
        ).one()

    def ready(self, ref: str = FINANCE) -> None:
        """Connected, approved and the main site chosen."""

        assert self.connect(ref).status_code == 200
        self.approve(ref)
        assert self.site(ref, fakes.JIRA_CLOUD_ID).status_code == 200


def code(response: Any) -> str:
    return str(response.json()["error"]["code"])


@pytest.fixture(scope="module")
def db() -> Iterator[DbHarness]:
    with disposable_database(seed=True) as harness:
        yield harness


@pytest.fixture
def j(db: DbHarness, stub_http_url: str, tmp_path: Path) -> Iterator[J]:
    key = tmp_path / "integration.key"
    key.write_text("MDEyMzQ1Njc4OWFiY2RlZjAxMjM0NTY3ODlhYmNkZWY=")
    client_file = tmp_path / "jira.json"
    client_file.write_text('{"client_id": "fake-jira-client", "client_secret": "fake-jira-secret"}')
    settings = make_settings(
        db,
        stub_http_url,
        INTEGRATIONS_FAKE="false",
        INTEGRATION_TOKEN_KEY_FILE=str(key),
        JIRA_CLIENT_FILE=str(client_file),
    )
    fake = fakes.FakeProviders()
    offset = [timedelta(0)]
    with TestClient(create_app(settings, integrations_transport=fake.transport())) as client:
        client.app.state.integrations.clock = lambda: fakes.fixed_now() + offset[0]  # type: ignore[attr-defined]
        harness = J(client, db, fake, offset)
        owner_exec(
            db,
            "UPDATE tenant_settings SET enabled_connectors = array_append("
            " array_remove(enabled_connectors, 'jira'), 'jira') WHERE tenant_id = :t",
            {"t": harness.tenant()},
        )
        harness.admin(
            "PUT",
            "/policies",
            {"operation": "jira.search_issues", "enabled": True, "allowed_groups": ["all-staff"]},
        )
        harness.admin(
            "POST",
            "/sources",
            {
                "provider": "jira",
                "external_ref": "NT",
                "label": "Riyadh expansion",
                "allowed_groups": ["all-staff"],
            },
        )
        yield harness
    for table in (
        "integration_evidence",
        "integration_identity_mappings",
        "integration_secrets",
        "integration_sources",
        "integration_policies",
        "integration_connections",
        "jira_oauth_requests",
    ):
        owner_exec(db, f"DELETE FROM {table}")  # noqa: S608 - fixed names
    owner_exec(
        db,
        "UPDATE tenant_settings SET enabled_connectors = array_remove(enabled_connectors, 'jira')",
    )


# -- consent -------------------------------------------------------------------------------


def test_consent_url_asks_read_scopes_only_and_carries_no_secret(j: J) -> None:
    r = j.client.post(f"{BASE}/jira/start", headers=auth(j.token(FINANCE)))
    assert r.status_code == 200, r.text
    url = r.json()["authorization_url"]
    parts = urlsplit(url)
    q = parse_qs(parts.query)
    assert (parts.scheme, parts.netloc, parts.path) == ("https", "auth.atlassian.com", "/authorize")
    assert q["scope"] == ["read:jira-work read:me offline_access"]
    assert q["redirect_uri"] == ["http://localhost:8000/connectors/jira/callback"]
    assert q["audience"] == ["api.atlassian.com"] and q["response_type"] == ["code"]
    assert "fake-jira-secret" not in url and "client_secret" not in url
    stored = owner_exec(j.db, "SELECT state_sha256, status FROM jira_oauth_requests").all()
    assert len(stored) == 1 and stored[0].status == "pending"
    assert stored[0].state_sha256 != q["state"][0]  # only the hash is stored
    assert not j.fake.requests  # nothing sent to Atlassian before consent


def test_callback_binds_account_lists_sites_and_waits_for_site_and_approval(j: J) -> None:
    j.fake.jira_sites = [fakes.JIRA_CLOUD_ID, fakes.JIRA_OTHER_CLOUD_ID]
    state = j.start(j.token(FINANCE))
    j.fake.jira_codes["code-1"] = ACCOUNT
    page = j.callback(state, "code-1")
    assert page.status_code == 200 and "choose your Jira site" in page.text
    assert page.headers["cache-control"] == "no-store"
    assert page.headers["referrer-policy"] == "no-referrer"
    assert "default-src 'none'" in page.headers["content-security-policy"]
    assert "code-1" not in page.text and state not in page.text

    # Single use: the same state (and code) never completes twice.
    assert j.callback(state, "code-1").status_code == 400
    assert "invalid_state" in j.callback(state, "code-1").text

    row = j.connection()
    assert (row.state, row.external_identity) == ("connected", ACCOUNT)
    assert row.metadata["cloud_id"] is None
    assert {s["cloud_id"] for s in row.metadata["sites"]} == {
        fakes.JIRA_CLOUD_ID,
        fakes.JIRA_OTHER_CLOUD_ID,
    }
    sealed = owner_exec(j.db, "SELECT purpose, sealed FROM integration_secrets").all()
    assert {s.purpose for s in sealed} == {"access_token", "refresh_token"}
    assert all(
        b"fake-jira" not in bytes(s.sealed) and b"r1-" not in bytes(s.sealed) for s in sealed
    )

    # Not yet approved by an administrator: no read reaches Jira.
    before = len(j.fake.requests)
    assert code(j.preview(FINANCE, OPEN)) == "identity_not_mapped"
    assert len(j.fake.requests) == before
    pending = j.admin("GET", "")["jira_pending"]
    assert [(p["user_id"], p["external_user_id"]) for p in pending] == [(j.uid(FINANCE), ACCOUNT)]
    j.approve(FINANCE)
    card = j.card(FINANCE)
    assert card["identity_mapped"] is True and card["sites"]["selected"] is None

    # Approved but no site chosen: never a guess between sites.
    r = j.preview(FINANCE, OPEN)
    assert r.status_code == 200 and r.json()["detail_code"] == "site_not_selected"
    assert code(j.site(FINANCE, "00000000-0000-4000-8000-000000000000")) == "site_not_found"
    assert j.site(FINANCE, fakes.JIRA_CLOUD_ID).status_code == 200
    r = j.preview(FINANCE, OPEN)
    assert r.status_code == 200, r.text
    assert [e["locator"]["object_ref"] for e in r.json()["evidence"]] == ["NT-1"]
    # The other employee has no binding of their own.
    assert code(j.preview(SALES, OPEN)) == "setup_needed"


def test_expired_denied_superseded_and_ended_session_requests_never_connect(j: J) -> None:
    token = j.token(FINANCE)
    j.fake.jira_codes.update({"a": ACCOUNT, "b": ACCOUNT, "c": ACCOUNT, "d": ACCOUNT})

    old = j.start(token)
    newer = j.start(token)  # supersedes the first request
    assert "invalid_state" in j.callback(old, "a").text

    assert "access_denied" in j.callback(newer, error="access_denied").text

    late = j.start(token)
    j.advance(timedelta(minutes=11))
    assert "state_expired" in j.callback(late, "b").text
    j.advance(-timedelta(minutes=11))

    ended = j.start(token)
    owner_exec(
        j.db, "UPDATE sessions SET revoked_at = now() WHERE user_id = :u", {"u": j.uid(FINANCE)}
    )
    assert "session_ended" in j.callback(ended, "c").text

    assert "invalid_state" in j.callback("not-a-real-state", "d").text
    assert owner_exec(j.db, "SELECT count(*) FROM integration_connections").scalar_one() == 0
    # No code was exchanged for any of them.
    assert j.fake.jira_token_calls == 0


def test_disabled_connector_or_removed_permission_after_start_stops_the_callback(j: J) -> None:
    j.fake.jira_codes.update({"a": ACCOUNT, "b": ACCOUNT})
    state = j.start(j.token(FINANCE))
    j.admin(
        "PUT",
        "/policies",
        {"operation": "jira.search_issues", "enabled": False, "allowed_groups": ["all-staff"]},
    )
    assert "operation_not_allowed" in j.callback(state, "a").text
    j.admin(
        "PUT",
        "/policies",
        {"operation": "jira.search_issues", "enabled": True, "allowed_groups": ["all-staff"]},
    )
    state = j.start(j.token(FINANCE))
    owner_exec(
        j.db,
        "UPDATE tenant_settings SET enabled_connectors = array_remove(enabled_connectors, 'jira')",
    )
    assert "connector_disabled" in j.callback(state, "b").text
    assert j.fake.jira_token_calls == 0


def test_broader_scopes_or_no_site_are_refused(j: J) -> None:
    j.fake.jira_scope = "read:jira-work read:me offline_access write:jira-work"
    assert "unexpected_scope" in j.connect(FINANCE, code="a").text
    j.fake.jira_scope = fakes.JIRA_SCOPES
    j.fake.jira_sites = []
    assert "no_jira_site" in j.connect(FINANCE, code="b").text
    assert owner_exec(j.db, "SELECT count(*) FROM integration_secrets").scalar_one() == 0


def test_one_atlassian_account_binds_to_one_employee(j: J) -> None:
    assert j.connect(FINANCE, code="a").status_code == 200
    assert "account_in_use" in j.connect(SALES, code="b").text


def test_an_approval_for_another_account_does_not_open_reads(j: J) -> None:
    j.connect(FINANCE)
    j.site(FINANCE, fakes.JIRA_CLOUD_ID)
    j.approve(FINANCE, OTHER_ACCOUNT)
    assert code(j.preview(FINANCE, OPEN)) == "identity_not_mapped"
    assert j.card(FINANCE)["identity_mapped"] is False


# -- token lifecycle -----------------------------------------------------------------------


def test_expired_access_token_refreshes_once_and_rotates_the_refresh_token(j: J) -> None:
    j.ready()
    calls = j.fake.jira_token_calls
    assert j.preview(FINANCE, OPEN).status_code == 200
    assert j.fake.jira_token_calls == calls  # still fresh
    first_refresh = next(iter(j.fake.jira_refresh))
    j.advance(timedelta(hours=2))
    assert j.preview(FINANCE, OPEN).status_code == 200
    assert j.fake.jira_token_calls == calls + 1
    assert first_refresh not in j.fake.jira_refresh  # rotated: the old one is spent
    assert j.preview(FINANCE, OPEN).status_code == 200
    assert j.fake.jira_token_calls == calls + 1  # the new access token is reused


def test_concurrent_reads_refresh_once(j: J) -> None:
    j.ready()
    j.advance(timedelta(hours=2))
    row = owner_exec(
        j.db, "SELECT id, generation FROM integration_connections WHERE provider = 'jira'"
    ).one()

    @dataclass
    class Caller:
        tenant_id: UUID
        user_id: UUID
        request_id: str | None = None

    caller = Caller(j.tenant(), UUID(j.uid(FINANCE)))
    calls = j.fake.jira_token_calls
    tokens: list[str] = []
    errors: list[Exception] = []

    def take() -> None:
        try:
            tokens.append(j.service.jira.access_token(caller, row.id, row.generation))
        except Exception as exc:
            errors.append(exc)

    threads = [threading.Thread(target=take) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors and len(tokens) == 4 and len(set(tokens)) == 1
    assert j.fake.jira_token_calls == calls + 1


def test_refused_refresh_ends_the_connection_and_asks_to_reconnect(j: J) -> None:
    j.ready()
    first = j.preview(FINANCE, OPEN).json()["evidence"][0]["id"]
    j.fake.jira_refresh.clear()  # revoked at Atlassian (invalid_grant)
    j.advance(timedelta(hours=2))
    r = j.preview(FINANCE, OPEN)
    assert (r.status_code, code(r)) == (409, "reconnect_required")
    row = j.connection()
    assert (row.state, row.last_error_code) == ("expired", "reconnect_required")
    assert owner_exec(j.db, "SELECT count(*) FROM integration_secrets").scalar_one() == 0
    assert j.card(FINANCE)["state"] == "expired"
    assert code(j.preview(FINANCE, OPEN)) == "expired"
    opened = j.client.get(f"{BASE}/evidence/{first}", headers=auth(j.token(FINANCE)))
    assert opened.json()["state"] == "revoked"  # earlier citations stop opening
    # Reconnecting the same account restores reads (approval and site are kept).
    assert "Jira is connected." in j.connect(FINANCE, code="again").text
    assert j.preview(FINANCE, OPEN).status_code == 200


def test_a_different_account_behind_the_refresh_is_refused(j: J) -> None:
    j.ready()
    j.fake.jira_me[ACCOUNT] = OTHER_ACCOUNT
    j.advance(timedelta(hours=2))
    assert code(j.preview(FINANCE, OPEN)) == "reconnect_required"
    assert j.connection().last_error_code == "identity_changed"


def test_transient_refresh_failure_keeps_the_connection(j: J) -> None:
    j.ready()
    j.advance(timedelta(hours=2))
    j.fake.fail["jira_auth"] = "unavailable"
    r = j.preview(FINANCE, OPEN)
    assert (r.status_code, code(r)) == (503, "provider_unavailable")
    assert j.connection().state == "connected"
    del j.fake.fail["jira_auth"]
    assert j.preview(FINANCE, OPEN).status_code == 200


# -- sites -----------------------------------------------------------------------------------


def test_duplicate_keys_across_sites_never_mix_and_switching_site_ends_old_citations(j: J) -> None:
    j.fake.jira_sites = [fakes.JIRA_CLOUD_ID, fakes.JIRA_OTHER_CLOUD_ID]
    j.ready()
    main = j.preview(FINANCE, {"issue_keys": ["NT-1"]}).json()["evidence"]
    assert [e["text"] for e in main] == ["Complete Riyadh commercial registration"]
    assert main[0]["locator"]["url"].startswith(fakes.JIRA_SITE)
    assert j.site(FINANCE, fakes.JIRA_OTHER_CLOUD_ID).status_code == 200
    other = j.preview(FINANCE, {"issue_keys": ["NT-1"]}).json()["evidence"]
    assert [e["text"] for e in other] == ["Other site: renew Cairo office lease"]
    assert other[0]["locator"]["url"].startswith(fakes.JIRA_OTHER_SITE)
    opened = j.client.get(f"{BASE}/evidence/{main[0]['id']}", headers=auth(j.token(FINANCE)))
    assert opened.json() == {"state": "revoked", "reason": "connection_changed"}
    # Tokens were re-sealed for the new generation and still open.
    assert j.preview(FINANCE, OPEN).status_code == 200


def test_citation_rechecks_issue_visibility_with_the_readers_own_grant(j: J) -> None:
    """A stored Jira link is handed out only after this reader's grant still returns the
    issue now; an issue restricted after the read is revoked, with no link."""

    j.ready()
    shown = j.preview(FINANCE, {"issue_keys": ["NT-1"]}).json()["evidence"]
    citation = f"{BASE}/evidence/{shown[0]['id']}"
    token = auth(j.token(FINANCE))
    calls = len(j.fake.requests)
    opened = j.client.get(citation, headers=token).json()
    assert opened["state"] == "valid" and opened["url"].endswith("/browse/NT-1")
    asked = [r for r in j.fake.requests[calls:] if r.path.endswith("/search/jql")]
    assert asked and 'key in ("NT-1")' in asked[0].query["jql"][0]
    assert asked[0].headers["authorization"].startswith("Bearer ")  # the reader's token
    j.fake.jira_hidden.add("NT-1")
    try:
        opened = j.client.get(citation, headers=token).json()
    finally:
        j.fake.jira_hidden.clear()
    assert opened == {"state": "revoked", "reason": "issue_not_visible"}
    assert "url" not in opened
    # Restored at Jira: the same citation opens again.
    assert j.client.get(citation, headers=token).json()["state"] == "valid"


def test_disconnect_erases_tokens_and_reports_remote_removal_pending(j: J) -> None:
    j.ready()
    r = j.client.post(f"{BASE}/jira/disconnect", headers=auth(j.token(FINANCE)))
    assert r.json() == {"state": "disconnected", "remote_revocation": "pending"}
    assert owner_exec(j.db, "SELECT count(*) FROM integration_secrets").scalar_one() == 0
    assert code(j.preview(FINANCE, OPEN)) == "setup_needed"
    with pytest.raises(JiraUnavailable):
        row = owner_exec(
            j.db, "SELECT id, generation FROM integration_connections WHERE provider = 'jira'"
        ).one()

        @dataclass
        class Caller:
            tenant_id: UUID
            user_id: UUID
            request_id: str | None = None

        j.service.jira.access_token(
            Caller(j.tenant(), UUID(j.uid(FINANCE))), row.id, row.generation
        )


def test_migration_0036_round_trip_and_mapping_formats() -> None:
    from alembic import command
    from alembic.config import Config

    count = "SELECT count(*) FROM pg_proc WHERE proname = 'jira_oauth_request_lookup'"
    with disposable_database(seed=True, revision="0035_evidence_verification") as db:
        migrate(db, "0036_jira_oauth")
        assert owner_exec(db, count).scalar_one() == 1
        tenant = db.foundation.tenants["niletech"]
        user = tenant.users["finance-reader"].id
        insert = (
            "INSERT INTO integration_identity_mappings (tenant_id, provider, user_id,"
            " external_user_id, verified_by) VALUES (:t, :p, :u, :x, :u)"
        )
        owner_exec(db, insert, {"t": tenant.id, "p": "jira", "u": user, "x": OTHER_ACCOUNT})
        with pytest.raises(Exception, match="check"):
            owner_exec(db, insert, {"t": tenant.id, "p": "slack", "u": user, "x": ACCOUNT})
        with pytest.raises(Exception, match="check"):
            owner_exec(db, insert, {"t": tenant.id, "p": "github", "u": user, "x": ACCOUNT})
        config = Config("alembic.ini")
        config.attributes["url"] = db.owner_url
        with pytest.MonkeyPatch.context() as env:
            env.setenv("EAIOS_APP_DB_ROLE", db.app_role)
            env.setenv("EAIOS_REPORT_DB_ROLE", db.report_role)
            command.downgrade(config, "0035_evidence_verification")
            assert owner_exec(db, count).scalar_one() == 0
            command.upgrade(config, "0036_jira_oauth")
        assert owner_exec(db, count).scalar_one() == 1
