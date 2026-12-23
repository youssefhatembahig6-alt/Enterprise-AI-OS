"""Two rules about the costs an employee gives (Codex review 3 of BUG-004).

* A total holds only while nothing else that was given contradicts it. A disputed total shows
  nothing: the figures are named, the right one is asked for, and no preference, saving,
  remaining budget or scenario is worked out from it.
* The name of a cost becomes an option only when something shows that it competes with another.
  Asking which plan to choose does not; an unknown name stays a cost.

Every case is composed, checked and read in English and Arabic, with and without a connected
forecast. Fictional names and figures."""

from __future__ import annotations

import random
from decimal import Decimal
from typing import Any

import pytest

from app.consultant import brief as briefs
from app.consultant import calc, render
from app.consultant.brief import own_names
from app.consultant.decide import Draft, decide
from app.consultant.docs import _estimates
from app.consultant.evidence import Item, from_passages, reconcile
from app.consultant.understand import Frame, clarification, merge_model_frame
from tests.unit.test_consultant_costs import CHOICE, CHOICE_AR, PLANS, STEP, STEP_AR, Rows, typed
from tests.unit.test_consultant_operations import BUDGET, NOW, TODAY, read, reply

WHICH = "Which Aswan depot plan should we choose?"
WHICH_FITS = "Which Aswan depot plan should we choose within the approved budget?"
WHICH_AR = "أي خطة لمستودع أسوان يجب أن نختار؟"
Case = tuple[str, dict[str, Any]]


def weigh(question: str, *rows: tuple[str, str], says: tuple[str, ...] = (), budget: bool = True,
          explicit: bool = True, **extra: Any) -> tuple[Frame, Draft, dict[str, Any]]:  # fmt: skip
    """The decision and its brief as published. ``rows``: the plans of a connected forecast.
    ``says``: options that a model's reply puts forward. ``explicit``: the forecast calls its plans
    options, and does not only give what each costs."""

    frame = read(question, **extra)
    if says:
        frame, _ = merge_model_frame(frame, reply(*says))
    items = from_passages([BUDGET] if budget else [], ["aswan", "depot"], start=1, now=NOW,
                          policy_epoch=1, policy=False)  # fmt: skip
    costs: list[calc.Input] = []
    for n, (label, value) in enumerate(rows, start=len(items) + 1):
        shown = f"{label} | {int(value):,}"
        items.append(Item(f"e{n}", "google_docs", "Forecast", shown, shown,
                          retrieved_at=NOW.isoformat()))  # fmt: skip
        costs.append(calc.Estimate(label, Decimal(value), "money", "EUR", f"e{n}",
                                   explicit=explicit))  # fmt: skip
    asked = {a.currency for a in frame.money_assumptions() if a.currency}
    draft = decide(frame, items, reconcile(items, TODAY, asked), [], TODAY, costs)
    composed = briefs.compose(
        frame=frame, items=items, sales=[], sql=[], draft=draft, judgment=None, conflicts=[],
        coverage={"documents": "complete"}, as_of="2027-03-15", now=NOW.isoformat(),
        language="en",
    )  # fmt: skip
    nothing_disappears(frame, draft, composed.brief)
    return frame, draft, {**composed.brief, "ar": render.headline(draft.decision, "ar")}


def nothing_disappears(frame: Frame, draft: Draft, brief: dict[str, Any]) -> None:
    """What holds for every brief: each supplied amount stays visible, and what is preferred is
    one of its options, fits, and is worked out from its own complete cost."""

    risks = " ".join(r["text"] for r in brief["risks"])
    for a in frame.money_assumptions():
        assert a.label in risks and calc.show(a.value, "money", a.currency) in risks
    for o in draft.options:
        if o.feasibility == "feasible":
            assert o.complete and o.cost is not None and o.reason_calc
        else:
            assert not o.preferred
        if o.feasibility == "unknown":
            used = [c for c in draft.calculations for i in c.inputs if o.cost and i == o.cost]
            assert not used, "a cost that is not established is used in a calculation"


def costs(draft: Draft) -> dict[str, str]:
    return {o.name: o.feasibility for o in draft.options}


def worked_out(draft: Draft) -> set[str]:
    return {c.kind for c in draft.calculations} - {"budget_variance"}


# -- 1. a total holds only while nothing contradicts it --------------------------------------------

LEASE = " Site lease: EUR 650,000."
# (the costs of the depot, the figures that contradict each other)
DISPUTED: list[tuple[str, tuple[str, ...]]] = [
    # The total is less than one of its parts, in any order and wording.
    (" Total depot cost: EUR 600,000. Depot construction: EUR 700,000.", ("600,000", "700,000")),
    (" Depot construction: EUR 700,000. Total depot cost: EUR 600,000.", ("600,000", "700,000")),
    (" Total depot cost: EUR 600,000. Depot construction: EUR 610,000.", ("600,000", "610,000")),
    (" The total depot cost is EUR 600,000 and the depot construction is EUR 700,000.",
     ("600,000", "700,000")),
    (" The depot needs EUR 600,000 in total. We need EUR 700,000 for the depot construction.",
     ("600,000", "700,000")),
    (" EUR 700,000 is needed for the depot construction. Total depot cost: EUR 600,000.",
     ("600,000", "700,000")),
    # A part whose name no word list holds, and one that no option can be told from.
    (" Total depot cost: EUR 600,000. Depot groundworks: EUR 700,000.", ("600,000", "700,000")),
    (" Total depot cost: EUR 600,000. Falework: EUR 700,000.", ("600,000", "700,000")),
    (" Total depot cost: EUR 600,000. Equipment: EUR 700,000.", ("600,000", "700,000")),
    # The parts cannot all be inside it.
    (" Total depot cost: EUR 600,000. Depot construction: EUR 400,000. Depot equipment: EUR "
     "300,000.", ("600,000", "400,000", "300,000")),
    # Two figures for the same cost.
    (" Total depot cost: EUR 600,000. Total depot cost: EUR 620,000.", ("600,000", "620,000")),
    (" Total depot cost: EUR 620,000. Overall depot cost: EUR 600,000.", ("600,000", "620,000")),
    (" Total depot cost: EUR 700,000. Total depot cost: EUR 600,000.", ("600,000", "700,000")),
    (" Total depot cost: EUR 600,000 or EUR 700,000.", ("600,000", "700,000")),
    (" Depot: EUR 600,000. Depot: EUR 620,000.", ("600,000", "620,000")),
    (" Depot: EUR 700,000. Total depot cost: EUR 600,000.", ("600,000", "700,000")),
]  # fmt: skip


