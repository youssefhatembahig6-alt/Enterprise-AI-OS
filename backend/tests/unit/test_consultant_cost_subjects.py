"""What a figure is about is settled before anything is worked out from it (Codex review 4 of
BUG-004).

* Two figures that both say what all of one thing costs contradict each other, whichever is
  larger and whether or not one of them is called the total.
* The cost of another depot, project or client is not the cost of the one asked about, although
  both names hold the same noun.
* Costs that the employee says are needed together, or are parts or revisions of one plan, are
  not a choice between plans.

Every case is composed, checked and read in English and Arabic, with and without a connected
forecast. Fictional names and figures."""

from __future__ import annotations

import copy
import dataclasses
import random
import time
from decimal import Decimal
from typing import Any

import pytest

from app.consultant import brief as briefs
from app.consultant import calc
from app.consultant.alternatives import together
from app.consultant.brief import BriefInconsistent, check_brief
from app.consultant.decide import Draft
from tests.unit.test_consultant_cost_evidence import (
    WHICH,
    WHICH_AR,
    WHICH_FITS,
    Case,
    costs,
    from_table,
    weigh,
    worked_out,
)
from tests.unit.test_consultant_costs import CHOICE, CHOICE_AR, PLANS, STEP, STEP_AR, typed

DEPOT, SITE = "open the Aswan depot", "lease a site"


def used(draft: Draft) -> set[str]:
    """The names of the figures that anything was worked out from."""

    return {i.label for c in draft.calculations for i in c.inputs}


def results(draft: Draft) -> set[str]:
    return {str(c.result) for c in draft.calculations}


# -- 1. two figures for all of one thing -------------------------------------------------------------

# The figures for the depot, each of which says what all of it costs.
RIVALS = [
    "Total depot cost: EUR {high}. Depot cost: EUR {low}.",
    "Depot cost: EUR {low}. Total depot cost: EUR {high}.",
    "Total depot cost: EUR {low}. Depot cost: EUR {high}.",
    "Total depot cost: EUR {high}. Aswan depot cost: EUR {low}.",
    "Total depot cost: EUR {high}. Cost of the depot: EUR {low}.",
    "Total depot cost: EUR {high}. The depot costs EUR {low}.",
    "The depot costs EUR {high} in total. The Aswan depot will cost EUR {low}.",
    "Total depot cost: EUR {high}. Actual depot cost: EUR {low}.",
    "Total depot cost: EUR {high}. Revised depot cost: EUR {low}.",
    "Original total depot cost: EUR {high}. Revised depot cost: EUR {low}.",
    "Total depot cost: EUR {high}. Depot estimate: EUR {low}.",
    "Total depot cost: EUR {high}. Depot price: EUR {low}.",
    "Overall depot cost: EUR {high}. Depot: EUR {low}.",
    "Depot cost: EUR {high}. Aswan depot cost: EUR {low}.",
    "Total depot cost: EUR {high}. Depot walls: EUR 90,000. Depot cost: EUR {low}.",
]


@pytest.mark.parametrize("rows", [(), PLANS])
@pytest.mark.parametrize("given", RIVALS)
def test_two_whole_costs_of_one_thing_decide_nothing(given: str, rows: Any) -> None:
    # Both amounts on one side of the budget, and one on each side.
    for low, high in (("470,000", "710,000"), ("470,000", "600,000"), ("596,500", "601,250")):
        text = given.format(low=low, high=high)
        for lease, state in (("615,000", "feasible"), ("650,000", "infeasible")):
            _, draft, brief = weigh(f"{CHOICE} {text} Site lease: EUR {lease}.", *rows)
            assert costs(draft) == {DEPOT: "unknown", SITE: state}, text
            assert draft.preferred is None and draft.decision.action == "facts_only"
            # Nothing is worked out from either figure, and nothing is saved compared with it.
            assert not any("epot" in c.label for c in draft.calculations)
            assert not {"savings", "what_if"} & {c.kind for c in draft.calculations}
            lead = brief["recommendation"]["text"]
            assert "contradict" in lead and "تتعارض" in brief["ar"]
            for amount in (low, high):
                assert f"EUR {amount}" in lead and f"EUR {amount}" in brief["ar"]
                assert any(f"EUR {amount}" in m for m in brief["missing"])
        _, step, alone = weigh(f"{STEP} {text}", *rows)
        assert step.options == [] and not worked_out(step) and not step.calculations
        lead = alone["recommendation"]["text"]
        assert "contradict" in lead and f"EUR {low}" in lead and f"EUR {high}" in lead


def test_the_two_reported_totals() -> None:
    for rows in ((), PLANS):
        _, draft, brief = weigh(
            f"{CHOICE} Total depot cost: EUR 710,000. Depot cost: EUR 470,000. Site lease: EUR "
            "615,000.", *rows)  # fmt: skip
        assert costs(draft) == {DEPOT: "unknown", SITE: "feasible"} and draft.preferred is None
        assert results(draft) == {"25000.00"} and "95,000" not in str(brief)
        _, draft, brief = weigh(
            f"{CHOICE} Total depot cost: EUR 600,000. Depot cost: EUR 470,000. Site lease: EUR "
            "650,000.", *rows)  # fmt: skip
        assert costs(draft) == {DEPOT: "unknown", SITE: "infeasible"} and draft.preferred is None
        assert results(draft) == {"10000.00"}
        assert not any(x in str(brief) for x in ("EUR 40,000", "EUR 50,000", "EUR 180,000"))


@pytest.mark.parametrize(
    ("question", "extra"),
    [
        (f"{CHOICE_AR} إجمالي تكلفة المستودع: EUR 600,000. تكلفة المستودع: EUR 470,000. إيجار "
         "الموقع: EUR 650,000.", {}),
        (f"{CHOICE_AR} تكلفة المستودع: 470,000 يورو. إجمالي تكلفة المستودع: 600,000 يورو. إيجار "
         "الموقع: 650,000 يورو.", {}),
        (f"{CHOICE_AR} إجمالي تكلفة المستودع: 600,000 يورو. تكلفة مستودع أسوان: 470,000 يورو. "
         "إيجار الموقع: 650,000 يورو.", {}),
        (f"{CHOICE_AR} إجمالي تكلفة المستودع: 600,000 يورو. التكلفة المعدلة للمستودع: 470,000 "
         "يورو. إيجار الموقع: 650,000 يورو.", {}),
        (CHOICE_AR, {"assumptions": typed(("إجمالي تكلفة المستودع", "600000"),
                                          ("تكلفة المستودع", "470000"), ("إيجار الموقع", "650000"))}),
        (CHOICE, {"assumptions": typed(("Total depot cost", "600000"), ("Depot cost", "470000"),
                                       ("Site lease", "650000"))}),
        (CHOICE, {"assumptions": typed(("Depot cost", "470000"), ("Site lease", "650000"),
                                       ("Total depot cost", "600000"))}),
        (f"{CHOICE} Total depot cost: EUR 600,000.",
         {"assumptions": typed(("Depot cost", "470000"), ("Site lease", "650000"))}),
        # The two scripts together: the Arabic name cannot be read as a part of the total.
        (f"{CHOICE} Total depot cost: EUR 600,000. تكلفة المستودع: EUR 470,000. Site lease: EUR "
         "650,000.", {}),
    ],
)  # fmt: skip
def test_rival_totals_are_found_in_arabic_and_in_typed_costs(
    question: str, extra: dict[str, Any]
) -> None:
    for rows in ((), PLANS):
        _, draft, brief = weigh(question, *rows, **extra)
        assert [o.feasibility for o in draft.options] == ["unknown", "infeasible"]
        assert draft.preferred is None and results(draft) == {"10000.00"}
        assert "contradict" in brief["recommendation"]["text"] and "تتعارض" in brief["ar"]
        assert any("470,000" in m and "600,000" in m for m in brief["missing"])


