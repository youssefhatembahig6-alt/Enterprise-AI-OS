"""Synthetic arithmetic evidence for the document verification and publication boundary."""

import json
from typing import Any

import pytest

from app.documents import answers as am
from app.reporting.prompts import MalformedOutput
from tests.unit.test_worked_answers import run_verify, source

NORTH = "Northern shipment count was 11."
TOTAL = "Company shipment count was 40."
QUESTION = "What was the northern share of all shipments?"


def claim(**extra: Any) -> dict[str, Any]:
    return {
        "text": "11 divided by 40 is 27.5%.",
        "quote": NORTH,
        "cites": ["s1", "s2"],
        "calc": {"op": "divide", "args": ["11", "40"], "result": "27.5%", **extra},
    }


def check(item: dict[str, Any], body: str = TOTAL) -> dict[str, Any] | str:
    return am._check_worked(item, {"s1": source(NORTH), "s2": source(body, "s2")}, QUESTION)


def test_exact_secondary_span_survives_parsing_and_verification() -> None:
    raw = json.dumps({"answerable": True, "sentences": [claim(support={"s2": TOTAL})]})
    _, sentences = am.parse_answer(raw)
    prefix = "A different value was 85. "
    second = dict(
        source(prefix + TOTAL + " Some context.", "s2"), char_start=83, version=4, generation=9
    )
    texts, _, state = run_verify(QUESTION, sentences, source(NORTH), second)
    assert texts == [claim()["text"]]
    wf = object.__new__(am.DocumentAnswerWorkflow)
    answer, cites = wf.build_answer({"sentences": state["sentences"]})
    assert answer[0]["citations"] == ["c1", "c2"]
    assert cites["c1"]["quote"] == NORTH
    assert cites["c2"]["quote"] == TOTAL
    assert cites["c2"]["char_start"] == 83 + len(prefix)
    assert cites["c2"]["char_end"] == 83 + len(prefix + TOTAL)
    for key in ("version", "generation", "document_id", "point_id", "text_sha256"):
        assert cites["c2"][key] == second[key]


@pytest.mark.parametrize("support", [None, [], {"s2": 40}, {"s2": ""}, {"s2": ["bad"]}])
def test_malformed_support_fails_parsing(support: Any) -> None:
    with pytest.raises(MalformedOutput, match="invalid_calc"):
        am.parse_answer(json.dumps({"answerable": True, "sentences": [claim(support=support)]}))


@pytest.mark.parametrize(
    ("item", "body"),
    [
        (claim(support={"s3": TOTAL}), TOTAL),
        (claim(support={"s2": TOTAL}), "Company shipment count was 41."),
        (claim(support={"s2": TOTAL}), TOTAL + " " + TOTAL),
        (claim(support={"s2": TOTAL[:-1]}), "Company shipment count was 400."),
        (claim(support={"s2": TOTAL[:-1]}), "Company shipment count was 40.5."),
        (claim(), "The total is unknown. There are 40 offices."),
        (claim(), "The total was 55 and the number of sites was 40."),
        (claim(), "Department count was 2."),
        (claim(), "Total for [name] was 40."),
        (claim(), "Company shipment count was 40%."),
        (claim() | {"cites": ["s1", "missing"]}, TOTAL),
        (claim() | {"quote": "Other information."}, TOTAL),
    ],
)
def test_invalid_or_unrelated_support_is_refused(item: dict[str, Any], body: str) -> None:
    assert isinstance(check(item, body), str)


def test_secondary_quote_does_not_authorize_an_extra_claim() -> None:
    quote = "Company shipment count was 40 across 8 offices."
    item = claim(support={"s2": quote})
    item["text"] += " It took 8 months."
    assert isinstance(check(item, quote), str)


def test_legacy_simple_fact_and_repeated_cites() -> None:
    done = check(claim() | {"cites": ["s2", "s1", "s2"]})
    assert isinstance(done, dict)
    assert [s["quote"] for s in done["also"]] == [TOTAL]
    assert done["also"][0]["arg_indices"] == [1]


def test_duplicate_sentences_keep_every_secondary_source_once() -> None:
    first = check(claim())
    other = am._check_worked(
        claim() | {"cites": ["s1", "s3"]},
        {"s1": source(NORTH), "s3": source(TOTAL, "s3")},
        QUESTION,
    )
    assert isinstance(first, dict) and isinstance(other, dict)
    merged = am.merged_repeats([first, other, first])
    assert len(merged) == 1
    assert [s["passage"]["source_id"] for s in merged[0]["also"]] == ["s2", "s3"]


def test_secondary_date_remains_cited() -> None:
    start, end = "The outage started May 3.", "Service returned May 7."
    item = {
        "text": "Service returned after 4 days.",
        "quote": start,
        "cites": ["s1", "s2"],
        "calc": {"op": "days_between", "args": ["May 3", "May 7"], "result": "4"},
    }
    done = am._check_worked(item, {"s1": source(start), "s2": source(end, "s2")}, "How many days?")
    assert isinstance(done, dict)
    assert done["also"][0]["quote"] == end


def test_partial_primary_amount_cannot_stand_for_a_larger_value() -> None:
    item = claim() | {"quote": NORTH[:-1]}
    done = am._check_worked(
        item, {"s1": source(NORTH[:-1] + "0."), "s2": source(TOTAL, "s2")}, QUESTION
    )
    assert isinstance(done, str)
