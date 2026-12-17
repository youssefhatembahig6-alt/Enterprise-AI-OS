"""PR 1 review corrections: the typed decision is authoritative and is checked end to end.

The scenarios here are synthetic (a warehouse automation decision in EUR, a vendor choice)
as well as the Riyadh fixture, so the rules are shown not to depend on one example.
Figures always come from the question or from the documents in the test.
"""

from __future__ import annotations

import copy
import itertools
import json
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

import pytest

from app.chat.translation import TranslationFailed, to_english
from app.consultant import brief as briefs
from app.consultant import calc, guard, render
from app.consultant import judge as jd
from app.consultant.decide import Draft, SalesFact, decide
from app.consultant.evidence import Item, from_passages, reconcile
from app.consultant.schemas import ConsultantInput
from app.consultant.understand import FRAME_SCHEMA, Frame, merge_model_frame, read_frame
from app.reporting.model_client import FakeModelClient

TODAY = date(2026, 12, 17)
NOW = datetime(2026, 12, 17, 9, 0, tzinfo=UTC)


def doc(text: str, title: str, doc_id: str = "d1") -> dict[str, Any]:
    return {
        "span_text": text,
        "title": title,
        "document_id": doc_id,
        "version": 1,
        "generation": 1,
        "point_id": "p1",
        "char_start": 0,
        "char_end": len(text),
        "text_sha256": "0" * 64,
    }


MEMO = (
    "# Atlas warehouse automation\n\n"
    "**Status:** Approved by the board on 1 October 2026\n"
    "**Budget:** EUR 500,000 for the automation project\n\n"
    "## Options\n\nThe board asked for a choice between the robot line and the conveyor "
    "upgrade.\n"
)
ATLAS = [doc(MEMO, "Atlas automation memo")]
UNRELATED = doc(
    "# Canteen menu\n\nThe canteen budget for coffee is EUR 9,000 this year.\n"
    "Lunch is served from 12:00.\n",
    "Canteen menu",
    "d9",
)


def ask(robot: str | None, conveyor: str | None, *, delay: bool = True) -> str:
    choices = "install the robot line, upgrade the conveyor" + (
        " or delay the automation project" if delay else ""
    )
    if not delay:
        choices = "install the robot line or upgrade the conveyor"
    text = f"Should we {choices}?"
    if robot:
        text += f" Robot line: EUR {robot}."
    if conveyor:
        text += f" Conveyor upgrade: EUR {conveyor}."
    return text


def run(
    question: str, docs: list[dict[str, Any]], extra: ConsultantInput | None = None
) -> tuple[Frame, list[Item], Draft]:
    frame = read_frame(question, extra)
    items = from_passages(docs, list(frame.topics), start=1, now=NOW, policy_epoch=1, policy=False)
    asked = {a.currency for a in frame.money_assumptions() if a.currency}
    return frame, items, decide(frame, items, reconcile(items, TODAY, asked), [], TODAY)


def compose(
    frame: Frame,
    items: list[Item],
    draft: Draft,
    judgment: jd.Judgment | None = None,
    language: str = "en",
) -> briefs.Composed:
    return briefs.compose(
        frame=frame,
        items=items,
        sales=[],
        sql=[],
        draft=draft,
        judgment=judgment,
        conflicts=[],
        coverage={"documents": "complete"},
        as_of="2026-12-17",
        now=NOW.isoformat(),
        language=language,
    )


def explain(reply: Any, frame: Frame, items: list[Item], draft: Draft) -> Any:
    text = reply if isinstance(reply, str) else json.dumps(reply)
    return jd.check_explanation(text, frame, items, draft)


def point(option: str, text: str, aspect: str = "advantage") -> dict[str, Any]:
    return {
        "points": [{"option": option, "aspect": aspect, "text": text, "evidence_ids": []}],
        "risks": [],
        "counterarguments": [],
        "next_steps": [],
    }


def note(key: str, text: str) -> dict[str, Any]:
    reply: dict[str, Any] = {"points": [], "risks": [], "counterarguments": [], "next_steps": []}
    reply[key] = [{"text": text, "evidence_ids": []}]
    return reply


OVER = ask("620,000", "450,000")  # robot line over, conveyor within, delay unknown