def test_a_figure_without_a_name_may_be_the_whole_cost() -> None:
    for more in ("It costs EUR 470,000.", "We need EUR 470,000.", "Total cost: EUR 470,000."):
        given = f"Total depot cost: EUR 600,000. {more}"
        _, draft, brief = weigh(f"{CHOICE} {given} Site lease: EUR 650,000.")
        assert costs(draft)[DEPOT] == "unknown" and draft.preferred is None, more
        assert "EUR 470,000" in brief["recommendation"]["text"]
        _, step, alone = weigh(f"{STEP} {given}")
        assert not step.calculations, more
        assert "EUR 470,000" in alone["recommendation"]["text"]


def test_a_correction_that_makes_two_totals() -> None:
    question = (f"{CHOICE} Total depot cost: EUR 600,000. Depot cost: EUR 600,000. Site lease: "
                "EUR 650,000.")  # fmt: skip
    for rows in ((), PLANS):
        frame, before, _ = weigh(question, *rows)
        assert before.preferred == DEPOT  # the same figure twice is one figure
        ids = {a.label: a.id for a in frame.assumptions}
        for label, value in (("Depot cost", "470000"), ("Total depot cost", "710000")):
            _, after, brief = weigh(question, *rows, overrides={ids[label]: value})
            assert after.preferred is None and costs(after)[DEPOT] == "unknown"
            assert "contradict" in brief["recommendation"]["text"]
            assert "savings" not in {c.kind for c in after.calculations}


def test_over_the_budget_on_either_figure() -> None:
    _, draft, brief = weigh(f"{CHOICE} Total depot cost: EUR 710,000. Depot cost: EUR 655,000. "
                            "Site lease: EUR 615,000.")  # fmt: skip
    assert costs(draft) == {DEPOT: "infeasible", SITE: "feasible"}
    # The lowest figure decides that, and nothing is said to be saved.
    assert results(draft) == {"15000.00", "25000.00"}
    assert any("confirmation of the cost" in m for m in brief["missing"])
    _, step, alone = weigh(f"{STEP} Total depot cost: EUR 710,000. Depot cost: EUR 655,000.")
    assert step.decision.action == "replan" and results(step) == {"15000.00"}
    assert "Even on the lowest figure" in alone["recommendation"]["text"]


# Lower figures that are inside the total, or say nothing about it.
INSIDE = [
    " Total depot cost: EUR 600,000. Depot walls: EUR 470,000.",
    " Total depot cost: EUR 600,000. Depot equipment: EUR 470,000.",
    " Total depot cost: EUR 600,000. Construction: EUR 470,000.",
    " Total depot cost: EUR 600,000. Zorbit: EUR 470,000.",
    " Total depot cost: EUR 600,000. Depot cost excluding equipment: EUR 470,000.",
    " Total depot cost: EUR 600,000. First instalment for the depot: EUR 470,000.",
    " Total depot cost: EUR 600,000, of which EUR 470,000 is for the depot walls.",
    " Total depot cost: EUR 600,000. Depot running cost: EUR 47,000 per month.",
    " Total depot cost: EUR 600,000. Depot cost: EUR 600,000.",
    " Total depot cost: EUR 600,000. Approved depot budget: EUR 640,000.",
    # A list whose lines come to the total: the depot is one line of it.
    " Depot: EUR 470,000. Depot equipment: EUR 130,000. Total cost of the depot: EUR 600,000.",
    " Depot: EUR 400,000. Racking: EUR 120,000. Shelving: EUR 80,000. Total depot cost: EUR "
    "600,000.",
]


@pytest.mark.parametrize("given", INSIDE)
def test_a_part_of_a_total_does_not_contradict_it(given: str) -> None:
    for rows in ((), PLANS):
        _, draft, brief = weigh(f"{CHOICE}{given} Site lease: EUR 650,000.", *rows)
        assert costs(draft) == {DEPOT: "feasible", SITE: "infeasible"}
        assert draft.preferred == DEPOT and {"40000.00", "10000.00"} <= results(draft)
        assert "contradict" not in brief["recommendation"]["text"]
        _, step, alone = weigh(STEP + given, *rows)
        assert step.options == [] and results(step) == {"40000.00"}
        assert "EUR 40,000 left" in alone["recommendation"]["text"]


def test_other_periods_and_currencies_are_no_rival() -> None:
    _, draft, brief = weigh(f"{CHOICE} Total depot cost: EUR 600,000. Depot cost: USD 470,000. "
                            "Site lease: EUR 650,000.")  # fmt: skip
    assert "contradict" not in brief["recommendation"]["text"]
    assert not any(c.currency == "USD" for c in draft.calculations)
    _, draft, brief = weigh(f"{CHOICE} Total depot cost: EUR 600,000. Depot cost in 2027: EUR "
                            "300,000. Site lease: EUR 650,000.")  # fmt: skip
    assert draft.preferred == DEPOT and "contradict" not in brief["recommendation"]["text"]


# -- 2. a cost of something else ---------------------------------------------------------------------

LEASE = " Site lease: EUR 650,000."
# A cost that names another depot than the one the question is about.
OTHERS = [
    "Cairo depot: EUR 900,000.",
    "The Cairo depot: EUR 900,000.",
    "The Cairo depot costs EUR 900,000.",
    "Total Cairo depot cost: EUR 900,000.",
    "Cost of the Cairo depot: EUR 900,000.",
    "EUR 900,000 for the Cairo depot.",
    "Depot in Cairo: EUR 900,000.",
    "Port Said depot: EUR 900,000.",
    "Norvale depot: EUR 900,000.",
    "Cairo depot construction: EUR 900,000.",
    "Construction of the Cairo depot: EUR 900,000.",
    "Cairo depot walls: EUR 900,000.",
]


@pytest.mark.parametrize("rows", [(), PLANS])
@pytest.mark.parametrize("other", OTHERS)
def test_the_cost_of_another_depot_says_nothing_about_this_one(other: str, rows: Any) -> None:
    label = "Cairo" if "Cairo" in other else other.split()[0]
    # Alone: the cost asked about is not known.
    _, draft, brief = weigh(f"{STEP} {other}", *rows)
    assert not any(label in name for name in used(draft))
    assert not any(label in o.name for o in draft.options)
    lead = brief["recommendation"]["text"]
    assert "over the approved budget" not in lead or rows
    if not rows:
        assert not draft.calculations and draft.decision.action == "facts_only"
        assert label in lead and "not used" in lead and label in brief["ar"]
        assert any("expected cost" in m or "total cost" in m for m in brief["missing"])
    # Beside a cost of its own, in either order.
    for own in ("Aswan depot: EUR 600,000.", "Total Aswan depot cost: EUR 600,000."):
        for given in (f"{own} {other}", f"{other} {own}"):
            _, draft, brief = weigh(f"{CHOICE} {given}{LEASE}", *rows)
            assert not any(label in name for name in used(draft)), given
            depot, site = draft.options
            assert site.feasibility == "infeasible" and depot.feasibility != "infeasible"
            assert "260,000" not in str(brief["options"]) + str(brief["calculations"])
            assert label in str(brief["risks"])


