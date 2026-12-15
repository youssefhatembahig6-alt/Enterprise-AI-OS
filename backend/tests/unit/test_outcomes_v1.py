"""Synthetic checks of outcome accounting only."""

import pytest

from app.evaluation.outcomes_v1 import Observation, Outcome, metrics


@pytest.mark.parametrize("outcome", list(Outcome))
def test_only_permission_refusals_count_for_denied_requests(outcome: Outcome) -> None:
    result = metrics([Observation(outcome, denied=True, strict=True, reviewed=True)])
    expected = float(outcome == Outcome.REFUSAL)
    assert result["permission_refusal_accuracy"] == result["strict_accuracy"] == expected
    assert result["reviewed_accuracy"] == expected
    assert result["technical_failure_rate"] == float(
        outcome in (Outcome.INFRA_FAILURE, Outcome.MODEL_FAILURE)
    )


def test_neither_review_nor_strict_can_override_missing_evidence() -> None:
    row = Observation(
        Outcome.ANSWER,
        strict=True,
        reviewed=True,
        required_sources=frozenset({"a", "b"}),
        cited=frozenset({"a"}),
    )
    result = metrics([row])
    assert result["citation_completeness"] == 0.5
    assert (
        result["citation_reopening"]
        == result["reviewed_accuracy"]
        == result["strict_accuracy"]
        == 0
    )
    assert result["permission_refusal_accuracy"] is None


def test_review_and_sql_are_independent() -> None:
    rows = [
        Observation(Outcome.ANSWER, reviewed=True, sql_required=True, sql_correct=True),
        Observation(Outcome.ANSWER, strict=True, sql_required=True, sql_correct=False),
        Observation(Outcome.REFUSAL, denied=True, leaked=True),
    ]
    result = metrics(rows)
    assert result["sql_correctness"] == 0.5
    assert result["reviewed_accuracy"] == result["leakage_rate"] == 1 / 3
    assert result["strict_accuracy"] == 0
    assert all(value is None for value in metrics([]).values())