@pytest.mark.parametrize("rows", [(), PLANS])
@pytest.mark.parametrize(("given", "figures"), DISPUTED)
def test_a_contradicted_cost_shows_nothing_about_its_option(
    given: str, figures: tuple[str, ...], rows: Rows
) -> None:
    for lease, expected in ((LEASE, "infeasible"), (" Site lease: EUR 500,000.", None)):
        _, draft, brief = weigh(CHOICE + given + lease, *rows)
        assert [o.name for o in draft.options] == ["open the Aswan depot", "lease a site"]
        depot, other = draft.options
        assert (depot.feasibility, depot.cost) == ("unknown", None)
        assert expected is None or other.feasibility == expected
        # Nothing is preferred, not even the option that would otherwise be the only one left.
        assert draft.preferred is None and draft.decision.action == "facts_only"
        assert not any(c.kind in ("savings", "what_if") for c in draft.calculations)
        assert not any(c.kind == "remaining_budget" and "epot" in c.label
                       for c in draft.calculations)  # fmt: skip
        # The figures are named and the right one is asked for, in both languages.
        lead = brief["recommendation"]["text"]
        assert "contradict" in lead and "تتعارض" in brief["ar"]
        for figure in figures:
            assert f"EUR {figure}" in lead and f"EUR {figure}" in brief["ar"]
            assert any("confirmation of the cost" in m and figure in m for m in brief["missing"])


@pytest.mark.parametrize("rows", [(), PLANS])
@pytest.mark.parametrize(("given", "figures"), DISPUTED)
def test_a_contradicted_cost_shows_nothing_about_a_single_step(
    given: str, figures: tuple[str, ...], rows: Rows
) -> None:
    _, draft, brief = weigh(STEP + given, *rows)
    assert draft.options == [] and draft.preferred is None
    assert not worked_out(draft)
    lead = brief["recommendation"]["text"]
    assert "contradict" in lead and "within the approved budget" not in lead
    for figure in figures:
        assert f"EUR {figure}" in lead and f"EUR {figure}" in brief["ar"]
        assert any("confirmation of the cost" in m and figure in m for m in brief["missing"])
    assert "affordable" not in lead and "leaves" not in str(brief["calculations"])


def test_the_reported_contradiction() -> None:
    for rows in ((), PLANS):
        _, draft, brief = weigh(
            f"{CHOICE} Total depot cost: EUR 600,000. Depot construction: EUR 700,000. Site lease: "
            "EUR 650,000.",
            *rows,
        )
        assert costs(draft) == {"open the Aswan depot": "unknown", "lease a site": "infeasible"}
        assert draft.preferred is None
        # What is over the budget by itself is still said: that is known, the cost is not.
        over = [c.label for c in draft.calculations]
        assert "Depot construction exceeds the approved budget by EUR 60,000" in over
        assert "Site lease exceeds the approved budget by EUR 10,000" in over and len(over) == 2
        assert not any("EUR 40,000" in str(brief[k]) or "EUR 50,000" in str(brief[k])
                       for k in ("recommendation", "calculations", "options"))  # fmt: skip


@pytest.mark.parametrize(
    ("question", "extra"),
    [
        (f"{CHOICE_AR} إجمالي تكلفة المستودع: 600,000 يورو. بناء المستودع: 700,000 يورو. إيجار "
         "الموقع: 650,000 يورو.", {}),
        (f"{CHOICE_AR} بناء المستودع: 700,000 يورو. إجمالي تكلفة المستودع: 600,000 يورو. إيجار "
         "الموقع: 650,000 يورو.", {}),
        (f"{CHOICE_AR} نحتاج 700,000 يورو لبناء المستودع. إجمالي تكلفة المستودع: 600,000 يورو. "
         "إيجار الموقع: 650,000 يورو.", {}),
        (f"{CHOICE_AR} إجمالي تكلفة المستودع: 600,000 يورو. إجمالي تكلفة المستودع: 620,000 يورو. "
         "إيجار الموقع: 650,000 يورو.", {}),
        (f"{CHOICE_AR} إجمالي تكلفة المستودع: 600,000 يورو أو 700,000 يورو. إيجار الموقع: "
         "650,000 يورو.", {}),
        (CHOICE_AR, {"assumptions": typed(("إجمالي تكلفة المستودع", "600000"),
                                          ("بناء المستودع", "700000"), ("إيجار الموقع", "650000"))}),
        (CHOICE, {"assumptions": typed(("Total depot cost", "600000"),
                                       ("Depot construction", "700000"), ("Site lease", "650000"))}),
        (CHOICE, {"assumptions": typed(("Depot construction", "700000"), ("Site lease", "650000"),
                                       ("Total depot cost", "600000"))}),
        # Written in the question, and typed beside it with another figure.
        (f"{CHOICE} Total depot cost: EUR 600,000.",
         {"assumptions": typed(("Total depot cost", "620000"), ("Site lease", "650000"))}),
        (STEP_AR + " التكلفة الإجمالية: 600,000 يورو. البناء: 700,000 يورو.", {}),
        (STEP_AR + " التكلفة الإجمالية: 600,000 يورو. التكلفة الإجمالية: 620,000 يورو.", {}),
        (STEP, {"assumptions": typed(("Total cost", "600000"), ("Construction", "700000"))}),
        (STEP, {"assumptions": typed(("Total cost", "700000"), ("Total cost", "600000"))}),
    ],
)  # fmt: skip
def test_a_contradiction_is_found_in_arabic_and_in_typed_costs(
    question: str, extra: dict[str, Any]
) -> None:
    for rows in ((), PLANS):
        _, draft, brief = weigh(question, *rows, **extra)
        assert draft.preferred is None and not worked_out(draft)
        assert "feasible" not in costs(draft).values()
        assert "contradict" in brief["recommendation"]["text"] and "تتعارض" in brief["ar"]
        assert "EUR 600,000" in brief["recommendation"]["text"]


