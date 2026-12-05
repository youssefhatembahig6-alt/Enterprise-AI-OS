"""M8 freely worded chat questions: the model reads, fixed rules check the reading."""

from __future__ import annotations

import json
import uuid
from datetime import date
from typing import Any

import pytest

from app.api.reports import _choose, _Read, _read
from app.chat.routing import is_settled
from app.chat.understanding import Reading, parse_reading, read_question
from app.reporting.contracts import ReportProfile
from app.reporting.model_client import FakeModelClient, GatewayUnavailable
from app.reporting.prompts import MalformedOutput
from app.reporting.router import extract_periods, relative_period, route, unsupported_reason

REFERENCE = date(2026, 6, 30)
PROFILE = ReportProfile(
    report_key="sales.fulfilled",
    resource_id=uuid.uuid4(),
    version=1,
    title="Fulfilled sales",
    currency="USD",
    date_basis="order_date",
    included_statuses=("FULFILLED",),
    status_domain=("FULFILLED", "PENDING", "CANCELLED"),
    net_measure="subtotal",
    tax_measure="tax",
    gross_measure="total",
    tax_treatment="net sales are tax-exclusive; gross = net + tax",
    periods=("quarter", "month"),
    fiscal_year_start_month=1,
)


def says(about: str, question: str = "", **fields: Any) -> str:
    sales = about == "sales"
    empty = {"follow_up": False, "parts": None, "claim": None}
    time: dict[str, Any] = {"periods": [] if sales else None, "want": "total" if sales else None}
    return json.dumps({"about": about, **empty, **time, "question": question, **fields})


def ask(typed: str, output: str, *earlier: str) -> tuple[str, str]:
    """(handler, the question it gets) with one scripted reading."""

    read = _read(FakeModelClient({"understand": [output]}), typed, False, earlier)
    chosen, asked, _ = _choose(typed, read, None)
    return chosen.route, asked


@pytest.mark.parametrize(
    ("typed", "periods", "period"),
    [
        ("what is the net sales in the last quarter of 2026", ["last quarter"], "Q4 2026"),
        ("net sales in first quarter", ["Q1"], "the most recent Q1"),
        ("first three months of 2026, what came in", ["January to March 2026"], "Q1 2026"),
        ("give me sales in last quarter", ["last quarter"], "the latest full quarter"),
        ("money from selling last month", ["last month"], "the latest full month"),
        ("orders in the last month of 2025", ["December 2025"], "December 2025"),
        ("total revenue for 3/2026", ["March 2026"], "March 2026"),
        ("march 26 sales pls", ["March 26"], "March 2026"),
        ("march 26 sales pls", ["March"], "March 2026"),
        ("sales march '25", ["March 2025"], "March 2025"),
        # A year the employee did not write is dropped.
        ("second quarter revenue", ["Q2 2024"], "the most recent Q2"),
        ("sales between July and September 2025", ["July 2025", "September 2025"], "Q3 2025"),
        ("sales jan feb and march 2026", ["January", "February", "March"], "Q1 2026"),
        # Half years, years and other whole months.
        ("sales for the first half of 2026", ["January to June 2026"], "January to June 2026"),
        ("sales for the first half of 2026", ["H1 2026"], "January to June 2026"),
        ("sales for the first half of 2026", ["2026 H1"], "January to June 2026"),
        ("sales from may to june", ["May to June"], "the most recent May to June"),
        ("sales in 2025", ["2025"], "2025"),
        ("orders nov 2025 to feb 2026", ["November 2025 to February 2026"], None),
        ("sales this year", ["this year"], "the year so far"),
        ("total sales last year", ["last year"], "the last calendar year"),
        # "the quarter before the last one" is not the third quarter.
        (
            "how much did we sell in the quarter before the last one?",
            ["Q3"],
            "the quarter before the latest full one",
        ),
        (
            "sales two months ago",
            ["month before last"],
            "the month before the latest full one",
        ),
    ],
)
def test_a_sales_question_in_any_words_gets_its_period(
    typed: str, periods: list[str], period: str | None
) -> None:
    period = period or periods[0]
    asked = f"What were fulfilled sales in {period}?"
    assert ask(typed, says("sales", periods=periods)) == ("report", asked)
    assert route(asked, PROFILE, REFERENCE).intent is not None


