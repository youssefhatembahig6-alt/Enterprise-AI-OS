"""An expense that has to be paid whichever option is chosen stays in the decision (Codex review 7
of BUG-004, blocker 2).

The price of an option shows that the decision fits the budget only when nothing else has to be
paid, or when the employee says that the price includes it. Nothing is added up: the complete cost
is asked for. An expense of another depot or project is still no cost of this decision.

Every case is composed, checked and read in English and Arabic. Fictional names and figures."""

from __future__ import annotations

import re
from typing import Any

import pytest

from app.consultant.decide import Draft
from tests.unit.test_consultant_cost_evidence import costs, weigh, worked_out
from tests.unit.test_consultant_costs import typed

CHOOSE = "Should we choose the Brindle plan or the Orlop plan?"
PRICES = "Brindle plan: EUR 700,000. Orlop plan: EUR 590,000."
MORE = "Safety plan: EUR 90,000. Drainage plan: EUR 80,000."
BRINDLE, ORLOP = "choose the Brindle plan", "the Orlop plan"
CHOOSE_AR = "هل نختار خطة الصقر أم خطة النخيل؟"
PRICES_AR = "خطة الصقر: 700,000 يورو. خطة النخيل: 590,000 يورو."
MORE_AR = "خطة السلامة: 90,000 يورو. خطة الصرف: 80,000 يورو."
Told = tuple[Draft, dict[str, Any]]


def told(said: str, *, field: str = "question", more: str = MORE, **extra: Any) -> Told:
    """The choice with what is said of the other costs, in the question or in the form."""

    # A constraint has at most 160 characters: each sentence is one.
    limits: dict[str, Any] = {"constraints": re.split(r"(?<=\.) ", said)} if field == "form" else {}
    beside = "" if field == "form" else f" {said}"
    return weigh(f"{CHOOSE}{beside} {more} {PRICES}", **limits, **extra)[1:]


def open_cost(draft: Draft, brief: dict[str, Any], *asked: str) -> None:
    """The two still compete, the dearer is over by itself, and nothing shows that the other fits.
    ``asked``: the expenses whose place in the prices is asked for."""

    assert list(costs(draft).values()) == ["infeasible", "unknown"]
    assert draft.preferred is None and draft.decision.preferred is None
    assert not worked_out(draft) and not draft.decision.fits and not draft.scenarios
    lead = brief["recommendation"]["text"]
    assert "is over the approved budget by EUR 60,000" in lead
    assert "complete cost" in lead and "50,000" not in lead.replace("60,000", "")
    risks = " ".join(r["text"] for r in brief["risks"])
    missing = " ".join(draft.missing)
    for name in asked:
        assert name in lead and name in missing
        assert f"“{name}”" in risks and "something other than" not in risks
    if asked:
        assert "have to be paid as well" in lead or "has to be paid as well" in lead
        assert "already include" in missing and "تشمل" in " ".join(draft.missing_ar)


def settled(draft: Draft, brief: dict[str, Any]) -> None:
    """The choice as it is without any other cost."""

    assert list(costs(draft).values()) == ["infeasible", "feasible"]
    assert draft.preferred is not None and draft.preferred == draft.options[1].name
    shown = {c.kind: c.shown() for c in draft.calculations}
    assert shown["remaining_budget"] == "EUR 50,000" and shown["savings"] == "EUR 110,000"
    assert "as well" not in brief["recommendation"]["text"]


FIELDS = ["question", "form"]
REPORTED = [
    "We need both the safety plan and the drainage plan in addition to whichever option we choose.",
    "Both the safety plan and the drainage plan are mandatory regardless of which option we choose.",
    "We must also pay for both the safety plan and the drainage plan.",
]
WHICHEVER = [
    *REPORTED,
    "The safety plan and the drainage plan are compulsory either way.",
    "Whatever we decide, the safety plan and the drainage plan have to be funded too.",
    "The safety plan and the drainage plan come on top of the plan we choose.",
    "Neither the safety plan nor the drainage plan can be avoided.",
    # No duty is named: only what they are needed for, or that they cannot wait.
    "The insurer will not cover us without the safety plan and the drainage plan.",
    "The safety plan and the drainage plan cannot wait.",
    "Both of these apply to every option.",
    "Both are mandatory, whichever option we choose.",
]


