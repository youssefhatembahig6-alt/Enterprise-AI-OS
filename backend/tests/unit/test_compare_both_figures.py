"""A question that compares two periods gets both periods' figures, not only the gap."""

from decimal import Decimal

from app.reporting import analysis as an
from app.reporting.requirements import _COMPARE


def _change() -> an.Fact:
    return an.Fact(
        "Net sales rose from USD 100.00 in Q1 2026 to USD 130.00 in Q2 2026, a change of USD 30.00 (30.0%).",
        "",
        (Decimal(100), Decimal(130), Decimal(30)),
        (Decimal("30.0"),),
        ("Q1 2026", "Q2 2026"),
        (),
        "change",
        1,
    )


def test_a_comparison_adds_the_change_when_only_the_gap_was_written() -> None:
    summary = ["Q2 2026 was higher than Q1 2026 by USD 30.00 (30.0%)."]
    assert an.required_facts([_change()], summary, compare=True) == [_change()]
    assert an.required_facts([_change()], summary) == []


def test_nothing_is_added_when_both_figures_are_written() -> None:
    summary = [
        "Net sales were USD 100.00 in Q1 2026 and USD 130.00 in Q2 2026, USD 30.00 (30.0%) more."
    ]
    assert an.required_facts([_change()], summary, compare=True) == []


def test_comparison_wording() -> None:
    assert _COMPARE.search("Compare fulfilled net sales in Q1 2026 and Q2 2026.")
    assert _COMPARE.search("Which quarter was higher, Q1 or Q2 2026?")
    assert not _COMPARE.search("What were net sales in Q2 2026?")
