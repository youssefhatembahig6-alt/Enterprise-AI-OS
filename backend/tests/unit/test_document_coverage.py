"""Plan PR 7: answers read from whole records by fixed rules. Every value here is made up and
differs from the audit's; the records are written in the formats of the demo corpus."""

from __future__ import annotations

import dataclasses
import time
import uuid
from datetime import date
from typing import Any

import pytest

from app.chat.routing import is_settled, route_chat
from app.documents import (
    access_steps,
    answers,
    budget_variance,
    checked,
    coverage,
    editions,
    named_report,
    role_holders,
)
from app.documents.checked import Plan, Scan, Source, Unread
from app.reporting.contracts import AbstentionCode
from tests.integration.coverage_support import (
    ACCESS_PROCEDURE,
    DEPARTMENTS,
    DOOR_PROCEDURE,
    FORECAST,
    JUNE_REPORT,
    LEADERSHIP,
    OVER,
    Q2_REPORT,
    Q3_REPORT,
    budget,
)

TODAY = date(2026, 12, 23)


def source(title: str, text: str, **kw: Any) -> Source:
    return Source(uuid.uuid4(), title, 1, 1, text, "sha", **kw)


def unread(*titles: str, **kw: Any) -> tuple[Unread, ...]:
    """Documents the employee may open that the scan had to leave out."""

    return tuple(Unread(uuid.uuid4(), title, 1, **kw) for title in titles)


def said(plan: Plan | None) -> str:
    assert plan is not None
    assert plan.refusal is None, plan.refusal
    for statement in plan.statements:  # what the workflow checks before publication
        sentence = {
            "text": statement.text,
            "facts": list(statement.facts),
            "worked": [{"op": w.op, "args": w.args, "result": w.result} for w in statement.worked],
        }
        assert statement.spans
        assert checked.problem(sentence, [s.quote for s in statement.spans]) is None, statement.text
    return "\n".join(s.text for s in plan.statements)


def notes(plan: Plan | None) -> str:
    assert plan is not None
    return "\n".join(s[0] for s in (*plan.notes, *plan.gaps))


# -- FIN-21: budgets ------------------------------------------------------------------------

BUDGETS = [source(f"{d} budget and spend FY2026", budget(d, p)) for d, p in DEPARTMENTS.items()]
WIDE = [(500_000, 1_000), (500_000, 1_000), (500_000, 1_000), (500_000, 1_000)]


def budgets(question: str, sources: list[Source], missed: int = 0) -> Plan | None:
    ask = budget_variance.asked(question)
    scan = Scan(tuple(sources), unread(*["Budget notes"] * missed))
    return None if ask is None else budget_variance.plan(ask, scan, TODAY)


def test_every_department_and_quarter_over_its_allocation_is_named() -> None:
    plan = budgets("Which departments went over budget in any quarter of FY2026?", BUDGETS)
    text = said(plan)
    for department, quarters in OVER.items():
        (line,) = [x for x in text.splitlines() if x.startswith(f"{department} exceeded")]
        assert [q for q in ("2025-Q3", "2025-Q4", "2026-Q1", "2026-Q2") if q in line] == quarters
    (within,) = [x for x in text.splitlines() if "stayed within" in x]
    assert all(d in within for d in DEPARTMENTS if d not in OVER)  # exactly on it is not over
    assert "USD 54,221.00 over" in text  # 96,094 - 41,873
    assert "9 departments" in notes(plan) and "2025-07-01 to 2026-06-30" in notes(plan)
    assert plan is not None and all(s.arabic and "USD" in s.arabic for s in plan.statements[:6])


@pytest.mark.parametrize(
    "question",
    [
        "List every unit over allocation.",
        "Which teams overspent their budgets in FY2026?",
        "Which departments exceeded their budgets during the fiscal year?",
        "who overspent in fiscal year 2026",
        "Show me departments whose actual spending was higher than allocated in FY26",
    ],
)
def test_other_wordings_find_the_same_overruns(question: str) -> None:
    text = said(budgets(question, BUDGETS))
    assert all(f"{d} exceeded its allocation in" in text for d in OVER)


@pytest.mark.parametrize(
    "question",
    [
        "What happens if a department goes over budget?",
        "Who approves spending above budget?",
        "Which customers went over their credit limit?",
        "Why did Engineering go over budget in 2026-Q2?",
        "Which departments went over budget in Q2 2026 and Q3 2026?",
        "Which regions were below their sales target?",
        "What is the travel budget?",
        "Which departments went over budget last quarter?",
        "Are employees allowed to go over budget on hotels?",
    ],
)
def test_other_budget_questions_are_left_alone(question: str) -> None:
    ask = budget_variance.asked(question)
    assert ask is None or (ask.named and budgets(question, BUDGETS) is None)


def test_multiple_quarters_and_yes_or_no() -> None:
    text = said(budgets("Were budgets exceeded in multiple quarters?", BUDGETS))
    assert text.startswith("Yes.") and "4 quarters: 2025-Q3, 2025-Q4, 2026-Q1 and 2026-Q2" in text
    one = [source("Design budget and spend FY2026", budget("Design", [(5_000, 6_000), *WIDE[1:]]))]
    text = said(budgets("Were budgets exceeded in multiple quarters?", one))
    assert text.startswith("No.") and "in 1 quarter: 2025-Q3" in text
    assert said(budgets("Did Marketing go over budget in FY2026?", BUDGETS)).startswith("No.")
    assert said(budgets("Did Engineering go over budget in FY2026?", BUDGETS)).startswith("Yes.")


