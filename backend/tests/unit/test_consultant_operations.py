"""What a consultant question asks for, and that only a real choice is weighed as options.

The names, amounts and dates here are invented and differ from every fixture and from each
other, so the rules are shown to read the wording and not one example. "Rules only" is
``read_frame``; the "model" path merges a hostile or helpful reply into the same frame.
"""

from __future__ import annotations

import copy
import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest

from app.consultant import brief as briefs
from app.consultant import calc, render
from app.consultant import connectors as live
from app.consultant import judge as jd
from app.consultant.decide import Draft, SalesFact, decide
from app.consultant.evidence import Item, from_passages, prices_subject, reconcile
from app.consultant.schemas import SOURCE_KEYS, Brief, ConsultantInput
from app.consultant.understand import Frame, clarification, merge_model_frame, read_frame

TODAY = date(2027, 3, 15)
NOW = datetime(2027, 3, 15, 9, 0, tzinfo=UTC)
EVERY = [*SOURCE_KEYS, *live.CONNECTOR_KEYS]
FACTUAL = {"figure", "ranking", "comparison", "explanation", "source_summary"}


def read(question: str, *, wrote: str = "", **extra: Any) -> Frame:
    """``wrote``: the Arabic question that ``question`` is the English reading of."""

    given = ConsultantInput.model_validate({"sources": EVERY, **extra})
    return read_frame(question, given, typed=wrote)


def reply(*alternatives: str, **more: Any) -> dict[str, Any]:
    base = {"objective": None, "alternatives": list(alternatives)}
    return {**base, "constraints": [], "searches": [], **more}


def options(question: str) -> list[str]:
    return list(read(question).alternatives)


# -- no fabricated options ----------------------------------------------------------------------

NO_CHOICE = [
    # A trailing request, a reason or a second question is not an option.
    "Based on our sales, which four clients should management look at first, and why?",
    "Should we contact the clients with unpaid Odoo invoices, and who first?",
    "Should we chase late payers, and how, and when?",
    "Should we delay the launch because of cost or registration problems?",
    "Should we open the Aswan branch given the approved budget and risks?",
    # Dates, amounts, quantities and a bare negation are not options either.
    "Should we expand in May or August?",
    "Should we spend USD 7,000 or USD 9,000 on the fair?",
    "Should we hire three or four engineers?",
    "Should we renew the lease or not?",
    "Should we renew or not renew the Vega agreement?",
    "Should we accept orders with or without a deposit?",
    "Should we fund the rebranding or risk losing the market?",
    # Facts, summaries and policy questions have none.
    "What is the total outstanding amount in Odoo right now?",
    "What share of the invoiced EUR amount in Odoo is still unpaid?",
    "Did sales grow from Q3 2025 to Q4 2025, and what should we do next?",
    "What did Slack say about Alexandria?",
    "What are the open Jira issues we should worry about?",
    "Should we approve a request to travel in business class?",
    "Should we invest EUR 320,000 in packaging next quarter?",
    "Should we hire three designers?",
]


@pytest.mark.parametrize("question", NO_CHOICE)
def test_rules_read_no_option_where_none_is_offered(question: str) -> None:
    assert options(question) == []


@pytest.mark.parametrize("question", NO_CHOICE)
def test_the_model_cannot_add_options_where_none_is_offered(question: str) -> None:
    frame = read(question)
    head = question.rstrip("?").split(",")[0]
    merged, dropped = merge_model_frame(
        frame,
        reply(head, "Do not do it", "Postpone the decision", "And why"),
    )
    assert merged.alternatives == ()
    assert dropped.count("alternative") == 4
    assert (merged.operation, merged.also, merged.evidence, merged.needs, merged.budgeted) == (
        frame.operation, frame.also, frame.evidence, frame.needs, frame.budgeted,
    )  # fmt: skip


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        ("Should we hire now or postpone recruitment?", ["hire now", "postpone recruitment"]),
        (
            "Should we lease the vans, buy them or keep the courier, and why?",
            ["lease the vans", "buy them", "keep the courier"],
        ),
        (
            "Should Meridian open in Tunis, given the risks, or wait?",
            ["open in Tunis", "wait"],
        ),
        ("Should we expand in Giza, our largest market, or wait?", ["expand in Giza", "wait"]),
        (
            "Which is riskier for us: the Orion or the Vega agreement?",
            ["Orion agreement", "Vega agreement"],
        ),
        ("Is the Orion or the Vega supplier cheaper?", ["Orion supplier", "Vega supplier"]),
        ("Is it better to repair the press or to replace it?", ["repair the press", "replace it"]),
        (
            "Help us decide between a local supplier and an overseas supplier.",
            ["local supplier", "overseas supplier"],
        ),
        ("هل نستأجر المخزن أم نشتريه؟", ["نستأجر المخزن", "نشتريه"]),
    ],
)
def test_a_real_choice_keeps_its_options(question: str, expected: list[str]) -> None:
    frame = read(question)
    assert list(frame.alternatives) == expected
    assert frame.operation == "choice"
    # The model cannot replace or extend what the question states.
    merged, _ = merge_model_frame(frame, reply("Do something else", "Do nothing"))
    assert list(merged.alternatives) == expected