# -- the ten contradiction cases from the review -----------------------------------------------


def test_case_1_over_budget_option_described_as_affordable() -> None:
    frame, items, draft = run(OVER, ATLAS)
    robot = next(o for o in draft.options if "robot" in o.name)
    assert robot.feasibility == "infeasible"
    for text in (
        "The robot line is affordable.",
        "The robot line stays within the budget.",
        "خط الروبوتات في حدود الميزانية.",
    ):
        found, problems = explain(point(robot.name, text), frame, items, draft)
        assert found is None and any("budget_fit" in p for p in problems), (text, problems)


def test_case_2_under_budget_option_described_as_over_budget() -> None:
    frame, items, draft = run(OVER, ATLAS)
    conveyor = next(o for o in draft.options if "conveyor" in o.name)
    assert conveyor.feasibility == "feasible"
    for text in ("The conveyor upgrade exceeds the budget.", "ترقية السير تتجاوز الميزانية."):
        found, problems = explain(point(conveyor.name, text), frame, items, draft)
        assert found is None and any("budget_fit" in p for p in problems), problems


def test_case_3_text_contradicting_the_preferred_option() -> None:
    frame, items, draft = run(OVER, ATLAS)
    made = compose(frame, items, draft)
    assert made.brief["recommendation"]["preferred_option"] == "Upgrade the conveyor"
    # The review's reply: free text recommending the over-budget option.
    found, problems = explain(
        {"recommendation": "Choose the robot line. It is within budget.", "preferred": None},
        frame,
        items,
        draft,
    )
    assert found is None and problems
    # Even if such text reached the brief, the check refuses it.
    forged = copy.deepcopy(made.brief)
    forged["recommendation"]["text"] = "Choose the robot line. It is within budget."
    with pytest.raises(briefs.BriefInconsistent, match="recommendation text"):
        briefs.check_brief(forged, draft, made.templates)
    forged = copy.deepcopy(made.brief)
    forged["recommendation"]["preferred_option"] = "Install the robot line"
    with pytest.raises(briefs.BriefInconsistent):
        briefs.check_brief(forged, draft, made.templates)


def test_case_4_no_preferred_but_prose_recommends_a_prohibited_option() -> None:
    frame, items, draft = run(ask("620,000", "540,000"), ATLAS)  # both over budget
    assert draft.preferred is None and draft.decision.action == "replan"
    for key, text in (
        ("counterarguments", "Go with the robot line anyway."),
        ("next_steps", "Select the robot line and start hiring."),
        ("risks", "We recommend the robot line."),
        ("next_steps", "نوصي بخط الروبوتات."),
    ):
        found, problems = explain(note(key, text), frame, items, draft)
        assert found is None and any("directive" in p for p in problems), (text, problems)


def test_case_5_correct_number_attributed_to_the_wrong_option() -> None:
    frame, items, draft = run(OVER, ATLAS)
    conveyor = next(o for o in draft.options if "conveyor" in o.name)
    robot = next(o for o in draft.options if "robot" in o.name)
    found, problems = explain(
        point(conveyor.name, f"Unlike {robot.name}, it needs no new floor space."),
        frame,
        items,
        draft,
    )
    assert found is None and any("must not describe" in p for p in problems)
    made = compose(frame, items, draft)
    swapped = copy.deepcopy(made.brief)
    a, b = swapped["options"][0], swapped["options"][1]
    a["reason"], b["reason"] = b["reason"], a["reason"]
    with pytest.raises(briefs.BriefInconsistent, match="not its own"):
        briefs.check_brief(swapped, draft, made.templates)
    swapped = copy.deepcopy(made.brief)
    a, b = swapped["options"][0], swapped["options"][1]
    a["cost"], b["cost"] = b["cost"], a["cost"]
    with pytest.raises(briefs.BriefInconsistent, match="not its own"):
        briefs.check_brief(swapped, draft, made.templates)


