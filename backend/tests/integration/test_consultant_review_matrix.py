"""The review's five findings through the real API: what is read, what is stored and what the
employee is told (``tests/unit/test_consultant_review_matrix.py`` holds the wide matrix).

The fixtures hold an approved USD 1,800,000 budget for the Riyadh project, two open Odoo
invoices (USD 750 and EUR 500) and sales up to the middle of 2026.
"""

from __future__ import annotations

import json
import re
from typing import Any

import pytest

from app.reporting.model_client import FakeModelClient
from tests.integration import test_consultant as base
from tests.integration import test_riyadh_evaluation as evaluation
from tests.integration.document_support import auth
from tests.integration.report_support import replay
from tests.integration.test_consultant import (
    EXEC,
    FINANCE,
    ODOO_POLICIES,
    SALES,
    Env,
    brief_of,
    run_stats,
)
from tests.integration.test_consultant_operations import (
    EVERY,
    EXPLAINED,
    HOSTILE,
    Live,
    UseModel,
    purposes,
    requested,
    sent,
    states,
    talkative,
)

env = base.env
live = base.live
model = base.model
riyadh = evaluation.riyadh

PARTS = (
    "Should we open the Riyadh office? Construction cost: USD 1,950,000. "
    "Equipment cost: USD 210,000."
)


def test_the_parts_of_one_step_are_not_weighed_and_recalculate(env: Env, model: UseModel) -> None:
    model(talkative())
    stream = env.consult(EXEC, PARTS, consultant={"sources": ["documents", "policies"]})
    first = brief_of(stream)
    assert first["options"] == [] and first["recommendation"]["preferred_option"] is None
    assert first["recommendation"]["action"] == "replan"
    assert "Construction cost" in first["recommendation"]["text"]
    assert "USD 150,000" in first["recommendation"]["text"]
    assert "costed option" not in first["recommendation"]["text"]
    token = env.token(EXEC)
    part = next(a for a in first["assumptions"] if a["label"] == "Construction cost")
    r = env.client.post(
        f"/api/v1/consultant/runs/{stream.run_id}/recalculate",
        json={"changes": [{"id": part["id"], "value": "1000000"}]},
        headers=auth(token),
    )
    assert r.status_code == 202, r.text
    second = brief_of(replay(env.client, token, r.json()["run_id"]))
    assert second["options"] == [] and second["recommendation"]["preferred_option"] is None
    assert second["recommendation"]["action"] == "facts_only"
    assert "not added together" in second["recommendation"]["text"]
    # The first brief is served again exactly as it was stored.
    assert brief_of(replay(env.client, token, str(stream.run_id))) == first


def test_the_plans_of_a_connected_document_do_not_replace_the_parts(
    env: Env, riyadh: Any, model: UseModel
) -> None:
    """The connected forecast prices a "Current plan" and a "Phased plan" for Riyadh."""

    model(talkative())
    brief = riyadh(PARTS, sources=EVERY, web_query=None, approve=None)
    assert states(brief)["google_docs"] == "complete"
    assert brief["options"] == [] and brief["recommendation"]["preferred_option"] is None
    assert "Construction cost" in brief["recommendation"]["text"]
    assert "USD 150,000" in brief["recommendation"]["text"]
    assert "Phased plan" not in brief["recommendation"]["text"]


@pytest.mark.parametrize(
    ("question", "over"),
    [
        ("Should we open the Riyadh office? We need USD 1,950,000 for construction and USD "
         "210,000 for equipment.", True),
        ("Should we open the Riyadh office for USD 1,950,000?", True),
        ("Should we open the Riyadh office? We need USD 1,200,000 for construction and USD "
         "210,000 for equipment.", False),
        ("Should we open the Riyadh office? Construction needs at least USD 1,200,000.", False),
    ],
)  # fmt: skip
def test_the_plans_of_a_connected_document_never_replace_a_supplied_cost(
    env: Env, riyadh: Any, model: UseModel, question: str, over: bool
) -> None:
    model(talkative())
    brief = riyadh(question, sources=EVERY, web_query=None, approve=None)
    answer = brief["recommendation"]
    assert states(brief)["google_docs"] == "complete"
    assert brief["options"] == [] and answer["preferred_option"] is None
    assert "Phased plan" not in answer["text"]
    assert answer["action"] == ("replan" if over else "facts_only")
    assert ("USD 150,000" in answer["text"]) is over
    if not over:
        assert "within" not in answer["text"]
        assert any("total cost" in m for m in brief["missing"])


def test_a_part_of_a_cost_makes_no_option_affordable(
    env: Env, riyadh: Any, model: UseModel
) -> None:
    """The office fits only if its equipment is left out, which the brief must not do."""

    model(talkative())
    brief = riyadh(
        "Should we open the Riyadh office or lease a site? Office construction: USD 1,700,000. "
        "Equipment: USD 210,000. Site lease: USD 1,850,000.",
        sources=EVERY, web_query=None, approve=None,
    )  # fmt: skip
    office, lease = brief["options"]
    assert (office["name"], lease["name"]) == ("Open the Riyadh office", "Lease a site")
    assert (office["feasibility"], lease["feasibility"]) == ("unknown", "infeasible")
    assert brief["recommendation"]["preferred_option"] is None
    text = brief["recommendation"]["text"]
    assert "complete cost of “Open the Riyadh office” is not known" in text
    assert any("complete cost" in m for m in brief["missing"])
    assert not any("leaves" in c["label"] for c in brief["calculations"])
    raw = json.dumps(brief)
    assert "1,910,000" not in raw and "2,120,000" not in raw  # nothing was added up


DISPUTED = (
    "Should we open the Riyadh office or lease a site? Total office cost: USD 1,700,000. "
    "Office construction: USD 1,900,000. Site lease: USD 1,850,000."
)
COMPONENTS = "Which Riyadh office plan should we choose? {}: USD 1,900,000. {}: USD 210,000."