def test_the_model_may_only_name_options_in_the_questions_own_words() -> None:
    question = "Which option suits the depot: automated picking, or a second evening shift?"
    frame = read_frame(question.replace(":", " -").replace(", or", " and"), None)
    assert (frame.operation, frame.clear, frame.alternatives) == ("choice", False, ())
    good, _ = merge_model_frame(frame, reply("Automated picking", "Second evening shift"))
    assert good.alternatives == ("Automated picking", "Second evening shift")
    for bad in (
        ("Automated picking", "Outsource the depot"),  # one is not in the question
        ("Automated picking", "No automated picking"),  # only a negation of the first
        ("Automated picking", "automated picking"),  # the same option twice
        ("Automated picking",),  # one option is no choice
        ("Automated picking for USD 5", "Second evening shift"),  # carries an amount
    ):
        merged, dropped = merge_model_frame(frame, reply(*bad))
        assert merged.alternatives == (), bad
        assert "alternative" in dropped
    # An operation is not part of the reply: the whole reply is refused.
    same, why = merge_model_frame(frame, reply("Automated picking", operation="figure"))
    assert same == frame and why


def test_structured_alternatives_are_kept_as_typed() -> None:
    typed = ["Hire two now", "Hire two in Q3 2027", "Do not hire"]
    frame = read("Should we hire two account executives?", alternatives=typed)
    assert list(frame.alternatives) == typed
    assert (frame.operation, frame.budgeted) == ("choice", True)
    merged, _ = merge_model_frame(frame, reply("Something else", "Another thing"))
    assert list(merged.alternatives) == typed


# -- the ten variants --------------------------------------------------------------------------

LIVE = set(live.CONNECTOR_KEYS)
# (question, operation, secondary requests, sources needed apart from the approved web query)
VARIANTS: list[tuple[str, str, set[str], set[str]]] = [
    ("Which accounts deserve attention, and why?", "ranking", {"explanation"}, {"sales_reports"}),
    ("How much remains unpaid?", "figure", set(), {"odoo", "sales_reports"}),
    ("Should we hire now or postpone recruitment?", "choice", set(), {"documents", *LIVE}),
    ("Compare January with March.", "comparison", set(), {"sales_reports"}),
    ("Is a five-day remote schedule allowed?", "policy_check", set(), {"policies", "documents"}),
    ("Summarize the latest Jira issues.", "source_summary", set(), {"jira"}),
    (
        "Who should we call first about late payments?",
        "ranking",
        set(),
        {"odoo", "sales_reports"},
    ),
    ("ما إجمالي المبالغ غير المسددة؟", "figure", set(), {"odoo", "sales_reports"}),
    ("هل نختار التوسع أم نؤجل المشروع؟", "choice", set(), {"documents", *LIVE}),
    ("ما أهم ثلاثة منتجات لدينا ولماذا؟", "ranking", {"explanation"}, {"sales_reports"}),
]
# The Arabic questions as the server reads them, translated to English first.
TRANSLATED: list[tuple[str, str, set[str], set[str]]] = [
    ("What is the total of the unpaid amounts?", "figure", set(), {"odoo", "sales_reports"}),
    ("Should we choose expansion or postpone the project?", "choice", set(), {"documents", *LIVE}),
    ("What are our top three products, and why?", "ranking", {"explanation"}, {"sales_reports"}),
]


@pytest.mark.parametrize(("question", "operation", "also", "sources"), VARIANTS + TRANSLATED)
def test_the_ten_variants(question: str, operation: str, also: set[str], sources: set[str]) -> None:
    frame = read(question)
    merged, _ = merge_model_frame(frame, reply("Do it", "Do not do it", "Approve a budget"))
    for f in (frame, merged):
        assert f.operation == operation
        assert set(f.also) == also
        assert set(f.evidence) - {"web_search"} == sources - {"web_search"}
        assert clarification(f) is None
        assert f.clear
        assert len(f.alternatives) == (2 if operation == "choice" else 0)
        if operation != "choice":
            assert not f.budgeted and not any("budget" in n or "cost" in n for n in f.needs)


