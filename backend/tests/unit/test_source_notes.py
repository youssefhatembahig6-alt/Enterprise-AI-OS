"""A cited passage's own caution note and the other entries under a quoted label are added,
quoted word for word; a plural name in the question matches the source's singular."""

from typing import Any

from app.documents.answers import unnamed_subject, with_source_notes

LIST = (
    "The team as published:\n\n"
    "- Chief Executive Officer: Ana Lima, Lisbon office. Ana Lima leads the function.\n\n"
    "- Chief Financial Officer: Bo Chen, Oslo office. Bo Chen leads the function.\n\n"
    "- Chief Executive Officer: Ravi Rao, Pune office. Ravi Rao leads the function.\n"
)
NOTE = (
    "The new site adds capacity.\n\nPublished on 2024-03-01 and 2025-02-01. The source lists "
    "this announcement 2 times with the same text. Confirm the correct date with the "
    "communications team before citing it."
)
POLICY = "Check with your manager before booking travel. Economy class applies to all trips."


def _passage(text: str, offset: int = 100) -> dict[str, Any]:
    return {
        "source_id": "s1",
        "span_text": text,
        "char_start": offset,
        "title": "Doc",
        "prefix": "",
        "heading_path": [],
    }


def _sentence(passage: dict[str, Any], quote: str) -> dict[str, Any]:
    start = passage["span_text"].index(quote)
    return {
        "text": quote,
        "cites": ["s1"],
        "quote": quote,
        "passage": passage,
        "char_start": passage["char_start"] + start,
        "char_end": passage["char_start"] + start + len(quote),
    }


def test_other_entries_under_the_same_label_are_added() -> None:
    passage = _passage(LIST)
    out = with_source_notes(
        [_sentence(passage, "Chief Executive Officer: Ana Lima, Lisbon office.")]
    )
    added = out[1:]
    assert [a["text"] for a in added] == ["Chief Executive Officer: Ravi Rao, Pune office."]
    a = added[0]
    body = passage["span_text"]
    assert body[a["char_start"] - 100 : a["char_end"] - 100] == a["quote"]
    assert a["cites"] == ["s1"]


def test_a_source_caution_note_is_added_once() -> None:
    passage = _passage(NOTE, offset=0)
    out = with_source_notes([_sentence(passage, "Published on 2024-03-01 and 2025-02-01.")])
    texts = [a["text"] for a in out[1:]]
    assert any("2 times" in t for t in texts)
    assert any(t.startswith("Confirm the correct date") for t in texts)
    for a in out[1:]:
        assert NOTE[a["char_start"] : a["char_end"]] == a["quote"]


def test_ordinary_instructions_are_not_notes() -> None:
    passage = _passage(POLICY, offset=0)
    out = with_source_notes([_sentence(passage, "Economy class applies to all trips.")])
    assert len(out) == 1


def test_plural_name_matches_the_singular_in_the_source() -> None:
    passages = [_passage(LIST)]
    assert unnamed_subject("Who are the two Chief Financial Officers?", passages) is None
    assert unnamed_subject("Who runs the Riyadh office?", passages) == "Riyadh"


def test_template_placeholders_are_refused_but_code_and_titles_are_not() -> None:
    from app.documents.answers import PLACEHOLDER

    for blank in ("pending because <cause>.", "Dear {customer_name},", "on [date]", "____"):
        assert PLACEHOLDER.search(blank), blank
    for fine in ("GET /v1/invoices/{id}", '"{x}"', "[NT-CORPUS/sku/en] Card", "[Link](x)", "a < b"):
        assert not PLACEHOLDER.search(fine), fine


def test_a_year_written_onto_a_heading_code_may_be_stated() -> None:
    from app.documents.answers import stated_numbers

    passage = {"title": "Sales budget FY2026", "prefix": "", "heading_path": ["Q2 view"]}
    known = stated_numbers(passage, "Allocated budget USD 419,186.00")
    assert {"2026", "2", "419186.00"} <= known
    assert "2027" not in known


def test_contract_amounts_compare_by_value() -> None:
    from app.legal.extract import values

    assert values("capped at USD 50,000") <= values("capped at 50000.00 USD")
    assert not values("capped at USD 60,000") <= values("capped at 50000.00 USD")


def test_a_quote_joining_two_sources_is_named() -> None:
    from app.documents.answers import quoted_sources

    by_id = {
        "s1": {"span_text": "First response is due within 15 minutes for P1 tickets."},
        "s2": {"span_text": "Escalate to Engineering within 30 minutes of the page."},
    }
    quote = "First response is due within 15 minutes for P1 tickets. Escalate to Engineering within 30 minutes of the page."
    assert quoted_sources(quote, by_id) == {"s1", "s2"}
    assert quoted_sources("Nothing like this exists anywhere.", by_id) == set()


def test_an_uncapped_liability_clause_has_a_value() -> None:
    from app.legal import extract as lx

    s = "Liability under this agreement is uncapped."
    got = lx.attribute_in("liability", lx.Span(0, len(s), s))
    assert got is not None and got.value == "uncapped"


def test_a_word_only_one_title_has_picks_that_contract() -> None:
    from app.legal.workflow import named_contracts

    titles = {"a": "Nda — Black Inc", "b": "Nda — Woods-Griffin", "c": "Nda — Young and Ray"}
    assert named_contracts("Is liability capped in the Black Inc NDA?", titles)[0] == ["a"]


def test_list_numbering_is_not_a_figure() -> None:
    from app.documents.answers import unsupported_number

    passage = {"title": "Office", "prefix": "", "heading_path": [], "span_text": ""}
    quote = "Open vacancies: 4 (Chief of Staff, QA Engineer, Recruiter, Sales Representative)."
    listed = (
        "Open vacancies: 1. Chief of Staff, 2. QA Engineer, 3. Recruiter, 4. Sales Representative."
    )
    assert unsupported_number(listed, passage, quote, "Which vacancies are open?") is None
    assert unsupported_number("There are 5 open vacancies.", passage, quote, "How many?") == "5"
    assert unsupported_number("Grade 3) is fine.", passage, quote, "Which grade?") == "3"


def test_a_quote_with_other_dashes_or_quote_marks_is_found() -> None:
    from app.documents.answers import locate_quote

    source = "- 10:17 — The rollback trigger (5xx above 2% for 5 minutes) is met."
    quote = "10:17 - The rollback trigger (5xx above 2% for 5 minutes) is met."
    span = locate_quote(source, quote)
    assert span is not None and source[span[0] : span[1]].startswith("10:17 —")
    assert locate_quote("ask for the customer\u2019s ERP name", "the customer's ERP name")
