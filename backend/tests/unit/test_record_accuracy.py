"""Safety regressions using invented records and varied reporting intervals."""

from datetime import date
from typing import Any

import pytest

from app.chat.routing import route_chat
from app.chat.translation import check_translation
from app.chat.understanding import Reading
from app.documents import record_facts
from app.documents.answers import _check_sentence, unsupported_number
from app.reporting.snapshot import fiscal_total


def passage(title: str, body: str) -> dict[str, Any]:
    return {
        "title": title,
        "dataset_bound": True,
        "span_text": body,
        "source_id": "s1",
        "heading_path": [],
        "prefix": "",
        "char_start": 0,
    }


@pytest.mark.parametrize(
    ("question", "title", "body", "expected"),
    [
        (
            "Which SKU sold most in the Blue Sea family?",
            "[test] Blue Sea family fulfilled sales",
            "USD 70,000.00. Largest SKU SEA-98 with USD 12,345.00.",
            "SEA-98",
        ),
        (
            "What was the budget allocated for Engineering in FY2031?",
            "[test] Engineering budget and spend FY2031",
            "Allocated budget USD 4,321.00. Approved expenses USD 123.00.",
            "4,321",
        ),
        (
            "Which working day do the accounts close after month end?",
            "Month-end checklist",
            "The books close on **business day 3 (BD3)** after month end. Cut off at midnight.",
            "BD3",
        ),
    ],
)
def test_fields_must_be_quoted_from_the_matching_record(
    question: str, title: str, body: str, expected: str
) -> None:
    assert route_chat(question, None, Reading("sales", None)).route == "documents"
    p = passage(title, body)
    (draft,) = record_facts.draft(question, [p])
    assert expected in draft["text"]
    checked = _check_sentence(draft, {"s1": p}, question, [])
    assert isinstance(checked, dict), checked
    assert not record_facts.problem(question, [checked], [p])
    assert record_facts.problem(question, [{**checked, "text": "An unrelated fact."}], [p])
    assert record_facts.problem(question, [checked], [])


def test_ambiguous_and_scoped_rankings_do_not_publish_a_global_winner() -> None:
    question = "Which SKU sold the most in the River family?"
    a = passage("[data] River family fulfilled sales", "Largest SKU R-2 with USD 20.00.")
    b = {**a, "source_id": "s2", "span_text": "Largest SKU R-3 with USD 60.00."}
    assert not record_facts.draft(question, [a, b])
    assert not record_facts.draft(question + " In Q3?", [a])
    assert not record_facts.draft(question.replace("River", "Lake"), [a])
    assert not record_facts.draft(question.replace("most", "least"), [a])
    assert not record_facts.draft(question.replace("?", " in Europe?"), [a])
    assert not record_facts.draft(question, [{**a, "dataset_bound": False}])


def test_templates_cannot_escape_as_partial_answers() -> None:
    assert record_facts.problem(
        "Why?", [{"text": "An outage."}, {"text": "Fixed after <action>."}], []
    )


def test_day_question_cannot_turn_into_a_leading_question() -> None:
    original = "في أنهي يوم شغل بعد آخر الشهر؟"
    assert (
        check_translation(original, "Is it the last day of the month?") == "question_type_changed"
    )
    assert not check_translation(original, "Which business day after month end?")


def test_numeric_equivalence_and_punctuation() -> None:
    p = passage("Limits", "In 2031, the timeout is 7s and the cap is 60000.00.")
    assert not unsupported_number(
        "In 2031 the timeout is 7 seconds, cap 60,000.", p, p["span_text"], ""
    )
    assert unsupported_number("The timeout is 8s.", p, p["span_text"], "") == "8"
    assert unsupported_number("The cap is 60000.01.", p, p["span_text"], "") == "60000.01"


def test_mismatched_or_incomplete_fiscal_spans_are_refused() -> None:
    for scope in (
        "July 2022 to June 2022",
        "July 2021 to May 2022",
        "April 2023 to March 2024",
        "July 2021 to June 2022 by product",
    ):
        assert (
            fiscal_total(
                "Fulfilled sales for FY2022, " + scope, date(2020, 1, 1), date(2024, 12, 31)
            )
            is None
        )


def test_a_related_deadline_and_a_reply_template_do_not_displace_evidence() -> None:
    from app.documents.answers import significant_terms
    from app.documents.ranking import Candidate, rank

    cases = [
        (
            "Which business day do the accounts close after month end?",
            "Month-end checklist",
            "Cut off accounts at the end of the last business day of the month.",
            "The books close on business day 7 after month end.",
        ),
        (
            "What usually causes delays in approvals?",
            "Approval delays",
            "Reply to customer: delays in approvals due to <cause>.",
            "The most common cause of delays is an expired signature.",
        ),
    ]
    for question, title, other, evidence in cases:
        candidates = [
            Candidate("a", title, other, False, 0.82),
            Candidate("a", title, evidence, False, 0.75),
        ]
        assert rank(question, candidates, significant_terms)[0] == 1
