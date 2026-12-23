"""The costs an employee gives: read whatever the wording, never replaced by a document's
plans, and never taken for the whole cost of an option without evidence that they are.

One rule carries both: a part of a cost can show that an option is over a budget, and only
its whole cost can show that it fits. Fictional names and figures."""

from __future__ import annotations

import time
from decimal import Decimal
from typing import Any

import pytest

from app.consultant import brief as briefs
from app.consultant import calc, render
from app.consultant.decide import Draft, decide
from app.consultant.evidence import from_passages, reconcile
from app.consultant.understand import Frame, clarification, read_frame
from tests.unit.test_consultant_operations import BUDGET, NOW, TIERS, TODAY, read

STEP = "Should we open the Aswan depot?"
STEP_AR = "هل نفتح مستودع أسوان؟"
CHOICE = "Should we open the Aswan depot or lease a site?"
CHOICE_AR = "هل نفتح مستودع أسوان أم نستأجر موقعًا؟"
Rows = tuple[tuple[str, str], ...]
PLANS: Rows = (("Current plan", "655000"), ("Phased plan", "500000"))


def table(*rows: tuple[str, str]) -> list[calc.Input]:
    return [calc.Input(label, Decimal(value), "money", "EUR", f"e{n}")
            for n, (label, value) in enumerate(rows, start=2)]  # fmt: skip


def typed(*rows: tuple[str, str]) -> list[dict[str, str]]:
    return [{"label": label, "value": value, "currency": "EUR"} for label, value in rows]


def weigh(question: str, *rows: tuple[str, str], budget: bool = True, **extra: Any
          ) -> tuple[Frame, Draft]:  # fmt: skip
    """The decision with a connected forecast (``rows``), composed and checked as a brief."""

    frame = read(question, **extra)
    docs = [BUDGET] if budget else []
    about = ["aswan", "depot"]  # the search words, which an Arabic question gets in English
    items = from_passages(docs, about, start=1, now=NOW, policy_epoch=1, policy=False)
    asked = {a.currency for a in frame.money_assumptions() if a.currency}
    draft = decide(frame, items, reconcile(items, TODAY, asked), [], TODAY, table(*rows))
    if not frame.factual and not rows:
        briefs.compose(
            frame=frame, items=items, sales=[], sql=[], draft=draft, judgment=None, conflicts=[],
            coverage={"documents": "complete"}, as_of="2027-03-02", now=NOW.isoformat(),
            language="en",
        )  # fmt: skip
    return frame, draft


def costs(draft: Draft) -> dict[str, tuple[str | None, str]]:
    return {o.name: (str(o.cost.value) if o.cost else None, o.feasibility) for o in draft.options}


def kinds(draft: Draft) -> set[str]:
    return {c.kind for c in draft.calculations if "scenario" not in c.notes}


# -- A1. a supplied cost is never replaced by a document's plans ---------------------------------