@pytest.mark.parametrize("field", FIELDS)
@pytest.mark.parametrize("said", WHICHEVER)
def test_what_is_paid_with_either_option_is_no_other_subject(said: str, field: str) -> None:
    open_cost(*told(said, field=field))
    for more in ("Safety plan (EUR 90,000), drainage plan (EUR 80,000).",
                 "The safety plan costs EUR 90,000 and the drainage plan EUR 80,000."):  # fmt: skip
        open_cost(*told(said, field=field, more=more))


@pytest.mark.parametrize("field", FIELDS)
@pytest.mark.parametrize("said", REPORTED)
def test_the_reported_statements(said: str, field: str) -> None:
    draft, brief = told(said, field=field)
    open_cost(draft, brief, "Safety plan", "Drainage plan")
    assert list(costs(draft)) == [BRINDLE, ORLOP]
    # Also when the total of each is given: it does not say that it holds them.
    total = (
        "Total cost of the Brindle plan: EUR 700,000. Total cost of the Orlop plan: EUR 590,000."
    )
    text = f"{CHOOSE} {said} {MORE} {total}"
    open_cost(*weigh(text)[1:], "Safety plan", "Drainage plan")


SAID_AR = [
    "نحتاج إلى خطة السلامة وخطة الصرف معًا بالإضافة إلى أي خيار نختاره.",
    "خطة السلامة وخطة الصرف إلزاميتان أيًا كان الخيار.",
    "يجب أيضًا دفع تكلفة خطة السلامة وخطة الصرف.",
]


@pytest.mark.parametrize("field", FIELDS)
@pytest.mark.parametrize("said", SAID_AR)
def test_the_same_in_arabic(said: str, field: str) -> None:
    limits: dict[str, Any] = {"constraints": [said]} if field == "form" else {}
    beside = "" if field == "form" else f" {said}"
    draft, brief = weigh(f"{CHOOSE_AR}{beside} {MORE_AR} {PRICES_AR}", **limits)[1:]
    open_cost(draft, brief, "خطة السلامة", "خطة الصرف")
    # A translation that leaves it out does not take it away.
    english = f"{CHOOSE} {MORE} {PRICES}"
    arabic = f"{CHOOSE_AR}{beside} {MORE_AR} {PRICES_AR}"
    open_cost(*weigh(english, wrote=arabic, **limits)[1:])


OTHERS = [
    # (its name, its price)
    ("The fire licence", "Fire licence: EUR 90,000."),
    ("The Cairo depot refit", "Cairo depot refit: EUR 90,000."),
    ("Project Falcon", "Project Falcon: EUR 90,000."),
    ("The harbour plan", "Harbour plan: EUR 90,000."),
]
DEPOTS = "Should we open the Aswan depot or the Luxor depot?"
DEPOT_PRICES = "Aswan depot: EUR 700,000. Luxor depot: EUR 590,000."


@pytest.mark.parametrize("field", FIELDS)
@pytest.mark.parametrize(("name", "price"), OTHERS)
def test_an_expense_of_any_name(name: str, price: str, field: str) -> None:
    for asked, prices in ((CHOOSE, PRICES), (DEPOTS, DEPOT_PRICES)):
        for said in (f"{name} is mandatory whichever option we choose.",
                     f"We must also pay for {name[0].lower() if name[0] == 'T' else name[0]}"
                     f"{name[1:]}."):  # fmt: skip
            limits: dict[str, Any] = {"constraints": [said]} if field == "form" else {}
            beside = "" if field == "form" else f" {said}"
            open_cost(*weigh(f"{asked}{beside} {price} {prices}", **limits)[1:])