def test_case_6_wrong_sign_or_direction() -> None:
    frame, items, draft = run(OVER, ATLAS)
    before = calc.Input("net sales Q1 2026", Decimal("200"), "money", "EUR", "e1")
    after = calc.Input("net sales Q2 2026", Decimal("150"), "money", "EUR", "e1")
    draft.calculations.append(
        calc.percent_change("k9", before, after, "Net sales change from Q1 2026 to Q2 2026")
    )
    found, problems = explain(note("risks", "Net sales rose sharply."), frame, items, draft)
    assert found is None and any("went down" in p for p in problems)
    found, problems = explain(note("risks", "Net sales fell sharply."), frame, items, draft)
    assert found is not None, problems
    assert guard.translation_problems("Net sales fell.", "ارتفع صافي المبيعات.") == [
        "translation_changed_direction"
    ]


def test_case_7_contradictory_arabic_recommendation() -> None:
    frame, items, draft = run(OVER, ATLAS)
    made = compose(frame, items, draft, language="ar")
    arabic = made.brief["arabic"]["recommendation/text"]
    assert arabic == render.headline(draft.decision, "ar")
    forged = copy.deepcopy(made.brief)
    forged["arabic"]["recommendation/text"] = "اختر «install the robot line» لأنه ضمن الميزانية."
    with pytest.raises(briefs.BriefInconsistent, match="Arabic recommendation"):
        briefs.check_brief(forged, draft, made.templates)
    forged = copy.deepcopy(made.brief)
    path = next(p for p in made.templates if p.startswith("options/"))
    forged["arabic"][path] = "يقع ضمن الميزانية."
    with pytest.raises(briefs.BriefInconsistent, match="differs from the rules"):
        briefs.check_brief(forged, draft, made.templates)


def test_case_8_contradiction_introduced_during_translation() -> None:
    frame, items, draft = run(OVER, ATLAS)
    conveyor = next(o for o in draft.options if "conveyor" in o.name)
    reply = point(conveyor.name, "The upgrade reuses the existing building layout.")
    found, problems = explain(reply, frame, items, draft)
    assert found is not None, problems
    made = compose(frame, items, draft, found, language="ar")
    (path,) = made.model_paths
    for bad in (
        "الترقية تتجاوز الميزانية.",  # adds a budget conclusion
        "الترقية معتمدة ومربحة.",  # adds approval and profitability
        "نوصي بالترقية.",  # adds a choice
        "الترقية توفر 50,000 يورو.",  # adds a figure
    ):
        assert guard.translation_problems(made.model_paths[path], bad), bad
        forged = copy.deepcopy(made.brief)
        forged["arabic"][path] = bad
        with pytest.raises(briefs.BriefInconsistent):
            briefs.check_brief(forged, draft, made.templates)
    good = copy.deepcopy(made.brief)
    good["arabic"][path] = "تعيد الترقية استخدام تخطيط المبنى الحالي."
    briefs.check_brief(good, draft, made.templates)


def test_case_9_contradiction_introduced_after_recalculation() -> None:
    frame, items, before = run(OVER, ATLAS)
    made = compose(frame, items, before)
    conveyor = next(a for a in frame.assumptions if "conveyor" in a.label.lower())
    extra = ConsultantInput(overrides={conveyor.id: Decimal("540000")})
    frame2, items2, after = run(OVER, ATLAS, extra)
    assert before.decision.action == "select" and after.decision.action == "replan"
    assert after.preferred is None
    # The old brief can never be published for the recalculated decision...
    with pytest.raises(briefs.BriefInconsistent):
        briefs.check_brief(made.brief, after, made.templates)
    # ...and the recalculated brief says what the new decision says.
    again = compose(frame2, items2, after, language="ar")
    assert again.brief["recommendation"]["preferred_option"] is None
    assert "EUR 40,000" in again.brief["recommendation"]["text"]
    assert "EUR 40,000" in again.brief["arabic"]["recommendation/text"]


@pytest.mark.parametrize(
    "text",
    [
        "The board has approved this plan.",
        "This option is profitable.",
        "It delivers a strong return on investment.",
        "The project is already completed.",
        "This complies with company policy.",
        "Postponing the project avoids the overage costs of the other options.",
        "The cost of postponing could be higher than continuing.",
        "Waiting reduces the overall spending.",
        "تكلفة التأجيل قد تكون أقل من الاستمرار.",
        "الخطة معتمدة من المجلس.",
        "هذا الخيار مربح.",
        "المشروع مكتمل.",
    ],
)
def test_case_10_unsupported_approval_profitability_or_completion_claims(text: str) -> None:
    frame, items, draft = run(OVER, ATLAS)
    found, problems = explain(note("risks", text), frame, items, draft)
    assert found is None and problems


