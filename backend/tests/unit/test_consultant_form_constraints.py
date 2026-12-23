"""What the employee types as a constraint counts as much as what the question says (Codex
review 7 of BUG-004, blocker 1).

A restriction is written in the question and then, word for word, in the form's constraints. The
decision has to be the same, wherever the alternatives come from: the question, the form, the names
of the costs or a connected document. What a model reads into the question never binds.

Every case is composed, checked and read in English and Arabic. Fictional names and figures."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from decimal import Decimal
from typing import Any

import pytest

from app.consultant.decide import Draft, decide
from app.consultant.evidence import from_passages, reconcile
from app.consultant.understand import merge_model_frame
from tests.unit.test_consultant_cost_evidence import WHICH, WHICH_AR, WHICH_FITS, weigh, worked_out
from tests.unit.test_consultant_operations import BUDGET, NOW, TODAY, read, reply

TWO = (("Safety plan", 680_000), ("Drainage plan", 390_000))
THREE = (*TWO, ("Lighting plan", 210_000))
TWO_AR = (("خطة السلامة", 680_000), ("خطة الصرف", 390_000))
Rows = Sequence[tuple[str, int]]
ORIGINS = ("question", "form", "names", "table", "prices")
EXPLICIT = ("question", "form", "table")


def ask(origin: str, rows: Rows, said: str = "", **extra: Any) -> tuple[Draft, dict[str, Any]]:
    """The same alternatives and costs, given in the question, in the form, only by the names of
    the costs, as the options of a document, or as rows that only have a cost."""

    arabic = rows[0][0].startswith("خ")
    given = " ".join(f"{n}: {v:,} يورو." if arabic else f"{n}: EUR {v:,}." for n, v in rows)
    names = [n if arabic else f"the {n.lower()}" for n, _ in rows]
    said = f" {said}" if said else ""
    if origin == "question":
        text = (f"هل نختار {' أم '.join(names)}؟" if arabic
                else f"Should we choose {', '.join(names[:-1])} or {names[-1]}?")  # fmt: skip
        return weigh(f"{text}{said} {given}", **extra)[1:]
    if origin == "form":
        text = "ماذا يجب أن نفعل؟" if arabic else "What should we do?"
        return weigh(f"{text}{said} {given}", alternatives=[n for n, _ in rows], **extra)[1:]
    if origin == "names":
        return weigh(f"{WHICH_AR if arabic else WHICH}{said} {given}", **extra)[1:]
    listed = [(n, str(v)) for n, v in rows]
    return weigh(f"{WHICH_AR if arabic else WHICH_FITS}{said}", *listed,
                 explicit=origin == "table", **extra)[1:]  # fmt: skip


def outcome(draft: Draft, brief: dict[str, Any]) -> tuple[Any, ...]:
    """All that the decision says: its lead, its options, what is worked out and what is asked."""

    answer = draft.decision
    return (
        answer.status, answer.action, answer.preferred, answer.fits, answer.over, answer.unknown,
        tuple((o.name, o.feasibility, o.complete) for o in draft.options),
        tuple((c.kind, c.shown()) for c in draft.calculations),
        brief["recommendation"]["text"], brief["ar"], tuple(draft.missing), tuple(draft.missing_ar),
        tuple(s.text for s in draft.scenarios),
    )  # fmt: skip


def nothing_chosen(draft: Draft, brief: dict[str, Any]) -> None:
    assert draft.options == [] and draft.preferred is None and draft.decision.preferred is None
    assert not worked_out(draft) and not draft.decision.fits and not draft.scenarios
    assert draft.missing and draft.missing_ar
    lead = brief["recommendation"]["text"]
    assert "290,000" not in lead and "250,000" not in lead and "affordable" not in lead


JOINT = [
    "Both plans are mandatory.",
    "We cannot select just one of these plans.",
    "We have no discretion to drop either plan.",
    "We need the safety plan and the drainage plan.",
    "The two plans must be implemented together.",
    "The drainage plan depends on the safety plan.",
    "The plans are mandatory.",
    "Both will be carried out.",
    "We are not choosing between them.",
    "يجب تنفيذ الخطتين معًا.",
    "لا يمكننا اختيار خطة واحدة فقط من هاتين الخطتين.",
]


@pytest.mark.parametrize("origin", ORIGINS)
@pytest.mark.parametrize("field", ["question", "form"])
@pytest.mark.parametrize(
    "said",
    ["We are committed to delivering both of them.", "Dropping either one is not permitted.",
     "Management has already ruled that both go ahead.",
     "Our licence is conditional on completing both.",
     "Both are going to happen.", "The investors expect us to finish both.",
     "One cannot work without the other.", "It is not a matter of one or the other.",
     "Leaving one of them out would breach our permit.",
     "The ministry has instructed us to carry out both.", "Skipping one is not an option.",
     "They only make sense together.",
     "Head office told us to deliver both this year.", "We signed up for both.",
     "There is no choice between them: both go in.", "We owe the city both of them.",
     "The bank finances both.", "طلبت الإدارة تنفيذ كليهما.",
        "We can't have one and not the other.",
        "The law wants to see both completed.",
        "نحن ملتزمون بالاثنين.",
     "لا بد من تنفيذ كليهما.", "لا يمكن أن يعمل أحدهما بدون الآخر."],
)  # fmt: skip
def test_named_options_that_are_all_to_be_done(said: str, field: str, origin: str) -> None:
    """What the first runs on unseen wordings showed: named options were still weighed."""

    if field == "form":
        nothing_chosen(*ask(origin, TWO, constraints=[said]))
    else:
        nothing_chosen(*ask(origin, TWO, said))


@pytest.mark.parametrize("origin", ORIGINS)
@pytest.mark.parametrize("limit", JOINT)
def test_a_joint_need_in_the_form_is_one(limit: str, origin: str) -> None:
    draft, brief = ask(origin, TWO, constraints=[limit])
    nothing_chosen(draft, brief)
    assert outcome(draft, brief) == outcome(*ask(origin, TWO, limit))
    # Also beside other constraints, wherever it stands among them.
    others = ["The work must finish by June 2027.", "The board decides."]
    for at in range(3):
        more = [*others[:at], limit, *others[at:]]
        nothing_chosen(*ask(origin, TWO, constraints=more))


@pytest.mark.parametrize("origin", ORIGINS)
@pytest.mark.parametrize(
    "limit",
    ["All three plans are mandatory.", "We cannot select just one of the three plans.",
     "None of the plans may be dropped.", "يجب تنفيذ الخطط الثلاث معًا.",
     "The safety plan, the drainage plan and the lighting plan are all required."],
)  # fmt: skip
def test_three_plans_that_are_all_needed(limit: str, origin: str) -> None:
    draft, brief = ask(origin, THREE, constraints=[limit])
    nothing_chosen(draft, brief)
    assert outcome(draft, brief) == outcome(*ask(origin, THREE, limit))


@pytest.mark.parametrize("origin", ["question", "form"])
def test_two_of_three_that_are_needed_together(origin: str) -> None:
    limit = "We need both the safety plan and the drainage plan."
    draft, brief = ask(origin, THREE, constraints=[limit])
    nothing_chosen(draft, brief)
    assert outcome(draft, brief) == outcome(*ask(origin, THREE, limit))


@pytest.mark.parametrize("origin", ["question", "form", "names"])
@pytest.mark.parametrize(
    "limit",
    ["يجب تنفيذ الخطتين معًا.", "لا يمكننا اختيار خطة واحدة فقط من هاتين الخطتين.",
     "نحتاج إلى خطة السلامة وخطة الصرف معًا.", "Both plans are mandatory."],
)  # fmt: skip
def test_an_arabic_question_with_a_constraint(limit: str, origin: str) -> None:
    draft, brief = ask(origin, TWO_AR, constraints=[limit])
    nothing_chosen(draft, brief)
    if limit != "Both plans are mandatory.":
        assert outcome(draft, brief) == outcome(*ask(origin, TWO_AR, limit))


@pytest.mark.parametrize(
    "limit",
    ["Both plans are mandatory.", "يجب تنفيذ الخطتين معًا.",
     "نحتاج إلى خطة السلامة وخطة الصرف معًا.",
     "We need both the safety plan and the drainage plan."],
)  # fmt: skip
def test_a_translated_question_with_a_constraint(limit: str) -> None:
    """The constraint is not translated: it is read beside both texts."""

    english = ("Should we choose the safety plan or the drainage plan? Safety plan: EUR 680,000. "
               "Drainage plan: EUR 390,000.")  # fmt: skip
    arabic = ("هل نختار خطة السلامة أم خطة الصرف؟ خطة السلامة: 680,000 يورو. خطة الصرف: 390,000 "
              "يورو.")  # fmt: skip
    nothing_chosen(*weigh(english, wrote=arabic, constraints=[limit])[1:])
    for neutral in ("The work must finish by June 2027.", "علينا أن نختار واحدة منهما فقط."):
        draft = weigh(english, wrote=arabic, constraints=[neutral])[1]
        assert draft.preferred is not None


@pytest.mark.parametrize("origin", ["question", "form", "table"])
def test_a_constraint_that_names_the_plans_in_the_other_language(origin: str) -> None:
    nothing_chosen(*ask(origin, TWO, constraints=["نحتاج إلى خطة السلامة وخطة الصرف معًا."]))
    # One of them, or the choice itself, is not both.
    for neutral in ("يجب الانتهاء قبل يونيو 2027.", "يجب أن تكتمل الخطة المختارة قبل يونيو."):
        assert ask(origin, TWO, constraints=[neutral])[0].preferred is not None


@pytest.mark.parametrize("origin", ["question", "form"])
@pytest.mark.parametrize("limit", ["Both plans are mandatory.", "يجب تنفيذ الخطتين معًا."])
def test_a_recalculation_keeps_the_constraint(limit: str, origin: str) -> None:
    changes: dict[str, str] = {}
    for aid, value in (("a1", "600000"), ("a2", "700000"), ("a1", "300000"), ("a2", "200000")):
        changes[aid] = value
        draft, brief = ask(origin, TWO, constraints=[limit], overrides=changes)
        nothing_chosen(draft, brief)
        assert outcome(draft, brief) == outcome(*ask(origin, TWO, limit, overrides=changes))
        # The same figures without it are a choice.
        plain = ask(origin, TWO, overrides=changes)[0]
        assert {o.feasibility for o in plain.options} & {"feasible"}


NEUTRAL = [
    "The work must finish by June 2027.",
    "Finishing by June 2027 is mandatory.",
    "The board must approve the choice.",
    "Payment is due within 30 days.",
    "Both plans must comply with the fire code.",
    "The chosen plan must be reviewed by the insurer.",
    "We can afford only one plan.",
    "We are considering both.",
    "يجب الانتهاء قبل يونيو 2027.",
    "يجب أن يوافق مجلس الإدارة على القرار.",
]


@pytest.mark.parametrize("kind", ["bid", "offer", "building", "workshop"])
@pytest.mark.parametrize("origin", ["question", "form"])
def test_whatever_the_options_are_called(origin: str, kind: str) -> None:
    """The cost of the "Juniper bid" was not read as the cost of the option of that name."""

    rows = ((f"Juniper {kind}", 692_000), (f"Marigold {kind}", 601_500))
    preferred = ask(origin, rows)[0].preferred
    assert preferred is not None and "arigold" in preferred
    for said in ("Both have to be finished by December.", "Neither can be left out."):
        nothing_chosen(*ask(origin, rows, said))
        nothing_chosen(*ask(origin, rows, constraints=[said]))


@pytest.mark.parametrize("origin", EXPLICIT)
@pytest.mark.parametrize("limit", NEUTRAL)
def test_a_constraint_about_something_else_keeps_the_choice(limit: str, origin: str) -> None:
    draft, brief = ask(origin, TWO, constraints=[limit])
    assert draft.preferred is not None and "rainage" in draft.preferred
    assert worked_out(draft) == {"remaining_budget", "savings"}
    plain = ask(origin, TWO)
    assert outcome(draft, brief)[:-1] == outcome(*plain)[:-1]
    preferred = ask(origin, TWO, constraints=[limit], overrides={"a2": "410000"})[0].preferred
    assert preferred is not None


@pytest.mark.parametrize("origin", EXPLICIT)
@pytest.mark.parametrize(
    "said",
    ["We will compare both before the meeting.", "Both must pass an inspection.",
     "We cannot do both.", "Funding both is out of the question.", "The mayor visited both.",
     "Doing both would be too much.", "The board asked us to look at both.",
     "Neither depends on the other.", "The quotes for both are valid until May.",
     "We do not intend to do both.", "لن ننفذ الاثنين."],
)  # fmt: skip
def test_a_remark_on_both_options_keeps_the_choice(said: str, origin: str) -> None:
    """Each has to meet it, or it ends in a choice: neither of them binds the employee to both."""

    for draft, brief in (ask(origin, TWO, said), ask(origin, TWO, constraints=[said])):
        assert draft.preferred is not None and "rainage" in draft.preferred
        assert worked_out(draft) == {"remaining_budget", "savings"}
        assert brief["recommendation"]["text"] == ask(origin, TWO)[1]["recommendation"]["text"]


@pytest.mark.parametrize("origin", EXPLICIT)
@pytest.mark.parametrize(
    "said",
    ["Both look good on paper.", "Staff prefer neither.",
     "The staff council must be told about both.", "Management would like to do both one day.",
     "Both carry some risk.", "Both matter to us.", "The engineer drew both.",
     "كلاهما مناسب للموقع.", "Both need approval.", "If both go ahead, we need more people."],
)  # fmt: skip
def test_a_remark_that_is_not_known_to_leave_the_choice_is_asked_about(
    said: str, origin: str
) -> None:
    """They kept the choice until the eighth review. Nothing here can tell them from "both are
    under contract", so the employee is asked, and "only one of them" settles it."""

    for draft, brief in (ask(origin, TWO, said), ask(origin, TWO, constraints=[said])):
        nothing_chosen(draft, brief)
    if {"neither", "neither.", "must", "If"} & set(said.split()):  # may stand against that too
        return
    one = "We need only one of them."
    for draft, _ in (ask(origin, TWO, f"{said} {one}"), ask(origin, TWO, constraints=[said, one])):
        assert draft.preferred is not None and "rainage" in draft.preferred
        assert worked_out(draft) == {"remaining_budget", "savings"}


