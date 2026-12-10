"""Review Dec 10 2026 (F3): a sentence that only says the documents are silent is a gap
without a citation, and asked parts nothing addresses are found without a dropped
sentence."""

from __future__ import annotations

from typing import Any

from app.documents.answers import absence_gaps, unaddressed_parts

CARRY = (
    "How many unused annual leave days can I carry forward into next year, and what is "
    "the deadline to use them?"
)


def _v(text: str, quote: str) -> dict[str, Any]:
    return {"text": text, "quote": quote}


def test_the_live_deadline_sentence_becomes_a_gap() -> None:
    allowance = _v(
        "Up to 5 unused days may be carried into the next year.",
        "Up to 5 unused days may be carried into the next year.",
    )
    silent = _v(
        "The deadline to use unused annual leave days is not specified in the provided sources.",
        "All leave requires manager approval before it is taken.",
    )
    kept, gaps = absence_gaps([allowance, silent])
    assert kept == [allowance]
    assert gaps == [silent["text"]]
    # The gap addresses the deadline part, so nothing is left unaddressed.
    assert unaddressed_parts(CARRY, [*kept, {"text": gaps[0]}]) == []


def test_a_quote_that_itself_states_the_absence_keeps_its_citation() -> None:
    stated = _v(
        "Overtime is not covered by this policy.",
        "Overtime is not covered by this policy; see the Overtime Policy.",
    )
    assert absence_gaps([stated]) == ([stated], [])


def test_every_sentence_a_gap_moves_nothing() -> None:
    only = _v("The policy does not specify a deadline.", "All leave requires approval.")
    assert absence_gaps([only]) == ([only], [])


def test_ordinary_negative_rules_are_not_gaps() -> None:
    rules = [
        _v("Contractors do not accrue paid annual leave.", "Contractors do not accrue."),
        _v("Discounts above 30% are not permitted.", "Discounts above 30% are not permitted."),
    ]
    assert absence_gaps(rules) == (rules, [])


def test_a_part_nothing_addresses_is_found_without_a_dropped_sentence() -> None:
    allowance = _v(
        "Up to 5 unused days may be carried into the next year.",
        "Up to 5 unused days may be carried into the next year.",
    )
    assert unaddressed_parts(CARRY, [allowance]) == ["what is the deadline to use them?"[:-1]]
