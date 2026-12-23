"""Options that are known only from the names of the costs (Codex review 6 of BUG-004).

They compete only when the employee's own words say so. A question with nothing but its figures
beside it is answered; whatever else the employee says about them has to show that one may be
taken without the other, or it is asked about. It does not matter whether the statement is
understood: that is what makes a new way of saying "we need both" safe.

Named alternatives ("A or B", the form, "we need only one of them") stay a choice, unless the
employee clearly denies it. Fictional names and figures; the approved budget is EUR 640,000."""

from __future__ import annotations

import re
from typing import Any

import pytest

from app.consultant.decide import Draft
from tests.unit.test_consultant_cost_evidence import costs, weigh, worked_out
from tests.unit.test_consultant_cost_owners import (
    ASK,
    ASK_AR,
    COSTS,
    COSTS_AR,
    FORECAST,
    PLAIN,
    prefers,
)
from tests.unit.test_consultant_costs import PLANS

NAMES = ("Safety plan", "Drainage plan")
CHANGES: list[dict[str, str]] = [{}, {"a1": "600000"}, {"a1": "600000", "a2": "300000"}]


def asks(draft: Draft, brief: dict[str, Any]) -> None:
    """Nothing is an option, saved or left over, and the brief asks what the costs are."""

    assert draft.options == [] and draft.decision.preferred is None, costs(draft)
    assert not worked_out(draft) & {"remaining_budget", "savings", "what_if"}
    lead = brief["recommendation"]["text"]
    said = ("not clear", "needed together", "do not match", "leaves open whether you need only one")
    assert any(s in lead for s in said), lead
    assert brief["missing"]


# -- 1. the two reproductions of the review --------------------------------------------------------

REPRODUCED = [
    "We cannot select just one of these plans.",
    "We have no discretion to drop either plan.",
]


@FORECAST
@pytest.mark.parametrize("changes", CHANGES)
@pytest.mark.parametrize("says", [(), NAMES, ("the drainage plan", "the safety plan")])
@pytest.mark.parametrize("said", REPRODUCED)
def test_a_choice_that_the_employee_denies(
    said: str, says: tuple[str, ...], changes: dict[str, str], rows: Any
) -> None:
    _, draft, brief = weigh(ASK + said + COSTS, *rows, says=says, overrides=changes)
    asks(draft, brief)
    # What is known of each cost by itself is still said.
    over = "over the approved budget by EUR 40,000" in brief["recommendation"]["text"]
    assert over is (not changes)


# -- 2. a statement that nothing is known about ----------------------------------------------------

# None of these says "both", "needed" or "together"; several name no plan at all.
UNKNOWN = [
    "The regulator wants the lot.",
    "Nothing may be left out.",
    "There is no picking and choosing here.",
    "Skipping anything is forbidden.",
    "It has to be the complete set.",
    "The insurer turned down our request to select one.",
    "Selecting one of them would breach the lease.",
    "Choosing only one is what got us fined last year.",
    "We asked whether one plan is enough and the answer was no.",
    "It is not up to us which of the plans to skip.",
    "We may not drop the safety plan or the drainage plan.",
    "Neither the safety plan nor the drainage plan can wait.",
    "One of the plans is worthless while the other is missing.",
    "Unless the law changes, we need only one of them.",
    "It is not true that we need only one of them.",
    "The contractor says we need only one of them, but the city disagrees.",
    "We can choose either plan to start with.",
    "We cannot do both at once.",
    "Can we pick only one of them?",
    "Both plans have strong supporters.",
    "The safety plan.",
]


@pytest.mark.parametrize("said", UNKNOWN)
def test_an_unexplained_statement_is_asked_about(said: str) -> None:
    for changes in CHANGES:
        asks(*weigh(ASK + said + COSTS, overrides=changes)[1:])
    asks(*weigh(PLAIN + " " + said)[1:])  # after the figures
    _, before, _ = weigh(f"{said} {PLAIN}", *PLANS, says=NAMES)  # before the question
    assert before.options == [] and before.decision.preferred is None, costs(before)
    assert not worked_out(before) & {"remaining_budget", "savings", "what_if"}