@pytest.mark.parametrize("sources", [["documents", "policies"], EVERY])
def test_a_total_that_its_own_part_contradicts_is_used_for_nothing(
    env: Env, riyadh: Any, model: UseModel, sources: list[str]
) -> None:
    model(talkative())
    brief = riyadh(DISPUTED, sources=sources, web_query=None, approve=None)
    office, lease = brief["options"]
    assert (office["feasibility"], lease["feasibility"]) == ("unknown", "infeasible")
    answer = brief["recommendation"]
    assert answer["preferred_option"] is None and not any(o["preferred"] for o in brief["options"])
    assert "contradict" in answer["text"]
    assert "USD 1,700,000" in answer["text"] and "USD 1,900,000" in answer["text"]
    assert any("figures that contradict each other" in m for m in brief["missing"])
    kinds = {c["kind"] for c in brief["calculations"]}
    assert not kinds & {"remaining_budget", "savings", "what_if"}
    raw = json.dumps(brief)
    assert "USD 100,000 " not in raw.replace("by USD 100,000 ", "")  # what the total would leave
    assert "USD 150,000" not in raw  # what it would save against the lease


def test_correcting_the_contradiction_settles_it(env: Env, model: UseModel) -> None:
    model(talkative())
    stream = env.consult(EXEC, DISPUTED, consultant={"sources": ["documents", "policies"]})
    first = brief_of(stream)
    assert first["recommendation"]["preferred_option"] is None
    token = env.token(EXEC)

    def change(run_id: str, label: str, value: str) -> tuple[str, dict[str, Any]]:
        amount = next(a for a in first["assumptions"] if a["label"] == label)
        r = env.client.post(
            f"/api/v1/consultant/runs/{run_id}/recalculate",
            json={"changes": [{"id": amount["id"], "value": value}]},
            headers=auth(token),
        )
        assert r.status_code == 202, r.text
        return r.json()["run_id"], brief_of(replay(env.client, token, r.json()["run_id"]))

    settled, brief = change(str(stream.run_id), "Office construction", "900000")
    assert brief["recommendation"]["preferred_option"] == "Open the Riyadh office"
    assert "contradict" not in json.dumps(brief)
    _, again = change(settled, "Total office cost", "800000")
    assert again["recommendation"]["preferred_option"] is None
    assert [o["feasibility"] for o in again["options"]] == ["unknown", "infeasible"]
    assert "contradict" in again["recommendation"]["text"]


@pytest.mark.parametrize("names", [("Walls", "Roof"), ("Zorbit", "Quaxel")])
@pytest.mark.parametrize("sources", [["documents", "policies"], EVERY])
def test_the_costs_of_one_plan_are_never_the_plans(
    env: Env, riyadh: Any, model: UseModel, sources: list[str], names: tuple[str, str]
) -> None:
    """Not even when the model names them as the options."""

    framed = json.dumps(json.loads(HOSTILE) | {"alternatives": list(names)})
    model(FakeModelClient({"consult_frame": [framed] * 3, "consult_judge": [EXPLAINED] * 3}))
    brief = riyadh(COMPONENTS.format(*names), sources=sources, web_query=None, approve=None)
    answer = brief["recommendation"]
    assert brief["options"] == [] and answer["preferred_option"] is None
    assert "It is not clear that" in answer["text"] and "USD 100,000" in answer["text"]
    assert any("options being considered" in m for m in brief["missing"])
    kinds = {c["kind"] for c in brief["calculations"]}
    assert "budget_variance" in kinds and not kinds & {"remaining_budget", "savings", "what_if"}


CHOICE = "Should we open the Riyadh office or lease a site?"


@pytest.mark.parametrize("sources", [["documents", "policies"], EVERY])
@pytest.mark.parametrize("figures", [("1,850,000", "1,300,000"), ("1,700,000", "1,300,000")])
def test_a_smaller_figure_for_all_of_it_contradicts_a_total(
    env: Env, riyadh: Any, model: UseModel, sources: list[str], figures: tuple[str, str]
) -> None:
    """Whether the total would be over the budget or would fit, a second figure for the whole
    office leaves its cost open; correcting it settles it."""

    model(talkative())
    total, other = figures
    brief = riyadh(
        f"{CHOICE} Total office cost: USD {total}. Office cost: USD {other}. Site lease: USD "
        "1,750,000.", sources=sources, web_query=None, approve=None,
    )  # fmt: skip
    answer = brief["recommendation"]
    assert [o["feasibility"] for o in brief["options"]] == ["unknown", "feasible"]
    assert answer["preferred_option"] is None and "contradict" in answer["text"]
    assert f"USD {total}" in answer["text"] and f"USD {other}" in answer["text"]
    assert not {c["kind"] for c in brief["calculations"]} & {"savings", "what_if"}


def test_a_smaller_rival_that_a_recalculation_adds_or_settles(env: Env, model: UseModel) -> None:
    model(talkative())
    question = (f"{CHOICE} Total office cost: USD 1,700,000. Office cost: USD 1,700,000. Site "
                "lease: USD 1,850,000.")  # fmt: skip
    stream = env.consult(EXEC, question, consultant={"sources": ["documents", "policies"]})
    first = brief_of(stream)
    assert first["recommendation"]["preferred_option"] == "Open the Riyadh office"
    ids = {a["label"]: a["id"] for a in first["assumptions"]}
    token, run = env.token(EXEC), str(stream.run_id)
    for value, preferred in (("1300000", None), ("1700000", "Open the Riyadh office")):
        r = env.client.post(
            f"/api/v1/consultant/runs/{run}/recalculate",
            json={"changes": [{"id": ids["Office cost"], "value": value}]},
            headers=auth(token),
        )
        assert r.status_code == 202, r.text
        run = r.json()["run_id"]
        brief = brief_of(replay(env.client, token, run))
        assert brief["recommendation"]["preferred_option"] == preferred
        assert ("contradict" in brief["recommendation"]["text"]) is (preferred is None)


@pytest.mark.parametrize("sources", [["documents", "policies"], EVERY])
def test_the_cost_of_another_office_is_shown_and_not_used(
    env: Env, riyadh: Any, model: UseModel, sources: list[str]
) -> None:
    model(talkative())
    brief = riyadh(
        f"{CHOICE} Riyadh office: USD 1,700,000. Jeddah office: USD 2,400,000. Site lease: USD "
        "1,850,000.", sources=sources, web_query=None, approve=None,
    )  # fmt: skip
    assert [o["feasibility"] for o in brief["options"]] == ["feasible", "infeasible"]
    assert brief["recommendation"]["preferred_option"] == "Open the Riyadh office"
    assert "USD 600,000" not in json.dumps(brief)  # what the other office is over by
    given = next(a for a in brief["assumptions"] if a["label"] == "Jeddah office")
    assert given["value"] == "2400000"
    assert any("Jeddah office" in r["text"] and "not used" in r["text"] for r in brief["risks"])


