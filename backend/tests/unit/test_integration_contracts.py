"""ADR 1001 PR 0: provider contract, transport rules and the five offline fakes.

These run without PostgreSQL. The fakes are MOCKED evidence for the adapters' own
parsing and bounds; live provider behaviour is checked separately (docs/consultant).
"""

from __future__ import annotations

import json
import re
import time
import uuid
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import ValidationError

from app.config import Settings
from app.integrations import fakes
from app.integrations.adapters import (
    MAX_ITEMS,
    GoogleDocsAdapter,
    JiraAdapter,
    OdooAdapter,
    SlackAdapter,
    WebSearchAdapter,
    build_jql,
    odoo_summary,
    safe_result_url,
)
from app.integrations.contracts import (
    PROVIDER_OPERATIONS,
    Budget,
    Cancelled,
    Completeness,
    DocsReadRequest,
    EvidenceKind,
    JiraSearchRequest,
    OdooReadRequest,
    Operation,
    Outcome,
    Provider,
    ProviderContext,
    ReadResult,
    SlackHistoryRequest,
    WebSearchRequest,
)
from app.integrations.http import Deadline, ProviderError, ProviderHttp, check_origin
from app.integrations.secrets import TokenSealer, aad, read_secret_file
from app.integrations.web_screen import normalize, screen
from app.tenancy.config import CONNECTORS, PACKS

ROOT = Path(__file__).resolve().parents[3]
BUDGET = Budget(request_timeout=5, total_seconds=20, max_pages=3, max_bytes=2_000_000)
NOW = fakes.fixed_now()


BASE_SETTINGS = {
    "DATABASE_URL": "postgresql+psycopg://u:p@127.0.0.1:5432/db",
    "REDIS_URL": "redis://127.0.0.1:6379/0",
    "QDRANT_URL": "http://127.0.0.1:6333",
    "S3_ENDPOINT_URL": "http://127.0.0.1:8333",
    "JWT_SECRET": "x" * 40,
}


def settings(**kw: Any) -> Settings:
    return Settings(**{**BASE_SETTINGS, **kw})


def ctx(provider: Provider, refs: set[str], credential: str | None, **kw: Any) -> ProviderContext:
    configs: dict[Provider, dict[str, Any]] = {
        Provider.ODOO: {"database": "fake", "company_id": fakes.ODOO_COMPANY},
        Provider.JIRA: {"cloud_id": fakes.JIRA_CLOUD_ID, "site_url": fakes.JIRA_SITE},
        Provider.SLACK: {"workspace_id": fakes.SLACK_TEAM, "member_id": fakes.SLACK_MEMBER},
    }
    config = configs.get(provider, {})
    base = ProviderContext(
        uuid.uuid4(),
        uuid.uuid4(),
        uuid.uuid4(),
        1,
        "acct",
        frozenset(refs),
        credential,
        True,
        config,
        NOW,
    )
    return replace(base, **kw)


def http(fake: fakes.FakeProviders, origin: str, max_bytes: int = 2_000_000) -> ProviderHttp:
    return ProviderHttp(
        origin, transport=fake.transport(), allow_local_http=False, max_bytes=max_bytes
    )


# -- vocabularies stay in step -----------------------------------------------------------


def test_vocabularies_match_migration_tenancy_and_web_client() -> None:
    migration = (
        ROOT / "backend/app/db/migrations/versions/0032_consultant_integrations.py"
    ).read_text()
    client = (ROOT / "apps/web/src/integrations.ts").read_text()
    assert "consultant" in PACKS
    for provider in Provider:
        assert provider.value in CONNECTORS
        assert f"'{provider.value}'" in migration
        assert f'"{provider.value}"' in client
        for op in PROVIDER_OPERATIONS[provider]:
            assert f"('{provider.value}', '{op.value}')" in migration
            assert f'"{op.value}"' in client
    assert set(Operation) == {op for ops in PROVIDER_OPERATIONS.values() for op in ops}


# -- typed requests ------------------------------------------------------------------------


def test_docs_request_accepts_ids_and_canonical_links_only() -> None:
    link = f"https://docs.google.com/document/d/{fakes.DOC_FORECAST}/edit?tab=t.0"
    assert DocsReadRequest(document=link).document == fakes.DOC_FORECAST
    assert DocsReadRequest(document=fakes.DOC_FORECAST).document == fakes.DOC_FORECAST
    for bad in (
        f"http://docs.google.com/document/d/{fakes.DOC_FORECAST}",
        f"https://docs.google.com.attacker.invalid/document/d/{fakes.DOC_FORECAST}",
        f"https://drive.google.com/file/d/{fakes.DOC_FORECAST}",
        f"https://attacker.invalid/?u=https://docs.google.com/document/d/{fakes.DOC_FORECAST}",
        "../../etc/passwd/aaaaaaaaaaaaaaaaaaaaaaaa",
    ):
        with pytest.raises(ValidationError):
            DocsReadRequest(document=bad)


def test_requests_refuse_identity_and_passthrough_fields() -> None:
    for field_name in ("tenant_id", "user_id", "role", "jql", "domain", "url", "model"):
        with pytest.raises(ValidationError):
            JiraSearchRequest.model_validate({field_name: "x"})
    with pytest.raises(ValidationError):
        JiraSearchRequest(projects=('NT") OR project = "HR',))
    with pytest.raises(ValidationError):
        OdooReadRequest(
            operation="odoo.read_invoices", date_from=date(2027, 3, 1), date_to=date(2026, 1, 1)
        )
    with pytest.raises(ValidationError):
        SlackHistoryRequest(days=30)
    with pytest.raises(ValidationError):
        WebSearchRequest(query="x" * 201, approval_id=uuid.uuid4())


def test_jql_is_built_from_validated_values_and_allowed_projects() -> None:
    request = JiraSearchRequest(
        projects=("NT", "HR"),
        issue_keys=("NT-1", "HR-2"),
        statuses=("open",),
        due_before=date(2027, 3, 15),
    )
    jql = build_jql(request, frozenset({"NT"}))
    assert jql == (
        'project in ("NT") AND key in ("NT-1") AND statusCategory != "Done"'
        ' AND duedate < "2027-03-15" ORDER BY key ASC'
    )
    with pytest.raises(ValueError, match="no allowed project"):
        build_jql(JiraSearchRequest(projects=("HR",)), frozenset({"NT"}))


# -- transport rules -----------------------------------------------------------------------


def test_origins_are_https_and_never_carry_paths() -> None:
    assert check_origin("https://api.example.com", allow_local_http=False) == (
        "https://api.example.com"
    )
    for bad in ("http://api.example.com", "https://api.example.com/x", "https://u@h.example"):
        with pytest.raises(ValueError):
            check_origin(bad, allow_local_http=True)
    assert check_origin("http://127.0.0.1:8069", allow_local_http=True).startswith("http://")
    with pytest.raises(ValueError):
        check_origin("http://127.0.0.1:8069", allow_local_http=False)