@pytest.mark.parametrize(
    ("typed", "periods"),
    [
        ("second quarter revenue", ["Q1"]),  # another quarter than the one written
        ("march sales", ["April"]),
        ("march sales", ["Q2"]),
        ("march sales", ["Q1"]),
        ("sales in 2025", ["last quarter"]),
        ("sales in 2025", ["2024"]),
        ("sales in 2024 and 2025", ["Q1 2025"]),
        ("how much did we sell?", []),
        ("how much did we sell?", ["2024"]),
        ("how much did we sell?", ["quarter before last"]),
        ("sales on 5 march", ["March"]),
        ("sales on march 24", ["March 2024"]),
        ("sales in March last year", ["March"]),
        ("sales in ramadan 2026", ["Ramadan 2026"]),
        ("sales in January, March and June 2026", ["January 2026", "March 2026", "June 2026"]),
        ("sales march", [3, True]),
        ("sales march", "March"),
    ],
)
def test_an_uncertain_period_is_asked_for_and_never_guessed(typed: str, periods: Any) -> None:
    handler, asked = ask(typed, says("sales", periods=periods))
    assert (handler, asked) == ("report", typed)
    decision = route(asked, PROFILE, REFERENCE)
    assert decision.intent is None
    assert decision.kind in ("clarify", "unsupported")


@pytest.mark.parametrize(
    ("typed", "fields", "asked"),
    [
        (
            "which was better, the first quarter of 2026 or the third quarter of 2025?",
            {"want": "compare", "periods": ["Q1 2026", "Q3 2025"]},
            "What were fulfilled sales in Q1 2026 compared with Q3 2025?",
        ),
        (
            "how were sales last quarter versus the same quarter last year",
            {"want": "compare", "periods": ["last quarter", "same quarter last year"]},
            "What were fulfilled sales in the latest full quarter compared with the same period "
            "a year earlier?",
        ),
        (
            "did sales grow in Q2 2026 compared to the quarter before",
            {"want": "compare", "periods": ["Q2 2026", "Q1 2026"]},
            "What were fulfilled sales in Q2 2026 compared with Q1 2026?",
        ),
        (
            "sales in may 2025 and july 2025",
            {"periods": ["May 2025", "July 2025"]},
            "What were fulfilled sales in May 2025 compared with July 2025?",
        ),
        (
            "what was the average order value in Q1 2026?",
            {"want": "average", "periods": ["Q1 2026"]},
            "What was the average order value in Q1 2026?",
        ),
        (
            "we sold 90 million in Q1 2026, right?",
            {"want": "check", "periods": ["Q1 2026"], "claim": "90 million"},
            "Were fulfilled sales 90 million in Q1 2026?",
        ),
        (
            "is it true that gross sales were 33.3m in june 2026",
            {"want": "check", "periods": ["June 2026"], "claim": "33.3 million"},
            "Were gross fulfilled sales 33.3 million in June 2026?",
        ),
        (
            "my colleuge says we made like 100 milion in Q2 2026 with tax included, is he right",
            {"want": "check", "periods": ["Q2 2026"], "claim": "100 milion"},
            "Were gross fulfilled sales 100 million in Q2 2026?",
        ),
        (
            "we got 291 orders in Q1 2026 right?",
            {"want": "check", "periods": ["Q1 2026"], "claim": "291"},
            "Were there 291 fulfilled orders in Q1 2026?",
        ),
    ],
)
def test_comparisons_averages_and_stated_amounts_have_fixed_questions(
    typed: str, fields: dict[str, Any], asked: str
) -> None:
    assert ask(typed, says("sales", **fields)) == ("report", asked)
    decision = route(asked, PROFILE, REFERENCE)
    assert decision.kind == "sales_report"
    assert decision.form == fields.get("want", "compare")
    assert (decision.compared is not None) == (decision.form == "compare")
    assert (decision.claim is not None) == (decision.form == "check")


def test_sales_with_the_average_order_get_the_average_which_gives_both() -> None:
    typed = "I want to know the sales in Q2 2026, and the average order value in the same quarter"
    fields: dict[str, Any] = {"want": "total", "periods": ["Q2 2026"]}
    asked = "What was the average order value in Q2 2026?"
    assert ask(typed, says("sales", **fields)) == ("report", asked)
    assert route(asked, PROFILE, REFERENCE).form == "average"
    # The model may split it in two parts instead: one answer still gives both.
    parts = ["What were total sales in Q2 2026?", "What was the average order value in Q2 2026?"]
    fields = {"want": "other", "periods": ["Q2 2026"], "parts": parts}
    assert ask(typed, says("sales", **fields)) == ("report", asked)
    # Or call it a comparison, with one period.
    fields = {"want": "compare", "periods": ["Q2 2026"]}
    assert ask(typed, says("sales", **fields)) == ("report", asked)