OVER = [
    f"{STEP} Construction cost: EUR 700,000. Equipment cost: EUR 210,000.",
    f"{STEP} We need EUR 700,000 for construction and EUR 210,000 for equipment.",
    f"{STEP} It needs EUR 700,000 for construction and EUR 210,000 for equipment.",
    f"{STEP} EUR 700,000 for construction, EUR 210,000 for equipment.",
    f"{STEP} EUR 700,000 (construction) and EUR 210,000 (equipment).",
    f"{STEP} EUR 700,000 is needed for construction.",
    f"{STEP} Construction needs EUR 700,000 and equipment EUR 210,000.",
    f"{STEP} Construction will take EUR 700,000.",
    f"{STEP} Construction should come to about EUR 700,000.",
    f"{STEP} The construction costs 700,000 euros and the equipment 210,000 euros.",
    f"{STEP} The builder quoted EUR 700,000.",
    f"{STEP} EUR 700,000 must be paid to the builder.",
    f"{STEP} This would cost EUR 700,000.",
    f"{STEP} We need EUR 700,000.",
    f"{STEP} We need EUR 700,000 in total.",
    f"{STEP} The price is EUR 700,000.",
    "Should we open the Aswan depot for EUR 700,000?",
    "Should we open the Aswan depot at a cost of EUR 700,000?",
    "Can we afford EUR 700,000 for the Aswan depot?",
    "Given EUR 700,000 for construction and EUR 210,000 for equipment, should we open the Aswan "
    "depot?",
    "We need EUR 700,000 for construction. Should we open the Aswan depot?",
]
PARTS = [
    f"{STEP} Construction cost: EUR 300,000. Equipment cost: EUR 210,000.",
    f"{STEP} We need EUR 300,000 for construction and EUR 210,000 for equipment.",
    f"{STEP} We have to pay EUR 300,000 for construction and EUR 210,000 for equipment.",
    f"{STEP} EUR 300,000 goes to construction, plus EUR 210,000 for equipment.",
    f"{STEP} We need EUR 300,000 for the construction of the depot.",
    f"{STEP} Construction is estimated at EUR 300,000.",
    f"{STEP} The builder quoted EUR 300,000.",
    f"{STEP} We need EUR 300,000 to start.",
    f"{STEP} We still need EUR 300,000.",
    f"{STEP} We need at least EUR 300,000.",
    f"{STEP} It will cost EUR 300,000, excluding equipment.",
    f"{STEP} It will cost EUR 300,000 before equipment.",
    f"{STEP} We need EUR 12,000 per month for rent.",
    f"{STEP} Rent is EUR 12,000 a month.",
    f"{STEP} It will cost EUR 300,000. Equipment is not included.",
    f"{STEP} The total cost is EUR 300,000. Equipment costs are extra costs.",
    f"{STEP} We pay EUR 300,000 now and the rest later.",
    f"{STEP} It will cost EUR 300,000 to EUR 700,000.",
    # Versions of a part are still parts.
    f"{STEP} Small vans: EUR 300,000. Large vans: EUR 210,000.",
    # One amount whose purpose is not said: neither a total nor dropped.
    f"{STEP} There is also EUR 300,000.",
    f"{STEP} It will cost EUR 300,000. There is also EUR 200,000.",
]
FITS = [
    "Should we open the Aswan depot for EUR 300,000?",
    f"{STEP} It will cost EUR 300,000.",
    f"{STEP} It will cost EUR 300,000 in total.",
    f"{STEP} In total we need EUR 300,000.",
    f"{STEP} The total cost is EUR 300,000: EUR 200,000 for construction and EUR 100,000 for "
    "equipment.",
]


@pytest.mark.parametrize("question", OVER + PARTS + FITS)
def test_a_supplied_cost_is_never_replaced_by_a_documents_plans(question: str) -> None:
    frame, draft = weigh(question, *PLANS)
    assert frame.money_assumptions(), "the amount was dropped"
    assert draft.options == [] and draft.preferred is None
    assert "plan" not in draft.recommendation.lower().replace("re-plan", "")
    assert draft.decision.action not in ("select", "compare")
    # What the employee gave stays visible as their own figure, and nothing is added up.
    for a in frame.money_assumptions():
        shown = calc.show(a.value, "money", a.currency)
        assert any(shown in r.text for r in draft.risks)
    results = {str(c.result) for c in draft.calculations}
    assert not results & {"910000.00", "510000.00", "270000.00", "130000.00", "500000.00"}


@pytest.mark.parametrize("question", OVER)
def test_a_supplied_cost_over_the_budget_is_said_whatever_the_wording(question: str) -> None:
    for rows in (PLANS, ()):
        _, draft = weigh(question, *rows)
        assert draft.decision.action == "replan"
        assert "over the approved budget by EUR 60,000" in draft.recommendation
        assert "60000.00" in {str(c.result) for c in draft.calculations}


@pytest.mark.parametrize("question", PARTS)
def test_a_part_of_the_cost_never_shows_that_the_step_is_affordable(question: str) -> None:
    for rows in (PLANS, ()):
        _, draft = weigh(question, *rows)
        assert draft.decision.action == "facts_only"
        assert "remaining_budget" not in kinds(draft)
        assert "within the approved budget" not in draft.recommendation
        assert any("total cost" in m for m in draft.missing)


@pytest.mark.parametrize("question", FITS)
def test_the_whole_cost_is_still_checked(question: str) -> None:
    _, draft = weigh(question, *PLANS)
    assert draft.decision.action == "facts_only" and draft.preferred is None
    assert "within the approved budget, with EUR 340,000 left" in draft.recommendation


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        (OVER[1], [("construction", "700000"), ("equipment", "210000")]),
        (OVER[3], [("construction", "700000"), ("equipment", "210000")]),
        (OVER[4], [("construction", "700000"), ("equipment", "210000")]),
        (OVER[6], [("Construction", "700000"), ("equipment", "210000")]),
        (OVER[9], [("construction", "700000"), ("equipment", "210000")]),
        (OVER[19], [("construction", "700000"), ("equipment", "210000")]),
        (f"{STEP} We need €700k for construction, and the equipment comes to €210k.",
         [("construction", "700000"), ("equipment", "210000")]),
        (f"{STEP} We need EUR 90,000 for vans and trailers and EUR 7,000 for permits.",
         [("vans and trailers", "90000"), ("permits", "7000")]),
    ],
)  # fmt: skip
def test_an_amount_is_named_by_what_it_is_for(
    question: str, expected: list[tuple[str, str]]
) -> None:
    frame = read(question)
    assert [(a.label, str(a.value)) for a in frame.assumptions] == expected


