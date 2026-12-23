"""Options that are named stand only while nothing unknown is said of all of them (Codex review 8
of BUG-004).

A duty or a commitment can be said in any number of ways ("we owe the full price of both plans",
"both are already under contract"), so no list of them is ever complete. What is not understood of
the options together is asked about, in the question and in the form alike, and nothing is
preferred, saved or left over meanwhile. The same rule already held for options that only the names
of the costs show.

Every case is composed, checked and read in English and Arabic. Fictional names and figures."""

from __future__ import annotations

from typing import Any

import pytest

from app.consultant.decide import Draft
from tests.unit.test_consultant_cost_evidence import WHICH_AR, WHICH_FITS, weigh, worked_out
from tests.unit.test_consultant_form_constraints import (
    EXPLICIT,
    ORIGINS,
    TWO,
    TWO_AR,
    ask,
    nothing_chosen,
    outcome,
)

FIELDS = ("question", "form")
DEAR, CHEAP = "a1", "a2"


def say(origin: str, field: str, said: str, rows: Any = TWO, **extra: Any
        ) -> tuple[Draft, dict[str, Any]]:  # fmt: skip
    if field == "form":
        return ask(origin, rows, constraints=[said], **extra)
    return ask(origin, rows, said, **extra)


def chosen(draft: Draft) -> None:
    """The cheaper plan, with the figures that it always had."""

    assert draft.preferred is not None
    assert [o.feasibility for o in draft.options] == ["infeasible", "feasible"]
    figures = {(c.kind, c.shown()) for c in draft.calculations}
    assert {("remaining_budget", "EUR 250,000"), ("savings", "EUR 290,000")} <= figures


# -- what the review reported ----------------------------------------------------------------------

REPORTED = [
    "We owe the full price of both plans.",
    "We signed non-cancellable orders for both plans.",
    "Both plans are already under contract.",
    "تم التعاقد على الخطتين بالفعل.",
]


@pytest.mark.parametrize("origin", ORIGINS)
@pytest.mark.parametrize("field", FIELDS)
@pytest.mark.parametrize("said", REPORTED)
def test_the_four_reported_obligations(said: str, field: str, origin: str) -> None:
    nothing_chosen(*say(origin, field, said))


@pytest.mark.parametrize("origin", ["question", "form", "names"])
@pytest.mark.parametrize("field", FIELDS)
@pytest.mark.parametrize("said", REPORTED)
def test_the_four_beside_an_arabic_question(said: str, field: str, origin: str) -> None:
    nothing_chosen(*say(origin, field, said, TWO_AR))


@pytest.mark.parametrize("origin", ["question", "form", "names"])
@pytest.mark.parametrize("field", FIELDS)
@pytest.mark.parametrize("said", REPORTED)
def test_the_four_through_recalculations(said: str, field: str, origin: str) -> None:
    changes: dict[str, str] = {}
    for aid, value in ((CHEAP, "410000"), (DEAR, "300000"), (DEAR, "700000"), (CHEAP, "200000")):
        changes[aid] = value
        nothing_chosen(*say(origin, field, said, overrides=changes))
        # The same figures without it are a choice.
        plain = ask(origin, TWO, overrides=changes)[0]
        assert {o.feasibility for o in plain.options} & {"feasible"}


ENGLISH = ("Should we choose the safety plan or the drainage plan?{} Safety plan: EUR 680,000. "
           "Drainage plan: EUR 390,000.")  # fmt: skip
ARABIC = ("هل نختار خطة السلامة أم خطة الصرف؟{} خطة السلامة: 680,000 يورو. خطة الصرف: 390,000 "
          "يورو.")  # fmt: skip
TRANSLATED = [
    ("نحن مدينون بالثمن الكامل للخطتين.", "We owe the full price of both plans."),
    ("وقعنا أوامر غير قابلة للإلغاء للخطتين.",
     "We signed non-cancellable orders for both plans."),
    ("تم التعاقد على الخطتين بالفعل.", "Both plans are already under contract."),
    # A translation that lost it, and one that added it.
    ("تم التعاقد على الخطتين بالفعل.", "The plan is good."),
    ("الوقت ضيق.", "Both plans are already under contract."),
]  # fmt: skip


