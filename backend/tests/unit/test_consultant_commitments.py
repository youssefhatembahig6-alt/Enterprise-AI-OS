"""An option that is already signed, owed or paid for is not left behind by choosing another one
(Codex review 10 of BUG-004).

Whether the commitment can be cancelled, and what would still be owed, is not known. So it is asked,
and nothing is preferred, saved or left over meanwhile: for a commitment to one option, and for one
that names nothing, in the question and in the form, in English and Arabic. What only describes an
option, says that nothing is signed, or that the commitment ends free of charge, leaves the choice.

Every case is composed, checked and read in English and Arabic. Fictional names and figures."""

from __future__ import annotations

from typing import Any

import pytest

from tests.unit.test_consultant_cost_evidence import weigh
from tests.unit.test_consultant_form_constraints import (
    EXPLICIT,
    ORIGINS,
    THREE,
    TWO,
    TWO_AR,
    ask,
    nothing_chosen,
    outcome,
)
from tests.unit.test_consultant_named_options import (
    ARABIC,
    CHEAP,
    DEAR,
    ENGLISH,
    FIELDS,
    ONE,
    ONE_AR,
    chosen,
    in_every_place,
    one_of,
    say,
)

TO_ONE = [
    "We already signed the contract for the safety plan.",
    "We owe the full price of the safety plan.",
    "We paid a non-refundable deposit for the safety plan.",
    "The order for the safety plan cannot be cancelled.",
    "The safety plan is already under contract.",
    "We are contractually bound to the safety plan.",
    "Cancelling the safety plan would cost us a penalty.",
    "There is still an unpaid invoice for the safety plan.",
    "Work on the safety plan has already started.",
    "We have a contract for the safety plan.",
    "We still have to pay for the safety plan whatever happens.",
    "We shook hands with the supplier on the safety plan.",
    "We accepted the quote for the safety plan in writing.",
    "The equipment for the safety plan has arrived.",
    "We would face legal action if we abandoned the safety plan.",
    # Not every way out is free of charge.
    "The contract for the safety plan can be cancelled.",
    "We can cancel the safety plan, but not free of charge.",
    "We have not signed for the drainage plan, only for the safety plan.",
]
TO_ONE_AR = [
    "وقعنا بالفعل عقد خطة السلامة.",
    "علينا كامل ثمن خطة السلامة.",
    "دفعنا عربونًا غير قابل للاسترداد عن خطة السلامة.",
    "لا يمكن إلغاء طلبية خطة السلامة.",
    "نحن ملتزمون بعقد خطة السلامة.",
    "إلغاء خطة السلامة يكلفنا غرامة.",
    "علينا دين مقابل خطة السلامة.",
    "لم نوقع إلا عقد خطة السلامة.",
    "سندفع ثمن خطة السلامة على أي حال.",
    "وصلت معدات خطة السلامة إلى الموقع.",
]
# An amount beside it makes it no price of the option.
WITH_AMOUNT = [
    "We owe EUR 200,000 for the safety plan.",
    "We have a debt of EUR 200,000 for the safety plan.",
    "We already spent EUR 200,000 on the safety plan.",
    "Down payment for the safety plan: EUR 50,000.",
    "Cancelling the safety plan costs EUR 90,000.",
    "We have a loan of EUR 400,000 for the safety plan.",
    "علينا دين قدره 200,000 يورو لخطة السلامة.",
    "دفعنا 100,000 يورو لخطة السلامة.",
    "تبلغ غرامة إلغاء خطة السلامة 90,000 يورو.",
]
UNNAMED = [
    "We are legally committed.",
    "The contract is already signed.",
    "The deposit is non-refundable.",
    "We have an existing non-refundable obligation.",
    "We cannot cancel the order.",
    "One of the two contracts is already signed.",
    "There is an outstanding liability to the supplier.",
    "We cannot get our money back.",
]
UNNAMED_AR = [
    "نحن ملتزمون قانونيًا.",
    "تم توقيع العقد بالفعل.",
    "العربون غير قابل للاسترداد.",
    "علينا مستحقات للمورد.",
    "هناك التزام مالي قائم.",
]
DESCRIBES = [
    "The safety plan takes six months to build.",
    "The safety plan would replace the old alarms.",
    "Our engineers drew up the safety plan in order to protect the staff.",
    "The safety plan was reviewed due to a complaint.",
    "The safety plan includes a maintenance contract.",
    "The drainage plan pays for itself in four years.",
    "The contractor for the drainage plan is well known.",
    "The board approved the budget in June.",
    "We compared the safety plan with last year's plan.",
    "We asked the supplier about the safety plan.",
    "The price of the safety plan is payable in three instalments.",
    "Installation of the safety plan takes two weeks.",
    "Our lawyer will read the contract first.",
    "The safety plan has a ten-year guarantee.",
    "Payments are made monthly.",
    "تستغرق خطة السلامة ستة أشهر.",
    "موقع خطة السلامة قريب من المستودع.",
    "ناقشنا خطة السلامة مع المورد.",
    "يحتاج المقاول إلى رخصة سارية.",
    "سيراجع المحامي العقد أولًا.",
]
NOT_COMMITTED = [
    "We have not signed anything for the safety plan.",
    "No contract has been signed for the safety plan.",
    "The contract for the safety plan has not been signed yet.",
    "We are not committed to the safety plan.",
    "We do not owe anything for the safety plan.",
    "We have no commitments yet.",
    "There are no contracts in place.",
    "The contract for the safety plan is still a draft.",
    "لا اتفاق لدينا حول خطة السلامة.",
    "لم نوقع أي عقد بشأن خطة السلامة.",
    "لا يوجد أي التزام تجاه خطة السلامة.",
    "لسنا ملتزمين بأي شيء.",
]
FREE_TO_END = [
    "The contract for the safety plan can be cancelled free of charge.",
    "We signed the contract for the safety plan. It can be cancelled at no cost.",
    "We paid a deposit for the safety plan. The deposit is fully refundable.",
    "يمكن إلغاء عقد خطة السلامة مجانًا.",
]