@pytest.mark.parametrize(
    "rows",
    [
        (("Construction", "700000"), ("Equipment", "210000")),
        (("amount", "700000"),),
        (("proposed investment", "700000"),),
        (("Amount", "700000"), ("Amount", "210000")),
        (("المبلغ", "700000"),),
        (("تكلفة البناء", "700000"), ("تكلفة المعدات", "210000")),
        # Named after what the money is for, not after the money a decision brings in.
        (("Sales office fit-out", "700000"),),
        (("Loan repayment", "700000"),),
    ],
)
def test_a_typed_cost_is_never_replaced_either(rows: Rows) -> None:
    for question in (STEP, STEP_AR):
        _, draft = weigh(question, *PLANS, assumptions=typed(*rows))
        assert draft.options == [] and draft.preferred is None
        assert draft.decision.action == "replan" and "EUR 60,000" in draft.recommendation


ARABIC_DIGITS = {**{ord(str(n)): 0x660 + n for n in range(10)}, ord(","): 0x66C}
ARABIC = [
    f"{STEP_AR} نحتاج EUR 700,000 للبناء وEUR 210,000 للمعدات.",
    f"{STEP_AR} نحتاج 700,000 يورو للبناء و210,000 يورو للمعدات.",
    f"{STEP_AR} نحتاج 700,000 يورو للبناء و210,000 يورو للمعدات.".translate(ARABIC_DIGITS),
    f"{STEP_AR} تكلفة البناء 700,000 يورو وتكلفة المعدات 210,000 يورو.",
    f"{STEP_AR} تكلفة البناء: EUR 700,000. تكلفة المعدات: EUR 210,000.",
    f"{STEP_AR} البناء يحتاج 700 ألف يورو والمعدات 210 آلاف يورو.",
    f"{STEP_AR} سيكلف البناء 700,000 يورو.",
    f"{STEP_AR} التكلفة 700 ألف يورو.",
    "هل نفتح مستودع أسوان بتكلفة 700,000 يورو؟",
]


@pytest.mark.parametrize("question", ARABIC)
def test_a_cost_given_in_arabic_is_never_replaced(question: str) -> None:
    frame, draft = weigh(question, *PLANS)
    assert "700000" in {str(a.value) for a in frame.money_assumptions()}
    assert draft.options == [] and draft.preferred is None
    assert draft.decision.action == "replan" and "EUR 60,000" in draft.recommendation
    assert "EUR 60,000" in render.headline(draft.decision, "ar")


@pytest.mark.parametrize(
    "more",
    [
        "",
        " Expected revenue is EUR 900,000.",
        " We expect EUR 900,000 in revenue.",
        " It should earn EUR 900,000.",
        " We could save EUR 90,000.",
        " We have a loan of EUR 300,000.",
        " A grant covers EUR 300,000.",
        " Customers owe us EUR 90,000.",
        " Customers would pay EUR 900,000 a year.",
        " It pays back EUR 90,000 a year.",
        " Our limit is EUR 650,000.",
        " The approved budget is EUR 640,000.",
        " EUR 640,000 is the approved budget.",
    ],
)
def test_a_documents_plans_are_still_compared_when_no_cost_is_supplied(more: str) -> None:
    _, draft = weigh(STEP + more, *PLANS)
    assert costs(draft) == {
        "Current plan": ("655000", "infeasible"), "Phased plan": ("500000", "feasible"),
    }  # fmt: skip
    assert (draft.decision.action, draft.preferred) == ("select", "Phased plan")


@pytest.mark.parametrize(
    "question",
    [
        f"{STEP} We need 700,000 for construction and 210,000 for equipment.",
        f"{STEP} Construction cost: 700,000. Equipment cost: 210,000.",
        f"{STEP} EUR 600,000 for construction and 210,000 for equipment.",
        f"{STEP} We need 700k for construction.",
        f"{STEP} Construction costs 700,000 pounds.",
        "Should we open the Aswan depot for 700,000 pounds?",
        f"{STEP_AR} نحتاج 700,000 جنيه للبناء.",
    ],
)
def test_a_cost_without_a_currency_is_asked_about_and_not_dropped(question: str) -> None:
    assert clarification(read(question)) == "In which currency are the amounts you gave?"


@pytest.mark.parametrize(
    "question",
    [
        f"{STEP} We need half a million euros for construction.",
        f"{STEP} Construction costs seven hundred thousand euros.",
    ],
)
def test_an_amount_in_words_is_asked_for_in_figures(question: str) -> None:
    asked = clarification(read(question))
    assert asked is not None and "in figures" in asked


