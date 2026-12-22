"""Adversarial regressions from the review of the operation rules, in English and Arabic.

Five root causes, each with the reported questions, near variants, and controls that must
not change: (A) parts of one cost weighed as competing options; (B) an unrelated connector
total given as the answer; (C) an order by the wrong criterion; (D) "show" and "list"
hiding what is asked; (E) an unread date replaced by other periods. The last section covers
the same mistakes reached another way: a scope the figures do not have, a secondary request
that changes the first one, and a summary of the discount policy that asks for a discount.
"""

from __future__ import annotations

import json
from decimal import Decimal
from typing import Any

import pytest

from app.consultant import asked, calc
from app.consultant import connectors as live
from app.consultant.decide import SalesFact, decide
from app.consultant.evidence import Item, from_passages, reconcile
from app.consultant.understand import Frame, clarification, merge_model_frame
from tests.unit.test_consultant_operations import (
    BUDGET,
    EVERY,
    LATE,
    NOW,
    TIERS,
    TODAY,
    answer,
    doc,
    odoo,
    other,
    read,
    reply,
    run,
    sales_of,
)

ALL_READ: dict[str, Any] = dict.fromkeys(
    ("documents", "google_docs", "odoo", "jira", "slack"), "complete"
)


def everything() -> live.Gathered:
    """Every connector returned something: open invoices, two open issues and a message."""

    found = odoo(LATE)
    found.items += [
        other("jira", 21, status_category="new"),
        other("jira", 22, status_category="new", due_date="2027-03-01"),
        other("slack", 23),
    ]
    return found


def said(brief: dict[str, Any]) -> str:
    return str(brief["recommendation"]["text"])


def needs(frame: Frame) -> set[str]:
    return set(frame.evidence) - {"web_search"}


# -- A. the parts of a cost are not options ------------------------------------------------------

STEP = "Should we open the Aswan depot?"


def priced(*rows: tuple[str, str]) -> list[dict[str, str]]:
    return [{"label": label, "value": value, "currency": "EUR"} for label, value in rows]


ONE_STEP: list[tuple[str, dict[str, Any]]] = [
    (f"{STEP} Construction cost: EUR 700,000. Equipment cost: EUR 210,000.", {}),
    (f"{STEP} Construction cost: EUR 300,000. Equipment cost: EUR 210,000.", {}),
    (f"{STEP} Construction: EUR 700,000. Equipment: EUR 710,000.", {}),
    (f"{STEP} Labour: EUR 90,000. Materials: EUR 80,000. Permits: EUR 7,000.", {}),
    (f"{STEP} Depot building: EUR 300,000. Depot racking: EUR 210,000.", {}),
    (f"{STEP} Three-phase power supply: EUR 90,000. Full fit-out: EUR 210,000.", {}),
    (f"{STEP} Phase 1: EUR 300,000. Phase 2: EUR 210,000.", {}),
    (f"{STEP} Total cost: EUR 300,000.", {}),
    ("Can we afford the Aswan depot? Construction: EUR 700,000. Vans: EUR 90,000.", {}),
    ("What if we open the Aswan depot? Construction: EUR 700,000. Vans: EUR 90,000.", {}),
    (STEP, {"assumptions": priced(("Construction", "700000"), ("Equipment", "210000"))}),
    (STEP, {"assumptions": priced(("تكلفة البناء", "700000"), ("تكلفة المعدات", "210000"))}),
    (
        "هل نفتح مستودع أسوان؟",
        {"assumptions": priced(("البناء", "700000"), ("المعدات", "210000"))},
    ),
    # A choice is asked for, and only the parts of a cost are given: still no options.
    ("Which Aswan depot option should we choose? Construction cost: EUR 700,000. "
     "Equipment cost: EUR 210,000.", {}),
]  # fmt: skip


@pytest.mark.parametrize(("question", "extra"), ONE_STEP)
def test_costs_of_one_step_are_never_weighed_against_each_other(
    question: str, extra: dict[str, Any]
) -> None:
    frame, _, draft = run(question, [BUDGET], **extra)
    assert frame.alternatives == () and draft.options == []
    assert draft.preferred is None and draft.decision.action not in ("select", "compare")
    assert "only costed option" not in draft.recommendation
    assert not [c for c in draft.calculations if c.kind == "savings"]
    # The figures stay visible as the employee's own, and nothing pretends they were added up.
    for a in frame.money_assumptions():
        assert any(a.label in r.text for r in draft.risks)
    assert not {str(c.result) for c in draft.calculations} & {"910000.00", "510000.00"}
    # A reply that offers the parts as options changes nothing.
    labels = [a.label for a in frame.money_assumptions()]
    merged, _ = merge_model_frame(frame, reply(*labels, "Do not do it"))
    if frame.operation != "choice":
        assert merged.alternatives == ()


def test_a_part_that_alone_exceeds_the_budget_is_said() -> None:
    _, _, draft = run(ONE_STEP[0][0], [BUDGET])
    assert "EUR 60,000" in draft.recommendation and "Construction cost" in draft.recommendation
    assert draft.decision.action == "replan"
    _, _, within = run(ONE_STEP[1][0], [BUDGET])
    assert "not added together" in within.recommendation
    assert within.decision.action == "facts_only"
    assert any("total cost" in m for m in within.missing)
    _, _, single = run(f"{STEP} Construction: EUR 300,000.", [BUDGET])
    assert "is only one cost of this step, not an option" in single.recommendation
    # Nothing states a budget result for one part as if it were the whole decision.
    assert not [c for c in within.calculations if c.kind == "remaining_budget"]


@pytest.mark.parametrize(
    ("cost", "result", "action"),
    [("EUR 700,000", "60000.00", "replan"), ("EUR 600,000", "40000.00", "facts_only")],
)
def test_the_whole_cost_of_one_step_is_checked_against_the_budget(
    cost: str, result: str, action: str
) -> None:
    _, _, draft = run(f"{STEP} Total cost: {cost}.", [BUDGET])
    assert draft.options == [] and draft.decision.action == action
    assert result in {str(c.result) for c in draft.calculations}
    assert draft.preferred is None


def test_the_parts_of_a_step_without_a_budget_say_so() -> None:
    _, _, draft = run(ONE_STEP[0][0], [])
    assert draft.options == [] and draft.decision.action == "unbudgeted"
    assert "option" not in draft.recommendation.lower().replace("not options", "")
    assert "the approved budget or another spending limit" in draft.missing