@pytest.mark.parametrize(("typed", "reading"), TRANSLATED)
def test_a_translated_question(typed: str, reading: str) -> None:
    both = weigh(ENGLISH.format(f" {reading}"), wrote=ARABIC.format(f" {typed}"))[1:]
    nothing_chosen(*both)
    changed = {CHEAP: "410000"}
    nothing_chosen(*weigh(ENGLISH.format(f" {reading}"), wrote=ARABIC.format(f" {typed}"),
                          overrides=changed)[1:])  # fmt: skip


@pytest.mark.parametrize("explicit", [True, False])
def test_a_translated_question_with_the_plans_of_a_document(explicit: bool) -> None:
    rows = [(name, str(value)) for name, value in TWO]
    for typed, reading in TRANSLATED[:3]:
        extra: dict[str, Any] = {"wrote": f"{WHICH_AR} {typed}"}
        nothing_chosen(*weigh(f"{WHICH_FITS} {reading}", *rows, explicit=explicit, **extra)[1:])
        extra = {"wrote": WHICH_AR, "constraints": [typed]}
        nothing_chosen(*weigh(WHICH_FITS, *rows, explicit=explicit, **extra)[1:])
    chosen(weigh(WHICH_FITS, *rows, explicit=explicit, wrote=WHICH_AR)[1])


@pytest.mark.parametrize("said", REPORTED)
def test_a_translated_question_with_the_form(said: str) -> None:
    nothing_chosen(*weigh(ENGLISH.format(""), wrote=ARABIC.format(""), constraints=[said])[1:])


# -- no list of duties -----------------------------------------------------------------------------

UNKNOWN = [
    # Invented words: nothing can know them, so nothing but the reference to both decides.
    "Both plans are flimmered.",
    "We zorbled both of them.",
    "They have been quandled since March.",
    "The city plombed the two plans.",
    "Each plan is under a varnicle.",
    "Neither plan can be throndled.",
    "The safety plan and the drainage plan are flimmered.",
    "The safety plan is flimmered and so is the drainage plan.",
    "The safety plan is flimmered. The drainage plan is flimmered.",
    "The safety plan is flimmered. The drainage plan is flimmered too.",
    "The safety plan was flimmered in May; the drainage plan was flimmered in June.",
    "The first is half flimmered and the second starts next week.",
    "The plans are flimmered.",
    "One is not flimmered without the other.",
    "We compared both plans and flimmered them.",
    "Both must comply with the fire code and are flimmered.",
    "Whatever we say, both plans are flimmered.",
    "Both are also flimmered.",
    "كلا الخطتين مزبرقتان.",
    "زبرقنا الخطتين في مارس.",
    "لا يمكن زبرقة أي منهما.",
    "زبرقنا خطة السلامة وخطة الصرف.",
    "الخطط مزبرقة.",
    "زبرقنا أمر شراء لكل خطة.",
    "سنزبرق كامل قيمة الخطتين.",
    "زبرقنا الأولى والثانية بعد شهر.",
    "المورّدان زبرقا الدفعة الأولى.",
    "المشروعان بدآ في مارس.",
    "أخبرنا الموردين بزبرقة الخطتين.",
    "Tell the suppliers that both are flimmered.",
    "خطة السلامة مزبرقة وخطة الصرف كذلك.",
]


@pytest.mark.parametrize("origin", EXPLICIT)
@pytest.mark.parametrize("field", FIELDS)
@pytest.mark.parametrize("said", UNKNOWN)
def test_what_is_not_understood_of_all_of_them_is_asked(said: str, field: str, origin: str) -> None:
    nothing_chosen(*say(origin, field, said))