@pytest.mark.parametrize(
    "question",
    [
        "Should we open the Aswan depot in 2027?",
        "Should we open the Aswan depot for 5,000 customers?",
        f"{STEP} We need 12,000 square metres.",
        f"{STEP} It would serve 40,000 orders and 1,200 customers.",
        f"{STEP} We decided this on 2027-03-01.",
        f"{STEP} See order 10234 for equipment.",
        "Which invoices above 5,000 are overdue?",
        "What did we spend on 12,000 orders in 2026?",
    ],
)
def test_a_number_that_is_no_amount_of_money_asks_for_no_currency(question: str) -> None:
    frame = read(question)
    assert frame.money_assumptions() == [] and clarification(frame) is None


@pytest.mark.parametrize(
    ("text", "value"),
    [("700.000 EUR", "700000"), ("EUR 700.000", "700000"), ("700 000 EUR", "700000"),
     ("EUR 1.250.000", "1250000"), ("EUR 700.50", "700.50"), ("EUR 0.7 million", "700000")],
)  # fmt: skip
def test_separators_never_shrink_an_amount(text: str, value: str) -> None:
    [cost] = read(f"{STEP} It will cost {text}.").money_assumptions()
    assert cost.value == Decimal(value)


def test_a_changed_amount_first_cost_is_recalculated() -> None:
    frame, _ = weigh(OVER[1], *PLANS)
    [construction, equipment] = frame.assumptions
    assert (construction.id, equipment.id) == ("a1", "a2")
    _, after = weigh(OVER[1], *PLANS, overrides={"a1": "600000"})
    assert after.decision.action == "facts_only" and after.options == []
    assert "remaining_budget" not in kinds(after)
    _, raised = weigh(
        f"{STEP} We need EUR 600,000 for construction. What if construction costs increase by "
        "10%?", *PLANS,
    )  # fmt: skip
    assert "EUR 20,000" in raised.recommendation and raised.options == []


def test_a_supplied_cost_without_a_budget_is_not_replaced() -> None:
    _, draft = weigh(OVER[1], *PLANS, budget=False)
    assert draft.options == [] and draft.decision.action == "unbudgeted"


# -- A2. a part of a cost never makes an option affordable -----------------------------------------

UNPROVEN = [
    # The part of another cost, or a cost no option can be told from.
    " Depot construction: EUR 600,000. Equipment: EUR 210,000. Site lease: EUR 650,000.",
    " Depot construction: EUR 600,000. Depot equipment: EUR 210,000. Site lease: EUR 650,000.",
    " Depot construction: EUR 600,000. Site lease: EUR 650,000.",
    " Depot: EUR 600,000. Equipment: EUR 210,000. Site lease: EUR 650,000.",
    " Depot: EUR 600,000. We also need EUR 210,000. Site lease: EUR 650,000.",
    " Depot: EUR 600,000. Running cost per month: EUR 12,000. Site lease: EUR 650,000.",
    # A name of its own that no word list holds.
    " Depot walls: EUR 600,000. Site lease: EUR 650,000.",
    " Depot walls: EUR 600,000. Depot roof: EUR 210,000. Site lease: EUR 650,000.",
    " Depot IT: EUR 600,000. Site lease: EUR 650,000.",
    # The employee says that it is not all of it.
    " Depot deposit: EUR 60,000. Site lease: EUR 650,000.",
    " Depot: EUR 600,000, excluding equipment. Site lease: EUR 650,000.",
    " Depot: EUR 600,000 for the first phase. Site lease: EUR 650,000.",
    " Depot: EUR 600,000 plus equipment. Site lease: EUR 650,000.",
    " Depot: EUR 600,000 (excl. equipment). Site lease: EUR 650,000.",
    " Depot: EUR 600,000; equipment extra. Site lease: EUR 650,000.",
    " The depot is EUR 600,000 if we skip the racks. The site lease is EUR 650,000.",
    " Depot: at least EUR 600,000. Site lease: EUR 650,000.",
    " Depot: EUR 600,000 per year. Site lease: EUR 650,000.",
    " Depot: EUR 600,000+. Site lease: EUR 650,000.",
    " Depot: EUR 600,000 to EUR 800,000. Site lease: EUR 650,000.",
    # And says so anywhere else, even beside a total.
    " Depot: EUR 600,000. Site lease: EUR 650,000. Equipment is not included.",
    " Total depot cost: EUR 600,000. Site lease: EUR 650,000. That does not include equipment.",
    " The depot is EUR 600,000 and the site lease is EUR 650,000, but the depot also needs vans.",
    # Amount first.
    " We need EUR 600,000 for the depot construction, EUR 210,000 for equipment and EUR 650,000 "
    "for the site lease.",
    " The depot needs EUR 600,000 for construction and EUR 210,000 for equipment. The site lease "
    "is EUR 650,000.",
    " Total depot construction cost: EUR 600,000. Site lease: EUR 650,000.",
]