@pytest.mark.parametrize(
    ("question", "extra", "expected"),
    [
        # Named in the question, typed separately, or labels that are versions of one plan.
        ("Should we open the Aswan depot now or lease a site? Aswan depot: EUR 700,000. "
         "Lease: EUR 210,000.", {}, {"open the Aswan depot now": "700000", "lease a site":
                                     "210000"}),
        (STEP, {"alternatives": ["Small depot", "Large depot"],
                "assumptions": priced(("Small depot", "300000"), ("Large depot", "700000"))},
         {"Small depot": "300000", "Large depot": "700000"}),
        (f"{STEP} Full plan: EUR 700,000. Phased plan: EUR 500,000.", {},
         {"Full plan": "700000", "Phased plan": "500000"}),
        (f"{STEP} Option A: EUR 700,000. Option B: EUR 500,000.", {},
         {"Option A": "700000", "Option B": "500000"}),
        ("Which Aswan depot plan should we choose? Riverside site: EUR 700,000. Airport site: "
         "EUR 500,000.", {}, {"Riverside site": "700000", "Airport site": "500000"}),
    ],
)  # fmt: skip
def test_a_genuine_costed_choice_is_still_weighed(
    question: str, extra: dict[str, Any], expected: dict[str, str]
) -> None:
    _, _, draft = run(question, [BUDGET], **extra)
    assert {o.name: str(o.cost.value) if o.cost else None for o in draft.options} == expected
    assert (draft.decision.action == "select" and draft.preferred == list(expected)[-1]) or (
        draft.preferred == "Small depot"
    )


def test_an_option_priced_only_in_parts_has_no_whole_cost() -> None:
    _, _, draft = run(
        "Should we open the Aswan depot or lease a site? Depot construction: EUR 600,000. "
        "Depot equipment: EUR 210,000. Site lease: EUR 650,000.",
        [BUDGET],
    )
    assert [o.name for o in draft.options] == ["open the Aswan depot", "lease a site"]
    depot = draft.options[0]
    assert depot.cost is None and depot.feasibility == "unknown"
    assert draft.preferred is None
    assert any("open the Aswan depot" in m for m in draft.missing)


def test_a_changed_part_is_recalculated_and_stays_a_part() -> None:
    frame, _, before = run(ONE_STEP[0][0], [BUDGET])
    construction = next(a for a in frame.assumptions if a.label.startswith("Construction"))
    _, _, after = run(ONE_STEP[0][0], [BUDGET], overrides={construction.id: "600000"})
    assert before.decision.action == "replan" and after.decision.action == "facts_only"
    assert after.options == [] and "EUR 60,000" not in after.recommendation
    _, _, raised = run(
        f"{STEP} Construction: EUR 600,000. Vans: EUR 9,000. What if construction costs "
        "increase by 10%?",
        [BUDGET],
    )
    assert raised.options == [] and raised.preferred is None
    assert "660000.00" in {str(c.result) for c in raised.calculations}
    assert "EUR 20,000" in raised.recommendation


def test_a_rate_is_neither_an_option_nor_a_cost_of_the_step() -> None:
    _, _, draft = run(f"{STEP} Rent per month: EUR 12,000. Salary per guard: EUR 900,000.",
                      [BUDGET])  # fmt: skip
    assert draft.options == [] and draft.preferred is None
    assert not [c for c in draft.calculations if "budget" in c.kind]


def table(*rows: tuple[str, str]) -> list[calc.Input]:
    return [calc.Input(label, Decimal(value), "money", "EUR", f"e{n}")
            for n, (label, value) in enumerate(rows, start=2)]  # fmt: skip


@pytest.mark.parametrize(
    ("rows", "names"),
    [
        ((("Full plan", "700000"), ("Phased plan", "500000")), ["Full plan", "Phased plan"]),
        ((("Riverside", "700000"), ("Airport", "500000")), ["Riverside", "Airport"]),
        # A single total, or the columns of a budget report, offer nothing to choose between.
        ((("Amount", "500000"),), []),
        ((("Budget", "640000"), ("Actual", "500000")), []),
        ((("2026", "700000"), ("2027", "500000")), []),
    ],
)
def test_a_document_table_gives_options_only_when_it_compares_them(
    rows: tuple[tuple[str, str], ...], names: list[str]
) -> None:
    frame = read(STEP)
    items = from_passages([BUDGET], list(frame.topics), start=1, now=NOW, policy_epoch=1,
                          policy=False)  # fmt: skip
    draft = decide(frame, items, reconcile(items, TODAY, set()), [], TODAY, table(*rows))
    assert [o.name for o in draft.options] == names
    assert draft.preferred == (names[1] if names else None)


@pytest.mark.parametrize(
    ("question", "over"),
    [
        (f"{STEP} Construction cost: EUR 700,000. Equipment cost: EUR 210,000.", "EUR 60,000"),
        (f"{STEP} Construction cost: EUR 300,000. Equipment cost: EUR 210,000.", None),
        (f"{STEP} Total cost: EUR 700,000.", "EUR 60,000"),
        (f"{STEP} Labour: EUR 90,000. Materials: EUR 80,000. Permits: EUR 7,000.", None),
        ("هل نفتح مستودع أسوان؟ Construction cost: EUR 700,000. Equipment cost: EUR 210,000.",
         "EUR 60,000"),
    ],
)  # fmt: skip
def test_the_plans_of_a_document_never_replace_the_costs_of_the_step(
    question: str, over: str | None
) -> None:
    frame = read(question)
    items = from_passages([BUDGET], ["aswan", "depot"], start=1, now=NOW, policy_epoch=1,
                          policy=False)  # fmt: skip
    plans = table(("Current plan", "655000"), ("Phased plan", "500000"))
    draft = decide(frame, items, reconcile(items, TODAY, set()), [], TODAY, plans)
    assert draft.options == [] and draft.preferred is None
    assert "Phased plan" not in draft.recommendation
    assert (over is None) or over in draft.recommendation
    # A choice the employee does name still takes its costs from the document.
    chosen = read("Within the approved budget, should we follow the current plan or the phased "
                  "plan for the Aswan depot?")  # fmt: skip
    picked = decide(chosen, items, reconcile(items, TODAY, set()), [], TODAY, plans)
    assert len(picked.options) == 2 and all(o.cost for o in picked.options)


# -- B. the answer is about what was asked --------------------------------------------------------

# (question, a word of what is missing). None of these is money customers owe the company.
OTHER_MEASURES = [
    ("How much did we spend on marketing?", "spent"),
    ("What is the total budget for marketing?", "budget"),
    ("How much did we spend on hiring?", "spent"),
    ("Show me the total marketing expenses.", "spent"),
    ("What was the cost of the Giza launch?", "spent"),
    ("How much did we pay our landlord?", "spent"),
    ("How much do we owe our suppliers?", "owes to others"),
    ("What is the total of our unpaid supplier invoices?", "owes to others"),
    ("How many employees do we have?", "number of people"),
    ("What is our profit margin?", "profit"),
    ("How much cash do we have in the bank?", "cash"),
    ("How many meetings did the board hold?", "figure you asked for"),
    ("What is our total floor space?", "figure you asked for"),
    ("How much did we spend on collecting overdue invoices?", "spent"),
    ("What is the budget of the receivables team?", "budget"),
    ("How much did we spend on marketing according to Odoo?", "spent"),
    ("كم أنفقنا على التسويق؟", "spent"),
    ("ما إجمالي ميزانية التسويق؟", "budget"),
    ("كم أنفقنا على التوظيف؟", "spent"),
    ("كم عدد الموظفين لدينا؟", "number of people"),
    ("كم ندين للموردين؟", "owes to others"),
    ("ما هامش الربح لدينا؟", "profit"),
    ("كم عدد الاجتماعات هذا العام؟", "figure you asked for"),
]