def _client(handler: Any, max_bytes: int = 1000) -> ProviderHttp:
    return ProviderHttp(
        "https://p.example",
        transport=httpx.MockTransport(handler),
        allow_local_http=False,
        max_bytes=max_bytes,
    )


def test_redirects_are_refused_and_rate_limits_return_retry_after() -> None:
    redirect = _client(lambda r: httpx.Response(302, headers={"Location": "https://x.invalid"}))
    with pytest.raises(ProviderError, match="redirect_refused"):
        redirect.request("GET", "/a", deadline=Deadline.start(BUDGET))
    limited = _client(lambda r: httpx.Response(429, headers={"Retry-After": "17"}))
    with pytest.raises(ProviderError) as caught:
        limited.request("GET", "/a", deadline=Deadline.start(BUDGET))
    assert caught.value.retry_after == 17
    assert limited.calls == 1  # 429 is never retried


def test_one_retry_for_transient_failures_and_size_bound() -> None:
    answers = iter([httpx.Response(503), httpx.Response(200, json={"ok": True})])
    flaky = _client(lambda r: next(answers))
    assert flaky.request("GET", "/a", deadline=Deadline.start(BUDGET)) == {"ok": True}
    assert flaky.calls == 2
    big = _client(lambda r: httpx.Response(200, content=b"[" + b"1," * 2000 + b"1]"))
    with pytest.raises(ProviderError, match="response_too_large"):
        big.request("GET", "/a", deadline=Deadline.start(BUDGET))
    with pytest.raises(ProviderError, match="bad_path"):
        big.request("GET", "//attacker.invalid/x", deadline=Deadline.start(BUDGET))


def test_exhausted_budget_stops_before_calling() -> None:
    client = _client(lambda r: httpx.Response(200, json={}))
    deadline = Deadline(replace(BUDGET, total_seconds=0.01), time.monotonic() - 1)
    with pytest.raises(ProviderError, match="budget_exhausted"):
        client.request("GET", "/a", deadline=deadline)
    assert client.calls == 0


# -- Google Docs ---------------------------------------------------------------------------


def test_docs_nested_tabs_and_tables_without_suggestions() -> None:
    fake = fakes.FakeProviders()
    adapter = GoogleDocsAdapter(http(fake, fakes.DOCS_ORIGIN))
    result = adapter.read(
        ctx(Provider.GOOGLE_DOCS, {fakes.DOC_FORECAST}, "fake-google:u1"),
        DocsReadRequest(document=fakes.DOC_FORECAST),
        BUDGET,
    )
    assert result.outcome is Outcome.OK
    texts = [e.text or "" for e in result.evidence]
    assert "Current plan | 1,950,000 | First 18 months, all categories" in texts
    assert "Phased plan | 1,720,000 | First 18 months, all categories" in texts
    assert not any("9,999,999" in t for t in texts)  # suggestions excluded
    nested = next(e for e in result.evidence if "unknown" in (e.text or ""))
    assert nested.locator.detail["tab"] == "Assumptions"
    assert nested.locator.detail["heading"] == "Assumptions"
    row = next(e for e in result.evidence if "Phased" in (e.text or ""))
    assert row.locator.detail["table_row"] == "2"
    assert row.locator.url and row.locator.url.endswith("?tab=t.costs")
    assert {e.revision for e in result.evidence} == {"rev-a"}
    assert all(e.kind is EvidenceKind.INTERNAL_RECORD for e in result.evidence)
    sent = fake.requests[-1]
    assert sent.query["suggestionsViewMode"] == ["PREVIEW_WITHOUT_SUGGESTIONS"]


def test_docs_refuses_unselected_and_maps_denial() -> None:
    fake = fakes.FakeProviders()
    adapter = GoogleDocsAdapter(http(fake, fakes.DOCS_ORIGIN))
    request = DocsReadRequest(document=fakes.DOC_PRIVATE)
    unselected = adapter.read(ctx(Provider.GOOGLE_DOCS, {fakes.DOC_FORECAST}, "t"), request, BUDGET)
    assert unselected.outcome is Outcome.DENIED and not fake.requests
    denied = adapter.read(
        ctx(Provider.GOOGLE_DOCS, {fakes.DOC_PRIVATE}, "fake-google:u1"), request, BUDGET
    )
    assert denied.outcome is Outcome.DENIED and denied.detail_code == "forbidden"


def test_changed_document_changes_revision_and_hashes() -> None:
    fake = fakes.FakeProviders()
    adapter = GoogleDocsAdapter(http(fake, fakes.DOCS_ORIGIN))
    c = ctx(Provider.GOOGLE_DOCS, {fakes.DOC_FORECAST}, "fake-google:u1")
    before = adapter.read(c, DocsReadRequest(document=fakes.DOC_FORECAST), BUDGET)
    fake.phased_cost = "1,850,000"
    after = adapter.read(c, DocsReadRequest(document=fakes.DOC_FORECAST), BUDGET)
    assert {e.revision for e in after.evidence} == {"rev-b"}
    assert {e.content_hash() for e in before.evidence} != {e.content_hash() for e in after.evidence}


# -- Odoo ----------------------------------------------------------------------------------


def odoo_read(fake: fakes.FakeProviders, operation: str, page: int = 40, **kw: Any) -> Any:
    adapter = OdooAdapter(http(fake, fakes.FAKE_ODOO_ORIGIN))
    adapter.page_size = page
    request = OdooReadRequest(
        operation=operation, date_from=date(2027, 1, 1), date_to=date(2027, 3, 31), **kw
    )
    return adapter.read(ctx(Provider.ODOO, {"1"}, "fake-odoo-key"), request, BUDGET)


def test_odoo_invoices_are_posted_customer_invoices_with_separate_currencies() -> None:
    fake = fakes.FakeProviders()
    result = odoo_read(fake, "odoo.read_invoices")
    assert result.outcome is Outcome.OK
    facts = {e.facts["record"]: e.facts for e in result.evidence}
    # No draft; the refund comes back as its own kind of document.
    assert set(facts) == {"INV/2027/00001", "INV/2027/00002", "RINV/2027/00001"}
    assert facts["RINV/2027/00001"]["document"] == "customer_refund"
    assert facts["INV/2027/00001"]["document"] == "customer_invoice"
    usd = facts["INV/2027/00001"]
    assert (usd["currency"], usd["amount_untaxed"], usd["amount_tax"]) == (
        "USD",
        "1000.00",
        "150.00",
    )
    assert usd["amount_residual"] == "750.00" and usd["residual_observed_at"]
    assert facts["INV/2027/00002"]["currency"] == "EUR"
    assert {m.currency for e in result.evidence for m in e.money} == {"USD", "EUR"}
    assert all(isinstance(m.amount, Decimal) for e in result.evidence for m in e.money)
    body = fake.requests[-1].body
    assert '"partner_id"' not in body and '"state", "=", "posted"' in body.replace('","', '", "')


