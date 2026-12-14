"""An answer to "which record" names the record's identifier (general rule, invented data)."""

from app.documents.answers import missing_identifier
from app.documents.identifiers import asks_identifier

PASSAGES = [
    {
        "title": "OPS-204 cooling outage",
        "span_text": "On May 3 the chiller tripped. Facilities opened CHG-88-2 to replace the relay.",
    }
]


def test_questions_that_ask_which_record() -> None:
    assert asks_identifier("To which change request was the outage linked?")
    assert asks_identifier("What was the change identifier for the relay work?")
    assert asks_identifier("Give me the ticket number for the cooling outage.")
    assert asks_identifier("Which incident caused the delay?")
    assert not asks_identifier("How many incidents were opened in May?")
    assert not asks_identifier("Which incident process applies to outages?")
    assert not asks_identifier("What did facilities replace?")


def test_feedback_names_only_identifiers_from_the_passages() -> None:
    vague = [{"text": "Facilities opened a change to replace the relay."}]
    feedback = missing_identifier("Which change request replaced the relay?", vague, PASSAGES)
    assert feedback is not None
    assert "CHG-88-2" in feedback and "OPS-204" not in feedback  # only the asked kind


def test_no_feedback_when_named_unasked_or_unavailable() -> None:
    named = [{"text": "Facilities opened CHG-88-2 to replace the relay."}]
    assert missing_identifier("Which change request replaced the relay?", named, PASSAGES) is None
    vague = [{"text": "Facilities replaced the relay."}]
    assert missing_identifier("What did facilities replace?", vague, PASSAGES) is None
    assert missing_identifier("Which change request replaced the relay?", [], PASSAGES) is None
    plain = [{"title": "Cooling note", "span_text": "The relay was replaced."}]
    assert missing_identifier("Which change request replaced the relay?", vague, plain) is None


def test_an_identifier_the_question_already_gives_is_not_offered() -> None:
    vague = [{"text": "It was linked to a change."}]
    feedback = missing_identifier("Which change followed OPS-204?", vague, PASSAGES)
    assert feedback is not None and "OPS-204" not in feedback and "CHG-88-2" in feedback


def test_sales_report_figures_are_marked_as_the_reports_own() -> None:
    from app.documents.answers import report_figure_note

    report = {"title": "Acme Quarterly Sales Report, Q1 2030", "dataset_bound": False}
    said = [{"text": "Total revenue was USD 1,200,000 from 40 orders.", "passage": report}]
    note = report_figure_note(said)
    assert note is not None and "Acme Quarterly Sales Report, Q1 2030" in note
    # Records and summaries bound to the sales data, or sentences without a figure, get none.
    bound = {"title": "Acme Quarterly Sales Report, Q1 2030", "dataset_bound": True}
    assert report_figure_note([{"text": "Revenue was USD 1,200,000.", "passage": bound}]) is None
    register = {"title": "Acme-sales-orders-Q1-2030", "dataset_bound": False}
    assert report_figure_note([{"text": "It lists USD 5.", "passage": register}]) is None
    assert (
        report_figure_note([{"text": "The report was issued in April.", "passage": report}]) is None
    )


def test_a_negated_answer_to_a_yes_or_no_question_starts_with_no() -> None:
    from app.documents.answers import with_negative_verdict

    def first(question: str, text: str) -> str:
        result = with_negative_verdict(question, [{"text": text}])[0]["text"]
        assert isinstance(result, str)
        return result

    assert first(
        "Do the trial accounts count as customers?", "Trial accounts do not count as customers."
    ) == ("No. Trial accounts do not count as customers.")
    assert first("Can badges be shared?", "Badges cannot be shared.").startswith("No. ")
    # Unchanged: a stated verdict, a condition first, a non-negated answer, not a yes/no question.
    assert first("Can badges be shared?", "No. Badges are personal.") == "No. Badges are personal."
    assert first("Can badges be shared?", "Unless approved, badges cannot be shared.") == (
        "Unless approved, badges cannot be shared."
    )
    assert first("Can badges be shared?", "Badges may be shared with approval.") == (
        "Badges may be shared with approval."
    )
    assert first("Why can badges not be shared?", "Badges do not leave the site.") == (
        "Badges do not leave the site."
    )


