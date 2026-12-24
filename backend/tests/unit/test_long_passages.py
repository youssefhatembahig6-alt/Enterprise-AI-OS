"""Plan PR 8: the part of a long passage that a question is about, wherever it stands, with
offsets that still open the same words. Also which section a sentence may come from, and what
names a file for the file check. No model and no database."""

from __future__ import annotations

import uuid
from typing import Any

import pytest

from app.documents import excerpt, file_probe, language, text_search
from app.documents.answers import checker_premise, misplaced
from app.legal import extract as lx

FILL = "The crew notes the reading and closes the valve before the next round. "
FACT = "The spare key for hall 7 hangs in the red cabinet."


def long_passage(before: int, after: int, join: str = "") -> tuple[str, dict[str, Any]]:
    text = FILL * before + FACT + " " + FILL * after
    if join:
        text = text.replace(". ", join)
    return text, {
        "source_id": "s1",
        "title": "Rounds",
        "prefix": "",
        "heading_path": [],
        "span_text": text,
        "char_start": 1000,
        "char_end": 1000 + len(text),
        "element_type": "paragraph",
        "line_at_start": 1,
    }


@pytest.mark.parametrize(
    ("before", "after"), [(0, 20), (10, 10), (20, 0)], ids=["start", "middle", "end"]
)
@pytest.mark.parametrize("join", ["", ", "], ids=["sentences", "one-line"])
def test_the_kept_part_has_the_fact_and_its_own_offsets(before: int, after: int, join: str) -> None:
    text, passage = long_passage(before, after, join)
    at = excerpt.match(text, language.search_terms("Where is the spare key for hall 7?"))
    assert at is not None
    cut = excerpt.shortened(passage, at, 300)
    assert "spare key for hall 7 hangs in the red cabinet" in cut["span_text"]
    assert len(cut["span_text"]) <= 300
    low, high = cut["char_start"] - 1000, cut["char_end"] - 1000
    assert text[low:high] == cut["span_text"]


def test_a_shortened_table_keeps_its_header() -> None:
    rows = "\n".join(f"Part {n} | Hall {n} | {n}.50" for n in range(60))
    text = f"Part | Place | Cost\n{rows}"
    passage = {
        "prefix": "",
        "span_text": text,
        "char_start": 0,
        "char_end": len(text),
        "element_type": "table",
    }
    at = excerpt.match(text, language.search_terms("Where is part 41?"))
    assert at is not None
    cut = excerpt.shortened(passage, at, 200)
    assert cut["prefix"] == "Part | Place | Cost\n" and "Part 41 | Hall 41" in cut["span_text"]


def test_a_passage_without_the_questions_words_has_no_match() -> None:
    assert excerpt.match(FILL, language.search_terms("What is the travel allowance?")) is None


@pytest.mark.parametrize(("before", "after"), [(0, 40), (20, 20), (40, 0)])
def test_the_checker_reads_the_text_around_the_quote(before: int, after: int) -> None:
    _, passage = long_passage(before, after)
    premise = checker_premise([passage], FACT)
    assert FACT in premise and premise.startswith("Rounds\n")
    assert len(premise) < len(passage["span_text"])


@pytest.mark.parametrize(
    ("question", "place"),
    [
        ("Find the assembly area near the end of the manual.", "end"),
        ("What does the last section of the safety policy say?", "end"),
        ("What stands at the beginning of our handbook?", "start"),
        ("Read the middle of the report.", "middle"),
        ("What is due at the end of the month?", None),
        ("When does the contract end?", None),
        ("Who is at the top of the company?", None),
    ],
)
def test_a_place_in_a_document_is_not_a_time(question: str, place: str | None) -> None:
    assert text_search.asked_place(question) == place


# -- the section a sentence is read from ----------------------------------------------------------


def section(sid: str, heading: str, text: str) -> dict[str, Any]:
    path = ["Decision brief", heading]
    return {
        "source_id": sid,
        "title": "Brief",
        "prefix": "",
        "heading_path": path,
        "span_text": text,
    }


BUDGET = section("s1", "Budget", "Budget: USD 2.4 million (lease, fit-out and 9 hires).")
RISKS = section("s2", "Risks", "Hiring delays could move the opening by one quarter.")
QUESTION = "What are the risks of the Muscat office?"