@pytest.mark.parametrize(
    "said",
    ["Both are locked in.", "Work on both starts in March.", "Both invoices are due in April.",
     "The bank has paid for the two of them.", "Both suppliers have been paid.",
     "Cancelling either would cost us the full price.", "دفعنا عربونًا لكليهما.",
     "The safety plan is under contract. The drainage plan has been paid for.",
     "بدأ العمل في الاثنين."],
)  # fmt: skip
@pytest.mark.parametrize("origin", EXPLICIT)
@pytest.mark.parametrize("field", FIELDS)
def test_other_commitments(said: str, field: str, origin: str) -> None:
    nothing_chosen(*say(origin, field, said))


@pytest.mark.parametrize(
    "question",
    ["Both plans are already under contract. Should we choose the safety plan or the drainage "
     "plan?",
     "Should we choose the safety plan or the drainage plan, given that both are under contract?",
     "Should we choose the safety plan or the drainage plan now both contracts are signed?",
     "Should we choose the safety plan or the drainage plan? Pick one of them and pay for both.",
     "Should we choose the safety plan or the drainage plan? Compare both and do both.",
     "Should we choose the safety plan or the drainage plan? Check both contracts we signed.",
     "Now that we owe both, should we choose the safety plan or the drainage plan?",
     "Both plans are already under contract. The safety plan or the drainage plan?",
     "We owe the full price of both plans. We are choosing between the two.",
     "We need only one of them. Both are already under contract. Should we choose the safety plan "
     "or the drainage plan?"],
)  # fmt: skip
def test_wherever_it_is_said(question: str) -> None:
    rows = " Safety plan: EUR 680,000. Drainage plan: EUR 390,000."
    draft = weigh(question + rows)[1]
    assert not draft.options and draft.preferred is None and not worked_out(draft)
    nothing_chosen(*weigh(question + rows, alternatives=["Safety plan", "Drainage plan"])[1:])


def test_three_options() -> None:
    three = (*TWO, ("Lighting plan", 210_000))
    for said in ("All three are already under contract.", "They are all under contract.",
                 "Both the safety plan and the lighting plan are under contract."):  # fmt: skip
        for origin in EXPLICIT:
            for field in FIELDS:
                assert say(origin, field, said, three)[0].preferred is None


@pytest.mark.parametrize("origin", EXPLICIT)
def test_what_is_asked(origin: str) -> None:
    """The question names the options and says what to answer, in both languages."""

    draft, brief = ask(origin, TWO, "Both plans are already under contract.")
    lead = brief["recommendation"]["text"]
    for name in ("Safety plan", "Drainage plan"):
        assert name in lead and name in brief["ar"]
    assert "only one" in lead and "واحد" in brief["ar"]
    assert any("only one" in m for m in draft.missing) and len(draft.missing) == 1


# -- the choice stays ------------------------------------------------------------------------------

CHOICE = [
    "We need only one of them.",
    "We can afford only one plan.",
    "We cannot afford both plans.",
    "They are alternatives.",
    "The two plans are mutually exclusive.",
    "One plan is enough.",
    "It is one or the other.",
    "It has to be one or the other, not both.",
    "We have made no commitment to either.",
    "We do not need both plans.",
    "Both plans have strong supporters, but we can choose only one.",
    "We have not signed for either of them yet.",
    "Neither plan has been ordered.",
    "We will sign for just one.",
    "Only one of the plans gets built.",
    "We have not signed anything for either.",
    "Nothing has been signed yet, and only one will go ahead.",
    "The board has decided to fund one of them.",
    "لا نستطيع تحمل تكلفة الاثنين.",
    "لا نريد الاثنتين.",
    "لا يمكن اعتماد أكثر من واحد منهما.",
    "علينا الاختيار بينهما.",
    "الخطط بدائل.",
    "نحتاج إلى خطة واحدة فقط.",
    "لا نستطيع تمويل الخطتين.",
    "هما بديلان.",
]
APART = [
    # A restriction that says nothing of the options as a group.
    "The work must finish by June 2027.",
    "The board must approve the choice.",
    "Payment is due within 30 days.",
    "All staff must be trained first.",
    "Every invoice goes through the finance team.",
    "The chosen plan must be reviewed by the insurer.",
    "The one we choose must follow the fire code.",
    "Management plans to decide in May.",
    "Everything must be ready by June 2027.",
    "يجب الانتهاء قبل يونيو 2027.",
    "يجب تدريب جميع الموظفين أولًا.",
    "الاجتماع يوم الاثنين.",
]
UNDERSTOOD = [
    # Said of both, and known to leave the choice open.
    "Both plans must comply with the fire code.",
    "We compared both plans.",
    "The engineers have reviewed the two plans.",
    "Both plans were studied by our engineers last month.",
    "Please compare the two plans carefully.",
    "Both prices include VAT.",
    "The safety plan takes six months and the drainage plan takes four.",
    "The drainage plan is quicker to build than the safety plan.",
    "The safety plan was reviewed in May. The drainage plan was reviewed in June.",
    "The safety plan is in the north. The drainage plan is in the south.",
    "Either one solves the problem.",
    "The two differ mainly in price.",
    "We discussed both at length.",
    "درسنا الخطتين.",
    "يجب أن تلتزم الخطتان بقواعد البناء.",
]


