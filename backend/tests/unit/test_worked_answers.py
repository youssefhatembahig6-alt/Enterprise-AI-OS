"""Worked-out sentences in document answers (the final hard test's calculation cases): the
model states a calculation, fixed rules redo it from the quote and the question. Synthetic
text modelled on the NileTech department documents."""

from __future__ import annotations

import json
from datetime import date, datetime, time
from types import SimpleNamespace
from typing import Any

import pytest

from app.documents import answers as am
from app.documents import worked as wk
from app.documents.answers import DocumentAnswerWorkflow, answer_messages, parse_answer
from app.reporting.model_client import CheckResult
from app.reporting.prompts import MalformedOutput

CLOSE = (
    "The books close on **business day 5 (BD5)** after month end. Business days are\n"
    "Sunday\u2013Thursday."
)
RELEASE = "Releases run Sunday to Thursday, 10:00\u201315:00 Cairo time. No releases on Fridays."
BUDGET = "- Budget: **USD 1.8 million** for the first 18 months (lease, fit-out and 12 hires)."
FREE = "- Free months count as discount: one free month on a 12-month term is 8.3%."
TABLE = (
    "| Up to 10% | The account executive |\n"
    "| Above 10% up to 20% | The **Regional Sales Director** |\n"
    "| Above 20% up to 30% | VP Sales **and** the CFO |"
)

Q_CLOSE = "December 2026 ends on Thursday the 31st. On which calendar date must the books close?"
Q_RELEASE = "Can we release invoice-sync on Friday 11 December 2026 at 14:00?"
Q_BUDGET = "What is the average monthly spend of the approved Riyadh budget?"
Q_FREE = "A 12-month order has a 12% discount and one free month. Who must approve it?"


def calc(op: str, args: list[str], result: str) -> dict[str, Any]:
    return {"op": op, "args": args, "result": result}


BD5 = calc("business_day", ["31 December 2026", "5", "Sunday-Thursday"], "7 January 2027")
SLOT = calc(
    "next_allowed",
    ["Friday 11 December 2026 14:00", "Sunday-Thursday", "10:00-15:00"],
    "Sunday 13 December 2026 10:00",
)
MONTHLY = calc("divide", ["USD 1.8 million", "18"], "100,000")
EFFECTIVE = calc("add", ["12%", "8.3%"], "20.3%")


# -- the calculations themselves ------------------------------------------------------------


def test_the_nth_business_day_counts_only_the_working_days_after_the_date() -> None:
    sun_thu = wk.weekdays("Sunday-Thursday")
    assert wk.nth_business_day(date(2026, 12, 31), 1, sun_thu) == date(2027, 1, 3)
    assert wk.nth_business_day(date(2026, 12, 31), 5, sun_thu) == date(2027, 1, 7)
    assert wk.weekdays("Mon to Fri") == frozenset({0, 1, 2, 3, 4})


@pytest.mark.parametrize(
    ("at", "slot"),
    [
        (datetime(2026, 12, 11, 14, 0), datetime(2026, 12, 13, 10, 0)),  # Friday -> Sunday
        (datetime(2026, 12, 10, 16, 0), datetime(2026, 12, 13, 10, 0)),  # Thu after the window
        (datetime(2026, 12, 10, 9, 0), datetime(2026, 12, 10, 10, 0)),  # Thu before it
        (datetime(2026, 12, 10, 11, 30), datetime(2026, 12, 10, 11, 30)),  # inside it
    ],
)
def test_the_next_allowed_slot(at: datetime, slot: datetime) -> None:
    span = (time(10, 0), time(15, 0))
    assert wk.next_allowed(at, wk.weekdays("Sunday-Thursday"), span) == slot