@pytest.mark.parametrize(("question", "missing"), OTHER_MEASURES)
def test_an_unrelated_total_is_never_the_answer(question: str, missing: str) -> None:
    frame, _, brief = answer(question, everything(), **ALL_READ)
    assert frame.operation == "figure" and frame.alternatives == ()
    assert not needs(frame) & {"odoo", "sales_reports", "jira", "slack"}
    for unrelated in ("USD", "EUR", "invoice", "Jira", "Slack", "net sales"):
        assert unrelated not in said(brief)
    assert any(missing in m for m in brief["missing"]), brief["missing"]
    assert brief["next_steps"] == [] and brief["options"] == []


ISSUES = [
    "How many outstanding issues are there?",
    "How many open tickets do we have?",
    "How many overdue tasks are there?",
    "Show me how many issues are still outstanding.",
    "كم عدد المشكلات المفتوحة؟",
    "كم عدد المهام المتأخرة؟",
]


@pytest.mark.parametrize("question", ISSUES)
def test_outstanding_work_is_not_outstanding_money(question: str) -> None:
    frame, _, brief = answer(question, everything(), **ALL_READ)
    assert (frame.operation, needs(frame), frame.gaps) == ("figure", {"jira"}, ())
    assert said(brief).startswith("Jira: 2 open issues") and "USD" not in said(brief)
    # The issues could not be read: nothing else stands in for them.
    _, _, unread = answer(question, everything_but("jira"), jira="unavailable")
    assert "USD" not in said(unread) and "Jira could not be read" in said(unread)
    assert unread["status"] == "insufficient_evidence" and unread["missing"]


def everything_but(source: str) -> live.Gathered:
    found = everything()
    found.items = [i for i in found.items if i.source_type != source]
    return found


MARKETING = doc(
    "# Marketing plan 2027\n\n**Status:** Approved by the board on 1 February 2027\n"
    "**Budget:** EUR 88,000 for marketing\n",
    "Marketing plan 2027",
)


def found_in(question: str, *docs: dict[str, Any]) -> list[Item]:
    items = from_passages(list(docs), list(read(question).topics), start=1, now=NOW,
                          policy_epoch=1, policy=False)  # fmt: skip
    for n, item in enumerate(items, start=1):
        item.id = f"e{n}"
    return items


@pytest.mark.parametrize(
    ("question", "passage", "about"),
    [
        (
            "What is the total budget for marketing?",
            "Riyadh office. Budget: USD 1.8 million",
            False,
        ),
        ("What is the total budget for marketing?", "Marketing plan. Budget: EUR 88,000", True),
        ("How much did we spend on hiring?", "We spend too much on travel", False),
        ("ما ميزانية التسويق؟", "مكتب الرياض. الميزانية: 1.8 مليون دولار", False),
        ("ما ميزانية التسويق؟", "خطة التسويق. الميزانية: 88,000 يورو", True),
        # Without a subject of its own, a question about budgets is about all of them.
        ("What is the total budget?", "Riyadh office. Budget: USD 1.8 million", True),
    ],
)
def test_the_measure_asked_for_is_not_its_subject(question: str, passage: str, about: bool) -> None:
    assert asked.on_subject(question, passage) is about


def test_a_document_that_states_the_measure_answers_it() -> None:
    question = "What is the total budget for marketing?"
    items = found_in(question, MARKETING)
    assert items
    _, _, brief = answer(question, items=items, documents="complete")
    assert "quoted below" in said(brief) and brief["missing"] == []
    assert any("88,000" in f["text"] for f in brief["facts"])
    # The same document does not say what was spent, and another budget is not this one.
    spent = "How much did we spend on marketing?"
    _, _, other_measure = answer(spent, items=items, documents="complete")
    assert any("spent" in m for m in other_measure["missing"])
    depot = found_in("What is the approved budget for the Aswan depot?", BUDGET)
    _, _, other_subject = answer(question, items=depot, documents="complete")
    assert any("budget" in m for m in other_subject["missing"])
    assert "640,000" not in said(other_subject)


@pytest.mark.parametrize(
    "question",
    [
        "How much is outstanding?",
        "What is the total amount customers still owe us?",
        "How much do customers owe us in Odoo?",
        "What is our total open receivables balance?",
        "Tell me the total value of unpaid invoices.",
        "ما إجمالي المبالغ غير المسددة؟",
        "كم المبلغ المستحق على العملاء في أودو؟",
    ],
)
def test_receivables_still_state_their_open_total(question: str) -> None:
    frame, _, brief = answer(question, everything(), **ALL_READ)
    assert "odoo" in needs(frame)
    assert "EUR 10 on 1 invoice and USD 5,070 on 2 invoices" in said(brief)


@pytest.mark.parametrize(
    "question",
    [
        "What happened with the Alexandria launch?",
        "Summarize what we know about the packaging trial.",
        "Why was the Aswan launch delayed?",
        "ماذا نعرف عن مشروع أسوان؟",
    ],
)
def test_a_summary_of_a_subject_is_not_filled_with_open_invoices(question: str) -> None:
    frame, _, brief = answer(question, everything(), **ALL_READ)
    assert frame.factual and "odoo" not in needs(frame)
    assert "USD" not in said(brief) and "invoice" not in said(brief)


# -- C. an order answers only its own criterion ----------------------------------------------------

BY_AMOUNT = [
    "Which Odoo invoices have the largest open balances?",
    "Which customers owe us the most in Odoo?",
    "What are the top five Odoo invoices by open amount?",
    "Which overdue Odoo invoices are the largest?",
    "Rank the unpaid Odoo invoices by value.",
    "List the biggest unpaid invoices in Odoo.",
    "Show me the highest open balances in Odoo.",
    "Who owes us the most money in Odoo?",
    "Which is the smallest unpaid invoice in Odoo?",
    "Which Odoo customers have the highest overdue amounts?",
    "ما أكبر الفواتير المفتوحة في أودو؟",
    "رتب الفواتير غير المسددة في أودو حسب المبلغ",
    "من أكثر العملاء مديونية في أودو؟",
]
TWO: list[tuple[str, str, str, int | None]] = [
    ("INV/1", "5000", "USD", 6),
    ("INV/2", "10", "USD", 41),
]


