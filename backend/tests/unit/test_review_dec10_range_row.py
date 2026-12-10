"""Review Dec 10 2026 (F12): "Who approves a 15% discount?" failed verification on the 8B
model three times: every draft kept the employee's 15%, which the cited row ("Above 10% up
to 20%") does not state. A row whose one range includes the asked percentage is now
published as the row plus where the percentage falls, made by rules."""

from __future__ import annotations

import pytest

from app.documents.answers import _check_sentence, range_comparison
from tests.unit.test_final_hard_test_answers import ROW_10, ROW_20, ROW_30, TABLE, passage

Q15 = "Who approves a 15% discount?"


@pytest.mark.parametrize(
    ("quote", "question", "said"),
    [
        (ROW_20, Q15, "Your 15% is in the row “Above 10% up to 20%”."),
        (ROW_20, "who approves 20 percent off?", "Your 20% is in the row “Above 10% up to 20%”."),
        (ROW_30, "Who approves a 20% discount?", None),  # "above 20%" does not include 20
        (ROW_10, Q15, None),
        # Another amount may change which row applies, or the question is negated.
        (ROW_20, "A 12% discount and one free month: who approves?", None),
        (ROW_20, "Who does not approve a 15% discount?", None),
        ("Discounts above 10% need approval.", Q15, None),  # not a table row
    ],
)
def test_where_the_asked_percentage_falls_in_a_row(
    quote: str, question: str, said: str | None
) -> None:
    assert range_comparison(quote, question) == said


def test_the_8b_draft_with_15_percent_is_published_as_the_row() -> None:
    drafted = {
        "text": "A 15% discount is approved by the Regional Sales Director.",
        "cites": ["s1"],
        "quote": ROW_20,
    }
    checked = _check_sentence(drafted, {"s1": passage(TABLE)}, Q15, [])
    assert isinstance(checked, dict), checked
    assert checked["text"] == (
        "Sales Discount Approval Policy: “Above 10% up to 20% | The Regional Sales"
        " Director”. Your 15% is in the row “Above 10% up to 20%”."
    )
    assert checked["compared"] == "Above 10% up to 20% | The Regional Sales Director"
    # The wrong row is still refused.
    wrong = {**drafted, "quote": ROW_30}
    refused = _check_sentence(wrong, {"s1": passage(TABLE)}, Q15, [])
    assert isinstance(refused, str) and "does not include 15%" in refused