@pytest.mark.parametrize(
    ("given", "text_", "quote", "question", "result"),
    [
        (
            BD5,
            "The books must close by BD5, Thursday 7 January 2027.",
            CLOSE,
            Q_CLOSE,
            "2027-01-07",
        ),
        (
            SLOT,
            "No. The next allowed slot is Sunday 13 December 2026 at 10:00.",
            RELEASE,
            Q_RELEASE,
            "2026-12-13T10:00:00",
        ),
        (
            MONTHLY,
            "USD 1.8 million over 18 months is on average USD 100,000 a month.",
            BUDGET,
            Q_BUDGET,
            "100000",
        ),
        (
            EFFECTIVE,
            "With one free month (8.3%), the 12% discount is 20.3% in effect.",
            FREE,
            Q_FREE,
            "20.3%",
        ),
    ],
)
def test_a_calculation_from_the_quote_and_the_question_is_redone_and_kept(
    given: dict[str, Any], text_: str, quote: str, question: str, result: str
) -> None:
    done, said = wk.check(given, text_, quote, question)
    assert done.public()["result"] == result
    assert said == text_  # the model's own sentence, which shows its working


@pytest.mark.parametrize(
    ("given", "text_", "quote", "question", "why"),
    [
        # An argument from nowhere.
        (calc("add", ["15%", "8.3%"], "23.3%"), "15% and 8.3% is 23.3%.", FREE, Q_FREE, "neither"),
        (
            calc("business_day", ["31 December 2026", "5", "Monday-Friday"], "7 January 2027"),
            "BD5 is 7 January 2027.",
            CLOSE,
            Q_CLOSE,
            "business days",
        ),
        (
            calc("business_day", ["30 December 2026", "5", "Sunday-Thursday"], "6 January 2027"),
            "BD5 is 6 January 2027.",
            CLOSE,
            Q_CLOSE,
            "neither the question",
        ),
        # Grounded number, wrong meaning: the 12 is hires, not months.
        (
            calc("divide", ["USD 1.8 million", "12"], "150,000"),
            "USD 1.8 million over 12 is USD 150,000.",
            BUDGET,
            Q_BUDGET,
            "counts hire",
        ),
        # A share of an amount must show its working in the model's own words: what the
        # amounts count is its reading, which the rules do not write for it.
        (MONTHLY, "That is USD 100,000 a month.", BUDGET, Q_BUDGET, "does not show"),
        (
            MONTHLY,
            "USD 1.8 million over 18 months is USD 100,000 a month, or 3,300 a day.",
            BUDGET,
            Q_BUDGET,
            "3300",
        ),
        (
            calc("divide", ["USD 1.8 million", "18"], "90,000"),
            "USD 1.8 million over 18 months is USD 90,000 a month.",
            BUDGET,
            Q_BUDGET,
            "not 90,000",
        ),
    ],
)
def test_a_calculation_that_does_not_hold_is_refused_with_why(
    given: dict[str, Any], text_: str, quote: str, question: str, why: str
) -> None:
    with pytest.raises(wk.NotWorked, match=why):
        wk.check(given, text_, quote, question)


BD5_STATED = (
    "Business day 5 after 31 December 2026, counting Sunday\u2013Thursday as business days, "
    "is Thursday 7 January 2027."
)


@pytest.mark.parametrize(
    ("given", "text_", "quote", "question", "stated"),
    [
        # A wrong result: the rules' own sentence, with the right one.
        (
            calc("business_day", ["31 December 2026", "5", "Sunday-Thursday"], "6 January 2027"),
            "BD5 is 6 January 2027.",
            CLOSE,
            Q_CLOSE,
            BD5_STATED,
        ),
        (
            calc("add", ["12%", "8.3%"], "21%"),
            "It is 21% in effect.",
            FREE,
            Q_FREE,
            "12% plus 8.3% is 20.3%.",
        ),
        # The right result but not shown in full.
        (
            SLOT,
            "The next slot is Sunday at 10:00.",
            RELEASE,
            Q_RELEASE,
            "Friday 11 December 2026 at 14:00 is not allowed; the next allowed time is "
            "Sunday 13 December 2026 at 10:00 (Sunday\u2013Thursday, 10:00\u201315:00).",
        ),
        (
            EFFECTIVE,
            "With the free month the 12% discount is 20.3% in effect.",
            FREE,
            Q_FREE,
            "12% plus 8.3% is 20.3%.",
        ),
    ],
)
def test_a_date_or_percentage_the_sentence_gets_wrong_is_written_by_the_rules(
    given: dict[str, Any], text_: str, quote: str, question: str, stated: str
) -> None:
    _, said = wk.check(given, text_, quote, question)
    assert said == stated