# -- three-state feasibility ---------------------------------------------------------------

COSTS = {"feasible": "450,000", "infeasible": "620,000", "unknown": None}


@pytest.mark.parametrize(
    ("robot", "conveyor"), list(itertools.product(COSTS, COSTS)), ids=lambda s: str(s)
)
def test_every_combination_of_known_unknown_and_infeasible(robot: str, conveyor: str) -> None:
    frame, items, draft = run(ask(COSTS[robot], COSTS[conveyor]), ATLAS)
    states = {o.name: o.feasibility for o in draft.options}
    assert states["install the robot line"] == robot
    assert states["upgrade the conveyor"] == conveyor
    assert states["delay the automation project"] == "unknown"
    feasible = [n for n, s in states.items() if s == "feasible"]
    d = draft.decision
    # Unknown never becomes feasible, and only a feasible option can be preferred.
    if len(feasible) == 1:
        assert (d.action, d.preferred) == ("select", feasible[0])
        assert len(d.basis) == 3
    else:
        assert d.preferred is None and d.basis == ()
        if len(feasible) == 2:
            assert d.action == "compare"
        elif "infeasible" in (robot, conveyor):
            assert d.action == "replan"
            assert d.pause == "delay the automation project"  # an interim step only
        else:
            assert d.action == "facts_only"
    made = compose(frame, items, draft, language="ar")
    briefs.check_brief(made.brief, draft, made.templates)
    text = made.brief["recommendation"]["text"]
    if d.action == "replan":
        assert "not a choice shown to be better" in text
        assert "back to the budget owner" in text


def test_postponement_is_never_preferred_without_its_cost() -> None:
    # The review's case: phased 1,850,000 over budget, postpone cost unknown.
    q = (
        "Should NileTech continue with the Riyadh expansion, phase recruitment or postpone "
        "the project? Full expansion: USD 1,950,000. Phased expansion: USD 1,850,000."
    )
    budget = doc(
        "# Riyadh office decision\n\n**Status:** Approved on 18 November 2026\n"
        "**Budget:** USD 1.8 million for the first 18 months\n",
        "Riyadh office decision",
    )
    frame, items, draft = run(q, [budget])
    assert draft.decision.action == "replan" and draft.preferred is None
    assert draft.decision.pause == "postpone the project"
    found, problems = explain(
        {"recommendation": "Postpone the project.", "preferred": "postpone the project"},
        frame,
        items,
        draft,
    )
    assert found is None and problems
    made = compose(frame, items, draft)
    assert [o["preferred"] for o in made.brief["options"]] == [False, False, False]
    assert any("postpone" in m for m in made.brief["missing"])


def test_no_budget_means_no_preference() -> None:
    _, _, draft = run(OVER, [])
    assert draft.budget is None
    assert all(o.feasibility == "unknown" for o in draft.options)
    assert draft.decision.action in ("unbudgeted", "gather") and draft.preferred is None


# -- malformed model replies: controlled rejection, never an exception ----------------------

MALFORMED: list[Any] = [
    {"points": {"option": "A"}, "risks": [], "counterarguments": [], "next_steps": []},
    {"points": "everything is fine", "risks": [], "counterarguments": [], "next_steps": []},
    {"points": [], "risks": {"text": "x"}, "counterarguments": [], "next_steps": []},
    {"points": [["upgrade the conveyor", "advantage"]], "risks": []},
    {"points": None, "risks": None},
    {"points": [{"option": None, "aspect": "advantage", "text": "Fine.", "evidence_ids": []}]},
    {"points": [{"option": "upgrade the conveyor", "aspect": "great", "text": "Fine idea."}]},
    {"points": [{"option": "upgrade the conveyor", "aspect": "advantage", "text": 7}]},
    {"risks": [{"text": "Hiring risk.", "evidence_ids": "e1"}]},
    {"risks": [{"text": "Hiring risk.", "evidence_ids": [1, 2]}]},
    {"risks": [{"text": "Hiring risk.", "evidence_ids": ["e999"]}]},
    {"risks": [{"text": {"nested": ["deep"]}, "evidence_ids": []}]},
    {"risks": [{"text": "Hiring risk.", "evidence_ids": [], "score": 3}]},
    {"recommendation": "Wait", "tradeoffs": {"option": "A"}},
    {"risks": [{"text": "x" * 500, "evidence_ids": []}]},
    {"risks": [{"text": "Hiring risk.", "evidence_ids": []}] * 50},
    [],
    "null",
    "true",
    '{"points": [{"option": "upgrade the conveyor", "aspect": "adv',
    "{" * 3000,
    '{"risks": [' + ",".join(['{"text": "a risk here", "evidence_ids": []}'] * 400) + "]}",
    "Sure! Here is the JSON you asked for.",
]