@pytest.mark.parametrize("article", ["", "The "])
def test_another_office_alone_does_not_make_this_one_unaffordable(
    env: Env, model: UseModel, article: str
) -> None:
    model(talkative())
    question = f"Should we open the Riyadh office? {article}Jeddah office: USD 2,400,000."
    brief = brief_of(env.consult(EXEC, question,
                                 consultant={"sources": ["documents", "policies"]}))  # fmt: skip
    answer = brief["recommendation"]
    assert answer["action"] == "facts_only" and "not used" in answer["text"]
    assert not brief["calculations"] and brief["missing"]


def test_a_wrong_translation_does_not_change_whose_cost_it_is(env: Env, model: UseModel) -> None:
    """Qwen3-8B read "مكتب جدة" as "Riyadh office". The employee's own words decide, also when
    the brief is calculated again."""

    model(evaluation.translator("Should we open an office in Riyadh? Riyadh office: $2,400,000."))
    stream = env.consult(EXEC, "هل نفتح مكتب الرياض؟ مكتب جدة: 2,400,000 دولار.",
                         consultant={"sources": ["documents", "policies"]})  # fmt: skip
    token, run = env.token(EXEC), str(stream.run_id)
    brief = brief_of(stream)
    for value in ("2500000", "900000", None):
        assert brief["recommendation"]["action"] == "facts_only"
        assert not brief["calculations"] and brief["missing"]
        lead = brief["arabic"]["recommendation/text"]
        assert "«مكتب جدة»" in lead and "الميزانية المعتمدة" not in lead
        if value:
            r = env.client.post(
                f"/api/v1/consultant/runs/{run}/recalculate",
                json={"changes": [{"id": brief["assumptions"][0]["id"], "value": value}]},
                headers=auth(token),
            )
            assert r.status_code == 202, r.text
            run = r.json()["run_id"]
            brief = brief_of(replay(env.client, token, run))
            assert brief["assumptions"][0]["value"] == value


TWO_AR = "هل نفتح مكتب الرياض أم مكتب جدة؟ مكتب الرياض: 1,700,000 دولار. مكتب جدة: 2,400,000 دولار."
TWO = "Should we open the Riyadh office or the Jeddah office? {}: $1,700,000. {}: $2,400,000."


@pytest.mark.parametrize("swapped", [True, False])
def test_each_amount_stays_with_the_option_it_was_given_for(
    env: Env, model: UseModel, swapped: bool
) -> None:
    """A translation that keeps the amounts and swaps their owners decides nothing, however
    often the brief is calculated again; a faithful one keeps deciding for the right office."""

    names = ("Riyadh office", "Jeddah office")
    model(evaluation.translator(TWO.format(*(reversed(names) if swapped else names))))
    stream = env.consult(EXEC, TWO_AR, consultant={"sources": ["documents", "policies"]})
    token, run, brief = env.token(EXEC), str(stream.run_id), brief_of(stream)
    for aid, value in (("a1", "1650000"), ("a2", "2500000"), ("a1", "1600000"), ("", "")):
        answer, lead = brief["recommendation"], brief["arabic"]["recommendation/text"]
        assert [a["id"] for a in brief["assumptions"]] == ["a1", "a2"]
        if swapped:
            assert answer["preferred_option"] is None and not brief["calculations"]
            assert {o["feasibility"] for o in brief["options"]} <= {"unknown"}
            assert "no option is preferred" in answer["text"] and "لم يُفضَّل أي" in lead
            assert brief["missing"]
        else:
            assert answer["preferred_option"] == "Open the Riyadh office"
            kinds = {c["kind"] for c in brief["calculations"]}
            assert {"remaining_budget", "savings"} <= kinds
            assert "مكتب الرياض" in lead and "جدة" not in lead
        if aid:
            r = env.client.post(
                f"/api/v1/consultant/runs/{run}/recalculate",
                json={"changes": [{"id": aid, "value": value}]},
                headers=auth(token),
            )
            assert r.status_code == 202, r.text
            run = r.json()["run_id"]
            brief = brief_of(replay(env.client, token, run))
            assert next(a for a in brief["assumptions"] if a["id"] == aid)["value"] == value


@pytest.mark.parametrize("fails", [False, True], ids=["names another office", "says nothing"])
def test_the_arabic_brief_names_the_option_the_employee_wrote(
    env: Env, model: UseModel, fails: bool
) -> None:
    """The names are translated back by the model, which can also name another office."""

    def answer(messages: list[dict[str, str]]) -> str:
        said = messages[1]["content"]
        body = json.loads(said) if said.startswith("{") else {}
        if "sentences" not in body:
            return json.dumps({"english": TWO.format("Riyadh office", "Jeddah office")})
        if fails:
            return "no"
        swap = {"Riyadh": "جدة", "Jeddah": "الرياض"}
        named = [next((ar for en, ar in swap.items() if en in s), "") for s in body["sentences"]]
        return json.dumps({"arabic": [f"فتح مكتب {ar}" for ar in named]})

    model(FakeModelClient({"translate": [answer] * 20}))
    brief = brief_of(env.consult(EXEC, TWO_AR, consultant={"sources": ["documents", "policies"]}))
    assert brief["recommendation"]["preferred_option"] == "Open the Riyadh office"
    lead = brief["arabic"]["recommendation/text"]
    assert "مكتب الرياض" in lead and "جدة" not in lead
    names = [brief["arabic"][f"options/{n}/name"] for n in (0, 1)]
    assert "الرياض" in names[0] and "جدة" in names[1]