@pytest.mark.parametrize("origin", EXPLICIT)
@pytest.mark.parametrize(
    "said",
    ["Only one of them can be approved.", "Weekend work is not permitted.",
     "No discounts are allowed."],
)  # fmt: skip
def test_a_restriction_is_not_a_question_about_a_policy(said: str, origin: str) -> None:
    for draft, _ in (ask(origin, TWO, said), ask(origin, TWO, constraints=[said])):
        assert draft.preferred is not None and "rainage" in draft.preferred


@pytest.mark.parametrize("origin", EXPLICIT)
@pytest.mark.parametrize(
    "said",
    ["The choice must comply with company policy.", "Check it against our approval policy.",
     "Please confirm that the approval rules are met.", "Is a discount allowed?"],
)  # fmt: skip
def test_a_policy_that_is_named_or_asked_about_is_checked(said: str, origin: str) -> None:
    """In either field: no policy was found, so nothing is preferred."""

    for draft, brief in (ask(origin, TWO, said), ask(origin, TWO, constraints=[said])):
        assert draft.preferred is None and draft.decision.preferred is None
        assert "no applicable policy" in brief["recommendation"]["text"]


@pytest.mark.parametrize("origin", ["names", "prices"])
def test_costs_told_only_by_their_names_are_still_asked_about(origin: str) -> None:
    """The conservative rule of the last review, for both fields."""

    for limit in ("The work must finish by June 2027.", "The regulator wants the lot."):
        draft, brief = ask(origin, TWO, constraints=[limit])
        nothing_chosen(draft, brief)
        assert outcome(draft, brief) == outcome(*ask(origin, TWO, limit))
    draft, _ = ask(origin, TWO, constraints=["We need only one of them."])
    assert draft.preferred is not None


