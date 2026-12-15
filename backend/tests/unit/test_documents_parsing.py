"""Parsing, canonical text, chunking and quote location (no services)."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import pytest

from app.documents.answers import (
    _check_sentence,
    _other_words,
    checked_claim,
    checker_premise,
    decided,
    locate_quote,
    near_quote,
    parse_answer,
    significant_terms,
    stated_comparison,
    stated_numbers,
    unsupported_number,
    without_absent_currency,
    wrong_verdict,
    yes_or_no,
)
from app.documents.canonical import Element, build_canonical
from app.documents.chunker import MAX_CHARS, chunk_document
from app.documents.parsers import ParseFailed, detect, parse
from app.reporting.prompts import MalformedOutput

FILES = Path(__file__).resolve().parents[2] / "fixtures" / "documents" / "files"
M1_MANIFEST = (
    Path(__file__).resolve().parents[3] / "ml" / "parser-benchmark" / "fixtures" / "manifest.json"
)


def test_fixture_files_match_their_hashes() -> None:
    sums = (FILES.parent / "SHA256SUMS").read_text().split("\n")
    entries: dict[str, str] = {}
    for line in sums:
        if line.strip():
            digest, name = line.split("  ", 1)
            entries[name] = digest
    assert set(entries) == {p.name for p in FILES.iterdir()}
    for name, digest in entries.items():
        assert hashlib.sha256((FILES / name).read_bytes()).hexdigest() == digest, name


@pytest.mark.skipif(not M1_MANIFEST.exists(), reason="ml/ not in this build")
def test_reused_m1_fixtures_are_byte_identical() -> None:
    manifest = json.loads(M1_MANIFEST.read_text())
    m1 = {Path(f["file"]).name: f["sha256"] for f in manifest["fixtures"]}
    reused = [n for n in m1 if (FILES / n).exists()]
    assert len(reused) == 6
    for name in reused:
        assert hashlib.sha256((FILES / name).read_bytes()).hexdigest() == m1[name]


@pytest.mark.parametrize(
    ("name", "parser"),
    [
        ("hr-leave-policy.md", "builtin-text-v1"),
        ("digital-company-overview.pdf", "pdfplumber-text-v1"),
        ("tricky-customers.csv", "python-csv-v1"),
        ("multi-sheet-q1.xlsx", "openpyxl-values-v1"),
    ],
)
def test_parsing_is_deterministic_and_chunks_are_exact_spans(name: str, parser: str) -> None:
    data = (FILES / name).read_bytes()
    first, second = parse(name, data), parse(name, data)
    assert first.parser == parser
    assert first.text_sha256 == second.text_sha256
    chunks = chunk_document(first)
    assert chunks == chunk_document(second)
    for chunk in chunks:
        body = first.text[chunk.char_start : chunk.char_end]
        assert chunk.text == chunk.prefix + body
        assert len(body) <= MAX_CHARS or chunk.element_type == "table"
    assert [c.ordinal for c in chunks] == list(range(len(chunks)))


def test_scan_needs_ocr_and_hidden_sheet_is_not_indexed() -> None:
    with pytest.raises(ParseFailed) as excinfo:
        parse("scanned-delivery-note.pdf", (FILES / "scanned-delivery-note.pdf").read_bytes())
    assert excinfo.value.code == "needs_ocr"
    workbook = parse("multi-sheet-q1.xlsx", (FILES / "multi-sheet-q1.xlsx").read_bytes())
    assert workbook.notes["hidden_sheets_not_indexed"] == ["Lookup"]


@pytest.mark.parametrize(
    ("name", "data", "code"),
    [
        ("notes.docx", b"PK\x03\x04", "unsupported_type"),
        ("broken.pdf", b"not a pdf", "malformed_file"),
        ("broken.pdf", b"%PDF-1.7\ngarbage without objects", "malformed_file"),
        ("broken.xlsx", b"PK\x03\x04garbage", "malformed_file"),
        ("empty.md", b"", "empty_document"),
        ("blank.md", b"\n\n   \n", "empty_document"),
    ],
)
def test_malformed_files_fail_with_useful_codes(name: str, data: bytes, code: str) -> None:
    with pytest.raises(ParseFailed) as excinfo:
        parse(name, data)
    assert excinfo.value.code == code
    assert excinfo.value.message


def test_detect_rejects_mismatched_signatures() -> None:
    with pytest.raises(ParseFailed):
        detect("report.pdf", b"PK\x03\x04")
    assert detect("Notes.MD", b"# hi").media_type == "text/markdown"


def test_canonical_offsets_count_code_points_and_normalize() -> None:
    doc = build_canonical(
        [Element("paragraph", "Café \U0001f468‍\U0001f469‍\U0001f467 résumé\r\nline")],
        "test",
    )
    assert doc.text == "Café \U0001f468‍\U0001f469‍\U0001f467 résumé\nline"
    assert len(doc.text) == 22  # code points: the ZWJ family is 5 of them
    assert len(doc.text.encode("utf-16-le")) // 2 == 25  # what JavaScript would count


def test_repeated_passage_is_located_inside_the_cited_chunk() -> None:
    doc = parse("hr-leave-policy.md", (FILES / "hr-leave-policy.md").read_bytes())
    phrase = "Requests must be approved by the line manager."
    occurrences = [i for i in range(len(doc.text)) if doc.text.startswith(phrase, i)]
    assert len(occurrences) == 2
    chunks = [c for c in chunk_document(doc) if phrase in c.text]
    assert len(chunks) == 2
    spans = []
    for chunk in chunks:
        body = doc.text[chunk.char_start : chunk.char_end]
        start, end = locate_quote(body, phrase)  # type: ignore[misc]
        spans.append((chunk.char_start + start, chunk.char_start + end))
    assert sorted(s for s, _ in spans) == occurrences
    for start, end in spans:
        assert doc.text[start:end] == phrase


def test_table_rows_and_non_ascii_quotes_round_trip() -> None:
    doc = parse("hr-leave-policy.md", (FILES / "hr-leave-policy.md").read_bytes())
    for quote in (
        "UAE (الإمارات) | 30 | 30",
        "Eid al-Fitr (عيد الفطر)",
        "Family leave \U0001f468‍\U0001f469‍\U0001f467",
    ):
        span = locate_quote(doc.text, quote)
        assert span is not None, quote
        assert doc.text[span[0] : span[1]] == quote


def test_long_tables_repeat_their_header() -> None:
    rows = ["Name | Value"] + [f"row-{i:03d} | {i * 1000}" for i in range(120)]
    doc = build_canonical([Element("table", "\n".join(rows), header_end=len(rows[0]))], "test")
    chunks = chunk_document(doc)
    assert len(chunks) > 1
    assert all(c.prefix.endswith("Name | Value\n") for c in chunks[1:])
    covered = "".join(doc.text[c.char_start : c.char_end] + "\n" for c in chunks)
    assert covered.strip() == doc.text


def test_whitespace_tolerant_quote_maps_to_exact_text() -> None:
    body = "Up to five unused days may be carried\ninto the first quarter."
    span = locate_quote(body, "carried into the first quarter")
    assert span is not None and body[span[0] : span[1]] == "carried\ninto the first quarter"
    assert locate_quote(body, "carried over to the next year") is None


def test_answer_parsing_and_terms() -> None:
    assert parse_answer('{"answerable": false}') == (False, [])
    ok, sentences = parse_answer(
        '{"answerable": true, "sentences": [{"text": "x", "cites": ["s1"], "quote": "q"}]}'
    )
    assert ok and sentences[0]["cites"] == ["s1"]
    for bad in (
        '{"answerable": true}',
        '{"answerable": true, "sentences": [{"text": "x"}]}',
        "nope",
    ):
        with pytest.raises(MalformedOutput):
            parse_answer(bad)
    assert significant_terms("What is the leave in the UAE?") == {"leave", "uae"}
    assert significant_terms("minimum password length") & significant_terms(
        "Passwords must be long"
    )
    assert significant_terms("overdue invoices") & significant_terms("one overdue invoice")


EGYPT = "Employees in Egypt receive 21 working days; after ten years of service this rises to 30."
LEAVE = {"title": "Leave policy 2026", "prefix": "[Leave policy 2026]\n", "heading_path": []}
PRODUCTS = {
    "title": "Billable product register",
    "prefix": "",
    "heading_path": [],
    "span_text": "A numbered variant does not establish its billing period.\n"
    "- NIL-0017 \u2014 Workflow Automation Platform 3 \u00b7 Enterprise",
}
VARIANCE = {"title": "Q1 finance notes 2026", "prefix": "", "heading_path": ["Budget"]}


@pytest.mark.parametrize(
    ("sentence", "passage", "quote", "question", "number"),
    [
        # A number written as a word, or standing in the document's own title.
        ("After 10 years you get 30 days.", LEAVE, EGYPT, "how many days", None),
        ("Cloud was 10.3% over in 2026.", VARIANCE, "| Cloud | +10.3% |", "which", None),
        # The employee's own case said back to them.
        ("If you joined 12 years ago, you get 30 days.", LEAVE, EGYPT, "joined 12 years ago", None),
        ("You get 30 days because you have 12 years.", LEAVE, EGYPT, "i have 12 years", None),
        # Never a figure of the answer, even if the question stated it.
        ("Employees in Egypt receive 25 days.", LEAVE, EGYPT, "do we get 25 days?", "25"),
        ("If you joined in Egypt, you get 25 days.", LEAVE, EGYPT, "do we get 25 days?", "25"),
        ("You get 30 days after 12 years.", LEAVE, EGYPT, "i have 12 years", "12"),
        ("If you joined 13 years ago, you get 30 days.", LEAVE, EGYPT, "12 years ago", "13"),
        # A number that is part of a name the question and its source both give.
        (
            "Workflow Automation Platform 3 has no defined subscription length.",
            PRODUCTS,
            "A numbered variant does not establish its billing period.",
            "Does the suffix on Workflow Automation Platform 3 define the length?",
            None,
        ),
        # The source does not have that name, or the number is a figure beside it.
        (
            "Workflow Automation Platform 7 has no defined length.",
            PRODUCTS,
            "A numbered variant does not establish its billing period.",
            "Does the suffix on Workflow Automation Platform 7 define the length?",
            "7",
        ),
        (
            "Workflow Automation Platform 3 lasts 12 months.",
            PRODUCTS,
            "A numbered variant does not establish its billing period.",
            "Does Workflow Automation Platform 3 last 12 months?",
            "12",
        ),
    ],
)
def test_an_answer_uses_only_numbers_its_source_has(
    sentence: str, passage: dict[str, Any], quote: str, question: str, number: str | None
) -> None:
    assert unsupported_number(sentence, passage, quote, question) == number


def test_a_numbered_name_may_come_from_another_retrieved_passage() -> None:
    rule = {**PRODUCTS, "span_text": "A numbered variant does not establish its billing period."}
    sentence = "Workflow Automation Platform 3 has no defined subscription length."
    question = "Does the suffix on Workflow Automation Platform 3 define the length?"
    quote = str(rule["span_text"])
    assert unsupported_number(sentence, rule, quote, question) == "3"
    assert unsupported_number(sentence, rule, quote, question, [rule, PRODUCTS]) is None


def test_the_checker_reads_a_passage_under_its_title() -> None:
    row = {**VARIANCE, "span_text": "| Cloud | +10.3% |"}
    assert checker_premise([row]) == "Q1 finance notes 2026\n| Cloud | +10.3% |"
    assert checker_premise([{**LEAVE, "span_text": EGYPT}]) == f"[Leave policy 2026]\n{EGYPT}"


def test_only_the_last_hint_shows_the_refused_sentence() -> None:
    refused = 'The "minimum" is 14 characters.'
    assert "14" not in _other_words(refused, 1)
    assert json.dumps(refused) in _other_words(refused, 2)


RULE = (
    "Employees in Egypt receive 21 working days of annual leave per year; after ten years of "
    "service this rises to 30 days."
)


@pytest.mark.parametrize(
    ("sentence", "quote", "question", "right"),
    [
        (
            "Yes, after ten years you get 30 days.",
            RULE,
            "i worked 9 years in egypt, 30 days?",
            "No",
        ),
        ("No. Employees get 30 days after ten years.", RULE, "i worked 12 years, 30 days?", "Yes"),
        ("Yes, up to five days.", "Up to five unused days may be carried.", "carry 10 days?", "No"),
        ("Yes.", "Passwords must be at least 14 characters.", "8 characters, right?", "No"),
    ],
)
def test_a_yes_or_no_that_the_askers_own_amount_contradicts_is_refused(
    sentence: str, quote: str, question: str, right: str
) -> None:
    assert (wrong_verdict(sentence, quote, question) or "").startswith(right + ":")


def test_a_confirmed_yes_or_no_is_left_out_of_what_the_checker_judges() -> None:
    question = "i have worked 9 years in egypt, do i get 30 days?"
    said = "No. Employees get 30 days after ten years of service."
    assert wrong_verdict(said, RULE, question) is None
    assert (
        checked_claim(said, RULE, question) == "Employees get 30 days after ten years of service."
    )
    # Without a condition the rules can compare, the checker judges the whole sentence.
    assert checked_claim("Yes, you can.", RULE, "can i work from home?") == "Yes, you can."
    assert checked_claim("Yes, you get them.", RULE, "don't i get 30 days after 9 years?") == (
        "Yes, you get them."
    )


def test_a_quote_copied_with_a_slip_cites_the_source_text() -> None:
    passage = (
        "All accounts require multi-factor authentication. Passwords must be at least 14 "
        "characters and are never shared over chat or email."
    )
    slip = "Password must be at least 14 characters and are never shared over chat or email."
    start, end = near_quote(passage, slip) or (0, 0)
    assert passage[start:end] == slip.replace("Password", "Passwords")
    assert near_quote(passage, "Visitors must sign in at reception before nine.") is None


def test_a_negative_variance_may_be_said_without_its_sign() -> None:
    row = {"title": "Q1 finance notes 2026", "prefix": "", "heading_path": []}
    quote = "| Travel | 95,000 | 61,250 | -35.5% |"
    assert "-35.5" in stated_numbers(row, quote)
    assert unsupported_number("Travel was 35.5% under budget.", row, quote, "travel?") is None
    assert unsupported_number("The variance was 35.5%.", row, quote, "travel?") == "35.5"


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        ("i have worked 9 years in egypt, do i get 30 days?", True),
        ("passwords must be 8 characters, right?", True),
        ("can i carry over 10 days of leave?", True),
        ("i worked 9 years in egypt, 30 days?", True),
        ("i joined 12 years ago, how many days off do i get, and how many in the UAE?", False),
        ("which cost centre was the most under budget in Q1 2026?", False),
    ],
)
def test_only_a_yes_or_no_question_gets_a_yes_or_no(question: str, expected: bool) -> None:
    assert yes_or_no(question) is expected
    said = "Yes. Employees get 30 days after ten years of service."
    assert (wrong_verdict(said, RULE, question) or "").startswith("not") is not expected


CARRY = (
    "Up to five unused days may be carried into the first quarter of the next year. Carried "
    "days expire on 31 March."
)
PASSWORD = "Passwords must be at least 14 characters and are never shared over chat or email."


@pytest.mark.parametrize(
    ("sentence", "quote", "question", "shown"),
    [
        # The model's own wording of a right answer becomes the rule's answer and the source.
        (
            "Yes, you can still use the 4 days you didn't take.",
            CARRY,
            "i didnt take 4 days of my leave last year, can i still use them?",
            f"Yes. {CARRY}",
        ),
        # A typed unit with a slip, and a draft that gave the rule without "Yes".
        (PASSWORD, PASSWORD, "my password is 16 charecters long, is that ok?", f"Yes. {PASSWORD}"),
        ("No, it is too short.", PASSWORD, "is 9 characters ok?", f"No. {PASSWORD}"),
        # A wrong answer is refused, not corrected; other questions are left as written.
        ("Yes, it is long enough.", PASSWORD, "is 9 characters ok?", None),
        (PASSWORD, PASSWORD, "how long must my 16 character password be?", None),
        (PASSWORD, PASSWORD, "can i share my password over chat?", None),
    ],
)
def test_an_answer_the_rules_decide_shows_their_yes_or_no_and_the_source(
    sentence: str, quote: str, question: str, shown: str | None
) -> None:
    assert decided(sentence, quote, question) == shown


def test_several_amounts_of_the_unit_are_not_decided() -> None:
    question = (
        "i worked 3 years in dubai and 8 years in cairo, so 11 years total, do i get 30 days?"
    )
    assert decided(RULE, RULE, question) is None
    for said in ("No. " + RULE, "Yes. " + RULE):
        assert (wrong_verdict(said, RULE, question) or "").startswith("not Yes or No")
    assert wrong_verdict(RULE, RULE, question) is None


TRAVEL = {"title": "Q1 2026 Budget Variance", "prefix": "", "heading_path": []}


@pytest.mark.parametrize(
    ("sentence", "number"),
    [
        ("It was USD 61,250, USD 33,750 less than the USD 95,000 budget.", None),
        ("Together they come to USD 156,250.", None),
        ("It was USD 33,000 less than the budget.", "33,000"),
        ("The next one is in Q1 2027.", "2027"),
    ],
)
def test_a_difference_or_sum_of_the_quotes_amounts_is_allowed(
    sentence: str, number: str | None
) -> None:
    quote = "Travel | 95,000 | 61,250 | -35.5%"
    assert unsupported_number(sentence, TRAVEL, quote, "travel vs budget?") == number


# -- round 4: the reference pack's policies -----------------------------------------------


def test_a_probation_in_months_decides_a_question_in_weeks() -> None:
    quote = "Leave accrues monthly after a 3-month probation period."
    asked = "just joined 3 weeks ago, can i take leave next week w/o asking anyone"
    assert wrong_verdict("Yes. Leave accrues monthly after a 3-month probation.", quote, asked)
    assert (
        wrong_verdict("No. Leave accrues monthly after a 3-month probation.", quote, asked) is None
    )
    # Too close to tell in days (13 weeks against 3 months): no decision.
    assert decided("No.", quote, "joined 13 weeks ago, can i take leave?") is None


@pytest.mark.parametrize(
    ("quote", "asked", "said"),
    [
        (
            "Receipt Required Above: 25",
            "bought a coffee for 18 bucks on a trip, do i need to keep the reciet?",
            "Your 18 is below 25.",
        ),
        (
            "- Approval Threshold: 500",
            "dinner was 620 usd, can i submit it",
            "Your 620 is above 500.",
        ),
        (
            "- Economy Only Below Hours: 6",
            "flight is 5 hrs, business class ok?",
            "Your 5 is below 6.",
        ),
        (
            "- Max Remote Days Per Week: 3",
            "can i wfh 4 days a week if im online 10 to 4?",
            "Your 4 is above 3.",
        ),
        (
            "- Password Min Length: 14",
            "whats the min pasword lenght again, 12?",
            "Your 12 is below 14.",
        ),
    ],
)
def test_a_stated_value_is_compared_with_the_employees_number(
    quote: str, asked: str, said: str
) -> None:
    found = stated_comparison(quote, asked)
    assert found is not None and found.startswith(said)


def test_no_comparison_without_exactly_one_number_of_the_kind() -> None:
    assert (
        stated_comparison("- Advance Booking Days: 14", "trip on the 10th, today is the 1st")
        is None
    )
    assert stated_comparison("- Max Remote Days Per Week: 3", "how many remote days?") is None
    assert stated_comparison("Owner: Salma ElGendy", "who owns it, 2?") is None


def test_a_quote_without_the_markdown_bold_marks_is_located() -> None:
    body = "# Leave policy\n**Owner:** Sherif Hafez, HR Lead\n**Effective:** 1 January 2026\n"
    found = locate_quote(body, "Owner: Sherif Hafez, HR Lead")
    assert found is not None
    assert body[found[0] : found[1]] == "Owner:** Sherif Hafez, HR Lead"
    assert locate_quote(body, "Owner: Sherif Hafez, CEO") is None


def test_nearby_lines_quoted_out_of_order_cite_the_passage_holding_both() -> None:
    body = "**Version:** 2026.1\n\n**Effective:** 2026-06-30\n\n**Owner:** Sherif Hafez, HR Lead\n"
    found = locate_quote(body, "**Owner:** Sherif Hafez, HR Lead\n\n**Effective:** 2026-06-30")
    assert found is not None
    assert (
        body[found[0] : found[1]] == "**Effective:** 2026-06-30\n\n**Owner:** Sherif Hafez, HR Lead"
    )
    assert locate_quote(body, "**Owner:** Sherif Hafez\n\n**Effective:** 2027-01-01") is None


def test_an_hour_is_compared_with_a_rule_in_minutes() -> None:
    question = "how long b4 the system kicks me out if im idle — 1 hr?"
    found = stated_comparison("- Session Timeout Minutes: 30", question)
    assert found == "Your 1 hour (60 minutes) is above 30."
    assert stated_comparison("- Session Timeout Minutes: 30", "is it 45 mins?") == (
        "Your 45 is above 30."
    )
    assert stated_comparison("- Password Min Length: 14", "min length, 12?") == (
        "Your 12 is below 14."
    )


def test_a_documents_fields_are_said_in_the_sources_own_words() -> None:
    span = "**Version:** 2026.1\n\n**Effective:** 2026-06-30\n\n**Owner:** Sherif Hafez, HR Lead\n"
    passage = {
        "source_id": "s1",
        "title": "Leave Policy",
        "span_text": span,
        "char_start": 0,
        "prefix": "",
        "heading_path": [],
    }
    sentence = {
        "text": "The leave policy was written by Sherif Hafez, HR Lead, and starts on 2026-06-30.",
        "cites": ["s1"],
        "quote": "**Owner:** Sherif Hafez, HR Lead\n\n**Effective:** 2026-06-30",
    }
    checked = _check_sentence(sentence, {"s1": passage}, "who wrote it n when does it start", [])
    assert isinstance(checked, dict)
    assert checked["text"] == (
        "Leave Policy: \u201cEffective: 2026-06-30\u201d; \u201cOwner: Sherif Hafez, HR Lead\u201d."
    )
    assert checked["compared"] == "Effective: 2026-06-30. Owner: Sherif Hafez, HR Lead."


def test_a_currency_no_source_uses_is_left_out_of_the_question() -> None:
    benefits = {"title": "Benefits Guide", "span_text": "- Currency: USD\n- Training Budget: 1500"}
    leave = {"title": "Leave Policy", "span_text": "- Egypt (EG): 21 days per year."}
    question = "How much training money do employees get per year in EGP?"
    assert without_absent_currency(question, [benefits, leave]) == (
        "How much training money do employees get per year?"
    )
    contract = {"title": "Contract", "span_text": "Fee: EGP 20,000"}
    assert without_absent_currency("What is the fee in EGP?", [contract]) == (
        "What is the fee in EGP?"
    )