@pytest.mark.parametrize("question", BY_AMOUNT)
def test_an_order_by_amount_is_declined_not_replaced_by_age(question: str) -> None:
    frame, _, brief = answer(question, odoo(TWO), odoo="complete")
    assert frame.operation == "ranking" and "owed_ranking" in frame.gaps
    assert "Ranked by days overdue" not in said(brief) and "INV/" not in said(brief)
    assert said(brief).startswith("Invoices and customers are not ranked by the amount owed")
    assert any("by the amount owed" in m for m in brief["missing"])
    assert not any(s["text"].startswith("Start with") for s in brief["next_steps"])


BY_AGE = [
    "Which Odoo invoices are the longest overdue?",
    "Which Odoo invoices are the most overdue?",
    "Which Odoo invoices should we chase first?",
    "Who should we call first about late payments in Odoo?",
    "What are the most important overdue invoices in Odoo?",
    "List the most overdue invoices in Odoo.",
    "Which unpaid Odoo invoices have the longest delay?",
    "Which unpaid Odoo invoices have the highest priority?",
    "Rank the Odoo invoices by days overdue.",
    "ما الفواتير الأكثر تأخرا في أودو؟",
    "بمن نتصل أولاً بخصوص المدفوعات المتأخرة في أودو؟",
]


@pytest.mark.parametrize("question", BY_AGE)
def test_age_and_plain_priority_are_ordered_by_days_overdue(question: str) -> None:
    frame, _, brief = answer(question, odoo(TWO), odoo="complete")
    assert frame.operation == "ranking" and "owed_ranking" not in frame.gaps
    assert said(brief).startswith("Ranked by days overdue, longest first: INV/2 (41 days)")
    assert brief["next_steps"][0]["text"].startswith("Start with invoice INV/2")


def test_both_criteria_give_the_one_and_decline_the_other() -> None:
    question = "Rank the unpaid Odoo invoices by days overdue and by amount."
    frame, _, brief = answer(question, odoo(TWO), odoo="complete")
    assert "owed_ranking" in frame.gaps
    assert "Ranked by days overdue, longest first: INV/2" in said(brief)
    assert "not ranked by the amount owed" in said(brief)


def test_the_age_of_an_invoice_is_not_only_its_delay() -> None:
    _, _, brief = answer("Which Odoo invoices are the oldest?", odoo(TWO), odoo="complete")
    assert "Ranked by days overdue" in said(brief)
    assert "the order by invoice date is not worked out" in said(brief)
    assert any("invoice date" in m for m in brief["missing"])


@pytest.mark.parametrize(
    "question", ["Which Odoo invoices are the least overdue?", "Which Odoo invoice is the newest?"]
)
def test_the_reverse_order_is_not_the_longest_overdue(question: str) -> None:
    _, _, brief = answer(question, odoo(TWO), odoo="complete")
    assert "Ranked by" not in said(brief) and brief["missing"]
    assert not any(s["text"].startswith("Start with") for s in brief["next_steps"])


def test_an_order_of_issues_is_not_worked_out() -> None:
    frame, _, brief = answer("Rank the Jira issues by impact.", everything(), jira="complete")
    assert frame.operation == "ranking"
    assert "not worked out" in said(brief) and brief["missing"]


# -- D. an introduction is not the request ----------------------------------------------------------

INTRODUCED: list[tuple[str, str, set[str], tuple[str, ...]]] = [
    ("Show me the top five products by sales.", "ranking", set(), ("grouped_sales",)),
    ("List the largest customers by sales.", "ranking", set(), ("grouped_sales",)),
    ("Show me how much is overdue in Odoo.", "figure", set(), ("overdue_amount",)),
    ("Please list our three weakest regions by sales.", "ranking", set(), ("grouped_sales",)),
    ("Could you please show us the best selling products?", "ranking", set(), ("grouped_sales",)),
    ("I would like you to give me the total outstanding amount in Odoo.", "figure", set(), ()),
    ("Can you tell me how many Odoo invoices are overdue?", "figure", set(), ()),
    ("Give me the total outstanding amount in Odoo.", "figure", set(), ()),
    ("Show me how Q4 2025 sales compare with Q3 2025.", "comparison", set(), ()),
    ("Show us why sales fell in Q4 2025.", "explanation", {"comparison"}, ()),
    ("Tell me whether employees are allowed to work from home.", "policy_check", set(), ()),
    ("Show me the top five products by sales, and why?", "ranking", {"explanation"},
     ("grouped_sales",)),
    ("Summarize the top five products by sales.", "ranking", set(), ("grouped_sales",)),
    ("Give me a summary of how much is open in Odoo.", "figure", set(), ()),
    ("اعرض أكبر خمسة عملاء حسب المبيعات", "ranking", set(), ("grouped_sales",)),
    ("من فضلك اعرض لي أفضل ثلاثة منتجات مبيعا", "ranking", set(), ("grouped_sales",)),
    ("اذكر إجمالي المبالغ المفتوحة في أودو", "figure", set(), ()),
    ("اعرض لي كم عدد الفواتير المتأخرة في أودو", "figure", set(), ()),
]  # fmt: skip


@pytest.mark.parametrize(("question", "operation", "also", "gaps"), INTRODUCED)
def test_an_introduction_does_not_hide_the_request(
    question: str, operation: str, also: set[str], gaps: tuple[str, ...]
) -> None:
    frame = read(question)
    hostile, _ = merge_model_frame(frame, reply("Do it", "Do not do it", "Approve a budget"))
    typed, _ = merge_model_frame(frame, reply(operation="source_summary"))
    for f in (frame, hostile, typed):
        assert (f.operation, set(f.also), f.gaps) == (operation, also, gaps)
        assert f.alternatives == () and clarification(f) is None


@pytest.mark.parametrize(
    "question",
    [
        "Summarize the latest Jira issues.",
        "Please summarize the biggest issues in Jira.",
        "Show me the latest Jira issues.",
        "List the open Jira issues.",
        "Give me an overview of what Slack says about Alexandria.",
        "Summarize the main risks raised in Slack.",
        "Recap the minutes of the board meeting.",
        "Summarize our discussions about total quality in Slack.",
        "What does Slack say about the top customers?",
        "لخص آخر المشكلات المفتوحة في جيرا",
        "اعرض آخر المشكلات في جيرا",
    ],
)
def test_a_genuine_summary_stays_one(question: str) -> None:
    frame = read(question)
    assert frame.operation == "source_summary" and frame.gaps == ()


# -- E. an unread date is never replaced -------------------------------------------------------------