@pytest.mark.parametrize(
    ("typed", "fields"),
    [
        ("which quarter was better, Q1 2026 or that one", {"periods": ["Q1 2026"]}),
        # A year that the employee did not write and no word that leads to it.
        ("did we do better in Q1 2026 than in Q3", {"periods": ["Q1 2026", "Q3 2025"]}),
        ("was Q1 2026 better than Q1 2026", {"periods": ["Q1 2026", "Q1 2026"]}),
    ],
)
def test_an_uncertain_comparison_is_never_one_total(typed: str, fields: dict[str, Any]) -> None:
    assert ask(typed, says("sales", want="compare", **fields)) == ("clarify", typed)


def test_a_split_or_ranking_is_never_answered_with_a_total() -> None:
    for typed in (
        "did money from selling go up in the second quarter of 2026",
        "how many holidays did we sell in Q1 2026?",
    ):
        assert ask(typed, says("sales", periods=["Q2 2026"], want="other")) == ("clarify", typed)
    # Units of a product, even if the model takes them for a total.
    typed = "how many holidays did we sell in Q1 2026?"
    assert ask(typed, says("sales", periods=["Q1 2026"])) == ("clarify", typed)
    # The report itself refuses what the fixed rules know.
    typed = "sales by region in the first quarter of 2026"
    assert ask(typed, says("sales", periods=["Q1 2026"])) == ("report", typed)


def test_an_amount_that_is_not_in_the_question_is_not_confirmed() -> None:
    typed = "we sold 90 million in Q1 2026, right?"
    reading = says("sales", want="check", periods=["Q1 2026"], claim="80 million")
    assert ask(typed, reading) == ("report", typed)  # the plain figures for Q1 2026


@pytest.mark.parametrize(
    ("typed", "fields", "asked"),
    [
        ("and the one after it?", {"periods": ["Q2 2026"]}, "in Q2 2026?"),
        ("and in may?", {"periods": ["May"]}, "in May 2026?"),
        (
            "compare it with the quarter before",
            {"periods": ["Q1 2026", "Q4 2025"], "want": "compare"},
            "in Q1 2026 compared with Q4 2025?",
        ),
    ],
)
def test_a_follow_up_continues_the_earlier_question(
    typed: str, fields: dict[str, Any], asked: str
) -> None:
    earlier = "What were fulfilled sales in Q1 2026?"
    reading = says("sales", "What were total sales in Q2 2026?", follow_up=True, **fields)
    assert ask(typed, reading, earlier) == ("report", f"What were fulfilled sales {asked}")
    # Not without the earlier question, and not years away from it.
    assert "2026" not in ask(typed, reading)[1]
    far = says("sales", follow_up=True, periods=["Q2 2022"])
    assert ask("and that other one?", far, earlier)[1] == "and that other one?"


@pytest.mark.parametrize(
    ("earlier", "typed", "period"),
    [
        ("What were fulfilled sales in June 2026?", "and the month before?", "May 2026"),
        ("What were fulfilled sales in January 2026?", "the previous one", "December 2025"),
        ("net sales in Q4 2025", "and the next quarter", "Q1 2026"),
        ("What were fulfilled sales in 2025?", "and the year before", "2024"),
    ],
)
def test_the_period_beside_the_earlier_one_is_counted_by_rule(
    earlier: str, typed: str, period: str
) -> None:
    wrong = says("sales", follow_up=True, periods=["last month"])
    assert ask(typed, wrong, earlier) == ("report", f"What were fulfilled sales in {period}?")


def test_a_document_or_general_follow_up_gets_the_whole_question() -> None:
    earlier = "How long is sick leave in Egypt?"
    whole = "How long is sick leave in the UAE?"
    reading = says("documents", whole, follow_up=True)
    assert ask("and in the uae?", reading, earlier) == ("documents", whole)
    earlier = "who won the world cup in 2022"
    whole = "Who won the world cup in 2018?"
    reading = says("general", whole, follow_up=True)
    assert ask("and in 2018?", reading, earlier) == ("general", whole)
    # A number from nowhere: the typed words are used.
    reading = says("general", "Who won the world cup in 2014?", follow_up=True)
    assert ask("and in 2018?", reading, earlier) == ("general", "and in 2018?")