def test_the_reported_depots() -> None:
    for rows in ((), PLANS):
        for article in ("", "The "):
            _, draft, brief = weigh(
                f"{CHOICE} Aswan depot: EUR 600,000. {article}Cairo depot: EUR 900,000. Site "
                "lease: EUR 650,000.", *rows)  # fmt: skip
            assert costs(draft) == {DEPOT: "feasible", SITE: "infeasible"}
            assert draft.preferred == DEPOT
            assert results(draft) == {"40000.00", "10000.00", "50000.00"}
            # It stays visible, with why it was not used.
            assert any("Cairo depot" in r["text"] and "not used" in r["text"]
                       for r in brief["risks"])  # fmt: skip


# (question, costs, the option that fits): identifiers of many kinds that share a noun.
ENTITIES: list[tuple[str, str, str]] = [
    ("Should we open the Northgate depot or lease a site?",
     "Northgate depot: EUR 600,000. Northfield depot: EUR 900,000.", "open the Northgate depot"),
    ("Should we fund the Heron initiative or hire a studio?",
     "Heron initiative: EUR 600,000. Falcon initiative: EUR 900,000.", "fund the Heron initiative"),
    ("Should we fund Project Heron or hire a studio?",
     "Project Heron: EUR 600,000. Project Falcon: EUR 900,000.", "fund Project Heron"),
    ("Should we renew the Solano Foods contract or hire a studio?",
     "Solano Foods contract: EUR 600,000. Nadir Foods contract: EUR 900,000.",
     "renew the Solano Foods contract"),
    ("Should we refit Branch 7 or hire a studio?",
     "Branch 7: EUR 600,000. Branch 12: EUR 900,000.", "refit Branch 7"),
    ("Should we open depot A or hire a studio?",
     "Depot A: EUR 600,000. Depot B: EUR 900,000.", "open depot A"),
    ("Should we expand in Tanta or hire a studio?",
     "Tanta expansion: EUR 600,000. Minya expansion: EUR 900,000.", "expand in Tanta"),
    ("should we open the aswan depot or hire a studio?",
     "aswan depot: EUR 600,000. cairo depot: EUR 900,000.", "open the aswan depot"),
]  # fmt: skip


@pytest.mark.parametrize(("question", "given", "fits"), ENTITIES)
def test_an_identifier_tells_apart_what_a_noun_does_not(
    question: str, given: str, fits: str
) -> None:
    first, second = (part.strip() + "." for part in given.rstrip(".").split(". "))
    rest = " Studio hire: EUR 650,000." if "studio" in question else LEASE
    for costs_given in (f"{first} {second}", f"{second} {first}"):
        for rows in ((), PLANS):
            _, draft, brief = weigh(f"{question} {costs_given}{rest}", *rows)
            assert draft.preferred == fits and results(draft) == {
                "40000.00", "10000.00", "50000.00"}  # fmt: skip
            assert "900,000" in str(brief["risks"])
    # Alone, the other one shows nothing about what is asked.
    main = question.split(" or ")[0] + "?"
    _, draft, brief = weigh(f"{main} {second}")
    assert draft.calculations == [] and "900,000" in str(brief["risks"])
    assert "over the approved budget" not in brief["recommendation"]["text"]


@pytest.mark.parametrize(
    ("question", "extra"),
    [
        (f"{CHOICE_AR} مستودع أسوان: 600,000 يورو. مستودع القاهرة: 900,000 يورو. إيجار الموقع: "
         "650,000 يورو.", {}),
        (f"{CHOICE_AR} تكلفة مستودع القاهرة: 900,000 يورو. تكلفة مستودع أسوان: 600,000 يورو. "
         "إيجار الموقع: 650,000 يورو.", {}),
        (f"{CHOICE_AR} مستودع أسوان: 600,000 يورو. المستودع في القاهرة: 900,000 يورو. إيجار "
         "الموقع: 650,000 يورو.", {}),
        (CHOICE_AR, {"assumptions": typed(("مستودع أسوان", "600000"), ("مستودع القاهرة", "900000"),
                                          ("إيجار الموقع", "650000"))}),
        (CHOICE, {"assumptions": typed(("Aswan depot", "600000"), ("Cairo depot", "900000"),
                                       ("Site lease", "650000"))}),
        (f"{CHOICE} Aswan depot: EUR 600,000.",
         {"assumptions": typed(("Cairo depot", "900000"), ("Site lease", "650000"))}),
    ],
)  # fmt: skip
def test_another_depot_in_arabic_and_in_typed_costs(question: str, extra: dict[str, Any]) -> None:
    for rows in ((), PLANS):
        frame, draft, _ = weigh(question, *rows, **extra)
        assert [o.feasibility for o in draft.options] == ["feasible", "infeasible"]
        assert draft.preferred == draft.options[0].name
        assert results(draft) == {"40000.00", "10000.00", "50000.00"}
        # Changing the other depot's cost changes nothing; changing its own does.
        by_value = {int(a.value): a.id for a in frame.assumptions}
        _, same, _ = weigh(question, *rows, **extra, overrides={by_value[900000]: "10000"})
        assert same.preferred == draft.preferred and results(same) == results(draft)
        _, dear, _ = weigh(question, *rows, **extra, overrides={by_value[600000]: "700000"})
        assert dear.preferred is None and "60000.00" in results(dear)


def test_a_mixed_language_name_is_asked_about() -> None:
    for question in (
        f"{STEP} مستودع القاهرة: EUR 900,000.",
        f"{STEP_AR} Cairo depot: EUR 900,000.",
    ):
        _, draft, brief = weigh(question)
        assert not draft.calculations and draft.preferred is None
        assert any("EUR 900,000" in m for m in brief["missing"])


def test_what_cannot_be_placed_is_asked_about() -> None:
    # A joint cost, a near spelling, a description that may be of the same depot, another kind of
    # place, and names beside a bare name of the one asked about.
    for given in (
        "Cairo and Aswan depots: EUR 900,000.",
        "Aswann depot: EUR 900,000.",
        "Refrigerated depot: EUR 900,000.",
        "Cairo branch: EUR 900,000.",
        "Aswan: EUR 600,000. Cairo: EUR 900,000.",
    ):
        _, draft, brief = weigh(f"{STEP} {given}")
        assert not draft.calculations and draft.decision.action == "facts_only", given
        assert any("EUR 900,000" in m for m in brief["missing"]), given
        assert "is over" not in brief["recommendation"]["text"]
        _, draft, _ = weigh(f"{CHOICE} {given} Site lease: EUR 650,000.")
        assert draft.preferred is None and costs(draft)[DEPOT] == "unknown", given


def test_costs_of_the_depot_asked_about_are_still_its_own() -> None:
    for given, state in (
        ("Aswan depot: EUR 700,000.", "infeasible"),
        ("New depot: EUR 700,000.", "infeasible"),
        ("Depot in Aswan: EUR 700,000.", "infeasible"),
        ("The proposed Aswan depot costs EUR 700,000.", "infeasible"),
        ("Aswan depot construction: EUR 700,000.", "infeasible"),
        ("Depot groundworks: EUR 700,000.", "infeasible"),
        ("Groundworks for the Aswan depot: EUR 700,000.", "infeasible"),
        ("Aswan depot: EUR 600,000.", "feasible"),
        ("New Aswan depot: EUR 600,000.", "feasible"),
    ):
        _, draft, _ = weigh(f"{CHOICE} {given} Site lease: EUR 610,000.")
        assert costs(draft)[DEPOT] == state, given
        _, step, _ = weigh(f"{STEP} {given}")
        assert results(step) == {"60000.00" if state == "infeasible" else "40000.00"}, given