@pytest.mark.parametrize("reply", MALFORMED, ids=range(len(MALFORMED)))
def test_malformed_explanations_are_rejected_without_exceptions(reply: Any) -> None:
    frame, items, draft = run(OVER, ATLAS)
    text = reply if isinstance(reply, str) else json.dumps(reply)
    found, problems = jd.check_explanation(text, frame, items, draft)
    assert found is None and problems


@pytest.mark.parametrize(
    "raw",
    [
        {"alternatives": {"a": "install the robot line"}},
        {"alternatives": "install the robot line"},
        {"objective": ["x"]},
        {"searches": [1, 2]},
        {"constraints": None},
        {"alternatives": ["x" * 999]},
        {"alternatives": ["install the robot line"], "extra": True},
        {"alternatives": [{"name": "install the robot line"}]},
        None,
        [],
        "text",
    ],
)
def test_malformed_question_readings_leave_the_rules_reading(raw: Any) -> None:
    frame = read_frame(OVER, None)
    merged, dropped = merge_model_frame(frame, raw)
    assert merged == frame and dropped


def test_question_reading_schema_is_strict() -> None:
    assert FRAME_SCHEMA["additionalProperties"] is False
    frame = read_frame("Should we expand the warehouse?", None)
    merged, dropped = merge_model_frame(
        frame,
        {
            "objective": "Decide on the warehouse",
            "alternatives": [],
            "constraints": [],
            "searches": ["warehouse capacity"],
        },
    )
    assert merged.model_read and "warehouse capacity" in merged.topics and not dropped


def test_explanation_schema_constrains_names_and_ids() -> None:
    frame, items, draft = run(OVER, ATLAS)
    schema = jd.response_schema(frame, items, draft)
    point_schema = schema["properties"]["points"]["items"]
    assert point_schema["properties"]["option"]["enum"] == [o.name for o in draft.options]
    ids = point_schema["properties"]["evidence_ids"]["items"]["enum"]
    assert set(ids) == set(jd.valid_ids(frame, items, draft))
    assert schema["additionalProperties"] is False


# -- evidence ------------------------------------------------------------------------------


def test_irrelevant_passages_are_excluded() -> None:
    _, items, draft = run(OVER, [*ATLAS, UNRELATED])
    assert all("canteen" not in i.quote.lower() for i in items)
    assert draft.budget is not None and draft.budget.value == Decimal("500000")


def test_near_duplicate_lines_are_kept_once_and_disagreements_kept() -> None:
    copy_doc = doc(MEMO.replace("Atlas warehouse", "Atlas  warehouse"), "Atlas memo copy", "d2")
    _, items, _ = run(OVER, [*ATLAS, copy_doc])
    budget_lines = [i for i in items if i.is_budget]
    assert len(budget_lines) == 1
    other = doc(MEMO.replace("500,000", "560,000"), "Atlas memo revised", "d3")
    _, items, draft = run(OVER, [*ATLAS, other])
    assert len([i for i in items if i.is_budget]) == 2
    assert draft.decision.budget_conflict and draft.preferred is None