UNREAD = [
    "How much were sales in May?",
    "What were sales last month?",
    "What were sales in the first quarter?",
    "What were May sales?",
    "How did sales in May compare with April?",
    "What were net sales this year?",
    "What were our sales last quarter?",
    "How much did we sell yesterday?",
    "How much were sales over the past six weeks?",
    "What were total sales in the first three months?",
    "Show me sales for the second half.",
    "What were sales in FY26?",
    "What were year-to-date sales?",
    "What were sales in Ramadan?",
    "How much were sales on 12/05?",
    "Compare sales this month with last month.",
    "How much were sales in Sept?",
    # One date is read and another is not, or what is read is only a boundary.
    "What were sales in May and in Q3 2025?",
    "What were sales since October 2025?",
    "What were sales after Q3 2025?",
    "What were sales up to October 2025?",
    "What were sales excluding Q3 2025?",
    "What were sales in early 2026?",
    "What were monthly sales in Q3 2025?",
    # More periods than the two that are read.
    "What were sales in Q1 2025, Q2 2025 and Q3 2025?",
    "كم كانت المبيعات في مايو؟",
    "كم كانت المبيعات الشهر الماضي؟",
    "كم كانت المبيعات في الربع الأول؟",
    "كم كانت مبيعات العام الماضي؟",
    "كم بلغت المبيعات هذا الشهر؟",
    "كم كانت المبيعات أمس؟",
    "كم كانت المبيعات منذ أكتوبر 2025؟",
    "كم كانت المبيعات في النصف الأول؟",
    "كم كانت المبيعات خلال الأسابيع الستة الماضية؟",
    "كم كانت المبيعات في رمضان؟",
]


@pytest.mark.parametrize("question", UNREAD)
def test_an_unread_date_is_named_as_missing_and_not_replaced(question: str) -> None:
    frame, _, brief = answer(question, sales_reports="unavailable")
    assert "periods" in frame.gaps, frame.gaps
    assert "no other period was used in their place" in said(brief)
    assert any("with its year" in m for m in brief["missing"])
    assert brief["status"] == "insufficient_evidence"


@pytest.mark.parametrize(
    "question",
    [
        "What were our total net sales?",
        "How much did we sell in total?",
        "May we see our total sales?",
        "How much may total sales be?",
        "What may our total sales be worth?",
        "How are sales changing?",
        "Compare our sales by quarter.",
        "Summarize our sales.",
        "كم إجمالي مبيعاتنا؟",
    ],
)
def test_a_question_without_dates_keeps_the_default_periods(question: str) -> None:
    frame = read(question)
    assert "sales_reports" in needs(frame) and frame.gaps == ()


@pytest.mark.parametrize(
    "question",
    [
        "What were sales in Q3 2025?",
        "What were sales in the third quarter of 2025?",
        "How much were sales in May 2025?",
        "How much were May 2025 sales?",
        "How did net sales change from Q3 2025 to Q4 2025?",
        "Compare Q3 2025 with Q4 2025 sales.",
        "How much were sales from July to September 2025?",
        "How much were sales on 5 May 2025?",
        "What were sales in the first half of 2025?",
        "What were sales in Q3 and Q4 2025?",
        "Did sales in October 2025 beat September 2025?",
        "كم كانت المبيعات في مايو 2025؟",
        "كم كانت المبيعات في الربع الثالث 2025؟",
    ],
)
def test_a_date_that_is_read_is_still_answered(question: str) -> None:
    frame = read(question)
    assert "sales_reports" in needs(frame) and frame.gaps == ()


@pytest.mark.parametrize(
    "question",
    [
        "Compare Q3 2025 with Q4 2025 sales, and what should we decide for next quarter?",
        "How did sales change in Q4 2025 from Q3 2025? What should we do in May?",
        "How much were sales in Q3 2025, and what do you recommend for next year?",
        "قارن مبيعات الربع الثالث 2025 مع الربع الرابع 2025، وماذا يجب أن نفعل الشهر القادم؟",
    ],
)
def test_the_date_of_the_advice_is_not_a_date_of_the_sales(question: str) -> None:
    frame = read(question)
    assert "sales_reports" in needs(frame) and frame.gaps == ()
    assert "advice" in frame.also


@pytest.mark.parametrize(
    "question",
    [
        "Should we open a second Aswan depot after our sales fell last month?",
        "Should we hire two people given how sales changed in May?",
    ],
)
def test_a_decision_is_not_backed_by_another_period(question: str) -> None:
    frame = read(question)
    assert "sales_reports" not in needs(frame) or "periods" in frame.gaps


# -- the same mistakes, reached another way ---------------------------------------------------------


@pytest.mark.parametrize(
    "question",
    [
        "What were sales in Egypt in Q3 2025?",
        "How much were laptop sales in Q3 2025?",
        "How much did Nile Trading buy in Q3 2025?",
        "What were online sales in Q3 2025?",
        "How did sales of routers change from Q3 2025 to Q4 2025?",
        "What were sales by region in Q3 2025?",
        "What was the gross profit on sales in Q3 2025?",
        "What was the average order value in Q3 2025?",
        "How many customers did we have in Q3 2025?",
        "How many units did we sell in Q3 2025?",
        "كم كانت المبيعات في مصر في الربع الثالث 2025؟",
        "كم كانت مبيعات المنتج الأول في الربع الثالث 2025؟",
    ],
)
def test_the_company_total_does_not_answer_for_a_part_of_it(question: str) -> None:
    frame, _, brief = answer(question, sales_reports="unavailable")
    assert frame.gaps and "periods" not in frame.gaps
    assert "net sales:" not in said(brief).lower()
    assert brief["missing"] and brief["status"] == "insufficient_evidence"


@pytest.mark.parametrize(
    "question",
    [
        "How much does Nile Trading owe us in Odoo?",
        "How much is still unpaid in Odoo from Nile Trading?",
        "How much of the open amount in Odoo is above EUR 1,000?",
        "How much is outstanding in Odoo per customer?",
        "How many customers owe us money in Odoo?",
        "How much was still open in Odoo last month?",
        "How much of the Odoo receivables is from May?",
        "كم المبلغ المستحق على شركة النيل في أودو؟",
    ],
)
def test_all_open_invoices_do_not_answer_for_some_of_them(question: str) -> None:
    frame, _, brief = answer(question, odoo(LATE), odoo="complete")
    assert frame.operation == "figure" and "owed_scope" in frame.gaps
    assert "USD" not in said(brief) and "EUR" not in said(brief)
    assert any("customer" in m for m in brief["missing"])


@pytest.mark.parametrize(
    ("question", "operation", "also"),
    [
        ("How much is open in Odoo, and which invoice is the longest overdue?", "figure",
         {"ranking"}),
        ("How much is open in Odoo and who should we call first?", "figure", {"ranking"}),
        ("How much is open in Odoo, and what should we do?", "figure", {"advice"}),
        ("What were sales in Q3 2025, and which product sold the most?", "figure", {"ranking"}),
        ("Compare Q3 2025 with Q4 2025 sales, and which region was the weakest?", "comparison",
         {"ranking"}),
        ("Which Odoo invoices are the longest overdue, and how much is open in total?",
         "ranking", set()),
        ("كم المبلغ المفتوح في أودو وما أطول الفواتير تأخرا؟", "figure", {"ranking"}),
    ],
)  # fmt: skip
def test_a_second_request_does_not_change_the_first(
    question: str, operation: str, also: set[str]
) -> None:
    frame = read(question)
    assert (frame.operation, set(frame.also)) == (operation, also)