@pytest.mark.parametrize(
    "question",
    [
        "Which Aswan depot plan should we choose, given that we must finish the pair?",
        "Which Aswan depot plan should we choose (the insurer wants the lot)?",
        "Since nothing may be left out, which Aswan depot plan should we choose?",
        "Which Aswan depot plan should we choose when the law asks for the whole set?",
        "Which Aswan depot plan should we choose if we cannot skip the safety plan or the "
        "drainage plan?",
    ],
)
def test_a_remark_inside_the_question(question: str) -> None:
    asks(*weigh(question + COSTS)[1:])


@pytest.mark.parametrize(
    "figures",
    [
        " Safety plan: EUR 680,000, no exceptions allowed. Drainage plan: EUR 390,000.",
        " Safety plan: EUR 680,000. Drainage plan: EUR 390,000 and the regulator wants the lot.",
        " Safety plan: EUR 680,000 - Drainage plan: EUR 390,000 - nothing may be left out.",
    ],
)
def test_a_remark_beside_a_figure(figures: str) -> None:
    draft = weigh(ASK.strip() + figures)[1]
    assert draft.options == [] and draft.decision.preferred is None, costs(draft)


KINDS = [
    ("Which option should we choose?", ("Option A", "Option B")),
    ("Which site should we choose?", ("North site", "South site")),
    ("Which roof should we choose?", ("Steel roof", "Tile roof")),
    ("Which of these should we choose?", ("Safety plan", "Drainage plan")),
    ("Which project should we choose?", ("Falcon project", "Palm project")),
    ("Should we expand?", ("Full plan", "Phased plan")),
    ("Which plan should we choose?", ("Plan A", "Plan B", "Plan C")),
    ("Which depot plan should we choose?", ("Safety plan", "Drainage plan", "Lighting plan")),
]
AMOUNTS = ("EUR 680,000", "EUR 390,000", "EUR 720,000")


def priced(names: tuple[str, ...]) -> str:
    return " ".join(f"{n}: {a}." for n, a in zip(names, AMOUNTS, strict=False))


@pytest.mark.parametrize(
    ("question", "names"), KINDS, ids=lambda k: k if isinstance(k, str) else ""
)
def test_the_rule_is_the_same_whatever_the_costs_are_called(
    question: str, names: tuple[str, ...]
) -> None:
    prefers(weigh(f"{question} {priced(names)}")[1], names[1], "390,000")
    for said in (*REPRODUCED, "The regulator wants the lot."):
        asks(*weigh(f"{question} {said} {priced(names)}")[1:])
    said = "We need only one of them."
    prefers(weigh(f"{question} {said} {priced(names)}")[1], names[1], "390,000")


PLANS_ONLY = (("Safety plan", "680000"), ("Drainage plan", "390000"))
FUND = "Which Aswan depot plan should we choose within our budget?"


def test_the_plans_of_a_document_are_no_choice_either() -> None:
    """A list of plans and their costs shows no more than the figures that the employee types."""

    for said in ("", " We need only one of them."):
        prefers(weigh(FUND + said, *PLANS_ONLY, explicit=False)[1], "Drainage plan", "390,000")
    for said in (*REPRODUCED, "The regulator wants the lot.", "Both plans have strong supporters."):
        _, draft, _ = weigh(f"{FUND} {said}", *PLANS_ONLY, explicit=False)
        assert draft.options == [] and draft.decision.preferred is None, costs(draft)
        assert not worked_out(draft) & {"remaining_budget", "savings"}


def test_a_document_that_compares_options_is_a_choice() -> None:
    """Its table calls them options, alternatives or scenarios."""

    supported = "Both plans have strong supporters."  # asked about, until only one is needed
    for said in ("", "We compared both plans.", "The board meets on Monday.",
                 f"{supported} We need only one of them."):  # fmt: skip
        prefers(weigh(f"{FUND} {said}", *PLANS_ONLY)[1], "Drainage plan", "390,000")
    for said in (*REPRODUCED, "We need both plans.", supported):
        assert weigh(f"{FUND} {said}", *PLANS_ONLY)[1].options == []


# -- 3. what shows that one may be taken -----------------------------------------------------------