def test_the_model_sees_the_last_earlier_questions_and_nothing_else() -> None:
    model = FakeModelClient({"understand": [says("general", "hello")]})
    read_question(model, "and now?", ["one", "two", "three", "four"])
    ((_, messages),) = model.calls
    sent = messages[-1]["content"]
    assert "- two\n- three\n- four\n\nMessage: and now?" in sent
    assert "one" not in sent


def test_two_questions_in_one_message_are_asked_one_after_the_other() -> None:
    typed = "how many days off do i get, and what were sales in march 2026?"
    parts = ["How many days of annual leave do I get?", "What were sales in March 2026?"]
    first = says("documents", parts[0])
    model = FakeModelClient({"understand": [says("documents", parts=parts), first]})
    read = _read(model, typed, False)
    chosen, asked, _ = _choose(typed, read, None)
    assert (chosen.route, asked, read.rest) == ("documents", parts[0], (parts[1],))


@pytest.mark.parametrize(
    "parts",
    [
        ["How many days of leave do I get?", "What were sales in March?"],  # lost the year
        ["How many days of leave do I get?", "What were sales in March 2026 and May 2025?"],
        ["What were sales in March 2026?"],
        ["What were sales in March 2026?"] * 2,
        ["a 2026", "b", "c", "d"],
        "What were sales in March 2026?",
    ],
)
def test_parts_that_change_the_message_are_dropped(parts: Any) -> None:
    typed = "how many days off do i get, and what were sales in march 2026?"
    model = FakeModelClient({"understand": [says("documents", parts=parts)]})
    assert _read(model, typed, False).rest == ()


@pytest.mark.parametrize(
    ("typed", "about", "handler"),
    [
        ("write me a polite email to a colleague", "general", "general"),
        ("draft a letter to a supplier saying we will pay late", "documents", "general"),
        ("write an email about our leave policy", "general", "documents"),
        ("write an email with the Q1 2026 sales", "general", "report"),
    ],
)
def test_a_text_to_write_is_not_a_question_about_colleagues(
    typed: str, about: str, handler: str
) -> None:
    assert ask(typed, says(about, typed))[0] == handler


def test_informal_words_reach_the_documents_in_the_usual_words() -> None:
    usual = "How many days of annual leave do employees get?"
    typed = "how many days off do i get every year"
    assert ask(typed, says("documents", usual)) == ("documents", usual)
    # Words the rules know are searched as typed.
    typed = "what is our annual leave policy"
    assert ask(typed, says("documents", usual)) == ("documents", typed)


@pytest.mark.parametrize(
    "changed",
    ["Can I work from home 2 days a week?", "Can I not work from home?", "", "x" * 5000],
)
def test_a_rewording_that_changes_the_question_is_dropped(changed: str) -> None:
    typed = "can i work from home"
    assert ask(typed, says("documents", changed)) == ("documents", typed)


@pytest.mark.parametrize(
    ("typed", "about", "handler"),
    [
        ("Why did collections lag revenue in Q1 2026?", "sales", "documents"),
        ("When do our contracts expire?", "documents", "legal"),
        ("what is our annual leave policy", "general", "documents"),
        ("what is our annual leave policy", "unclear", "documents"),
        ("How many days are in February 2026?", "general", "general"),
        ("who won the world cup in 2022", "general", "general"),
        ("that thing from before", "unclear", "clarify"),
    ],
)
def test_the_rules_keep_what_they_know_better(typed: str, about: str, handler: str) -> None:
    assert ask(typed, says(about, typed)) == (handler, typed)


@pytest.mark.parametrize(
    "typed",
    [
        "hello",
        "What is a contract?",
        "What were fulfilled sales in Q1 2026?",
        "What were NileTech's net (tax-exclusive) fulfilled sales for Q1 2026, in USD?",
        "Hi, total net sales for February 2026 please",
    ],
)
def test_a_plain_question_needs_no_model_call(typed: str) -> None:
    assert is_settled(typed)
    model = FakeModelClient()
    read = _read(model, typed, False)
    assert (read.english, read.reading, read.rest) == (typed, None, ())
    assert model.calls == []