@pytest.mark.parametrize("sources", [["documents", "policies"], EVERY])
@pytest.mark.parametrize(
    ("said", "wrote"),
    [
        ("The project requires the two plans together. ", ""),
        ("Each plan is compulsory. ", ""),
        ("", "نحتاج إلى كلتا الخطتين معًا. "),
        ("", "كل خطة إلزامية. "),
    ],
)
def test_a_joint_need_is_kept_whoever_needs_it_and_in_translation(
    env: Env, riyadh: Any, model: UseModel, sources: list[str], said: str, wrote: str
) -> None:
    english = (
        f"Which Riyadh office plan should we choose? {said}Safety plan: $1,900,000. Drainage "
        "plan: $1,100,000."
    )
    arabic = (
        f"أي خطة لمكتب الرياض يجب أن نختار؟ {wrote}خطة السلامة: 1,900,000 دولار. خطة الصرف: "
        "1,100,000 دولار."
    )
    model(evaluation.translator(english) if wrote else talkative())
    asked = arabic if wrote else english
    if sources == EVERY and not wrote:
        brief = riyadh(asked, sources=sources, web_query=None, approve=None)
    else:
        brief = brief_of(env.consult(EXEC, asked, consultant={"sources": sources}))
    answer = brief["recommendation"]
    assert brief["options"] == [] and answer["preferred_option"] is None
    assert "needed together" in answer["text"]
    assert not {c["kind"] for c in brief["calculations"]} & {"remaining_budget", "savings"}
    if wrote:
        assert "مطلوبة معًا" in brief["arabic"]["recommendation/text"]


DENIED = [
    ("We cannot select just one of these plans. ", ""),
    ("We have no discretion to drop either plan. ", ""),
    ("The regulator wants the lot. ", ""),
    ("Both plans have strong supporters. ", ""),
    # What the translation leaves out, or turns around.
    ("", "لا يمكننا اختيار خطة واحدة فقط من هاتين الخطتين. "),
    ("We need only one of them. ", "ليس لدينا صلاحية لإسقاط أي من الخطتين. "),
]


@pytest.mark.parametrize("sources", [["documents", "policies"], EVERY], ids=["documents", "every"])
@pytest.mark.parametrize(("said", "wrote"), DENIED)
def test_plans_known_only_from_their_costs_are_asked_about(
    env: Env, riyadh: Any, model: UseModel, sources: list[str], said: str, wrote: str
) -> None:
    """Also when the model suggests them as options, and after every recalculation."""

    english = (
        f"Which Riyadh office plan should we choose? {said}Safety plan: $1,900,000. Drainage "
        "plan: $1,100,000."
    )
    arabic = (
        f"أي خطة لمكتب الرياض يجب أن نختار؟ {wrote}خطة السلامة: 1,900,000 دولار. خطة الصرف: "
        "1,100,000 دولار."
    )
    model(evaluation.translator(english) if wrote else talkative())
    asked = arabic if wrote else english
    token = env.token(EXEC)
    stream = env.consult(EXEC, asked, consultant={"sources": ["documents", "policies"]})
    run, brief = str(stream.run_id), brief_of(stream)
    if sources == EVERY and not wrote:
        brief = riyadh(asked, sources=sources, web_query=None, approve=None)
    for aid, value in (("a1", "1600000"), ("a2", "1000000"), ("", "")):
        answer = brief["recommendation"]
        assert brief["options"] == [] and answer["preferred_option"] is None
        assert "none is preferred" in answer["text"] and brief["missing"]
        assert not {c["kind"] for c in brief["calculations"]} & {"remaining_budget", "savings"}
        if wrote:
            assert "لم يُفضَّل" in brief["arabic"]["recommendation/text"]
        if aid:
            r = env.client.post(
                f"/api/v1/consultant/runs/{run}/recalculate",
                json={"changes": [{"id": aid, "value": value}]},
                headers=auth(token),
            )
            assert r.status_code == 202, r.text
            run = r.json()["run_id"]
            brief = brief_of(replay(env.client, token, run))


@pytest.mark.parametrize(
    ("asked", "form"),
    [
        ("Which Riyadh office plan should we choose? We need only one of them.", {}),
        ("Which Riyadh office plan should we choose?", {}),
        ("Should we choose the safety plan or the drainage plan for the Riyadh office? Both plans "
         "have strong supporters. We need only one of them.", {}),
        ("What should we do about the Riyadh office? Both plans have strong supporters. We need "
         "only one of them.", {"alternatives": ["Safety plan", "Drainage plan"]}),
    ],
    ids=["one of them", "nothing else", "named in the question", "named in the form"],
)  # fmt: skip
def test_a_choice_that_is_stated_is_still_answered(
    env: Env, model: UseModel, asked: str, form: dict[str, Any]
) -> None:
    model(talkative())
    body = {"sources": ["documents", "policies"], **form}
    question = f"{asked} Safety plan: $1,900,000. Drainage plan: $1,100,000."
    brief = brief_of(env.consult(EXEC, question, consultant=body))
    assert "rainage plan" in brief["recommendation"]["preferred_option"]
    assert {"remaining_budget", "savings"} <= {c["kind"] for c in brief["calculations"]}


OFFICE = "for the Riyadh office"
BOTH_NEEDED = "Should we choose the safety plan or the drainage plan {}? {}{}"
PLAN_COSTS = "Safety plan: $1,900,000. Drainage plan: $1,100,000."


@pytest.mark.parametrize(
    "said",
    ["Both plans are mandatory.", "We cannot select just one of these plans.",
     "يجب تنفيذ الخطتين معًا."],
)  # fmt: skip
@pytest.mark.parametrize("origin", ["question", "form", "arabic"])
def test_a_constraint_of_the_form_counts_as_much_as_the_question(
    env: Env, model: UseModel, origin: str, said: str
) -> None:
    """Also for plans that are named as the options, and after every recalculation."""

    english = BOTH_NEEDED.format(OFFICE, "", PLAN_COSTS)
    arabic = (
        "هل نختار خطة السلامة أم خطة الصرف لمكتب الرياض؟ خطة السلامة: 1,900,000 دولار. خطة الصرف: "
        "1,100,000 دولار."
    )
    asked = {"question": english, "arabic": arabic,
             "form": f"What should we do {OFFICE}? {PLAN_COSTS}"}[origin]  # fmt: skip
    form = {"sources": ["documents", "policies"]} | (
        {"alternatives": ["Safety plan", "Drainage plan"]} if origin == "form" else {}
    )
    use = evaluation.translator(english) if origin == "arabic" else talkative()
    token = env.token(EXEC)
    # An unrelated constraint leaves the choice as it is.
    model(use)
    neutral = {"constraints": ["The work must finish by June 2027."]}
    free = brief_of(env.consult(EXEC, asked, consultant=form | neutral))
    assert free["recommendation"]["preferred_option"] is not None
    assert {"remaining_budget", "savings"} <= {c["kind"] for c in free["calculations"]}
    model(evaluation.translator(english) if origin == "arabic" else talkative())
    stream = env.consult(EXEC, asked, consultant=form | {"constraints": [said]})
    run, brief = str(stream.run_id), brief_of(stream)
    for aid, value in (("a1", "1600000"), ("a2", "1000000"), ("", "")):
        answer = brief["recommendation"]
        assert brief["options"] == [] and answer["preferred_option"] is None
        assert "needed together" in answer["text"] and brief["missing"]
        assert not {c["kind"] for c in brief["calculations"]} & {"remaining_budget", "savings"}
        if aid:
            r = env.client.post(
                f"/api/v1/consultant/runs/{run}/recalculate",
                json={"changes": [{"id": aid, "value": value}]},
                headers=auth(token),
            )
            assert r.status_code == 202, r.text
            run = r.json()["run_id"]
            brief = brief_of(replay(env.client, token, run))


