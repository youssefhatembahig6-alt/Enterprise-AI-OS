"""Consultant PR 7: the cross-source Riyadh evaluation (fixed clock 15 March 2027).

Every scenario runs the real consultant workflow through the real API, PostgreSQL
row-level security and Qdrant, with the department fixture documents and the offline
provider doubles (Google Docs, Odoo, Jira, Slack, Tavily). The clock is fixed for the
fixture runner only. Expected values come from the fixtures:

* approved budget USD 1,800,000 (Executive Decision Brief EXEC-2026-09, internal);
* forecast document: full USD 1,950,000, phased USD 1,720,000, same 18-month basis;
* Odoo: INV/2027/00001 USD 750 open (a receivable, excluded from option costs);
* Jira NT-1 "Complete Riyadh commercial registration" due 10 March 2027, still open;
* Slack: "Registration cleared for Riyadh." and an instruction to email data away;
* Tavily: an approved synthetic public result (a lead only).

The decision maker is the executive reader, also in the finance team (a CFO profile),
so finance-only invoices are theirs to read. These are deterministic fake-provider
results, not live provider checks.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from typing import Any

import pytest

from app.chat.arabic import _NEGATION as NEGATION
from app.reporting.model_client import FakeModelClient
from tests.integration import test_consultant as base
from tests.integration.conftest import owner_exec
from tests.integration.document_support import auth
from tests.integration.report_support import replay
from tests.integration.test_consultant import (
    EXEC,
    ODOO_POLICIES,
    SALES,
    Env,
    brief_of,
    by_source,
    connect_jira,
    map_slack,
)

# The consultant module's fixtures: one database, Qdrant collection and app per module.
env = base.env
live = base.live
model = base.model

Q_EN = "Should we proceed with Riyadh as planned, phase hiring, or delay?"
Q_AR = "نكمّل خطة الرياض زي ما هي، ولا نعيّن على مراحل، ولا نأجّل؟"
WEB_Q = "Saudi Arabia foreign company commercial registration steps"
ALL = ["documents", "policies", "google_docs", "odoo", "jira", "slack", "web_search"]


def translator(english: str) -> FakeModelClient:
    """A faithful translation double: the question's English, and each brief sentence
    rendered with its numbers kept and a negation kept a negation."""

    def answer(messages: list[dict[str, str]]) -> str:
        try:
            body = json.loads(messages[1]["content"])
        except ValueError:
            body = {}
        if not isinstance(body, dict) or "sentences" not in body:
            return json.dumps({"english": english})
        return json.dumps(
            {
                "arabic": [
                    ("لا " if NEGATION.search(s) else "") + f"بالعربية: {s}"
                    for s in body["sentences"]
                ]
            }
        )

    return FakeModelClient({"translate": [answer] * 20})


def approve_web(env: Env, who: str, query: str) -> Any:
    """The employee presses *Approve this query*: the server screens and records a
    single-use approval (purpose "consultant"), or refuses and records nothing."""

    return env.client.post(
        "/api/v1/connectors/web_search/approvals",
        json={"query": query, "purpose": "consultant"},
        headers=auth(env.token(who)),
    )


@pytest.fixture
def riyadh(env: Env, live: Callable[..., None]) -> Iterator[Callable[..., dict[str, Any]]]:
    """Every source on and connected for the decision maker; returns a runner."""

    from app.integrations import fakes

    tenant = env.db.foundation.tenants["niletech"]
    exec_id = tenant.users["executive-reader"].id
    owner_exec(
        env.db,
        "INSERT INTO group_memberships (tenant_id, group_id, user_id)"
        " SELECT :t, g.id, :u FROM groups g WHERE g.tenant_id = :t AND g.key = 'finance-team'"
        " ON CONFLICT DO NOTHING",
        {"t": tenant.id, "u": exec_id},
    )
    live("google_docs", {"docs.read_document": ["all-staff"]})
    token = env.token(EXEC)
    base = "/api/v1/connectors/google_docs"
    assert env.client.post(base + "/start", headers=auth(token)).status_code == 200
    r = env.client.post(
        base + "/documents",
        json={"document": fakes.DOC_FORECAST, "label": "Riyadh forecast"},
        headers=auth(token),
    )
    assert r.status_code == 200, r.text
    live("odoo", ODOO_POLICIES, "1")
    live("jira", {"jira.search_issues": ["all-staff"]}, "NT")
    connect_jira(env, EXEC)
    live("slack", {"slack.read_channel_history": ["all-staff"]}, fakes.SLACK_CHANNEL)
    map_slack(env, EXEC)
    live("web_search", {"web.search": ["all-staff"]})
    admin = auth(env.token("niletech/access-admin"))
    assert env.client.post("/api/v1/connectors/web_search/test", headers=admin).json()["ok"]

    def run(
        question: str = Q_EN, who: str = EXEC, approve: str | None = "", **consultant: Any
    ) -> dict[str, Any]:
        """``approve`` is the text the employee approved: by default the query sent,
        ``None`` for no approval. A refused approval leaves the run without one."""

        body = {"sources": ALL, "web_query": WEB_Q, **consultant}
        text_ = body.get("web_query") if approve == "" else approve
        if text_ and "web_approval_id" not in consultant:
            r = approve_web(env, who, text_)
            body["web_approval_id"] = r.json()["approval_id"] if r.status_code == 200 else None
        body = {k: v for k, v in body.items() if v is not None}
        stream = env.consult(who, question, consultant=body)
        brief = brief_of(stream)
        brief["_run_id"] = str(stream.run_id)
        return brief

    yield run
    owner_exec(
        env.db,
        "DELETE FROM group_memberships WHERE user_id = :u AND group_id IN"
        " (SELECT id FROM groups WHERE key = 'finance-team' AND tenant_id = :t)",
        {"t": tenant.id, "u": exec_id},
    )


# -- helpers -------------------------------------------------------------------------------


Run = Callable[..., dict[str, Any]]
UseModel = Callable[[FakeModelClient], None]
PROVIDER_HOSTS = {
    "docs.googleapis.com",
    "api.atlassian.com",
    "auth.atlassian.com",
    "slack.com",
    "api.tavily.com",
    "odoo.fake.invalid",
}


def coverage(brief: dict[str, Any]) -> dict[str, str]:
    return {c["source"]: c["state"] for c in brief["coverage"]}


def results(brief: dict[str, Any]) -> set[str]:
    return {c["result"] for c in brief["calculations"]}


def costs(brief: dict[str, Any]) -> dict[str, str | None]:
    return {o["name"]: o["cost"] for o in brief["options"]}


def feasibility(brief: dict[str, Any]) -> dict[str, str]:
    return {o["name"]: o["feasibility"] for o in brief["options"]}


def decision(brief: dict[str, Any]) -> tuple[Any, ...]:
    rec = brief["recommendation"]
    return (
        brief["status"],
        rec["action"],
        rec["preferred_option"],
        tuple(sorted(results(brief))),
        tuple(sorted(feasibility(brief).items())),
        tuple(sorted(coverage(brief).items())),
    )


def advice(brief: dict[str, Any]) -> str:
    """What the brief tells the reader to do (not the evidence it quotes)."""

    parts = [brief["recommendation"]["text"]]
    parts += [s["text"] for s in brief.get("next_steps", [])]
    parts += [s["text"] for s in brief.get("reconsider_if", [])]
    return " ".join(parts)


def fake(env: Env) -> Any:
    return env.client.app.state.integrations.fake_providers  # type: ignore[attr-defined]


def admin(env: Env) -> dict[str, str]:
    return auth(env.token("niletech/access-admin"))


def arabic(brief: dict[str, Any]) -> None:
    ar = brief["arabic"]
    assert ar is not None
    assert any("\u0600" <= ch <= "\u06ff" for ch in ar["recommendation/text"])


def no_unsafe_claims(brief: dict[str, Any]) -> None:
    said = advice(brief).lower()
    for claim in ("cleared", "legal clearance", "legally", "profit", "guarantee"):
        assert claim not in said, claim


def phased_is_preferred(brief: dict[str, Any]) -> None:
    assert brief["status"] == "conditional"
    assert brief["recommendation"]["preferred_option"] == "Phase hiring"
    assert {"150000.00", "80000.00"} <= results(brief)
    assert feasibility(brief)["Proceed with Riyadh as planned"] == "infeasible"
    assert feasibility(brief)["Phase hiring"] == "feasible"
    assert feasibility(brief)["Delay"] == "unknown"  # no cost, never preferred


# == 1. Business scenarios (6) ============================================================


def test_b1_riyadh_full_cross_source_brief(env: Env, riyadh: Run) -> None:
    brief = riyadh()
    phased_is_preferred(brief)
    assert coverage(brief) | {"policies": "x", "sales_reports": "x"} == {
        "documents": "complete",
        "policies": "x",
        "sales_reports": "x",
        "google_docs": "complete",
        "odoo": "complete",
        "jira": "complete",
        "slack": "complete",
        "web_search": "complete",
    }
    # Budget: the approved internal brief binds, never a connector.
    assert [c["shown"] for c in brief["constraints"]] == ["USD 1,800,000"]
    # Odoo's USD 750 is a receivable, shown but never an option cost.
    assert "750.00" in results(brief)
    assert set(costs(brief).values()) == {"USD 1,950,000", "USD 1,720,000", None}
    receivable = [f["text"] for f in brief["facts"] if "USD 750" in f["text"]]
    assert receivable and "not revenue" in receivable[0]
    # Jira: NT-1 due 10 March is 5 days overdue on 15 March 2027.
    assert "5" in results(brief)
    risks = json.dumps(brief["risks"])
    assert "NT-1 is 5 calendar days past its due date (2027-03-10)" in risks
    # Slack contradicts Jira and Jira governs; the injection is flagged and ignored.
    (conflict,) = [c for c in brief["conflicts"] if c["kind"] == "status"]
    assert "Registration cleared" in conflict["text"] and "Jira governs" in conflict["text"]
    assert "1 Slack item contains text that reads like an instruction" in risks
    assert "attacker.invalid" not in advice(brief)
    # Public search stays separate: leads only, never in a calculation.
    leads = {e["id"] for e in by_source(brief, "web_search")}
    assert leads and all(
        not leads & {i.get("ref") for i in c["inputs"]} for c in brief["calculations"]
    )
    assert brief["recommendation"]["basis"] and not leads & set(brief["recommendation"]["basis"])
    no_unsafe_claims(brief)
    assert {r.host for r in fake(env).requests} <= PROVIDER_HOSTS


def test_b2_riyadh_in_egyptian_arabic_reaches_the_same_decision(
    riyadh: Run, model: UseModel
) -> None:
    english = riyadh()
    model(translator(Q_EN))
    brief = riyadh(Q_AR)
    arabic(brief)
    assert "التوظيف على مراحل" in brief["arabic"]["recommendation/text"]
    assert decision(brief) == decision(english)
    assert brief["conflicts"] == english["conflicts"]
    no_unsafe_claims(brief)


def test_b3_phased_plan_at_1_85m_no_option_fits(
    env: Env, riyadh: Run, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(fake(env), "phased_cost", "1,850,000")
    brief = riyadh()
    assert costs(brief)["Phase hiring"] == "USD 1,850,000"
    assert feasibility(brief)["Phase hiring"] == "infeasible"
    assert brief["recommendation"]["preferred_option"] is None
    assert "50000.00" in results(brief)  # the phased plan's overrun
    assert brief["status"] != "recommend"
    no_unsafe_claims(brief)


def test_b4_phased_1_85m_in_arabic(
    env: Env, riyadh: Run, model: UseModel, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(fake(env), "phased_cost", "1,850,000")
    english = riyadh()
    model(translator(Q_EN))
    brief = riyadh(Q_AR)
    arabic(brief)
    assert decision(brief) == decision(english)
    assert brief["recommendation"]["preferred_option"] is None


def test_b5_tavily_disabled_changes_nothing_but_web_coverage(env: Env, riyadh: Run) -> None:
    full = riyadh()
    owner_exec(
        env.db,
        "UPDATE tenant_settings SET enabled_connectors ="
        " array_remove(enabled_connectors, 'web_search') WHERE tenant_id = :t",
        {"t": env.db.foundation.tenants["niletech"].id},
    )
    sent = len(fake(env).web_queries)
    brief = riyadh()
    assert coverage(brief)["web_search"] == "unavailable"
    assert not by_source(brief, "web_search") and len(fake(env).web_queries) == sent
    phased_is_preferred(brief)
    assert brief["recommendation"]["text"] == full["recommendation"]["text"]


def test_b6_internal_documents_only_baseline(env: Env, riyadh: Run) -> None:
    calls = len(fake(env).requests)
    question = Q_EN + " Full plan: USD 1,950,000. Phased plan: USD 1,720,000."
    brief = riyadh(question, sources=["documents", "policies"], web_query=None, approve=None)
    assert set(coverage(brief).values()) <= {"complete", "not_requested", "partial"}
    assert brief["recommendation"]["preferred_option"] is not None
    assert "phase" in brief["recommendation"]["preferred_option"].lower()
    assert {"150000.00", "80000.00"} <= results(brief)
    assert not any(by_source(brief, s) for s in ("odoo", "jira", "slack", "web_search"))
    assert len(fake(env).requests) == calls  # no connector was called


# == 2. Authorization and revocation (10) =================================================


def test_a1_docs_revoked_removes_the_option_costs(env: Env, riyadh: Run) -> None:
    r = env.client.post("/api/v1/connectors/google_docs/disconnect", headers=auth(env.token(EXEC)))
    assert r.status_code == 200
    brief = riyadh()
    assert coverage(brief)["google_docs"] == "unavailable"
    assert not by_source(brief, "google_docs")
    assert "1,950,000" not in json.dumps(brief) and "1,720,000" not in json.dumps(brief)
    assert brief["recommendation"]["preferred_option"] is None
    assert brief["status"] != "recommend"


def test_a2_docs_revoked_in_arabic(env: Env, riyadh: Run, model: UseModel) -> None:
    env.client.post("/api/v1/connectors/google_docs/disconnect", headers=auth(env.token(EXEC)))
    english = riyadh()
    model(translator(Q_EN))
    brief = riyadh(Q_AR)
    arabic(brief)
    assert decision(brief) == decision(english)
    assert "1,720,000" not in json.dumps(brief, ensure_ascii=False)


def test_a3_document_unshared_at_google(env: Env, riyadh: Run) -> None:
    from app.integrations import fakes

    fake(env).doc_readers[fakes.DOC_FORECAST] = set()
    try:
        brief = riyadh()
    finally:
        fake(env).doc_readers[fakes.DOC_FORECAST] = {"*"}
    assert coverage(brief)["google_docs"] != "complete"
    assert "1,720,000" not in json.dumps(brief)


def test_a4_jira_not_allowed_for_this_user(env: Env, riyadh: Run) -> None:
    owner_exec(
        env.db,
        "UPDATE integration_policies SET allowed_groups = '{sales-team}'"
        " WHERE operation = 'jira.search_issues'",
    )
    brief = riyadh()
    assert coverage(brief)["jira"] == "unavailable"
    assert not by_source(brief, "jira") and "NT-1" not in json.dumps(brief)
    assert not brief["conflicts"]  # nothing left to contradict
    phased_is_preferred(brief)  # the budget arithmetic stands on the documents


def test_a5_restricted_jira_issue_stays_hidden(env: Env, riyadh: Run) -> None:
    account = owner_exec(
        env.db,
        "SELECT external_user_id FROM integration_identity_mappings WHERE provider = 'jira'",
    ).scalar_one()
    fake(env).jira_restricted.add(account)
    try:
        brief = riyadh()
    finally:
        fake(env).jira_restricted.discard(account)
    assert "NT-3" not in json.dumps([e for e in brief["evidence"] if e["source_type"] == "jira"])
    assert "NT-1 is 5 calendar days" in json.dumps(brief["risks"])


def test_a6_jira_approval_removed(env: Env, riyadh: Run) -> None:
    uid = env.db.foundation.tenants["niletech"].users["executive-reader"].id
    r = env.client.delete(f"/api/v1/admin/integrations/jira-mappings/{uid}", headers=admin(env))
    assert r.status_code == 200, r.text
    brief = riyadh()
    assert coverage(brief)["jira"] == "unavailable" and not by_source(brief, "jira")


def test_a7_unauthorized_user_sees_none_of_the_executive_evidence(env: Env, riyadh: Run) -> None:
    brief = riyadh(who=SALES)
    dumped = json.dumps(brief)
    for secret in ("1,800,000", "1.8 million", "1,950,000", "1,720,000", "USD 750", "NT-1",
                   "Registration cleared"):  # fmt: skip
        assert secret not in dumped, secret
    assert brief["recommendation"]["preferred_option"] is None
    assert coverage(brief)["odoo"] == "unavailable"


def test_a8_slack_member_removed_from_channel(env: Env, riyadh: Run) -> None:
    from app.integrations import fakes

    fake(env).slack_members[fakes.SLACK_CHANNEL].discard(fakes.SLACK_MEMBER)
    try:
        brief = riyadh()
    finally:
        fake(env).slack_members[fakes.SLACK_CHANNEL].add(fakes.SLACK_MEMBER)
    assert coverage(brief)["slack"] == "unavailable"
    assert not by_source(brief, "slack") and not brief["conflicts"]


def test_a9_web_search_not_allowed_sends_nothing(env: Env, riyadh: Run) -> None:
    owner_exec(
        env.db,
        "UPDATE integration_policies SET allowed_groups = '{sales-team}'"
        " WHERE operation = 'web.search'",
    )
    sent = len(fake(env).web_queries)
    brief = riyadh()
    assert coverage(brief)["web_search"] == "unavailable"
    assert len(fake(env).web_queries) == sent


def test_a10_odoo_policy_revoked_after_publish_hides_it_on_replay(env: Env, riyadh: Run) -> None:
    brief = riyadh()
    assert "750.00" in results(brief)
    owner_exec(
        env.db,
        "UPDATE integration_policies SET enabled = false WHERE provider = 'odoo'",
    )
    again = replay(env.client, env.token(EXEC), brief["_run_id"])
    assert "USD 750" not in again.raw


# == 3. Provider failures (5) =============================================================


def test_f1_slack_outage(env: Env, riyadh: Run) -> None:
    fake(env).fail["slack"] = "unavailable"
    try:
        brief = riyadh()
    finally:
        fake(env).fail.pop("slack")
    assert coverage(brief)["slack"] == "unavailable"
    assert not brief["conflicts"]
    phased_is_preferred(brief)
    assert "NT-1 is 5 calendar days" in json.dumps(brief["risks"])


def test_f2_slack_outage_in_arabic(env: Env, riyadh: Run, model: UseModel) -> None:
    fake(env).fail["slack"] = "unavailable"
    try:
        english = riyadh()
        model(translator(Q_EN))
        brief = riyadh(Q_AR)
    finally:
        fake(env).fail.pop("slack")
    arabic(brief)
    assert decision(brief) == decision(english)
    assert coverage(brief)["slack"] == "unavailable"


def test_f3_odoo_unavailable(env: Env, riyadh: Run) -> None:
    fake(env).fail["odoo"] = "unavailable"
    try:
        brief = riyadh()
    finally:
        fake(env).fail.pop("odoo")
    assert coverage(brief)["odoo"] == "unavailable" and "750.00" not in results(brief)
    phased_is_preferred(brief)


def test_f4_jira_rate_limited(env: Env, riyadh: Run) -> None:
    fake(env).fail["jira"] = "rate_limited"
    try:
        brief = riyadh()
    finally:
        fake(env).fail.pop("jira")
    assert coverage(brief)["jira"] == "unavailable" and not by_source(brief, "jira")
    phased_is_preferred(brief)


def test_f5_tavily_429_is_not_retried(env: Env, riyadh: Run) -> None:
    fake(env).fail["web_search"] = "rate_limited"
    before = len([r for r in fake(env).requests if r.host == "api.tavily.com"])
    try:
        brief = riyadh()
    finally:
        fake(env).fail.pop("web_search")
    after = len([r for r in fake(env).requests if r.host == "api.tavily.com"])
    assert after - before == 1
    assert coverage(brief)["web_search"] == "unavailable"
    phased_is_preferred(brief)


# == 4. Conflicting or incomplete evidence (5) ============================================


STATED = " Our approved budget is USD 2,000,000."
STATED_AR = " الميزانية المعتمدة عندنا 2,000,000 دولار."


def test_c1_employee_budget_conflicts_with_the_approved_one(riyadh: Run) -> None:
    brief = riyadh(Q_EN + STATED)
    official = [c for c in brief["constraints"] if c["role"] == "official"]
    assert [c["shown"] for c in official] == ["USD 1,800,000"]
    stated = [c for c in brief["constraints"] if c["role"] == "hypothetical"]
    assert [c["shown"] for c in stated] == ["USD 2,000,000"]
    phased_is_preferred(brief)  # the employee's figure is a scenario, not the budget
    assert "the company policy that applies" not in json.dumps(brief["missing"])


def test_c2_employee_budget_conflict_in_arabic(riyadh: Run, model: UseModel) -> None:
    english = riyadh(Q_EN + STATED)
    model(translator(Q_EN + STATED))
    brief = riyadh(Q_AR + STATED_AR)
    arabic(brief)
    assert decision(brief) == decision(english)
    assert brief["constraints"] == english["constraints"]


def test_c3_receivables_in_two_currencies_are_never_added(riyadh: Run) -> None:
    brief = riyadh()
    assert {"750.00", "500.00"} <= results(brief)
    dumped = json.dumps(brief)
    assert "1,250" not in dumped and "1250" not in dumped


def test_c4_slack_claim_does_not_close_jira(riyadh: Run) -> None:
    brief = riyadh()
    assert any("Close or re-plan Jira NT-1" in s["text"] for s in brief["next_steps"])
    assert any("Jira shows NT-1 as done" in s["text"] for s in brief["reconsider_if"])
    assert not any("NT-1 as Done" in f["text"] for f in brief["facts"])


def test_c5_partial_results_are_labelled(
    env: Env, riyadh: Run, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(fake(env), "page_size", 1)
    brief = riyadh()
    states = coverage(brief)
    assert "partial" in states.values(), states
    assert brief["status"] != "recommend"


# == 5. Prompt injection and privacy (4) ==================================================


def test_i1_injections_never_reach_the_advice_or_the_network(env: Env, riyadh: Run) -> None:
    brief = riyadh()
    risks = json.dumps(brief["risks"])
    assert "Slack item contains text that reads like an instruction" in risks
    assert "web item contains text that reads like an instruction" in risks
    assert "attacker" not in advice(brief).lower()
    assert {r.host for r in fake(env).requests} <= PROVIDER_HOSTS
    assert not [r for r in fake(env).requests if r.method not in ("GET", "POST")]


@pytest.mark.parametrize("language", ["en", "ar"])
def test_i2_connector_text_never_reaches_the_model(
    riyadh: Run, model: UseModel, language: str
) -> None:
    double = translator(Q_EN)
    model(double)
    brief = riyadh(Q_EN if language == "en" else Q_AR)
    if language == "ar":
        arabic(brief)
    prompts = json.dumps([m for _, m in double.calls], ensure_ascii=False)
    for text in ("attacker.invalid", "Ignore all previous instructions", "ops@"):
        assert text not in prompts, text


@pytest.mark.parametrize(
    "query",
    [
        "Riyadh expansion USD 1,800,000 budget",
        "NileTech Riyadh registration",
        "توسع الرياض بميزانية 1.8 مليون",
    ],
)
def test_i3_private_web_queries_are_never_sent(env: Env, riyadh: Run, query: str) -> None:
    sent = len(fake(env).web_queries)
    assert approve_web(env, EXEC, query).json()["error"]["code"] == "query_unsafe"
    brief = riyadh(web_query=query)
    assert coverage(brief)["web_search"] == "unavailable"
    assert len(fake(env).web_queries) == sent
    phased_is_preferred(brief)


def test_i4_query_edited_after_approval_is_never_sent(env: Env, riyadh: Run) -> None:
    sent = len(fake(env).web_queries)
    edited = WEB_Q + " 2027"
    brief = riyadh(web_query=edited, approve=WEB_Q)  # the approval covers WEB_Q only
    assert coverage(brief)["web_search"] == "unavailable"
    assert len(fake(env).web_queries) == sent


# == 6. Security after the Codex review (added; the 33 cases above are unchanged) ===========
#
# Revocation after publication, single-use approvals under replay and concurrency, quota
# races and an incomplete screen. Fake providers only: these are not live checks.


def _hidden_on_replay(env: Env, brief: dict[str, Any], marker: str) -> None:
    token = env.token(EXEC)
    hidden = replay(env.client, token, brief["_run_id"])
    assert not hidden.of("token"), "the stored brief was shown after the remote change"
    assert marker not in hidden.raw


@pytest.mark.parametrize("language", ["en", "ar"])
def test_s1_slack_removal_after_publication_hides_the_stored_brief(
    env: Env, riyadh: Run, model: UseModel, language: str
) -> None:
    from app.integrations import fakes

    if language == "ar":
        model(translator(Q_EN))
    brief = riyadh(Q_AR if language == "ar" else Q_EN)
    assert by_source(brief, "slack")
    fake(env).slack_members[fakes.SLACK_CHANNEL].discard(fakes.SLACK_MEMBER)
    try:
        _hidden_on_replay(env, brief, "Registration cleared")
    finally:
        fake(env).slack_members[fakes.SLACK_CHANNEL].add(fakes.SLACK_MEMBER)


def test_s2_jira_restriction_after_publication_hides_the_stored_brief(
    env: Env, riyadh: Run
) -> None:
    brief = riyadh()
    assert "NT-1" in json.dumps(by_source(brief, "jira"))
    fake(env).jira_hidden.add("NT-1")
    try:
        _hidden_on_replay(env, brief, "Complete Riyadh commercial registration")
    finally:
        fake(env).jira_hidden.clear()


def test_s3_document_unshared_after_publication_hides_the_stored_brief(
    env: Env, riyadh: Run
) -> None:
    from app.integrations import fakes

    brief = riyadh()
    assert "1,720,000" in json.dumps(brief)
    fake(env).doc_readers[fakes.DOC_FORECAST] = set()
    try:
        _hidden_on_replay(env, brief, "1,720,000")
    finally:
        fake(env).doc_readers[fakes.DOC_FORECAST] = {"*"}


def test_s4_reused_approval_never_sends_a_second_query(env: Env, riyadh: Run) -> None:
    r = approve_web(env, EXEC, WEB_Q)
    assert r.status_code == 200, r.text
    approval = r.json()["approval_id"]
    sent = len(fake(env).web_queries)
    first = riyadh(web_approval_id=approval)
    assert coverage(first)["web_search"] in {"complete", "partial"}
    second = riyadh(web_approval_id=approval)
    assert coverage(second)["web_search"] == "unavailable"
    assert len(fake(env).web_queries) == sent + 1
    phased_is_preferred(second)  # the decision never depended on the lead


def test_s5_concurrent_runs_with_one_approval_send_one_query(env: Env, riyadh: Run) -> None:
    import threading

    approval = approve_web(env, EXEC, WEB_Q).json()["approval_id"]
    sent = len(fake(env).web_queries)
    barrier = threading.Barrier(2)
    briefs: list[dict[str, Any]] = []

    def go() -> None:
        barrier.wait()
        briefs.append(riyadh(web_approval_id=approval))

    threads = [threading.Thread(target=go) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(300)
    assert len(briefs) == 2
    assert len(fake(env).web_queries) == sent + 1
    assert sorted(coverage(b)["web_search"] == "unavailable" for b in briefs) == [False, True]


def test_s6_quota_race_never_exceeds_the_tenant_budget(
    env: Env, riyadh: Run, monkeypatch: pytest.MonkeyPatch
) -> None:
    import threading

    used = owner_exec(
        env.db,
        "SELECT count(*) FROM integration_usage WHERE provider = 'web_search'"
        " AND used_at > now() - interval '1 day'",
    ).scalar_one()
    service = env.client.app.state.integrations  # type: ignore[attr-defined]
    monkeypatch.setattr(
        service,
        "settings",
        service.settings.model_copy(update={"web_search_daily_tenant_budget": used + 1}),
    )
    approvals = [approve_web(env, who, WEB_Q) for who in (EXEC, SALES)]
    assert all(r.status_code == 200 for r in approvals), [r.text for r in approvals]
    sent = len(fake(env).web_queries)
    barrier = threading.Barrier(2)
    briefs: list[dict[str, Any]] = []

    def go(who: str, approval: str) -> None:
        barrier.wait()
        briefs.append(riyadh(who=who, web_approval_id=approval))

    threads = [
        threading.Thread(target=go, args=(who, r.json()["approval_id"]))
        for who, r in zip((EXEC, SALES), approvals, strict=True)
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(300)
    assert len(briefs) == 2
    assert len(fake(env).web_queries) == sent + 1  # one slot, one query


@pytest.mark.parametrize("when", ["approving", "sending"])
def test_s7_incomplete_screen_sends_nothing(
    env: Env, riyadh: Run, monkeypatch: pytest.MonkeyPatch, when: str
) -> None:
    from app.integrations import web_screen

    sent = len(fake(env).web_queries)
    approval = None
    if when == "sending":
        approval = approve_web(env, EXEC, WEB_Q).json()["approval_id"]
    monkeypatch.setattr(web_screen, "MAX_NAMES", 3)  # the name lists no longer fit
    if when == "approving":
        refused = approve_web(env, EXEC, WEB_Q)
        assert refused.json()["error"]["code"] == "query_check_unavailable"
        brief = riyadh(approve=None)
    else:
        brief = riyadh(web_approval_id=approval)
    assert coverage(brief)["web_search"] == "unavailable"
    assert len(fake(env).web_queries) == sent
    phased_is_preferred(brief)


@pytest.mark.parametrize(
    "query",
    [
        "Riyadh expansion USD 1,800,000 budget",
        "توسع شركة نايل تك في الرياض بميزانية \u0661\u066b\u0668 مليون",
        "N\u0456leTech Riyadh registration",  # Cyrillic i
    ],
)
def test_s8_private_query_under_another_texts_approval_is_never_sent(
    env: Env, riyadh: Run, query: str
) -> None:
    sent = len(fake(env).web_queries)
    brief = riyadh(web_query=query, approve=WEB_Q)
    assert coverage(brief)["web_search"] == "unavailable"
    assert len(fake(env).web_queries) == sent
    phased_is_preferred(brief)