def test_a_second_request_that_is_not_calculated_leaves_the_first_answered() -> None:
    question = "What were sales in Q3 2025 and Q4 2025, and which product sold the most?"
    frame, _, brief = answer(question, sales=sales_of("800", "1000"), sales_reports="complete")
    assert frame.gaps == ("grouped_sales",)
    assert "EUR 800 in Q3 2025" in said(brief)
    assert "cannot rank customers, products or regions" in said(brief)
    asked = "How much is open in Odoo, and which invoice is the largest?"
    _, _, owed = answer(asked, odoo(TWO), odoo="complete")
    assert "USD 5,010 on 2 invoices" in said(owed) and "Ranked by" not in said(owed)
    assert any("by the amount owed" in m for m in owed["missing"])


def test_orders_are_counted_and_not_shown_as_net_sales() -> None:
    values: dict[str, tuple[Decimal, str | None]] = {"Q3 2025": (Decimal(800), "EUR")}
    fact = SalesFact("Net sales were EUR 800 in Q3 2025.", "e1", values)
    fact.orders = {"Q3 2025": Decimal(12)}
    question = "How many orders did we get in Q3 2025?"
    _, _, counted = answer(question, sales=[fact], sales_reports="complete")
    assert "12 in Q3 2025" in said(counted) and "EUR 800" not in said(counted)


@pytest.mark.parametrize(
    "question",
    [
        "Summarize our discount policy.",
        "What is our discount policy?",
        "What does the discount policy say?",
        "Show me the discount approval rules.",
        "What is the maximum discount we can offer?",
        "Who has to approve discounts?",
        "Which discounts need the regional director?",
        "لخص سياسة الخصم",
        "ما هي سياسة الخصم لدينا؟",
    ],
)
def test_reading_the_discount_policy_needs_no_proposed_discount(question: str) -> None:
    frame, items, _ = run(question, [TIERS], policy=True)
    assert clarification(frame) is None
    assert "policies" in needs(frame)
    _, _, brief = answer(question, items=items, policies="complete")
    assert "commit" not in said(brief).lower() and "Unresolved" not in said(brief)
    assert "the deal's cost" not in json.dumps(brief["missing"])


@pytest.mark.parametrize(
    "question",
    [
        "Should we offer Larkspur a discount?",
        "Can we give a discount on a one-year contract?",
        "Is a discount allowed for Larkspur?",
    ],
)
def test_a_proposed_discount_without_its_size_is_still_asked_for(question: str) -> None:
    assert "What discount" in (clarification(read(question)) or "")


# (English, Arabic): the same reading in both.
PAIRS = [
    ("How much did we spend on marketing?", "كم أنفقنا على التسويق؟"),
    ("What is the marketing budget?", "ما ميزانية التسويق؟"),
    ("Which unpaid invoices are the largest?", "ما أكبر الفواتير غير المسددة؟"),
    ("Who should we call first about late payments?", "بمن نتصل أولاً بخصوص المدفوعات المتأخرة؟"),
    ("Show me the top five products by sales.", "اعرض أفضل خمسة منتجات حسب المبيعات"),
    ("How much were sales in May?", "كم كانت المبيعات في مايو؟"),
    ("How much were sales last month?", "كم كانت المبيعات الشهر الماضي؟"),
    ("How much were sales in Q3 2025?", "كم كانت المبيعات في الربع الثالث 2025؟"),
    ("How many outstanding issues are there?", "كم عدد المشكلات المفتوحة؟"),
    ("What is the total of the unpaid invoices?", "ما إجمالي الفواتير غير المسددة؟"),
    ("How much do we owe suppliers?", "كم ندين للموردين؟"),
    ("What percentage of the Odoo invoices is unpaid?",
     "ما نسبة الفواتير غير المسددة في أودو؟"),
]  # fmt: skip


@pytest.mark.parametrize(("english", "arabic"), PAIRS)
def test_english_and_arabic_are_read_alike(english: str, arabic: str) -> None:
    a, b = read(english), read(arabic)
    assert (a.operation, a.also, needs(a), a.gaps) == (b.operation, b.also, needs(b), b.gaps)


def test_every_answer_exists_in_both_languages() -> None:
    questions = [q for q, _ in OTHER_MEASURES] + ISSUES + BY_AMOUNT + BY_AGE + UNREAD
    for question in questions:
        _, draft, brief = answer(question, everything(), language="ar",
                                 sources=EVERY, **ALL_READ)  # fmt: skip
        ar = brief["arabic"]["recommendation/text"]
        assert ar and ar != draft.recommendation
        assert len(draft.missing) == len(draft.missing_ar)
        assert "commit" not in draft.recommendation.lower() and "لا تلتزم" not in ar


# -- found while trying to break the corrections -----------------------------------------------------

# (question, operation, gaps that must be named, sources that must not be read)
PROBED: list[tuple[str, str, set[str], set[str]]] = [
    # Written rules and terms are not open invoices, and staff rules are not a head count.
    ("What is the refund policy?", "source_summary", set(), {"odoo", "sales_reports"}),
    ("What are our payment terms with Larkspur?", "source_summary", set(), {"odoo"}),
    ("How many vacation days do employees get?", "figure", {"no_figure"}, {"odoo", "jira"}),
    ("What do customers complain about?", "source_summary", set(), {"odoo", "sales_reports"}),
    ("Give me an overview of the product launch.", "source_summary", set(), {"sales_reports"}),
    ("What did the Aswan launch cost us?", "figure", {"spending"}, {"odoo", "jira", "slack"}),
    ("Are our costs going up?", "comparison", {"spending"}, {"odoo", "sales_reports"}),
    ("How much revenue does Odoo show?", "figure", {"odoo_other"}, {"sales_reports"}),
    ("How many invoices do we have in Odoo?", "figure", {"odoo_other"}, set()),
    # A limit, a period or a customer narrows any answer, not only a total.
    ("Which Odoo invoices are overdue by more than 30 days?", "source_summary", {"owed_scope"},
     set()),
    ("Summarize the overdue Odoo invoices of Nile Trading.", "source_summary", {"owed_scope"},
     set()),
    ("Which Nile Trading invoices in Odoo are the most overdue?", "ranking", {"owed_scope"},
     set()),
    ("Compare overdue and not yet due invoices in Odoo.", "comparison", {"overdue_amount"}, set()),
    # An order can be asked for without "which" or "top".
    ("Sort the open Odoo invoices from largest to smallest.", "ranking", {"owed_ranking"}, set()),
    ("Top 3 debtors in Odoo", "ranking", {"owed_ranking"}, set()),
    ("List the products that sell best.", "ranking", {"grouped_sales"}, set()),
    ("Which customers in Odoo are the most overdue?", "ranking", {"owed_customers"}, set()),
    # Dates the first list did not have.
    ("How did May go for sales?", "figure", {"periods"}, set()),
    ("How were sales during the holidays?", "figure", {"periods"}, set()),
    ("What were sales on Monday?", "figure", {"periods"}, set()),
    ("How did we do last quarter?", "source_summary", {"periods"}, {"odoo", "jira"}),
    ("Summarize our sales in Egypt.", "source_summary", {"sales_scope"}, {"odoo"}),
    ("Are we meeting our 2028 sales targets?", "comparison", {"target", "periods"}, {"odoo"}),
    ("ما هي سياسة استرداد المبالغ؟", "source_summary", set(), {"odoo", "sales_reports"}),
    ("كم يوم إجازة يحصل عليه الموظف؟", "figure", {"no_figure"}, {"odoo", "sales_reports"}),
    ("ما الفواتير المتأخرة أكثر من 30 يوما في أودو؟", "source_summary", {"owed_scope"}, set()),
]  # fmt: skip