# Restrictions on the costs, and not on which plans compete.
MONEY = [
    "Installation is not included in these prices.",
    "The fire licence costs EUR 60,000 and is mandatory.",
    "Our own spending limit is EUR 300,000.",
    "We must also pay for the harbour plan.",
    "The drainage plan excludes the pumps, which cost EUR 300,000.",
]


@pytest.mark.parametrize("origin", ["question", "form"])
@pytest.mark.parametrize("limit", MONEY)
def test_a_constraint_about_the_costs_is_read_like_the_question(limit: str, origin: str) -> None:
    draft, brief = ask(origin, TWO, constraints=[limit])
    same, there = weigh_after(origin, limit)
    assert outcome(draft, brief) == outcome(same, there)
    assert draft.preferred is None and not worked_out(draft)
    assert [o.feasibility for o in draft.options] == ["infeasible", "unknown"]


def weigh_after(origin: str, limit: str) -> tuple[Draft, dict[str, Any]]:
    """The restriction in the question, after the costs: where the form's constraints are read."""

    given = "Safety plan: EUR 680,000. Drainage plan: EUR 390,000."
    if origin == "question":
        text = f"Should we choose the safety plan or the drainage plan? {given} {limit}"
        return weigh(text)[1:]
    return weigh(f"What should we do? {given} {limit}",
                 alternatives=[n for n, _ in TWO])[1:]  # fmt: skip


