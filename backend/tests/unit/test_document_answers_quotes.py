"""Quotes shortened with an ellipsis, and "No" opening a source sentence."""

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