def test_no_is_said_only_when_every_record_was_compared() -> None:
    many = "Were budgets exceeded in multiple quarters?"
    once = [(5_000, 6_000), *WIDE[1:]]
    design = source("Design budget and spend FY2026", budget("Design", once))
    unreadable = source("Legal budget and spend FY2026", "# Legal budget\n\nAmounts to follow.")
    other = source("Studio record", budget("Design", [once[0], (500_000, 900_000), *WIDE[2:]]))
    other = dataclasses.replace(other, title="Design unit budget and spend FY2026")
    for sources, missed in (([design, unreadable], 0), ([design], 3), ([design, other], 0)):
        text = said(budgets(many, sources, missed))
        assert "in 1 quarter: 2025-Q3" in text and not text.startswith(("No", "Yes")), text
    assert not said(budgets("Did Marketing go over budget in FY2026?", BUDGETS, 2)).startswith("No")
    # Two quarters on record do not show a year without an overrun.
    half = source(
        "Design budget and spend FY2026",
        "# Design\n\nFY2026 runs 2025-07-01 to 2026-06-30.\n\n| Quarter | Allocated | Actual |\n"
        "|---|---|---|\n| 2025-Q3 | USD 900.00 | USD 800.00 |\n| 2025-Q4 | USD 900.00 | USD 700.00"
        " |\n",
    )
    plan = budgets("Did Design go over budget in FY2026?", [half])
    assert not said(plan).startswith("No") and "stayed within" in said(plan)
    assert "cover only 2025-Q3 and 2025-Q4" in notes(plan)


def test_a_quarter_belongs_to_the_fiscal_year_that_contains_it() -> None:
    late = budget("Design", WIDE).replace(
        "2026-Q2 USD", "2026-Q3 USD 10.00 / USD 99.00; 2026-Q2 USD"
    )
    text = said(
        budgets(
            "Which departments went over budget in FY2026?",
            [source("Design budget and spend FY2026", late)],
        )
    )
    assert "2026-Q3" not in text and "stayed within" in text
    asked = budgets("Which departments went over budget in Q1 2026?", BUDGETS)
    assert "Finance exceeded" in said(asked) and "2026-Q2" not in said(asked)
    second = said(
        budgets("Which departments went over budget in the second quarter of FY2026?", BUDGETS)
    )
    assert "Operations exceeded its allocation in 2025-Q4" in second and "2026-Q2" not in second


def test_a_year_that_the_records_do_not_have_is_refused_with_the_years_they_do() -> None:
    plan = budgets("Which departments went over budget in FY2031?", BUDGETS)
    assert plan is not None and plan.refusal is not None
    code, private, (english, arabic) = plan.refusal
    assert (code, private) == (AbstentionCode.NO_SOURCES, "budget_period_absent")
    assert "do not cover FY2031" in english and "FY2026" in english and "FY2026" in arabic


def test_mixed_and_missing_currencies_are_named_and_not_compared() -> None:
    mixed = budget("Design", WIDE).replace(
        "2026-Q1 USD 500,000.00 / USD", "2026-Q1 USD 500,000.00 / EUR"
    )
    bare = "| Quarter | Allocation | Spend |\n|---|---|---|\n| 2026-Q1 | 100 | 900 |\n"
    sources = [
        source("Design budget and spend FY2026", mixed),
        source("Studio budget and spend FY2026", "FY2026\n\n" + bare),
        source("Lab budget and spend FY2026", "FY2026. Currency: EGP.\n\n" + bare),
    ]
    plan = budgets("Which departments went over budget in any quarter of FY2026?", sources)
    text, rest = said(plan), notes(plan)
    assert "Lab exceeded its allocation in 2026-Q1" in text and "EGP 800.00 over" in text
    assert "Studio" not in text and "Design exceeded" not in text and "Design stayed" not in text
    assert (
        "could not compare Design in 2026-Q1: the allocation and the spend are in different" in rest
    )
    assert "could not compare Studio in 2026-Q1: the currency is not stated" in rest


def test_two_records_that_disagree_are_both_shown_and_not_counted() -> None:
    a = source("Design budget and spend FY2026", budget("Design", [(5_000, 6_000), *WIDE[1:]]))
    b = source("Design budget and spend FY2026", budget("Design", [(5_000, 4_000), *WIDE[1:]]))
    question = "Which departments went over budget in any quarter of FY2026?"
    text = said(budgets(question, [a, b]))
    assert "The records disagree on Design for 2025-Q3" in text
    assert "USD 6,000.00" in text and "USD 4,000.00" in text and "Design exceeded" not in text
    # The same figures in two records count once.
    text = said(budgets(question, [a, source("Design budget and spend FY2026", a.text)]))
    assert text.count("Design exceeded") == 1 and "disagree" not in text


def test_a_superseded_record_does_not_count_and_an_unread_one_is_told() -> None:
    old = budget("Design", [(5_000, 6_000), *WIDE[1:]], head="Status: Superseded\n\n")
    new = source("Design budget and spend FY2026", budget("Design", WIDE))
    question = "Which departments went over budget in any quarter of FY2026?"
    plan = budgets(question, [source("Design budget and spend FY2026", old), new], missed=3)
    assert "Design exceeded" not in said(plan)
    assert "not a full list" in notes(plan)


def test_a_forecast_or_a_proposal_is_not_spend() -> None:
    question = "Which departments went over budget in any quarter of FY2026?"
    planned = source("Design budget and spend forecast FY2026", budget("Design", [(5, 9)] * 4))
    assert budgets(question, [planned]) is None
    plan = budgets(question, [*BUDGETS, planned])
    assert "Design" not in said(plan) and "forecast FY2026\u201d: it is a draft, a plan" in notes(
        plan
    )