def test_approved_budget_beats_a_proposed_one() -> None:
    proposal = doc(
        "# Atlas warehouse automation proposal\n\n**Status:** Proposed by operations\n"
        "**Budget:** EUR 700,000 requested for the automation project\n",
        "Atlas automation proposal",
        "d4",
    )
    _, _, draft = run(OVER, [*ATLAS, proposal])
    assert draft.budget is not None and draft.budget.value == Decimal("500000")
    assert not draft.decision.budget_conflict
    assert any("proposed, not approved" in c.text for c in draft.conflicts)
    # The proposal is analysed as a scenario, never as the company's budget.
    assert draft.hypothetical is not None and draft.hypothetical.value == Decimal("700000")
    assert any("not approved" in s.text for s in draft.scenarios)


def test_the_latest_effective_approved_budget_wins() -> None:
    later = doc(
        MEMO.replace("1 October 2026", "1 December 2026").replace("500,000", "650,000"),
        "Atlas automation memo (revised)",
        "d5",
    )
    _, _, draft = run(OVER, [*ATLAS, later])
    assert draft.budget is not None and draft.budget.value == Decimal("650000")
    assert any("most recent" in c.text for c in draft.conflicts)
    assert draft.decision.action == "compare"  # both options fit the revised budget


def test_targets_are_not_read_as_achieved_results() -> None:
    target = doc(
        "# Atlas automation goals\n\nTarget: automation project savings of EUR 80,000 a year "
        "by 2028.\n",
        "Atlas automation goals",
        "d6",
    )
    _, items, draft = run(OVER, [*ATLAS, target])
    goal = next(i for i in items if "80,000" in i.quote)
    assert goal.nature == "target" and not goal.is_budget
    assert any(c.kind == "target" for c in reconcile(items, TODAY, {"EUR"}))
    assert draft.budget is not None and draft.budget.value == Decimal("500000")


def test_a_hypothetical_budget_never_replaces_the_official_one() -> None:
    q = OVER + " Assume a budget of EUR 700,000."
    frame, items, draft = run(q, ATLAS)
    assert draft.budget is not None and draft.budget.value == Decimal("500000")
    assert draft.decision.budget_kind == "official"
    assert draft.hypothetical is not None and draft.hypothetical.value == Decimal("700000")
    assert draft.decision.action == "select"  # decided on the official budget
    assert draft.scenarios and all("your figure" in s.text for s in draft.scenarios)
    made = compose(frame, items, draft)
    roles = {c["role"]: c["shown"] for c in made.brief["constraints"]}
    assert roles == {"official": "EUR 500,000", "hypothetical": "EUR 700,000"}
    scenario_ids = {c.id for c in draft.calculations if "scenario" in c.notes}
    assert scenario_ids and not scenario_ids & set(made.brief["financial_impact"])


def test_a_stated_budget_binds_only_when_no_official_budget_exists() -> None:
    q = OVER + " Our budget is EUR 500,000."
    _, _, draft = run(q, [])
    assert draft.decision.budget_kind == "assumption"
    assert "not a verified record" in render.headline(draft.decision, "en")
    assert draft.status != "recommend"


def test_policy_version_in_force_is_used() -> None:
    base = (
        "# Discount approval policy\n\n**Effective:** {date}\n\n"
        "| Discount | Approver |\n|---|---|\n"
        "| Up to 10% | Account executive |\n| More than 10% up to {top}% | {who} |\n"
    )
    old = doc(base.format(date="2025-01-01", top=20, who="Sales director"), "Discount policy")
    new = doc(
        base.format(date="2026-09-01", top=25, who="Chief financial officer"),
        "Discount policy v2",
        "d8",
    )
    frame = read_frame("Should we offer a 15% discount on a one-year contract?", None)
    items = from_passages(
        [old, new], list(frame.topics), start=1, now=NOW, policy_epoch=1, policy=True
    )
    draft = decide(frame, items, reconcile(items, TODAY, set()), [], TODAY)
    assert draft.policy is not None and "Chief financial officer" in draft.policy.text
    assert any("2026-09-01" in c.text for c in draft.conflicts)


# -- English and Arabic consistency -----------------------------------------------------------

