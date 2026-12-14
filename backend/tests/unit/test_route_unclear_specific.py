"""A long, specific question the model's reading calls unclear is searched for in the
documents; a vague one still gets the clarifying question."""

from app.chat.routing import route_chat
from app.chat.understanding import Reading

UNCLEAR = Reading(about="unclear", question=None)


def test_specific_question_goes_to_documents() -> None:
    route = route_chat(
        "Does the number after Analytics Workspace tell us its release date?", None, UNCLEAR
    )
    assert (route.route, route.reason) == ("documents", "model_unclear_specific")


def test_vague_or_short_question_is_clarified() -> None:
    for q in ("Can you tell me more about that thing we discussed?", "and the other one?"):
        assert route_chat(q, None, UNCLEAR).route == "clarify", q


def test_without_documents_it_is_clarified() -> None:
    q = "Does the number after Analytics Workspace tell us its release date?"
    assert route_chat(q, frozenset({"general"}), UNCLEAR).route == "clarify"


def test_report_denials_stay_with_the_report_authorizer() -> None:
    from app.api.reports import _choose, _Read

    for question in (
        "Give me sales in last quarter",
        "What were fulfilled net sales in Q4 2025?",
        "Show sales by region for 2025",
    ):
        route, _, _ = _choose(question, _Read(question), None, True, lambda: False)
        assert route.route == "report"


def test_profile_order_counts_can_still_use_authorized_documents() -> None:
    from app.api.reports import _choose, _Read

    question = "How many orders did Seaside Trading place?"
    read = _Read(question, Reading(about="sales", question=question))
    assert _choose(question, read, None, True, lambda: False)[0].route == "documents"
    assert _choose(question, read, None, True, lambda: True)[0].route == "report"
    assert (
        _choose(question, read, frozenset({"sales_reports"}), True, lambda: False)[0].route
        == "report"
    )