def test_two_named_places_are_still_compared() -> None:
    for question, over, fits in (
        ("Should we open the Aswan depot or the Cairo depot? Aswan depot: EUR 600,000. Cairo "
         "depot: EUR 900,000.", "the Cairo depot", DEPOT),
        ("Should we expand in Tanta or in Minya? Minya: EUR 900,000. Tanta: EUR 600,000.",
         "in Minya", "expand in Tanta"),
        ("Which depot should we open, Aswan or Cairo? Cairo depot: EUR 900,000. Aswan depot: EUR "
         "600,000.", "Cairo", "Aswan"),
        ("Should we open the Northgate depot or the Northfield depot? Northfield depot: EUR "
         "900,000. Northgate depot: EUR 600,000.", "the Northfield depot",
         "open the Northgate depot"),
        ("هل نفتح مستودع أسوان أم مستودع القاهرة؟ مستودع القاهرة: 900,000 يورو. مستودع أسوان: "
         "600,000 يورو.", "مستودع القاهرة", "نفتح مستودع أسوان"),
    ):  # fmt: skip
        _, draft, _ = weigh(question)
        found = costs(draft)
        assert len(found) == 2 and draft.preferred is not None, question
        assert results(draft) == {"260000.00", "40000.00", "300000.00"}, question
        assert next(o.name for o in draft.options if o.feasibility == "infeasible").endswith(
            over.removeprefix("the ")), question  # fmt: skip
        assert draft.preferred.endswith(fits.split()[-1]), question
    # A second figure is about the place it names, not about both.
    _, draft, brief = weigh(
        "Should we open the Aswan depot or the Cairo depot? Total Cairo depot cost: EUR 900,000. "
        "Cairo depot cost: EUR 500,000. Aswan depot: EUR 600,000."
    )
    assert costs(draft) == {DEPOT: "feasible", "the Cairo depot": "unknown"}
    assert draft.preferred is None and "contradict" in brief["recommendation"]["text"]


def test_a_document_row_about_another_depot_prices_nothing() -> None:
    for label in ("Cairo depot", "Depot in Cairo", "Cairo depot walls"):
        for amount in ("900000", "500000"):
            _, draft, _ = weigh(CHOICE, (label, amount), ("Site lease", "650000"))
            assert costs(draft) == {DEPOT: "unknown", SITE: "infeasible"}, (label, amount)
            assert label not in used(draft) and draft.preferred is None
    _, draft, _ = weigh(CHOICE, ("Cairo depot", "900000"), ("Aswan depot", "600000"),
                        ("Site lease", "650000"))  # fmt: skip
    assert costs(draft) == {DEPOT: "feasible", SITE: "infeasible"} and draft.preferred == DEPOT
    # Two named places in the question are priced by their own rows.
    _, draft, _ = weigh("Should we open the Aswan depot or the Cairo depot?",
                        ("Cairo depot", "900000"), ("Aswan depot", "600000"))  # fmt: skip
    assert costs(draft) == {DEPOT: "feasible", "the Cairo depot": "infeasible"}
    # A table about other depots gives the question no options.
    draft = from_table(
        STEP, "Option | Cost (EUR)", "Cairo depot | 500,000", "Luxor depot | 700,000"
    )
    assert draft.options == [] and draft.preferred is None and not draft.calculations


def test_a_model_cannot_put_another_depot_forward() -> None:
    says = ("Open the Cairo depot", "Open the Aswan depot", "Cairo depot")
    for rows in ((), PLANS):
        _, draft, _ = weigh(f"{STEP} Cairo depot: EUR 500,000.", *rows, says=says)
        assert not any("Cairo" in o.name for o in draft.options)
        assert not any("Cairo" in name for name in used(draft))


# -- 3. needed together, or one thing ----------------------------------------------------------------

BOTH = "Safety plan: EUR 670,000. Drainage plan: EUR 410,000."
JOINT = [
    f"We need both the safety plan and the drainage plan. {BOTH}",
    f"These are the components of a single plan. {BOTH}",
    f"{BOTH} We need both.",
    f"{BOTH} Both are required.",
    f"{BOTH} Both plans are needed.",
    f"{BOTH} The safety plan and the drainage plan are both mandatory.",
    f"{BOTH} We need the safety plan and the drainage plan.",
    f"{BOTH} We must do both.",
    f"{BOTH} We will fund both of them.",
    f"{BOTH} They are parts of the same plan.",
    f"{BOTH} Both are included in one plan.",
    f"{BOTH} The plan includes a safety plan and a drainage plan.",
    f"{BOTH} One plan covers both.",
    f"{BOTH} They have to be done together.",
    f"{BOTH} These are not alternatives.",
    f"{BOTH} Neither can be skipped.",
    f"{BOTH} The safety plan is required. The drainage plan is required too.",
    f"{BOTH} The drainage plan is part of the safety plan.",
    f"{BOTH} نحتاج إلى كليهما.",
    f"{BOTH} هذه مكونات خطة واحدة.",
]


@pytest.mark.parametrize("rows", [(), PLANS])
@pytest.mark.parametrize("given", JOINT)
def test_costs_that_are_needed_together_are_no_choice(given: str, rows: Any) -> None:
    hostile = ("Safety plan", "Drainage plan", "Choose the drainage plan", "Do safety first")
    for text in (given, given.replace("afety", "orbit").replace("rainage", "uaxel")):
        for says in ((), hostile):
            _, draft, brief = weigh(f"{WHICH} {text}", *rows, says=says)
            assert draft.options == [] and draft.preferred is None, text
            assert not worked_out(draft), text
            # The one that is over by itself is still said to be: both have to be paid.
            assert results(draft) == {"30000.00"}
            assert not any(x in str(brief) for x in ("230,000", "260,000", "1,080,000"))
            assert any("options being considered" in m for m in brief["missing"])
            lead = brief["recommendation"]["text"]
            assert "preferred" not in lead.replace("none is preferred", "").replace(
                "nothing is preferred", ""), lead  # fmt: skip


def test_needed_together_in_typed_costs_and_in_arabic() -> None:
    rows_en = typed(("Safety plan", "670000"), ("Drainage plan", "410000"))
    rows_ar = typed(("خطة السلامة", "670000"), ("خطة الصرف", "410000"))
    given_ar = "خطة السلامة: 670,000 يورو. خطة الصرف: 410,000 يورو."
    cases: list[Case] = [
        (f"{WHICH} We need both.", {"assumptions": rows_en}),
        (f"{WHICH} These are the components of a single plan.", {"assumptions": rows_en}),
        (f"{WHICH_AR} نحتاج إلى خطة السلامة وخطة الصرف معًا. {given_ar}", {}),
        (f"{WHICH_AR} {given_ar} نحتاج إلى كلتيهما.", {}),
        (f"{WHICH_AR} {given_ar} كلتاهما مطلوبتان.", {}),
        (f"{WHICH_AR} {given_ar} هذه أجزاء من خطة واحدة.", {}),
        (f"{WHICH_AR} {given_ar} الخطة تشمل خطة السلامة وخطة الصرف.", {}),
        (f"{WHICH_AR} نحتاج إلى كلتيهما.", {"assumptions": rows_ar}),
    ]
    for question, extra in cases:
        for rows in ((), PLANS):
            _, draft, _ = weigh(question, *rows, **extra)
            assert draft.options == [] and draft.preferred is None, question
            assert not worked_out(draft), question