@pytest.mark.parametrize("more", UNPROVEN)
@pytest.mark.parametrize("rows", [(), PLANS])
def test_a_part_never_makes_an_option_affordable(more: str, rows: Rows) -> None:
    _, draft = weigh(CHOICE + more, *rows)
    assert [o.name for o in draft.options] == ["open the Aswan depot", "lease a site"]
    depot, lease = draft.options
    assert depot.feasibility == "unknown" and lease.feasibility == "infeasible"
    assert draft.preferred is None and draft.decision.action not in ("select", "compare")
    assert "remaining_budget" not in kinds(draft) and "savings" not in kinds(draft)
    # The complete cost is asked for, and nothing was added up.
    assert "the complete cost of “open the Aswan depot”" in " ".join(draft.missing)
    assert "Open the Aswan depot” is not known" in draft.recommendation
    assert not {str(c.result) for c in draft.calculations} & {"810000.00", "170000.00"}


@pytest.mark.parametrize(
    ("question", "extra"),
    [
        (f"{CHOICE_AR} بناء المستودع: EUR 600,000. المعدات: EUR 210,000. إيجار الموقع: EUR "
         "650,000.", {}),
        (f"{CHOICE_AR} نحتاج 600,000 يورو لبناء المستودع و210,000 يورو للمعدات. إيجار الموقع "
         "650,000 يورو.", {}),
        (CHOICE_AR, {"assumptions": typed(("بناء المستودع", "600000"), ("المعدات", "210000"),
                                          ("إيجار الموقع", "650000"))}),
        (CHOICE, {"alternatives": ["Open the depot", "Lease a site"],
                  "assumptions": typed(("Depot construction", "600000"), ("Equipment", "210000"),
                                       ("Site lease", "650000"))}),
        (CHOICE, {"alternatives": ["Open the depot", "Lease a site"],
                  "assumptions": typed(("Open the depot", "600000"), ("Equipment", "210000"),
                                       ("Lease a site", "650000"))}),
        (CHOICE, {"alternatives": ["Open the depot", "Lease a site"],
                  "assumptions": typed(("Open the depot", "600000"), ("amount", "210000"),
                                       ("Lease a site", "650000"))}),
    ],
)  # fmt: skip
def test_a_part_proves_nothing_in_arabic_or_when_typed(
    question: str, extra: dict[str, Any]
) -> None:
    for rows in ((), PLANS):
        _, draft = weigh(question, *rows, **extra)
        depot, lease = draft.options
        assert depot.feasibility == "unknown" and lease.feasibility == "infeasible"
        assert draft.preferred is None and "remaining_budget" not in kinds(draft)
        assert "complete cost" in " ".join(draft.missing)


@pytest.mark.parametrize(
    "more",
    [
        " Depot construction: EUR 300,000. Site lease: EUR 600,000.",
        " Depot: EUR 300,000, excluding equipment. Site lease: EUR 600,000.",
        " Depot walls: EUR 300,000. Depot roof: EUR 10,000. Site lease: EUR 600,000.",
    ],
)
def test_the_other_option_is_not_preferred_while_a_supplied_cost_is_incomplete(more: str) -> None:
    """The lease fits, but the depot may cost less: the incomplete cost decides nothing."""

    _, draft = weigh(CHOICE + more)
    assert [o.feasibility for o in draft.options] == ["unknown", "feasible"]
    assert draft.preferred is None and draft.decision.action == "facts_only"
    assert "Lease a site” fits the approved budget" in draft.recommendation
    assert "complete cost of “Open the Aswan depot” is not known" in draft.recommendation
    ar = render.headline(draft.decision, "ar")
    assert "«lease a site»" in ar and "«open the Aswan depot»" in ar
    assert "savings" not in kinds(draft)


def test_an_unplaced_cost_may_belong_to_any_option() -> None:
    _, draft = weigh(f"{CHOICE} Depot: EUR 600,000. Lease: EUR 500,000. Equipment: EUR 210,000.")
    assert [o.feasibility for o in draft.options] == ["unknown", "unknown"]
    assert draft.preferred is None and draft.decision.action == "facts_only"
    assert "Equipment" in " ".join(t.text for o in draft.options for t in o.tradeoffs)
    # Read as a total, each option holds whatever the other figure is about.
    _, total = weigh(
        f"{CHOICE} Total depot cost: EUR 600,000. Total lease cost: EUR 650,000. Equipment: EUR "
        "210,000."
    )
    assert total.preferred == "open the Aswan depot"