def test_a_department_without_a_readable_record_is_not_confirmed_or_denied() -> None:
    assert budgets("Did Treasury go over budget in FY2026?", BUDGETS) is None
    assert budgets("Which departments went over budget?", []) is None


def test_a_changed_amount_does_not_pass_the_check() -> None:
    quote = "2026-Q1 USD 31,400.00 / USD 52,650.00"
    right = {"op": "minus", "args": ["USD 52,650.00", "USD 31,400.00"], "result": "USD 21,250.00"}
    ok = {"text": "Over by USD 21,250.00.", "facts": [], "worked": [right]}
    assert checked.problem(ok, [quote]) is None
    for bad in (
        {**ok, "text": "Over by USD 21,251.00."},
        {**ok, "worked": []},
        {**ok, "worked": [{**right, "result": "USD 21,251.00"}], "text": "Over."},
        {**ok, "worked": [{**right, "args": ["USD 52,651.00", "USD 31,400.00"]}]},
        {**ok, "text": "Over by EUR 21,250.00."},
        {**ok, "facts": ["Design"]},
    ):
        assert checked.problem(bad, [quote]) is not None, bad


# -- EXE-09: who holds a role ---------------------------------------------------------------

TEAM = source("NileTech leadership team", LEADERSHIP)


def roles(question: str, *sources: Source) -> Plan | None:
    ask = role_holders.asked(question)
    return None if ask is None else role_holders.plan(ask, Scan(sources), TODAY)


@pytest.mark.parametrize(
    "question",
    [
        "Who is our CFO?",
        "Who is the chief financial officer?",
        "Who is the CFO according to the available documents?",
        "Who is the financial manager according to the available documents?",
        "How many CFOs do we have?",
        "Do our records agree on the finance chief?",
    ],
)
def test_conflicting_holders_are_all_shown_with_their_passages(question: str) -> None:
    plan = roles(question, TEAM)
    text = said(plan)
    assert "Hamdan AlMansoori" in text and "Ziad Bakr" in text and "2 different people" in text
    assert plan is not None and len(plan.statements[0].spans) == 2
    assert "cannot tell you which name is current" in notes(plan)
    assert text.startswith("No.") is question.startswith("Do our")


def test_a_document_that_names_the_role_ten_times_does_not_win() -> None:
    loud = source("Finance handbook", "Mona Adel is our CFO.\n\n" * 10 + "The CFO signs. " * 40)
    quiet = source("Staff list", "| Name | Role |\n|---|---|\n| Omar Said | CFO |\n")
    text = said(roles("Who is our CFO?", loud, quiet))
    assert "Mona Adel" in text and "Omar Said" in text


@pytest.mark.parametrize(
    ("notice", "names"),
    [
        ("Ziad Bakr replaced Hamdan AlMansoori as CFO, effective 2026-09-01.", {"Ziad Bakr"}),
        ("Ziad Bakr replaced Hamdan AlMansoori as CFO.", {"Ziad Bakr", "Hamdan AlMansoori"}),
        (
            "Ziad Bakr replaced Hamdan AlMansoori as CFO, effective 2027-03-01.",
            {"Ziad Bakr", "Hamdan AlMansoori"},
        ),
        ("Hamdan AlMansoori was Chief Financial Officer until 31 May 2026.", {"Ziad Bakr"}),
    ],
)
def test_only_a_dated_change_that_has_happened_settles_it(notice: str, names: set[str]) -> None:
    first = said(roles("Who is our CFO?", TEAM, source("Board notice", notice))).splitlines()[0]
    assert {n for n in ("Ziad Bakr", "Hamdan AlMansoori") if n in first} == names


BOTH = {"Ziad Bakr", "Hamdan AlMansoori"}


@pytest.mark.parametrize(
    ("title", "text", "names"),
    [
        # Without a date, "former" is one more document that disagrees.
        ("News", "The former CFO, Hamdan AlMansoori, spoke at the event on 2026-06-01.", BOTH),
        ("News", "Hamdan AlMansoori is no longer CFO.", BOTH),
        ("News", "Hamdan AlMansoori resigned as CFO on 31 May 2026.", {"Ziad Bakr"}),
        ("News", "Hamdan AlMansoori resigns as CFO on 31 May 2027.", BOTH),
        # A dated change of another post, or of something else.
        ("News", "Ziad Bakr replaced Hamdan AlMansoori as deputy CFO, effective 2026-09-01.", BOTH),
        (
            "News",
            "Ziad Bakr replaced Hamdan AlMansoori on the audit panel on 2026-09-01, the CFO said.",
            BOTH,
        ),
        ("News", "Ziad Bakr replaced Hamdan AlMansoori as the CFO's delegate on 2026-09-01.", BOTH),
        # A heading above the sentence is not part of anyone's name.
        (
            "News",
            "# Notice\n\nZiad Bakr replaced Hamdan AlMansoori as CFO, effective 2026-09-01.\n",
            {"Ziad Bakr"},
        ),
        ("News", "Notice\nHamdan AlMansoori was our CFO until 31 May 2026.\n", {"Ziad Bakr"}),
    ],
)
def test_only_the_end_of_this_role_with_its_date_settles_it(
    title: str, text: str, names: set[str]
) -> None:
    plan = roles("Who is our CFO?", TEAM, source(title, text))
    first = said(plan).splitlines()[0]
    assert {n for n in BOTH if n in first} == names, said(plan)
    assert "Notice" not in first
    if names != BOTH:  # what settled it is shown, with its document
        assert plan is not None and any(s.spans[0].source.name == title for s in plan.statements)