def test_the_ids_of_the_other_figures_stay_when_a_constraint_has_an_amount() -> None:
    """A recalculation names a figure by its id, also in a run stored before this rule."""

    frame = read("Should we choose the safety plan or the drainage plan? Safety plan: EUR 680,000.",
                 assumptions=[{"label": "Drainage plan", "value": "390000", "currency": "EUR"}],
                 constraints=["The fire licence costs EUR 60,000."])  # fmt: skip
    assert [(a.id, a.value) for a in frame.assumptions] == [
        ("a1", Decimal(680_000)), ("a2", Decimal(390_000)), ("a3", Decimal(60_000))]  # fmt: skip


@pytest.mark.parametrize("says", [("Safety plan", "Drainage plan"), ("Drainage plan",)])
def test_a_model_cannot_lift_a_constraint(says: tuple[str, ...]) -> None:
    for origin in ("question", "form", "names"):
        for limit in ("Both plans are mandatory.", "يجب تنفيذ الخطتين معًا."):
            nothing_chosen(*ask(origin, TWO, constraints=[limit], says=says))


@pytest.mark.parametrize("limit", ["Both plans are mandatory.", "Installation is not included."])
def test_a_model_cannot_make_a_constraint(limit: str) -> None:
    """What a model lists as a constraint is shown as its reading, and binds nothing."""

    question = ("Should we choose the safety plan or the drainage plan? Safety plan: EUR 680,000. "
                "Drainage plan: EUR 390,000.")  # fmt: skip
    frame, _ = merge_model_frame(read(question), reply(constraints=[limit]))
    frame = replace(frame, constraints=(limit,))
    items = from_passages([BUDGET], ["aswan", "depot"], start=1, now=NOW, policy_epoch=1,
                          policy=False)  # fmt: skip
    draft = decide(frame, items, reconcile(items, TODAY, {"EUR"}), [], TODAY, [])
    assert draft.preferred == "the drainage plan"