@pytest.mark.parametrize(
    ("question", "operation", "also"),
    [
        # The audited shapes with other names, figures and dates.
        ("Based on our sales, which four clients should we focus on first, and why?",
         "ranking", {"explanation"}),
        ("Should we chase the clients who have unpaid Odoo invoices, and who first?",
         "ranking", {"advice"}),
        ("What is the total outstanding amount in Odoo today?", "figure", set()),
        ("Is our Odoo revenue the same as the money received?", "comparison", set()),
        ("What percentage of the invoiced EUR amount in Odoo is unpaid?", "figure", set()),
        ("Should we give Larkspur Ltd a 45-day payment extension? Consider our policies.",
         "policy_check", {"advice"}),
        ("Should we go ahead with the Aswan depot given the approved budget and risks?",
         "scenario", set()),
        ("Did sales grow from Q3 2025 to Q4 2025, and what should we do next?",
         "comparison", {"advice"}),
        ("Why did our sales fall in October 2025?", "explanation", {"comparison"}),
        ("Should we invest EUR 320,000 in packaging next quarter?", "scenario", set()),
        ("Which market should we prioritise in 2028?", "ranking", set()),
        ("What are the most important overdue invoices in Odoo and what should we do?",
         "ranking", {"advice"}),
        ("Are we meeting our 2025 sales targets?", "comparison", set()),
        ("Give the board a short decision brief on collections using Odoo invoices.",
         "source_summary", set()),
        ("What did Slack say about Alexandria?", "source_summary", set()),
        ("Should we stop selling the least successful product?", "ranking", {"advice"}),
        ("Should we approve a request to work from home four days a week?",
         "policy_check", {"advice"}),
        # Near misses.
        ("How did sales change in the first quarter of 2026?", "comparison", set()),
        ("Did at least six customers pay late?", "source_summary", set()),
        ("Should we launch our most ambitious product in 2028?", "scenario", {"ranking"}),
        ("Why was the Aswan launch delayed?", "explanation", set()),
        ("What does the travel policy say about hotels?", "source_summary", {"policy_check"}),
        ("What if hiring costs increase by 12%?", "scenario", set()),
        ("Can employees work remotely from abroad?", "policy_check", set()),
        ("لماذا انخفضت المبيعات في أغسطس؟", "explanation", {"comparison"}),
        ("هل العمل عن بعد خمسة أيام مسموح؟", "policy_check", set()),
        ("لخص آخر المشكلات المفتوحة في جيرا", "source_summary", set()),
        ("بمن نتصل أولاً بخصوص المدفوعات المتأخرة؟", "ranking", set()),
    ],
)  # fmt: skip
def test_operation_and_secondary_requests(question: str, operation: str, also: set[str]) -> None:
    frame = read(question)
    assert (frame.operation, set(frame.also)) == (operation, also)


@pytest.mark.parametrize("question", ["help", "Should we do it?", "Aswan depot", "مساعدة"])
def test_no_subject_or_no_request_is_clarified(question: str) -> None:
    frame = read(question)
    assert frame.operation == "clarify"
    assert clarification(frame)


def test_the_business_category_is_kept_apart_from_the_operation() -> None:
    a = read("How did net sales change from Q3 2025 to Q4 2025?")
    b = read("Should we offer a 12% discount on a one-year contract?")
    c = read("What is the approved budget for the Aswan depot?")
    assert (a.decision_type, a.operation) == ("historical", "comparison")
    assert (b.decision_type, b.operation) == ("policy", "policy_check")
    assert (c.decision_type, c.operation, c.budgeted) == ("financial", "figure", False)


# -- decisions keep their requirements -----------------------------------------------------------


def doc(text: str, title: str, doc_id: str = "d1") -> dict[str, Any]:
    return {
        "span_text": text, "title": title, "document_id": doc_id, "version": 1, "generation": 1,
        "point_id": "p1", "char_start": 0, "char_end": len(text), "text_sha256": "0" * 64,
    }  # fmt: skip