@pytest.mark.parametrize(
    ("text", "names"),
    [
        ("Mona Adel, formerly at Deloitte, is our CFO.", {"Mona Adel"}),
        ("Our CFO, Mona Adel, was previously a partner at KPMG.", {"Mona Adel"}),
        ("# Leadership\n\nMona Adel is our CFO.", {"Mona Adel"}),
        ("Leadership\nMona Adel is our CFO.", {"Mona Adel"}),
        ("Chief Financial Officer: Mona Adel\nTreasurer: Omar Said", {"Mona Adel"}),
        ("# Chief Financial Officer\n\nMona Adel, Dubai office.", {"Mona Adel"}),
        (
            "The leadership page was updated this week and it now says that Mona\nAdel is our CFO.",
            {"Mona Adel"},
        ),
        ("Deputy CFO Omar Said signed it.", set()),
        ("Payments are approved by the CFO\n\nOmar Said leads the help desk.", set()),
        ("Omar Said was our CFO.", set()),
        ("Omar Said, CFO of Acme Ltd, visited us.", set()),
        ("| Name | Role | Customer |\n|---|---|---|\n| Omar Said | CFO | Acme |", set()),
        ("| Name | Role | Office |\n|---|---|---|\n| Mona Adel | CFO | Dubai |", {"Mona Adel"}),
        ("Acme's CFO, Omar Said, visited us.", set()),
        ("Mona Adel, our CFO, recommended the vendor.", {"Mona Adel"}),
        ("Our CFO, Mona Adel, proposed a plan starting 2027-01-01.", {"Mona Adel"}),
        ("Mona Adel became our CFO after Omar Said resigned on 2026-05-31.", {"Mona Adel"}),
        ("Mona Adel is our CFO, a post Omar Said held until 31 May 2026.", {"Mona Adel"}),
        ("From 2027-03-01, Omar Said is our CFO.", set()),
        ("Omar Said was appointed CFO, effective 2027-03-01.", set()),
        ("Omar Said, incoming CFO, joined the call.", set()),
        ("CFO: Mona Adel.\n\nMona Adel was CFO until 31 May 2026.", set()),
        (
            "\u0627\u0644\u0645\u062f\u064a\u0631 \u0627\u0644\u0645\u0627\u0644\u064a: "
            "\u0645\u0646\u0649 \u0639\u0627\u062f\u0644\n\u0627\u0644\u0639\u0646\u0648\u0627\u0646 \u062f\u0628\u064a",
            {"\u0645\u0646\u0649 \u0639\u0627\u062f\u0644"},
        ),
    ],
)
def test_a_holder_is_read_with_the_right_name_and_role(text: str, names: set[str]) -> None:
    ask = role_holders.asked("Who is our CFO?")
    assert ask is not None
    found = role_holders.holders(source("Page", text), ask.role, TODAY)
    assert {h.name for h in found if not (h.past or h.pending)} == names


def test_editions_of_one_record_and_drafts() -> None:
    def team(title: str, name: str, head: str = "") -> Source:
        return source(title, f"{head}Chief Financial Officer: {name}.")

    question = "Who is our CFO?"
    newer = said(roles(question, team("Team v1", "Mona Adel"), team("Team v2", "Omar Said")))
    assert "Omar Said" in newer and "Mona Adel" not in newer
    draft = said(
        roles(question, team("Team", "Mona Adel"), team("Plan", "Omar Said", "Status: Draft\n\n"))
    )
    assert "Mona Adel" in draft and "Omar Said" not in draft
    # Different records with nothing that puts them in order: both.
    both = said(roles(question, team("Team list", "Mona Adel"), team("Contacts", "Omar Said")))
    assert "Omar Said" in both and "Mona Adel" in both


@pytest.mark.parametrize(
    "question",
    [
        "Who was our CFO in 2024?",
        "What does the CFO approve?",
        "Who is the CFO of Acme?",
        "Who reports to the CFO?",
        "Who is the CFO in Dubai?",
        "Who approves expenses above USD 5,000, the CFO?",
    ],
)
def test_other_questions_about_a_role_are_left_alone(question: str) -> None:
    assert role_holders.asked(question) is None


def test_a_role_that_no_readable_document_fills_gives_no_name() -> None:
    policy = source("Policy", "The CFO approves expenses. CFO Approval Required for travel.")
    assert roles("Who is our CFO?", policy) is None
    assert roles("Who is our CTO?", TEAM) is None


# -- OPS-04: access to a place --------------------------------------------------------------

PROCEDURE = source("Data Room and Site Access Procedure", ACCESS_PROCEDURE)
DOOR = source("Data room door procedure", DOOR_PROCEDURE)
GUIDE = source(
    "Building access guide",
    "## Archive room\n\nStaff request access to the archive room from Legal at least 5 days in"
    " advance.\n\n## Data room\n\nStaff request access to the data room in the Facilities portal"
    " at least 72 hours in advance.\n",
)
BOOKING = source(
    "Meeting room booking guide",
    "Staff book meeting rooms in the portal at least 24 hours in advance. Access to the calendar"
    " is open to everyone.",
)
LEAVE = source(
    "Leave policy", "Employees submit leave requests in the portal at least 14 days in advance."
)


def steps(question: str, *sources: Source) -> Plan | None:
    ask = access_steps.asked(question)
    return None if ask is None else access_steps.plan(ask, Scan(sources), TODAY)


@pytest.mark.parametrize(
    "question",
    [
        "How do I get access to the data room?",
        "How do I apply for access to the restricted room?",
        "What notice is required before requesting entry?",
        "How can staff request entry to the data room, and how far ahead?",
    ],
)
def test_the_request_and_its_notice_are_given_and_the_door_is_not(question: str) -> None:
    text = said(steps(question, DOOR, PROCEDURE, BOOKING, LEAVE))
    assert "Operations portal" in text and "48 hours" in text
    assert not any(w in text for w in ("badge", "24 hours", "14 days", "tailgating"))


