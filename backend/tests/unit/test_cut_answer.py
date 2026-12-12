"""An answer cut off at the length limit keeps its whole sentences (live, 13 December 2026:
"What does the company policy say about approving discounts for customers?" quoted the
approval table row by row, ran past 400 tokens three times and was refused)."""

from __future__ import annotations

import json
from typing import Any

from app.documents.answers import CUT_SHORT_FEEDBACK, MAX_SENTENCES, parse_cut_answer

ROW_1: dict[str, Any] = {
    "text": "Discounts up to 10% are approved by the Account Manager.",
    "cites": ["s1"],
    "quote": "Up to 10% | The Account Manager",
}
ROW_2: dict[str, Any] = {
    "text": "Discounts above 10% up to 20% are approved by the Regional Sales Director.",
    "cites": ["s1"],
    "quote": "Above 10% up to 20% | The Regional Sales Director",
}


def _cut(sentences: list[dict[str, Any]], tail: str) -> str:
    whole = json.dumps({"answerable": True, "sentences": sentences})
    return whole[: whole.rfind("]")] + ", " + tail


def test_the_whole_sentences_before_the_cut_are_kept() -> None:
    text = _cut([ROW_1, ROW_2], '{"text": "Above 20% the Chief Commercial Of')
    kept = parse_cut_answer(text)
    assert [k["text"] for k in kept] == [ROW_1["text"], ROW_2["text"]]
    assert kept[1]["quote"] == ROW_2["quote"] and kept[1]["cites"] == ["s1"]


def test_a_thinking_block_and_a_fence_do_not_hide_them() -> None:
    text = "<think>the table has rows</think>\n```json\n" + _cut([ROW_1], '{"te')
    assert [k["text"] for k in parse_cut_answer(text)] == [ROW_1["text"]]


def test_nothing_whole_means_nothing_kept() -> None:
    assert parse_cut_answer('{"answerable": true, "sentences": [{"text": "Disc') == []
    assert parse_cut_answer('{"answerable": false') == []
    assert parse_cut_answer("<think>still thinking about the table") == []
    # A whole sentence with a bad field is not kept either.
    bad = _cut([{"text": "No quote.", "cites": ["s1"]}], "")
    assert parse_cut_answer(bad) == []


def test_never_more_than_the_sentence_limit() -> None:
    text = _cut([ROW_1] * (MAX_SENTENCES + 2), '{"te')
    assert len(parse_cut_answer(text)) == MAX_SENTENCES


def test_the_retry_note_asks_for_a_shorter_answer() -> None:
    assert "cut off" in CUT_SHORT_FEEDBACK and "at most 3 sentences" in CUT_SHORT_FEEDBACK