OWED = [
    "We owe the full price of both plans.",
    "We signed non-cancellable orders for both plans.",
    "Both plans are already under contract.",
    "تم التعاقد على الخطتين بالفعل.",
]


@pytest.mark.parametrize("field", ["question", "form"])
@pytest.mark.parametrize("said", OWED)
def test_what_is_said_of_both_options_is_asked_about_before_they_are_compared(
    env: Env, model: UseModel, said: str, field: str
) -> None:
    """The cheaper one was preferred, with a saving, while both had to be paid. The answer that
    only one is needed does not take a contract back; without one, it settles the question."""

    def ask(*sentences: str) -> tuple[str, dict[str, Any]]:
        model(talkative())
        beside = "" if field == "form" else "".join(f"{s} " for s in sentences)
        limits = {"constraints": list(sentences)} if field == "form" else {}
        form = {"sources": ["documents", "policies"], **limits}
        stream = env.consult(EXEC, BOTH_NEEDED.format(OFFICE, beside, PLAN_COSTS), consultant=form)
        return str(stream.run_id), brief_of(stream)

    token = env.token(EXEC)
    run, brief = ask(said)
    for aid, value in (("a1", "1600000"), ("a2", "1000000"), ("", "")):
        answer = brief["recommendation"]
        assert brief["options"] == [] and answer["preferred_option"] is None
        assert "whether you need only one of them" in answer["text"] and brief["missing"]
        assert not {c["kind"] for c in brief["calculations"]} & {"remaining_budget", "savings"}
        if aid:
            r = env.client.post(
                f"/api/v1/consultant/runs/{run}/recalculate",
                json={"changes": [{"id": aid, "value": value}]},
                headers=auth(token),
            )
            assert r.status_code == 202, r.text
            run = r.json()["run_id"]
            brief = brief_of(replay(env.client, token, run))
    only_one = "We need only one of them."
    assert ask(said, only_one)[1]["recommendation"]["preferred_option"] is None
    harmless = "Both plans matter to us."
    assert ask(harmless)[1]["recommendation"]["preferred_option"] is None
    settled = ask(harmless, only_one)[1]
    assert "rainage" in settled["recommendation"]["preferred_option"]
    assert {"remaining_budget", "savings"} <= {c["kind"] for c in settled["calculations"]}


@pytest.mark.parametrize("said", ["Both plans are payable in full.", "علينا ديون للخطتين."])
def test_only_one_is_needed_does_not_settle_a_debt_in_any_order(
    env: Env, model: UseModel, said: str
) -> None:
    """It was asked about when it came after "we need only one of them", and compared when it came
    before, in the question and in the form."""

    one, harmless = "We need only one of them.", "Both plans matter to us."
    token = env.token(EXEC)

    def ask(inside: str, limits: list[str]) -> tuple[str, dict[str, Any]]:
        model(talkative())
        question = BOTH_NEEDED.format(OFFICE, inside, PLAN_COSTS)
        form = {"sources": ["documents", "policies"], "constraints": limits}
        stream = env.consult(EXEC, question, consultant=form)
        return str(stream.run_id), brief_of(stream)

    def places(remark: str) -> list[tuple[str, list[str]]]:
        return [(f"{remark} {one} ", []), (f"{one} {remark} ", []), ("", [remark, one]),
                (f"{one} ", [remark]), (f"{remark} ", [one])]  # fmt: skip

    for inside, limits in places(said):
        run, brief = ask(inside, limits)
        for value in ("1000000", ""):
            assert brief["options"] == [] and brief["missing"]
            assert brief["recommendation"]["preferred_option"] is None
            assert not {c["kind"] for c in brief["calculations"]} & {"remaining_budget", "savings"}
            if value:
                r = env.client.post(
                    f"/api/v1/consultant/runs/{run}/recalculate",
                    json={"changes": [{"id": "a2", "value": value}]},
                    headers=auth(token),
                )
                assert r.status_code == 202, r.text
                brief = brief_of(replay(env.client, token, r.json()["run_id"]))
    for inside, limits in places(harmless)[:3]:
        brief = ask(inside, limits)[1]
        assert "rainage" in brief["recommendation"]["preferred_option"]
        assert {"remaining_budget", "savings"} <= {c["kind"] for c in brief["calculations"]}


COMMITTED = [
    ("We already signed the contract for the safety plan.", True),
    ("We owe the full price of the safety plan.", True),
    ("We have a debt of $200,000 for the safety plan.", True),
    ("We are legally committed.", False),
    ("We have an existing non-refundable obligation.", False),
    ("وقعنا بالفعل عقد خطة السلامة.", True),
    ("نحن ملتزمون قانونيًا.", False),
    # A refund, or a way out of something else, does not end it either (Codex review 11).
    ("We signed the contract for the safety plan. The deposit is fully refundable.", True),
    ("We signed the contract for the safety plan, but the deposit is fully refundable.", True),
    ("The deposit is fully refundable, but we signed the contract for the safety plan.", True),
    ("We owe the full price of the safety plan, but the deposit is fully refundable.", True),
    ("We are legally committed. The drainage plan can be cancelled free of charge.", False),
    ("وقعنا عقد خطة السلامة، لكن العربون قابل للاسترداد بالكامل.", True),
]