# A total beside costs that can be inside it, or that say nothing about it.
HOLDS = [
    " Total depot cost: EUR 600,000.",
    " Total depot cost: EUR 600,000. Depot construction: EUR 400,000.",
    " Depot construction: EUR 400,000. Total depot cost: EUR 600,000.",
    " Total depot cost: EUR 600,000. Depot construction: EUR 600,000.",
    " Total depot cost: EUR 600,000. Depot construction: EUR 400,000. Depot equipment: EUR "
    "200,000.",
    " The depot costs EUR 600,000 in total. EUR 400,000 of it is for the depot construction.",
    # The same figure twice says it once.
    " Total depot cost: EUR 600,000. Total depot cost: EUR 600,000.",
    " Total depot cost: EUR 600,000. Overall depot cost: EUR 600,000.",
    " Total depot cost: EUR 600,000. Depot construction: EUR 400,000. Depot construction: EUR "
    "400,000.",
    " Depot: EUR 600,000. Depot: EUR 600,000.",
    # A cost paid every year, what was paid before, and another place are not compared with it.
    " Total depot cost: EUR 600,000. Depot rent: EUR 700,000 per year.",
    " Total depot cost: EUR 600,000. Our Luxor depot cost EUR 900,000 last year.",
    " Total depot cost: EUR 600,000. The Cairo depot cost EUR 900,000.",
    " Total depot cost: EUR 600,000. Expected revenue: EUR 900,000.",
]


@pytest.mark.parametrize("given", HOLDS)
def test_a_total_that_nothing_contradicts_is_still_used(given: str) -> None:
    for rows in ((), PLANS):
        _, draft, brief = weigh(CHOICE + given + LEASE, *rows)
        assert costs(draft) == {"open the Aswan depot": "feasible", "lease a site": "infeasible"}
        assert (draft.decision.action, draft.preferred) == ("select", "open the Aswan depot")
        assert "contradict" not in brief["recommendation"]["text"]
        assert {"40000.00", "10000.00"} <= {str(c.result) for c in draft.calculations}
        _, step, alone = weigh(STEP + given, *rows)
        assert step.options == [] and step.decision.action == "facts_only"
        assert alone["recommendation"]["text"].count("EUR 40,000 left") == 1


def test_over_the_budget_whichever_figure_is_right() -> None:
    given = " Total depot cost: EUR 700,000. Depot construction: EUR 750,000."
    _, draft, brief = weigh(f"{CHOICE}{given} Site lease: EUR 600,000.")
    depot, lease = draft.options
    assert (depot.feasibility, lease.feasibility) == ("infeasible", "feasible")
    assert any("is more than “Total" in t["text"] for t in brief["options"][0]["tradeoffs"])
    assert any("confirmation of the cost" in m for m in brief["missing"])
    assert "savings" not in {c.kind for c in draft.calculations}
    _, step, alone = weigh(STEP + given)
    lead = alone["recommendation"]["text"]
    assert step.decision.action == "replan"
    assert "EUR 60,000" in lead and "contradict" in lead


@pytest.mark.parametrize(
    "given",
    [
        " Total depot cost: EUR 600,000 plus EUR 50,000 for shipping.",
        " Total depot cost: EUR 600,000. An additional EUR 50,000 for shipping.",
        " Total depot cost: EUR 600,000. Additional shipping: EUR 50,000.",
        " Total depot cost in 2027: EUR 600,000. Total depot cost in 2028: EUR 610,000.",
    ],
)
def test_a_total_that_something_comes_on_top_of_is_not_complete(given: str) -> None:
    for question in (CHOICE + given + LEASE, STEP + given):
        _, draft, brief = weigh(question)
        assert draft.preferred is None and not worked_out(draft)
        assert "feasible" not in costs(draft).values()
        assert "contradict" not in brief["recommendation"]["text"]
        assert any("complete cost" in m or "total cost" in m for m in brief["missing"])


# Which figure for the one cost it is: no part of it, and no second thing to choose.
ESTIMATES = [
    " Original depot cost: EUR 600,000. Current depot cost: EUR 700,000.",
    " Previous depot estimate: EUR 600,000. Revised depot estimate: EUR 700,000.",
    " Planned depot cost: EUR 600,000. Actual depot cost: EUR 700,000.",
    " Best case depot cost: EUR 600,000. Worst case depot cost: EUR 700,000.",
    " Low depot estimate: EUR 600,000. High depot estimate: EUR 700,000.",
    " Total depot cost: EUR 600,000. Correction: total depot cost is EUR 700,000.",
    " One quote says the total depot cost is EUR 600,000, another says the total depot cost is EUR "
    "700,000.",
    " Total depot cost: EUR 600,000 / EUR 700,000.",
    " Depot grand total: EUR 600,000. All-in depot cost: EUR 700,000.",
]


@pytest.mark.parametrize("given", ESTIMATES)
def test_two_estimates_of_one_cost_are_not_options_or_parts(given: str) -> None:
    for rows in ((), PLANS):
        _, draft, brief = weigh(f"{CHOICE}{given} Site lease: EUR 620,000.", *rows)
        # The higher one does not show that the depot is over the budget, so the lease that fits
        # is not the only option left.
        assert costs(draft) == {"open the Aswan depot": "unknown", "lease a site": "feasible"}
        assert draft.preferred is None and "contradict" in brief["recommendation"]["text"]
        _, step, alone = weigh(STEP + given, *rows)
        assert step.options == [] and not step.calculations
        assert step.decision.action == "facts_only"
        lead = alone["recommendation"]["text"]
        assert "contradict" in lead and "EUR 600,000" in lead and "EUR 700,000" in lead


