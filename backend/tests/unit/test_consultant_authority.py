"""PR 1 second review: financial authority, dates and several figures in one document.

A budget binds the company only when the evidence approves it, the approval is dated no
later than the decision's as-of date, it has not expired, and it is not a historical,
component or target figure. The scenarios are synthetic (warehouse automation in EUR) and
every test passes the evaluation date explicitly, so the rules depend on no single example
and no clock.
"""

from __future__ import annotations

import json
import random
from datetime import date
from decimal import Decimal
from typing import Any

import pytest

from app.chat.translation import to_english
from app.consultant import authority as auth
from app.consultant import render
from app.consultant.decide import Draft, decide
from app.consultant.evidence import Item, from_passages, reconcile
from app.consultant.understand import MONEY, Frame, parse_money, read_frame
from app.reporting.model_client import FakeModelClient
from tests.unit.test_consultant_decisions import MEMO, NOW, TODAY, ask, compose, doc

QUESTION = ask("600,000", "450,000")  # robot line over a EUR 500,000 budget, conveyor within
CONVEYOR = "Upgrade the conveyor"
STATUS = "**Status:** Approved by the board on 1 October 2026\n"


def run_at(
    question: str, docs: list[dict[str, Any]], today: date = TODAY, *, policy: bool = False
) -> tuple[Frame, list[Item], Draft]:
    frame = read_frame(question, None)
    items = from_passages(docs, list(frame.topics), start=1, now=NOW, policy_epoch=1, policy=policy)
    asked = {a.currency for a in frame.money_assumptions() if a.currency}
    return frame, items, decide(frame, items, reconcile(items, today, asked), [], today)


def memo(body: str = MEMO, title: str = "Atlas automation memo", doc_id: str = "d1") -> Any:
    return doc(body, title, doc_id)


def with_status(status_line: str) -> str:
    return MEMO.replace(STATUS, status_line)


def with_budget(*lines: str) -> str:
    """The memo with its budget line replaced by ``lines``."""

    return MEMO.replace("**Budget:** EUR 500,000 for the automation project\n", "".join(lines))


def assert_no_preference(frame: Frame, items: list[Item], draft: Draft) -> None:
    brief = compose(frame, items, draft).brief
    assert draft.decision.preferred is None
    assert brief["recommendation"]["preferred_option"] is None
    assert not any(o["preferred"] for o in brief["options"])
    assert draft.decision.budget_kind != "official"


def assert_official(draft: Draft, value: str) -> None:
    assert draft.decision.budget_kind == "official"
    assert draft.budget is not None and draft.budget.value == Decimal(value)


# -- the independent reproduction (Codex, ../planning/recheck-pr101-budgets.py) -----------------


@pytest.mark.parametrize(
    ("name", "body"),
    [
        ("proposed", MEMO.replace("Approved", "Proposed")),
        ("rejected", MEMO.replace("Approved", "Rejected")),
        ("future approval", MEMO.replace("1 October 2026", "1 October 2027")),
        (
            "two budgets in one document",
            MEMO.replace(
                "## Options", "**Budget:** EUR 400,000 for the automation project\n## Options"
            ),
        ),
    ],
)
def test_the_reproduced_defects_give_no_preference(name: str, body: str) -> None:
    frame, items, draft = run_at(QUESTION, [memo(body)])
    assert_no_preference(frame, items, draft)


def test_the_approved_memo_still_selects_the_conveyor() -> None:
    frame, items, draft = run_at(QUESTION, [memo()])
    assert_official(draft, "500000")
    brief = compose(frame, items, draft).brief
    assert brief["recommendation"]["preferred_option"] == CONVEYOR
    assert "approved budget" in brief["recommendation"]["text"]