def run(
    question: str, docs: list[dict[str, Any]], *, policy: bool = False, **extra: Any
) -> tuple[Frame, list[Item], Draft]:
    frame = read(question, **extra)
    items = from_passages(docs, list(frame.topics), start=1, now=NOW, policy_epoch=1, policy=policy)
    asked = {a.currency for a in frame.money_assumptions() if a.currency}
    return frame, items, decide(frame, items, reconcile(items, TODAY, asked), [], TODAY)


BUDGET = doc(
    "# Aswan depot\n\n**Status:** Approved by the board on 1 February 2027\n"
    "**Budget:** EUR 640,000 for the Aswan depot\n",
    "Aswan depot decision",
)


def test_an_investment_still_needs_its_evidence() -> None:
    frame, _, draft = run("Should we invest EUR 320,000 in packaging next quarter?", [])
    assert draft.decision.status == "insufficient_evidence"
    for need in ("expected revenue", "total costs", "market demand", "available budget"):
        assert need in draft.missing
    assert draft.options == [] and frame.budgeted
    assert "Do not commit yet" in draft.recommendation


def test_a_costed_choice_is_still_checked_against_the_budget() -> None:
    _, _, draft = run(
        "Should we open the Aswan depot now or lease a site? Aswan depot: EUR 700,000. "
        "Lease: EUR 210,000.",
        [BUDGET],
    )
    assert [o.name for o in draft.options] == ["open the Aswan depot now", "lease a site"]
    assert (draft.decision.action, draft.preferred) == ("select", "lease a site")


def test_a_rate_is_not_an_option() -> None:
    typed = ["Hire three now", "Do not hire"]
    rate = {"label": "Cost per designer per year", "value": "62000", "currency": "EUR"}
    # Not even when the option shares its words: three hires cost more than one.
    for alternatives in (typed, ["Hire three designers now", "Do not hire"], []):
        _, _, draft = run(
            "Should we hire three designers?", [], alternatives=alternatives, assumptions=[rate]
        )
        assert [o.name for o in draft.options] == alternatives
        assert all(o.cost is None for o in draft.options)
        assert any("Cost per designer per year" in s.text for s in draft.risks)


def test_a_figure_prices_the_option_it_means_and_adds_none() -> None:
    ask = (
        "Should we proceed with Aswan as planned, phase the opening, or delay? Full plan: EUR "
        "700,000. Phased plan: EUR 610,000."
    )
    expected = {
        "proceed with Aswan as planned": "700000", "phase the opening": "610000", "delay": None,
    }  # fmt: skip
    _, _, draft = run(ask, [BUDGET])
    assert {o.name: str(o.cost.value) if o.cost else None for o in draft.options} == expected
    assert {"60000.00", "30000.00"} <= {str(c.as_dict()["result"]) for c in draft.calculations}
    # A figure that names no option adds none. It may come on top of either plan, so the
    # cheaper one is no longer shown to fit; the dearer one is over the budget regardless.
    _, _, more = run(f"{ask} Office lease: EUR 9,000.", [BUDGET])
    assert {o.name: str(o.cost.value) if o.cost else None for o in more.options} == expected
    assert [o.feasibility for o in more.options] == ["infeasible", "unknown", "unknown"]
    assert "30000.00" not in {str(c.as_dict()["result"]) for c in more.calculations}


@pytest.mark.parametrize(
    ("title", "question", "same"),
    [
        ("Aswan depot forecast", "Should we go ahead with the Aswan depot?", True),
        ("Packaging campaign costs", "Should we invest EUR 320,000 in packaging?", True),
        ("Marketing plan costs 2028", "Should we invest EUR 9,000 in marketing?", True),
        ("Aswan depot forecast", "Should we invest EUR 320,000 in packaging?", False),
        ("Aswan depot launch budget", "Should we approve the budget for the Giza launch?", False),
        ("Hiring plan and cost estimate", "Should we phase hiring or delay the project?", False),
        ("Meridian budget 2028", "Should Meridian approve the Giza budget?", False),
    ],
)
def test_a_cost_table_prices_only_its_own_subject(title: str, question: str, same: bool) -> None:
    topics = list(read(question).topics)
    assert prices_subject(title, topics, {"Meridian"}) is same


def test_a_choice_that_commits_no_money_asks_for_no_budget() -> None:
    _, _, draft = run(
        "Which is riskier for us: the Orion or the Vega agreement?",
        [doc("# Orion agreement\n\nNotice: 30 days for the Orion agreement.\n", "Orion agreement"),
         BUDGET],
    )  # fmt: skip
    text = json.dumps([draft.missing, draft.recommendation, [t.text for t in draft.risks]])
    assert "budget" not in text.lower() and "cost" not in text.lower()
    assert draft.missing == ["evidence about “Vega agreement”"]
    assert all(o.feasibility == "unknown" and not o.tradeoffs for o in draft.options)