@pytest.mark.parametrize(
    "typed",
    [
        "net sales in first quarter",
        "what is our leave policy",
        "sales in Q1 2026 except the biggest order",
        "July and September 2025 sales",
        "how many holidays did we sell in Q1 2026?",
    ],
)
def test_other_questions_are_read(typed: str) -> None:
    assert not is_settled(typed)


@pytest.mark.parametrize("output", ["{}", "no json", '{"about": "payroll"}', '["sales"]'])
def test_an_unusable_reading_leaves_the_rules_alone(output: str) -> None:
    with pytest.raises(MalformedOutput):
        parse_reading("net sales", output)
    model = FakeModelClient({"understand": [output]})
    assert read_question(model, "what is our leave policy") is None
    assert ask("what is our leave policy", output) == ("documents", "what is our leave policy")


def test_a_model_failure_leaves_the_rules_alone(monkeypatch: pytest.MonkeyPatch) -> None:
    model = FakeModelClient()

    def down(*_: object, **__: object) -> None:
        raise GatewayUnavailable("down")

    monkeypatch.setattr(model, "chat", down)
    assert read_question(model, "what is our leave policy") is None


def test_a_disabled_handler_stays_disabled() -> None:
    reading = Reading("sales", None, "What were fulfilled sales in Q1 2026?")
    chosen, _, _ = _choose("what came in", _Read("what came in", reading), frozenset({"documents"}))
    assert chosen.route != "report"


@pytest.mark.parametrize(
    ("phrase", "label"),
    [
        ("the latest full quarter", "Q2 2026"),
        ("the latest full month", "June 2026"),
        ("the most recent Q1", "Q1 2026"),
        ("the most recent Q4", "Q4 2025"),
        ("the most recent March", "March 2026"),
        ("the most recent December", "December 2025"),
        ("the quarter before the latest full one", "Q1 2026"),
        ("the month before the latest full one", "May 2026"),
        ("the year so far", "January to June 2026"),
        ("the last calendar year", "2025"),
        ("the most recent January to June", "January to June 2026"),
        ("the most recent July to December", "July to December 2025"),
    ],
)
def test_a_period_without_a_year_is_the_latest_in_the_data(phrase: str, label: str) -> None:
    question = f"What were fulfilled sales in {phrase}?"
    decision = route(question, PROFILE, REFERENCE)
    assert decision.intent is not None
    assert decision.intent.period.label == label
    assert route(question, PROFILE).kind == "clarify"  # only with a reference date


def test_an_unfinished_month_or_quarter_is_not_the_latest() -> None:
    middle = date(2026, 5, 10)
    quarter = relative_period("the latest full quarter", middle)
    month = relative_period("the latest full month", middle)
    assert quarter and quarter.label == "Q1 2026"
    assert month and month.label == "April 2026"
    january = relative_period("the latest full month", date(2026, 1, 5))
    assert january and january.label == "December 2025"


@pytest.mark.parametrize(
    ("question", "labels"),
    [
        ("sales in the last quarter of 2026", {"Q4 2026"}),
        ("give me q 2 2026 turnover", {"Q2 2026"}),
        ("sales between July and September 2025", {"July 2025", "September 2025"}),
        ("Jan, Feb and March 2026 sales", {"January 2026", "February 2026", "March 2026"}),
        ("sales from Q1 to Q2 2026", {"Q1 2026", "Q2 2026"}),
        ("first and second quarter of 2026", {"Q1 2026", "Q2 2026"}),
    ],
)
def test_joined_periods_are_all_found(question: str, labels: set[str]) -> None:
    assert {p.label for p in extract_periods(question)} == labels


def test_an_arabic_message_with_two_questions_asks_the_second_in_arabic() -> None:
    typed = "كام يوم أجازة ليا، وكام بعنا في مارس ٢٠٢٦؟"
    english = "How many days of leave do I get, and what were sales in March 2026?"
    parts = ["How many days of leave do I get?", "What were sales in March 2026?"]
    second = "كم كانت المبيعات في مارس 2026؟"
    model = FakeModelClient(
        {
            "translate": [json.dumps({"english": english}), json.dumps({"arabic": [second]})],
            "understand": [says("documents", parts=parts), says("documents", parts[0])],
        }
    )
    read = _read(model, typed, True)
    assert (read.english, read.rest) == (parts[0], (second,))