# -- authority and negation --------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Status: Approved by the board on 1 October 2026", "approved"),
        ("Not approved", "rejected"),
        ("The committee did not approve the budget", "rejected"),
        ("Approval pending", "pending"),
        ("Awaiting approval", "pending"),
        ("Not yet approved", "pending"),
        ("Subject to board approval", "pending"),
        ("The board will approve it in March", "pending"),
        ("Previously approved but revoked", "revoked"),
        ("Approved in May; approval withdrawn in June", "revoked"),
        ("No longer approved", "revoked"),
        ("Proposal rejected", "rejected"),
        ("Approval withdrawn", "revoked"),
        ("Cancelled by the CFO", "cancelled"),
        ("Superseded by memo 2027-01", "superseded"),
        ("Draft for discussion", "draft"),
        ("Proposed by operations", "proposed"),
        ("For information", "unknown"),
        ("معتمد من مجلس الإدارة", "approved"),
        ("مقترح من إدارة العمليات", "proposed"),
        ("مرفوض من اللجنة", "rejected"),
        ("لم يُعتمد بعد", "rejected"),
        ("بانتظار موافقة المجلس", "pending"),
        ("سُحبت الموافقة على الميزانية", "revoked"),
    ],
)
def test_authority_reads_negation_and_history(text: str, expected: str) -> None:
    assert auth.authority_of(text) == expected


@pytest.mark.parametrize(
    ("status", "scenario"),
    [
        ("**Status:** Proposed by operations\n", True),
        ("**Status:** Draft for the board\n", True),
        ("**Status:** Approval pending\n", True),
        ("**Status:** Awaiting approval\n", True),
        ("**Status:** Not yet approved\n", True),
        ("**Status:** Not approved\n", False),
        ("**Status:** Rejected by the board on 1 October 2026\n", False),
        ("**Status:** Proposal rejected\n", False),
        ("**Status:** Cancelled\n", False),
        ("**Status:** Previously approved but revoked\n", False),
        ("**Status:** Approval withdrawn on 3 November 2026\n", False),
        ("**Status:** Superseded by the 2027 plan\n", False),
        ("**Status:** For information\n", False),
        ("", False),  # no status at all: unknown never becomes approved
    ],
)
def test_only_an_approved_budget_binds(status: str, scenario: bool) -> None:
    frame, items, draft = run_at(QUESTION, [memo(with_status(status))])
    assert_no_preference(frame, items, draft)
    assert draft.budget is None
    if scenario:
        # A proposal is analysed as a scenario, labelled as not approved.
        assert draft.hypothetical is not None
        assert draft.hypothetical.label == render.BUDGET_LABELS["proposed"][0]
        assert draft.scenarios and all("not approved" in s.text for s in draft.scenarios)
    else:
        assert draft.hypothetical is None and not draft.scenarios
    if status:
        assert any("budget figure" in c.text for c in draft.conflicts)


def test_approval_stated_outside_a_status_line_is_kept() -> None:
    body = with_status("The board approved the automation budget on 1 October 2026.\n\n")
    _, _, draft = run_at(QUESTION, [memo(body)])
    assert_official(draft, "500000")
    assert (draft.decision.preferred or "").lower() == CONVEYOR.lower()


def test_the_word_approved_in_a_negative_sentence_does_not_bind() -> None:
    body = with_status("The board has not approved the automation budget.\n\n")
    frame, items, draft = run_at(QUESTION, [memo(body)])
    assert_no_preference(frame, items, draft)


# -- dates: approval, effective, expiry, as-of ---------------------------------------------------


def test_an_approval_dated_after_today_is_a_scenario_not_a_budget() -> None:
    body = MEMO.replace("1 October 2026", "1 October 2027")
    frame, items, draft = run_at(QUESTION, [memo(body)])
    assert_no_preference(frame, items, draft)
    assert any("2027-10-01" in c.text for c in draft.conflicts)
    assert draft.hypothetical is not None  # projected budget, labelled not approved


def test_the_evaluation_clock_decides_not_the_wall_clock() -> None:
    body = MEMO.replace("1 October 2026", "1 October 2027")
    _, _, draft = run_at(QUESTION, [memo(body)], today=date(2027, 12, 1))
    assert_official(draft, "500000")
    assert (draft.decision.preferred or "").lower() == CONVEYOR.lower()


def test_an_expired_budget_does_not_bind() -> None:
    body = MEMO.replace(STATUS, STATUS + "**Valid until:** 30 June 2026\n")
    frame, items, draft = run_at(QUESTION, [memo(body)])
    assert_no_preference(frame, items, draft)
    assert any("expired on 2026-06-30" in c.text for c in draft.conflicts)