def asks_what_is_owed(brief: dict[str, Any], option: str = "") -> None:
    """The question is what the commitment still costs, and not how many options are needed."""

    lead, arabic = brief["recommendation"]["text"], brief["ar"]
    assert "can be cancelled" in lead and "still have to be paid" in lead and option in lead
    assert "إلغاؤه" in arabic and "مستحق" in arabic and option in arabic
    assert "needed together" not in lead and "مطلوبة معًا" not in arabic


# -- a commitment to one option --------------------------------------------------------------------


@pytest.mark.parametrize("origin", ORIGINS)
@pytest.mark.parametrize("said", [*TO_ONE, *TO_ONE_AR])
def test_a_commitment_to_one_option_is_asked_about(said: str, origin: str) -> None:
    rows = TWO if said.isascii() else TWO_AR
    if rows is TWO_AR and origin not in ("question", "form", "names"):
        rows = TWO
    answers = [say(origin, field, said, rows) for field in FIELDS]
    for draft, brief in answers:
        nothing_chosen(draft, brief)
        asks_what_is_owed(brief)
    assert outcome(*answers[0]) == outcome(*answers[1])


@pytest.mark.parametrize("said", WITH_AMOUNT)
def test_an_amount_that_is_owed_is_no_price(said: str) -> None:
    # The plans of a document have English names here.
    origins, rows = (EXPLICIT, TWO) if said.isascii() else (["question", "form"], TWO_AR)
    for origin in origins:
        for field in FIELDS:
            draft, brief = say(origin, field, said, rows)
            nothing_chosen(draft, brief)
            asks_what_is_owed(brief)


@pytest.mark.parametrize("origin", EXPLICIT)
def test_the_option_is_named_and_not_said_to_be_needed(origin: str) -> None:
    for name in ("Safety plan", "Drainage plan"):
        for said in ("We already signed the contract for the {}.", "We owe the full price of {}."):
            _, brief = ask(origin, TWO, said.format(name.lower()))
            asks_what_is_owed(brief, name)


@pytest.mark.parametrize("origin", ORIGINS)
@pytest.mark.parametrize("said", [*TO_ONE[:4], *UNNAMED[:4]])
def test_needing_only_one_does_not_end_a_commitment(said: str, origin: str) -> None:
    answers = in_every_place(origin, said, ONE)
    for draft, brief in answers:
        nothing_chosen(draft, brief)
        asks_what_is_owed(brief)
    assert len({outcome(*a) for a in answers}) == 1