def test_an_order_between_things_that_are_both_needed_saves_nothing() -> None:
    _, draft, brief = weigh("Which should we fund first, walls or roof? We need both. Walls: EUR "
                            "700,000. Roof: EUR 210,000.")  # fmt: skip
    assert draft.preferred is None and "savings" not in {c.kind for c in draft.calculations}
    assert "490,000" not in str(brief)


# Words like those above that do not say so.
APART = [
    "Either plan is acceptable.",
    "We need only one of them.",
    "We do not need both.",
    "We cannot afford both.",
    "لا نحتاج إلى كليهما.",
    "يكفي واحد منهما.",
]
# Nor do these, but they do not say that one may be taken without the other either.
BESIDE = [
    "Do we need both?",
    "These are two independent proposals.",
    "These are not parts of one plan; they are separate proposals.",
    "We need both speed and quality.",
    "Both were costed by the same contractor.",
    "Both plans include the same components.",
    "Each plan is made up of three parts.",
    "Both plans were reviewed last week.",
    "We are considering both.",
    "The Orlop plan is cheaper but a permit is required.",
    "We need a decision and a start date.",
    "Both are required to have an inspection.",
]
UNKNOWN = {
    "Both were costed by the same contractor.",
    "Both plans include the same components.",
    "Each plan is made up of three parts.",
    "Both are required to have an inspection.",
}


@pytest.mark.parametrize("said", APART)
def test_a_real_choice_between_plans_is_still_made(said: str) -> None:
    given = "Brindle plan: EUR 700,000. Orlop plan: EUR 210,000."
    for text in (f"{WHICH} {given} {said}", f"{said} {WHICH} {given}"):
        if said.endswith("?") and text.startswith(said):
            continue  # another question first
        _, draft, _ = weigh(text)
        assert costs(draft) == {"Brindle plan": "infeasible", "Orlop plan": "feasible"}, text
        assert draft.preferred == "Orlop plan"
        assert results(draft) == {"60000.00", "430000.00", "490000.00"}


@pytest.mark.parametrize("said", BESIDE)
def test_plans_known_only_from_their_costs_are_asked_about(said: str) -> None:
    given = "Brindle plan: EUR 700,000. Orlop plan: EUR 210,000."
    _, draft, brief = weigh(f"{WHICH} {given} {said}")
    assert draft.options == [] and draft.preferred is None and "savings" not in worked_out(draft)
    assert "whether they are alternatives" in brief["recommendation"]["text"]
    # The same words beside a choice that the question names. What is not known to leave that choice
    # open is asked about, and "only one of them" settles it.
    named = f"Should we choose the Brindle plan or the Orlop plan? {given} {said}"
    if said in UNKNOWN:
        _, draft, _ = weigh(named)
        assert draft.options == [] and draft.preferred is None and not worked_out(draft)
        if "required" in said:  # which "only one" may not take back
            return
        named += " We need only one of them."
    _, draft, _ = weigh(named)
    assert draft.preferred is not None and "Orlop plan" in draft.preferred
    assert results(draft) == {"60000.00", "430000.00", "490000.00"}


def test_typed_options_are_the_employees_own() -> None:
    _, draft, _ = weigh(WHICH, alternatives=["Safety plan", "Drainage plan"],
                        assumptions=typed(("Safety plan", "670000"), ("Drainage plan", "410000"))
                        )  # fmt: skip
    assert draft.preferred == "Drainage plan"


def test_only_the_ones_named_are_needed_together() -> None:
    given = ("Safety plan: EUR 90,000. Drainage plan: EUR 80,000. Brindle plan: EUR 700,000. Orlop "
             "plan: EUR 210,000.")  # fmt: skip
    need = "We need both the safety plan and the drainage plan."
    _, draft, brief = weigh(f"{WHICH} {need} {given}")
    # Nothing says that the other two compete, so none of the four is an option.
    assert draft.options == [] and draft.preferred is None
    lead = brief["recommendation"]["text"]
    assert "“Safety plan” and “Drainage plan” are needed together" in lead
    assert "“Brindle plan” is over the approved budget by EUR 60,000" in lead
    # The two that the question names still compete. What is needed besides them has a cost too, so
    # the price of the cheaper one does not show that the decision fits the budget.
    asked = "Should we choose the Brindle plan or the Orlop plan?"
    _, draft, brief = weigh(f"{asked} {need} {given}")
    assert list(costs(draft)) == ["choose the Brindle plan", "the Orlop plan"]
    assert list(costs(draft).values()) == ["infeasible", "unknown"] and draft.preferred is None
    assert not worked_out(draft) and "to be paid as well" in brief["recommendation"]["text"]
    assert "already include Safety plan (EUR 90,000), Drainage plan" in " ".join(draft.missing)


@pytest.mark.parametrize(
    "included",
    [
        "The total price of each option includes all mandatory expenses.",
        "Both prices already include the safety plan and the drainage plan.",
    ],
)
def test_what_is_needed_with_every_option_can_be_in_the_price(included: str) -> None:
    given = ("Safety plan: EUR 90,000. Drainage plan: EUR 80,000. Brindle plan: EUR 700,000. Orlop "
             "plan: EUR 210,000.")  # fmt: skip
    need = "We need both the safety plan and the drainage plan."
    asked = "Should we choose the Brindle plan or the Orlop plan?"
    _, draft, _ = weigh(f"{asked} {need} {included} {given}")
    assert list(costs(draft).values()) == ["infeasible", "feasible"]
    assert draft.preferred == "the Orlop plan"
    assert results(draft) == {"60000.00", "430000.00", "490000.00"}


@pytest.mark.parametrize(
    "given",
    [
        "Original plan: EUR 700,000. Revised plan: EUR 600,000.",
        "Original plan: EUR 700,000. Current plan: EUR 600,000.",
        "Current plan: EUR 700,000. Revised plan: EUR 600,000.",
        "Initial plan: EUR 700,000. Final plan: EUR 600,000.",
        "The revised plan replaces the original plan. Original plan: EUR 700,000. Revised plan: "
        "EUR 600,000.",
        "The Orlop plan is a revision of the Brindle plan. Brindle plan: EUR 700,000. Orlop plan: "
        "EUR 600,000.",
        "The Orlop plan replaces the Brindle plan. Brindle plan: EUR 700,000. Orlop plan: EUR "
        "600,000.",
        "الخطة الأصلية: 700,000 يورو. الخطة المعدلة: 600,000 يورو.",
    ],
)
def test_a_revision_of_a_plan_is_not_another_plan(given: str) -> None:
    question = WHICH_AR if given.startswith("ال") else WHICH
    for rows in ((), PLANS):
        _, draft, brief = weigh(f"{question} {given}", *rows)
        assert draft.options == [] and draft.preferred is None
        assert not worked_out(draft) and "100,000" not in str(brief)