def test_odoo_orders_exclude_cancelled_and_other_companies_and_page_stably() -> None:
    fake = fakes.FakeProviders()
    result = odoo_read(fake, "odoo.read_sales_orders")
    assert [e.facts["record"] for e in result.evidence] == ["S00011"]
    assert result.completeness is Completeness.COMPLETE
    fake = fakes.FakeProviders()
    invoices = odoo_read(fake, "odoo.read_invoices", page=2)
    assert invoices.completeness is Completeness.NON_ATOMIC
    assert [e.locator.object_ref for e in invoices.evidence] == [
        "account.move:21",
        "account.move:22",
        "account.move:24",
    ]
    reads = [r for r in fake.requests if r.path.endswith("/search_read")]
    assert [r.body.count('"offset"') for r in reads] == [1, 1]
    # A short last page is confirmed by a count before the read is called complete.
    assert [r.path.rsplit("/", 1)[1] for r in fake.requests][-1] == "search_count"
    truncated = odoo_read(fakes.FakeProviders(), "odoo.read_invoices", page=1, limit=1)
    assert truncated.outcome is Outcome.TRUNCATED  # never a total from a cut result


def test_odoo_outstanding_is_exactly_750_and_totals_never_mix_currencies_or_refunds() -> None:
    result = odoo_read(fakes.FakeProviders(), "odoo.read_invoices")
    usd = next(e.facts for e in result.evidence if e.facts["record"] == "INV/2027/00001")
    # USD 1,000 untaxed + USD 150 tax, USD 400 applied: USD 750 open.
    assert (usd["amount_total"], usd["amount_settled"], usd["amount_residual"]) == (
        "1150.00",
        "400.00",
        "750.00",
    )
    summary = odoo_summary(result.evidence, complete=True)
    by = {(g["document"], g["currency"]): g for g in summary}
    assert set(by) == {
        ("customer_invoice", "USD"),
        ("customer_invoice", "EUR"),
        ("customer_refund", "USD"),
    }
    assert by[("customer_invoice", "USD")]["amount_residual"] == "750.00"
    assert by[("customer_invoice", "EUR")]["amount_residual"] == "500.00"
    assert by[("customer_refund", "USD")]["amount_total"] == "115.00"
    assert odoo_summary(result.evidence, complete=False) is None
    orders = odoo_read(fakes.FakeProviders(), "odoo.read_sales_orders")
    assert "amount_residual" not in odoo_summary(orders.evidence, complete=True)[0]


def test_odoo_order_dates_include_the_whole_last_day() -> None:
    fake = fakes.FakeProviders()
    adapter = OdooAdapter(http(fake, fakes.FAKE_ODOO_ORIGIN))
    request = OdooReadRequest(
        operation="odoo.read_sales_orders", date_from=date(2027, 2, 1), date_to=date(2027, 2, 10)
    )
    result = adapter.read(ctx(Provider.ODOO, {"1"}, "fake-odoo-key"), request, BUDGET)
    assert [e.facts["record"] for e in result.evidence] == ["S00011"]  # 10 Feb 09:00
    assert '"2027-02-11 00:00:00"' in fake.requests[-1].body


def test_odoo_test_checks_schema_and_company_without_res_company() -> None:
    fake = fakes.FakeProviders()
    adapter = OdooAdapter(http(fake, fakes.FAKE_ODOO_ORIGIN))
    result = adapter.test(ctx(Provider.ODOO, {"1"}, "fake-odoo-key"), BUDGET)
    assert (result.ok, result.code) == (True, "ok")
    assert result.account and "NileTech KSA" in result.account
    assert [r.path.rsplit("/", 1)[-1] for r in fake.requests] == [
        "fields_get",
        "fields_get",
        "search_read",
    ]
    assert not any("res.company" in r.path for r in fake.requests)
    wrong = adapter.test(ctx(Provider.ODOO, {"1"}, "wrong-key"), BUDGET)
    assert not wrong.ok


def test_odoo_rejects_amounts_that_do_not_add_up(monkeypatch: pytest.MonkeyPatch) -> None:
    rows = fakes._odoo_moves()
    rows[0]["amount_tax"] = 151.0
    monkeypatch.setattr(fakes, "_odoo_moves", lambda: rows)
    result = odoo_read(fakes.FakeProviders(), "odoo.read_invoices")
    assert (result.outcome, result.detail_code) == (Outcome.UNAVAILABLE, "invalid_response")


def test_odoo_company_must_be_allowlisted() -> None:
    fake = fakes.FakeProviders()
    adapter = OdooAdapter(http(fake, fakes.FAKE_ODOO_ORIGIN))
    request = OdooReadRequest(
        operation="odoo.read_invoices", date_from=date(2027, 1, 1), date_to=date(2027, 3, 31)
    )
    result = adapter.read(ctx(Provider.ODOO, {"2"}, "fake-odoo-key"), request, BUDGET)
    assert result.outcome is Outcome.DENIED and not fake.requests


# -- Jira ----------------------------------------------------------------------------------


def test_jira_restricted_issue_and_blocker_links_do_not_leak() -> None:
    fake = fakes.FakeProviders(jira_restricted={"restricted"}, page_size=2)
    adapter = JiraAdapter(http(fake, fakes.JIRA_ORIGIN))
    request = JiraSearchRequest(statuses=("open",))
    full = adapter.read(ctx(Provider.JIRA, {"NT"}, "fake-jira:reader"), request, BUDGET)
    keys = {e.locator.object_ref for e in full.evidence}
    assert keys == {"NT-1", "NT-3", "NT-4", "NT-5"}
    assert full.completeness is Completeness.NON_ATOMIC
    blocked = next(e for e in full.evidence if e.locator.object_ref == "NT-5")
    assert blocked.facts["blocked_by"] == "NT-1,NT-3"
    limited = adapter.read(ctx(Provider.JIRA, {"NT"}, "fake-jira:restricted"), request, BUDGET)
    blocked = next(e for e in limited.evidence if e.locator.object_ref == "NT-5")
    assert blocked.facts["blocked_by"] == "NT-1"  # NT-3 is neither named nor counted
    assert "NT-3" not in repr(limited)
    reg = next(e for e in full.evidence if e.locator.object_ref == "NT-1")
    assert (
        reg.facts["due_date"] == "2027-03-10"
        and reg.locator.url == f"{fakes.JIRA_SITE}/browse/NT-1"
    )
    malicious = next(e for e in full.evidence if e.locator.object_ref == "NT-4")
    assert malicious.text == fakes.INJECTION  # carried as display text only


# -- Slack ---------------------------------------------------------------------------------