@pytest.mark.parametrize("said", [
    "Should we choose the safety plan or the drainage plan, given that we already signed the "
    "contract for the safety plan? {}",
    "Now that we owe the price of the safety plan, should we choose the safety plan or the "
    "drainage plan? {}",
    "We are legally committed. Should we choose the safety plan or the drainage plan? {}",
])  # fmt: skip
def test_inside_the_question(said: str) -> None:
    given = "Safety plan: EUR 680,000. Drainage plan: EUR 390,000."
    nothing_chosen(*weigh(said.format(given))[1:])


def test_one_of_three() -> None:
    for origin in EXPLICIT:
        for field in FIELDS:
            draft, brief = say(origin, field, TO_ONE[0], THREE)
            nothing_chosen(draft, brief)
            asks_what_is_owed(brief, "Safety plan")


# -- a commitment that names nothing ---------------------------------------------------------------


@pytest.mark.parametrize("origin", ORIGINS)
@pytest.mark.parametrize("said", [*UNNAMED, *UNNAMED_AR])
def test_a_commitment_that_names_nothing_is_asked_about(said: str, origin: str) -> None:
    for field in FIELDS:
        draft, brief = say(origin, field, said)
        nothing_chosen(draft, brief)
        asks_what_is_owed(brief)


# -- through a recalculation and a translation -----------------------------------------------------


@pytest.mark.parametrize("origin", EXPLICIT)
@pytest.mark.parametrize("said", [TO_ONE[0], TO_ONE[1], UNNAMED[0]])
def test_it_is_still_owed_after_recalculations(said: str, origin: str) -> None:
    changes: dict[str, str] = {}
    for aid, value in ((CHEAP, "410000"), (DEAR, "300000"), (DEAR, "700000")):
        changes[aid] = value
        for field in FIELDS:
            nothing_chosen(*say(origin, field, said, overrides=changes))


@pytest.mark.parametrize(("typed", "reading"), [
    (TO_ONE_AR[0], TO_ONE[0]),
    (TO_ONE_AR[1], TO_ONE[1]),
    (UNNAMED_AR[0], UNNAMED[0]),
    # One of the two texts is enough: the translation lost it, or added it.
    (TO_ONE_AR[0], "The safety plan is ready."),
    ("خطة السلامة جاهزة.", TO_ONE[0]),
])  # fmt: skip
def test_a_translated_commitment(typed: str, reading: str) -> None:
    for ar, en in (("", ""), (f" {ONE_AR}", f" {ONE}")):
        draft, brief = weigh(
            ENGLISH.format(f" {reading}{en}"), wrote=ARABIC.format(f" {typed}{ar}")
        )[1:]
        nothing_chosen(draft, brief)


# -- what leaves the choice ------------------------------------------------------------------------


@pytest.mark.parametrize("origin", EXPLICIT)
@pytest.mark.parametrize("field", FIELDS)
@pytest.mark.parametrize("said", [*DESCRIBES, *NOT_COMMITTED, *FREE_TO_END])
def test_what_is_no_commitment_leaves_the_choice(said: str, field: str, origin: str) -> None:
    chosen(say(origin, field, said)[0])


@pytest.mark.parametrize("said", [DESCRIBES[0], NOT_COMMITTED[0], FREE_TO_END[0]])
def test_and_wherever_only_one_is_said(said: str) -> None:
    for origin in EXPLICIT:
        for draft, _ in in_every_place(origin, said, one_of(said)):
            chosen(draft)


@pytest.mark.parametrize("said", [
    "We can pay for only one of them.", "We can only pay for one.", "يمكننا دفع ثمن واحدة فقط.",
])  # fmt: skip
def test_what_we_can_pay_for_is_no_debt(said: str) -> None:
    for origin in EXPLICIT:
        for field in FIELDS:
            chosen(say(origin, field, said)[0])


@pytest.mark.parametrize("said", [
    "The archive move is mandatory and billed separately.",
    "The archive move is billed separately, on top of the price.",
    "With the drainage plan we would have to pay for the archive move as well.",
])  # fmt: skip
def test_what_is_paid_for_something_else_is_no_commitment(said: str) -> None:
    question = (
        "Should we choose the safety plan or the drainage plan? Safety plan: EUR 680,000. "
        f"Drainage plan: EUR 390,000. Archive move: EUR 66,000. {said}"
    )
    _, draft, brief = weigh(question)
    lead = brief["recommendation"]["text"]
    assert len(draft.options) == 2 and "“Archive move” has to be paid as well" in lead
    assert "can be cancelled" not in lead