ALLOWED = [
    "We need only one of them.",
    "We need one of them, not both.",
    "We can only afford one plan.",
    "We can choose either plan.",
    "Choose one of these plans.",
    "Please recommend one of the two.",
    "Only one of them will be built.",
    "Just one plan is needed.",
    "One plan is enough.",
    "Either plan would do.",
    "The two plans are alternatives.",
    "They are competing proposals.",
    "The plans are mutually exclusive.",
    "It is one or the other.",
    "We cannot afford both plans.",
    "We do not need both.",
    "We have to choose between the two plans.",
    "Our options are the safety plan and the drainage plan.",
    "We can take the safety plan or the drainage plan.",
    "We have enough money for only one plan.",
    "Our budget covers only one of them.",
    "It's either the safety plan or the drainage plan.",
    "We'll pick one and drop the other.",
    "The board has asked us to choose one.",
    "Any one of them would do.",
    "Pick the better one.",
    "Please pick one.",
    "We have to settle on a single plan.",
    "We need one of them, not both.",
    "Both plans have strong supporters, but we can choose only one.",
    "The depot opens in May, so we need just one of them.",
    "The board met on Monday. We will fund only one of them.",
    # What the question of the brief asks for, answered in its own words.
    "They are alternatives, of which we need only one.",
]


@FORECAST
@pytest.mark.parametrize("said", ALLOWED)
def test_a_choice_that_the_employee_allows(said: str, rows: Any) -> None:
    for text in (ASK + said + COSTS, f"{PLAIN} {said}", f"{said} {PLAIN}"):
        prefers(weigh(text, *rows)[1], "Drainage plan", "390,000")
    changed = weigh(ASK + said + COSTS, *rows, overrides={"a1": "600000", "a2": "700000"})[1]
    prefers(changed, "Safety plan", "600,000")


AROUND = [
    "It is not true that {}.",
    "If the city agrees, {}.",
    "Unless the law changes, {}.",
    "The contractor believes that {}.",
    "Last year {}.",
    "{} first.",
    "{} this month and the other one later.",
    "{}, but the insurer wants the lot.",
    "{} only if the other is finished.",
    "{} at a time.",
]


@pytest.mark.parametrize("around", AROUND)
@pytest.mark.parametrize("said", [s for s in ALLOWED if not re.search(r", (?:but|so)|\. ", s)])
def test_a_choice_that_is_only_part_of_what_is_said(said: str, around: str) -> None:
    text = around.format(said.rstrip("."))
    draft = weigh(ASK + text + COSTS)[1]
    assert draft.options == [] and draft.decision.preferred is None, text


@pytest.mark.parametrize(
    "said",
    [
        "The law requires one of them.",
        "The insurer wants one of them.",
        "We can do one of them this month.",
        "We still need one of them.",
        "One of them must be done.",
        "One of the plans is mandatory.",
        "We cannot do both plans together.",
        "We cannot do both at the same time.",
        "لا يمكننا تنفيذ الخطتين معًا.",
        "الميزانية لا تكفي لواحد.",
    ],
)
def test_what_can_mean_one_in_particular_or_one_after_the_other(said: str) -> None:
    arabic = not said.isascii()
    typed = ASK_AR + said + COSTS_AR if arabic else ""
    asks(*weigh(PLAIN if arabic else ASK + said + COSTS, wrote=typed)[1:])


@pytest.mark.parametrize(
    "said",
    [
        "We need only one of them. The law obliges us to do both.",
        "We can choose either plan. Still, we cannot select just one of them.",
        "We wanted to choose one, but we have no right to leave either plan out.",
        # What is said of the plans afterwards can take it back.
        "We need only one of them. The other one follows next year.",
        "We can afford only one plan. Both have been promised to the city.",
        "We need only one of them. The first is a legal duty, the second is too.",
        "We need only one of them. The insurer will only pay when both are finished.",
        "The insurer will only pay when both are finished. We need only one of them.",
        # To say that a choice is to be made is not to say that one is enough.
        "We need to choose a plan. The city expects the two of them.",
        "We need to choose a plan for the Aswan depot. The roof cannot wait.",
    ],
)
def test_an_allowed_choice_that_is_denied_too(said: str) -> None:
    asks(*weigh(ASK + said + COSTS)[1:])