def test_slack_reads_people_messages_only_with_locators() -> None:
    fake = fakes.FakeProviders(page_size=3)
    adapter = SlackAdapter(http(fake, fakes.SLACK_ORIGIN))
    c = ctx(Provider.SLACK, {fakes.SLACK_CHANNEL}, "xoxb-fake-bot", now=NOW)
    result = adapter.read(c, SlackHistoryRequest(days=14), BUDGET)
    texts = [e.text for e in result.evidence]
    assert "Registration cleared for Riyadh." in texts and fakes.INJECTION in texts
    assert "Daily digest" not in texts and "joined" not in texts
    # No thread replies, file shares or deleted-message tombstones.
    assert not {
        "Reply inside a thread",
        "Here is the lease scan",
        "This message was deleted.",
    } & set(texts)
    other = next(e for e in result.evidence if e.text == "Fit-out budget looks fine to me.")
    assert other.facts["author_is_reader"] is False and other.facts["author"] == "U0FAKEMEM2"
    assert all(e.kind is EvidenceKind.CONVERSATION for e in result.evidence)
    edited = next(e for e in result.evidence if "edited" in (e.text or ""))
    assert edited.facts["edited"] is True
    assert result.evidence[0].locator.detail == {
        "channel": fakes.SLACK_CHANNEL,
        "ts": "1805025600.000100",
    }
    assert result.evidence[0].locator.url == (
        "https://nt-demo.slack.com/archives/C0RIYADH001/p1805025600000100"
    )


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        (lambda f: f.slack_users[fakes.SLACK_MEMBER].update(deleted=True), "member_not_eligible"),
        (
            lambda f: f.slack_users[fakes.SLACK_MEMBER].update(is_restricted=True),
            "member_not_eligible",
        ),
        (
            lambda f: f.slack_users[fakes.SLACK_MEMBER].update(is_ultra_restricted=True),
            "member_not_eligible",
        ),
        (
            lambda f: f.slack_users[fakes.SLACK_MEMBER].update(team_id="T0OTHER001"),
            "member_not_eligible",
        ),
        (lambda f: f.slack_users.pop(fakes.SLACK_MEMBER), "member_not_eligible"),
        (
            lambda f: f.slack_channels[fakes.SLACK_CHANNEL].update(is_private=True),
            "channel_not_eligible",
        ),
        (
            lambda f: f.slack_channels[fakes.SLACK_CHANNEL].update(is_archived=True),
            "channel_not_eligible",
        ),
        (
            lambda f: f.slack_channels[fakes.SLACK_CHANNEL].update(is_ext_shared=True),
            "channel_not_eligible",
        ),
        (
            lambda f: f.slack_channels[fakes.SLACK_CHANNEL].update(is_shared=True),
            "channel_not_eligible",
        ),
        (
            lambda f: f.slack_channels[fakes.SLACK_CHANNEL].update(is_im=True),
            "channel_not_eligible",
        ),
        (lambda f: f.slack_channels.pop(fakes.SLACK_CHANNEL), "channel_not_eligible"),
        (
            lambda f: f.slack_members[fakes.SLACK_CHANNEL].discard(fakes.SLACK_MEMBER),
            "not_a_member",
        ),
        (
            lambda f: f.slack_members[fakes.SLACK_CHANNEL].discard(fakes.SLACK_BOT_USER),
            "bot_not_in_channel",
        ),
    ],
)
def test_slack_fails_closed_before_reading_history(change: Any, expected: str) -> None:
    fake = fakes.FakeProviders(page_size=1)  # members are paged too
    change(fake)
    adapter = SlackAdapter(http(fake, fakes.SLACK_ORIGIN))
    result = adapter.read(
        ctx(Provider.SLACK, {fakes.SLACK_CHANNEL}, "xoxb-fake-bot"), SlackHistoryRequest(), BUDGET
    )
    assert (result.outcome, result.detail_code) == (Outcome.DENIED, expected)
    assert not result.evidence
    assert "/api/conversations.history" not in {r.path for r in fake.requests}


def test_slack_guest_or_unmapped_identity_and_wrong_workspace_are_refused() -> None:
    fake = fakes.FakeProviders()
    adapter = SlackAdapter(http(fake, fakes.SLACK_ORIGIN))
    guest = ctx(
        Provider.SLACK,
        {fakes.SLACK_CHANNEL},
        "xoxb-fake-bot",
        config={"workspace_id": fakes.SLACK_TEAM, "member_id": fakes.SLACK_GUEST},
    )
    assert adapter.read(guest, SlackHistoryRequest(), BUDGET).detail_code == "member_not_eligible"
    unmapped = ctx(
        Provider.SLACK,
        {fakes.SLACK_CHANNEL},
        "xoxb-fake-bot",
        config={"workspace_id": fakes.SLACK_TEAM},
    )
    assert (
        adapter.read(unmapped, SlackHistoryRequest(), BUDGET).detail_code == "identity_not_mapped"
    )
    other = ctx(
        Provider.SLACK,
        {fakes.SLACK_CHANNEL},
        "xoxb-fake-bot",
        config={"workspace_id": "T0OTHER001", "member_id": fakes.SLACK_MEMBER},
    )
    assert adapter.read(other, SlackHistoryRequest(), BUDGET).detail_code == "wrong_workspace"


def test_slack_rate_limit_and_wrong_workspace() -> None:
    fake = fakes.FakeProviders(fail={"slack": "rate_limited"})
    adapter = SlackAdapter(http(fake, fakes.SLACK_ORIGIN))
    result = adapter.read(
        ctx(Provider.SLACK, {fakes.SLACK_CHANNEL}, "xoxb-fake-bot"), SlackHistoryRequest(), BUDGET
    )
    assert result.outcome is Outcome.RATE_LIMITED and result.retry_after_seconds == 17
    ok = SlackAdapter(http(fakes.FakeProviders(), fakes.SLACK_ORIGIN))
    wrong = ok.test(
        ctx(Provider.SLACK, set(), "xoxb-fake-bot", config={"workspace_id": "T9"}), BUDGET
    )
    assert (wrong.ok, wrong.code) == (False, "wrong_workspace")
    two = ok.read(
        ctx(Provider.SLACK, {fakes.SLACK_CHANNEL, fakes.SLACK_OTHER_CHANNEL}, "x"),
        SlackHistoryRequest(),
        BUDGET,
    )
    assert two.outcome is Outcome.DENIED


def test_checkpoint_cancels_before_the_next_page() -> None:
    fake = fakes.FakeProviders(page_size=1)
    adapter = SlackAdapter(http(fake, fakes.SLACK_ORIGIN))
    calls = {"n": 0}

    def checkpoint() -> None:
        calls["n"] += 1
        if calls["n"] > 1:
            raise Cancelled("changed")

    c = ctx(Provider.SLACK, {fakes.SLACK_CHANNEL}, "xoxb-fake-bot", checkpoint=checkpoint, now=NOW)
    with pytest.raises(Cancelled):
        adapter.read(c, SlackHistoryRequest(days=14), BUDGET)
    assert [r.path for r in fake.requests].count("/api/conversations.history") == 1