def test_a_budget_line_is_not_given_as_the_risks() -> None:
    wrong = {"text": "The risks are the lease and the fit-out.", "cites": ["s1"]}
    reason = misplaced(QUESTION, wrong, [BUDGET, RISKS])
    assert reason is not None and "'Risks'" in reason and "s2" in reason
    assert misplaced(QUESTION, wrong, [BUDGET]) is None  # nothing shows a better section
    right = {"text": "One risk is a hiring delay.", "cites": ["s2"]}
    assert misplaced(QUESTION, right, [BUDGET, RISKS]) is None
    both = {"text": "The risks come with a USD 2.4 million budget.", "cites": ["s1", "s2"]}
    assert misplaced(QUESTION, both, [BUDGET, RISKS]) is None
    said = section("s1", "Budget", "The lease is one of the risks of the budget.")
    assert misplaced(QUESTION, wrong, [said, RISKS]) is None
    other = "What is the budget of the Muscat office?"
    assert misplaced(other, wrong, [BUDGET, RISKS]) is None  # not what was asked


# -- names in a question ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("question", "names"),
    [
        ("What does the vending machine in Alexandria accept?", {"alexandria"}),
        ("How do I reset a password?", set()),  # "I" is no name
        ("Where is unit 47B?", {"47b"}),
        ("Hello. What is new?", set()),  # a capital that only starts a sentence
        ("Vending machine payment?", set()),
    ],
)
def test_what_counts_as_a_name(question: str, names: set[str]) -> None:
    assert file_probe._names(question) == names


# -- contracts with labelled lines ------------------------------------------------------------------

RECORD = """Supplier — Brandt Tooling

**Counterparty:** Brandt Tooling GmbH

**Governing law:** Germany

1. Termination

Either party may terminate on 45 days' written notice.

2. Payment terms

Invoices are payable within 30 days.
"""


def test_a_labelled_record_is_a_contract_only_when_named() -> None:
    facts = lx.analyse(RECORD, None)
    assert facts.labelled and not facts.is_contract
    law = facts.clause("governing_law")
    assert law is not None and law.span.text == "**Governing law:** Germany"
    assert RECORD[law.span.start : law.span.end] == law.span.text
    attribute = lx.attribute_in("governing_law", law.span)
    assert attribute is not None and attribute.value == "Germany"


def test_a_note_about_law_is_no_contract() -> None:
    assert not lx.analyse("**Governing law:** Germany\n\nA note about travel.", None).labelled
    without_party = RECORD.replace("**Counterparty:** Brandt Tooling GmbH", "**Owner:** Legal")
    assert not lx.analyse(without_party, None).labelled
    signed = lx.analyse(RECORD + "\nThis agreement binds the parties.", None)
    assert signed.is_contract and not signed.labelled


def test_a_clause_under_a_heading_wins_over_the_label() -> None:
    text = RECORD + "\n3. Governing law\n\nThis agreement is governed by the laws of Austria.\n"
    law = lx.analyse(text, None).clause("governing_law")
    assert law is not None and "Austria" in law.span.text


# -- which passages are added for their words ----------------------------------------------------


def _found(question: str, **passages: str) -> tuple[text_search.Found, dict[uuid.UUID, str]]:
    """What the SQL search returns for these passages, among 40 that have none of the words."""

    terms = language.search_terms(question, None)
    names = {uuid.uuid4(): name for name in passages}
    bodies = {p: language.fold(passages[name]) for p, name in names.items()}
    matched = {
        p: frozenset(n for n, t in enumerate(terms) if t.expression.search(body))
        for p, body in bodies.items()
    }
    counts = tuple(sum(n in terms_ for terms_ in matched.values()) for n in range(len(terms)))
    return text_search.Found(terms, counts, 40, {p: t for p, t in matched.items() if t}), names


@pytest.mark.parametrize(
    ("question", "passage", "added"),
    [
        # One common word is no evidence, however rare it is among the readable passages.
        ("How many invoices were overdue at the reference date?", "A reference for staff.", False),
        ("What does the vending machine in Alexandria accept?", "The Alexandria office.", False),
        ("Where is the muster point?", "The muster point is the north car park.", True),
        # One part of a longer question, named by two words side by side.
        (
            "Who approves overtime and where is the muster point for visitors?",
            "The muster point is the north car park.",
            True,
        ),
        ("Who approves overtime and where is the muster point?", "A point of order.", False),
    ],
)
def test_a_passage_is_added_only_when_it_has_enough_of_the_question(
    question: str, passage: str, added: bool
) -> None:
    found, names = _found(question, passage=passage)
    near = uuid.uuid4()
    assert (next(iter(names)) in text_search.completed([near], found, 5)) == added


def test_the_nearest_passage_keeps_its_place() -> None:
    found, names = _found(
        "Where is the muster point in the plant manual?",
        one="The muster point of the plant is in the manual.",
        two="Muster point, plant manual, again.",
        three="Muster point, plant manual, a third time.",
    )
    nearest = [uuid.uuid4() for _ in range(5)]
    out = text_search.completed(nearest, found, 5)
    assert out[0] == nearest[0] and len(out) == 5
    assert 1 <= len(set(out) & set(names)) <= text_search.ADDED