@pytest.mark.parametrize("origin", EXPLICIT)
@pytest.mark.parametrize("field", FIELDS)
@pytest.mark.parametrize("said", CHOICE + APART + UNDERSTOOD)
def test_a_genuine_choice_stays(said: str, field: str, origin: str) -> None:
    chosen(say(origin, field, said)[0])


@pytest.mark.parametrize("origin", ["question", "form"])
@pytest.mark.parametrize("said", CHOICE)
def test_a_genuine_choice_stays_through_recalculations(said: str, origin: str) -> None:
    changes: dict[str, str] = {}
    for aid, value, kinds in ((CHEAP, "410000", ["infeasible", "feasible"]),
                              (DEAR, "300000", ["feasible", "feasible"])):  # fmt: skip
        changes[aid] = value
        draft = say(origin, "form", said, overrides=changes)[0]
        # Two that both fit are compared, and neither is preferred on its cost.
        assert [o.feasibility for o in draft.options] == kinds
        assert (draft.preferred is not None) == ("infeasible" in kinds)


def test_an_arabic_question_keeps_its_choice() -> None:
    for origin in ("question", "form"):
        for said in (*CHOICE[-3:], *APART[-3:], *UNDERSTOOD[-2:]):
            for field in FIELDS:
                chosen(say(origin, field, said, TWO_AR)[0])


@pytest.mark.parametrize(
    "question",
    ["Which of the two should we choose, the safety plan or the drainage plan?",
     "Between the two, should we choose the safety plan or the drainage plan?",
     "Should we choose the safety plan or the drainage plan, and what are the risks of both?",
     "Tell us whether the safety plan or the drainage plan is better for the two depots.",
     "We have two offers: the safety plan and the drainage plan. Which one should we choose?",
     "We are considering the safety plan and the drainage plan. Which one should we choose?",
     "Should we choose the safety plan or the drainage plan? Please compare both and explain the "
     "risks of each.",
     "Should we choose the safety plan or the drainage plan? Outline how both would affect us.",
     "Should we choose the safety plan or the drainage plan? Evaluate both and recommend one.",
     "Which option suits the Aswan depot - the safety plan and the drainage plan?"],
)  # fmt: skip
def test_asking_about_both_is_not_a_remark(question: str) -> None:
    rows = " Safety plan: EUR 680,000. Drainage plan: EUR 390,000."
    assert weigh(question + rows, alternatives=["Safety plan", "Drainage plan"])[1].preferred


@pytest.mark.parametrize("origin", EXPLICIT)
@pytest.mark.parametrize("field", FIELDS)
@pytest.mark.parametrize("said", ["Both matter to us.", "كلاهما مهم لنا."])
def test_a_harmless_remark_may_be_asked_about(said: str, field: str, origin: str) -> None:
    """The accepted price of the rule. The employee's answer settles it."""

    nothing_chosen(*say(origin, field, said))
    chosen(say(origin, field, f"{said} We need only one of them.")[0])