@pytest.mark.parametrize("field", FIELDS)
@pytest.mark.parametrize(
    "said",
    ["We must also pay for the safety plan and the drainage plan.",
     "The harbour plan is mandatory whichever option we choose.",
     "In addition to whichever option we choose, we have to buy a fire licence.",
     "The equipment is compulsory in both cases."],
)  # fmt: skip
def test_a_required_expense_without_a_figure(said: str, field: str) -> None:
    open_cost(*told(said, field=field, more=""))


def test_a_plan_nobody_explains_is_asked_about() -> None:
    draft, brief = weigh(f"{CHOOSE} Safety plan: EUR 90,000. {PRICES}")[1:]
    open_cost(draft, brief)
    assert "Safety plan" in " ".join(draft.missing)


# -- one option only ---------------------------------------------------------------------------


@pytest.mark.parametrize("field", FIELDS)
@pytest.mark.parametrize(
    ("said", "orlop"),
    [("The Brindle plan requires the safety plan and the drainage plan.", "feasible"),
     ("If we choose the Brindle plan, the safety plan and the drainage plan are mandatory.",
      "feasible"),
     ("The safety plan and the drainage plan are mandatory only if we take the Brindle plan.",
      "feasible"),
     ("The Brindle plan cannot be used without the safety plan and the drainage plan.",
      "feasible"),
     ("The Orlop plan requires the safety plan and the drainage plan.", "unknown"),
     ("If we choose the Orlop plan, the safety plan and the drainage plan are mandatory.",
      "unknown")],
)  # fmt: skip
def test_an_expense_of_one_option(said: str, orlop: str, field: str) -> None:
    draft, _ = told(said, field=field)
    assert list(costs(draft).values()) == ["infeasible", orlop]
    # The dearer one is over by itself, so it is out whatever comes with it.
    assert (draft.preferred is not None) == (orlop == "feasible")
    assert "savings" not in worked_out(draft)


def test_an_expense_of_the_option_that_fits_leaves_no_preference() -> None:
    prices = "Brindle plan: EUR 600,000. Orlop plan: EUR 500,000."
    text = f"{CHOOSE} The Orlop plan requires the safety plan. Safety plan: EUR 200,000. {prices}"
    draft = weigh(text)[1]
    assert list(costs(draft).values()) == ["feasible", "unknown"] and draft.preferred is None
    assert not worked_out(draft) & {"savings"}


# -- included ----------------------------------------------------------------------------------

INCLUDED = [
    "Both prices already include the safety plan and the drainage plan.",
    "The total price of each option includes all mandatory expenses.",
    "The price of each plan includes both the safety plan and the drainage plan.",
    "The safety plan and the drainage plan are already included in both prices.",
    "Both prices include them.",
    "All mandatory costs are included in the prices.",
]


@pytest.mark.parametrize("field", FIELDS)
@pytest.mark.parametrize("said", REPORTED)
@pytest.mark.parametrize("included", INCLUDED)
def test_what_a_price_includes_is_not_counted_twice(included: str, said: str, field: str) -> None:
    draft, brief = told(f"{said} {included}", field=field)
    settled(draft, brief)
    risks = " ".join(r["text"] for r in brief["risks"])
    assert "included in the price" in risks and "something other than" not in risks


@pytest.mark.parametrize("said", SAID_AR)
def test_what_a_price_includes_in_arabic(said: str) -> None:
    for included in ("السعران يشملان خطة السلامة وخطة الصرف.",
                     "خطة السلامة وخطة الصرف مشمولتان في السعرين.",
                     "تشمل الأسعار جميع النفقات الإلزامية."):  # fmt: skip
        settled(*weigh(f"{CHOOSE_AR} {said} {included} {MORE_AR} {PRICES_AR}")[1:])