@pytest.mark.parametrize(
    "text",
    [
        PLAIN,
        "Which Aswan depot plan should we choose? The safety plan costs EUR 680,000 and the "
        "drainage plan costs EUR 390,000.",
        "Which Aswan depot plan should we choose? The cost of the safety plan is about EUR 680,000. "
        "The drainage plan is estimated at EUR 390,000.",
        "For the Aswan depot, which plan should we choose and why? Safety plan: EUR 680,000. "
        "Drainage plan: EUR 390,000. Please explain.",
        "Which Aswan depot plan should we choose? Our budget is EUR 640,000. Safety plan: "
        "EUR 680,000. Drainage plan: EUR 390,000.",
        "Which Aswan depot plan should we choose: safety plan at EUR 680,000 or drainage plan at "
        "EUR 390,000?",
    ],
)
def test_a_question_and_its_figures_are_enough(text: str) -> None:
    prefers(weigh(text)[1], "rainage plan", "390,000")


# -- 4. named alternatives -------------------------------------------------------------------------

PLAIN_ASKS = [
    "Which plan should we choose for the Aswan depot given our budget?",
    "Which of these plans should we choose for the Aswan depot?",
    "Which plan should we choose for the Aswan depot, and why?",
    "Please help us: which plan should we choose for the Aswan depot?",
    "We need to choose a plan for the Aswan depot. Which plan should we choose?",
    "Which plan should we choose, if any?",
    "Based on our budget, which plan should we choose?",
    "Compare the plans for the Aswan depot. Which should we choose?",
]
PLAIN_FIGURES = [
    "- Safety plan: EUR 680,000\n- Drainage plan: EUR 390,000",
    "Safety plan (EUR 680,000), drainage plan (EUR 390,000).",
    "The safety plan would cost us EUR 680,000. The drainage plan would cost us EUR 390,000.",
    "The cost of the safety plan is about EUR 680,000, while the drainage plan is EUR 390,000.",
    "We were quoted EUR 680,000 for the safety plan and EUR 390,000 for the drainage plan.",
    "The safety plan needs EUR 680,000. The drainage plan needs EUR 390,000.",
    "Costs: safety plan 680,000 EUR, drainage plan 390,000 EUR.",
]
PLAIN_ASKS_AR = [
    "أي الخطتين نختار لمستودع أسوان؟",
    "بناءً على ميزانيتنا، أي خطة نختار؟",
    "من فضلك ساعدنا: أي خطة نختار لمستودع أسوان؟",
    "علينا اختيار خطة لمستودع أسوان. أي خطة نختار؟",
]
PLAIN_FIGURES_AR = [
    "خطة السلامة ستكلفنا 680,000 يورو. خطة الصرف ستكلفنا 390,000 يورو.",
    "خطة السلامة تحتاج إلى 680,000 يورو. خطة الصرف تحتاج إلى 390,000 يورو.",
    "تبلغ تكلفة خطة السلامة حوالي 680,000 يورو بينما تبلغ تكلفة خطة الصرف 390,000 يورو.",
    "التكاليف: خطة السلامة ٦٨٠٬٠٠٠ يورو، خطة الصرف ٣٩٠٬٠٠٠ يورو.",  # noqa: RUF001
]


@pytest.mark.parametrize("figures", PLAIN_FIGURES)
@pytest.mark.parametrize("ask", PLAIN_ASKS)
def test_other_ways_to_ask_and_to_give_a_figure(ask: str, figures: str) -> None:
    """The stricter rule is for what is said beside these; and the same words with one more
    remark are asked about."""

    prefers(weigh(f"{ask} {figures}")[1], "rainage plan", "390,000")
    assert weigh(f"{ask} {figures} The regulator wants the lot.")[1].decision.preferred is None


@pytest.mark.parametrize("figures", PLAIN_FIGURES_AR)
@pytest.mark.parametrize("ask", PLAIN_ASKS_AR)
def test_other_ways_to_ask_in_arabic(ask: str, figures: str) -> None:
    prefers(weigh(PLAIN, wrote=f"{ask} {figures}")[1], "rainage plan", "390,000")
    more = weigh(PLAIN, wrote=f"{ask} {figures} الجهة الرقابية تريد كل ذلك.")[1]
    assert more.decision.preferred is None


@pytest.mark.parametrize(
    "said",
    [
        "We need EUR 680,000 for the safety plan and EUR 390,000 for the drainage plan.",
        "We need one plan for each of the two sides of the site.",
        "We must choose one plan for the drains and one for the fire doors.",
    ],
)
def test_words_of_a_plain_question_that_say_more(said: str) -> None:
    figures = "" if "EUR" in said else COSTS
    assert weigh(ASK + said + figures)[1].decision.preferred is None