@pytest.mark.parametrize("origin", EXPLICIT)
@pytest.mark.parametrize("field", FIELDS)
@pytest.mark.parametrize(
    "said",
    ["Both plans are under contract, but we need only one of them.",
     "We signed non-cancellable orders for both plans. We need only one of them.",
     "We owe the full price of both plans. One plan is enough.",
     "Both plans are under contract. We can afford only one plan.",
     "The contracts are signed. We need only one of them.",
     "Both plans are signed, and only one will go ahead.",
     "تم التعاقد على الخطتين بالفعل. نحتاج إلى خطة واحدة فقط."],
)  # fmt: skip
def test_what_was_committed_to_is_owed_however_many_are_needed(
    said: str, field: str, origin: str
) -> None:
    """That one is enough does not take back what was signed for the other."""

    nothing_chosen(*say(origin, field, said))


# -- a needed expense beside a genuine choice ------------------------------------------------------

BRINDLE = ("Should we choose the Brindle plan or the Orlop plan?{} Safety plan: EUR 90,000. "
           "Drainage plan: EUR 80,000. Brindle plan: EUR 700,000. Orlop plan: EUR 590,000."
           )  # fmt: skip


def two_ways(said: str) -> list[tuple[Draft, dict[str, Any]]]:
    return [weigh(BRINDLE.format(f" {said}"))[1:],
            weigh(BRINDLE.format(""), constraints=[said])[1:]]  # fmt: skip


@pytest.mark.parametrize(
    "said",
    ["We need both the safety plan and the drainage plan in addition to whichever option we "
     "choose.",
     "Both the safety plan and the drainage plan are mandatory regardless of which option we "
     "choose.",
     "We must also pay for both the safety plan and the drainage plan."],
)  # fmt: skip
def test_a_needed_expense_keeps_its_options(said: str) -> None:
    for draft, _ in two_ways(said):
        assert [o.feasibility for o in draft.options] == ["infeasible", "unknown"]
        assert draft.preferred is None and not worked_out(draft)


def test_a_commitment_to_the_options_beside_another_expense() -> None:
    other = "The safety plan and the drainage plan belong to another project."
    for said in ("The Brindle plan and the Orlop plan are already under contract.",
                 "We owe the full price of the Brindle plan and the Orlop plan."):  # fmt: skip
        for draft, _ in two_ways(f"{other} {said}"):
            assert draft.preferred is None
            assert not worked_out(draft)
    for draft, _ in two_ways(other):
        assert [o.feasibility for o in draft.options] == ["infeasible", "feasible"]
        assert draft.preferred is not None


def test_question_and_form_say_the_same() -> None:
    for said in (*REPORTED, *UNKNOWN, *CHOICE, *APART, *UNDERSTOOD, "Both matter to us."):
        for origin in EXPLICIT:
            assert outcome(*say(origin, "question", said)) == outcome(*say(origin, "form", said))


# -- needing one of them does not say that only one has to be paid (Codex review 9) ----------------

ONE, ONE_AR = "We need only one of them.", "نحتاج إلى واحدة منهما فقط."
LIABLE = [
    "Both plans are payable in full.",
    "We are in debt for both plans.",
    # None of these was reported, and no list of words for a debt is the reason that they are asked.
    "We are on the hook for both plans.",
    "The supplier will bill us for the two plans.",
    "Neither deposit can be recovered.",
    "Both plans are flimmered.",
    "Both plans are popular and payable in full.",
    "Both plans are supported by a loan.",
    "It is important to have both.",
    "الخطتان مستحقتا الدفع بالكامل.",
    "علينا ديون للخطتين.",
    "سيخصم البنك قيمة الخطتين من حسابنا.",
    "كلتا الخطتين مزبرقتان.",
    "الخطتان للتنفيذ.",
]
HARMLESS = [
    "Both plans matter to us.",
    "Both look good on paper.",
    "Both plans have strong supporters.",
    "كلاهما مهم لنا.",
    "الموظفون يدعمون الخطتين.",
]