def test_a_part_over_the_budget_still_rules_its_option_out() -> None:
    _, draft = weigh(f"{CHOICE} Depot construction: EUR 700,000. Site lease: EUR 600,000.")
    depot, lease = draft.options
    assert depot.feasibility == "infeasible" and lease.feasibility == "feasible"
    assert (draft.decision.action, draft.preferred) == ("select", "lease a site")
    assert "Depot construction" in " ".join(t.text for t in depot.tradeoffs)
    assert "savings" not in kinds(draft)
    _, split = weigh(
        f"{CHOICE} Depot construction: EUR 700,000. Depot equipment: EUR 210,000. Site lease: "
        "EUR 600,000."
    )
    assert split.preferred == "lease a site"


@pytest.mark.parametrize(
    ("question", "extra", "expected"),
    [
        (f"{CHOICE} Aswan depot: EUR 600,000. Lease: EUR 650,000.", {}, "open the Aswan depot"),
        (f"{CHOICE} The depot costs EUR 600,000 and the site lease costs EUR 650,000.", {},
         "open the Aswan depot"),
        (f"{CHOICE} We need EUR 600,000 for the depot and EUR 650,000 for the lease.", {},
         "open the Aswan depot"),
        (f"{CHOICE} EUR 700,000 for the depot, EUR 600,000 for the site lease.", {},
         "lease a site"),
        (f"{CHOICE} Total depot cost: EUR 600,000. Equipment: EUR 210,000. Total lease cost: EUR "
         "650,000.", {}, "open the Aswan depot"),
        (f"{CHOICE} Opening the depot: EUR 600,000. Leasing: EUR 650,000.", {},
         "open the Aswan depot"),
        (f"{CHOICE} Depot: EUR 600,000. Lease: EUR 650,000. Expected revenue: EUR 900,000.", {},
         "open the Aswan depot"),
        ("Should we pick plan A at EUR 600,000 or plan B at EUR 650,000?", {},
         "pick plan A at EUR 600,000"),
        (f"{CHOICE} EUR 600,000 for the depot versus EUR 650,000 for the lease.", {},
         "open the Aswan depot"),
        (f"{CHOICE} The depot would cost us EUR 600,000 while leasing would cost EUR 650,000.",
         {}, "open the Aswan depot"),
        # The part is itself the choice.
        ("Should we buy new equipment or repair the old equipment? New equipment: EUR 700,000. "
         "Repair: EUR 210,000.", {}, "repair the old equipment"),
        ("Should we build a depot or rent a site? Building: EUR 700,000. Rent: EUR 600,000.", {},
         "rent a site"),
        (CHOICE, {"alternatives": ["Small depot", "Large depot"],
                  "assumptions": typed(("Small depot", "300000"), ("Large depot", "700000"))},
         "Small depot"),
        (f"{STEP} Full plan: EUR 700,000. Phased plan: EUR 500,000.", {}, "Phased plan"),
        (f"{CHOICE_AR} مستودع أسوان: EUR 600,000. الموقع: EUR 650,000.", {}, "نفتح مستودع أسوان"),
    ],
)  # fmt: skip
def test_a_choice_between_whole_costs_is_still_decided(
    question: str, extra: dict[str, Any], expected: str
) -> None:
    _, draft = weigh(question, **extra)
    assert (draft.decision.action, draft.preferred) == ("select", expected)


@pytest.mark.parametrize(
    ("question", "action", "states"),
    [
        # What the model makes of the Arabic "do we open ..., for ...?" (real Qwen3-8B).
        ("Will we open the Aswan depot with EUR 700,000?", "replan", []),
        ("Would we open the Aswan depot for EUR 700,000?", "replan", []),
        ("Are we going to open the Aswan depot for EUR 700,000?", "replan", []),
        ("Will we build the Aswan depot? Construction will cost EUR 700,000.", "replan", []),
        ("Will we open the Aswan depot or lease a site? Depot construction: EUR 600,000. "
         "Equipment: EUR 210,000. Site lease: EUR 650,000.", "facts_only",
         ["unknown", "infeasible"]),
        ("Will we open the Aswan depot or lease a site? Depot: EUR 600,000. Site lease: EUR "
         "650,000.", "select", ["feasible", "infeasible"]),
    ],
)  # fmt: skip
def test_a_step_that_comes_with_its_cost_is_a_decision(
    question: str, action: str, states: list[str]
) -> None:
    for rows in ((), PLANS):
        frame, draft = weigh(question, *rows)
        assert frame.operation == ("choice" if states else "scenario")
        assert draft.decision.action == action
        assert [o.feasibility for o in draft.options] == states