OR = "Should we choose the safety plan or the drainage plan?" + COSTS
FORM: dict[str, Any] = {"alternatives": ["Safety plan", "Drainage plan"]}


@FORECAST
def test_named_alternatives_need_no_permission(rows: Any) -> None:
    for said in ("", " We compared both plans.", " The board meets on Monday."):
        prefers(weigh(OR + said, *rows)[1], "rainage plan", "390,000")
        prefers(weigh("What should we do?" + COSTS + said, *rows, **FORM)[1], "rainage", "390,000")
    # Nothing is known of what this says of both, so it is asked about, and the answer settles it.
    said = " Both plans have strong supporters."
    for text, form in ((OR, {}), ("What should we do?" + COSTS, FORM)):
        asks(*weigh(text + said, *rows, **form)[1:])
        only_one = weigh(f"{text}{said} We need only one of them.", *rows, **form)[1]
        prefers(only_one, "rainage", "390,000")


@FORECAST
@pytest.mark.parametrize(
    "said",
    [
        *REPRODUCED,
        "We are not allowed to pick only one.",
        "We cannot leave either of them out.",
        "It is forbidden to skip one of the plans.",
        "We have no permission to omit either plan.",
        "Neither plan may be dropped.",
        "We need the safety plan and the drainage plan.",
        "The permit needs the drainage plan and the safety plan.",
        "The insurer will only pay when both are finished.",
    ],
)
def test_named_alternatives_that_the_employee_denies(said: str, rows: Any) -> None:
    for text, form in ((f"{OR} {said}", {}), (f"What should we do? {said}{COSTS}", FORM)):
        _, draft, _ = weigh(text, *rows, **form)
        assert draft.options == [] and draft.decision.preferred is None, costs(draft)
        assert not worked_out(draft) & {"remaining_budget", "savings"}


THREE = COSTS + " Signage plan: EUR 690,000."
OR_THREE = "Should we choose the safety plan, the drainage plan or the signage plan?"
FORM_THREE: dict[str, Any] = {"alternatives": ["Safety plan", "Drainage plan", "Signage plan"]}


@FORECAST
@pytest.mark.parametrize(
    "said",
    [
        "We need all three.",
        "They are not alternatives.",
        "None of them may be dropped.",
        "The lease obliges us to carry out all three.",
        "We cannot select only one of them.",
        "We need the safety plan, the drainage plan and the signage plan.",
    ],
)
def test_three_named_alternatives_that_the_employee_denies(said: str, rows: Any) -> None:
    for text, form in (
        (f"{OR_THREE} {said}{THREE}", {}),
        (f"What should we do? {said}{THREE}", FORM_THREE),
        (f"{ASK}{said}{THREE}", {}),
    ):
        _, draft, _ = weigh(text, *rows, **form)
        assert draft.options == [] and draft.decision.preferred is None, costs(draft)
        assert not worked_out(draft) & {"remaining_budget", "savings"}


@pytest.mark.parametrize(
    "said", ["", "We need one of them, not all three.", "We cannot afford all three."]
)
def test_three_alternatives_that_compete(said: str) -> None:
    for text, form in (
        (f"{OR_THREE} {said}{THREE}", {}),
        (f"What should we do? {said}{THREE}", FORM_THREE),
        (f"{ASK}{said}{THREE}", {}),
    ):
        prefers(weigh(text, **form)[1], "rainage plan", "390,000")


@pytest.mark.parametrize(
    "said",
    [
        "We cannot choose more than one.",
        "We cannot select both.",
        "We are not able to pick more than one of them.",
        "We are free to drop either plan.",
        "We cannot decide yet.",
    ],
)
def test_what_limits_a_named_choice_does_not_deny_it(said: str) -> None:
    prefers(weigh(f"{OR} {said}")[1], "rainage plan", "390,000")


# -- 5. Arabic -------------------------------------------------------------------------------------