@pytest.mark.parametrize(("question", "operation", "gaps", "unread"), PROBED)
def test_the_same_causes_in_other_words(
    question: str, operation: str, gaps: set[str], unread: set[str]
) -> None:
    frame = read(question)
    assert (frame.operation, set(frame.gaps)) == (operation, gaps)
    assert not needs(frame) & unread


def test_only_what_was_asked_is_counted_or_added_up() -> None:
    for question in ("Which Odoo invoices are overdue by more than 30 days?",
                     "How many invoices do we have in Odoo?"):  # fmt: skip
        _, _, brief = answer(question, odoo(LATE), odoo="complete")
        assert "past the due date" not in said(brief) and "USD" not in said(brief)
        assert brief["missing"]
    asked = "Which customers in Odoo are the most overdue?"
    _, _, late = answer(asked, odoo(TWO), odoo="complete")
    assert "Ranked by days overdue" in said(late) and "do not name the customer" in said(late)


@pytest.mark.parametrize(
    "question",
    [
        "Which overdue Odoo invoices should we chase first this week?",
        "Give the board a short decision brief on collections using Odoo invoices.",
        "What are the unpaid invoices in Odoo?",
        "How much is still open in Odoo today?",
        "How much is open in EUR in Odoo?",
    ],
)
def test_wording_around_the_open_invoices_is_not_a_limit(question: str) -> None:
    assert read(question).gaps == ()


@pytest.mark.parametrize(
    "question",
    [
        "Should we buy the new press? Press: EUR 500,000. Spare parts: EUR 90,000.",
        "Should we open the Aswan depot? The building will cost EUR 700,000 and the racks cost "
        "EUR 210,000.",
        "Should we hire two guards? Salaries: EUR 70,000. Uniforms: EUR 1,000.",
        "Should we launch the app? Design cost EUR 90,000. Hosting cost EUR 9,000. Total cost "
        "EUR 99,000.",
        "Management wants to open the Aswan depot. Construction: EUR 700,000. Vans: EUR 90,000. "
        "What do you recommend?",
    ],
)
def test_other_ways_to_give_the_costs_of_one_step(question: str) -> None:
    _, _, draft = run(question, [BUDGET])
    assert draft.options == [] and draft.preferred is None
    assert draft.decision.action not in ("select", "compare")


# (question, operation, gaps, sources that must be read, sources that must not)
PROBED_AGAIN: list[tuple[str, str, set[str], set[str], set[str]]] = [
    ("List the overdue Odoo invoices, largest first.", "ranking", {"owed_ranking"}, {"odoo"},
     set()),
    ("Which Odoo invoices are due next week?", "source_summary", {"owed_scope"}, {"odoo"}, set()),
    ("Summarize the overdue Odoo invoices by customer.", "source_summary", {"owed_scope"},
     {"odoo"}, set()),
    ("How much is due from customers?", "figure", {"register_receivables"}, {"odoo"}, set()),
    ("How much did customers owe us at the end of Q2 2026?", "figure",
     {"register_receivables", "owed_scope"}, {"odoo"}, set()),
    ("Sales by region in Q2 2026", "source_summary", {"sales_scope"}, {"sales_reports"}, set()),
    ("Summarize our sales per customer.", "source_summary", {"sales_scope"}, {"sales_reports"},
     set()),
    ("What is our cash position?", "figure", {"cash"}, {"documents"}, {"jira", "slack", "odoo"}),
    # An order of risks is not worked out either; the risks themselves are still looked for.
    ("What are the top risks?", "ranking", {"ranking"}, {"documents", "jira", "slack"}, {"odoo"}),
    ("كم يدين لنا العملاء؟", "figure", {"register_receivables"}, {"odoo"}, set()),
    ("كم يدين لنا عميل النيل في أودو؟", "figure", {"owed_scope"}, {"odoo"}, set()),
    ("كم المبلغ المتأخر في أودو؟", "figure", {"overdue_amount"}, {"odoo"}, set()),
    ("من العملاء الأكثر تأخرا في السداد في أودو؟", "ranking", {"owed_customers"}, {"odoo"},
     set()),
    ("ما رصيدنا في البنك؟", "figure", {"cash"}, {"documents"}, {"jira", "slack", "odoo"}),
    ("اعرض الفواتير المفتوحة في أودو، الأكبر أولا", "ranking", {"owed_ranking"}, {"odoo"}, set()),
]  # fmt: skip


@pytest.mark.parametrize(("question", "operation", "gaps", "reads", "unread"), PROBED_AGAIN)
def test_the_same_causes_in_still_other_words(
    question: str, operation: str, gaps: set[str], reads: set[str], unread: set[str]
) -> None:
    frame = read(question)
    assert (frame.operation, set(frame.gaps)) == (operation, gaps)
    assert reads <= needs(frame) and not needs(frame) & unread


def issue(n: int, text: str, **facts: str) -> Item:
    item = other("jira", n, status_category="new", key=f"NT-{n}", **facts)
    item.title, item.quote = f"NT-{n}", text
    return item


def about(question: str, *items: Item) -> tuple[Any, dict[str, Any]]:
    """The brief when Jira and Slack returned these, as ``connectors`` reports them."""

    from app.consultant.findings import on_subject

    found = live.Gathered()
    found.items += items
    found.signals += [
        live.Signal(f"Close or re-plan Jira {i.title}.", "أغلق المهمة.", "rule_judgment", [i.id],
                    where="next_steps")
        for i in items
    ]  # fmt: skip
    frame = read(question)
    states: dict[str, Any] = dict.fromkeys(
        needs(frame) & {"jira", "slack", "google_docs"}, "complete"
    )
    return answer(question, on_subject(frame, found), **states)[1:]