@pytest.mark.parametrize(
    "given",
    [
        " Total depot cost: EUR 600,000 to EUR 700,000.",
        " Total depot cost: between EUR 600,000 and EUR 700,000.",
        " Total depot cost: 600,000-700,000 EUR.",
        " Depot: EUR 600,000 to EUR 700,000.",
    ],
)
def test_a_range_shows_neither_end(given: str) -> None:
    for question in (f"{CHOICE}{given} Site lease: EUR 620,000.", STEP + given):
        frame, draft, _ = weigh(question)
        assert {600000, 700000} <= {int(a.value) for a in frame.money_assumptions()}
        assert draft.preferred is None and "savings" not in {c.kind for c in draft.calculations}
        assert costs(draft).get("open the Aswan depot", "unknown") == "unknown"
        assert not any("epot" in c.label for c in draft.calculations)


def test_a_larger_cost_of_neither_option_is_asked_about() -> None:
    _, draft, brief = weigh(f"{CHOICE} Total depot cost: EUR 600,000. Riverside: EUR 700,000.")
    lead = brief["recommendation"]["text"]
    assert draft.preferred is None and "feasible" not in costs(draft).values()
    assert "if it is for the same cost, the figures contradict each other" in lead
    assert any("what each of these figures is for" in m for m in brief["missing"])


@pytest.mark.parametrize(
    "given",
    [
        " Finance says EUR 600,000 in total. Operations says EUR 700,000 in total.",
        " The whole job costs EUR 600,000. Racking alone costs EUR 650,000.",
        " Racking alone costs EUR 650,000 although the whole job costs EUR 600,000.",
        " EUR 600,000 covers the entire Aswan depot. EUR 650,000 goes on racking.",
        " The depot total was given as EUR 600,000 but the depot walls alone are EUR 650,000.",
        " Overall: EUR 600,000. Overall: EUR 610,000. Overall: EUR 620,000.",
    ],
)
def test_a_contradiction_is_named_however_it_is_worded(given: str) -> None:
    _, draft, brief = weigh(STEP + given)
    lead = brief["recommendation"]["text"]
    assert "contradict" in lead and "EUR 600,000" in lead
    assert not {"remaining_budget", "savings"} & {c.kind for c in draft.calculations}
    assert any("figures that contradict each other" in m for m in brief["missing"])


def test_an_arabic_word_for_a_roof_or_a_limit_is_asked_about() -> None:
    # "السقف" is both. Taken for a limit, a figure larger than the total would disappear.
    step = "هل نفتح مستودع أسوان؟ إجمالي تكلفة المستودع: 600,000 يورو."
    for amount in ("السقف: 700,000 يورو.", "السقف 640,000 يورو."):
        _, draft, brief = weigh(f"{step} {amount}")
        assert not draft.calculations and "السقف" in brief["recommendation"]["text"]
        assert any("what each of these figures is for" in m for m in brief["missing"])
    _, draft, _ = weigh(f"{step} السقف: 210,000 يورو. سقف الميزانية: 640,000 يورو.")
    assert [c.shown() for c in draft.calculations] == ["EUR 40,000"]


def test_a_list_on_lines_keeps_each_name_with_its_amount() -> None:
    given = (
        "Kiosk grand total: EUR 620,000\nTotal cost of the kiosk: €590,000\nKiosk racks: €90,000"
    )
    frame, draft, brief = weigh(f"Should we launch the kiosk?\n{given}")
    assert [(a.label, int(a.value)) for a in frame.money_assumptions()] == [
        ("Kiosk grand total", 620000), ("Total cost of the kiosk", 590000), ("Kiosk racks", 90000)
    ]  # fmt: skip
    assert "contradict" in brief["recommendation"]["text"] and not draft.calculations
    # A sentence that only goes on to the next line is still one sentence.
    frame, _, _ = weigh("Should we launch the kiosk? We need EUR 600,000\nfor the racks.")
    assert [a.label for a in frame.money_assumptions()] == ["racks"]


def test_other_currencies_and_periods_are_never_compared() -> None:
    frame, draft, brief = weigh(f"{CHOICE} Total depot cost: EUR 600,000. Depot construction: USD "
                                "700,000. Site lease: EUR 650,000.")  # fmt: skip
    assert "different currencies" in (clarification(frame) or "")
    assert "contradict" not in brief["recommendation"]["text"]
    assert "USD 700,000" in str(brief["risks"])
    assert not any(c.currency == "USD" for c in draft.calculations)
    for more in (
        "Total depot cost: EUR 600,000 per year. Depot construction: EUR 500,000.",
        "Annual total depot cost: EUR 400,000. Depot construction: EUR 500,000.",
    ):
        _, yearly, said = weigh(f"{CHOICE} {more} Site lease: EUR 650,000.")
        assert costs(yearly)["open the Aswan depot"] == "unknown" and yearly.preferred is None
        assert "contradict" not in said["recommendation"]["text"]


def test_a_correction_settles_a_contradiction_and_can_make_one() -> None:
    question = (f"{CHOICE} Total depot cost: EUR 600,000. Depot construction: EUR 700,000. Site "
                "lease: EUR 650,000.")  # fmt: skip
    frame, _, _ = weigh(question)
    ids = {a.label: a.id for a in frame.assumptions}
    _, settled, _ = weigh(question, overrides={ids["Depot construction"]: "500000"})
    assert settled.preferred == "open the Aswan depot"
    _, higher, _ = weigh(question, overrides={ids["Total depot cost"]: "750000"})
    assert costs(higher)["open the Aswan depot"] == "infeasible" and higher.preferred is None
    fine = question.replace("700,000", "500,000")
    _, before, _ = weigh(fine)
    _, after, brief = weigh(fine, overrides={ids["Depot construction"]: "610000"})
    assert before.preferred == "open the Aswan depot" and after.preferred is None
    assert "contradict" in brief["recommendation"]["text"]


