"""A time window ("Core Hours: 10:00-16:00") and the services a question asks the company
offers: worked out by fixed rules around verified quotes. Synthetic passages only."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from app.documents.answers import (
    DocumentAnswerWorkflow,
    _check_sentence,
    addresses_service,
    asked_services,
    mandatory_window,
    not_verified_sentence,
    window_comparison,
    with_window_verdict,
)
from app.reporting.model_client import CheckResult

LINE = "- Core Hours: 10:00-16:00"
TYPED = "core hrs? can i start at 11 every day"


def passage(span: str, title: str = "Remote Work Policy", **extra: Any) -> dict[str, Any]:
    return {
        "source_id": "s1",
        "document_id": "00000000-0000-0000-0000-000000000001",
        "title": title,
        "span_text": span,
        "char_start": 0,
        "prefix": "",
        "heading_path": [],
        "version": 1,
        "generation": 1,
        "point_id": "00000000-0000-0000-0000-000000000002",
        "page": None,
        "text_sha256": "sha",
        **extra,
    }


def said(quote: str, question: str) -> str | None:
    found = window_comparison(quote, question)
    return found.sentence if found else None


# -- Q6: core hours -----------------------------------------------------------------------


@pytest.mark.parametrize(
    "question",
    [TYPED, "What are core hours, and can I start work at 11 every day?", "start at 11am?"],
)
def test_starting_at_11_misses_the_first_hour_of_core_hours(question: str) -> None:
    assert said(LINE, question) == "Starting at 11:00 would miss the first hour."


def test_the_10_oclock_boundary_covers_core_hours() -> None:
    for question in ("can i start at 10", "can I start at 10:00?", "can i start at 10am"):
        assert said(LINE, question) == "Starting at 10:00 covers core hours from the start."
    assert said(LINE, "start at 10:01") == "Starting at 10:01 would miss the first minute."
    assert (
        said(LINE, "can i start at 9:30") == "Starting at 09:30 covers core hours from the start."
    )


def test_inside_the_window_is_a_different_question_from_starting_then() -> None:
    assert said(LINE, "is 11 within core hours?") == "11:00 is within core hours."
    assert said(LINE, "is 10:00 within core hours?") == "10:00 is within core hours."
    assert said(LINE, "is 16:00 within core hours") == "16:00 is when core hours end."
    assert said(LINE, "is 6pm inside core hours?") == "18:00 is outside core hours."


def test_finishing_and_longer_gaps() -> None:
    assert said(LINE, "can i leave at 3pm") == "Finishing at 15:00 would miss the last hour."
    assert said(LINE, "finish at 16:00 ok?") == "Finishing at 16:00 covers core hours to the end."
    assert said(LINE, "start at 10:30") == "Starting at 10:30 would miss the first 30 minutes."
    assert said(LINE, "can i start at 12") == "Starting at 12:00 would miss the first 2 hours."
    assert said(LINE, "start at 5pm?") == "Starting at 17:00 would miss all of core hours."


def test_a_time_with_two_usual_readings_is_asked_back() -> None:
    assert said(LINE, "can i start at 7 every day") == "Did you mean 07:00 or 19:00 by “7”?"
    found = window_comparison(LINE, "can i start at 7 every day")
    assert found is not None and not found.missed
    # With am or pm, or in 24 hours, there is one reading.
    assert said(LINE, "can i start at 7am") == "Starting at 07:00 covers core hours from the start."


def test_no_comparison_without_one_certain_time() -> None:
    assert said(LINE, "can i start at 9 or 11") is None  # which one is theirs to say
    assert said(LINE, "can't I start at 11") is None
    assert said(LINE, "what are core hours?") is None
    assert said(LINE, "can i take 11 days off") is None
    assert said("- Max Remote Days Per Week: 3", TYPED) is None


def test_the_window_sentence_keeps_its_citation_and_no_unchecked_verdict() -> None:
    span = "## Stated Values\n\n- Core Hours: 10:00-16:00\n- Max Remote Days Per Week: 3\n"
    for text_ in ("No. You must start by 10:00.", "Core hours are 10:00 to 16:00."):
        sentence = {"text": text_, "cites": ["s1"], "quote": LINE}
        checked = _check_sentence(sentence, {"s1": passage(span)}, TYPED, [])
        assert isinstance(checked, dict)
        assert checked["text"] == (
            "Remote Work Policy: “Core Hours: 10:00-16:00”. "
            "Starting at 11:00 would miss the first hour."
        )
        assert checked["compared"] == "Core Hours: 10:00-16:00"  # what the checker judges
        assert checked["quote"] == "- Core Hours: 10:00-16:00"
        assert span[checked["char_start"] : checked["char_end"]] == checked["quote"]


def test_a_no_needs_verified_language_that_makes_availability_mandatory() -> None:
    window = {"text": "Remote Work Policy: ...", "quote": LINE, "window": {}}
    window["window"] = {"missed": True, "name": "core hours"}
    must = {"text": "...", "quote": "Employees must be available online during core hours."}
    expected = {"text": "...", "quote": "Employees are expected to be online during core hours."}
    assert mandatory_window("core hours", must["quote"])
    assert not mandatory_window("core hours", expected["quote"])
    assert with_window_verdict(TYPED, [window, must])[0]["text"].startswith("No. ")
    assert not with_window_verdict(TYPED, [window, expected])[0]["text"].startswith("No")
    assert not with_window_verdict(TYPED, [window])[0]["text"].startswith("No")
    covered = {**window, "window": {"missed": False, "name": "core hours"}}
    assert not with_window_verdict(TYPED, [covered, must])[0]["text"].startswith("No")


# -- Q12: services ------------------------------------------------------------------------

SERVICES = passage(
    "## Services\n\n"
    "- Systems Integration — Connect existing systems without replacing them.\n"
    "- Cloud Migration — Move workloads with a documented rollback path at every stage.\n",
    title="About Example Co",
    prefix="About Example Co > Services",
    heading_path=["About Example Co", "Services"],
)
CLOUD_LINE = "- Cloud Migration — Move workloads with a documented rollback path at every stage."


def test_both_services_asked_are_kept_in_any_order_and_words() -> None:
    assert asked_services("do you guys do cloud migration and also mobile apps?") == (
        "cloud migration",
        "mobile apps",
    )
    assert asked_services(
        "Do you provide cloud migration and mobile app development services?"
    ) == (
        "cloud migration",
        "mobile app development",
    )
    assert asked_services("does the company offer mobile app development and cloud migration?") == (
        "mobile app development",
        "cloud migration",
    )
    # A paraphrase that is not the prompt's example.
    assert asked_services("can your team build data dashboards as well as iPhone apps?") == (
        "data dashboards",
        "iPhone apps",
    )
    assert asked_services("do you do cloud migration?") == ()
    assert asked_services("how many leave days and sick days do I get?") == ()


def test_a_service_is_addressed_only_where_the_quote_says_it_is_offered() -> None:
    assert addresses_service("cloud migration", CLOUD_LINE, SERVICES)
    assert not addresses_service("mobile app development", CLOUD_LINE, SERVICES)
    # Named in an unrelated context: not an answer about offering it.
    mixed = "Example Co offers cloud migration. Engineers log their hours in mobile apps."
    assert addresses_service("cloud migration", mixed, passage(mixed))
    assert not addresses_service("mobile apps", mixed, passage(mixed))
    one = "Example Co offers cloud migration, and staff log hours in mobile apps."
    assert not addresses_service("mobile apps", one, passage(one))
    # A services list line outside a services section is just a mention.
    assert not addresses_service("cloud migration", CLOUD_LINE, passage(CLOUD_LINE))
    both = "We also build mobile applications for retail clients."
    assert addresses_service("mobile app development", both, passage(both))


class _Stub(SimpleNamespace):
    pass


def run_verify(question: str, sentences: list[dict[str, Any]], *sources: dict[str, Any]) -> Any:
    """``DocumentAnswerWorkflow.verify`` then ``build_answer`` with a checker double that
    passes every pair: what is published, without a database."""

    stats: dict[str, Any] = {}
    stub: Any = _Stub(
        kind="documents",
        max_drafts=3,
        deps=SimpleNamespace(
            model=SimpleNamespace(
                check=lambda pairs, cancel=None: [CheckResult(0.97, 0, 0)] * len(pairs)
            ),
            settings=SimpleNamespace(checker_entailment_threshold=0.5),
        ),
        _stat=lambda state, key, value: None,
        _stats_for=lambda state: stats,
        _status=lambda *a, **k: None,
        _token=lambda state: None,
    )
    stub._without_unconfirmed_verdicts = (
        lambda *a: DocumentAnswerWorkflow._without_unconfirmed_verdicts(stub, *a)
    )
    stub._similarity = lambda state: None
    stub.citation = lambda *a: DocumentAnswerWorkflow.citation(stub, *a)
    stub.citation_fields = lambda *a: {}
    by_id = {s["source_id"]: s for s in sources}
    state: dict[str, Any] = {
        "question": question,
        "passages": list(by_id.values()),
        "sentences": sentences,
        "answer_attempt": 1,
    }
    state.update(DocumentAnswerWorkflow.verify(stub, state))  # type: ignore[arg-type]
    answer, _ = DocumentAnswerWorkflow.build_answer(stub, state)  # type: ignore[arg-type]
    return answer


def cloud(
    text_: str = "Yes. Example Co offers Cloud Migration with a documented rollback path.",
) -> dict[str, Any]:
    return {"text": text_, "cites": ["s1"], "quote": CLOUD_LINE}


def test_q12_publishes_the_cited_cloud_claim_and_says_mobile_apps_were_not_verified() -> None:
    question = "Do you provide cloud migration and mobile app development services?"
    answer = run_verify(question, [cloud()], SERVICES)
    assert [a["text"] for a in answer] == [
        "Example Co offers Cloud Migration with a documented rollback path.",
        "I couldn\u2019t verify mobile app development in the documents I checked.",
    ]
    assert answer[0]["citations"] == ["c1"] and answer[1]["citations"] == []
    assert not any(a["text"].startswith(("Yes", "No")) for a in answer)


def test_reversed_order_names_the_unverified_service() -> None:
    question = "does the company offer mobile app development and cloud migration?"
    texts = [a["text"] for a in run_verify(question, [cloud()], SERVICES)]
    assert texts[-1] == "I couldn\u2019t verify mobile app development in the documents I checked."
    assert len(texts) == 2


def test_cloud_support_with_an_unrelated_mobile_mention_still_leaves_mobile_unverified() -> None:
    span = "Example Co offers cloud migration for enterprise clients. Engineers log their hours in mobile apps."
    source = passage(span, title="About Example Co")
    sentence = {"text": "Yes, Example Co offers cloud migration.", "cites": ["s1"], "quote": span}
    question = "do you guys do cloud migration and also mobile apps?"
    texts = [a["text"] for a in run_verify(question, [sentence], source)]
    assert texts == [
        "Example Co offers cloud migration.",
        "I couldn\u2019t verify mobile app development in the documents I checked.",
    ]


def test_verified_support_for_both_services_adds_nothing() -> None:
    span = (
        "## Services\n\n"
        "- Cloud Migration — Move workloads with a documented rollback path at every stage.\n"
        "- Mobile App Development — Build iOS and Android apps for field teams.\n"
    )
    source = {**SERVICES, "span_text": span}
    mobile = {
        "text": "Example Co offers Mobile App Development for field teams.",
        "cites": ["s1"],
        "quote": "- Mobile App Development — Build iOS and Android apps for field teams.",
    }
    question = "do you guys do cloud migration and also mobile apps?"
    texts = [a["text"] for a in run_verify(question, [cloud(), mobile], source)]
    assert len(texts) == 2
    assert not any("couldn\u2019t verify" in t for t in texts)
    assert not any(t.startswith("Yes") for t in texts)


def test_a_one_service_question_keeps_its_yes() -> None:
    texts = [a["text"] for a in run_verify("do you do cloud migration?", [cloud()], SERVICES)]
    assert texts == ["Yes. Example Co offers Cloud Migration with a documented rollback path."]


def test_q6_through_verify_keeps_one_cited_window_sentence() -> None:
    span = "- Core Hours: 10:00-16:00\n- Max Remote Days Per Week: 3\n"
    sentence = {"text": "Core hours are 10:00-16:00.", "cites": ["s1"], "quote": LINE}
    answer = run_verify(TYPED, [sentence, dict(sentence)], passage(span))
    assert [a["text"] for a in answer] == [
        "Remote Work Policy: “Core Hours: 10:00-16:00”. "
        "Starting at 11:00 would miss the first hour."
    ]
    assert answer[0]["citations"] == ["c1"]


def test_the_unverified_service_is_named_as_work_and_never_denied() -> None:
    assert not_verified_sentence("mobile apps") == (
        "I couldn\u2019t verify mobile app development in the documents I checked."
    )
    assert not_verified_sentence("mobile app development") == (
        "I couldn\u2019t verify mobile app development in the documents I checked."
    )
    assert not_verified_sentence("data dashboards") == (
        "I couldn\u2019t verify data dashboards in the documents I checked."
    )