def test_an_allowed_time_is_said_to_be_allowed() -> None:
    inside = calc(
        "next_allowed", ["Thursday 10 December 2026 11:30", "Sunday-Thursday", "10:00-15:00"], "x"
    )
    question = "Can we release on Thursday 10 December 2026 at 11:30?"
    _, said = wk.check(inside, "?", RELEASE, question)
    assert said.startswith("Thursday 10 December 2026 at 11:30 is allowed")


def test_a_calc_must_have_the_expected_shape() -> None:
    good = {"text": "x" * 9, "cites": ["s1"], "quote": "y" * 9, "calc": MONTHLY}
    ok, parsed = parse_answer(json.dumps({"answerable": True, "sentences": [good]}))
    assert ok and parsed[0]["calc"] == MONTHLY
    plain = {"text": "x" * 9, "cites": ["s1"], "quote": "y" * 9}
    assert "calc" not in parse_answer(json.dumps({"answerable": True, "sentences": [plain]}))[1][0]
    for bad in ({"op": "sqrt", "args": ["4"], "result": "2"}, {"op": "add", "args": "1,2"}, "1+2"):
        with pytest.raises(MalformedOutput):
            parse_answer(json.dumps({"answerable": True, "sentences": [{**plain, "calc": bad}]}))


def test_the_prompt_explains_calc() -> None:
    content = answer_messages(Q_BUDGET, [source(BUDGET)], None)[1]["content"]
    assert '"calc"' in content and "business_day" in content and "next_allowed" in content


# -- in verification ------------------------------------------------------------------------


def source(span: str, sid: str = "s1", title: str = "Policy") -> dict[str, Any]:
    return {
        "source_id": sid,
        "document_id": "00000000-0000-0000-0000-00000000000" + sid[-1],
        "title": title,
        "span_text": span,
        "char_start": 0,
        "prefix": "",
        "heading_path": [],
        "version": 1,
        "generation": 1,
        "point_id": "00000000-0000-0000-0000-000000000009",
        "page": None,
        "text_sha256": "sha",
    }


def run_verify(
    question: str,
    sentences: list[dict[str, Any]],
    *sources: dict[str, Any],
    entailment: float = 0.97,
    similarity: float | None = None,
) -> tuple[list[str], list[list[tuple[str, str]]], dict[str, Any]]:
    """``verify`` then ``build_answer`` with a checker double; returns the published texts,
    the pairs sent to the checker, and the verify result."""

    sent: list[list[tuple[str, str]]] = []

    def check(pairs: list[tuple[str, str]], cancel: Any = None) -> list[CheckResult]:
        sent.append(pairs)
        return [CheckResult(entailment, 0, 0)] * len(pairs)

    stub: Any = SimpleNamespace(
        kind="documents",
        max_drafts=1,
        deps=SimpleNamespace(
            model=SimpleNamespace(check=check),
            settings=SimpleNamespace(checker_entailment_threshold=0.5),
        ),
        _stat=lambda state, key, value: None,
        _stats_for=lambda state: {},
        _status=lambda *a, **k: None,
        _token=lambda state: None,
    )
    scores = None if similarity is None else lambda _, texts: [similarity] * len(texts)
    stub._similarity = lambda state: scores
    stub._abstain = lambda code, reason: {"code": code, "reason": reason}
    stub._without_unconfirmed_verdicts = lambda *a: (
        DocumentAnswerWorkflow._without_unconfirmed_verdicts(stub, *a)
    )
    stub.citation = lambda *a: DocumentAnswerWorkflow.citation(stub, *a)
    stub.citation_fields = lambda *a: {}
    state: dict[str, Any] = {
        "question": question,
        "passages": list(sources),
        "sentences": sentences,
        "answer_attempt": 1,
    }
    result = DocumentAnswerWorkflow.verify(stub, state)  # type: ignore[arg-type]
    state.update(result)
    if result.get("answer_feedback") or result.get("terminal"):
        return [], sent, result
    answer, _ = DocumentAnswerWorkflow.build_answer(stub, state)  # type: ignore[arg-type]
    return [a["text"] for a in answer], sent, result