def in_every_place(origin: str, said: str, one: str, rows: Any = TWO, **extra: Any
                   ) -> list[tuple[Draft, dict[str, Any]]]:  # fmt: skip
    """The two sentences in both orders: in the question, in the form, and one in each."""

    return [
        ask(origin, rows, f"{said} {one}", **extra),
        ask(origin, rows, f"{one} {said}", **extra),
        ask(origin, rows, constraints=[said, one], **extra),
        ask(origin, rows, constraints=[one, said], **extra),
        ask(origin, rows, said, constraints=[one], **extra),
        ask(origin, rows, one, constraints=[said], **extra),
    ]


def one_of(said: str) -> str:
    return ONE if said.isascii() else ONE_AR


@pytest.mark.parametrize("origin", ORIGINS)
@pytest.mark.parametrize("said", LIABLE)
def test_what_has_to_be_paid_is_asked_wherever_only_one_is_said(said: str, origin: str) -> None:
    for rows in (TWO, TWO_AR) if origin in ("question", "form", "names") else (TWO,):
        answers = in_every_place(origin, said, one_of(said), rows)
        for draft, brief in answers:
            nothing_chosen(draft, brief)
        assert len({outcome(*a) for a in answers}) == 1


@pytest.mark.parametrize("origin", ORIGINS)
@pytest.mark.parametrize("said", HARMLESS)
def test_a_harmless_remark_is_settled_wherever_only_one_is_said(said: str, origin: str) -> None:
    answers = in_every_place(origin, said, one_of(said))
    for draft, _ in answers:
        chosen(draft)
    assert len({outcome(*a) for a in answers}) == 1


@pytest.mark.parametrize("origin", EXPLICIT)
@pytest.mark.parametrize("said", LIABLE[:2])
def test_the_order_makes_no_difference_through_recalculations(said: str, origin: str) -> None:
    changes: dict[str, str] = {}
    for aid, value in ((CHEAP, "410000"), (DEAR, "300000"), (DEAR, "700000")):
        changes[aid] = value
        for draft, brief in in_every_place(origin, said, ONE, overrides=changes):
            nothing_chosen(draft, brief)
        one = ask(origin, TWO, ONE, overrides=changes)[0]
        for draft, _ in in_every_place(origin, HARMLESS[0], ONE, overrides=changes):
            assert draft.preferred == one.preferred and worked_out(draft) == worked_out(one)
            assert draft.options


@pytest.mark.parametrize("said", [
    "Although both plans are payable in full, we need only one of them.",
    "We need only one of them, although both plans are payable in full.",
    "We need only one of them, but we are in debt for both.",
    "We are in debt for both plans and need only one of them.",
])  # fmt: skip
def test_both_in_one_sentence(said: str) -> None:
    for origin in ORIGINS:
        for field in FIELDS:
            nothing_chosen(*say(origin, field, said))


def test_a_translated_debt_and_only_one() -> None:
    for typed, reading in (("الخطتان مستحقتا الدفع بالكامل.", LIABLE[0]),
                           ("علينا ديون للخطتين.", LIABLE[1])):  # fmt: skip
        for ar, en in ((f" {typed} {ONE_AR}", f" {reading} {ONE}"),
                       (f" {ONE_AR} {typed}", f" {ONE} {reading}")):  # fmt: skip
            nothing_chosen(*weigh(ENGLISH.format(en), wrote=ARABIC.format(ar))[1:])
    chosen(weigh(ENGLISH.format(f" {HARMLESS[0]} {ONE}"),
                 wrote=ARABIC.format(f" {ONE_AR} كلاهما مهم لنا."))[1])  # fmt: skip


def test_a_debt_for_both_options_beside_a_needed_expense() -> None:
    besides = "We must also pay for both the safety plan and the drainage plan."
    owed = "The Brindle plan and the Orlop plan are payable in full."
    for said in (f"{owed} {ONE}", f"{ONE} {owed}", f"{besides} {owed} {ONE}",
                 f"{ONE} {besides} {owed}"):  # fmt: skip
        for draft, _ in two_ways(said):
            assert draft.preferred is None and draft.options == [] and not worked_out(draft)