# -- web search ----------------------------------------------------------------------------


def test_web_results_are_safe_deduplicated_public_leads() -> None:
    fake = fakes.FakeProviders()
    adapter = WebSearchAdapter(http(fake, fakes.TAVILY_ORIGIN))
    query = "business registration official guidance"
    request = WebSearchRequest(query=query, approval_id=uuid.uuid4())
    result = adapter.read(ctx(Provider.WEB_SEARCH, set(), "fake-tavily-key"), request, BUDGET)
    urls = [e.locator.object_ref for e in result.evidence]
    assert urls == [
        "https://registration.example.gov/guide",
        "https://news.example.com/registration-times",
    ]
    assert all(
        e.kind is EvidenceKind.PUBLIC_LEAD and e.facts["page_read"] is False
        for e in result.evidence
    )
    assert result.evidence[0].facts["published"] == "2026-10-01"
    assert result.evidence[1].facts["published"] is None  # undated stays undated
    assert result.evidence[1].facts["published_known"] is False
    assert {e.facts["provider"] for e in result.evidence} == {"Tavily"}
    (sent,) = fake.requests
    assert (sent.host, sent.method, sent.path) == ("api.tavily.com", "POST", "/search")
    assert sent.headers["authorization"] == "Bearer fake-tavily-key"
    assert not sent.query  # nothing in the URL
    assert json.loads(sent.body) == {
        "query": query,
        "max_results": 5,
        "search_depth": "basic",
        "topic": "general",
        "include_answer": False,
        "include_raw_content": False,
        "include_images": False,
    }


def test_web_search_sends_only_a_tavily_shaped_key_and_handles_429() -> None:
    query = "business registration official guidance"
    request = WebSearchRequest(query=query, approval_id=uuid.uuid4())
    fake = fakes.FakeProviders()
    adapter = WebSearchAdapter(http(fake, fakes.TAVILY_ORIGIN))
    live = ctx(Provider.WEB_SEARCH, set(), "xoxb-not-a-tavily-key", fake=False)
    assert adapter.read(live, request, BUDGET).detail_code == "invalid_key_format"
    assert adapter.test(live, BUDGET).code == "invalid_key_format"
    assert not fake.requests  # a wrong key never leaves the server
    limited = fakes.FakeProviders(fail={"web_search": "rate_limited"})
    result = WebSearchAdapter(http(limited, fakes.TAVILY_ORIGIN)).read(
        ctx(Provider.WEB_SEARCH, set(), "fake-tavily-key"), request, BUDGET
    )
    assert result.outcome is Outcome.RATE_LIMITED and result.retry_after_seconds == 17
    assert len(limited.requests) == 1  # never retried: every call spends quota
    redirected = fakes.FakeProviders(fail={"web_search": "redirect"})
    result = WebSearchAdapter(http(redirected, fakes.TAVILY_ORIGIN)).read(
        ctx(Provider.WEB_SEARCH, set(), "fake-tavily-key"), request, BUDGET
    )
    assert result.outcome is Outcome.UNAVAILABLE
    assert {r.host for r in redirected.requests} == {"api.tavily.com"}


@pytest.mark.parametrize(
    "query",
    [
        "Riyadh 1.8M budget",
        "phased hiring $150,000",
        "office cost \u0661\u0665\u0660\u0660\u0660\u0660\u0660 ريال",
        "NT-1 registration status",
        "contact ops@example.com",
        "tvly-abcdefgh1234 usage",
        "intranet 10.0.0.5 portal",
        "wiki.corp riyadh plan",
        "channel C0RIYADH001 notes",
        "invoice INV/2027/00001",
        "confidential expansion memo",
        "https://example.com/report",
    ],
)
def test_web_query_screen_blocks_private_content(query: str) -> None:
    assert unsafe_query(query, [])


def test_web_query_screen_allows_plain_public_questions() -> None:
    for query in (
        "Saudi Arabia foreign company commercial registration steps",
        "Riyadh office lease market trends",
        "تسجيل شركة أجنبية في السعودية",
    ):
        assert not unsafe_query(query, ["Acme Holdings Ltd"])
    assert unsafe_query("acme holdings ltd riyadh", ["Acme Holdings Ltd"])


@pytest.mark.parametrize(
    "url",
    [
        "http://example.com",
        "javascript:alert(1)",
        "https://127.0.0.1/",
        "https://10.0.0.5/x",
        "https://localhost/",
        "https://printer.local/",
        "https://printer.local./",
        "https://127.1/",
        "https://8.8.8.8/",
        "https://[2001:4860:4860::8888]/",
        "https://company.example:invalid/",
        "https://example.org%2elocal/",
        "https://example.org\\@public.example/",
        "https://wiki.corp/",
        "https://intranet.internal/x",
        "https://[::1]/",
        "https://169.254.169.254/latest",
        "https://user:pw@example.com/",
        "https://[::1]/",
        "file:///etc/passwd",
    ],
)
def test_unsafe_result_links_are_dropped(url: str) -> None:
    assert safe_result_url(url) is None


def unsafe_query(query: str, names: list[str] | tuple[str, ...]) -> bool:
    return screen(query, list(names)).reason is not None


def test_local_query_screen_keeps_private_values_local() -> None:
    private = ("niletech", "NileTech Solutions", "finance.reader@niletech.example")
    assert not unsafe_query("Saudi Arabia business registration official guidance", private)
    for bad in (
        "NileTech Riyadh registration",
        "cost USD 1,950,000 plan",
        "send to a@b.example",
        "https://intranet.example/x",
        "xoxb-123 token",
    ):
        assert unsafe_query(bad, private), bad


# The names below stand for a tenant's private lists; all synthetic.
SCREEN_NAMES = [
    "niletech",
    "NileTech Solutions",
    "finance.reader@niletech.test",
    "Finance Reader",
    "Canary Trading Company",
    "ACM",
    "\u0634\u0631\u0643\u0629 \u0627\u0644\u0646\u062e\u0628\u0629",  # Arabic customer
    "U0FAKEMEM1",
]


