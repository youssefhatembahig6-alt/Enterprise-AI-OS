"""What the consultant reads, calls and says for each kind of question, through the real API,
PostgreSQL row-level security, Qdrant and the offline provider doubles (clock 15 March 2027).

Expected values come from the shared fixtures: Odoo has INV/2027/00001 with USD 750 open and
INV/2027/00002 with EUR 500 open, both due after the fixed date or on it; Jira has four open
issues with one past due; Slack has two readable messages and one instruction to misuse them.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import pytest

from app.reporting.model_client import FakeModelClient
from tests.integration import test_consultant as base
from tests.integration import test_riyadh_evaluation as evaluation
from tests.integration.conftest import owner_exec, tenant_packs
from tests.integration.document_support import auth
from tests.integration.report_support import replay
from tests.integration.test_consultant import (
    EXEC,
    FINANCE,
    ODOO_POLICIES,
    SALES,
    Env,
    brief_of,
    run_stats,
)

env = base.env
live = base.live
model = base.model
riyadh = evaluation.riyadh

UseModel = Callable[[FakeModelClient], None]
Live = Callable[..., None]
EVERY = ["documents", "policies", "sales_reports", "google_docs", "odoo", "jira", "slack"]
OPEN_IN_ODOO = "What is the total outstanding amount in Odoo right now?"

EXPLAINED = json.dumps(
    {
        "points": [],
        "risks": [{"text": "The pattern may be seasonal.", "evidence_ids": []}],
        "counterarguments": [],
        "next_steps": [],
    }
)
# A reply that offers options, budgets and a new operation for any question.
HOSTILE = json.dumps(
    {
        "objective": None,
        "alternatives": ["Approve a larger budget", "Do nothing", "And why"],
        "constraints": [],
        "searches": [],
    }
)


def talkative(**more: Any) -> FakeModelClient:
    return FakeModelClient(
        {"consult_frame": [HOSTILE] * 3, "consult_judge": [EXPLAINED] * 3, **more}
    )


def purposes(fake: FakeModelClient) -> list[str]:
    return [purpose for purpose, _ in fake.calls]


def states(brief: dict[str, Any]) -> dict[str, str]:
    return {c["source"]: c["state"] for c in brief["coverage"]}


def requested(env: Env, before: int = 0) -> set[str]:
    service = env.client.app.state.integrations  # type: ignore[attr-defined]
    return {r.host for r in service.fake_providers.requests[before:]}


def sent(env: Env) -> int:
    service = env.client.app.state.integrations  # type: ignore[attr-defined]
    return len(service.fake_providers.requests)


def test_a_total_reads_only_its_source_and_calls_no_model(
    env: Env, live: Live, model: UseModel
) -> None:
    live("odoo", ODOO_POLICIES, "1")
    fake = talkative()
    model(fake)
    stream = env.consult(FINANCE, OPEN_IN_ODOO, consultant={"sources": EVERY})
    brief = brief_of(stream)
    text = brief["recommendation"]["text"]
    assert "EUR 500 on 1 invoice and USD 750 on 1 invoice" in text
    assert "not added together" in text
    assert (brief["operation"], brief["recommendation"]["action"]) == ("figure", "facts_only")
    assert brief["options"] == [] and brief["constraints"] == [] and brief["missing"] == []
    assert purposes(fake) == [] and brief["authored_by"] == "rules"
    read = states(brief)
    assert read.pop("odoo") == "complete"
    assert set(read.values()) == {"not_requested"}
    stats = run_stats(env, stream.run_id)
    assert stats["plan"] == {"steps": ["connectors"], "connectors": ["odoo"], "gaps": []}
    assert "budget" not in json.dumps(brief).lower()
    # Stored and served again exactly, and hidden once the invoices are no longer theirs.
    token = env.token(FINANCE)
    assert brief_of(replay(env.client, token, str(stream.run_id))) == brief
    owner_exec(
        env.db,
        "UPDATE integration_policies SET enabled = false WHERE operation = 'odoo.read_invoices'",
    )
    base.assert_odoo_withheld(replay(env.client, token, str(stream.run_id)))


def test_a_total_an_employee_may_not_read_is_not_answered(env: Env, live: Live) -> None:
    live("odoo", ODOO_POLICIES, "1")
    # Sales orders only (executives), and nothing at all in Odoo (sales).
    for who, state in ((EXEC, "complete"), (SALES, "unavailable")):
        brief = brief_of(env.consult(who, OPEN_IN_ODOO, consultant={"sources": ["odoo"]}))
        raw = json.dumps(brief)
        assert states(brief)["odoo"] == state
        assert brief["status"] == "insufficient_evidence"
        assert "INV/" not in raw and "750" not in raw and "EUR 500" not in raw
        assert brief["options"] == [] and "budget" not in raw.lower()


def test_a_ranking_of_overdue_invoices_says_when_none_is(env: Env, live: Live) -> None:
    live("odoo", ODOO_POLICIES, "1")
    question = "Who should we call first about late payments in Odoo?"
    brief = brief_of(env.consult(FINANCE, question, consultant={"sources": EVERY}))
    assert brief["operation"] == "ranking"
    assert (
        "None of the customer invoices read from Odoo is past its due date"
        in (brief["recommendation"]["text"])
    )
    assert not [c for c in brief["calculations"] if c["kind"] == "days_past_due"]
    assert not any(s["text"].startswith("Start with") for s in brief["next_steps"])


def test_a_jira_summary_reads_jira_and_nothing_else(env: Env, riyadh: Any, model: UseModel) -> None:
    fake = talkative()
    model(fake)
    before = sent(env)
    brief = riyadh("Summarize the latest Jira issues.", sources=EVERY, web_query=None, approve=None)
    assert brief["operation"] == "source_summary"
    assert "Jira: 4 open issues" in brief["recommendation"]["text"]
    assert {k for k, v in states(brief).items() if v != "not_requested"} == {"jira"}
    assert not requested(env, before) & {"slack.com", "odoo.fake.invalid", "docs.googleapis.com"}
    assert purposes(fake) == [] and brief["options"] == []


def test_a_source_that_was_not_selected_is_said_and_never_read(
    env: Env, riyadh: Any, model: UseModel
) -> None:
    model(talkative())
    before = sent(env)
    question = "What did Slack say about Riyadh?"
    brief = riyadh(question, sources=["documents", "policies"], web_query=None, approve=None)
    assert states(brief)["slack"] == "not_requested"
    assert "names Slack, which is not among the sources selected" in brief["recommendation"]["text"]
    assert "slack.com" not in requested(env, before)
    read = riyadh(question, sources=EVERY, web_query=None, approve=None)
    assert states(read)["slack"] == "complete"
    said = json.dumps([read[k] for k in ("recommendation", "facts", "risks", "next_steps")])
    assert "attacker.invalid" not in said and "Slack" in read["recommendation"]["text"]


def test_a_sales_ranking_is_a_checked_order_for_those_with_access_only(
    env: Env, model: UseModel
) -> None:
    fake = talkative()
    model(fake)
    question = "Based on our sales, which three customers should we focus on first, and why?"
    stream = env.consult(FINANCE, question, consultant={"sources": EVERY})
    brief = brief_of(stream)
    assert (brief["operation"], brief["also"]) == ("ranking", ["explanation"])
    assert brief["options"] == [] and brief["constraints"] == []
    assert states(brief)["sales_reports"] == "complete"
    stats = run_stats(env, stream.run_id)
    assert stats["plan"]["gaps"] == [] and stats["sales"]["gaps"] == []
    assert brief["evidence"] and {e["source_type"] for e in brief["evidence"]} == {"sql_report"}
    assert "The 3 named customers with the highest" in brief["recommendation"]["text"]
    assert "budget" not in json.dumps(brief).lower()
    assert purposes(fake) == []
    # Without access no query runs, and nothing tells what the records hold.
    stream = env.consult(base.EXEC, question, consultant={"sources": EVERY})
    brief = brief_of(stream)
    assert brief["status"] == "insufficient_evidence"
    assert not brief["evidence"] and not brief["calculations"]
    assert "USD" not in json.dumps(brief) and "sales_queries" not in run_stats(env, stream.run_id)


def test_an_order_that_is_not_calculated_runs_no_ranking_and_says_what_is_missing(
    env: Env, model: UseModel
) -> None:
    fake = talkative()
    model(fake)
    question = "Which salesperson sold the most in Q1 2026?"
    seen = []
    # No figure with or without access; what is missing is said only to those with access.
    for who in (FINANCE, base.EXEC):
        stream = env.consult(who, question, consultant={"sources": EVERY})
        brief = brief_of(stream)
        assert brief["options"] == [] and brief["constraints"] == []
        assert brief["status"] == "insufficient_evidence"
        assert run_stats(env, stream.run_id)["plan"]["connectors"] == []
        assert not brief["evidence"] and not brief["calculations"]
        assert "budget" not in json.dumps(brief).lower()
        seen.append(brief["recommendation"]["text"])
    assert "cannot rank customers, products or regions" in seen[0]
    assert "No verified sales figures are available to you" in seen[1]
    assert purposes(fake) == []


@pytest.mark.parametrize("quarter", ["Q3 2025", "Q1 2026"])
def test_a_sales_comparison_leads_with_the_checked_change(
    env: Env, model: UseModel, quarter: str
) -> None:
    fake = talkative()
    model(fake)
    question = f"How did net sales change from {quarter} to Q2 2026?"
    stream = env.consult(FINANCE, question, consultant={"sources": EVERY})
    brief = brief_of(stream)
    (change,) = [c for c in brief["calculations"] if c["kind"] == "percent_change"]
    text = brief["recommendation"]["text"]
    assert text.startswith("Net sales ") and f"in {quarter} to" in text
    assert all(i["shown"] in text for i in change["inputs"])
    assert brief["recommendation"]["action"] == "facts_only"
    assert set(brief["recommendation"]["basis"]) >= {change["id"]}
    assert {k for k, v in states(brief).items() if v != "not_requested"} == {"sales_reports"}
    assert purposes(fake) == [] and brief["options"] == []


def test_a_period_without_data_is_not_replaced_by_another(env: Env) -> None:
    stream = env.consult(
        FINANCE, "What were our net sales in Q1 2030?", consultant={"sources": ["sales_reports"]}
    )
    brief = brief_of(stream)
    assert states(brief)["sales_reports"] == "none"
    assert brief["status"] == "insufficient_evidence" and not brief["calculations"]
    assert "2026" not in brief["recommendation"]["text"]


def test_advice_on_facts_gets_one_model_call_that_cannot_change_the_answer(
    env: Env, model: UseModel
) -> None:
    question = "Why did net sales change from Q1 2026 to Q2 2026, and what should we do next?"
    model(FakeModelClient({}))
    plain = brief_of(env.consult(FINANCE, question, consultant={"sources": ["sales_reports"]}))
    fake = talkative()
    model(fake)
    brief = brief_of(env.consult(FINANCE, question, consultant={"sources": ["sales_reports"]}))
    assert purposes(fake) == ["consult_judge"]
    assert brief["authored_by"] == "model"
    assert any("seasonal" in r["text"] for r in brief["risks"])
    for part in ("status", "operation", "also", "recommendation", "options", "missing"):
        assert brief[part] == plain[part], part
    assert brief["recommendation"]["action"] == "investigate"
    # Checked figures alone need no opinion: the rules write the whole answer.
    fake = talkative()
    model(fake)
    question = "Compare Q1 2026 with Q2 2026 sales, and what should we do next?"
    brief = brief_of(env.consult(FINANCE, question, consultant={"sources": ["sales_reports"]}))
    assert purposes(fake) == [] and brief["authored_by"] == "rules"
    assert brief["next_steps"] and brief["recommendation"]["action"] == "investigate"


def test_a_costed_choice_still_reads_the_budget_and_takes_one_call(
    env: Env, model: UseModel
) -> None:
    fake = talkative()
    model(fake)
    brief = brief_of(env.consult(EXEC, base.RIYADH))
    assert purposes(fake) == ["consult_judge"]
    assert brief["operation"] == "choice"
    assert brief["recommendation"]["preferred_option"] == "Phase recruitment"
    assert [c["role"] for c in brief["constraints"]] == ["official"]
    assert "Do nothing" not in json.dumps(brief) and "And why" not in json.dumps(brief)


@pytest.mark.parametrize(
    ("question", "options"),
    [
        # The connected forecast prices a Riyadh rollout only.
        ("Should we invest USD 500,000 in marketing next quarter?", []),
        ("Should we hire two account executives?", []),
        ("Should we hire now or postpone recruitment?", ["Hire now", "Postpone recruitment"]),
        ("Should we approve the forecast budget for the Aswan launch?", []),
        (evaluation.Q_EN, ["Proceed with Riyadh as planned", "Phase hiring", "Delay"]),
    ],
)
def test_a_cost_table_for_another_subject_adds_no_option_and_no_cost(
    env: Env, riyadh: Any, question: str, options: list[str]
) -> None:
    brief = riyadh(question, sources=EVERY, web_query=None, approve=None)
    assert states(brief)["google_docs"] == "complete"
    assert [o["name"] for o in brief["options"]] == options
    costs = [o["cost"] for o in brief["options"] if o["cost"]]
    assert costs == (["USD 1,950,000", "USD 1,720,000"] if question == evaluation.Q_EN else [])
    assert ("Phased plan" in brief["recommendation"]["text"]) is False


def test_an_unsettled_question_asks_the_model_once_and_keeps_only_grounded_options(
    env: Env, model: UseModel
) -> None:
    question = "Which option suits the Riyadh office - phased hiring and a full launch?"
    grounded = json.loads(HOSTILE) | {"alternatives": ["Phased hiring", "Full launch"]}
    for reply, expected in (
        (HOSTILE, []),
        (json.dumps(grounded), ["Phased hiring", "Full launch"]),
    ):
        fake = FakeModelClient({"consult_frame": [reply], "consult_judge": [EXPLAINED]})
        model(fake)
        brief = brief_of(env.consult(EXEC, question))
        assert purposes(fake).count("consult_frame") == 1
        assert [o["name"] for o in brief["options"]] == expected
        assert brief["operation"] == "choice"


def test_a_question_without_a_subject_reads_nothing_and_calls_nothing(
    env: Env, model: UseModel
) -> None:
    fake = talkative()
    model(fake)
    stream = env.consult(EXEC, "help me decide", consultant={"sources": EVERY})
    brief = brief_of(stream)
    assert (brief["status"], brief["operation"]) == ("clarify", "clarify")
    assert brief["clarification"] and brief["evidence"] == [] and purposes(fake) == []


def test_a_policy_question_reads_policies_and_leaves_an_unread_rule_unresolved(env: Env) -> None:
    question = "Is verbal approval of a customer contract allowed under our sales policy?"
    stream = env.consult(SALES, question, consultant={"sources": EVERY})
    brief = brief_of(stream)
    assert brief["operation"] == "policy_check" and brief["options"] == []
    assert states(brief)["policies"] == "complete"
    assert brief["recommendation"]["action"] == "facts_only"
    assert brief["recommendation"]["text"].startswith("Unresolved:")
    assert states(brief)["sales_reports"] == "not_requested"


def test_a_switched_off_pack_is_never_read(env: Env) -> None:
    packs = owner_exec(
        env.db,
        "SELECT enabled_packs FROM tenant_settings WHERE tenant_id = :t",
        {"t": env.db.foundation.tenants["niletech"].id},
    ).scalar_one()
    question = "How did net sales change from Q1 2026 to Q2 2026?"
    with tenant_packs(env.db, "niletech", sorted(set(packs) - {"sales_reports"})):
        stream = env.consult(FINANCE, question, consultant={"sources": EVERY})
        brief = brief_of(stream)
    assert states(brief)["sales_reports"] == "unavailable"
    assert run_stats(env, stream.run_id)["plan"]["steps"] == []
    assert brief["status"] == "insufficient_evidence" and not brief["evidence"]


def test_an_arabic_total_needs_only_the_reading_of_the_question(
    env: Env, live: Live, model: UseModel
) -> None:
    live("odoo", ODOO_POLICIES, "1")
    fake = evaluation.translator(OPEN_IN_ODOO)
    model(fake)
    stream = env.consult(
        FINANCE, "ما إجمالي المبالغ المستحقة في أودو الآن؟", consultant={"sources": EVERY}
    )
    brief = brief_of(stream)
    assert brief["language"] == "ar" and brief["operation"] == "figure"
    assert purposes(fake) == ["translate"]
    arabic = brief["arabic"]["recommendation/text"]
    assert "المبالغ المفتوحة في Odoo" in arabic
    assert "EUR 500" in arabic and "USD 750" in arabic and "لا تُجمع العملات" in arabic


def test_a_brief_stored_before_operations_is_still_served_and_recalculated(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.reporting import store as runs

    append = runs.append_event

    def as_before(conn: Any, run_id: Any, tenant_id: Any, event: Any, payload: Any) -> int:
        if "brief" in payload:
            kept = {k: v for k, v in payload["brief"].items() if k not in ("operation", "also")}
            payload = {**payload, "brief": kept}
        return append(conn, run_id, tenant_id, event, payload)

    with monkeypatch.context() as patch:
        patch.setattr(runs, "append_event", as_before)
        stream = env.consult(EXEC, base.RIYADH)
    old = brief_of(stream)
    assert "operation" not in old and "also" not in old
    token = env.token(EXEC)
    assert brief_of(replay(env.client, token, str(stream.run_id))) == old
    full = next(a for a in old["assumptions"] if a["value"] == "1950000")
    r = env.client.post(
        f"/api/v1/consultant/runs/{stream.run_id}/recalculate",
        json={"changes": [{"id": full["id"], "value": "1750000"}]},
        headers=auth(token),
    )
    assert r.status_code == 202, r.text
    new = brief_of(replay(env.client, token, r.json()["run_id"]))
    assert new["operation"] == "choice"
    assert [o["name"] for o in new["options"]] == [o["name"] for o in old["options"]]