def _stub_for_retry() -> Any:
    stub: Any = SimpleNamespace(
        kind="documents",
        max_drafts=3,
        _stat=lambda state, key, value: None,
        _stats_for=lambda state: {},
    )
    return stub


def test_a_worked_sentence_is_published_without_the_checker_in_its_place() -> None:
    rule = "The books close on business day 5 (BD5) after month end."
    sentences: list[dict[str, Any]] = [
        {"text": rule, "cites": ["s1"], "quote": "The books close on **business day 5 (BD5)**"},
        {
            "text": "BD5 after 31 December 2026 is Thursday 7 January 2027.",
            "cites": ["s1"],
            "quote": CLOSE,
            "calc": BD5,
        },
    ]
    texts, sent, _ = run_verify(Q_CLOSE, sentences, source(CLOSE))
    assert texts == [rule, "BD5 after 31 December 2026 is Thursday 7 January 2027."]
    assert len(sent) == 1 and len(sent[0]) == 1  # only the plain sentence was checked


def test_a_worked_sentence_alone_needs_no_checker_call() -> None:
    sentence = {
        "text": "USD 1.8 million over 18 months is USD 100,000 a month.",
        "cites": ["s1"],
        "quote": BUDGET.removeprefix("- "),
        "calc": MONTHLY,
    }
    texts, sent, _ = run_verify(Q_BUDGET, [sentence], source(BUDGET, title="Riyadh brief"))
    assert texts == ["USD 1.8 million over 18 months is USD 100,000 a month."]
    assert sent == []


def test_a_wrong_date_is_published_as_the_rules_work_it_out() -> None:
    wrong = calc("business_day", ["31 December 2026", "5", "Sunday-Thursday"], "6 January 2027")
    sentence = {"text": "BD5 is 6 January 2027.", "cites": ["s1"], "quote": CLOSE, "calc": wrong}
    texts, _, _ = run_verify(Q_CLOSE, [sentence], source(CLOSE))
    assert texts == [BD5_STATED]


def test_an_ungrounded_calculation_gets_feedback() -> None:
    other = calc("business_day", ["31 December 2026", "5", "Monday-Friday"], "7 January 2027")
    sentence = {"text": "BD5 is 7 January 2027.", "cites": ["s1"], "quote": CLOSE, "calc": other}
    texts, _, result = run_verify(Q_CLOSE, [sentence], source(CLOSE))
    assert texts == []
    assert "calculation is not right" in result["answer_feedback"][0]


def test_a_worked_percentage_picks_the_table_row() -> None:
    passage = source(FREE + "\n" + TABLE, title="Sales Discount Approval Policy")
    effective = {
        "text": "With one free month (8.3%), the 12% discount is 20.3% in effect.",
        "cites": ["s1"],
        "quote": FREE.removeprefix("- "),
        "calc": EFFECTIVE,
    }
    right = {
        "text": "VP Sales and the CFO must approve it.",
        "cites": ["s1"],
        "quote": "| Above 20% up to 30% | VP Sales **and** the CFO |",
    }
    wrong = {
        **right,
        "text": "The Regional Sales Director must approve it.",
        "quote": TABLE.splitlines()[1],
    }
    texts, _, _ = run_verify(Q_FREE, [effective, right], passage)
    assert texts == [effective["text"], right["text"]]
    # The row for the bare 12% is not published once 20.3% is worked out: the rules quote
    # the row 20.3% falls in instead.
    texts, _, _ = run_verify(Q_FREE, [effective, wrong], passage)
    assert texts == [
        effective["text"],
        "Sales Discount Approval Policy: \u201cAbove 20% up to 30% \u2014 VP Sales and the CFO\u201d"
        " applies to 20.3%.",
    ]
    # Without the worked-out amount no row is picked at all.
    _, _, result = run_verify(Q_FREE, [right], passage)
    assert "other amounts" in result["answer_feedback"][0]