@pytest.mark.parametrize("said", [
    # The way out is for the other option, or for less than what was signed.
    "We signed the contract for the safety plan. The contract for the drainage plan can be "
    "cancelled free of charge.",
    "We signed the contract for the safety plan. The deposit is fully refundable.",
    "The contract for the safety plan cannot be cancelled free of charge.",
])  # fmt: skip
def test_a_way_out_ends_only_what_it_is_said_of(said: str) -> None:
    for origin in EXPLICIT:
        for field in FIELDS:
            nothing_chosen(*say(origin, field, said))


# -- a refund or a cancellation ends only its own commitment (Codex review 11) ---------------------

SIGNED, SIGNED_AR = "We signed the contract for the safety plan", "وقعنا عقد خطة السلامة"
REFUND, REFUND_AR = "the deposit is fully refundable", "العربون قابل للاسترداد بالكامل"
OTHER_ENDS = "the drainage plan can be cancelled free of charge"
OTHER_ENDS_AR = "يمكن إلغاء خطة الصرف مجانًا"
STILL_BOUND = [
    # What the review reported, first as it was.
    f"{SIGNED}. The deposit is fully refundable.",
    f"{SIGNED}, but {REFUND}.",
    "The deposit is fully refundable, but we signed the contract for the safety plan.",
    f"We owe the full price of the safety plan, but {REFUND}.",
    "We are legally committed. The drainage plan can be cancelled free of charge.",
    # The other order, and the other way to join them.
    "The deposit is fully refundable. We signed the contract for the safety plan.",
    "The deposit is fully refundable, but we owe the full price of the safety plan.",
    f"We are legally committed, but {OTHER_ENDS}.",
    "The drainage plan can be cancelled free of charge, but we are legally committed.",
    "The drainage plan can be cancelled free of charge. We are legally committed.",
    # Without a word between them, or for something else.
    "We signed the contract for the safety plan with a fully refundable deposit.",
    f"We paid the full price of the safety plan, but {REFUND}.",
    "We owe the full price of the safety plan. The contract can be cancelled free of charge.",
    "We signed the contract for the safety plan. The office lease can be cancelled free of charge.",
    f"{SIGNED} and {OTHER_ENDS}.",
]
STILL_BOUND_AR = [
    f"{SIGNED_AR}. {REFUND_AR}.",
    f"{SIGNED_AR}، لكن {REFUND_AR}.",
    f"{REFUND_AR}، لكننا {SIGNED_AR}.",
    f"علينا كامل ثمن خطة السلامة، لكن {REFUND_AR}.",
    f"نحن ملتزمون قانونيًا. {OTHER_ENDS_AR}.",
    f"{OTHER_ENDS_AR} لكننا ملتزمون قانونيًا.",
]
# Here the way out is for all that was agreed.
ENDED = [
    f"{SIGNED}, but it can be cancelled free of charge.",
    f"{SIGNED}. The contract can be cancelled free of charge.",
    "The contract for the safety plan, which we signed in May, can be cancelled free of charge.",
    "We can cancel the contract for the safety plan at any time and at no cost.",
    "We signed a contract. It can be cancelled at no cost.",
    f"We paid a deposit for the safety plan, but {REFUND}.",
    "The deposit that we paid for the safety plan is fully refundable.",
    "The deposit is fully refundable.",
    "The drainage plan can be cancelled free of charge.",
]
ENDED_AR = [
    f"{SIGNED_AR}، لكن يمكن إلغاؤه مجانًا.",
    f"دفعنا عربونًا عن خطة السلامة، لكن {REFUND_AR}.",
]


@pytest.mark.parametrize("origin", EXPLICIT)
@pytest.mark.parametrize("said", STILL_BOUND)
def test_a_way_out_of_one_thing_leaves_the_others_owed(said: str, origin: str) -> None:
    answers = [say(origin, field, said) for field in FIELDS]
    for draft, brief in answers:
        nothing_chosen(draft, brief)
        asks_what_is_owed(brief)
    assert outcome(*answers[0]) == outcome(*answers[1])


@pytest.mark.parametrize("origin", ["question", "form"])
@pytest.mark.parametrize("said", STILL_BOUND_AR)
def test_a_way_out_of_one_thing_leaves_the_others_owed_in_arabic(said: str, origin: str) -> None:
    for field in FIELDS:
        draft, brief = say(origin, field, said, TWO_AR)
        nothing_chosen(draft, brief)
        asks_what_is_owed(brief)