def test_a_revision_beside_a_real_alternative() -> None:
    given = "Original plan: EUR 700,000. Revised plan: EUR 600,000. Phased plan: EUR 500,000."
    _, draft, brief = weigh(f"{WHICH} {given}")
    # One plan with two figures, and another: the first has no settled cost.
    assert costs(draft) == {"Revised plan": "unknown", "Phased plan": "feasible"}
    assert draft.preferred is None and "contradict" in brief["recommendation"]["text"]
    assert "savings" not in {c.kind for c in draft.calculations}


def test_two_versions_that_the_employee_offers_are_a_choice() -> None:
    given = "Original plan: EUR 700,000. Revised plan: EUR 600,000."
    for question in ("Should we choose the original plan or the revised plan?",
                     "Which of these should we choose?"):  # fmt: skip
        _, draft, _ = weigh(f"{question} {given}")
        assert sorted(o.feasibility for o in draft.options) == ["feasible", "infeasible"]
        assert "evised plan" in str(draft.preferred)


def test_a_document_that_prices_both_needed_plans_gives_no_choice() -> None:
    table = ("Plan | Cost (EUR)", "Safety plan | 600,000", "Drainage plan | 410,000")
    said = from_table(f"{WHICH_FITS} We need both the safety plan and the drainage plan.", *table)
    assert said.options == [] and said.preferred is None and not worked_out(said)
    free = from_table(WHICH_FITS, "Plan | Cost (EUR)", "Brindle | 700,000", "Orlop | 410,000")
    assert free.preferred == "Orlop"


def test_plans_told_only_by_their_names_say_what_was_assumed() -> None:
    _, draft, brief = weigh(f"{WHICH} Safety plan: EUR 670,000. Drainage plan: EUR 410,000.")
    assert draft.preferred == "Drainage plan"
    assert any("read as alternatives" in r["text"] and "Safety plan" in r["text"]
               for r in brief["reconsider_if"])  # fmt: skip


# -- 4. a disputed figure is the one that was given --------------------------------------------------


def composed(question: str, *rows: tuple[str, str]) -> tuple[Draft, dict[str, Any]]:
    _, draft, brief = weigh(question, *rows)
    out = {k: v for k, v in brief.items() if k != "ar"}
    check_brief(out, draft)  # as it was published
    return draft, out


DISPUTE = (f"{CHOICE} Total depot cost: EUR 600,000. Depot construction: EUR 700,000. Site lease: "
           "EUR 650,000.")  # fmt: skip


@pytest.mark.parametrize(
    ("field", "value"),
    [("value", "530000"), ("value", "600000.01"), ("currency", "USD"), ("currency", None),
     ("id", "a9"), ("label", "Total cost")],
)  # fmt: skip
@pytest.mark.parametrize("at", [0, 1])
def test_a_changed_disputed_figure_is_refused(field: str, value: Any, at: int) -> None:
    draft, brief = composed(DISPUTE)
    assert {i.ref for i in draft.disputed} == {"a1", "a2"}
    changed = copy.deepcopy(brief)
    changed["assumptions"][at][field] = value
    with pytest.raises(BriefInconsistent, match="not a figure that was given"):
        check_brief(changed, draft)


def test_a_disputed_figure_must_cite_its_own_source() -> None:
    draft, brief = composed(DISPUTE)
    first, *rest = draft.disputed
    for ref in ("a2", "a3", "e1", "k1", None, "a99"):
        moved = dataclasses.replace(first, ref=ref)
        wrong = dataclasses.replace(draft, disputed=(moved, *rest))
        with pytest.raises(BriefInconsistent, match="not a figure that was given"):
            check_brief(brief, wrong)


def test_a_disputed_figure_of_a_document_is_checked_against_its_row() -> None:
    question = "Should we proceed as planned or phase the opening?"
    rows = (("Current plan", "655000"), ("Phased plan", "500000"), ("Phased plan", "660000"))
    draft, brief = composed(question, *rows)
    refs = [i.ref for i in draft.disputed]
    assert len(refs) == 2 and all(str(r).startswith("e") for r in refs)
    first, second = draft.disputed
    for wrong in (dataclasses.replace(first, value=Decimal("510000")),
                  dataclasses.replace(first, ref=second.ref),
                  dataclasses.replace(first, ref="e99")):  # fmt: skip
        with pytest.raises(BriefInconsistent, match="not a figure that was given"):
            check_brief(brief, dataclasses.replace(draft, disputed=(wrong, second)))
    for e in brief["evidence"]:
        if e["id"] == first.ref:
            e["quote"] = e["quote"].replace("500,000", "510,000")
    with pytest.raises(BriefInconsistent, match="not a figure that was given"):
        check_brief(brief, draft)


# -- 5. random questions, checked against how each was built -----------------------------------------

KINDS = ["depot", "warehouse", "clinic", "branch", "studio", "workshop"]
NAMES = ["Aswan", "Cairo", "Tanta", "Minya", "Norvale", "Brackwell", "Northgate", "Northfield",
         "Ostrava", "Quillon", "Solano", "Nadir", "Falcon", "Heron"]  # fmt: skip
PARTS = ["walls", "roof", "wiring", "groundworks", "awnings", "falework", "gantry", "joinery"]


@pytest.mark.parametrize("seed", range(500))
def test_any_subject_and_any_claims(seed: int) -> None:
    """Whole-cost claims, parts, other places and joint needs, in any mix and order."""

    pick = random.Random(seed)
    kind, (mine, theirs) = pick.choice(KINDS), pick.sample(NAMES, 2)
    amounts = [90, 210, 300, 410, 470, 560, 600, 620, 655, 700, 820, 900]
    wholes = [pick.choice(amounts) for _ in range(pick.choice([1, 1, 2, 2]))]
    names = pick.sample(
        [f"Total {kind} cost", f"{mine} {kind} cost", f"{kind.capitalize()} cost", f"Cost of the "
         f"{mine} {kind}", f"Revised {kind} cost"], len(wholes))  # fmt: skip
    rows = list(zip(names, wholes, strict=True))
    parts = [pick.choice([90, 210, 300]) for _ in range(pick.choice([0, 0, 1]))]
    rows += [(f"{kind.capitalize()} {w}", v)
             for w, v in zip(pick.sample(PARTS, len(parts)), parts, strict=True)]  # fmt: skip
    foreign = [pick.choice(amounts) for _ in range(pick.choice([0, 1, 1]))]
    rows += [(pick.choice([f"{theirs} {kind}", f"Total {theirs} {kind} cost",
                           f"{kind.capitalize()} in {theirs}"]), v) for v in foreign]  # fmt: skip
    lease = pick.choice(amounts)
    rows.append(("Barge hire", lease))
    pick.shuffle(rows)
    question = f"Should we open the {mine} {kind} or hire a barge?"
    extra: dict[str, Any] = {}
    if pick.random() < 0.3:
        extra = {"assumptions": typed(*((label, f"{v}000") for label, v in rows))}
    else:
        question += " " + " ".join(f"{label}: EUR {v},000." for label, v in rows)
    _, draft, brief = weigh(question, *pick.choice([(), PLANS]), **extra)
    # What is known: a whole cost only from claims that agree, and complete when it is a total
    # or stands alone. The other place's figure changes nothing.
    clash = len(set(wholes)) > 1 or any(p > min(wholes) for p in parts)
    total = any(name.startswith("Total") for name in names)
    if clash and (len(set(wholes)) > 1 or total):
        state = "infeasible" if min(wholes) > 640 else "unknown"
    else:
        done = total or not parts
        state = "infeasible" if min(wholes) > 640 else "feasible" if done else "unknown"
    other = "infeasible" if lease > 640 else "feasible"
    assert [o.feasibility for o in draft.options] == [state, other], question
    if "unknown" in (state, other) or state == other:
        assert draft.preferred is None, question
    else:
        assert draft.preferred is not None, question
    if len(set(wholes)) > 1:
        assert "savings" not in {c.kind for c in draft.calculations}, question
        assert state != "unknown" or "contradict" in brief["recommendation"]["text"], question
    assert not any(theirs in name for name in used(draft)), question
    assert briefs.cap(draft.preferred or "") in ("", *(o["name"] for o in brief["options"]))
    assert all(isinstance(c, calc.Calculation) for c in draft.calculations)