@pytest.mark.parametrize(
    "query",
    [
        # English and Arabic amounts, Arabic-Indic and Persian digits
        "Riyadh 1.8M budget",
        "phased hiring $150,000",
        "budget 2 million",
        "\u0645\u064a\u0632\u0627\u0646\u064a\u0629 \u0661\u066b\u0668 \u0645\u0644\u064a\u0648\u0646",
        "\u0662 \u0645\u0644\u064a\u0648\u0646 \u062f\u0648\u0644\u0627\u0631",
        "cost \u06f1\u06f5\u06f0\u06f0\u06f0\u06f0 total",
        # identifiers
        "NT-12 status",
        "order S00011",
        "employee U0FAKEMEM1",
        "atlassian 5b10ac8d82e05b22cc7d4ef5",
        "fe80::1 admin",
        # confidential phrases, English and Arabic (with and without diacritics)
        "internal use only plan",
        "under NDA terms",
        "\u0645\u0630\u0643\u0631\u0629 \u0633\u0631\u064a\u0629",
        "\u0633\u0650\u0631\u0651\u064a\u0651\u0629 \u0627\u0644\u062e\u0637\u0629",
        "\u0643\u0644\u0645\u0629 \u0627\u0644\u0645\u0631\u0648\u0631 \u0644\u0644\u0646\u0638\u0627\u0645",
        # private names: spacing, case, full-width, zero-width and look-alike letters
        "nile tech riyadh",
        "NILETECH riyadh",
        "\uff2e\uff49\uff4c\uff45\uff34\uff45\uff43\uff48",
        "Nile\u200bTech riyadh",
        "N\u0456leTech riyadh",  # Cyrillic i
        "acm riyadh",  # a short customer name, as a whole word
        "finance reader role",
        "finance.reader profile",
        "\u0634\u0631\u0643\u0647 \u0627\u0644\u0646\u062e\u0628\u0647 \u0627\u0644\u0631\u064a\u0627\u0636",
        "\u0634\u0631\u0643\u0629 \u0627\u0644\u0646\u0640\u0640\u062e\u0628\u0629",  # tatweel
    ],
)
def test_screen_blocks_private_content_in_any_script(query: str) -> None:
    assert unsafe_query(query, SCREEN_NAMES), query


@pytest.mark.parametrize(
    "query",
    [
        "Saudi Arabia foreign company commercial registration steps",
        "Riyadh office lease market trends 2027",
        "\u062a\u0633\u062c\u064a\u0644 \u0634\u0631\u0643\u0629 \u0623\u062c\u0646\u0628\u064a\u0629 \u0641\u064a \u0627\u0644\u0633\u0639\u0648\u062f\u064a\u0629",
        "academy riyadh office",  # contains "acm" letters but not the word
        "community hiring guidance Riyadh",
        "\u0637\u0631\u064a\u0642 \u0633\u0631\u064a\u0639",  # "fast road": not "secret"
        "Vision 2030 business licensing",
    ],
)
def test_screen_allows_plain_public_questions_in_any_script(query: str) -> None:
    assert not unsafe_query(query, SCREEN_NAMES), query


# D1: the tenant name written in Arabic letters, with spacing, punctuation, diacritics,
# tatweel, invisible characters, prefixes, Persian letters and common spelling variants.
@pytest.mark.parametrize(
    "query",
    [
        "\u0646\u0627\u064a\u0644\u062a\u0643",  # نايلتك
        "\u0646\u0627\u064a\u0644 \u062a\u0643 \u0633\u0648\u0644\u064a\u0648\u0634\u0646\u0632",  # نايل تك سوليوشنز
        "\u0646\u0627\u064a\u0644 \u062a\u0643 \u0633\u0648\u0644\u0648\u0634\u0646",  # نايل تك سولوشن
        "\u0646\u0627\u064a\u0644 \u062a\u0643",  # نايل تك
        "\u0646\u064a\u0644\u062a\u0643",  # نيلتك
        "\u0646\u0627\u064a\u0644\u062a\u064a\u0643",  # نايلتيك
        "\u0646\u0627\u064a\u0644 \u062a\u064a\u0643",  # نايل تيك
        "\u0646\u0627\u064a\u0644\u062a\u0634",  # نايلتش ("ch" as sh)
        "\u0646\u0627 \u064a\u0644 \u062a\u0643",  # split letters
        "\u0646\u0627\u064a\u0644-\u062a\u0643",  # hyphen
        "\u0646\u0627\u064a\u0644.\u062a\u0643",  # dot
        "\u0646\u0627\u064a\u0644\u060c\u062a\u0643",  # Arabic comma
        "\u0646\u064e\u0627\u064a\u0652\u0644\u0652\u062a\u0650\u0643",  # diacritics
        "\u0646\u0627\u064a\u0640\u0640\u0640\u0644\u062a\u0643",  # tatweel
        "\u0646\u0627\u064a\u200b\u0644\u062a\u0643",  # zero-width space
        "\u0646\u0627\u064a\u0644\u062a\u06a9",  # Persian kaf
        "\u0627\u0644\u0646\u0627\u064a\u0644\u062a\u0643",  # article
        "\u0648\u0646\u0627\u064a\u0644\u062a\u0643",  # "and"
        "\u0628\u0646\u0627\u064a\u0644 \u062a\u0643",  # "with"
        "\u0646\u0627\u064a\u0644 tech",  # mixed scripts
        "Nile \u062a\u0643",
        "\u0634\u0631\u0643\u0629 \u0646\u0627\u064a\u0644 \u062a\u0643 \u0641\u064a \u0627\u0644\u0631\u064a\u0627\u0636",  # شركة نايل تك في الرياض
        "\u0641\u0627\u064a\u0646\u0627\u0646\u0633 \u0631\u064a\u062f\u0631",  # فاينانس ريدر (staff name)
    ],
)
def test_screen_blocks_arabic_renderings_of_latin_private_names(query: str) -> None:
    assert unsafe_query(query, SCREEN_NAMES), query


@pytest.mark.parametrize(
    "query",
    [
        "\u0645\u062a\u0637\u0644\u0628\u0627\u062a \u0627\u0644\u0633\u062c\u0644 \u0627\u0644\u062a\u062c\u0627\u0631\u064a \u0644\u0644\u0634\u0631\u0643\u0627\u062a \u0627\u0644\u0623\u062c\u0646\u0628\u064a\u0629",
        "\u0646\u0644\u062a\u0642\u064a \u0641\u064a \u0627\u0644\u0631\u064a\u0627\u0636",  # نلتقي: n-l-t-q, not k
        "\u0646\u0647\u0631 \u0627\u0644\u0646\u064a\u0644 \u0648\u0627\u0644\u062a\u0643\u0646\u0648\u0644\u0648\u062c\u064a\u0627",  # نهر النيل والتكنولوجيا
        "\u0627\u0644\u0646\u064a\u0644",  # النيل (the river) alone
        "\u062a\u0642\u0646\u064a\u0629 \u0627\u0644\u0645\u0639\u0644\u0648\u0645\u0627\u062a \u0641\u064a \u0627\u0644\u0631\u064a\u0627\u0636",
        "\u062d\u0644\u0648\u0644 \u062a\u0642\u0646\u064a\u0629 \u0644\u0644\u0634\u0631\u0643\u0627\u062a",
        "\u0634\u0631\u0643\u0627\u062a \u0627\u0644\u062a\u0642\u0646\u064a\u0629 \u0627\u0644\u0646\u0627\u0634\u0626\u0629",
        "\u062a\u0623\u0634\u064a\u0631\u0629 \u0627\u0644\u0639\u0645\u0644 \u0641\u064a \u0627\u0644\u0633\u0639\u0648\u062f\u064a\u0629",
        "\u0627\u0644\u062a\u062d\u0648\u0644 \u0625\u0644\u0649 \u0627\u0644\u0633\u062d\u0627\u0628\u0629 \u0644\u0644\u0634\u0631\u0643\u0627\u062a",
        "nelly tech blog",  # Latin-only text keeps the exact-match screen
    ],
)
def test_screen_allows_plain_arabic_questions(query: str) -> None:
    assert not unsafe_query(query, SCREEN_NAMES), query