@pytest.mark.parametrize("origin", ["question", "form"])
@pytest.mark.parametrize("said", [*ENDED, *ENDED_AR])
def test_a_way_out_of_all_that_was_agreed_leaves_the_choice(said: str, origin: str) -> None:
    for field in FIELDS:
        chosen(say(origin, field, said, TWO if said.isascii() else TWO_AR)[0])


@pytest.mark.parametrize("said", STILL_BOUND[1:5])
def test_it_is_still_owed_beside_only_one_and_after_a_recalculation(said: str) -> None:
    for origin in EXPLICIT:
        for draft, brief in in_every_place(origin, said, ONE):
            nothing_chosen(draft, brief)
        for field in FIELDS:
            nothing_chosen(*say(origin, field, said, overrides={CHEAP: "410000"}))
            nothing_chosen(*say(origin, field, said, overrides={DEAR: "300000"}))


@pytest.mark.parametrize(("typed", "reading"), [
    (STILL_BOUND_AR[1], STILL_BOUND[1]),
    # The translation lost the contract, or lost the refund.
    (STILL_BOUND_AR[1], "The deposit is fully refundable."),
    (STILL_BOUND_AR[1], "We signed the contract for the safety plan."),
    (STILL_BOUND_AR[4], STILL_BOUND[4]),
    (STILL_BOUND_AR[4], "The drainage plan can be cancelled free of charge."),
])  # fmt: skip
def test_a_translated_way_out(typed: str, reading: str) -> None:
    nothing_chosen(*weigh(ENGLISH.format(f" {reading}"), wrote=ARABIC.format(f" {typed}"))[1:])


@pytest.mark.parametrize(("question", "wrote"), [
    ("Should we choose the safety plan or the cost plan for the Halden warehouse? We are legally "
     "bound. The cost plan can be cancelled for free. Safety plan: 680,000 euros. Cost plan: "
     "390,000 euros.",
     ARABIC.format(f" {STILL_BOUND_AR[4]}").replace("الصرف؟", "الصرف لمستودع هالدن؟", 1)),
    (ENGLISH.format(" Installation: EUR 20,000. We are legally committed. The installation can be "
                    "cancelled free of charge."), None),
    (ENGLISH.format(" Installation: EUR 20,000. We signed the contract for the safety plan. The "
                    "contract for the installation can be cancelled free of charge."), None),
])  # fmt: skip
def test_a_way_out_of_a_cost_that_is_no_option_ends_no_other(
    question: str, wrote: str | None
) -> None:
    """A real model read "خطة الصرف" as "the cost plan", which is none of the options."""

    _, draft, brief = weigh(question, wrote=wrote) if wrote else weigh(question)
    nothing_chosen(draft, brief)
    asks_what_is_owed(brief)


# -- a debt for both options is no need of both ----------------------------------------------------


@pytest.mark.parametrize("rows", [TWO, TWO_AR])
@pytest.mark.parametrize("origin", ["question", "form"])
@pytest.mark.parametrize("said", [
    "علينا ديون للخطتين.",
    "علينا دفع ثمن الخطتين.",
    "يجب سداد فواتير الخطتين.",
    "علينا مستحقات عن كلتا الخطتين.",
    "We must pay the invoices for both plans.",
    "We have to pay for both plans.",
])  # fmt: skip
def test_a_debt_for_both_is_not_called_a_need(said: str, origin: str, rows: Any) -> None:
    for text in ([said], [said, one_of(said)], [one_of(said), said]):
        for draft, brief in (ask(origin, rows, " ".join(text)),
                             ask(origin, rows, constraints=text)):  # fmt: skip
            nothing_chosen(draft, brief)
            assert "needed together" not in brief["recommendation"]["text"]
            assert "مطلوبة معًا" not in brief["ar"]
            assert "whether you need only one of them" in brief["recommendation"]["text"]


@pytest.mark.parametrize("said", [
    "Both plans are mandatory.", "يجب تنفيذ الخطتين معًا.",
    "We need both plans, and we must pay for both.", "نحتاج إلى الخطتين معًا وعلينا دفع ثمنهما.",
])  # fmt: skip
def test_a_need_of_both_is_still_called_one(said: str) -> None:
    rows = TWO if said.isascii() else TWO_AR
    for field in FIELDS:
        _, brief = say("question", field, said, rows)
        assert "needed together" in brief["recommendation"]["text"]
        assert "مطلوبة معًا" in brief["ar"]