def test_a_current_approval_for_a_future_project_still_binds() -> None:
    body = MEMO.replace(STATUS, STATUS + "**Project start:** Q2 2027\n**Effective:** 2027-04-01\n")
    _, _, draft = run_at(QUESTION, [memo(body)])
    assert_official(draft, "500000")
    assert (draft.decision.preferred or "").lower() == CONVEYOR.lower()


def test_the_riyadh_approval_for_q2_2027_is_still_the_budget() -> None:
    from tests.unit.test_consultant_rules import RIYADH, RIYADH_Q
    from tests.unit.test_consultant_rules import run as riyadh_run

    _, _, draft = riyadh_run(RIYADH_Q.format(phased="1,720,000"), RIYADH)
    assert draft.decision.budget_kind == "official"
    assert draft.budget is not None and draft.budget.value == Decimal("1800000")
    assert (draft.decision.preferred or "").lower() == "phase recruitment"


# -- several figures in one document -------------------------------------------------------------

AUTOMATION = "**Budget:** EUR 500,000 for the automation project\n"


@pytest.mark.parametrize(
    ("case", "lines", "expected"),
    [
        (
            "two contradictory approved budgets",
            [AUTOMATION, "**Budget:** EUR 400,000 for the automation project\n"],
            None,
        ),
        ("the same budget twice", [AUTOMATION, AUTOMATION.replace("**", "")], "500000"),
        (
            "original then revised",
            [
                "**Original budget:** EUR 600,000 for the automation project\n",
                "**Revised budget:** EUR 500,000 for the automation project, approved by "
                "the board on 1 October 2026\n",
            ],
            "500000",
        ),
        (
            "revised within one line",
            ["**Budget:** revised from EUR 600,000 to EUR 500,000 for the automation project\n"],
            "500000",
        ),
        (
            "department and company budgets beside the project",
            [
                "**Operations department budget for 2026:** EUR 2,000,000\n",
                "**Company-wide capital budget:** EUR 9,000,000\n",
                AUTOMATION,
            ],
            "500000",
        ),
        (
            "a component allocation",
            [
                "**Budget:** EUR 500,000 for the automation project, of which EUR 120,000 "
                "for staff training\n"
            ],
            "500000",
        ),
        (
            "an annual budget and an 18-month project budget",
            [
                "**Annual warehouse operating budget:** EUR 1,200,000\n",
                "**Budget:** EUR 500,000 for the 18-month automation project\n",
            ],
            "500000",
        ),
        (
            "a current budget and a future proposal",
            [
                AUTOMATION,
                "**Proposed 2027 budget:** EUR 700,000 for the automation project, awaiting "
                "board approval\n",
            ],
            "500000",
        ),
        (
            "different projects",
            ["**Budget:** EUR 300,000 for the Cairo office refit\n", AUTOMATION],
            "500000",
        ),
        (
            "another currency on the line",
            ["**Budget:** EUR 500,000 for the automation project (USD 540,000)\n"],
            "500000",
        ),
        (
            "parts on the same line",
            [
                "**Budget:** EUR 500,000 for the automation project (EUR 350,000 capex and "
                "EUR 150,000 opex)\n"
            ],
            "500000",
        ),
        (
            "two amounts for one budget",
            ["**Budget:** EUR 500,000 or EUR 400,000 for the automation project\n"],
            None,
        ),
    ],
)
def test_figures_in_one_document(case: str, lines: list[str], expected: str | None) -> None:
    for order in (lines, list(reversed(lines))):  # retrieval order never decides
        frame, items, draft = run_at(QUESTION, [memo(with_budget(*order))])
        if expected is None:
            assert_no_preference(frame, items, draft)
            assert draft.decision.budget_conflict, case
        else:
            assert_official(draft, expected)
            assert (draft.decision.preferred or "").lower() == CONVEYOR.lower(), case
            compose(frame, items, draft)  # the brief passes its own checks


def test_a_future_proposal_beside_the_budget_is_only_a_scenario() -> None:
    lines = [
        AUTOMATION,
        "**Proposed 2027 budget:** EUR 700,000 for the automation project, awaiting board "
        "approval\n",
    ]
    _, _, draft = run_at(QUESTION, [memo(with_budget(*lines))])
    assert_official(draft, "500000")
    assert draft.hypothetical is not None and draft.hypothetical.value == Decimal("700000")
    assert draft.hypothetical.label == render.BUDGET_LABELS["proposed"][0]