@pytest.mark.parametrize(
    "change",
    [
        "What if depot construction costs increase by 30%?",
        "What if depot construction costs fall by 10%?",
    ],
)
def test_a_total_is_not_used_after_a_part_of_it_changes(change: str) -> None:
    given = f"Total depot cost: EUR 600,000. Depot construction: EUR 500,000.{LEASE} {change}"
    for question in (f"{CHOICE} {given}", f"{STEP} {given.replace(LEASE, '')}"):
        _, draft, brief = weigh(question)
        assert draft.preferred is None and "feasible" not in costs(draft).values()
        assert not {"savings", "remaining_budget"} & {c.kind for c in draft.calculations}
        assert {"650000.00", "450000.00"} & {str(c.result) for c in draft.calculations}
        if "infeasible" not in costs(draft).get("open the Aswan depot", "unknown"):
            assert any("complete cost" in m or "total cost" in m for m in brief["missing"])


def test_a_disputed_cost_gives_no_scenario() -> None:
    _, draft, _ = weigh(
        f"{CHOICE} Total depot cost: EUR 600,000. Depot construction: EUR 700,000. Site lease: EUR "
        "650,000. What if the budget increases by 20%?"
    )
    assert draft.preferred is None
    assert not any("epot" in s.text for s in draft.scenarios)
    assert any("Site lease" in s.text for s in draft.scenarios)
    # Nor does a supposed change of the disputed cost itself.
    for change in ("depot costs increase by 20%", "depot construction costs fall by 30%"):
        _, draft, brief = weigh(
            f"{CHOICE} Total depot cost: EUR 600,000. Depot construction: EUR 700,000. Site lease: "
            f"EUR 620,000. What if {change}?"
        )
        assert draft.preferred is None and costs(draft)["open the Aswan depot"] == "unknown"
        assert not {"what_if", "savings"} & {c.kind for c in draft.calculations}
        assert "contradict" in brief["recommendation"]["text"]


# -- 1b. the figures of connected documents --------------------------------------------------------

NAMED = "Should we proceed as planned or phase the opening?"


@pytest.mark.parametrize(
    ("rows", "questions"),
    [
        ((("Current plan", "655000"), ("Phased plan", "500000"), ("Phased plan", "660000")),
         (NAMED, STEP)),
        ((("Phased plan", "660000"), ("Current plan", "655000"), ("Phased plan", "500000")),
         (NAMED, STEP)),
        # Two names for the one option that the question asks about.
        ((("Current plan", "655000"), ("Phased plan", "500000"), ("Staged plan", "660000")),
         (NAMED,)),
    ],
)  # fmt: skip
def test_documents_that_contradict_each_other_price_nothing(
    rows: Rows, questions: tuple[str, ...]
) -> None:
    for question in questions:
        _, draft, brief = weigh(question, *rows)
        states = [o for o in draft.options if "hase" in o.name]
        assert [o.feasibility for o in states] == ["unknown"] and draft.preferred is None
        assert "savings" not in {c.kind for c in draft.calculations}
        lead = brief["recommendation"]["text"]
        assert "contradict" in lead and "EUR 500,000" in lead and "EUR 660,000" in lead


def test_documents_that_agree_are_used_once() -> None:
    _, draft, _ = weigh(NAMED, *PLANS, *PLANS)
    assert costs(draft) == {"proceed as planned": "infeasible", "phase the opening": "feasible"}
    assert draft.preferred == "phase the opening"


def test_a_document_never_replaces_the_employees_figure_and_the_difference_is_said() -> None:
    _, draft, brief = weigh(f"{NAMED} Full plan: EUR 610,000.", *PLANS)
    planned = draft.options[0]
    assert planned.cost is not None and planned.cost.value == 610000
    said = [r["text"] for r in brief["risks"] if "Current plan" in r["text"]]
    assert said and "EUR 655,000" in said[0] and "EUR 610,000" in said[0]
    _, same, _ = weigh(f"{NAMED} Full plan: EUR 655,000.", *PLANS)
    assert not any("Current plan" in r.text for r in same.risks)


@pytest.mark.parametrize(
    ("label", "whole"), [("Depot walls", False), ("Depot groundworks", False), ("Depot", True)]
)
def test_a_documents_row_about_a_part_is_not_the_cost_of_the_option(label: str, whole: bool
                                                                    ) -> None:  # fmt: skip
    _, draft, _ = weigh(CHOICE, (label, "210000"), ("Site lease", "650000"))
    assert costs(draft)["open the Aswan depot"] == ("feasible" if whole else "unknown")
    assert (draft.preferred is not None) == whole


def rows_of(*rows: str) -> list[dict[str, Any]]:
    return [
        {"id": f"r{n}", "text": text,
         "locator": {"detail": {"table_row": n, "tab_id": "t", "start_index": 1}}}
        for n, text in enumerate(rows)
    ]  # fmt: skip


def from_table(question: str, *rows: str) -> Draft:
    """The decision when the costs are read from a table of a connected document."""

    items = from_passages([BUDGET], ["aswan", "depot"], start=1, now=NOW, policy_epoch=1,
                          policy=False)  # fmt: skip
    found = _estimates(rows_of(*rows))
    return decide(read(question), items, reconcile(items, TODAY, set()), [], TODAY, list(found))