def test_door_rules_alone_are_not_an_answer() -> None:
    plan = steps("How do I get access to the data room?", DOOR, BOOKING, LEAVE)
    assert plan is not None and plan.refusal is not None and plan.refusal[1] == "access_part_absent"
    assert "do not say how to apply for access" in plan.refusal[2][0]
    question = "How do I get access to the data room?"
    assert access_steps.only_the_door(question, ["The data room door opens with a badge."])
    assert not access_steps.only_the_door(
        question, ["Staff request access in the portal.", "Badge in."]
    )
    assert not access_steps.only_the_door("What are the door rules?", ["Badge in and out."])


def test_another_documents_different_notice_is_shown_too() -> None:
    policy = source(
        "Site policy", "Access to the data room needs at least 72 hours' advance notice.\n"
    )
    text = said(steps("How do I get access to the data room?", PROCEDURE, policy, DOOR))
    assert "48 hours" in text and "Site policy: " in text and "72 hours" in text
    same = source("Site policy", "Access to the data room needs two days' advance notice.\n")
    text = said(steps("How do I get access to the data room?", PROCEDURE, same, DOOR))
    assert "48 hours" in text and "two days" not in text
    desk = source(
        "Data room access guide",
        "# Data room access guide\n\nStaff request access through the Facilities desk at least 3 days"
        " in advance.\n",
    )
    text = said(steps("How do I get access to the data room?", PROCEDURE, desk))
    assert "Operations portal" in text and "Facilities desk" in text and "3 days" in text
    archive = source("Site policy", "Access to the archive room needs 72 hours' notice.\n")
    text = said(steps("How do I get access to the data room?", PROCEDURE, archive, DOOR))
    assert "72 hours" not in text


def test_each_place_has_its_own_steps() -> None:
    archive = said(steps("How do I get access to the archive room?", GUIDE, BOOKING))
    assert "5 days" in archive and "72 hours" not in archive
    data = said(steps("How do I get access to the data room?", GUIDE, BOOKING))
    assert "72 hours" in data and "5 days" not in data
    assert steps("How do I get access to the server room?", GUIDE, PROCEDURE, BOOKING) is None


def test_who_may_enter_and_entry_rules_are_separate_parts() -> None:
    vendor = said(steps("How does a vendor get access to the data room?", PROCEDURE))
    assert "sponsor" in vendor and "48 hours" not in vendor
    who = said(steps("Who can enter the data room?", PROCEDURE))
    assert "Staff request access" in who and "Vendor engineers need" in who
    rules = said(steps("What are the rules when entering the data room?", PROCEDURE))
    assert "tailgating" in rules and "portal" not in rules
    office = source("Office guide", "Reception issues your badge for office access on day one.")
    assert "Reception issues your badge" in said(
        steps("How do I get access to the office?", office)
    )


@pytest.mark.parametrize(
    "question",
    [
        "How do I get access to Salesforce?",
        "How do I get access to the shared drive folder?",
        "How much notice must I give my landlord before entry?",
        "How do I get a visa to enter the country?",
        "What is the notice period in the lease?",
    ],
)
def test_other_kinds_of_access_are_left_alone(question: str) -> None:
    assert steps(question, PROCEDURE, DOOR) is None


# -- DOC-14: a named report -----------------------------------------------------------------

Q3 = source("NileTech Sales Report Q3 2026", Q3_REPORT)
Q2 = source("NileTech Sales Report Q2 2026", Q2_REPORT)
JUNE = source("June 2026 management report", JUNE_REPORT)
OUTLOOK = source("Q3 2026 sales forecast report", FORECAST)
UNREAD = (AbstentionCode.NO_SOURCES, "unread_source", named_report.UNREAD)


def report(question: str, *sources: Source) -> Plan | None:
    ask = named_report.asked(question)
    if ask is None:
        return None
    wanted = named_report.candidates(ask, {s.document_id: s.title for s in sources}, "NileTech")
    found = tuple(s for s in sources if s.document_id in wanted)
    return named_report.plan(ask, Scan(found), TODAY, question, "NileTech")


@pytest.mark.parametrize(
    ("question", "amount"),
    [
        (
            "What is the net sales figure in the quarterly sales report for Q3 2026?",
            "$119,354,905.00",
        ),
        ("What did the Q2 2026 sales report state as total revenue?", "$88,410,377.00"),
        ("According to our sales report for Q2 2026, what was revenue?", "$88,410,377.00"),
        ("Read the June management report and give its sales total.", "$41,208,615.00"),
        ("What revenue did the latest quarterly report publish?", "$119,354,905.00"),
        ("What was the Q2 2026 revenue in NileTech's quarterly sales report?", "$88,410,377.00"),
    ],
)
def test_the_exact_report_family_and_period_is_quoted(question: str, amount: str) -> None:
    text = said(report(question, OUTLOOK, Q2, Q3, JUNE))
    assert amount in text
    assert (
        sum(a in text for a in ("$119,354,905", "$88,410,377", "$41,208,615", "131,000,000")) == 1
    )


def test_the_reports_own_word_for_its_figure_is_told() -> None:
    plan = report("What is the net sales figure in the quarterly sales report for Q3 2026?", Q3)
    assert "total revenue of $119,354,905.00" in said(plan)
    assert "does not use the words “net sales”" in notes(plan)
    assert "not the company's sales records" in notes(plan)