def test_document_order_never_decides_between_documents() -> None:
    a = memo()
    b = memo(MEMO.replace("500,000", "400,000"), "Atlas automation memo (copy)", "d2")
    results = set()
    for docs in ([a, b], [b, a]):
        frame, items, draft = run_at(QUESTION, docs)
        assert_no_preference(frame, items, draft)
        results.add(draft.decision.budget_conflict)
    assert results == {True}


def test_shuffled_evidence_gives_the_same_decision() -> None:
    lines = [
        "**Operations department budget for 2026:** EUR 2,000,000\n",
        "**Original budget:** EUR 600,000 for the automation project\n",
        "**Revised budget:** EUR 500,000 for the automation project\n",
        "**Proposed 2027 budget:** EUR 700,000 for the automation project, awaiting board "
        "approval\n",
    ]
    seen = set()
    rng = random.Random(7)
    for _ in range(6):
        rng.shuffle(lines)
        _, _, draft = run_at(QUESTION, [memo(with_budget(*lines))])
        seen.add(
            (draft.budget.value if draft.budget else None, (draft.decision.preferred or "").lower())
        )
    assert seen == {(Decimal("500000"), CONVEYOR.lower())}


# -- your budget beside the company's ------------------------------------------------------------


def test_your_budget_without_an_approved_one_is_labelled_yours() -> None:
    question = QUESTION + " Assume a budget of EUR 500,000."
    frame, items, draft = run_at(question, [memo(MEMO.replace("Approved", "Proposed"))])
    assert draft.decision.budget_kind == "assumption"
    brief = compose(frame, items, draft).brief
    text = brief["recommendation"]["text"]
    assert "your budget figure (not a verified record)" in text
    assert "approved budget" not in text


def test_your_budget_never_replaces_the_approved_one() -> None:
    question = QUESTION + " Assume a budget of EUR 700,000."
    _, _, draft = run_at(question, [memo()])
    assert_official(draft, "500000")
    assert draft.hypothetical is not None and draft.hypothetical.value == Decimal("700000")


# -- policies ---------------------------------------------------------------------------------

POLICY = (
    "# Discount approval policy\n\n**Status:** {status}\n**Effective:** {date}\n\n"
    "| Discount | Approver |\n|---|---|\n"
    "| Up to 10% | Account executive |\n| More than 10% up to {top}% | {who} |\n"
)
DISCOUNT_Q = "Should we offer a 15% discount on a one-year contract?"


def policy(status: str, when: str, who: str, doc_id: str, top: int = 20) -> Any:
    return doc(
        POLICY.format(status=status, date=when, top=top, who=who), f"Policy {doc_id}", doc_id
    )


def policy_run(*docs: Any, today: date = TODAY) -> Draft:
    return run_at(DISCOUNT_Q, list(docs), today, policy=True)[2]


def test_a_proposed_policy_does_not_override_the_approved_one() -> None:
    approved = policy("Approved", "2025-01-01", "Sales director", "p1")
    proposed = policy("Proposed", "2026-09-01", "Chief financial officer", "p2", top=25)
    draft = policy_run(proposed, approved)
    assert draft.policy is not None and "Sales director" in draft.policy.text
    assert any("proposed, not approved" in c.text for c in draft.conflicts)


def test_a_rejected_policy_authorises_nothing() -> None:
    draft = policy_run(policy("Rejected", "2025-01-01", "Account manager", "p1"))
    assert draft.policy is None and draft.decision.policy_who is None
    assert any("rejected" in c.text for c in draft.conflicts)


def test_a_future_policy_does_not_apply_yet() -> None:
    current = policy("Approved", "2025-01-01", "Sales director", "p1")
    future = policy("Approved", "2027-03-01", "Chief financial officer", "p2", top=25)
    draft = policy_run(current, future)
    assert draft.policy is not None and "Sales director" in draft.policy.text
    later = policy_run(current, future, today=date(2027, 6, 1))
    assert later.policy is not None and "Chief financial officer" in later.policy.text