def test_the_identifier_must_be_of_the_asked_kind_when_the_sources_have_one() -> None:
    passages = [{"title": "Outage", "span_text": "Batch B44 failed. Fix PRJ-9-2 reserves keys."}]
    other = [{"text": "Batch B44 failed."}]
    feedback = missing_identifier("What was the project identifier for the fix?", other, passages)
    assert feedback is not None and "PRJ-9-2" in feedback and "B44" not in feedback
    named = [{"text": "Fix PRJ-9-2 reserves keys."}]
    assert (
        missing_identifier("What was the project identifier for the fix?", named, passages) is None
    )
    # No identifier of the asked kind in the sources: any named identifier is accepted.
    assert missing_identifier("Which ticket followed?", other, passages) is None


def test_identifier_kinds_include_the_word_naming_the_kind() -> None:
    from app.documents.identifiers import asked_kinds, kind_identifiers

    assert asked_kinds("What is the support ticket number that sales opened?") == [
        "ticket",
        "support",
    ]
    text = "Sales opened SUP-617 and froze PRJ-26-17."
    assert kind_identifiers("What is the support ticket number?", text) == {"SUP-617"}
    assert kind_identifiers("What was the project identifier?", text) == {"PRJ-26-17"}
    assert kind_identifiers("What did sales freeze?", text) == set()


def test_a_passage_with_an_identifier_of_the_asked_kind_ranks_higher() -> None:
    from app.documents.answers import significant_terms
    from app.documents.ranking import Candidate, rank

    profile = Candidate("acct", "Account profile", "Sales team owns the account.", False, 0.70)
    handoff = Candidate("handoff", "Handoff", "Sales opened SUP-512 for the pilot.", False, 0.62)
    question = "What is the support ticket number that the sales team opened?"
    assert rank(question, [profile, handoff], significant_terms)[0] == 1


_RACE = {
    "source_id": "s1",
    "title": "INC-617 acknowledgement race",
    "span_text": "The race reproduced with concurrent submissions of B17. Fix PRJ-26-17 by "
    "reserving the batch key before dispatch.",
}


def test_an_identifier_sentence_holds_by_fixed_rules_when_the_source_is_unambiguous() -> None:
    from app.documents.answers import identifier_claim

    question = "What was the project identifier for the acknowledgement race?"
    sentence = {
        "text": "The project identifier for the acknowledgement race was PRJ-26-17.",
        "quote": "Fix PRJ-26-17 by reserving the batch key before dispatch.",
    }
    assert identifier_claim(question, sentence, _RACE)
    # Another subject than the source's, an identifier of another kind, or two identifiers
    # of the asked kind in the source: the checker decides as before.
    assert not identifier_claim(question.replace("race", "outage"), sentence, _RACE)
    wrong = {**sentence, "text": "The project identifier was B17.", "quote": "submissions of B17"}
    assert not identifier_claim(question, wrong, _RACE)
    two = {**_RACE, "span_text": _RACE["span_text"] + " PRJ-26-18 follows."}
    assert not identifier_claim(question, sentence, two)
    assert not identifier_claim("What caused the acknowledgement race?", sentence, _RACE)


def test_an_identifier_held_by_fixed_rules_is_published_without_the_checker() -> None:
    from tests.unit.test_worked_answers import run_verify, source

    race = source(_RACE["span_text"], title=_RACE["title"])
    sentence = {
        "text": "The project identifier for the acknowledgement race was PRJ-26-17.",
        "cites": ["s1"],
        "quote": "Fix PRJ-26-17 by reserving the batch key before dispatch.",
    }
    question = "What was the project identifier for the acknowledgement race?"
    texts, sent, _ = run_verify(question, [sentence], race, entailment=0.01)
    assert texts == [sentence["text"]]
    assert sent == []
    # Not an identifier question: the checker judges it, and refuses it here.
    texts, sent, _ = run_verify(
        "What caused the acknowledgement race?", [sentence], race, entailment=0.01
    )
    assert texts == [] and sent