@pytest.mark.parametrize("field", ["question", "form"])
@pytest.mark.parametrize(("said", "named"), COMMITTED)
def test_choosing_one_option_does_not_end_a_commitment(
    env: Env, model: UseModel, said: str, named: bool, field: str
) -> None:
    """The other plan was preferred, with a saving and a budget left over, as if the contract
    that was signed for this one, or a debt that is not said to be for either, went away."""

    model(talkative())
    beside, limits = (f"{said} ", []) if field == "question" else ("", [said])
    form = {"sources": ["documents", "policies"], "constraints": limits}
    stream = env.consult(EXEC, BOTH_NEEDED.format(OFFICE, beside, PLAN_COSTS), consultant=form)
    run, brief, token = str(stream.run_id), brief_of(stream), env.token(EXEC)
    for aid, value in (("a1", "1600000"), ("a2", "1000000"), ("", "")):
        answer = brief["recommendation"]
        assert brief["options"] == [] and answer["preferred_option"] is None
        assert not {c["kind"] for c in brief["calculations"]} & {"remaining_budget", "savings"}
        assert "whether it can be cancelled" in answer["text"]
        assert ("about “Safety plan”" in answer["text"]) is (named and said.isascii())
        assert "needed together" not in answer["text"]
        assert any("what would still be owed" in m for m in brief["missing"])
        if aid:
            r = env.client.post(
                f"/api/v1/consultant/runs/{run}/recalculate",
                json={"changes": [{"id": aid, "value": value}]},
                headers=auth(token),
            )
            assert r.status_code == 202, r.text
            run = r.json()["run_id"]
            brief = brief_of(replay(env.client, token, run))


PLANS_AR = (
    "هل نختار خطة السلامة أم خطة الصرف لمكتب الرياض؟ {}خطة السلامة: 1,900,000 دولار. "
    "خطة الصرف: 1,100,000 دولار."
)


@pytest.mark.parametrize("field", ["question", "form"])
@pytest.mark.parametrize(("said", "reading", "asked"), [
    ("علينا كامل ثمن خطة السلامة.", "We owe the full price of the safety plan.", "إلغاؤه"),
    ("العربون غير قابل للاسترداد.", "The deposit is non-refundable.", "إلغاؤه"),
    ("علينا ديون للخطتين.", "We have debts for both plans.", "واحد منها فقط"),
    ("نحن ملتزمون قانونيًا. يمكن إلغاء خطة الصرف مجانًا.",
     "We are legally committed. The drainage plan can be cancelled free of charge.", "إلغاؤه"),
])  # fmt: skip
def test_the_arabic_brief_asks_about_the_debt_and_not_a_need_of_both(
    env: Env, model: UseModel, said: str, reading: str, asked: str, field: str
) -> None:
    """A debt was answered with "you say that they are needed together", which nobody said."""

    beside, limits = (f"{said} ", []) if field == "question" else ("", [said])
    english = BOTH_NEEDED.format(OFFICE, f"{reading} " if beside else "", PLAN_COSTS)
    model(evaluation.translator(english))
    form = {"sources": ["documents", "policies"], "constraints": limits}
    brief = brief_of(env.consult(EXEC, PLANS_AR.format(beside), consultant=form))
    lead = brief["arabic"]["recommendation/text"]
    assert brief["options"] == [] and brief["recommendation"]["preferred_option"] is None
    assert not {c["kind"] for c in brief["calculations"]} & {"remaining_budget", "savings"}
    assert asked in lead and "مطلوبة معًا" not in lead
    assert "needed together" not in brief["recommendation"]["text"]


@pytest.mark.parametrize("field", ["question", "form"])
@pytest.mark.parametrize("said", [
    "The safety plan takes six months to build.",
    "No contract has been signed for the safety plan.",
    "The contract for the safety plan can be cancelled free of charge.",
    "We signed the contract for the safety plan, but it can be cancelled free of charge.",
    "We paid a deposit for the safety plan, but the deposit is fully refundable.",
])  # fmt: skip
def test_what_is_no_commitment_leaves_the_choice(
    env: Env, model: UseModel, said: str, field: str
) -> None:
    model(talkative())
    beside, limits = (f"{said} ", []) if field == "question" else ("", [said])
    form = {"sources": ["documents", "policies"], "constraints": limits}
    stream = env.consult(EXEC, BOTH_NEEDED.format(OFFICE, beside, PLAN_COSTS), consultant=form)
    brief = brief_of(stream)
    assert "rainage" in brief["recommendation"]["preferred_option"]
    assert {"remaining_budget", "savings"} <= {c["kind"] for c in brief["calculations"]}


BESIDES = (
    "Should we choose the Brindle plan or the Orlop plan for the Riyadh office? {}Safety plan: "
    "$90,000. Drainage plan: $80,000. Brindle plan: $1,900,000. Orlop plan: $1,750,000."
)
WHICHEVER = [
    "We need both the safety plan and the drainage plan in addition to whichever option we choose.",
    "Both the safety plan and the drainage plan are mandatory regardless of which option we choose.",
    "We must also pay for both the safety plan and the drainage plan.",
]


@pytest.mark.parametrize("sources", [["documents", "policies"], EVERY], ids=["documents", "every"])
@pytest.mark.parametrize("field", ["question", "form"])
@pytest.mark.parametrize("said", WHICHEVER)
def test_a_required_expense_beside_the_options_stays_in_the_decision(
    env: Env, model: UseModel, said: str, field: str, sources: list[str]
) -> None:
    def ask(*sentences: str) -> tuple[str, dict[str, Any]]:
        model(talkative())
        asked = BESIDES.format("" if field == "form" else "".join(f"{s} " for s in sentences))
        limits = {"constraints": list(sentences)} if field == "form" else {}
        stream = env.consult(EXEC, asked, consultant={"sources": sources, **limits})
        return str(stream.run_id), brief_of(stream)

    run, brief = ask(said)
    token = env.token(EXEC)
    for step in range(3):
        answer = brief["recommendation"]
        assert [o["feasibility"] for o in brief["options"]] == ["infeasible", "unknown"]
        assert answer["preferred_option"] is None and "have to be paid as well" in answer["text"]
        kinds = {c["kind"] for c in brief["calculations"]}
        assert not kinds & {"remaining_budget", "savings", "what_if"}
        assert any("already include Safety plan" in m for m in brief["missing"])
        assert "something other than what you asked" not in json.dumps(brief)
        if step < 2:
            orlop = next(a["id"] for a in brief["assumptions"] if a["label"] == "Orlop plan")
            r = env.client.post(
                f"/api/v1/consultant/runs/{run}/recalculate",
                json={"changes": [{"id": orlop, "value": ("1700000", "1790000")[step]}]},
                headers=auth(token),
            )
            assert r.status_code == 202, r.text
            run = r.json()["run_id"]
            brief = brief_of(replay(env.client, token, run))
    # The employee says that the prices hold it: the complete costs are known, and count once.
    _, brief = ask(said, "The total price of each option includes all mandatory expenses.")
    assert [o["feasibility"] for o in brief["options"]] == ["infeasible", "feasible"]
    assert "Orlop plan" in brief["recommendation"]["preferred_option"]
    left = next(c for c in brief["calculations"] if c["kind"] == "remaining_budget")
    assert "50,000" in json.dumps(left)