def test_an_arabic_message_stays_whole_when_its_other_part_cannot_be_translated() -> None:
    typed = "كام يوم أجازة ليا، وكام بعنا في مارس ٢٠٢٦؟"
    english = "How many days of leave do I get, and what were sales in March 2026?"
    parts = ["How many days of leave do I get?", "What were sales in March 2026?"]
    wrong = json.dumps({"arabic": ["كم كانت المبيعات في مايو 2026؟"]})  # another month
    model = FakeModelClient(
        {
            "translate": [json.dumps({"english": english}), wrong, wrong],
            "understand": [says("documents", parts=parts)],
        }
    )
    read = _read(model, typed, True)
    assert (read.english, read.rest) == (english, ())


@pytest.mark.parametrize("typed", ["and in Q1 2026?", "what about march?", "and the first half?"])
def test_a_quarter_or_month_after_a_policy_question_is_asked_about(typed: str) -> None:
    earlier = "How many days off do I get in Egypt?"
    reading = says("documents", f"How many days of annual leave do I get {typed}", follow_up=True)
    assert ask(typed, reading, earlier)[0] == "clarify"


@pytest.mark.parametrize(
    "typed", ["sales in Q1 2026 in euros", "Q1 2026 sales in \u00a3", "q1 2026 in dirhams"]
)
def test_another_currency_is_refused_not_answered_in_dollars(typed: str) -> None:
    reading = says("sales", periods=["Q1 2026"], want="total")
    # Not the fixed dollar question: the report's own rules then refuse the currency.
    assert ask(typed, reading) == ("report", typed)
    assert unsupported_reason(typed) == "currency"


# -- round 4 -----------------------------------------------------------------------------


def test_over_an_amount_is_a_limit_and_a_region_is_refused() -> None:
    over = says("sales", "Were sales over 5 million in July 2024?", want="check")
    over = over.replace('"claim": null', '"claim": "5 milion"')
    over = over.replace('"periods": []', '"periods": ["July 2024"]')
    # Without a place, the limit is read as one.
    assert ask("were we over 5 milion in july 24 or not", over) == (
        "report",
        "Were fulfilled sales over 5 million in July 2024?",
    )
    # With one region, the report must not answer with the company total.
    _, asked = ask("was EMEA over 5 milion in july 24 or not", over)
    assert asked != "Were fulfilled sales over 5 million in July 2024?"
    assert route(asked, PROFILE, REFERENCE).kind == "unsupported"


@pytest.mark.parametrize(
    "typed",
    [
        "how did gulf do in Q2 2026",
        "sales in egypt in q1 2026",
        "Q1 2026 sales for the dubai office",
    ],
)
def test_a_place_is_a_grain_the_report_does_not_have(typed: str) -> None:
    assert unsupported_reason(typed) == "grain"


def test_all_regions_together_is_the_company_total() -> None:
    assert unsupported_reason("total for the whole of last year, all regions together") is None
    assert unsupported_reason("sales across all regions in 2025") is None


def test_a_reworded_question_that_lost_a_guessed_number_keeps_the_typed_one() -> None:
    typed = "whats the min pasword lenght again, 12?"
    output = says("documents", "What is the minimum password length?")
    reading = parse_reading(typed, output)
    assert reading.question is not None
    assert reading.question.startswith("What is the minimum password length?")
    assert "12" in reading.question
    # Something added is still refused.
    added = says("documents", "Is the minimum password length 14 or 12?")
    assert parse_reading(typed, added).question is None


@pytest.mark.parametrize(
    ("typed", "periods", "question"),
    [
        (
            "avg order size in q3 last yr",
            ["Q3 last year"],
            "What was the average order value in Q3 of the last calendar year?",
        ),
        (
            "2nd half of last yr vs first half of last yr, how much did it grow",
            ["second half of last year", "first half of last year"],
            None,
        ),
        (
            "march this year net sales",
            ["March this year"],
            "in March of this calendar year",
        ),
    ],
)
def test_a_part_of_last_or_this_year_is_read_as_that_calendar_year(
    typed: str, periods: list[str], question: str | None
) -> None:
    want = "average" if "avg" in typed else "compare" if "vs" in typed else "total"
    output = says("sales", typed, periods=periods, want=want)
    handler, asked = ask(typed, output)
    assert handler == "report"
    if question:
        assert question in asked
    else:
        assert "the second half of the last calendar year" in asked
        assert "the first half of the last calendar year" in asked