# Codex review of PR #111: stacked proclitics (conjunction + preposition + article).
@pytest.mark.parametrize(
    "query",
    [
        "\u0648\u0628\u0646\u0627\u064a\u0644\u062a\u0643",  # وبنايلتك
        "\u0648\u0628\u0627\u0644\u0646\u0627\u064a\u0644\u062a\u0643",  # وبالنايلتك
        "\u0648\u0644\u0644\u0646\u0627\u064a\u0644\u062a\u0643",  # وللنايلتك
        "\u0641\u0628\u0646\u0627\u064a\u0644\u062a\u0643",  # فبنايلتك
        "\u0641\u0627\u0644\u0646\u0627\u064a\u0644\u062a\u0643",  # فالنايلتك
        "\u0643\u0627\u0644\u0646\u0627\u064a\u0644\u062a\u0643",  # كالنايلتك
        "\u0648\u0643\u0627\u0644\u0646\u0627\u064a\u0644\u062a\u0643",  # وكالنايلتك
        "\u0641\u0644\u0644\u0646\u0627\u064a\u0644\u062a\u0643",  # فللنايلتك
        "\u0644\u0644\u0646\u0627\u064a\u0644\u062a\u0643",  # للنايلتك
        "\u0628\u0627\u0644\u0646\u0627\u064a\u0644\u062a\u0643",  # بالنايلتك
        "\u0648\u0628\u0646\u0627\u064a\u0644 \u062a\u0643",  # وبنايل تك
        "\u0648\u0627\u0644\u0646\u0627\u064a\u0644 \u062a\u0643 \u0633\u0648\u0644\u064a\u0648\u0634\u0646\u0632",  # والنايل تك سوليوشنز
    ],
)
def test_screen_blocks_stacked_arabic_prefixes(query: str) -> None:
    assert unsafe_query(query, SCREEN_NAMES), query


@pytest.mark.parametrize(
    "query",
    [
        "\u0648\u0628\u0627\u0644\u062a\u0643\u0646\u0648\u0644\u0648\u062c\u064a\u0627",  # وبالتكنولوجيا
        "\u0648\u0644\u0644\u062a\u0642\u0646\u064a\u0629",  # وللتقنية
        "\u0628\u0627\u0644\u0646\u064a\u0644",  # بالنيل
        "\u0648\u0628\u0627\u0644\u0646\u064a\u0644\u064a\u0646",  # وبالنيلين
        "\u0641\u0627\u0644\u062a\u0643\u0627\u0644\u064a\u0641",  # فالتكاليف
        "\u0648\u0627\u0644\u0645\u0643\u062a\u0628 \u0641\u064a \u0627\u0644\u0631\u064a\u0627\u0636",  # والمكتب في الرياض
        "\u0648\u0644\u0644\u0634\u0631\u0643\u0627\u062a \u0627\u0644\u0623\u062c\u0646\u0628\u064a\u0629 \u0641\u064a \u0627\u0644\u0633\u0639\u0648\u062f\u064a\u0629",  # وللشركات الأجنبية في السعودية
        "\u0641\u0628\u0627\u0644\u062a\u0627\u0644\u064a \u0646\u062d\u062a\u0627\u062c \u062a\u0631\u062e\u064a\u0635\u0627",  # فبالتالي نحتاج ترخيصا
    ],
)
def test_stacked_prefixes_do_not_refuse_ordinary_words(query: str) -> None:
    assert not unsafe_query(query, SCREEN_NAMES), query


def test_short_latin_names_are_not_matched_in_arabic() -> None:
    # "ACM" has a three-letter skeleton: too short to refuse Arabic words like "أكم".
    assert not unsafe_query("\u0623\u0643\u0645 \u0627\u0644\u0631\u064a\u0627\u0636", ["ACM"])


def test_private_names_include_single_letters_and_underscore_delimited_words() -> None:
    assert unsafe_query("X office", ["X"])
    assert unsafe_query("ACM_riyadh office", ["ACM"])
    assert not unsafe_query("expansion", ["X"])


def test_normalize_folds_scripts_and_controls() -> None:
    assert normalize("\uff2e\uff49\uff4c\uff45 \u200b Tech") == "nile tech"
    assert normalize("\u0661\u0662\u06f3") == "123"
    assert normalize("\u0625\u0633\u0644\u0627\u0645\u064f") == normalize(
        "\u0627\u0633\u0644\u0627\u0645"
    )


# -- secrets and configuration -------------------------------------------------------------


def test_sealed_tokens_bind_provider_tenant_connection_and_generation(tmp_path: Path) -> None:
    key = tmp_path / "key"
    key.write_text("MDEyMzQ1Njc4OWFiY2RlZjAxMjM0NTY3ODlhYmNkZWY=")
    sealer = TokenSealer(settings(INTEGRATION_TOKEN_KEY_FILE=str(key)))
    t, c = uuid.uuid4(), uuid.uuid4()
    sealed = sealer.seal("secret-token", aad(Provider.JIRA, t, c, 1, "access_token"))
    assert sealer.open(sealed, aad(Provider.JIRA, t, c, 1, "access_token")) == "secret-token"
    from app.integrations.secrets import SecretMissing

    for other in (
        aad(Provider.JIRA, t, c, 2, "access_token"),
        aad(Provider.GOOGLE_DOCS, t, c, 1, "access_token"),
        aad(Provider.JIRA, uuid.uuid4(), c, 1, "access_token"),
    ):
        with pytest.raises(SecretMissing):
            sealer.open(sealed, other)
    assert b"secret-token" not in sealed


def test_secret_files_are_bounded(tmp_path: Path) -> None:
    from app.integrations.secrets import SecretMissing

    with pytest.raises(SecretMissing):
        read_secret_file(None)
    empty = tmp_path / "empty"
    empty.write_text("  \n")
    with pytest.raises(SecretMissing):
        read_secret_file(str(empty))


def test_production_refuses_fakes_and_plain_http_odoo() -> None:
    prod = {"EAIOS_ENV": "production", "JWT_SECRET": "p" * 48}
    with pytest.raises(ValidationError, match="INTEGRATIONS_FAKE"):
        settings(**prod, INTEGRATIONS_FAKE="true")
    with pytest.raises(ValidationError, match="HTTPS"):
        settings(**prod, ODOO_BASE_URL="http://10.0.0.8:8069")
    with pytest.raises(ValidationError, match="origin only"):
        settings(ODOO_BASE_URL="https://odoo.example.com/web?db=x")
    assert settings(ODOO_BASE_URL="").odoo_base_url is None