@pytest.mark.parametrize(
    "question",
    [
        "What did we decide about the Aswan depot?",
        "Why was the Aswan depot delayed?",
        "What are the biggest risks of the Aswan depot?",
        "Summarize the discussion of the Aswan depot.",
    ],
)
def test_work_on_another_subject_is_not_the_answer(question: str) -> None:
    fit_out = issue(31, "Finish the Riyadh office fit-out", due_date="2027-03-01")
    draft, brief = about(question, fit_out)
    assert "Jira:" not in said(brief) and not draft.next_steps
    # An issue about the subject is, and only it is counted.
    draft, brief = about(question, fit_out, issue(32, "Aswan depot: get the permit"))
    assert "Jira: 1 open issue" in said(brief) and "NT-31" not in str(draft.next_steps)


def test_a_named_source_and_a_general_question_keep_every_issue() -> None:
    items = (issue(31, "Finish the Riyadh fit-out"), issue(32, "Renew the Helios contract"))
    for question in ("Summarize the latest Jira issues.", "Summarize the current situation.",
                     "How many outstanding issues are there?"):  # fmt: skip
        _, brief = about(question, *items)
        assert "Jira: 2 open issues" in said(brief)


def test_an_order_that_is_not_worked_out_orders_nothing() -> None:
    _, _, brief = answer("What should we focus on this week?", everything(), **ALL_READ)
    assert "Ranked by" not in said(brief) and "nothing is ranked" in said(brief)


@pytest.mark.parametrize(
    "gain",
    ["Expected revenue", "Extra sales", "Annual savings", "Expected profit", "Bank loan",
     "Government grant", "Expected benefit"],
)  # fmt: skip
def test_what_a_step_brings_in_is_not_a_cost_of_it(gain: str) -> None:
    _, _, draft = run(f"{STEP} Total cost: EUR 600,000. {gain}: EUR 900,000.", [BUDGET])
    assert draft.options == [] and draft.decision.action == "facts_only"
    assert "EUR 40,000 left" in draft.recommendation and gain not in draft.recommendation
    _, _, alone = run(f"{STEP} {gain}: EUR 900,000.", [BUDGET])
    assert alone.options == [] and "over the approved budget" not in alone.recommendation
    question = f"Should we expand in Cairo or in Aswan? Cairo cost: EUR 500,000. Aswan {gain}: "
    _, _, choice = run(question + "EUR 400,000.", [BUDGET])
    assert {o.name: o.cost is None for o in choice.options} == {
        "expand in Cairo": False, "in Aswan": True}  # fmt: skip


def test_offers_are_options_and_a_sentence_is_not_a_name() -> None:
    offers = "Should we buy the press? Delta offer: EUR 600,000. Orion offer: EUR 500,000."
    _, _, draft = run(offers, [BUDGET])
    assert [o.name for o in draft.options] == ["Delta offer", "Orion offer"]
    for said_so in ("It will cost EUR 700,000.", "The cost is EUR 700,000."):
        _, _, one = run(f"{STEP} {said_so}", [BUDGET])
        assert one.decision.action == "replan" and "EUR 60,000" in one.recommendation
        assert "This step is over" in one.recommendation and not one.missing


@pytest.mark.parametrize("question", ["What was our best quarter?", "Which was our worst month?"])
def test_the_best_period_is_an_order_of_sales(question: str) -> None:
    frame = read(question)
    assert (frame.operation, frame.gaps) == ("ranking", ("grouped_sales",))
    assert needs(frame) == {"sales_reports"}


def test_only_a_general_question_reads_every_source() -> None:
    for question in ("Summarize the current situation.", "What should we focus on this week?"):
        assert {"odoo", "jira", "slack"} <= needs(read(question))
    for question in ("List the open decisions.", "What was discussed about hiring?",
                     "What are the top risks?"):  # fmt: skip
        assert "odoo" not in needs(read(question)) and "jira" in needs(read(question))


def test_whether_we_can_afford_a_step_is_a_decision() -> None:
    for question in ("Can we afford three new hires?", "Can NileTech expand to Luxor?",
                     "Do we need to hire a second accountant?"):  # fmt: skip
        assert read(question).operation == "scenario"
    _, _, draft = run("Can we afford the Aswan depot? Total cost: EUR 700,000.", [BUDGET])
    assert draft.decision.action == "replan" and "EUR 60,000" in draft.recommendation
    # What can be read or counted is still a question of fact.
    assert read("Can we see the open Odoo invoices?").operation == "source_summary"
    assert read("Can we get the total sales for Q2 2026?").operation == "figure"


def test_passages_of_another_document_are_not_the_answer() -> None:
    def passage(n: int, title: str, text: str) -> Item:
        item = other("google_docs", n)
        item.title, item.quote = title, text
        return item

    question = "What did we decide about the Aswan depot?"
    riyadh = passage(41, "Riyadh expansion plan", "The board approved the phased plan.")
    _, brief = about(question, riyadh)
    assert "Google Docs:" not in said(brief) and brief["missing"]
    _, brief = about(question, riyadh, passage(42, "Aswan depot minutes", "Wait for the permit."))
    assert "Google Docs: 1 passage" in said(brief)
    _, brief = about("What do our Google Docs say about approvals?", riyadh)
    assert "Google Docs: 1 passage" in said(brief)


def test_a_quoted_budget_is_mentioned_beside_another_figure() -> None:
    question = "What is the total budget for marketing, and how much is still open in Odoo?"
    items = found_in(question, MARKETING)
    _, _, brief = answer(question, odoo(LATE), items=items, documents="complete", odoo="complete")
    assert said(brief).startswith("The budget you asked about is quoted below")
    assert "Still open in Odoo" in said(brief) and not brief["missing"]
    assert any("EUR 88,000" in f["text"] for f in brief["facts"])


def test_an_estimate_in_a_document_is_not_reported_as_absent() -> None:
    row = other("google_docs", 51)
    row.title, row.quote = "Aswan depot forecast", "Phased plan | 720,000 | first year"
    found = live.Gathered(items=[row])
    found.costs = [calc.Input("Phased plan", Decimal(720000), "money", "EUR", "e51")]
    question = "How much will the phased plan for the Aswan depot cost?"
    _, _, brief = answer(question, found, google_docs="complete")
    assert "No verified figure" not in said(brief) and not brief["missing"]
    assert "Google Docs: 1 passage" in said(brief) and brief["status"] == "conditional"
    # An estimate is not what was spent.
    _, _, spent = answer("How much did we spend on the Aswan depot?", found,
                         google_docs="complete")  # fmt: skip
    assert "No verified figure" in said(spent) and spent["missing"]