DENIED_AR = [
    "لا يمكننا اختيار خطة واحدة فقط من هاتين الخطتين.",
    "ليس لدينا صلاحية لإسقاط أي من الخطتين.",
    "الجهة الرقابية تريد كل شيء.",
    "لا يجوز ترك شيء.",
    "ممنوع الاكتفاء بواحدة.",
    "الخطتان لهما مؤيدون كثيرون.",
    "إذا وافق المجلس نحتاج إلى خطة واحدة فقط.",
]
ALLOWED_AR = [
    "نحتاج إلى خطة واحدة فقط.",
    "نحتاج إلى واحدة منهما فقط.",
    "سنختار واحدة منهما.",
    "يمكننا تنفيذ خطة واحدة فقط.",
    "خطة واحدة تكفي.",
    "يكفي تنفيذ واحدة منهما.",
    "أي خطة منهما تكفي.",
    "الخطتان بديلتان.",
    "لا نستطيع تمويل الخطتين معًا.",
    "لا نحتاج إلى كلتا الخطتين.",
    "يجب أن نختار بين الخطتين.",
    "إما خطة السلامة أو خطة الصرف.",
    "هي بدائل نحتاج إلى واحد منها فقط.",
    "لدينا ما يكفي لواحدة فقط.",
    "لن نمول سوى واحدة منهما.",
    "سنمول واحدا منهما فقط.",
    "لدينا ميزانية لخطة واحدة فقط.",
    "الميزانية تكفي لواحد فقط.",
]


@FORECAST
@pytest.mark.parametrize("said", DENIED_AR)
def test_a_restriction_that_the_translation_lost_or_reversed(said: str, rows: Any) -> None:
    typed = ASK_AR + said + COSTS_AR
    for english in (PLAIN, ASK + "We need only one of them." + COSTS):
        for changes in CHANGES:
            asks(*weigh(english, *rows, wrote=typed, overrides=changes, says=NAMES)[1:])


@pytest.mark.parametrize("said", ALLOWED_AR)
def test_an_arabic_choice(said: str) -> None:
    typed = ASK_AR + said + COSTS_AR
    for english in (PLAIN, ASK + "We need only one of them." + COSTS):
        prefers(weigh(english, wrote=typed)[1], "Drainage plan", "390,000")
    # A translation that says something else than the employee is asked about.
    asks(*weigh(ASK + "The regulator wants the lot." + COSTS, wrote=typed)[1:])


@pytest.mark.parametrize(
    "said", ["البنك يمول الكل أو لا شيء.", "الخطط مترابطة أو متكاملة.", "نبدأ في يناير أو فبراير."]
)
def test_an_or_in_a_question_whose_costs_are_no_options(said: str) -> None:
    """What the employee typed is read again for the names of the options, also when there are
    none; that used to fail."""

    typed = f"ما الخطة التي يجب أن نختارها لمستودع أسوان؟ {said}{COSTS_AR}"
    assert weigh(PLAIN, wrote=typed)[1].decision.preferred is None


def test_the_plain_arabic_question() -> None:
    prefers(weigh(PLAIN, wrote=ASK_AR + COSTS_AR.strip())[1], "Drainage plan", "390,000")


# -- 6. what the model suggests --------------------------------------------------------------------

MODEL: dict[str, Any] = {"says": ("leasing", "buying"), "explicit": False}
PRICES = (("Leasing", "680000"), ("Buying", "390000"))


@pytest.mark.parametrize(
    "said",
    [
        "The regulator wants leasing and buying.",
        "Leasing and buying are both on the list of the insurer.",
        "We are weighing leasing and buying. The regulator wants the lot.",
        "We are weighing leasing and buying. We cannot select just one.",
    ],
)
def test_two_names_that_a_model_reads_as_options(said: str) -> None:
    """The model may find two names in a sentence; that does not make them compete."""

    ask = "Which should we choose for the Aswan depot within our budget?"
    _, draft, _ = weigh(f"{ask} {said}", *PRICES, **MODEL)
    assert draft.options == [] and draft.decision.preferred is None, costs(draft)
    assert not worked_out(draft) & {"remaining_budget", "savings"}
    for allowed in ("We are weighing leasing and buying.", "Our options are leasing and buying."):
        prefers(weigh(f"{ask} {allowed}", *PRICES, **MODEL)[1], "buying", "390,000")


# -- 7. what the employee puts in the form ---------------------------------------------------------


def test_a_constraint_from_the_form_is_a_statement_too() -> None:
    asks(*weigh(PLAIN, constraints=["We cannot select just one of these plans"])[1:])
    prefers(weigh(PLAIN, constraints=["We need only one of them"])[1], "Drainage plan", "390,000")