@pytest.mark.parametrize("field", FIELDS)
@pytest.mark.parametrize(
    "said",
    ["The total price of each option includes all mandatory expenses.",
     "Both prices include all mandatory expenses.",
     "All mandatory expenses are included.",
     # Said of the choice and of the work, not of another cost.
     "Whichever option we choose, the work must finish by June 2027.",
     "Whichever option we choose must fit the approved budget.",
     "Just one of these will be funded.",
     "Both were compared by the finance team."],
)  # fmt: skip
def test_nothing_else_has_to_be_paid(said: str, field: str) -> None:
    settled(*told(said, field=field, more=""))


@pytest.mark.parametrize("field", FIELDS)
def test_what_is_said_of_both_options_and_is_not_understood_is_asked(field: str) -> None:
    """Not an expense, and it may mean that both are done: "backed by the finance team"."""

    draft = told("Both are backed by the finance team.", field=field, more="")[0]
    assert draft.options == [] and draft.preferred is None and not worked_out(draft)
    settled(*told("Both are backed by the finance team. We need only one of them.", field=field,
                  more=""))  # fmt: skip


NOT_INCLUDED = [
    "Neither price includes them.",
    "The prices do not include the safety plan or the drainage plan.",
    "The safety plan and the drainage plan are charged on top.",
    "Both prices should include the safety plan and the drainage plan.",
    "We do not know whether the prices include the safety plan and the drainage plan.",
    "Both prices include the safety plan.",
    "Both prices include the safety plan but not the drainage plan.",
    "The Brindle price includes the safety plan and the drainage plan.",
    "The prices include only part of the safety plan and the drainage plan.",
]


@pytest.mark.parametrize("field", FIELDS)
@pytest.mark.parametrize("said", REPORTED)
@pytest.mark.parametrize("included", NOT_INCLUDED)
def test_a_price_that_may_not_include_it_shows_nothing(
    included: str, said: str, field: str
) -> None:
    open_cost(*told(f"{said} {included}", field=field))


def test_a_price_that_cannot_hold_what_it_includes_is_contradicted() -> None:
    includes = "Both prices already include the safety plan and the drainage plan."
    for more in ("Safety plan: EUR 595,000. Drainage plan: EUR 80,000.",
                 "Safety plan: EUR 300,000. Drainage plan: EUR 300,000."):  # fmt: skip
        draft, brief = told(f"{REPORTED[0]} {includes}", more=more)
        assert costs(draft)[ORLOP] == "unknown" and draft.preferred is None
        assert not worked_out(draft) and "contradict" in brief["recommendation"]["text"]


def test_included_by_one_option_only() -> None:
    prices = "Brindle plan: EUR 600,000. Orlop plan: EUR 590,000."
    said = f"{REPORTED[0]} The Orlop price includes the safety plan and the drainage plan."
    draft = weigh(f"{CHOOSE} {said} {MORE} {prices}")[1]
    assert list(costs(draft).values()) == ["unknown", "feasible"]
    assert draft.preferred is None and "savings" not in worked_out(draft)


# -- what stays outside the decision -------------------------------------------------------------


@pytest.mark.parametrize("field", FIELDS)
@pytest.mark.parametrize(
    ("said", "price"),
    [("", "Cairo depot: EUR 900,000."),
     ("The Cairo depot is a separate project.", "Cairo depot: EUR 900,000."),
     ("The Cairo depot opened last year.", "Cairo depot: EUR 900,000."),
     # What another one costs, and that one of the two is enough, name no duty to pay for it.
     ("We need EUR 900,000 for the Cairo depot.", ""),
     ("Just one of these will be funded.", "Cairo depot: EUR 900,000."),
     ("Both were compared by the finance team.", "Cairo depot: EUR 900,000."),
     ("The safety plan belongs to another project.", "Safety plan: EUR 90,000."),
     ("The safety plan is not part of this decision.", "Safety plan: EUR 90,000."),
     ("The safety plan is paid from a separate budget.", "Safety plan: EUR 90,000.")],
)  # fmt: skip
def test_an_expense_of_another_project_is_still_none_of_this(
    said: str, price: str, field: str
) -> None:
    asked, prices = (DEPOTS, DEPOT_PRICES) if "Cairo" in price + said else (CHOOSE, PRICES)
    limits: dict[str, Any] = {"constraints": [said]} if field == "form" and said else {}
    beside = "" if limits else f" {said}"
    draft, brief = weigh(f"{asked}{beside} {price} {prices}", **limits)[1:]
    settled(draft, brief)
    assert "something other than what you asked about" in " ".join(
        r["text"] for r in brief["risks"])  # fmt: skip