TIERS = doc(
    "# Discount policy\n\n**Effective:** 1 January 2027\n\n| Discount | Approver |\n|---|---|\n"
    "| Up to 8% | account executive |\n| Above 8% up to 18% | Regional director |\n"
    "| Above 18% | Not permitted |\n",
    "Sales Discount Approval Policy",
)


def test_discount_tiers_still_decide() -> None:
    _, _, ok = run("Can we offer a 15% discount on a one-year contract?", [TIERS], policy=True)
    _, _, no = run("Can we offer a 22% discount on a one-year contract?", [TIERS], policy=True)
    assert (ok.decision.action, ok.decision.policy_who) == ("seek_approval", "Regional director")
    assert no.decision.action == "not_permitted"
    assert ok.decision.leads == ()


def test_a_policy_without_a_fixed_reading_is_unresolved_not_absent() -> None:
    rule = doc("# Remote work policy\n\nMax remote days per week: 3\n", "Remote Work Policy")
    question = "Should we approve a request to work remotely four days a week?"
    _, _, found = run(question, [rule], policy=True)
    assert (found.decision.status, found.decision.action) == ("conditional", "facts_only")
    assert found.recommendation.startswith("Unresolved: the policy text found")
    assert "the company policy that applies to this decision" not in found.missing
    _, _, absent = run(question, [], policy=True)
    assert (absent.decision.status, absent.decision.action) == ("insufficient_evidence", "gather")
    assert "no applicable policy was found" in absent.recommendation
    assert "commit" not in found.recommendation + absent.recommendation


# -- factual briefs -----------------------------------------------------------------------------


def invoice(n: int, record: str, open_: str, cur: str, due: date | None) -> Item:
    facts = {"document": "customer_invoice", "record": record, "amount_residual": open_,
             "currency": cur}  # fmt: skip
    if due:
        facts["due_date"] = due.isoformat()
    return Item(id=f"e{n}", source_type="odoo", title=record, quote=record, shown=record,
                facts=facts, verification="provider_record")  # fmt: skip


def odoo(rows: list[tuple[str, str, str, int | None]]) -> live.Gathered:
    """(record, open amount, currency, days overdue) of posted invoices, as ``_odoo`` leaves
    them: a total per currency and the days past due of the longest overdue."""

    out = live.Gathered(odoo_scope="invoices", decision=False)
    for n, (record, open_, cur, late) in enumerate(rows, start=1):
        due = TODAY - timedelta(days=late) if late is not None else None
        out.items.append(invoice(n, record, open_, cur, due))
    k = 0
    for cur in sorted({r[2] for r in rows}):
        parts = tuple(
            calc.Input(i.title, Decimal(i.facts["amount_residual"]), "money", cur, i.id)
            for i in out.items
            if i.facts["currency"] == cur and Decimal(i.facts["amount_residual"]) > 0
        )
        if parts:
            k += 1
            out.calculations.append(calc.total(f"k{k}", parts, f"Open ({cur})", f"مفتوح ({cur})"))
    late_items = [i for i in out.items if i.facts.get("due_date", "9") < TODAY.isoformat()]
    for i in sorted(late_items, key=lambda i: i.facts["due_date"])[:3]:
        k += 1
        due = date.fromisoformat(i.facts["due_date"])
        out.calculations.append(calc.days_past(f"k{k}", due, TODAY, i.title, i.title, i.id))
    return out


def answer(
    question: str,
    external: live.Gathered | None = None,
    sales: list[SalesFact] | None = None,
    *,
    sources: list[str] | None = None,
    language: str = "en",
    items: list[Item] | None = None,
    **coverage: str,
) -> tuple[Frame, Draft, dict[str, Any]]:
    from app.consultant.findings import conclude

    frame = read(question, sources=sources or EVERY)
    external = external or live.Gathered()
    sales = sales or []
    draft = decide(frame, items or [], [], sales, TODAY)
    live.apply(draft, external)
    if sales and len(sales[0].values) == 2:
        (p1, (a, cur)), (p2, (b, _)) = sales[0].values.items()
        draft.calculations.append(calc.percent_change(
            f"k{len(draft.calculations) + 1}", calc.Input(p1, a, "money", cur, "e1"),
            calc.Input(p2, b, "money", cur, "e1"), f"Net sales change from {p1} to {p2}"))  # fmt: skip
    conclude(draft, frame, sales, external, coverage, TODAY)
    made = briefs.compose(
        frame=frame, items=items or [], sales=sales,
        sql=[briefs.SqlEvidence("e1", "x", s.text, NOW.isoformat(), "ok") for s in sales[:1]],
        draft=draft, judgment=None, conflicts=[], coverage=coverage, as_of=TODAY.isoformat(),
        now=NOW.isoformat(), language=language, external=external.items,
        odoo_scope=external.odoo_scope,
    )  # fmt: skip
    return frame, draft, made.brief


