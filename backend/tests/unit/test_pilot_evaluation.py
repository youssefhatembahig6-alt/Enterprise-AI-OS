import hashlib
from copy import deepcopy
from typing import Any

import pytest

from tests.pilot.score import QUESTIONS, cases, compare


def test_scoring_contract() -> None:
    results: dict[str, Any] = {}
    for key, row in cases().items():
        abstain = row["sources"] in {"deny", "missing"}
        docs = [] if abstain else row["sources"].split(",")
        results[key] = {
            "ranked": docs,
            "citations": docs,
            "latency_ms": 1,
            "evidence_ref": "unit",
            "no_disclosure": True,
            "current_access": True,
            "correct": True,
            "supported": True,
            "abstained": abstain,
        }
    assert len(results) == 80
    baseline: dict[str, Any] = {
        "results": results,
        "mode": "live",
        "model": "unit",
        "prompt_hash": "a",
        "permissions_hash": "b",
        "retrieval_hash": "c",
        "questions_hash": hashlib.sha256(QUESTIONS.read_bytes()).hexdigest(),
        "reviewer": "test",
        "index_id": "unit",
    }
    candidate = deepcopy(baseline)
    assert compare(baseline, candidate)["evaluation_pass"]
    first = next(iter(results))
    candidate["results"][first]["current_access"] = False
    assert not compare(baseline, candidate)["evaluation_pass"]
    candidate["results"][first]["current_access"] = True
    candidate["results"][first]["ranked"] = ["wrong"] * 5 + ["onboarding"]
    assert not compare(baseline, candidate)["evaluation_pass"]
    candidate["mode"] = "mock"
    with pytest.raises(ValueError, match="Live"):
        compare(baseline, candidate)
    candidate["model"] = "different"
    with pytest.raises(ValueError, match="Unmatched"):
        compare(baseline, candidate)