def test_a_superseded_policy_is_not_applied() -> None:
    old = policy("Superseded by the 2026 policy", "2024-01-01", "Account manager", "p1")
    new = policy("Approved", "2026-01-01", "Sales director", "p2")
    draft = policy_run(old, new)
    assert draft.policy is not None and "Sales director" in draft.policy.text


def test_conflicting_policy_tiers_apply_no_tier() -> None:
    a = policy("Approved", "2026-01-01", "Sales director", "p1")
    b = policy("Approved", "2026-01-01", "Chief financial officer", "p2", top=25)
    draft = policy_run(a, b)
    assert draft.policy is None and draft.decision.policy_who is None
    assert draft.decision.action != "seek_approval"


# -- English and Arabic -----------------------------------------------------------------------


@pytest.mark.parametrize(
    "body",
    [
        MEMO.replace("Approved", "Proposed"),
        MEMO.replace("Approved", "Rejected"),
        MEMO.replace("1 October 2026", "1 October 2027"),
        MEMO.replace(
            "## Options", "**Budget:** EUR 400,000 for the automation project\n## Options"
        ),
    ],
)
def test_the_corrected_decision_is_the_same_in_arabic(body: str) -> None:
    frame, items, draft = run_at(QUESTION, [memo(body)])
    en = compose(frame, items, draft).brief
    ar = compose(frame, items, draft, language="ar").brief
    for brief in (en, ar):
        assert brief["recommendation"]["preferred_option"] is None
        assert brief["recommendation"]["action"] == en["recommendation"]["action"]
        assert [o["feasibility"] for o in brief["options"]] == [
            o["feasibility"] for o in en["options"]
        ]
    arabic = ar["arabic"]["recommendation/text"]
    assert arabic == render.headline(draft.decision, "ar")
    assert "المعتمدة" not in arabic or "لا" in arabic or "لم" in arabic
    assert all(c.ar for c in draft.conflicts)


# -- Arabic questions (Modern Standard and Egyptian) about budget authority -------------------

ARABIC_QUESTIONS = {
    "msa": "هل نركّب خط الروبوت أم نطوّر السير الناقل أم نؤجل مشروع الأتمتة؟ "
    "خط الروبوت: 600,000 يورو. تطوير السير الناقل: 450,000 يورو.",
    "egyptian": "نركّب خط الروبوت ولا نطوّر السير ولا نأجّل مشروع الأتمتة؟ "
    "خط الروبوت بـ 600,000 يورو وتطوير السير بـ 450,000 يورو.",
}
# What the translation step returns: the amounts kept, currency written as a word.
TRANSLATED = json.dumps(
    {
        "english": "Should we install the robot line, upgrade the conveyor or delay the "
        "automation project? Robot line: 600,000 euros. Conveyor upgrade: 450,000 euros."
    }
)


@pytest.mark.parametrize("variant", sorted(ARABIC_QUESTIONS))
@pytest.mark.parametrize(
    "body",
    [MEMO, MEMO.replace("Approved", "Proposed"), MEMO.replace("1 October 2026", "1 October 2027")],
)
def test_arabic_questions_reach_the_english_decision(variant: str, body: str) -> None:
    english = to_english(FakeModelClient({"translate": [TRANSLATED]}), ARABIC_QUESTIONS[variant])
    _, _, draft = run_at(english, [memo(body)])
    _, _, reference = run_at(QUESTION, [memo(body)])
    assert draft.decision == reference.decision
    assert draft.budget == reference.budget
    assert (draft.hypothetical is None) == (reference.hypothetical is None)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("600,000 euros", ("600000", "EUR")),
        ("5,000 US dollars", ("5000", "USD")),
        ("3 million Saudi riyals", ("3000000", "SAR")),
        ("1.5 million Qatari riyals", ("1500000", "QAR")),
        ("200,000 Egyptian pounds", ("200000", "EGP")),
        ("70,000 dirhams", ("70000", "AED")),
    ],
)
def test_currency_names_are_read_as_codes(text: str, expected: tuple[str, str]) -> None:
    (match,) = list(MONEY.finditer(text))
    value, currency = parse_money(match)
    assert (str(value), currency) == expected


def test_an_unqualified_pound_is_not_guessed() -> None:
    assert list(MONEY.finditer("200,000 pounds")) == []