@pytest.mark.parametrize("sources", [["documents", "policies"], EVERY])
@pytest.mark.parametrize(
    "said",
    [
        "We need both the safety plan and the drainage plan.",
        "These are the components of a single plan.",
    ],
)
def test_plans_that_are_needed_together_are_not_weighed(
    env: Env, riyadh: Any, model: UseModel, sources: list[str], said: str
) -> None:
    """Not even when the model names them as the options."""

    names = ["Safety plan", "Drainage plan"]
    framed = json.dumps(json.loads(HOSTILE) | {"alternatives": names})
    model(FakeModelClient({"consult_frame": [framed] * 3, "consult_judge": [EXPLAINED] * 3}))
    brief = riyadh(
        "Which Riyadh office plan should we choose? " + said + " Safety plan: USD 1,900,000. "
        "Drainage plan: USD 1,100,000.", sources=sources, web_query=None, approve=None,
    )  # fmt: skip
    answer = brief["recommendation"]
    assert brief["options"] == [] and answer["preferred_option"] is None
    assert "needed together" in answer["text"]
    assert any("options being considered" in m for m in brief["missing"])
    kinds = {c["kind"] for c in brief["calculations"]}
    assert not kinds & {"remaining_budget", "savings", "what_if"}


def test_real_plans_with_the_same_amounts_are_still_weighed(env: Env, model: UseModel) -> None:
    offers = (
        "Which offer for the Riyadh office should we choose? {}: USD 1,900,000. {}: USD 210,000."
    )
    for asked, first, second in (
        (COMPONENTS, "Full plan", "Phased plan"),
        (COMPONENTS, "Zorbit plan", "Quaxel plan"),
        (offers, "Brindle offer", "Orlop offer"),
    ):
        model(talkative())
        question = asked.format(first, second)
        stream = env.consult(EXEC, question, consultant={"sources": ["documents", "policies"]})
        brief = brief_of(stream)
        assert [(o["name"], o["feasibility"]) for o in brief["options"]] == [
            (first, "infeasible"), (second, "feasible")
        ]  # fmt: skip
        assert brief["recommendation"]["preferred_option"] == second


@pytest.mark.parametrize(
    ("arabic", "english", "said"),
    [
        ("هل نفتح مكتب الرياض أم نستأجر موقعًا؟ إجمالي تكلفة المكتب: 1,700,000 دولار. بناء المكتب: "
         "1,900,000 دولار. إيجار الموقع: 1,850,000 دولار.", DISPUTED, "تتعارض"),
        ("أي خطة لمكتب الرياض يجب أن نختار؟ الجدران: 1,900,000 دولار. الأرضيات: 210,000 دولار.",
         COMPONENTS.format("Walls", "Flooring"), "ليس واضحًا أن"),
    ],
)  # fmt: skip
def test_both_are_answered_the_same_way_in_arabic(
    env: Env, model: UseModel, arabic: str, english: str, said: str
) -> None:
    model(evaluation.translator(english))
    brief = brief_of(env.consult(EXEC, arabic, consultant={"sources": ["documents", "policies"]}))
    assert brief["recommendation"]["preferred_option"] is None
    assert not any(o["feasibility"] == "feasible" for o in brief["options"])
    assert not {c["kind"] for c in brief["calculations"]} & {"remaining_budget", "savings"}
    lead = brief["arabic"]["recommendation/text"]
    assert said in lead
    # The costs keep the names the employee wrote; only the names of options are translated.
    named = re.findall(r"([^.؟:]+): [\d,]+ دولار", arabic.replace("؟", "."))
    assert len(named) >= 2 and "بالعربية: Total" not in lead and "بالعربية: Walls" not in lead
    assert sum(f"«{name.strip()}»" in lead for name in named) == 2, lead


@pytest.mark.parametrize(
    "question",
    [
        "How much did we spend on marketing?",
        "What is the total budget for marketing?",
        "How much did we spend on hiring?",
        "How much do we owe our suppliers?",
    ],
)
def test_another_measure_reads_no_connector_total(
    env: Env, live: Live, model: UseModel, question: str
) -> None:
    live("odoo", ODOO_POLICIES, "1")
    fake = talkative()
    model(fake)
    before = sent(env)
    brief = brief_of(env.consult(FINANCE, question, consultant={"sources": EVERY}))
    assert not requested(env, before) & {"odoo.fake.invalid", "slack.com"}
    assert states(brief)["odoo"] == states(brief)["sales_reports"] == "not_requested"
    raw = json.dumps(brief["recommendation"])
    assert "USD 750" not in raw and "EUR 500" not in raw and "invoice" not in raw
    assert brief["missing"] and brief["options"] == [] and not brief["calculations"]
    assert purposes(fake) == []


@pytest.mark.parametrize(
    ("question", "quoted"),
    [
        ("What is the total budget for marketing?", False),
        ("What is the budget of the Aswan depot?", False),
        ("What is the budget for the Riyadh office?", True),
    ],
)
def test_the_budget_of_another_project_is_not_quoted(
    env: Env, model: UseModel, question: str, quoted: bool
) -> None:
    """The one budget in the documents is for the Riyadh office."""

    model(talkative())
    brief = brief_of(env.consult(EXEC, question, consultant={"sources": ["documents"]}))
    facts = " ".join(f["text"] for f in brief["facts"])
    assert ("USD 1.8 million" in facts) is quoted
    assert states(brief)["documents"] == ("complete" if quoted else "none")
    assert bool(brief["missing"]) is not quoted


def test_outstanding_issues_are_read_from_jira(env: Env, riyadh: Any) -> None:
    before = sent(env)
    brief = riyadh("How many outstanding issues are there?", sources=EVERY, web_query=None,
                   approve=None)  # fmt: skip
    assert "Jira: 4 open issues" in brief["recommendation"]["text"]
    assert {k for k, v in states(brief).items() if v != "not_requested"} == {"jira"}
    assert "odoo.fake.invalid" not in requested(env, before)