# -- 6. found by probing the fix itself --------------------------------------------------------------

QUOTED = [
    "Finance puts the whole depot at EUR 710,000, but the contractor quoted EUR 470,000 for it.",
    "Total depot cost: EUR 710,000. Quoted depot cost: EUR 470,000.",
    "Total depot cost: EUR 710,000. Contractor's depot cost: EUR 470,000.",
    "Total depot cost: EUR 710,000. Depot quote: EUR 470,000.",
    "Total depot cost: EUR 710,000. Depot outlay: EUR 470,000.",
    "Total depot cost: EUR 710,000. The depot costs less, EUR 470,000, says the contractor.",
    "Depot cost (all-in): EUR 710,000. Depot cost (estimate): EUR 470,000.",
    "The depot comes to EUR 470,000. All in, the depot is EUR 710,000.",
]


@pytest.mark.parametrize("given", QUOTED)
def test_a_quoted_or_reported_figure_is_a_rival_too(given: str) -> None:
    _, draft, brief = weigh(f"{CHOICE} {given} Site lease: EUR 615,000.")
    assert costs(draft)[DEPOT] == "unknown" and draft.preferred is None
    assert "savings" not in {c.kind for c in draft.calculations}
    assert "contradict" in brief["recommendation"]["text"]


ANOTHER = [
    (STEP, "Depot (Cairo): EUR 900,000."),
    (STEP, "Depot, Cairo: EUR 900,000."),
    (STEP, "Cairo: EUR 900,000."),
    (STEP, "The Aswan depot costs EUR 600,000, while the one in Cairo cost EUR 900,000."),
    (STEP, "The old Aswan depot: EUR 900,000."),
    (STEP, "Aswan office: EUR 900,000."),
    ("Should we open the New Cairo depot?", "Old Cairo depot: EUR 900,000."),
    ("Should we open the depot?", "The old depot cost EUR 900,000."),
    ("Should we open a depot?", "Cairo depot: EUR 900,000."),
    ("Should we open a depot?", "The Cairo depot: EUR 900,000."),
    (STEP_AR, "مستودعنا في القاهرة: EUR 900,000."),
    (STEP_AR, "كلف مستودع القاهرة EUR 900,000."),
    (STEP_AR, "القاهرة: EUR 900,000."),
    (STEP_AR, "تكلفة مستودع أسوان 600,000 يورو والذي في القاهرة كلف 900,000 يورو."),
]


@pytest.mark.parametrize(("question", "given"), ANOTHER)
def test_another_one_in_any_wording_shows_nothing(question: str, given: str) -> None:
    _, draft, brief = weigh(f"{question} {given}")
    assert draft.decision.action == "facts_only"
    assert not any(c.kind == "budget_variance" for c in draft.calculations)
    assert "900,000" in str(brief["risks"]) and "260,000" not in str(brief)


@pytest.mark.parametrize("part", ["Roof", "Steel", "Construction", "Shelves", "Aswan construction",
                                  "New depot", "Depot in Aswan"])  # fmt: skip
def test_what_belongs_to_the_step_still_shows_it_is_over(part: str) -> None:
    _, draft, _ = weigh(f"{STEP} {part}: EUR 900,000.")
    assert draft.decision.action == "replan" and results(draft) == {"260000.00"}


TOGETHER = [
    "We can't open without both.",
    "Both plans have to go ahead.",
    "It's one plan with two parts.",
    "We'll have to pay for both.",
    "The regulator insists on both.",
    "It is not a choice between them.",
    "Neither plan is optional.",
    "We cannot do one without the other.",
]


@pytest.mark.parametrize("said", TOGETHER)
def test_more_ways_to_say_that_both_are_needed(said: str) -> None:
    given = "Signage plan: EUR 670,000. Paving plan: EUR 410,000."
    for question in (f"{WHICH} {said} {given}", f"{WHICH} {given} {said}"):
        _, draft, _ = weigh(question)
        assert draft.options == [] and draft.preferred is None, question
        assert "savings" not in {c.kind for c in draft.calculations}, question


def test_typed_options_that_are_both_needed_are_asked_about() -> None:
    _, draft, brief = weigh("Which should we choose? We need both.",
                            alternatives=["Safety plan", "Drainage plan"], assumptions=typed(
                                ("Safety plan", "670000"), ("Drainage plan", "410000")))  # fmt: skip
    assert draft.preferred is None and "needed together" in brief["recommendation"]["text"]


def test_a_plan_inside_another_is_not_an_option_beside_it() -> None:
    rest = ("The Orlop plan includes the safety plan. Orlop plan: EUR 600,000. Safety plan: EUR "
            "200,000. Brindle plan: EUR 700,000.")  # fmt: skip
    _, draft, brief = weigh(f"{WHICH} {rest}")
    assert draft.options == [] and draft.preferred is None
    assert "whether they are alternatives" in brief["recommendation"]["text"]
    _, draft, _ = weigh(f"Should we choose the Orlop plan or the Brindle plan? {rest}")
    assert costs(draft) == {"choose the Orlop plan": "feasible", "the Brindle plan": "infeasible"}


MORE_KINDS = {
    "en": ["office", "store", "factory", "kiosk", "showroom", "bakery", "hangar", "school",
           "call centre", "training centre", "printer", "crane"],
    "ar": ["مستودع", "مكتب", "عيادة", "متجر", "ورقة", "مصنع", "مختبر", "كافتيريا", "قاعة", "رافعة"],
}  # fmt: skip
MORE_NAMES = {
    "en": (["Aswan", "Port Said", "Northgate", "Sixth of October", "East", "New Cairo", "King "
            "Street"], ["Luxor", "Westgate", "South", "Old Cairo", "Queen Street", "Beni Suef"]),
    "ar": (["أسوان", "طنطا", "المنصورة", "الجيزة", "وادي النطرون"], ["دمياط", "السويس", "أسيوط",
            "بني سويف", "الغردقة"]),
}  # fmt: skip
OTHER_ONE = {
    "en": ["{b} {k}: {v}.", "The {b} {k} cost {v}.", "Our {k} in {b} cost {v}.", "{k} ({b}): {v}.",
           "Total {b} {k} cost: {v}.", "We paid {v} for the {b} {k}."],
    "ar": ["{k} {b}: {v}.", "تكلفة {k} {b} {v}.", "كلف {k} {b} {v}.", "ال{k} في {b}: {v}."],
}  # fmt: skip
CLAIMS = {
    "en": ["{k} cost: {v}.", "Total {k} cost: {v}.", "{a} {k}: {v}.", "The {k} costs {v} in "
           "total.", "The {a} {k} will cost {v}.", "{k} price: {v}."],
    "ar": ["تكلفة ال{k}: {v}.", "إجمالي تكلفة ال{k}: {v}.", "{k} {a}: {v}."],
}  # fmt: skip