def test_a_step_is_a_decision_when_its_costs_are_typed_beside_it() -> None:
    """The same step, and the same costs in the form's own fields."""

    parts = typed(("Construction", "700000"), ("Equipment", "210000"))
    whole = typed(("Depot", "600000"), ("Site lease", "650000"))
    for ask in ("Will", "Should"):
        frame, step = weigh(f"{ask} we open the Aswan depot?", *PLANS, assumptions=parts)
        assert (frame.operation, step.decision.action, step.options) == ("scenario", "replan", [])
        choice = f"{ask} we open the Aswan depot or lease a site?"
        _, unknown = weigh(choice, *PLANS, assumptions=parts)
        assert [o.feasibility for o in unknown.options] == ["unknown", "unknown"]
        assert unknown.preferred is None
        _, costed = weigh(choice, *PLANS, assumptions=whole)
        assert costed.preferred == "open the Aswan depot"
    # Without a currency it is asked about, and money that is no cost makes no decision.
    frame, _ = weigh("Will we open the Aswan depot for 700,000?")
    assert "currency" in (clarification(frame) or "")
    frame, _ = weigh("Will we open the Aswan depot? Expected revenue is EUR 900,000.")
    assert frame.factual


@pytest.mark.parametrize(
    "question",
    [
        "Will we open the Aswan depot?",
        "Will we open the Aswan depot on time? It costs EUR 700,000.",
        "Will we exceed the EUR 640,000 budget?",
        "Will we collect the EUR 90,000 from Boyd-Williams?",
        "Would we be paid EUR 90,000?",
        "Did we open the Aswan depot for EUR 700,000?",
        "When will we open the Aswan depot for EUR 700,000?",
        "Why will we open the Aswan depot for EUR 700,000?",
    ],
)
def test_a_question_about_what_happens_stays_factual(question: str) -> None:
    frame, draft = weigh(question, *PLANS)
    assert frame.factual and not draft.options and draft.preferred is None


def test_a_name_already_in_arabic_is_not_translated_again() -> None:
    """The real model turned the typed label for construction into an unrelated sentence."""

    frame, draft = weigh(STEP, assumptions=typed(("البناء", "700000"), ("Racking", "210000")))
    lead = render.headline(draft.decision, "ar")
    assert "«البناء»" in lead
    templates = {"recommendation/text": lead}
    assert briefs.translatable_names(draft, frame, templates) == ["Racking"]
    assert (
        "«البناء»"
        in briefs.arabic_table(templates, {"Racking": "الأرفف"}, {})["recommendation/text"]
    )


DISCOUNT = "Should we offer a 15% discount on a one-year contract or run a campaign?"


@pytest.mark.parametrize(
    ("given", "action", "states"),
    [
        # The campaign may cost less or more than it seems: the discount does not win by that.
        (" Discount: EUR 500,000. Campaign design: EUR 300,000. Campaign print: EUR 210,000.",
         "facts_only", ["feasible", "unknown"]),
        (" Discount: EUR 700,000. Campaign: EUR 600,000 excluding print.",
         "facts_only", ["infeasible", "unknown"]),
        # Only parts: the policy still answers what it can.
        (" Discount admin: EUR 9,000. Campaign design: EUR 300,000.",
         "seek_approval", ["unknown", "unknown"]),
        # Whole costs decide as before.
        (" Discount: EUR 500,000. Campaign: EUR 700,000.", "select", ["feasible", "infeasible"]),
        (" Discount: EUR 700,000. Campaign: EUR 710,000.", "replan", ["infeasible"] * 2),
    ],
)  # fmt: skip
def test_a_policy_in_play_does_not_complete_a_cost(
    given: str, action: str, states: list[str]
) -> None:
    frame = read(DISCOUNT + given)
    items = from_passages([TIERS], ["discount"], start=1, now=NOW, policy_epoch=1, policy=True)
    items += from_passages(
        [BUDGET], ["aswan", "depot"], start=20, now=NOW, policy_epoch=1, policy=False
    )
    draft = decide(frame, items, reconcile(items, TODAY, {"EUR"}), [], TODAY, [])
    assert draft.policy is not None
    assert [o.feasibility for o in draft.options] == states
    assert draft.decision.action == action
    assert bool(draft.preferred) is (action == "select")
    assert action == "replan" or "None of the costed options" not in draft.recommendation