@pytest.mark.parametrize(
    "question",
    [
        "What was revenue in the Q1 2026 sales report?",
        "What was revenue in the Q3 2025 quarterly sales report?",
        "What sales total does the May management report give?",
        "What revenue did the annual report publish?",
    ],
)
def test_a_report_that_is_not_readable_is_refused_and_nothing_stands_in(question: str) -> None:
    plan = report(question, OUTLOOK, Q2, Q3, JUNE)
    assert plan is not None and plan.refusal == UNREAD


def test_an_unnamed_period_lists_only_what_the_reader_can_open() -> None:
    plan = report("What revenue did the quarterly report publish?", Q2, Q3, OUTLOOK)
    assert plan is not None and plan.refusal is not None
    code, _, (english, arabic) = plan.refusal
    assert code is AbstentionCode.CLARIFICATION_NEEDED
    assert "Q2 2026" in english and "Q3 2026" in arabic and "forecast" not in english
    assert "$88,410,377.00" in said(report("What revenue did the quarterly report publish?", Q2))


def test_editions_of_a_named_report() -> None:
    def edition(title: str, amount: str, head: str = "") -> Source:
        return source(title, f"# {title}\n\n{head}Total revenue in Q2 2026 was ${amount}.\n")

    old = edition("Sales Report Q2 2026 v1", "81,111,000.00")
    new = edition("Sales Report Q2 2026 v2", "82,222,000.00")
    draft = edition("Sales Report Q2 2026 v3", "83,333,000.00", "Status: Draft\n\n")
    question = "What was total revenue in the Q2 2026 sales report?"
    plan = report(question, old, new, draft)
    assert "$82,222,000.00" in said(plan) and "81,111" not in said(plan)
    assert "“Sales Report Q2 2026 v3”: it is a draft" in notes(plan)
    asked = report("What was total revenue in the Q2 2026 sales report v1?", old, new, draft)
    assert "$81,111,000.00" in said(asked)
    # Two copies with nothing that puts them in order: both figures, and neither is chosen.
    other = edition("Sales Report Q2 2026", "84,444,000.00")
    plan = report(question, other, edition("Sales Report Q2 2026", "85,555,000.00"))
    assert "$84,444,000.00" in said(plan) and "$85,555,000.00" in said(plan)
    assert "nothing in them says which one stands" in notes(plan)
    assert plan is not None and len({s.spans[0].source.document_id for s in plan.statements}) == 2
    # The same figure twice is one answer with both sources.
    plan = report(question, other, edition("Sales Report Q2 2026", "84,444,000.00"))
    assert plan is not None and len(plan.statements) == 1 and len(plan.statements[0].spans) == 2
    assert "which one stands" not in notes(plan)


def test_a_similar_title_is_not_the_named_report() -> None:
    question = "What is the net sales figure in the quarterly sales report for Q3 2026?"
    text = Q3_REPORT.replace("$119,354,905.00", "$7,654,321.00")
    for title in (
        "Customer sales report Q3 2026",
        "EMEA quarterly sales report Q3 2026",
        "Regional sales report Q3 2026",
        "Online store sales report Q3 2026",
    ):
        alone = report(question, source(title, text))
        assert alone is not None and alone.refusal == UNREAD, title
        plan = report(question, source(title, text), Q3)
        assert "$119,354,905.00" in said(plan) and "7,654,321" not in said(plan)
    named = report(
        "What was revenue in the EMEA sales report for Q3 2026?", Q3, source(title, text)
    )
    assert named is not None and named.refusal == UNREAD
    # Words no rule knows: the title with nothing more in it is the one named, and the
    # other is told. With no such title, the reader says which.
    board = source("Quarterly sales report Q3 2026 board copy", text)
    plan = report(question, board, Q3)
    assert "$119,354,905.00" in said(plan) and "7,654,321" not in said(plan)
    assert "board copy" in notes(plan)
    print_ = source("Quarterly sales report Q3 2026 printed copy", Q3_REPORT)
    plan = report(question, board, print_)
    assert plan is not None and plan.refusal is not None
    assert plan.refusal[0] is AbstentionCode.CLARIFICATION_NEEDED
    chosen = report("What was revenue in the Q3 2026 quarterly sales board copy report?", board, Q3)
    assert "$7,654,321.00" in said(chosen)


def test_other_facts_of_the_report_go_to_the_model_with_that_report_only() -> None:
    for question in (
        "What was the Gulf revenue in the Q3 2026 sales report?",
        "How many orders does the Q3 2026 sales report list?",
        "What was Q2 2026 revenue in the Q3 2026 sales report?",
        "What was the target in the Q3 2026 sales report?",
    ):
        plan = report(question, Q2, Q3, OUTLOOK)
        assert plan is not None and plan.only == (Q3.document_id,), question
        assert not plan.statements and plan.refusal is None


def test_rounded_or_several_totals_are_not_stated_by_rule() -> None:
    question = "What was total revenue in the Q2 2026 sales report?"
    for text in (
        "Total revenue in Q2 2026 was $82.2 million.",
        "Total revenue in Q2 2026 was $82,222,000.00. Total revenue was $81,000,000.00 net.",
        "Target total revenue for Q2 2026: $90,000,000.00.",
        "Total revenue in Q1 2026 was $70,000,000.00.",
    ):
        plan = report(question, source("Sales Report Q2 2026", f"# Sales Report Q2 2026\n\n{text}"))
        assert plan is not None and plan.only and not plan.statements, text