def test_a_total_leads_with_its_value_and_keeps_currencies_apart() -> None:
    found = odoo([("INV/7", "1310.50", "USD", None), ("INV/8", "90", "USD", 4),
                  ("INV/9", "415", "EUR", 2)])  # fmt: skip
    _, draft, brief = answer("What is the total outstanding amount in Odoo?", found,
                             odoo="complete")  # fmt: skip
    text = brief["recommendation"]["text"]
    assert "EUR 415 on 1 invoice and USD 1,400.50 on 2 invoices" in text
    assert "not added together" in text and "commit" not in text.lower()
    assert (brief["status"], brief["recommendation"]["action"]) == ("conditional", "facts_only")
    assert brief["options"] == [] and brief["constraints"] == [] and brief["missing"] == []
    assert set(brief["recommendation"]["basis"]) >= {"e1", "e2", "e3"}
    assert brief["operation"] == "figure" and draft.budget is None


def test_overdue_invoices_are_ordered_by_days_overdue() -> None:
    found = odoo([("INV/3", "5000", "USD", 6), ("INV/4", "10", "EUR", 41),
                  ("INV/5", "70", "USD", None), ("INV/6", "80", "USD", 17),
                  ("INV/2", "900", "USD", 1)])  # fmt: skip
    _, _, brief = answer("Who should we call first about late payments in Odoo?", found,
                         odoo="complete")  # fmt: skip
    text = brief["recommendation"]["text"]
    assert "longest first: INV/4 (41 days), INV/6 (17 days) and INV/3 (6 days)." in text
    assert "4 invoices are overdue in all" in text
    assert brief["next_steps"][0]["text"].startswith("Start with invoice INV/4")


def test_a_part_read_states_no_total_and_no_order() -> None:
    found = odoo([("INV/3", "5000", "USD", 6)])
    found.calculations = [c for c in found.calculations if c.kind != "total"]
    for question in ("How much is unpaid in Odoo?", "Who should we call first about late Odoo "
                     "payments?"):  # fmt: skip
        _, _, brief = answer(question, found, odoo="partial")
        text = brief["recommendation"]["text"]
        assert "only part of the records" in text and "Ranked" not in text


@pytest.mark.parametrize(
    ("question", "gap"),
    [
        ("What percentage of the invoiced USD amount in Odoo is unpaid?", "percentage"),
        ("Is our Odoo revenue the same as the money received?", "settled totals"),
    ],
)
def test_what_is_not_calculated_yet_is_said(question: str, gap: str) -> None:
    _, _, brief = answer(question, odoo([("INV/1", "33", "USD", None)]), odoo="complete")
    text = brief["recommendation"]["text"]
    assert gap in text and "not calculated in decision briefs yet" in text
    assert "USD 33 on 1 invoice" in text
    assert any("not calculated" in m for m in brief["missing"])


LATE = [("INV/3", "5000", "USD", 6), ("INV/4", "10", "EUR", 41), ("INV/5", "70", "USD", None)]


@pytest.mark.parametrize(
    ("question", "said", "never"),
    [
        ("How many Odoo invoices are overdue?", "2 customer invoices in Odoo are past the", "INV/"),
        # The open amount is not the overdue amount, and an order is not an invoice.
        ("What is the overdue balance in Odoo?", "includes invoices that are not due", "INV/"),
        ("How many orders were cancelled in Odoo?", "Sales orders in Odoo are not counted", "USD"),
        ("What is the total of the confirmed Odoo sales orders?", "not counted, added up", "EUR"),
    ],
)
def test_the_lead_answers_the_question_or_says_it_does_not(
    question: str, said: str, never: str
) -> None:
    _, _, brief = answer(question, odoo(LATE), odoo="complete")
    assert said in brief["recommendation"]["text"]
    assert never not in brief["recommendation"]["text"]