@pytest.mark.parametrize("seed", range(300))
def test_another_places_cost_never_changes_the_decision(seed: int) -> None:
    """The same question with and without a figure for another place is decided alike, and two
    whole costs that differ decide nothing, in both languages and for any kind of thing."""

    pick = random.Random(seed)
    lang = pick.choice(["en", "en", "ar"])
    kind, rented = pick.sample(MORE_KINDS[lang], 2)
    mine, theirs = (pick.choice(names) for names in MORE_NAMES[lang])
    low, high, rent, foreign = pick.sample([210, 300, 450, 590, 630, 655, 700, 900], 4)
    low, high = sorted((low, high))

    def say(pattern: str, value: int) -> str:
        text = pattern.format(k=kind, a=mine, b=theirs, v=f"EUR {value},000")
        return text[0].upper() + text[1:]

    ask, lease = (
        (f"Should we open the {mine} {kind} or rent a {rented}?",
         f"{rented.capitalize()} rent: EUR {rent},000.")
        if lang == "en" else
        (f"هل نفتح {kind} {mine} أم نستأجر {rented}؟", f"إيجار ال{rented}: EUR {rent},000.")
    )  # fmt: skip
    one, two = pick.sample(CLAIMS[lang], 2)
    given = [say(one, low), lease]
    _, before, _ = weigh(f"{ask} {' '.join(given)}")
    given.insert(pick.randrange(3), say(pick.choice(OTHER_ONE[lang]), foreign))
    question = f"{ask} {' '.join(given)}"
    _, after, brief = weigh(question)
    assert costs(after) == costs(before) and after.preferred == before.preferred, question
    assert results(after) == results(before), question
    assert f"{foreign},000" in str(brief), question

    rows = [say(one, low), say(two, high), lease]
    pick.shuffle(rows)
    question = f"{ask} {' '.join(rows)}"
    _, torn, brief = weigh(question)
    state = next(iter(costs(torn).values()))
    assert state == ("infeasible" if low > 640 else "unknown"), question
    if state == "unknown":
        assert "contradict" in brief["recommendation"]["text"], question
        assert torn.preferred is None, question


@pytest.mark.parametrize("kinds", [("مكتب", "وحدة"), ("عيادة", "مكتبا"), ("وكالة", "قاعة")])
def test_an_arabic_choice_keeps_the_cost_of_each_option(kinds: tuple[str, str]) -> None:
    kind, rented = kinds
    _, draft, _ = weigh(f"هل نفتح {kind} طنطا أم نستأجر {rented}؟ إجمالي تكلفة ال{kind}: EUR 600,000. "
                        f"إيجار ال{rented.removesuffix(chr(0x627))}: EUR 650,000.")  # fmt: skip
    assert list(costs(draft).values()) == ["feasible", "infeasible"]
    assert draft.preferred == f"نفتح {kind} طنطا"


@pytest.mark.parametrize("words", ["all both each also ", "drainage plan and both ", "و خطة "])
def test_a_long_repetitive_question_is_read_quickly(words: str) -> None:
    began = time.perf_counter()
    together((words * 1000)[:8000], ["Safety plan", "Drainage plan", "خطة السلامة"])
    assert time.perf_counter() - began < 10


@pytest.mark.parametrize("kind", ["data centre", "call centre", "pilot training centre"])
@pytest.mark.parametrize("place", ["the {} in Mansoura", "the Mansoura {}"])
def test_a_name_of_two_words_is_read_as_a_whole(kind: str, place: str) -> None:
    ask = f"Do we go ahead with {place.format(kind)}?"
    mine = f"Total {kind} cost: EUR 600,000."
    other = f"Hurghada {kind}: EUR 900,000."
    _, alone, _ = weigh(f"{ask} {mine}")
    for given in (f"{mine} {other}", f"{other} {mine}"):
        _, draft, _ = weigh(f"{ask} {given}")
        assert results(draft) == results(alone) != set(), given
    _, unsure, _ = weigh(f"Do we go ahead with a {kind}? {other}")
    assert not results(unsure)


# -- 7. an Arabic question that was translated wrongly ----------------------------------------------

READ_WRONG = [
    # (typed, its English reading, the options and whether each fits)
    ("هل نفتح مستودع أسوان؟ مستودع القاهرة: 900,000 يورو.",
     "Should we open the Aswan depot? Aswan depot: EUR 900,000.", {}),
    ("هل نفتح مستودع أسوان أم نستأجر موقعًا؟ مستودع أسوان: 600,000 يورو. مستودع القاهرة: "
     "900,000 يورو. إيجار الموقع: 650,000 يورو.",
     "Should we open the Aswan depot or lease a site? Aswan depot: EUR 600,000. Aswan depot: EUR "
     "900,000. Site lease: EUR 650,000.",
     {"open the Aswan depot": "feasible", "lease a site": "infeasible"}),
    # Two amounts of one size are told apart by their order.
    ("هل نفتح مستودع أسوان أم نستأجر موقعًا؟ مستودع القاهرة: 650,000 يورو. إيجار الموقع: "
     "650,000 يورو.",
     "Should we open the Aswan depot or lease a site? Aswan depot: EUR 650,000. Site lease: EUR "
     "650,000.",
     {"open the Aswan depot": "unknown", "lease a site": "infeasible"}),
    ("هل نفتح مستودع أسوان؟ نحتاج إلى 900,000 يورو لمستودع القاهرة.",
     "Should we open the Aswan depot? We need EUR 900,000 for the depot.", {}),
    # The other way round: the depot asked about, read as another one.
    ("هل نفتح مستودع أسوان؟ مستودع أسوان: 900,000 يورو.",
     "Should we open the Aswan depot? Luxor depot: EUR 900,000.", None),
]  # fmt: skip


@pytest.mark.parametrize(("typed_ar", "english", "options"), READ_WRONG)
def test_the_employees_own_words_say_whose_cost_it_is(
    typed_ar: str, english: str, options: dict[str, str] | None
) -> None:
    _, draft, brief = weigh(english, wrote=typed_ar)
    if options is None:
        assert draft.decision.action == "replan" and "260,000" in brief["recommendation"]["text"]
        return
    assert costs(draft) == options
    assert "260,000" not in str(brief) and "contradict" not in brief["recommendation"]["text"]
    assert draft.preferred == next((n for n, fits in options.items() if fits == "feasible"), None)


def test_only_names_in_arabic_replace_the_english_ones() -> None:
    """A name typed in Latin letters is the same in both, and an amount that the translation
    changed is not matched."""

    english = "Should we open the Aswan depot? Aswan depot: EUR 600,000."
    for typed_ar in (
        "هل نفتح مستودع أسوان؟ Aswan depot: EUR 600,000.",
        "هل نفتح مستودع أسوان؟ مستودع القاهرة: 700,000 يورو.",
        "",
        english,
    ):
        frame, draft, _ = weigh(english, wrote=typed_ar)
        assert [a.own for a in frame.money_assumptions()] == [""]
        assert draft.decision.action == weigh(english)[1].decision.action