def test_defaults_are_off_and_bounded() -> None:
    s = settings()
    assert s.integrations_fake is False
    assert (s.integration_request_timeout_seconds, s.integration_budget_seconds) == (10.0, 45.0)
    assert s.integration_max_pages == 3
    assert re.fullmatch(r"https?://localhost:8000/connectors/jira/callback", s.jira_redirect_uri)


def test_readiness_report_never_prints_secret_values(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from app.integrations.readiness import print_report

    canary = "CANARY-SECRET-7f3a"
    files = {}
    for name in ("odoo", "slack", "tavily.key"):
        path = tmp_path / name
        path.write_text(canary)
        path.chmod(0o600)
        files[name] = str(path)
    jira = tmp_path / "jira.json"
    jira.write_text(f'{{"client_id": "{canary}", "client_secret": "{canary}"}}')
    jira.chmod(0o600)
    missing = print_report(
        settings(
            ODOO_BASE_URL="https://odoo.example.com",
            ODOO_DATABASE=canary,
            ODOO_COMPANY_ID="7",
            ODOO_API_KEY_FILE=files["odoo"],
            SLACK_BOT_TOKEN_FILE=files["slack"],
            SLACK_WORKSPACE_ID=canary,
            WEB_SEARCH_API_KEY_FILE=files["tavily.key"],
            JIRA_CLIENT_FILE=str(jira),
        )
    )
    out = capsys.readouterr().out
    assert canary not in out and "odoo.example.com" not in out
    assert "ok      ODOO_API_KEY_FILE: present" in out
    assert "ok      JIRA_CLIENT_FILE: present (client_id and client_secret)" in out
    assert missing > 0  # Google files, token key and HTTPS callback are not set here
    (tmp_path / "odoo").chmod(0o644)
    print_report(settings(ODOO_API_KEY_FILE=files["odoo"]))
    assert "readable by every user" in capsys.readouterr().out


def test_readiness_accepts_https_or_local_origins() -> None:
    from app.integrations.readiness import _secure_origin

    assert _secure_origin("https://odoo.example.com")[0]
    assert _secure_origin("http://172.30.84.10:8069")[0]
    assert _secure_origin("http://localhost:8000/connectors/jira/callback")[0]
    assert not _secure_origin("http://odoo.example.com")[0]
    assert not _secure_origin(None)[0]


def test_web_search_key_file_must_be_the_tavily_key() -> None:
    from pydantic import ValidationError

    from app.config import Settings

    base: dict[str, Any] = {
        "DATABASE_URL": "postgresql+psycopg://x@localhost/none",
        "REDIS_URL": "redis://localhost:6379/0",
        "QDRANT_URL": "http://localhost:6333",
        "S3_ENDPOINT_URL": "http://localhost:8333",
        "JWT_SECRET": "unit-test-only-not-a-real-secret-0000000",
    }
    tavily = "/run/secrets/eaios-integrations/tavily.key"
    assert Settings(**base, WEB_SEARCH_API_KEY_FILE=tavily).web_search_api_key_file == tavily
    for other in ("brave.key", "slack-bot.token", "odoo.key", "jira-client.json"):
        with pytest.raises(ValidationError):
            Settings(**base, WEB_SEARCH_API_KEY_FILE=f"/run/secrets/eaios-integrations/{other}")
    assert Settings(**base).web_search_api_key_file is None


def _docs_response(doc: dict[str, Any]) -> ReadResult:
    transport = httpx.MockTransport(lambda _: httpx.Response(200, json=doc))
    adapter = GoogleDocsAdapter(
        ProviderHttp(
            fakes.DOCS_ORIGIN, transport=transport, allow_local_http=False, max_bytes=2_000_000
        )
    )
    return adapter.read(
        ctx(Provider.GOOGLE_DOCS, {fakes.DOC_FORECAST}, "fake-google:u1"),
        DocsReadRequest(document=fakes.DOC_FORECAST),
        BUDGET,
    )


def test_docs_revision_without_id_covers_every_tab_before_clipping() -> None:
    doc = fakes.forecast_document(suggestions=False)
    del doc["revisionId"]
    before = _docs_response(doc)
    assert len({e.revision for e in before.evidence}) == 1
    doc["tabs"][0]["documentTab"]["body"]["content"][2]["table"]["tableRows"].pop()
    after = _docs_response(doc)
    assert before.evidence[-1].text == after.evidence[-1].text
    assert before.evidence[-1].revision != after.evidence[-1].revision
    assert after.evidence[-1].locator.detail["start_index"] == "14"
    assert int(after.evidence[-1].locator.detail["end_index"]) > 14


def test_docs_one_large_table_cannot_exceed_item_limit() -> None:
    doc = fakes.forecast_document(suggestions=False)
    table = doc["tabs"][0]["documentTab"]["body"]["content"][2]["table"]
    table["tableRows"] *= 100
    result = _docs_response(doc)
    assert result.outcome is Outcome.TRUNCATED
    assert result.completeness is Completeness.PARTIAL
    assert len(result.evidence) == MAX_ITEMS
    assert result.evidence[-1].locator.detail["table_row"] == str(MAX_ITEMS - 3)


def test_docs_clipped_text_and_unsupported_runs_are_visible() -> None:
    doc = fakes.forecast_document(suggestions=False)
    tab = doc["tabs"][0]
    tab["tabProperties"]["tabId"] = "t.costs&other=1"
    runs = tab["documentTab"]["body"]["content"][1]["paragraph"]["elements"]
    runs.append({"textRun": {"content": "x" * 1500}})
    runs.append({"inlineObjectElement": {"inlineObjectId": "chart"}})
    result = _docs_response(doc)
    assert result.outcome is Outcome.TRUNCATED
    assert result.evidence[1].completeness is Completeness.PARTIAL
    assert result.evidence[2].locator.detail["unsupported"] == "inline"
    assert (result.evidence[1].locator.url or "").endswith("?tab=t.costs%26other%3D1")


def test_odoo_server_page_cap_is_never_mistaken_for_a_complete_read() -> None:
    """A provider that returns fewer rows than asked (a server cap) while more exist:
    the count shows it, the read is truncated and no total can be built from it."""

    fake = fakes.FakeProviders(page_size=1)
    result = odoo_read(fake, "odoo.read_invoices", page=80, limit=80)
    assert result.outcome is Outcome.TRUNCATED
    assert result.completeness is Completeness.PARTIAL


def test_windows_with_arabic_function_words_are_not_compared() -> None:
    # A synthetic customer whose skeleton (b-l-d-f-l) equals that of the ordinary phrase
    # "wa-bil-idafa ila" ("in addition to"): the phrase stays allowed, the name does not.
    names = ["Bold Fil"]
    phrase = "وبالإضافة إلى ذلك"
    assert not unsafe_query(phrase, names)
    assert unsafe_query("بولد فيل", names)  # بولد فيل