def test_approval_threshold_requires_discount_context_in_the_cited_source() -> None:
    question = "What is the approval policy for customer discounts?"
    quote = "Approval Threshold: 500"
    claim = {
        "text": "The approval threshold for customer discounts is USD 500.",
        "quote": quote,
        "cites": ["s1"],
    }
    expense = source(quote + "\nCurrency: USD", title="Expense Policy")
    other = source("Discounts require review.", "s2", title="Sales Discount Policy")
    published, sent, _ = run_verify(question, [claim], expense, other)
    assert not published and not sent
    valid = source(quote + "\nCurrency: USD", title="Sales Discount Policy")
    assert run_verify(question, [claim], valid)[0]
    normal = {**claim, "text": "The expense approval threshold is USD 500."}
    assert run_verify("What is the expense approval threshold?", [normal], expense)[0]


EXPENSE_SPAN = (
    "## Stated Values\n\n- Approval Threshold: 500\n- Currency: USD\n- Receipt Required Above: 25"
)
DISCOUNT_SPAN = (
    "Discounts are measured against the current price list, per order, before tax.\n\n"
    "## Approval levels\n\n| Discount | Who approves |\n|---|---|\n"
    "| Up to 10% | The account executive |\n"
    "| Above 10% up to 20% | The **Regional Sales Director** |"
)
DISCOUNT_Q = "What is the approval policy for customer discounts? Give the exact thresholds."


def _said(text: str, quote: str, *cites: str) -> dict[str, Any]:
    return {"text": text, "quote": quote, "cites": list(cites or ("s1",))}


def test_a_discount_question_is_not_answered_from_a_source_without_discounts() -> None:
    expense = source(EXPENSE_SPAN, title="Expense Policy")
    for text in (
        "Approval is required above 500.",  # no discount word in the sentence
        "Anything over USD 500 needs sign-off.",  # a paraphrase of the field
        "The threshold is 500.",  # no unit
        "Customer price reductions above 500 need approval.",
    ):
        published, sent, result = run_verify(
            DISCOUNT_Q, [_said(text, "Approval Threshold: 500")], expense
        )
        assert not published and not sent, text
        assert "does not mention" in result["answer_feedback"][0]


def test_a_shared_number_in_a_discount_source_does_not_lend_it_context() -> None:
    # Both cited; the quote is the expense line, so the expense passage is the one checked.
    expense = source(EXPENSE_SPAN, title="Expense Policy")
    discount = source(
        DISCOUNT_SPAN + "\nDeals above 500 units need a review.",
        "s2",
        title="Sales Discount Approval Policy",
    )
    claim = _said("Discounts above USD 500 need approval.", "Approval Threshold: 500", "s1", "s2")
    published, sent, _ = run_verify(DISCOUNT_Q, [claim], expense, discount)
    assert not published and not sent


def test_discount_context_in_the_passage_body_or_table_is_enough() -> None:
    discount = source(DISCOUNT_SPAN, title="Sales Approval Levels")  # no discount in the title
    row = "| Above 10% up to 20% | The **Regional Sales Director** |"
    claim = _said("A discount above 10% up to 20% is approved by the Regional Sales Director.", row)
    assert run_verify(DISCOUNT_Q, [claim], discount)[0]