def other(source: str, n: int, **facts: str) -> Item:
    return Item(id=f"e{n}", source_type=source, title=f"{source} {n}", quote="x", shown="x",
                facts=dict(facts), verification="provider_record")  # fmt: skip


def test_counts_of_live_sources_belong_to_the_source_asked_about() -> None:
    items = [
        other("jira", 1, status_category="new"),
        other("jira", 2, status_category="indeterminate", due_date="2027-03-01"),
        other("jira", 3, status_category="done", due_date="2027-01-01"),
        other("slack", 4),
    ]
    found = live.Gathered(items=items, decision=False)
    _, _, one = answer("How many Jira issues are open?", found, jira="complete")
    assert one["recommendation"]["text"].startswith("Jira: 2 open issues")
    assert "1 is past the due date" in one["recommendation"]["text"]
    # A figure looked for everywhere is not answered with what else was read on the way.
    _, _, none = answer("What is the approved budget for the Aswan depot?", found,
                        jira="complete", slack="complete", documents="none")  # fmt: skip
    text = none["recommendation"]["text"]
    assert "Jira:" not in text and "Slack:" not in text


def test_a_sales_ranking_is_not_replaced_by_something_else() -> None:
    frame, _, brief = answer("Which accounts deserve attention, and why?",
                             sales_reports="unavailable")  # fmt: skip
    assert frame.gaps == ("grouped_sales",)
    assert brief["status"] == "insufficient_evidence"
    assert "cannot rank customers, products or regions" in brief["recommendation"]["text"]
    assert brief["options"] == [] and "budget" not in json.dumps(brief).lower()


@pytest.mark.parametrize(
    ("state", "sources", "said"),
    [
        ("unavailable", EVERY, "Slack could not be read for this question"),
        ("none", EVERY, "No match for this was found in Slack"),
        ("not_requested", ["documents"], "names Slack, which is not among the sources selected"),
    ],
)
def test_the_state_of_a_named_source_is_said(state: str, sources: list[str], said: str) -> None:
    _, _, brief = answer("What did Slack say about Alexandria?", sources=sources, slack=state)
    assert said in brief["recommendation"]["text"]
    assert brief["status"] == "insufficient_evidence"
    assert "budget" not in json.dumps(brief).lower()


Q3, Q4 = "Q3 2025", "Q4 2025"


def sales_of(a: str, b: str) -> list[SalesFact]:
    values: dict[str, tuple[Decimal, str | None]] = {
        Q3: (Decimal(a), "EUR"), Q4: (Decimal(b), "EUR")}  # fmt: skip
    return [SalesFact(f"Net sales were EUR {a} in {Q3} and EUR {b} in {Q4}.", "e1", values)]


@pytest.mark.parametrize(
    ("a", "b", "said"),
    [
        ("800", "1000", "Net sales rose by 25%, from EUR 800 in Q3 2025 to EUR 1,000 in Q4 2025."),
        ("1000", "800", "Net sales fell by 20%, from EUR 1,000 in Q3 2025 to EUR 800 in Q4 2025."),
        ("800", "800", "Net sales did not change, from EUR 800"),
    ],
)
def test_a_change_leads_with_both_sides(a: str, b: str, said: str) -> None:
    question = f"Compare {Q3} with {Q4} sales, and what should we do next?"
    _, _, brief = answer(question, sales=sales_of(a, b), sales_reports="complete")
    text = brief["recommendation"]["text"]
    assert text.startswith(said) and "not why" in text
    assert brief["recommendation"]["action"] == "investigate"
    assert any("causes" in m for m in brief["missing"])
    _, _, plain = answer(f"Compare {Q3} with {Q4} sales.", sales=sales_of(a, b),
                         sales_reports="complete")  # fmt: skip
    assert plain["recommendation"]["action"] == "facts_only"


@pytest.mark.parametrize(
    "question",
    [
        "Compare January with March.",
        "Did sales grow from Q3 2025 to Q4 2025?",
        "How did sales change in October 2025?",
    ],
)
def test_dates_that_cannot_be_read_as_asked_are_never_replaced(question: str) -> None:
    frame, _, brief = answer(question, sales_reports="unavailable")
    assert "periods" in frame.gaps
    assert "no other period was used in their place" in brief["recommendation"]["text"]
    assert brief["status"] == "insufficient_evidence"