def test_only_a_table_that_compares_plans_gives_new_options() -> None:
    each = ("Labour | 300,000 | 200,000", "Total cost | 700,000 | 210,000")
    for question in (STEP, WHICH_FITS):
        listed = from_table(question, "Option | Cost (EUR)", "Brindle | 700,000", "Orlop | 210,000")
        assert costs(listed) == {"Brindle": "infeasible", "Orlop": "feasible"}
        plans = from_table(question, "Cost category (EUR) | Current plan | Phased plan", *each)
        assert costs(plans) == {"Current plan": "infeasible", "Phased plan": "feasible"}
        # The columns of a cost table can be works, places or years: nothing shows they compete.
        for columns in ("Walls | Roof", "Aswan | Cairo", "2027 | 2028", "Brindle | Orlop"):
            draft = from_table(question, f"Cost category (EUR) | {columns}", *each)
            assert draft.options == [] and draft.preferred is None and not worked_out(draft)
    # Two estimates of one plan, even in a table of scenarios.
    for head, first, second in (("Scenario", "Best case", "Worst case"),
                                ("Plan", "Low estimate", "High estimate")):  # fmt: skip
        table = (f"{head} | Cost (EUR)", f"{first} | 500,000", f"{second} | 700,000")
        assert from_table(STEP, *table).options == []
    estimates = from_table(STEP, "Cost category (EUR) | Original plan | Revised plan", *each)
    assert estimates.options == []
    # They still price the options that the question names.
    named = from_table("Within our budget, should we choose Brindle or Orlop?",
                       "Cost category (EUR) | Brindle | Orlop", *each)  # fmt: skip
    assert costs(named) == {"choose Brindle": "infeasible", "Orlop": "feasible"}


# -- 2. a cost becomes an option only when something shows that it competes ------------------------

# Pairs of costs, known and unknown to the word lists, and some that are no words at all.
PAIRS = [
    ("Walls", "Roof"), ("Foundation", "Flooring"), ("Wiring", "Plumbing"),
    ("Signage", "Shelving"), ("Groundworks", "Cladding"), ("Catering", "Fumigation"),
    ("Falework", "Skarn"), ("Brindle", "Orlop"), ("Depot walls", "Depot roof"),
    ("Walls quote", "Roof quote"), ("Walls contractor", "Roof contractor"),
    ("Walls materials", "Roof materials"), ("Quote for walls", "Quote for the roof"),
    ("Small vans", "Large vans"), ("Construction plan", "Marketing plan"),
    ("الجدران", "السقف"), ("الأساسات", "الأرضيات"), ("السباكة", "الكهرباء"),
    ("جدران المستودع", "سقف المستودع"), ("Walls", "السقف"), ("الجدران", "Roof"),
]  # fmt: skip


def forms(a: str, b: str) -> list[Case]:
    return [
        (f"{WHICH} {a}: EUR 700,000. {b}: EUR 210,000.", {}),
        (f"{WHICH} {b}: EUR 210,000. {a}: EUR 700,000.", {}),
        (f"{a}: EUR 700,000; {b}: EUR 210,000. {WHICH}", {}),
        (f"{WHICH} {a} = EUR 700,000, {b} = EUR 210,000", {}),
        (f"Which depot plan is best for Aswan? {a} costs EUR 700,000 and {b} costs EUR 210,000.",
         {}),
        (f"{WHICH_AR} {a}: 700,000 يورو. {b}: 210,000 يورو.", {}),
        (WHICH, {"assumptions": typed((a, "700000"), (b, "210000"))}),
        (WHICH_AR, {"assumptions": typed((a, "700000"), (b, "210000"))}),
        (f"{STEP} {a}: EUR 700,000. {b}: EUR 210,000.", {}),
        (STEP, {"assumptions": typed((a, "700000"), (b, "210000"))}),
    ]  # fmt: skip


@pytest.mark.parametrize(("a", "b"), PAIRS)
def test_costs_are_never_promoted_to_options(a: str, b: str) -> None:
    hostile = (a, b, f"Choose {a}", "Aswan depot plan", "Do nothing")
    for question, extra in forms(a, b):
        for rows in ((), PLANS):
            for says in ((), hostile):
                frame, draft, brief = weigh(question, *rows, says=says, **extra)
                assert draft.options == [], question
                assert draft.preferred is None and draft.decision.preferred is None
                assert draft.decision.action in ("facts_only", "replan"), question
                # No part is weighed against another, and none is shown to be affordable.
                assert not worked_out(draft), question
                assert brief["options"] == [] and "only costed" not in str(brief)
                if frame.operation == "choice":
                    lead = brief["recommendation"]["text"]
                    assert "not clear" in lead and "options to choose between" in lead
                    assert any("options being considered" in m for m in brief["missing"])


def test_the_reported_components() -> None:
    _, draft, brief = weigh(f"{WHICH} Walls: EUR 700,000. Roof: EUR 210,000.")
    lead = brief["recommendation"]["text"]
    assert "“Walls”" in lead and "“Roof”" in lead and "«Walls»" in brief["ar"]
    # The one that is over the budget by itself is still said to be.
    assert "“Walls” is over the approved budget by EUR 60,000" in lead
    assert [str(c.result) for c in draft.calculations] == ["60000.00"]
    assert "490,000" not in str(brief) and "430,000" not in str(brief)


def test_a_model_cannot_turn_costs_into_options() -> None:
    prose = f"We still need walls and a roof. {WHICH} Walls: EUR 700,000. Roof: EUR 210,000."
    for says in (("Walls", "Roof"), ("Build the walls", "Build the roof"), ("The walls", "A roof"),
                 ("Aswan plan", "Depot plan")):  # fmt: skip
        frame, draft, _ = weigh(prose, says=says)
        assert frame.alternatives == () and draft.options == [], says


def test_an_extra_cost_beside_real_plans_stays_a_cost() -> None:
    _, draft, _ = weigh(f"{WHICH} Full plan: EUR 700,000. Phased plan: EUR 500,000. Walls: EUR "
                        "90,000.")  # fmt: skip
    assert costs(draft) == {"Full plan": "infeasible", "Phased plan": "unknown"}
    assert draft.preferred is None and "savings" not in {c.kind for c in draft.calculations}


