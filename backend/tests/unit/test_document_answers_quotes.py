"""Quotes shortened with an ellipsis, and "No" opening a source sentence."""

from typing import Any

from app.documents.answers import _located, wrong_verdict

_HANDOVER = (
    "June 13. Operations deployed R17 to the pilot queue after replay verification. On any "
    "duplicate receipt pause dispatch. Observe for 48 hours."
)
_BY_ID = {"s1": {"source_id": "s1", "span_text": _HANDOVER}}


def test_a_quote_shortened_with_an_ellipsis_is_located_in_one_source() -> None:
    joined = {"quote": "Operations deployed R17 to the pilot queue... Observe for 48 hours."}
    found = _located({**joined, "cites": ["s1"]}, _BY_ID)
    assert found is not None
    start, end = found[1]
    assert _HANDOVER[start:end].startswith("Operations deployed R17")
    assert _HANDOVER[start:end].endswith("Observe for 48 hours.")
    cut = {"quote": "Operations deployed R17 to the pilot queue…", "cites": ["s1"]}
    assert _located(cut, _BY_ID) is not None


def test_ellipsis_pieces_must_be_the_sources_text_in_its_order() -> None:
    swapped = "Observe for 48 hours... Operations deployed R17 to the pilot queue"
    assert _located({"quote": swapped, "cites": ["s1"]}, _BY_ID) is None
    made_up = "Operations deployed R17 to the pilot queue... Observe for 72 hours."
    assert _located({"quote": made_up, "cites": ["s1"]}, _BY_ID) is None


def test_no_opening_a_source_sentence_is_not_a_verdict() -> None:
    question = "Which of the first two accounts has an established renewal date?"
    assert wrong_verdict("No verified renewal date.", "No verified renewal date.", question) is None
    assert wrong_verdict("No. Neither has one.", "No verified renewal date.", question)


def test_a_sentence_verified_by_two_sources_keeps_both_citations() -> None:
    from tests.unit.test_worked_answers import run_verify, source

    first = source("Account NT-084. No verified renewal date.", sid="s1", title="Renewal 1")
    second = source("Account NT-097. No verified renewal date.", sid="s2", title="Renewal 2")
    said = "No verified renewal date."
    sentences = [
        {"text": said, "cites": ["s1"], "quote": said},
        {"text": said, "cites": ["s2"], "quote": said},
    ]
    question = "Which of the first two accounts has an established renewal date?"
    texts, sent, result = run_verify(question, sentences, first, second)
    assert texts == [said]
    assert len(sent[0]) == 2  # each source checked its own copy
    (kept,) = result["sentences"]
    assert [a["passage"]["source_id"] for a in kept["also"]] == ["s2"]
    assert kept["cites"] == ["s1", "s2"]


def test_published_citations_include_every_source_of_a_repeated_sentence() -> None:
    from types import SimpleNamespace

    from app.documents.answers import DocumentAnswerWorkflow, merged_repeats
    from tests.unit.test_worked_answers import source

    one, two = source("No verified renewal date.", "s1"), source("No verified renewal date.", "s2")
    made = [
        {"text": "No verified renewal date.", "passage": p, "char_start": 0, "char_end": 25}
        for p in (one, two)
    ]
    merged = merged_repeats([*made, dict(made[0])])
    assert len(merged) == 1 and len(merged[0]["also"]) == 1
    stub: Any = SimpleNamespace(kind="documents", citation_fields=lambda *a: {})
    stub.citation = lambda *a: DocumentAnswerWorkflow.citation(stub, *a)
    answer, cited = DocumentAnswerWorkflow.build_answer(stub, {"sentences": merged})
    assert answer[0]["citations"] == ["c1", "c2"]
    assert {c["document_id"] for c in cited.values()} == {one["document_id"], two["document_id"]}


def test_claim_cannot_credit_a_different_report() -> None:
    from app.documents.answers import _quote_problem
    from tests.unit.test_worked_answers import source

    line = "Sales were USD 100."
    p = source(line, title="Order register")
    assert _quote_problem("According to the sales report, sales were USD 100.", "Sales?", line, p)


def test_unrelated_verbatim_quote_is_not_checked() -> None:
    from tests.unit.test_worked_answers import run_verify, source

    for question, line in [
        ("What is our financial position?", "The vacancy has no closing date."),
        ("Which deadlines are approaching?", "Every head boy. Economic force she important land."),
        ("Which customers are less active?", "Customer addresses are stored in the CRM."),
        ("What are our financial risks?", "Our financial team approved the travel budget."),
    ]:
        texts, _, _ = run_verify(
            question, [{"text": line, "quote": line, "cites": ["s1"]}], source(line)
        )
        assert not texts


def test_month_extremes_go_to_sales() -> None:
    from app.chat.routing import route_chat

    for q in ["What was our best-performing month?", "Worst month?", "Which month was strongest?"]:
        assert route_chat(q, None).route == "report"
    assert route_chat("Which month was best for hiring?", None).route != "report"