QUESTIONS = {
    "en": OVER,
    "msa": "هل نركّب خط الروبوتات، أم نطوّر السير الناقل، أم نؤجل مشروع الأتمتة؟ "
    "خط الروبوتات: 620,000 يورو. ترقية السير الناقل: 450,000 يورو.",
    "egyptian": "نركّب خط الروبوتات ولا نطوّر السير ولا نأجّل مشروع الأتمتة؟ "
    "خط الروبوتات بـ 620,000 يورو وترقية السير بـ 450,000 يورو.",
}
READING = json.dumps({"english": OVER})


@pytest.mark.parametrize("variant", ["en", "msa", "egyptian"])
def test_equivalent_questions_reach_the_same_decision(variant: str) -> None:
    question = QUESTIONS[variant]
    if variant != "en":
        question = to_english(FakeModelClient({"translate": [READING]}), question)
    frame, items, draft = run(question, ATLAS)
    _, reference_items, reference = run(OVER, ATLAS)
    assert draft.decision == reference.decision
    assert [c.as_dict() for c in draft.calculations] == [
        c.as_dict() for c in reference.calculations
    ]
    assert draft.missing == reference.missing
    assert [i.id for i in items] == [i.id for i in reference_items]
    language = "en" if variant == "en" else "ar"
    made = compose(frame, items, draft, language=language)
    if language == "ar":
        rec = made.brief["arabic"]["recommendation/text"]
        assert rec == render.headline(reference.decision, "ar")
        for figure in guard.figures(render.headline(reference.decision, "en")):
            assert figure in rec


def test_a_translation_that_changes_a_figure_is_refused() -> None:
    wrong = json.dumps({"english": OVER.replace("450,000", "540,000")})
    with pytest.raises(TranslationFailed):
        to_english(FakeModelClient({"translate": [wrong]}), QUESTIONS["msa"])


def test_arabic_rule_sentences_keep_every_amount_and_direction() -> None:
    for robot, conveyor in (("620,000", "450,000"), ("620,000", "540,000"), ("420,000", "450,000")):
        frame, items, draft = run(ask(robot, conveyor), ATLAS)
        made = compose(frame, items, draft, language="ar")
        for n, c in enumerate(draft.calculations):
            ar = made.brief["arabic"][f"calculations/{n}/label"]
            assert c.shown() in ar
            if c.kind == "budget_variance":
                assert "يتجاوز" in ar
            if c.kind == "remaining_budget":
                assert "يتجاوز" not in ar


def test_quotes_are_never_translated() -> None:
    frame, items, draft = run(OVER, ATLAS)
    made = compose(frame, items, draft, language="ar")
    quotes = {f["text"] for f in made.brief["facts"] if f["kind"] == "verified_fact"}
    assert quotes and not quotes & set(made.brief["arabic"].values())
    names = briefs.translatable_names(draft, frame, made.templates)
    assert not {n for n in names if n in quotes}


# -- the sales measure direction is kept in Arabic ------------------------------------------


def test_sales_trend_is_investigated_not_explained() -> None:
    frame = read_frame("Why did net sales change between Q1 2026 and Q2 2026?", None)
    sales = [
        SalesFact(
            "Net sales were EUR 200 in Q1 2026 and EUR 150 in Q2 2026.",
            "e1",
            {"Q1 2026": (Decimal("200"), "EUR"), "Q2 2026": (Decimal("150"), "EUR")},
        )
    ]
    draft = decide(frame, [], [], sales, TODAY)
    assert draft.decision.action == "investigate" and draft.preferred is None
    assert any("causes" in m for m in draft.missing)


def test_arabic_amount_words_are_whole_words() -> None:
    assert guard.figures("افتح الفرع الآن") == []
    assert guard.figures("قد يؤخر التأجيل النمو في الخليج") == []
    for amount in ("ألف دولار", "بمليون", "والملايين", "خمسة آلاف", "بالمئة", "ريالات"):
        assert guard.figures(amount), amount


def test_a_repeated_model_sentence_is_kept_once() -> None:
    frame, items, draft = run(OVER, ATLAS)
    same = "Delaying may slow the rollout across the sites."
    reply = {
        "points": [],
        "risks": [{"text": same, "evidence_ids": []}],
        "counterarguments": [{"text": same + ".", "evidence_ids": []}],
        "next_steps": [],
    }
    found, _ = explain(reply, frame, items, draft)
    assert found is not None and [s.text for s in found.statements()] == [same]