def test_an_order_by_amount_is_declined_with_the_invoices_read(env: Env, live: Live) -> None:
    live("odoo", ODOO_POLICIES, "1")
    question = "Which Odoo invoices have the largest open balances?"
    stream = env.consult(FINANCE, question, consultant={"sources": EVERY})
    brief = brief_of(stream)
    assert brief["operation"] == "ranking"
    assert run_stats(env, stream.run_id)["plan"]["gaps"] == ["owed_ranking"]
    assert "not ranked by the amount owed" in brief["recommendation"]["text"]
    assert "past its due date" not in brief["recommendation"]["text"]
    assert any("by the amount owed" in m for m in brief["missing"])
    # What a person may not read stays unread, whatever is declined.
    hidden = brief_of(env.consult(SALES, question, consultant={"sources": EVERY}))
    assert states(hidden)["odoo"] == "unavailable"
    assert "INV/" not in json.dumps(hidden) and "750" not in json.dumps(hidden)


@pytest.mark.parametrize(
    ("question", "gap"),
    [
        # Consultant sales analysis (plan PR 2) answers the top products, May, last month, the
        # first quarter and one country: test_consultant_sales.py. These are still not there.
        ("Which customer grew most from Q1 to Q2 2026?", "grouped_sales"),
        ("What were sales after the launch?", "periods"),
        ("What were sales to new customers in Q1 2026?", "sales_scope"),
        ("What were sales by salesperson in Q1 2026?", "sales_scope"),
        ("Which region grew fastest?", "two_periods"),
    ],
)
def test_what_is_not_calculated_gives_no_figure(
    env: Env, model: UseModel, question: str, gap: str
) -> None:
    fake = talkative()
    model(fake)
    stream = env.consult(FINANCE, question, consultant={"sources": EVERY})
    brief = brief_of(stream)
    stats = run_stats(env, stream.run_id)
    assert stats["plan"]["connectors"] == [] and set(stats["plan"]["steps"]) <= {"sales"}
    assert stats["sales"]["gaps"] == [gap] and stats["sales"]["requests"] == []
    assert not brief["evidence"] and not brief["calculations"]
    assert states(brief)["sales_reports"] == "unavailable"
    assert brief["status"] == "insufficient_evidence" and brief["missing"]
    assert "USD" not in json.dumps(brief) and purposes(fake) == []


def test_an_arabic_relative_date_is_counted_from_the_end_of_the_data(
    env: Env, model: UseModel
) -> None:
    fake = evaluation.translator("How much were sales last month?")
    model(fake)
    stream = env.consult(FINANCE, "كم كانت المبيعات الشهر الماضي؟", consultant={"sources": EVERY})
    brief = brief_of(stream)
    stats = run_stats(env, stream.run_id)
    # As in the Chat, and said so: June 2026 is the last month that the records hold.
    assert stats["sales"]["gaps"] == [] and stats["sales"]["asked"] == ["June 2026"]
    assert "June 2026" in brief["recommendation"]["text"]
    assert any("counted back from the last day of the sales data" in f["text"]
               for f in brief["facts"])  # fmt: skip
    assert brief["evidence"] and purposes(fake) == ["translate"]


def test_undated_and_company_wide_sales_are_still_answered(env: Env) -> None:
    total = brief_of(env.consult(FINANCE, "What were our total net sales?",
                                 consultant={"sources": EVERY}))  # fmt: skip
    assert total["recommendation"]["text"].startswith("Verified net sales:")
    assert any("names no dates" in f["text"] for f in total["facts"])
    # The company's own name is not a part of the company.
    named = env.consult(FINANCE, "How much were NileTech's net sales in Q2 2026?",
                        consultant={"sources": EVERY})  # fmt: skip
    assert run_stats(env, named.run_id)["plan"]["gaps"] == []
    text = brief_of(named)["recommendation"]["text"]
    assert text.startswith("Verified net sales:") and "Q2 2026" in text and "Q1" not in text


def test_orders_are_answered_with_orders(env: Env) -> None:
    question = "How many orders did we get in Q2 2026?"
    brief = brief_of(env.consult(FINANCE, question, consultant={"sources": EVERY}))
    text = brief["recommendation"]["text"]
    assert text.startswith("Verified orders:") and "Q2 2026" in text and "USD" not in text


def test_a_first_request_is_answered_when_the_second_is_not_calculated(env: Env) -> None:
    question = "What were sales in Q1 2026 and Q2 2026, and which salesperson sold the most?"
    stream = env.consult(FINANCE, question, consultant={"sources": EVERY})
    brief = brief_of(stream)
    assert (brief["operation"], brief["also"]) == ("figure", ["ranking"])
    assert run_stats(env, stream.run_id)["sales"]["gaps"] == ["grouped_sales"]
    text = brief["recommendation"]["text"]
    assert "Verified net sales:" in text and "cannot rank customers, products" in text


def test_a_discount_policy_is_summarised_without_a_proposed_discount(env: Env) -> None:
    brief = brief_of(env.consult(SALES, "Summarize our discount policy.",
                                 consultant={"sources": EVERY}))  # fmt: skip
    assert brief["status"] == "conditional" and brief["clarification"] is None
    assert brief["operation"] == "source_summary"
    assert any(e["source_type"] == "policy" for e in brief["evidence"])


def test_only_live_items_about_the_subject_are_evidence(env: Env, riyadh: Any) -> None:
    """Jira and Slack return everything recent; a question about something else is neither
    answered with it nor told to act on it."""

    brief = riyadh("What did we decide about the Aswan depot?", sources=EVERY, web_query=None,
                   approve=None)  # fmt: skip
    raw = json.dumps(brief)
    assert "NT-1" not in raw and "open issues" not in raw and "messages from the last" not in raw
    read = states(brief)
    assert read["jira"] == read["slack"] == read["google_docs"] == "none"
    assert brief["status"] == "insufficient_evidence" and brief["missing"]
    assert not [e for e in brief["evidence"] if "Riyadh" in str(e)]
    assert states(brief)["odoo"] == "not_requested"
    # Asked for by name, the same source is read in full.
    named = riyadh("Summarize the latest Jira issues.", sources=EVERY, web_query=None,
                   approve=None)  # fmt: skip
    assert "Jira: 4 open issues in the projects you can see" in named["recommendation"]["text"]