TOTALS = "Total cost of the Aswan depot: EUR 700,000. Total cost of the Luxor depot: EUR 590,000."


@pytest.mark.parametrize("field", FIELDS)
@pytest.mark.parametrize(
    "said",
    ["Every option needs a licence costing EUR 90,000.",
     "A mandatory licence costs EUR 90,000.",
     "Whichever we open, a licence of EUR 90,000 is needed.",
     "Both depots need the Cairo depot refit. Cairo depot refit: EUR 90,000."],
)  # fmt: skip
def test_a_total_does_not_say_that_it_holds_a_required_expense(said: str, field: str) -> None:
    limits: dict[str, Any] = {"constraints": re.split(r"(?<=\.) ", said)} if field == "form" else {}
    beside = "" if field == "form" else f" {said}"
    open_cost(*weigh(f"{DEPOTS}{beside} {TOTALS}", **limits)[1:])
    settled(*weigh(f"{DEPOTS} {TOTALS}")[1:])


@pytest.mark.parametrize("field", FIELDS)
def test_what_is_said_to_be_for_something_else_is_left_out_under_any_name(field: str) -> None:
    for said, sure in (
        ("The archive move is part of a different project.", True),
        ("The archive move has nothing to do with this decision.", True),
        # Not said for certain, or denied, or needed all the same.
        ("The archive move may be part of a different project.", False),
        ("The archive move is not paid from another budget.", False),
        ("The archive move is part of a different project but we must pay for it.", False),
    ):
        draft, brief = told(said, field=field, more="Archive move: EUR 90,000.")
        settled(draft, brief) if sure else open_cost(draft, brief)


@pytest.mark.parametrize("figures", [MORE, ""])
def test_the_options_stay_when_the_form_is_in_the_other_language(figures: str) -> None:
    """The two that a constraint names in other letters are not the two to choose between."""

    for said in SAID_AR:
        open_cost(*weigh(f"{CHOOSE} {figures} {PRICES}", constraints=[said])[1:])


def test_another_project_that_must_also_be_paid_for() -> None:
    """Its name says that it is another one; the employee says that it is needed all the same."""

    said = "The Cairo depot is a separate project, but we must pay for it whichever we open."
    open_cost(*weigh(f"{DEPOTS} {said} Cairo depot: EUR 90,000. {DEPOT_PRICES}")[1:])


# -- one step, documents, recalculation ----------------------------------------------------------

STEP = "Should we open the Aswan depot?"


@pytest.mark.parametrize("field", FIELDS)
@pytest.mark.parametrize("price", ["The total cost is EUR 590,000.", "Aswan depot: EUR 590,000."])
@pytest.mark.parametrize(
    ("said", "more"),
    [("We must also pay for the safety plan.", "Safety plan: EUR 90,000."),
     ("The safety plan is mandatory.", "Safety plan: EUR 90,000."),
     ("The Cairo depot refit has to be paid for as well.", "Cairo depot refit: EUR 90,000."),
     ("We must also pay for the safety plan.", "")],
)  # fmt: skip
def test_a_single_step_with_a_required_expense(
    said: str, more: str, price: str, field: str
) -> None:
    limits: dict[str, Any] = {"constraints": [said]} if field == "form" else {}
    beside = "" if field == "form" else f" {said}"
    draft, brief = weigh(f"{STEP} {price}{beside} {more}", **limits)[1:]
    assert not worked_out(draft) and not draft.decision.fits and draft.preferred is None
    assert "within the approved budget" not in brief["recommendation"]["text"] and draft.missing
    if more:
        included = "The cost already includes it."
        limits = {"constraints": [said, included]} if field == "form" else {}
        beside = "" if field == "form" else f" {said} {included}"
        draft, brief = weigh(f"{STEP} {price}{beside} {more}", **limits)[1:]
        assert "within the approved budget" in brief["recommendation"]["text"]
        assert "EUR 50,000" in brief["recommendation"]["text"]