def test_every_factual_headline_avoids_commitment_in_both_languages() -> None:
    for question, *_ in VARIANTS + TRANSLATED:
        if read(question).operation not in FACTUAL:
            continue
        _, draft, brief = answer(question, language="ar")
        en, ar = draft.recommendation, brief["arabic"]["recommendation/text"]
        assert "commit" not in en.lower() and "budget" not in en.lower()
        assert ar == render.headline(draft.decision, "ar") and "لا تلتزم" not in ar
        assert len(draft.decision.leads) >= 1


# -- the brief is still bound to the decision ------------------------------------------------------


def test_a_brief_that_changes_the_answer_is_refused() -> None:
    found = odoo([("INV/7", "1310.50", "USD", None)])
    _, draft, brief = answer("What is the total outstanding amount in Odoo?", found,
                             odoo="complete")  # fmt: skip
    briefs.check_brief(brief, draft)
    changes: list[tuple[list[Any], Any]] = [
        (["operation"], "choice"),
        (["recommendation", "basis"], ["e1"]),
        (["recommendation", "text"], "Still open in Odoo: USD 9,999."),
        (["options"], [{"name": "Do it", "feasible": None, "feasibility": "unknown"}]),
    ]
    for where, value in changes:
        bad = copy.deepcopy(brief)
        node = bad
        for part in where[:-1]:
            node = node[part]
        node[where[-1]] = value
        with pytest.raises(briefs.BriefInconsistent):
            briefs.check_brief(bad, draft)


def test_a_lead_can_only_state_an_amount_the_brief_shows() -> None:
    from dataclasses import replace

    found = odoo([("INV/7", "1310.50", "USD", None)])
    _, draft, brief = answer("What is the total outstanding amount in Odoo?", found,
                             odoo="complete")  # fmt: skip
    draft.decision = replace(draft.decision, leads=(("Open: USD 77.", "مفتوح: USD 77."),))
    bad = copy.deepcopy(brief)
    bad["recommendation"]["text"] = draft.recommendation
    with pytest.raises(briefs.BriefInconsistent, match="USD 77"):
        briefs.check_brief(bad, draft)


def test_briefs_published_before_operations_still_parse() -> None:
    old: dict[str, Any] = {
        "status": "insufficient_evidence", "objective": "What is open?",
        "decision_type": "strategic", "as_of": "2026-12-01", "language": "en",
        "recommendation": {"text": "Do not commit yet.", "kind": "rule_judgment",
                           "action": "gather", "basis": [], "preferred_option": None},
        "clarification": None, "facts": [], "options": [], "calculations": [],
        "financial_impact": [], "constraints": [], "scenarios": [], "risks": [],
        "counterarguments": [], "assumptions": [], "missing": [], "next_steps": [],
        "reconsider_if": [], "conflicts": [], "coverage": [], "evidence": [],
        "authored_by": "rules", "arabic": None,
    }  # fmt: skip
    parsed = Brief.model_validate(old)
    assert (parsed.operation, parsed.also) == (None, [])


def test_the_judge_cannot_change_the_answer_or_talk_of_options() -> None:
    frame, draft, _ = answer(f"Why did sales change between {Q3} and {Q4}? Compare {Q3}, {Q4}.",
                             sales=sales_of("800", "1000"), sales_reports="complete")  # fmt: skip
    before = copy.deepcopy(draft)
    for key in ("operation", "status", "recommendation", "basis"):
        judged, _ = jd.check_explanation(json.dumps({key: "choice"}), frame, [], draft)
        assert judged is None
    said = {
        "points": [{"option": "Expand", "aspect": "advantage", "text": "It helps the team.",
                    "evidence_ids": []}],
        "risks": [{"text": "One option is to wait for the audit.", "evidence_ids": []},
                  {"text": "The pattern may be seasonal.", "evidence_ids": []}],
        "counterarguments": [], "next_steps": [],
    }  # fmt: skip
    judged, dropped = jd.check_explanation(json.dumps(said), frame, [], draft)
    assert judged is not None
    assert [s.text for s in judged.statements()] == ["The pattern may be seasonal."]
    assert len(dropped) == 2
    assert draft == before


@pytest.mark.parametrize(
    ("question", "worth"),
    [
        ("What is the total outstanding amount in Odoo?", False),
        ("Which Odoo invoices are the longest overdue, and what should we do?", True),
        ("Should we hire now or postpone recruitment?", True),
    ],
)
def test_the_model_explains_only_when_there_is_something_to_explain(
    question: str, worth: bool
) -> None:
    frame, draft, _ = answer(question, odoo([("INV/1", "33", "USD", 3)]), odoo="complete")
    assert jd.worth_explaining(frame, draft) is worth