def test_a_mixed_question_keeps_the_named_expense_rule() -> None:
    expense = source(EXPENSE_SPAN, title="Expense Policy")
    mixed = "What are the approval thresholds for expenses and for customer discounts?"
    named = _said("The Expense Policy approval threshold is USD 500.", "Approval Threshold: 500")
    assert run_verify(mixed, [named], expense)[0]
    unnamed = _said("Approval is required above USD 500.", "Approval Threshold: 500")
    assert not run_verify(mixed, [unnamed], expense)[0]
    # The expense control still passes unchanged.
    control = (
        "Under the Expense Policy, what is the approval threshold and when is a receipt required?"
    )
    assert run_verify(
        control, [_said("The approval threshold is USD 500.", "Approval Threshold: 500")], expense
    )[0]


def test_a_worked_discount_answer_needs_a_discount_source_too() -> None:
    expense = source(EXPENSE_SPAN, title="Expense Policy")
    claim = {
        **_said("A discount of 600 is above the threshold.", "Approval Threshold: 500"),
        "calc": {"op": "subtract", "args": ["600", "500"], "result": "100"},
    }
    refused = am._check_worked(claim, {"s1": expense}, DISCOUNT_Q)
    assert isinstance(refused, str) and "does not mention discounts" in refused


@pytest.mark.parametrize(
    "question",
    [
        "Above what amount does a price reduction for a client need sign-off?",
        "Who signs off when we cut the price for a customer by more than 500?",
        "Does giving a customer 15% off need approval above 500?",
        "What is the markdown approval limit for clients?",
    ],
)
def test_a_paraphrased_discount_question_is_not_answered_from_an_expense_field(
    question: str,
) -> None:
    expense = source(EXPENSE_SPAN, title="Expense Policy")
    claim = _said("Approval Threshold: USD 500.", "Approval Threshold: 500")
    published, sent, _ = run_verify(question, [claim], expense)
    assert not published and not sent


def test_reduced_wording_elsewhere_is_not_a_discount() -> None:
    expense = source(EXPENSE_SPAN, title="Expense Policy")
    claim = _said("Receipts are required above USD 25.", "Receipt Required Above: 25")
    question = "When is a receipt required, and does that reduce the approval workload?"
    assert run_verify(question, [claim], expense)[0]


def test_days_between_dates_from_two_cited_sources() -> None:
    from app.documents import worked as wk

    calc = {"op": "days_between", "args": ["May 3", "May 7"], "result": "4"}
    done, said = wk.check(
        calc,
        "The relay was replaced 4 days after the trip.",
        "On May 3 the chiller tripped.",
        "How many days after the trip was the relay replaced?",
        ("On May 3 the chiller tripped.", "May 7. Facilities replaced the relay."),
    )
    assert done.public() == {"op": "days_between", "result": "4"}
    assert said == "The relay was replaced 4 days after the trip."


def test_days_between_refuses_dates_no_source_gives_or_a_wrong_count() -> None:
    import pytest

    from app.documents import worked as wk

    with pytest.raises(wk.NotWorked):
        wk.check(
            {"op": "days_between", "args": ["May 3", "May 9"], "result": "6"},
            "It took 6 days.",
            "On May 3 the chiller tripped.",
            "How long did it take?",
            ("On May 3 the chiller tripped.",),
        )
    done, said = wk.check(
        {"op": "days_between", "args": ["May 3", "May 7"], "result": "5"},
        "It took 5 days.",
        "On May 3 the chiller tripped.",
        "How long did it take?",
        ("On May 3 the chiller tripped.", "May 7. Facilities replaced the relay."),
    )
    assert done.public()["result"] == "4" and said == "7 May is 4 days after 3 May."


def test_days_between_across_a_leap_day_needs_years() -> None:
    import pytest

    from app.documents import worked as wk

    with pytest.raises(wk.NotWorked, match="leap"):
        wk.check(
            {"op": "days_between", "args": ["February 27", "March 2"], "result": "4"},
            "It took 4 days.",
            "February 27 start; March 2 end.",
            "How long?",
        )