@pytest.mark.parametrize(
    "question",
    [
        "What were net sales in Q3 2026?",
        "Give me a sales report for Q3 2026",
        "Give me the sales report for Q3 2026",
        "Generate a quarterly sales report for Q2 2026",
        "According to the report, what was revenue?",
        "What does the travel policy say about hotels?",
        "Net sales from the order register in Q2 2026",
        "Send the Q3 2026 sales report to Mona",
    ],
)
def test_a_request_for_a_report_or_for_register_figures_names_no_source(question: str) -> None:
    assert named_report.asked(question) is None
    assert coverage.recognised(question) is None


def test_a_comparison_with_the_register_names_both_questions() -> None:
    both = named_report.split_register(
        "What was Q2 2026 revenue according to the quarterly sales report, and does it match"
        " the order register?"
    )
    assert both is not None
    assert both[0].endswith("quarterly sales report?")
    assert both[1] == "What were net sales in Q2 2026?"
    period = named_report.asked(both[0])
    assert period is not None and period.period is not None
    assert named_report.register_question(period.period)[0] == both[1]
    assert "Q2 2026" in named_report.register_question(period.period)[1]
    assert route_chat(both[1], None).route == "report" and coverage.recognised(both[1]) is None
    assert named_report.split_register("Does it match the order register?") is None


# -- TRP-07: two limits for one thing -------------------------------------------------------


def _passage(n: int, title: str, text: str) -> dict[str, Any]:
    return {
        "source_id": f"s{n}",
        "document_id": str(uuid.uuid4()),
        "title": title,
        "char_start": 100,
        "char_end": 100 + len(text),
        "span_text": text,
    }


def test_a_second_documents_limit_is_quoted_beside_the_first() -> None:
    policy = _passage(1, "Travel policy", "Receipts are required above USD 30 for each expense.")
    guide = _passage(
        2, "Expense guide", "Keep it short. A receipt is needed for amounts over EGP 900."
    )
    meals = _passage(3, "Meals guide", "Meals over USD 45 need approval.")
    quote = policy["span_text"]
    verified = [{"text": quote, "quote": quote, "passage": policy, "cites": ["s1"]}]
    question = "What receipt threshold applies to my expenses?"
    (added,) = answers.competing_rules(question, verified, [policy, guide, meals])
    assert added["text"] == "Expense guide: A receipt is needed for amounts over EGP 900."
    start, end = added["char_start"] - 100, added["char_end"] - 100
    assert guide["span_text"][start:end] == added["quote"]
    same = _passage(4, "Copy", "A receipt is required above USD 30.")
    assert answers.competing_rules(question, verified, [policy, same, meals]) == []
    assert answers.competing_rules("What is the hotel limit?", verified, [policy, guide]) == []
    # The same number in another currency is another limit; a year is none.
    pounds = _passage(5, "Cairo guide", "A receipt is needed for amounts over EGP 30.")
    assert len(answers.competing_rules(question, verified, [policy, pounds])) == 1
    dated = _passage(6, "News", "Receipts over the counter changed in 2026.")
    assert answers.competing_rules(question, verified, [policy, dated]) == []


# -- editions, routing and hostile text -----------------------------------------------------


def test_an_edition_is_set_aside_only_when_the_documents_say_so() -> None:
    future = source("Rules v3", "Version 3, effective 2027-01-01")
    two, one = source("Rules v2", "x"), source("Rules (v1.4)", "x")
    kept, aside = editions.standing([one, future, two], TODAY)
    assert kept == [two] and set(aside) == {one, future}
    other = source("Rules", "The new CFO starts soon, effective 2027-03-01.")
    assert editions.standing([other], TODAY) == ([other], [])
    undated = source("Rules", "x")  # no version: nothing says that it is older
    assert editions.standing([undated, two], TODAY)[1] == []
    arabic, english = source("[C/team/ar] الفريق", "x"), source("[C/team/en] Team", "x")
    assert editions.without_translations([arabic, english]) == [english]
    assert editions.without_translations([arabic]) == [arabic]


@pytest.mark.parametrize(
    ("question", "reason"),
    [
        ("What revenue did the quarterly report publish?", "named_source"),
        ("Read the June management report and give its sales total.", "named_source"),
        ("List every unit over allocation.", "budget_variance"),
        ("Were budgets exceeded in multiple quarters?", "budget_variance"),
        ("How do I apply for access to the restricted room?", "access_request"),
        ("What notice is required before requesting entry?", "access_request"),
        ("Do our records agree on the finance chief?", "role_holder"),
        ("Who is our CFO?", "role_holder"),
    ],
)
def test_the_rules_route_what_they_fully_understand(question: str, reason: str) -> None:
    route = route_chat(question, None)
    assert (route.route, route.reason) == ("documents", reason)
    assert is_settled(question)