def test_an_employees_own_costs_are_not_joined_by_a_documents_plans() -> None:
    """Both alternatives are priced: a plan nobody asked about is not a third one."""

    ask = f"{CHOICE} Aswan depot: EUR 700,000. Lease: EUR 650,000."
    _, draft = weigh(ask, *PLANS)
    assert [o.name for o in draft.options] == ["open the Aswan depot", "lease a site"]
    assert (draft.decision.action, draft.preferred) == ("replan", None)
    # Without costs of their own, the plans the document costs are still offered.
    _, unpriced = weigh(CHOICE, *PLANS)
    assert unpriced.preferred == "Phased plan"


def test_a_cost_left_out_elsewhere_does_not_come_from_other_words() -> None:
    _, draft = weigh(f"{STEP} It costs EUR 300,000. Demand is still unknown.")
    assert "within the approved budget" in draft.recommendation


def test_a_change_to_an_incomplete_cost_keeps_what_it_shows() -> None:
    ask = f"{CHOICE} Depot: EUR 600,000. Equipment: EUR 9,000. Site lease: EUR 100,000."
    _, before = weigh(ask)
    assert [o.feasibility for o in before.options] == ["unknown", "unknown"]
    _, after = weigh(f"{ask} What if depot costs increase by 10%?")
    assert [o.feasibility for o in after.options] == ["infeasible", "unknown"]
    assert after.preferred is None


@pytest.mark.parametrize(
    "piece", ["about ", "the ", "EUR 1 ", "1 000 ", "a total of ", "و ", "(", "for "]
)
def test_long_text_is_read_in_time(piece: str) -> None:
    began = time.perf_counter()
    read_frame(f"{STEP} {(piece * 2000)[:3900]} EUR 700,000 for construction.", None)
    assert time.perf_counter() - began < 2


def test_no_scenario_or_saving_is_worked_out_from_a_part() -> None:
    _, draft = weigh(
        f"{CHOICE} Depot construction: EUR 600,000. Site lease: EUR 650,000. What if the budget "
        "increases by 10%?"
    )
    text = " ".join(s.text for s in draft.scenarios)
    assert "Lease a site" in text or "Site lease" in text
    assert "depot" not in text.lower()
    assert "savings" not in kinds(draft)


def test_an_investment_is_not_ready_when_only_parts_of_its_cost_are_given() -> None:
    for question in (
        "Should we invest in the Aswan depot? Construction costs: EUR 300,000. Expected revenue: "
        "EUR 900,000. Market demand is growing.",
        "Should we spend EUR 300,000 on the Aswan depot? Equipment costs: EUR 210,000. Expected "
        "revenue: EUR 900,000. Market demand is growing.",
    ):
        _, draft = weigh(question, *PLANS)
        assert draft.options == [] and draft.preferred is None
        assert draft.decision.action == "gather" and "total costs" in draft.missing


# -- the plans of a document ------------------------------------------------------------------------


@pytest.mark.parametrize(
    "rows",
    [
        (("Construction", "600000"), ("Equipment", "210000")),
        (("Depot construction", "600000"), ("Depot equipment", "210000")),
        (("Phase 1", "600000"), ("Phase 2", "210000")),
    ],
)
def test_the_parts_in_a_documents_table_are_not_plans_to_choose(rows: Rows) -> None:
    _, one = weigh(STEP, *rows)
    assert one.options == [] and one.preferred is None
    _, choice = weigh(CHOICE, *rows)
    assert [o.name for o in choice.options] == ["open the Aswan depot", "lease a site"]
    assert choice.preferred is None and "remaining_budget" not in kinds(choice)


def test_a_documents_whole_plans_still_price_the_options_they_mean() -> None:
    ask = "Should we proceed with Aswan as planned, phase the opening, or delay?"
    _, plain = weigh(ask, *PLANS)
    assert costs(plain) == {
        "proceed with Aswan as planned": ("655000", "infeasible"),
        "phase the opening": ("500000", "feasible"), "delay": (None, "unknown"),
    }  # fmt: skip
    assert plain.preferred == "phase the opening"
    # A rate is background to a plan the document costs as a whole.
    _, rate = weigh(f"{ask} Cost per designer per year: EUR 62,000.", *PLANS)
    assert rate.preferred == "phase the opening"
    # A cost no option can be told from may come on top of any of them.
    _, more = weigh(f"{ask} We need EUR 210,000 for equipment.", *PLANS)
    assert more.preferred is None
    assert costs(more)["proceed with Aswan as planned"] == ("655000", "infeasible")
    assert costs(more)["phase the opening"] == ("500000", "unknown")


def test_a_documents_total_never_replaces_the_parts_given_for_an_option() -> None:
    _, draft = weigh(
        "Should we proceed with Aswan as planned, phase the opening, or delay? Phased equipment: "
        "EUR 210,000.",
        *PLANS,
    )
    assert costs(draft)["phase the opening"][1] == "unknown" and draft.preferred is None