def test_part_of_year_resolves_against_the_data_reference_date() -> None:
    q3 = relative_period("Q3 of the last calendar year", REFERENCE)
    h1 = relative_period("the first half of this calendar year", REFERENCE)
    assert q3 is not None and (q3.start, q3.end) == (date(2025, 7, 1), date(2025, 9, 30))
    assert h1 is not None and (h1.start, h1.end) == (date(2026, 1, 1), date(2026, 6, 30))


def test_a_year_the_model_added_is_not_taken() -> None:
    output = says("sales", "q3", periods=["Q3 last year"], want="total")
    _, asked = ask("sales in q3", output)
    assert "last calendar year" not in asked


def test_the_one_before_a_part_of_last_year_steps_back() -> None:
    earlier = "avg order size in q3 last yr"
    output = says("sales", "", periods=["Q2 last year"], want="average", follow_up=True)
    handler, asked = ask("and the one before?", output, earlier)
    assert (handler, asked) == (
        "report",
        "What was the average order value in Q2 of the last calendar year?",
    )


def test_what_the_company_offers_is_not_a_code_question() -> None:
    typed = "do you guys do cloud migration and also mobile apps?"
    handler, _ = ask(typed, says("code", "Does the company offer cloud migration and mobile apps?"))
    assert handler == "documents"


def test_a_code_reading_with_code_words_stays_code() -> None:
    typed = "which function handles the login refresh"
    handler, _ = ask(typed, says("code", "Which function handles the login refresh?"))
    assert handler == "code"


def test_the_reading_is_searched_when_another_word_already_chose_documents() -> None:
    typed = "how long b4 the system kicks me out if im idle — 1 hr?"
    output = says("documents", "Is the session timeout 1 hour if I am idle?")
    handler, asked = ask(typed, output)
    assert handler == "documents"
    assert asked.startswith("Is the session timeout 1 hour if I am idle?")


# -- "was nov 25 our best month ever?": the report cannot rank months --------------------

BEST = "was nov 25 our best month ever?"
UNRANKED = "Was November 2025 the best month for fulfilled sales?"


@pytest.mark.parametrize(
    "fields",
    [
        {"want": "other", "periods": ["November 2025"]},
        {"want": "total", "periods": []},
        {"want": "total", "periods": None},
        {"want": None, "periods": None},
        # What the live model said on 2026-12-05.
        {"want": "check", "periods": ["November 2025"], "claim": "best month ever"},
    ],
)
def test_a_named_best_month_reaches_sales_whatever_the_model_wants(fields: dict[str, Any]) -> None:
    assert ask(BEST, says("sales", "Was November 2025 our best month ever?", **fields)) == (
        "report",
        UNRANKED,
    )
    decision = route(UNRANKED, PROFILE, REFERENCE)
    assert (decision.kind, decision.form) == ("sales_report", "unranked")
    assert decision.intent is not None and decision.intent.period.label == "November 2025"


def test_the_best_month_rule_reads_the_named_month_only() -> None:
    other = says("sales", periods=["November 2025"], want="other")
    assert ask("was november our best month?", other)[1] == (
        "Was the most recent November the best month for fulfilled sales?"
    )
    assert ask("was march '26 our record month", other)[1] == (
        "Was March 2026 the best month for fulfilled sales?"
    )
    # No month, a customer, a day or a stated amount: not this question.
    assert "best month for" not in ask("what was our best month ever?", other)[1]
    customer = "who was our best customer in nov 2025?"
    assert ask(customer, other) != (
        "report",
        "Was November 2025 the best month for fulfilled sales?",
    )
    assert "best month for" not in ask("was nov 25th our best month?", other)[1]
    check = says("sales", periods=["November 2025"], want="check", claim="30 million")
    assert ask("was nov 25 our best month ever at 30 million?", check)[1] == (
        "Were fulfilled sales 30 million in November 2025?"
    )
    # The model cannot ask it itself.
    assert ask(BEST, says("sales", periods=["November 2025"], want="unranked"))[1] != UNRANKED


def test_a_best_quarter_is_not_answered_as_a_month() -> None:
    assert route("Was Q4 2025 the best month for fulfilled sales?", PROFILE, REFERENCE).kind == (
        "unsupported"
    )