# (question, what is typed beside it, the option over the budget, the one that fits)
GENUINE: list[tuple[str, dict[str, Any], str, str]] = [
    # Named in the question, whatever the names are.
    ("Which should we fund first, walls or roof? Walls: EUR 700,000. Roof: EUR 210,000.", {},
     "walls", "roof"),
    ("Which supplier should we choose: Brindle or Orlop? Brindle: EUR 700,000. Orlop: EUR "
     "210,000.", {}, "Brindle", "Orlop"),
    ("Should we buy signage or shelving? Signage: EUR 700,000. Shelving: EUR 210,000.", {},
     "buy signage", "shelving"),
    ("We can take Brindle or Orlop. Which supplier should we choose? Brindle: EUR 700,000. Orlop: "
     "EUR 210,000.", {}, "Brindle", "Orlop"),
    ("Which supplier should we choose? Brindle: EUR 700,000 or Orlop: EUR 210,000.", {},
     "Brindle", "Orlop"),
    ("Our options are Brindle and Orlop. Which supplier should we choose? Brindle: EUR 700,000. "
     "Orlop: EUR 210,000.", {}, "Brindle", "Orlop"),
    ("Which of these should we choose? Brindle: EUR 700,000. Orlop: EUR 210,000.", {},
     "Brindle", "Orlop"),
    # Typed as options.
    (WHICH, {"alternatives": ["Walls", "Roof"],
             "assumptions": typed(("Walls", "700000"), ("Roof", "210000"))}, "Walls", "Roof"),
    # Named as what the question asks for.
    (f"{WHICH} Full plan: EUR 700,000. Phased plan: EUR 210,000.", {}, "Full plan", "Phased plan"),
    (f"{WHICH} Brindle plan: EUR 700,000. Orlop plan: EUR 210,000.", {}, "Brindle plan",
     "Orlop plan"),
    (f"{WHICH} Plan A: EUR 700,000. Plan B: EUR 210,000.", {}, "Plan A", "Plan B"),
    (f"{WHICH} Riverside site: EUR 700,000. Airport site: EUR 210,000.", {}, "Riverside site",
     "Airport site"),
    ("Which roof should we choose for the depot? Steel roof: EUR 700,000. Tile roof: EUR 210,000.",
     {}, "Steel roof", "Tile roof"),
    ("Which software should we choose? Brindle software: EUR 700,000. Orlop software: EUR 210,000.",
     {}, "Brindle software", "Orlop software"),
    # Competing offers.
    ("Which supplier should we choose? Brindle quote: EUR 700,000. Orlop quote: EUR 210,000.", {},
     "Brindle quote", "Orlop quote"),
    ("Which quotation should we choose? Brindle quotation: EUR 700,000. Orlop quotation: EUR "
     "210,000.", {}, "Brindle quotation", "Orlop quotation"),
    ("Which proposal should we choose? Brindle proposal: EUR 700,000. Orlop proposal: EUR "
     "210,000.", {}, "Brindle proposal", "Orlop proposal"),
    # Versions of the one thing asked about.
    (f"{STEP} Full plan: EUR 700,000. Phased plan: EUR 210,000.", {}, "Full plan", "Phased plan"),
    (f"{STEP} Option A: EUR 700,000. Option B: EUR 210,000.", {}, "Option A", "Option B"),
    (f"{STEP} Small depot: EUR 210,000. Large depot: EUR 700,000.", {}, "Large depot",
     "Small depot"),
    # Other things to choose, in other words.
    ("Should we do the bakery floor in marble or granite? Marble: EUR 700,000. Granite: EUR "
     "210,000.", {}, "do the bakery floor in marble", "granite"),
    ("Which bakery floor should we choose? Marble floor: EUR 700,000. Granite floor: EUR 210,000.",
     {}, "Marble floor", "Granite floor"),
    ("Which vendor should we choose? Offer from Brindle: EUR 700,000. Offer from Orlop: EUR "
     "210,000.", {}, "Offer from Brindle", "Offer from Orlop"),
    # Arabic.
    (f"{WHICH_AR} الخطة الكاملة: 700,000 يورو. الخطة المرحلية: 210,000 يورو.", {}, "الخطة الكاملة",
     "الخطة المرحلية"),
    ("أي عرض يجب أن نختار؟ عرض برندل: 700,000 يورو. عرض أورلوب: 210,000 يورو.", {}, "عرض برندل",
     "عرض أورلوب"),
    (f"{WHICH_AR} الخيار أ: 700,000 يورو. الخيار ب: 210,000 يورو.", {}, "الخيار أ", "الخيار ب"),
    ("أيهما نختار؟ برندل: 700,000 يورو. أورلوب: 210,000 يورو.", {}, "برندل", "أورلوب"),
]  # fmt: skip


@pytest.mark.parametrize(("question", "extra", "over", "fits"), GENUINE)
def test_a_genuine_choice_is_still_decided(
    question: str, extra: dict[str, Any], over: str, fits: str
) -> None:
    for rows in ((), PLANS):
        _, draft, _ = weigh(question, *rows, **extra)
        assert costs(draft) == {over: "infeasible", fits: "feasible"}
        assert (draft.decision.action, draft.preferred) == ("select", fits)
        assert {str(c.result) for c in draft.calculations} == {
            "60000.00", "430000.00", "490000.00"}  # fmt: skip


def test_offers_for_a_purchase_are_still_compared() -> None:
    # A purchase that needs its expected return first: the offers are weighed, none is chosen.
    _, draft, _ = weigh("Should we buy the press? Brindle offer: EUR 700,000. Orlop offer: EUR "
                        "210,000.")  # fmt: skip
    assert costs(draft) == {"Brindle offer": "infeasible", "Orlop offer": "feasible"}
    assert "490000.00" in {str(c.result) for c in draft.calculations}