ROWS = (("Brindle plan", "700000"), ("Orlop plan", "590000"))
EXTRA_ROWS = (("Safety plan", "90000"), ("Drainage plan", "80000"))


@pytest.mark.parametrize("field", FIELDS)
@pytest.mark.parametrize("said", REPORTED)
def test_prices_that_a_document_gives(said: str, field: str) -> None:
    limits: dict[str, Any] = {"constraints": [said]} if field == "form" else {}
    beside = "" if field == "form" else f" {said}"
    which = "Which Aswan depot plan should we choose within the approved budget?"
    for asked in (CHOOSE[:-1] + " within the approved budget?", which):
        # The document gives every price, the employee gives the extras, or nobody does.
        for more, rows in (("", (*ROWS, *EXTRA_ROWS)), (f" {MORE}", ROWS), ("", ROWS)):
            draft = weigh(f"{asked}{beside}{more}", *rows, **limits)[1]
            assert draft.preferred is None and not worked_out(draft)
            assert not draft.decision.fits and draft.missing
            if asked != which:
                assert list(costs(draft).values()) == ["infeasible", "unknown"]
        assert weigh(asked, *ROWS)[1].preferred is not None


@pytest.mark.parametrize("field", FIELDS)
def test_a_recalculation_keeps_what_is_required(field: str) -> None:
    changes: dict[str, str] = {}
    for aid, value in (("a4", "500000"), ("a1", "10000"), ("a2", "1000"), ("a3", "639000")):
        changes[aid] = value
        draft = told(REPORTED[0], field=field, overrides=changes)[0]
        assert draft.preferred is None and not worked_out(draft)
        assert "feasible" not in costs(draft).values()


@pytest.mark.parametrize("field", FIELDS)
def test_a_required_expense_that_is_over_by_itself(field: str) -> None:
    draft, brief = told(REPORTED[0], field=field,
                        more="Safety plan: EUR 700,000. Drainage plan: EUR 80,000.")  # fmt: skip
    lead = brief["recommendation"]["text"]
    assert "“Safety plan” is over the approved budget by EUR 60,000" in lead
    assert draft.preferred is None and not worked_out(draft)


def test_costs_typed_in_the_form() -> None:
    rows = typed(("Safety plan", "90000"), ("Drainage plan", "80000"), ("Brindle plan", "700000"),
                 ("Orlop plan", "590000"))  # fmt: skip
    for said in REPORTED:
        draft, brief = weigh("What should we do?", alternatives=["Brindle plan", "Orlop plan"],
                             constraints=[said], assumptions=rows)[1:]  # fmt: skip
        open_cost(draft, brief, "Safety plan", "Drainage plan")


# -- one of the options itself is mandatory --------------------------------------------------------


@pytest.mark.parametrize("field", FIELDS)
@pytest.mark.parametrize(
    "said", ["The Brindle plan is mandatory.", "We must do the Brindle plan.",
             "خطة برندل إلزامية."])  # fmt: skip
def test_an_option_that_has_to_be_taken_is_not_passed_over(said: str, field: str) -> None:
    """Nothing is preferred over what the employee says has to be done."""

    if said.startswith("خ"):
        choose, prices = "هل نختار خطة برندل أم خطة النخيل؟", (
            "خطة برندل: 700,000 يورو. خطة النخيل: 590,000 يورو.")  # fmt: skip
    else:
        choose, prices = CHOOSE, PRICES
    limits: dict[str, Any] = {"constraints": [said]} if field == "form" else {}
    beside = "" if field == "form" else f" {said}"
    draft = weigh(f"{choose}{beside} {prices}", **limits)[1]
    assert draft.preferred is None and not worked_out(draft)