# Written once, after the rules, to measure them: 43 of 59 questions were claimed at first and
# none of the 45 near misses. The gaps that are general wording were then closed.
WORDINGS: dict[str, list[str]] = {
    "budget_variance": [
        "Which teams blew through their budget in FY2026?",
        "Did any department spend more than it was allocated in fiscal year 2026?",
        "Which cost centres were over budget in 2026-Q1?",
        "Were any departments over their quarterly allocation this fiscal year?",
        "Tell me the departments that exceeded budget, by quarter",
        "Which divisions spent above their allocation in the third quarter of FY2026?",
        "Has HR overspent in FY2026?",
        "Name the departments whose spending exceeded the budget in FY 2026",
        "Which departments had overruns in FY2026?",
        "Did Sales exceed its budget in Q3 2025?",
        "Which units overshot their budgets in FY2026?",
        "Show every department that spent beyond its allocation",
        "Was any team over its allocation in 2025-Q4?",
        "Did Marketing overspend this fiscal year?",
        "Which departments were over budget more than once in FY2026?",
        "Did anyone exceed their budget in FY2026?",
        "Give me all departments above budget in the first quarter of 2026",
    ],
    "role_holder": [
        "Who's the CFO?",
        "Can you tell me who our finance chief is?",
        "Name our chief financial officer",
        "Which person is the CEO?",
        "Who currently holds the CFO position?",
        "Do the documents disagree about who the CFO is?",
        "Who is NileTech's chief operating officer?",
        "Is there more than one CFO listed in our records?",
        "Who serves as our CFO?",
        "What is the name of our CFO?",
        "Are the records consistent about the CFO?",
        "Who is the current finance director?",
        "Which people are named as CFO?",
    ],
    "access_request": [
        "How can I request access to the data room?",
        "How far in advance do I need to request data room access?",
        "Where do I apply for data room entry?",
        "What are the steps to obtain access to the secure room?",
        "How do visitors get access to the data room?",
        "Who can access the data room?",
        "Where can staff request entry to the server room?",
        "How long before a visit must I request access to the data room?",
        "Who is allowed in the data room?",
        "How do suppliers apply for access to the warehouse?",
        "Is advance notice needed for data room access?",
    ],
    "named_source": [
        "What total sales does the Q3 2026 sales report show?",
        "How much revenue is stated in the June 2026 management report?",
        "According to the Q2 2026 quarterly report, what were total sales?",
        "What does our Q3 2026 sales report say revenue was?",
        "Open the Q2 2026 sales report and tell me the revenue",
        "Revenue per the Q3 2026 quarterly sales report?",
        "What's the sales figure given in the last quarterly sales report?",
        "Quote the total revenue from the Q3 2026 sales report",
        "What was the total in the Q3 2026 sales report?",
        "Tell me the revenue reported in the quarterly sales report for Q2 2026",
        "The June management report's sales total?",
        "What number does the Q3 2026 quarterly report give for revenue?",
        "As per the Q2 2026 sales report, how much did we sell?",
        "Per our June 2026 management report, what were sales?",
    ],
}
NEAR_MISSES = [
    "What were total sales in June 2026?",
    "Show the sales report for June 2026",
    "Create a management report for June",
    "What does the finance director approve?",
    "Who is the CFO's assistant?",
    "Who was the previous CEO?",
    "How do I get access to the CRM?",
    "How do I reset my badge?",
    "What is the notice period for resignation?",
    "How much notice do I give before annual leave?",
    "Which products exceeded their sales target in Q2 2026?",
    "What is Engineering's budget for FY2026?",
    "How is the budget approved?",
    "Who approves going over budget?",
    "Summarize the Q3 2026 sales report",
    "What is a CFO?",
    "What did customers report about revenue?",
    "How do I enter an expense in the system?",
    "How do I get into the building at night if I lost my badge?",
    "Which orders were over USD 5,000?",
    "Compare Q2 and Q3 2026 revenue",
    "Who manages the data room?",
    "Did we exceed our sales target in Q3 2026?",
    "Which department has the largest budget?",
    "What does the report on refunds recommend?",
    "Who should I contact about the CFO report?",
    "How do I book a room?",
    "How do I access my payslip?",
    "What is the entry level salary?",
    "Who audits the finance director?",
    "What was the revenue target for Q3 2026?",
    "Send me the June management report",
    "Which departments have no budget?",
    "What is over budget?",
    "Show sales by department",
    "How much did Engineering spend in Q2 2026?",
    "Who sits in the data room?",
    "What does the access policy say about passwords?",
    "Why is there a conflict between sales and finance?",
    "How many departments do we have?",
    "Did the CFO approve the budget?",
    "What sales did the report leave out?",
    "Prepare the quarterly sales report for the CFO",
    "Who replaced the old laptop?",
    "What happened in the June meeting?",
]


def test_unseen_wordings_and_near_misses() -> None:
    for reason, questions in WORDINGS.items():
        assert [q for q in questions if coverage.recognised(q) != reason] == []
    assert [q for q in NEAR_MISSES if coverage.recognised(q)] == []


@pytest.mark.parametrize(
    ("question", "route"),
    [
        ("What were net sales in Q3 2026?", "report"),
        ("Give me a sales report for Q3 2026", "report"),
        ("What is our annual leave policy?", "documents"),
        ("Write a poem about budgets", "general"),
    ],
)
def test_other_questions_keep_their_route(question: str, route: str) -> None:
    found = route_chat(question, None)
    assert found.route == route and found.reason not in coverage.REASONS


@pytest.mark.parametrize(
    "blob",
    ["a", "Aa", "A'a", "Mona Adel ", "1,", "USD 1,000.00 ", " ", "\n", "| ", "- ", "*", "CFO ",
     "CFO: Mona Adel, ", "total sales ", "2026-Q1 allocated USD 1 spent ", "must request access ",
     "until 1 May 2025 CFO ", "Version: ", "Mona Adel replaced "],
)  # fmt: skip
def test_hostile_text_costs_no_more_than_its_length(blob: str) -> None:
    body = f"{LEADERSHIP}\n{blob * (30_000 // len(blob))}\n{ACCESS_PROCEDURE}"
    started = time.perf_counter()
    roles("Who is our CFO?", source("Team", body))
    budgets(
        "Which departments went over budget in FY2026?", [source("X budget and spend FY2026", body)]
    )
    steps("How do I get access to the data room?", source("Data room access", body))
    report("What was revenue in the Q3 2026 sales report?", source("Sales Report Q3 2026", body))
    for asked in (role_holders, budget_variance, access_steps, named_report):
        asked.asked(f"Who is our CFO {blob * (2_000 // len(blob))}?")
    assert time.perf_counter() - started < 8  # well under a second alone; minutes if it backtracks
