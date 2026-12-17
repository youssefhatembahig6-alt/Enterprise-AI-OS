"""ADR 1001 PR 0 acceptance: permissions, isolation and mid-run changes for the consultant
integrations, through the real API, PostgreSQL row-level security and the offline fakes.

MOCKED provider evidence: the fakes in ``app.integrations.fakes`` stand in for Google Docs,
Odoo, Jira, Slack and Tavily web search. This proves the application's own policy, isolation
and evidence rules, not live provider behaviour (live smoke tests are pending per PR).
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.integrations import fakes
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
OTHER = "isolation-test/finance-reader"
BASE = "/api/v1/connectors"


@dataclass
class H:
    client: TestClient
    db: DbHarness
    fake: fakes.FakeProviders

    def token(self, ref: str) -> str:
        return login(self.client, self.db, ref)

    def tenant(self, slug: str) -> str:
        return str(self.db.foundation.tenants[slug].id)

    def uid(self, ref: str) -> str:
        slug, key = ref.split("/", 1)
        return str(self.db.foundation.tenants[slug].users[key].id)

    def enable(self, provider: str, slug: str = "niletech") -> None:
        owner_exec(
            self.db,
            "UPDATE tenant_settings SET enabled_connectors = array_append("
            " array_remove(enabled_connectors, :p), :p) WHERE tenant_id = :t",
            {"p": provider, "t": self.tenant(slug)},
        )

    def disable(self, provider: str, slug: str = "niletech") -> None:
        owner_exec(
            self.db,
            "UPDATE tenant_settings SET enabled_connectors = array_remove(enabled_connectors, :p)"
            " WHERE tenant_id = :t",
            {"p": provider, "t": self.tenant(slug)},
        )

    def post(self, ref: str, path: str, body: Any = None) -> Any:
        return self.client.post(BASE + path, json=body, headers=auth(self.token(ref)))

    def admin(self, method: str, path: str, body: Any = None) -> Any:
        r = self.client.request(
            method,
            "/api/v1/admin/integrations" + path,
            json=body,
            headers=auth(self.token(OPERATOR)),
        )
        assert r.status_code == 200, r.text
        return r.json()

    def policy(self, operation: str, groups: list[str], enabled: bool = True) -> None:
        self.admin(
            "PUT",
            "/policies",
            {"operation": operation, "enabled": enabled, "allowed_groups": groups},
        )

    def source(self, provider: str, ref: str, groups: list[str]) -> str:
        body = {
            "provider": provider,
            "external_ref": ref,
            "label": f"{provider} {ref}",
            "allowed_groups": groups,
        }
        return str(self.admin("POST", "/sources", body)["source_id"])

    def preview(self, ref: str, provider: str, body: dict[str, Any]) -> Any:
        return self.post(ref, f"/{provider}/preview", body)


INVOICES = {"operation": "odoo.read_invoices", "date_from": "2027-01-01", "date_to": "2027-03-31"}


def code(response: Any) -> str:
    return str(response.json()["error"]["code"])


@pytest.fixture(scope="module")
def db() -> Iterator[DbHarness]:
    with disposable_database(seed=True) as harness:
        yield harness


@pytest.fixture
def h(db: DbHarness, stub_http_url: str, tmp_path: Path) -> Iterator[H]:
    key = tmp_path / "integration.key"
    key.write_text("MDEyMzQ1Njc4OWFiY2RlZjAxMjM0NTY3ODlhYmNkZWY=")
    settings = make_settings(
        db,
        stub_http_url,
        INTEGRATIONS_FAKE="true",
        INTEGRATION_TOKEN_KEY_FILE=str(key),
        WEB_SEARCH_HOURLY_USER_LIMIT=2,
    )
    fake = fakes.FakeProviders()
    with TestClient(create_app(settings, integrations_transport=fake.transport())) as client:
        client.app.state.integrations.clock = fakes.fixed_now  # type: ignore[attr-defined]
        yield H(client, db, fake)
    # Every test starts from "all off": switches, policies, sources, connections.
    for table in (
        "integration_evidence",
        "integration_usage",
        "integration_identity_mappings",
        "integration_secrets",
        "integration_sources",
        "integration_policies",
        "integration_connections",
    ):
        owner_exec(db, f"DELETE FROM {table}")  # noqa: S608 - fixed names
    for provider in ("google_docs", "odoo", "jira", "slack", "web_search"):
        for slug in ("niletech", "isolation-test"):
            H(None, db, fake).disable(provider, slug)  # type: ignore[arg-type]


def setup_odoo(h: H) -> str:
    h.enable("odoo")
    r = h.post(OPERATOR, "/odoo/test")
    assert r.status_code == 200 and r.json()["ok"], r.text
    h.policy("odoo.read_invoices", ["finance-team"])
    return h.source("odoo", "1", ["finance-team"])


# -- defaults ------------------------------------------------------------------------------


def test_everything_is_off_by_default(h: H) -> None:
    r = h.client.get(f"{BASE}/status", headers=auth(h.token(FINANCE)))
    assert r.status_code == 200
    providers = r.json()["providers"]
    assert {p: v["state"] for p, v in providers.items()} == dict.fromkeys(
        ["google_docs", "odoo", "jira", "slack", "web_search"], "disabled"
    )
    r = h.preview(FINANCE, "odoo", INVOICES)
    assert (r.status_code, code(r)) == (403, "disabled")
    packs = owner_exec(h.db, "SELECT enabled_packs FROM tenant_settings").scalars().all()
    assert not any("consultant" in p for p in packs)
    assert not h.fake.requests  # nothing reached any provider


def test_requests_cannot_name_identity_or_unknown_fields(h: H) -> None:
    setup_odoo(h)
    for extra in (
        {"tenant_id": h.tenant("isolation-test")},
        {"user_id": h.uid(OPERATOR)},
        {"domain": [["state", "=", "draft"]]},
        {"model": "res.partner"},
    ):
        r = h.preview(FINANCE, "odoo", {**INVOICES, **extra})
        assert (r.status_code, code(r)) == (422, "invalid_request"), r.text
    r = h.client.get(f"{BASE}/github/status", headers=auth(h.token(FINANCE)))
    assert r.status_code == 422


# -- layered permissions and isolation -----------------------------------------------------


def test_odoo_permission_layers_isolation_and_evidence(h: H) -> None:
    h.enable("odoo")
    assert h.post(FINANCE, "/odoo/test").status_code == 403  # operators test tenant links
    assert h.post(OPERATOR, "/odoo/test").json()["ok"] is True
    r = h.preview(FINANCE, "odoo", INVOICES)
    assert code(r) == "operation_not_allowed"  # no policy row: nobody
    h.policy("odoo.read_invoices", ["finance-team"])
    assert code(h.preview(FINANCE, "odoo", INVOICES)) == "no_sources"
    source = h.source("odoo", "1", ["finance-team"])

    r = h.preview(FINANCE, "odoo", INVOICES)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["outcome"] == "ok" and body["fake"] is True
    usd = next(e for e in body["evidence"] if e["facts"]["currency"] == "USD")
    assert usd["facts"]["amount_residual"] == "750.00" and usd["untrusted"] is True
    assert {e["facts"]["currency"] for e in body["evidence"]} == {"USD", "EUR"}

    assert code(h.preview(SALES, "odoo", INVOICES)) == "operation_not_allowed"
    assert code(
        h.preview(FINANCE, "odoo", {**INVOICES, "operation": "odoo.read_sales_orders"})
    ) == (
        "operation_not_allowed"  # operations are switched separately
    )

    # Second tenant: switched on, its own policy and connection, A's source ID copied.
    h.enable("odoo", "isolation-test")
    other = h.tenant("isolation-test")
    owner_exec(
        h.db,
        "INSERT INTO integration_policies (tenant_id, provider, operation, enabled,"
        " allowed_groups) VALUES (:t, 'odoo', 'odoo.read_invoices', true, '{finance-team}')",
        {"t": other},
    )
    owner_exec(
        h.db,
        "INSERT INTO integration_connections (id, tenant_id, provider, state, fake)"
        " VALUES (gen_random_uuid(), :t, 'odoo', 'connected', true)",
        {"t": other},
    )
    r = h.preview(OTHER, "odoo", {**INVOICES, "source_ids": [source]})
    assert (r.status_code, code(r)) == (403, "source_not_allowed")
    assert code(h.preview(OTHER, "odoo", INVOICES)) == "no_sources"

    # Evidence is personal and tenant-bound: others get a plain 404.
    evidence_id = usd["id"]
    assert (
        h.client.get(f"{BASE}/evidence/{evidence_id}", headers=auth(h.token(FINANCE))).json()[
            "state"
        ]
        == "valid"
    )
    for ref in (SALES, OTHER, OPERATOR):
        r = h.client.get(f"{BASE}/evidence/{evidence_id}", headers=auth(h.token(ref)))
        assert r.status_code == 404

    # Audit: actor, operation, outcome and counts; never amounts, text or request values.
    rows = owner_exec(
        h.db,
        "SELECT action, decision, reason, details::text AS d FROM audit_events"
        " WHERE event_type = 'integration.read' ORDER BY id",
    ).all()
    assert {r.reason for r in rows} >= {"operation_not_allowed", "no_sources", "ok"}
    assert not any("750" in r.d or "INV/" in r.d for r in rows)


def test_role_change_mid_read_discards_the_result(h: H) -> None:
    setup_odoo(h)
    finance_team = owner_exec(
        h.db,
        "SELECT id FROM groups WHERE key = 'finance-team' AND tenant_id = :t",
        {"t": h.tenant("niletech")},
    ).scalar_one()
    params = {"u": h.uid(FINANCE), "g": finance_team}
    token = h.token(FINANCE)

    def remove(_: str) -> None:
        owner_exec(
            h.db, "DELETE FROM group_memberships WHERE user_id = :u AND group_id = :g", params
        )

    h.fake.on_call = remove
    try:
        r = h.client.post(f"{BASE}/odoo/preview", json=INVOICES, headers=auth(token))
    finally:
        h.fake.on_call = None
        owner_exec(
            h.db,
            "INSERT INTO group_memberships (tenant_id, user_id, group_id)"
            " VALUES (:t, :u, :g) ON CONFLICT DO NOTHING",
            {**params, "t": h.tenant("niletech")},
        )
    assert r.status_code == 200
    assert (r.json()["outcome"], r.json()["evidence"]) == ("denied", [])
    assert r.json()["detail_code"] == "changed_during_read"


def test_disconnect_or_disabled_switch_during_read_and_evidence_invalidation(h: H) -> None:
    setup_odoo(h)
    first = h.preview(FINANCE, "odoo", INVOICES).json()["evidence"][0]["id"]

    def disconnect(_: str) -> None:
        owner_exec(
            h.db,
            "UPDATE integration_connections SET state = 'disconnected',"
            " generation = generation + 1 WHERE provider = 'odoo'",
        )

    h.fake.on_call = disconnect
    try:
        r = h.preview(FINANCE, "odoo", INVOICES)
    finally:
        h.fake.on_call = None
    assert (r.json()["outcome"], r.json()["evidence"]) == ("denied", [])
    recheck = h.client.get(f"{BASE}/evidence/{first}", headers=auth(h.token(FINANCE))).json()
    assert recheck["state"] == "revoked"

    # Reconnecting is a new generation: the old evidence stays invalid.
    assert h.post(OPERATOR, "/odoo/test").json()["ok"] is True
    recheck = h.client.get(f"{BASE}/evidence/{first}", headers=auth(h.token(FINANCE))).json()
    assert recheck == {"state": "revoked", "reason": "connection_changed"}

    h.fake.on_call = lambda _: h.disable("odoo")
    try:
        r = h.preview(FINANCE, "odoo", INVOICES)
    finally:
        h.fake.on_call = None
    assert r.json()["outcome"] == "denied"
    assert code(h.preview(FINANCE, "odoo", INVOICES)) == "disabled"


def test_disconnect_api_is_operator_only_for_tenant_links(h: H) -> None:
    setup_odoo(h)
    assert h.post(FINANCE, "/odoo/disconnect").status_code == 403
    r = h.post(OPERATOR, "/odoo/disconnect")
    assert r.json() == {"state": "disconnected", "remote_revocation": "not_applicable"}
    status = h.client.get(f"{BASE}/odoo/status", headers=auth(h.token(OPERATOR))).json()
    assert status["state"] == "disconnected" and status["can_disconnect"] is False
    assert code(h.preview(FINANCE, "odoo", INVOICES)) == "setup_needed"


# -- personal bindings ---------------------------------------------------------------------


def test_jira_bindings_are_personal_and_tokens_sealed(h: H) -> None:
    h.enable("jira")
    h.policy("jira.search_issues", ["all-staff"])
    h.source("jira", "NT", ["all-staff"])
    assert code(h.preview(FINANCE, "jira", {"statuses": ["open"]})) == "setup_needed"
    assert h.post(FINANCE, "/jira/start").json() == {"state": "connected", "fake": True}
    # Connected is not enough: an administrator approves the account first (layer 5).
    assert code(h.preview(FINANCE, "jira", {"statuses": ["open"]})) == "identity_not_mapped"
    pending = h.admin("GET", "")["jira_pending"]
    assert [p["user_id"] for p in pending] == [h.uid(FINANCE)]
    h.admin(
        "PUT",
        "/jira-mappings",
        {"user_id": h.uid(FINANCE), "external_user_id": pending[0]["external_user_id"]},
    )
    assert h.admin("GET", "")["jira_pending"] == []
    r = h.preview(FINANCE, "jira", {"statuses": ["open"], "due_before": "2027-03-15"})
    assert r.status_code == 200, r.text
    keys = {e["locator"]["object_ref"] for e in r.json()["evidence"]}
    assert keys == {"NT-1"}  # due 10 March, still open
    assert code(h.preview(SALES, "jira", {})) == "setup_needed"  # no borrowing

    sealed = owner_exec(h.db, "SELECT sealed FROM integration_secrets").scalars().all()
    assert len(sealed) == 1 and b"fake-jira" not in bytes(sealed[0])

    assert h.post(SALES, "/jira/start").status_code == 200
    assert h.post(SALES, "/jira/disconnect").json()["state"] == "disconnected"
    assert h.preview(FINANCE, "jira", {}).status_code == 200  # others unaffected
    assert owner_exec(h.db, "SELECT count(*) FROM integration_secrets").scalar_one() == 1
    sent = [r for r in h.fake.requests if r.host == "api.atlassian.com"]
    assert all(r.method == "GET" and "/search/jql" in r.path for r in sent)
    assert all("jql" in r.query and 'project in ("NT")' in r.query["jql"][0] for r in sent)


def test_docs_selections_are_personal_and_copied_ids_fail(h: H) -> None:
    h.enable("google_docs")
    h.policy("docs.read_document", ["all-staff"])
    for ref in (FINANCE, SALES):
        assert h.post(ref, "/google_docs/start").status_code == 200
    link = f"https://docs.google.com/document/d/{fakes.DOC_FORECAST}/edit"
    selected = h.post(FINANCE, "/google_docs/documents", {"document": link, "label": "Forecast"})
    source = selected.json()["source_id"]
    r = h.preview(FINANCE, "google_docs", {"document": link, "source_ids": [source]})
    assert r.status_code == 200, r.text
    texts = [e["text"] for e in r.json()["evidence"]]
    assert "Phased plan | 1,720,000 | First 18 months, all categories" in texts
    copied = h.preview(
        SALES, "google_docs", {"document": fakes.DOC_FORECAST, "source_ids": [source]}
    )
    assert code(copied) == "source_not_allowed"
    assert code(h.preview(SALES, "google_docs", {"document": fakes.DOC_FORECAST})) == "no_sources"
    r = h.client.delete(f"{BASE}/sources/{source}", headers=auth(h.token(SALES)))
    assert r.status_code == 404  # another user's selection is not theirs to remove


# -- Slack and web search ------------------------------------------------------------------


def test_slack_requires_mapping_and_treats_text_as_evidence(h: H) -> None:
    h.enable("slack")
    assert h.post(OPERATOR, "/slack/test").json()["ok"] is True
    h.policy("slack.read_channel_history", ["all-staff"])
    h.source("slack", fakes.SLACK_CHANNEL, ["all-staff"])
    assert code(h.preview(FINANCE, "slack", {})) == "identity_not_mapped"
    h.admin(
        "PUT",
        "/slack-mappings",
        {"user_id": h.uid(FINANCE), "external_user_id": fakes.SLACK_MEMBER},
    )
    r = h.preview(FINANCE, "slack", {"days": 7})
    assert r.status_code == 200, r.text
    items = r.json()["evidence"]
    assert {e["kind"] for e in items} == {"conversation"}
    assert any(e["text"] == fakes.INJECTION for e in items)
    paths = {(x.host, x.path) for x in h.fake.requests}
    assert paths <= {
        ("slack.com", f"/api/{m}")
        for m in (
            "auth.test",
            "users.info",
            "conversations.info",
            "conversations.members",
            "conversations.history",
        )
    }
    assert all(x.method == "GET" for x in h.fake.requests)  # no posting, ever
    two = h.client.post(
        "/api/v1/admin/integrations/sources",
        headers=auth(h.token(OPERATOR)),
        json={
            "provider": "slack",
            "external_ref": "C0SECOND001",
            "label": "x",
            "allowed_groups": ["all-staff"],
        },
    )
    assert two.status_code == 409


def test_web_search_needs_exact_approval_safe_query_and_budget(h: H) -> None:
    h.enable("web_search")
    assert h.post(OPERATOR, "/web_search/test").json()["ok"] is True
    h.policy("web.search", ["all-staff"])
    query = "Saudi Arabia business registration official guidance"
    digest = hashlib.sha256(query.encode()).hexdigest()
    wrong = h.preview(
        FINANCE, "web_search", {"query": query + " now", "approved_query_sha256": digest}
    )
    assert code(wrong) == "query_not_approved"
    unsafe_q = "NileTech Riyadh registration"
    unsafe = h.preview(
        FINANCE,
        "web_search",
        {"query": unsafe_q, "approved_query_sha256": hashlib.sha256(unsafe_q.encode()).hexdigest()},
    )
    assert code(unsafe) == "query_unsafe"
    assert not h.fake.requests  # nothing left the server before approval and screening
    ok = h.preview(FINANCE, "web_search", {"query": query, "approved_query_sha256": digest})
    assert ok.status_code == 200 and ok.json()["outcome"] == "ok"
    assert {e["kind"] for e in ok.json()["evidence"]} == {"public_lead"}
    (sent,) = h.fake.requests
    assert (sent.host, sent.method, sent.path) == ("api.tavily.com", "POST", "/search")
    assert not sent.query and json.loads(sent.body)["query"] == query
    assert h.fake.web_queries == [query]  # exactly the approved text, nothing added
    assert "niletech" not in (sent.body + str(sent.query)).lower()
    assert (
        h.preview(
            FINANCE, "web_search", {"query": query, "approved_query_sha256": digest}
        ).status_code
        == 200
    )
    limited = h.preview(FINANCE, "web_search", {"query": query, "approved_query_sha256": digest})
    assert code(limited) == "user_rate_limited"


def test_one_failing_provider_leaves_the_others_usable(h: H) -> None:
    setup_odoo(h)
    h.enable("slack")
    h.post(OPERATOR, "/slack/test")
    h.policy("slack.read_channel_history", ["all-staff"])
    h.source("slack", fakes.SLACK_CHANNEL, ["all-staff"])
    h.admin(
        "PUT",
        "/slack-mappings",
        {"user_id": h.uid(FINANCE), "external_user_id": fakes.SLACK_MEMBER},
    )
    h.fake.fail["slack"] = "unavailable"
    r = h.preview(FINANCE, "slack", {})
    assert r.status_code == 200 and r.json()["outcome"] == "unavailable"
    h.fake.fail["slack"] = "rate_limited"
    r = h.preview(FINANCE, "slack", {})
    assert (r.json()["outcome"], r.json()["retry_after_seconds"]) == ("rate_limited", 17)
    assert h.preview(FINANCE, "odoo", INVOICES).json()["outcome"] == "ok"
    status = h.client.get(f"{BASE}/status", headers=auth(h.token(FINANCE))).json()["providers"]
    assert status["odoo"]["state"] == "connected" and status["slack"]["state"] == "connected"


# -- migration -----------------------------------------------------------------------------


def test_migration_0032_upgrades_and_downgrades_cleanly() -> None:
    from alembic import command
    from alembic.config import Config

    tables = "SELECT count(*) FROM information_schema.tables WHERE table_name LIKE 'integration_%'"
    with disposable_database(seed=True, revision="0031_google_workspace") as db:
        migrate(db, "head")
        assert owner_exec(db, tables).scalar_one() == 7
        owner_exec(
            db,
            "UPDATE tenant_settings SET enabled_connectors ="
            " array_append(enabled_connectors, 'odoo'),"
            " enabled_packs = array_append(enabled_packs, 'consultant')",
        )
        config = Config("alembic.ini")
        config.attributes["url"] = db.owner_url
        with pytest.MonkeyPatch.context() as env:
            env.setenv("EAIOS_APP_DB_ROLE", db.app_role)
            env.setenv("EAIOS_REPORT_DB_ROLE", db.report_role)
            command.downgrade(config, "0031_google_workspace")
            assert owner_exec(db, tables).scalar_one() == 0
            rows = owner_exec(db, "SELECT enabled_packs, enabled_connectors FROM tenant_settings")
            for packs, connectors in rows.all():
                assert "consultant" not in packs and "odoo" not in connectors
            with pytest.raises(Exception, match="enabled_connectors_check"):
                owner_exec(db, "UPDATE tenant_settings SET enabled_connectors = '{odoo}'")
            command.upgrade(config, "head")
        assert owner_exec(db, tables).scalar_one() == 7


def test_web_search_canaries_never_leave_the_server(h: H) -> None:
    """Staff names and emails, the tenant and customers are blocked even when approved."""

    h.enable("web_search")
    assert h.post(OPERATOR, "/web_search/test").json()["ok"] is True
    h.policy("web.search", ["all-staff"])
    owner_exec(
        h.db,
        "INSERT INTO sales_customers (tenant_id, id, name, region, country, since_date)"
        " VALUES (:t, gen_random_uuid(), 'Canary Trading Company', 'Gulf', 'SA', '2025-01-01')",
        {"t": h.tenant("niletech")},
    )
    operator = h.db.foundation.tenants["niletech"].users["access-admin"]
    try:
        for q in (
            "canary trading company riyadh expansion",
            f"{operator.display_name} riyadh",
            "niletech solutions riyadh",
            f"{operator.email.split('@')[0]} profile",
        ):
            r = h.preview(
                FINANCE,
                "web_search",
                {"query": q, "approved_query_sha256": hashlib.sha256(q.encode()).hexdigest()},
            )
            assert code(r) == "query_unsafe", q
        assert not h.fake.requests and not h.fake.web_queries
    finally:
        owner_exec(h.db, "DELETE FROM sales_customers WHERE name = 'Canary Trading Company'")


def test_web_search_tenant_daily_quota(h: H, monkeypatch: pytest.MonkeyPatch) -> None:
    h.enable("web_search")
    assert h.post(OPERATOR, "/web_search/test").json()["ok"] is True
    h.policy("web.search", ["all-staff"])
    service = h.client.app.state.integrations  # type: ignore[attr-defined]
    monkeypatch.setattr(
        service,
        "settings",
        service.settings.model_copy(update={"web_search_daily_tenant_budget": 1}),
    )
    q = "Saudi Arabia commercial registration steps"
    body = {"query": q, "approved_query_sha256": hashlib.sha256(q.encode()).hexdigest()}
    assert h.preview(FINANCE, "web_search", body).status_code == 200
    assert code(h.preview(SALES, "web_search", body)) == "quota_exhausted"
    assert len(h.fake.web_queries) == 1


def test_only_one_active_slack_channel_even_under_concurrent_adds(h: H) -> None:
    """Two operators adding different Slack channels at once: one wins, the other gets
    one_channel_only; the database index enforces it whatever the timing."""

    import threading

    h.enable("slack")
    token = auth(h.token(OPERATOR))
    statuses: list[int] = []
    barrier = threading.Barrier(2)

    def add(channel: str) -> None:
        barrier.wait()
        r = h.client.post(
            "/api/v1/admin/integrations/sources",
            json={
                "provider": "slack",
                "external_ref": channel,
                "label": channel,
                "allowed_groups": ["all-staff"],
            },
            headers=token,
        )
        statuses.append(r.status_code)

    threads = [threading.Thread(target=add, args=(c,)) for c in ("C0RIYADH001", "C0OTHER0001")]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    assert sorted(statuses) == [200, 409]
    active = owner_exec(
        h.db,
        "SELECT count(*) FROM integration_sources WHERE provider = 'slack' AND active"
        " AND owner_user_id IS NULL AND tenant_id = :t",
        {"t": h.tenant("niletech")},
    ).scalar_one()
    assert active == 1
    # The invariant holds below the service too: a second direct insert is refused.
    with pytest.raises(Exception, match="integration_sources_one_slack_channel"):
        owner_exec(
            h.db,
            "INSERT INTO integration_sources (id, tenant_id, provider, object_kind,"
            " external_ref, label, classification, allowed_groups, created_by)"
            " SELECT gen_random_uuid(), tenant_id, 'slack', object_kind, 'C0THIRD0001', 'x',"
            " classification, allowed_groups, created_by FROM integration_sources"
            " WHERE provider = 'slack' AND tenant_id = :t",
            {"t": h.tenant("niletech")},
        )


def test_migration_0037_refuses_duplicates_and_round_trips() -> None:
    from alembic import command
    from alembic.config import Config

    index = (
        "SELECT count(*) FROM pg_indexes WHERE indexname = 'integration_sources_one_slack_channel'"
    )
    with disposable_database(seed=True, revision="0036_jira_oauth") as db:
        tenant = db.foundation.tenants["niletech"]
        creator = next(iter(tenant.users.values())).id
        for channel in ("C0RIYADH001", "C0OTHER0001"):
            owner_exec(
                db,
                "INSERT INTO integration_sources (id, tenant_id, provider, object_kind,"
                " external_ref, label, classification, allowed_groups, created_by)"
                " VALUES (gen_random_uuid(), :t, 'slack', 'channel', :c, :c, 'internal',"
                " '{all-staff}', :u)",
                {"t": tenant.id, "c": channel, "u": creator},
            )
        with pytest.raises(Exception, match="more than one active Slack channel"):
            migrate(db, "0037_slack_one_channel")
        owner_exec(
            db, "UPDATE integration_sources SET active = false WHERE external_ref = 'C0OTHER0001'"
        )
        migrate(db, "0037_slack_one_channel")
        assert owner_exec(db, index).scalar_one() == 1
        config = Config("alembic.ini")
        config.attributes["url"] = db.owner_url
        with pytest.MonkeyPatch.context() as env:
            env.setenv("EAIOS_APP_DB_ROLE", db.app_role)
            env.setenv("EAIOS_REPORT_DB_ROLE", db.report_role)
            command.downgrade(config, "0036_jira_oauth")
            assert owner_exec(db, index).scalar_one() == 0
            command.upgrade(config, "0037_slack_one_channel")
        assert owner_exec(db, index).scalar_one() == 1