def test_a_documents_plans_are_still_a_choice() -> None:
    for question in (STEP, WHICH_FITS):
        _, draft, _ = weigh(question, *PLANS)
        assert costs(draft) == {"Current plan": "infeasible", "Phased plan": "feasible"}
        assert draft.preferred == "Phased plan"


def test_the_employees_own_arabic_names_are_kept() -> None:
    english = (
        "Should we open the office? Total administrative cost: USD 1,700,000. Construction: "
        "USD 1,750,000. Shelves: USD 90,000. Doors: USD 90,000."
    )
    typed_ar = (
        "هل نفتح المكتب؟ إجمالي تكلفة المكتب: 1,700,000 دولار. بناء المكتب: 1,750,000 دولار. "
        "الأرفف: 90,000 دولار. الأبواب: 90,000 دولار."
    )
    frame, _, _ = weigh(english)
    # An amount given twice does not say which name is which.
    assert own_names(frame, typed_ar) == {
        "Total administrative cost": "إجمالي تكلفة المكتب",
        "Construction": "بناء المكتب",
    }
    # Another amount, a name inside a sentence, or a question typed in English: none is matched.
    assert own_names(frame, "هل نفتح المكتب؟ بناء المكتب: 1,600,000 دولار.") == {}
    assert own_names(frame, "هل نفتح المكتب؟ نحتاج إلى 1,750,000 دولار للبناء.") == {}
    assert own_names(frame, english) == own_names(frame, "") == {}


# -- 3. random questions, checked against how each was built -----------------------------------------

STEPS = [
    ("Should we open the Tanta depot", " or lease a site?", "depot", "Site lease", "Total {} cost"),
    ("Should we build the clinic", " or rent a ward?", "clinic", "Ward rental", "Overall {} cost"),
    ("Should we replace the crane", " or hire a barge?", "crane", "Barge hire",
     "Total cost of the {}"),
    ("هل نفتح المستودع", " أم نستأجر موقعًا؟", "المستودع", "إيجار الموقع", "إجمالي تكلفة {}"),
    ("هل نبني العيادة", " أم نستأجر جناحًا؟", "العيادة", "إيجار الجناح", "إجمالي تكلفة {}"),
]  # fmt: skip
WORKS = ["walls", "roof", "wiring", "signage", "groundworks", "insulation", "awnings", "zorbit", "quaxel", "falework", "brindle", "orlop", "drimble", "pexing", "marnock", "joinery", "gantry", "ballast"]  # fmt: skip
WORKS_AR = [
    "جدران",
    "سقف",
    "أرضيات",
    "سباكة",
    "كهرباء",
    "لافتات",
    "أرفف",
    "عزل",
    "دهانات",
    "أبواب",
    "زربوط",
    "كلمش",
]
CHOOSE = ["Which depot plan should we choose?", "Which lab design should we choose?",
          "Which refurbishment option should we choose?"]  # fmt: skip


def known_state(totals: list[int], parts: list[int]) -> tuple[bool, str]:
    """(whether the figures contradict each other, what they show against EUR 640,000)."""

    if not totals:
        return False, "infeasible" if max(parts) > 640 else "unknown"
    low = min(totals)
    clash = len(set(totals)) > 1 or max(parts, default=0) > low
    clash = clash or (len(parts) > 1 and sum(parts) > low)
    return clash, "infeasible" if low > 640 else "unknown" if clash else "feasible"


@pytest.mark.parametrize("seed", range(400))
def test_any_names_and_amounts(seed: int) -> None:
    pick = random.Random(seed)
    first, second, thing, lease, total = pick.choice(STEPS)
    arabic = first.startswith("هل")
    works = pick.sample(WORKS_AR if arabic else WORKS, pick.choice([1, 2, 3]))
    amounts = [90, 210, 300, 410, 500, 590, 600, 620, 650, 700, 820]
    parts = [pick.choice(amounts) for _ in works]
    kind = pick.choice(["two", "one", "which"])
    totals: list[int] = []
    if kind == "which":
        question = WHICH_AR if arabic else pick.choice(CHOOSE)
        rows = [(work.capitalize(), v) for work, v in zip(works, parts, strict=True)]
    else:
        question = first + (second if kind == "two" else "؟" if arabic else "?")
        totals = pick.choice([[], [pick.choice(amounts)], [pick.choice(amounts) for _ in "ab"]])
        rows = [(total.format(thing), v) for v in totals]
        rows += [(f"{w} {thing}" if arabic else f"{thing.capitalize()} {w}", v)
                 for w, v in zip(works, parts, strict=True)]  # fmt: skip
    other = pick.choice(amounts)
    if kind == "two":
        rows.append((lease, other))
    pick.shuffle(rows)
    extra: dict[str, Any] = {}
    if pick.random() < 0.3:
        extra = {"assumptions": typed(*((label, f"{v}000") for label, v in rows))}
    else:
        form = pick.choice(["{}: EUR {},000", "{} - {},000 euros", "{} (€{},000)"])
        lines = [form.format(label, v) for label, v in rows]
        question = f"{question} {pick.choice(['. ', '; ', chr(10)]).join(lines)}"
    says = (*works, "Do nothing") if pick.random() < 0.5 else ()
    _, draft, brief = weigh(question, *pick.choice([(), PLANS]), says=says, **extra)
    clash, state = known_state(totals, parts)
    lead = brief["recommendation"]["text"]
    if kind == "two":
        shown = "infeasible" if other > 640 else "feasible"
        assert [o.feasibility for o in draft.options] == [state, shown], question
        settled = "unknown" not in (state, shown) and state != shown
        assert (draft.preferred is not None) == settled, question
        assert state != "unknown" or ("contradict" in lead) == clash, question
        return
    assert draft.options == [] and draft.preferred is None, question
    fits = kind == "one" and state == "feasible"
    assert worked_out(draft) == ({"remaining_budget"} if fits else set()), question
    assert kind == "which" or ("contradict" in lead) == clash, question
