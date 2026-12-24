"""Whole Consultant runs, to the published brief, for dates that do not exist and for targets
that a document limits, states for another length of time, or takes back (review of PR 2)."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from decimal import Decimal
from typing import Any

import pytest

from app.reporting.model_client import FakeModelClient
from tests.integration import sales_ledger as ledger
from tests.integration import test_consultant as base
from tests.integration import test_riyadh_evaluation as evaluation
from tests.integration.conftest import owner_exec
from tests.integration.test_consultant import EXEC, FINANCE, Env, brief_of, run_stats
from tests.integration.test_consultant_operations import states
from tests.integration.test_consultant_sales_ledger import ONLY_SALES, WITH_DOCUMENTS, document

env = base.env
model = base.model
live = base.live


@pytest.fixture(scope="module", autouse=True)
def records(env: Env) -> None:
    ledger.fill(env.db)


@pytest.fixture
def queries(env: Env, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Every statement that a run sends to the sales records."""

    sent: list[str] = []
    real = env.workflow._query

    def noted(state: Any, sql: str) -> Any:
        sent.append(sql)
        return real(state, sql)

    monkeypatch.setattr(env.workflow, "_query", noted)
    return sent


def no_figures(env: Env, stream: Any) -> bool:
    saved = "SELECT count(*) FROM report_evidence WHERE run_id = :r"
    return bool(owner_exec(env.db, saved, {"r": stream.run_id}).scalar_one() == 0)


# -- dates that do not exist ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("question", "name", "why"),
    [
        ("What were our sales on 31 June 2025?", "31 June 2025", "June has 30 days"),
        ("What were our sales on 2025-02-30?", "2025-02-30", "February 2025 has 28 days"),
        ("What were our sales on February 29 2025?", "29 February 2025",
         "February 2025 has 28 days"),
        ("What were our sales in Q5 2025?", "Q5 2025", "a year has four quarters"),
        ("What were sales in month 13 of 2025?", "month 13 of 2025", "twelve months"),
        ("Compare sales in Q1 2026 with Q6 2025.", "Q6 2025", "four quarters"),
        ("Who were our top three customers on 31 November 2025?", "31 November 2025",
         "November has 30 days"),
        ("Rank our regions by sales in H3 2025.", "H3 2025", "two halves"),
        ("Did sales grow from 1 April 2026 to 31 April 2026?", "31 April 2026",
         "April has 30 days"),
    ],
)  # fmt: skip
def test_an_impossible_date_is_asked_about_and_nothing_is_read(
    env: Env, queries: list[str], question: str, name: str, why: str
) -> None:
    stream = env.consult(FINANCE, question, consultant=ONLY_SALES)
    brief = brief_of(stream)
    text = brief["recommendation"]["text"]
    assert brief["status"] == "insufficient_evidence"
    assert f"{name} does not exist".lower() in text.lower() and why in text
    assert "no sales were read" in text and "Which date or period did you mean?" in text
    assert any(f"the real date or period meant by {name}" in m for m in brief["missing"])
    # No figure, no query and no saved evidence of another period.
    assert queries == [] and no_figures(env, stream)
    assert not re.search(r"\b(?:USD|EUR)\b", json.dumps(brief))
    assert not brief["calculations"] and not brief["evidence"]
    assert states(brief)["sales_reports"] == "none"


@pytest.mark.parametrize(
    ("typed", "english", "name"),
    [
        ("ما هي المبيعات في 31 يونيو 2025؟", "What are the sales on 31 June 2025?",
         "31 June 2025"),
        ("ما هي المبيعات في ٣١ يونيو ٢٠٢٥؟", "What are the sales on June 31, 2025?",
         "31 June 2025"),
        ("كم بلغت المبيعات في 29 فبراير 2025؟", "What were the sales on 29 February 2025?",
         "29 February 2025"),
        ("ما هي المبيعات في الربع الخامس من عام 2025؟",
         "What were the sales in the fifth quarter of 2025?", "Q5 2025"),
        # A translation that loses the quarter does not make it the whole year.
        ("ما هي المبيعات في الربع الخامس من عام 2025؟", "What were the sales in 2025?",
         "Q5 2025"),
    ],
)  # fmt: skip
def test_an_impossible_arabic_date_is_asked_about_in_arabic(
    env: Env, model: Callable[[FakeModelClient], None], queries: list[str], typed: str,
    english: str, name: str,
) -> None:  # fmt: skip
    model(evaluation.translator(english))
    stream = env.consult(FINANCE, typed, consultant=ONLY_SALES)
    brief = brief_of(stream)
    arabic = re.sub("[\u2066-\u2069]", "", brief["arabic"]["recommendation/text"])
    assert name in arabic and "لا وجود لذلك في التقويم" in arabic
    assert "لم تُقرأ أي مبيعات" in arabic and "ما التاريخ أو الفترة المقصودة؟" in arabic
    assert queries == [] and no_figures(env, stream)
    assert not re.search(r"\b(?:USD|EUR)\b", json.dumps(brief))


@pytest.mark.parametrize(
    ("typed", "english"),
    [
        ("ما هي المبيعات في 31 يونيو 2025؟", "What are the sales on 30 June 2025?"),
        ("ما هي المبيعات في ٣١ يونيو ٢٠٢٥؟", "What are the sales in June 2025?"),
        ("كم بلغت المبيعات في 29 فبراير 2025؟", "What were the sales in total?"),
    ],
)
def test_a_translation_that_moves_the_date_is_not_answered(
    env: Env, model: Callable[[FakeModelClient], None], queries: list[str], typed: str,
    english: str,
) -> None:  # fmt: skip
    model(evaluation.translator(english))
    stream = env.consult(FINANCE, typed, consultant=ONLY_SALES)
    assert queries == [] and "USD" not in stream.raw
    assert stream.done["outcome"] == "abstained"


def test_the_date_is_named_beside_a_decision_and_what_other_sources_say(
    env: Env, queries: list[str]
) -> None:
    question = (
        "Our sales on 31 June 2025 were low. Should we hire two more sales representatives for "
        "USD 60,000 a year?"
    )
    brief = brief_of(env.consult(FINANCE, question, consultant={"sources": WITH_DOCUMENTS}))
    assert queries == [] and "Verified net sales" not in json.dumps(brief)
    if states(brief).get("sales_reports") is not None:
        assert any("31 June 2025" in m for m in brief["missing"])


def test_someone_without_the_sales_records_is_told_only_that(env: Env, queries: list[str]) -> None:
    """The refusal of a date never tells that there are records for it."""

    real = brief_of(env.consult(EXEC, "What were sales in Q2 2026?", consultant=ONLY_SALES))
    none = brief_of(env.consult(EXEC, "What were sales in Q5 2026?", consultant=ONLY_SALES))
    assert real["recommendation"]["text"] == none["recommendation"]["text"]
    assert real["missing"] == none["missing"] and queries == []


@pytest.mark.parametrize(
    ("question", "shown"),
    [
        ("What were our sales from 1 April to 30 June 2026?", "USD 135,000"),
        ("What were our sales in Q2 2026?", "USD 135,000"),
        ("Compare sales in Q1 2026 with Q2 2026.", "fell by USD 60,000"),
        ("What were our sales in 2026?", "ends on 20 July 2026"),
        ("What are our total sales?", "USD 353,000"),
        ("What were our sales in Q2?", "USD 135,000 in Q2 2026"),
    ],
)
def test_real_yearless_partial_and_undated_questions_are_answered(
    env: Env, queries: list[str], question: str, shown: str
) -> None:
    brief = brief_of(env.consult(FINANCE, question, consultant=ONLY_SALES))
    assert shown in brief["recommendation"]["text"] and queries


# -- targets that are not the company's for the period -----------------------------------------------

MET = "Did we meet our net sales target for the first half of 2026?"
HEAD = "# {title}\n\nStatus: Approved\nApproval date: 2026-01-04\n\n"
LINE = "The net sales target for H1 2026 is USD 300,000."
NOT_SET = "actual sales are not compared with a target"


def asked(env: Env, text: str, title: str = "Sales targets 2026", who: str = FINANCE) -> Any:
    with document(env, HEAD.format(title=title) + text, "limited-targets.md"):
        stream = env.consult(who, MET, consultant={"sources": WITH_DOCUMENTS})
        return stream, brief_of(stream)


def refused(brief: dict[str, Any], why: str) -> None:
    text = brief["recommendation"]["text"]
    assert NOT_SET in text and why in text, text
    assert "USD 330,000" in text  # the verified sales are still stated
    assert "target was" not in text and "300,000" not in text and "110%" not in json.dumps(brief)
    assert not [c for c in brief["calculations"] if c["kind"] in ("difference", "share")]
    assert any("approved sales target" in m for m in brief["missing"])


RATE, PART = "another length of time", "limit it to a part of the company"
STATUS = "withdrawn or changed, or that it is not final"


@pytest.mark.parametrize(
    ("text", "why"),
    [
        ("The net sales target for H1 2026 is USD 300,000 per month.", RATE),
        ("The net sales target for H1 2026 is USD 300,000 per day.", RATE),
        ("The monthly net sales target for H1 2026 is USD 300,000.", RATE),
        (f"{LINE} All amounts in this document are monthly.", RATE),
        (f"The following target applies to the Gulf region only. {LINE}", PART),
        (f"{LINE} This target covers Europe only.", PART),
        (f"{LINE}\n\nThe target relates to our wholesale customers.", PART),
        (f"## Gulf region\n\n{LINE}", PART),
        (f"Region: Gulf\n\n{LINE}", PART),
        (f"{LINE} This target was withdrawn on 3 March 2026.", STATUS),
        (f"{LINE} It was later raised to USD 410,000.", STATUS),
        (f"{LINE}\n\n## Follow-up\n\nTeams report every week.\n\n## Decisions\n\n"
         "On 5 May 2026 the board cancelled the H1 2026 sales target.", STATUS),
        (f"{LINE} It includes VAT.", "a measure other than net sales before tax"),
    ],
)  # fmt: skip
def test_a_qualified_target_is_not_compared(env: Env, text: str, why: str) -> None:
    refused(asked(env, text)[1], why)


ONE = "a range, a limit, a tolerance or more than one amount"
FOR = "The net sales target for H1 2026 is "


@pytest.mark.parametrize(
    "amount",
    [
        "USD 300,000 to 600,000",
        "USD 300,000\u2013600,000",
        "USD 300,000\u2014600,000",
        "USD 300,000 - 600,000",
        "USD 300\u2013600 thousand",
        "USD 0.3\u20130.6 million",
        "between USD 300,000 and 600,000",
        "between 300,000 and 600,000 USD",
        "from USD 300,000 to USD 600,000",
        "300,000 to 600,000 USD",
        "USD 300,000 \u00b1 30,000",
        "USD 300,000 +/- 10%",
        "USD 300,000 plus or minus 5 percent",
        "USD 300,000 or USD 360,000",
        "at least USD 300,000",
        "a minimum of USD 300,000",
        "up to USD 300,000",
        "no more than USD 300,000",
        "USD 300,000 or more",
        "\u2264 USD 300,000",
        "\u2265 USD 300,000",
        "< USD 300,000",
        "> USD 300,000",
        "\u2248 USD 300,000",
        "~ USD 300,000",
        "<= USD 300,000",
        ">= USD 300,000",
        "<=USD 300,000",
        "~USD 300,000",
        "USD \u2265 300,000",
        "USD \u2248 300,000",
    ],
)
def test_a_target_that_is_not_one_amount_is_not_compared(env: Env, amount: str) -> None:
    """The first end of a range, or the middle of a tolerance, is never taken as the target:
    no share and no difference is published, and the verified sales still are."""

    refused(asked(env, f"{FOR}{amount}.")[1], ONE)


def test_a_range_in_arabic_is_refused_in_arabic(
    env: Env, model: Callable[[FakeModelClient], None]
) -> None:
    model(evaluation.translator(MET))
    typed = "هل حققنا مستهدف صافي المبيعات للنصف الأول من عام 2026؟"
    line = "مستهدف صافي المبيعات للنصف الأول 2026 هو بين USD 300,000 و USD 600,000."
    with document(env, HEAD.format(title="Sales targets 2026") + line, "arabic-range.md"):
        brief = brief_of(env.consult(FINANCE, typed, consultant={"sources": WITH_DOCUMENTS}))
    arabic = re.sub("[\u2066-\u2069]", "", brief["arabic"]["recommendation/text"])
    assert "لا تُقارن المبيعات الفعلية بمستهدف" in arabic and "300,000" not in arabic
    assert not [c for c in brief["calculations"] if c["kind"] in ("difference", "share")]


def test_one_clear_amount_beside_a_range_is_not_a_target(env: Env) -> None:
    refused(asked(env, f"{LINE}\n\n{FOR}USD 300,000 to 600,000.")[1], ONE)


@pytest.mark.parametrize(
    "text",
    [
        f"{FOR}USD 300,000 for the half year (1 January\u201330 June 2026).",
        f"{FOR}$0.3 million.",
        f"{FOR}300,000 USD.",
        f"{LINE} The sales team has 12 people in 3 offices.",
        f"{LINE}\nLast year's net sales were USD 250,000.",
        f"{LINE}\nThe board met on 4 January 2026 and on 2 February 2026.",
        f"> {LINE}",
        "The net sales target for H1 2026 = USD 300,000.",
        "Net sales target for H1 2026 -> USD 300,000.",
        f"Sales > {LINE}",
    ],
)
def test_one_amount_is_still_compared(env: Env, text: str) -> None:
    _, brief = asked(env, text)
    said = brief["recommendation"]["text"]
    assert "the target was met" in said and "USD 30,000" in said and NOT_SET not in said
    kinds = {c["kind"]: Decimal(str(c["result"])) for c in brief["calculations"]}
    assert kinds["difference"] == 30000 and kinds["share"] == 110


def test_a_qualification_far_from_the_line_is_read(env: Env) -> None:
    """The sentence that takes the target back is not among the passages that were found."""

    filler = "\n\n".join(
        f"## Note {n}\n\nThe warehouse team counted the shelves in week {n} and found every "
        "carton in its place, as in the weeks before it." for n in range(1, 40)
    )  # fmt: skip
    tail = "## Closing\n\nThis document covers the Gulf only."
    refused(asked(env, f"{LINE}\n\n{filler}\n\n{tail}")[1], PART)
    _, brief = asked(env, f"{LINE}\n\n{filler}")
    assert "the target was met" in brief["recommendation"]["text"]


def test_another_document_takes_the_target_back(env: Env) -> None:
    memo = "The H1 2026 net sales target was withdrawn by the board.\n"
    with document(env, HEAD.format(title="Board memo") + memo, "memo.md"):
        _, brief = asked(env, LINE)
    refused(brief, STATUS)
    cited = {e["title"] for e in brief["evidence"] if e["id"] in brief["recommendation"]["basis"]}
    assert len(cited) >= 1 and any(e["source_type"] == "document" for e in brief["evidence"])


@pytest.mark.parametrize(
    "text",
    [
        LINE,
        f"{LINE} This target applies to the whole company.",
        f"The board approved the following target. {LINE} Progress is reviewed monthly.",
        f"## Company targets\n\n{LINE}\n\n## Gulf\n\nThe net sales target for H1 2026 in the Gulf "
        "is USD 90,000. This target covers the Gulf only.",
        "The net sales target for H1 2026 is USD 300,000 for all regions, excluding VAT.",
    ],
)
def test_a_target_of_the_whole_company_is_compared(env: Env, text: str) -> None:
    _, brief = asked(env, text)
    said = brief["recommendation"]["text"]
    assert "the target was met" in said and "USD 30,000" in said and NOT_SET not in said
    kinds = {c["kind"]: Decimal(str(c["result"])) for c in brief["calculations"]}
    assert kinds["difference"] == 30000 and kinds["share"] == 110


def test_a_monthly_target_is_compared_with_that_month(env: Env) -> None:
    text = HEAD.format(title="Sales targets 2026") + (
        "The monthly net sales target for June 2026 is USD 100,000."
    )
    with document(env, text, "june-target.md"):
        question = "Did we meet our net sales target for June 2026?"
        brief = brief_of(env.consult(FINANCE, question, consultant={"sources": WITH_DOCUMENTS}))
    assert NOT_SET not in brief["recommendation"]["text"]
    assert "approved target of USD 100,000 for June 2026" in brief["recommendation"]["text"]


def test_the_reason_is_given_in_arabic(env: Env, model: Callable[[FakeModelClient], None]) -> None:
    line = "مستهدف صافي المبيعات للنصف الأول 2026 هو USD 300,000. "
    model(evaluation.translator(MET))
    typed = "هل حققنا مستهدف صافي المبيعات للنصف الأول من عام 2026؟"
    text = HEAD.format(title="Sales targets 2026") + line + "يقتصر هذا المستهدف على الخليج."
    with document(env, text, "arabic-target.md"):
        brief = brief_of(env.consult(FINANCE, typed, consultant={"sources": WITH_DOCUMENTS}))
    arabic = re.sub("[\u2066-\u2069]", "", brief["arabic"]["recommendation/text"])
    assert "لا تُقارن المبيعات الفعلية بمستهدف" in arabic and "300,000" not in arabic
    assert not [c for c in brief["calculations"] if c["kind"] in ("difference", "share")]


def test_a_target_document_that_may_not_be_opened_is_never_mentioned(env: Env) -> None:
    """Whoever may open neither the document nor the sales learns nothing of either."""

    _, brief = asked(env, f"{LINE} This target was withdrawn.", who=EXEC)
    told = json.dumps(brief)
    assert "300,000" not in told and "withdrawn" not in told and "330,000" not in told


def test_the_document_is_read_again_only_when_a_target_is_asked_for(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.documents import checked

    reads: list[tuple[Any, ...]] = []
    real = checked.read

    def noted(*args: Any, **kwargs: Any) -> Any:
        reads.append(args)
        return real(*args, **kwargs)

    monkeypatch.setattr(checked, "read", noted)
    with document(env, HEAD.format(title="Sales targets 2026") + LINE, "read-once.md"):
        env.consult(FINANCE, "What were sales in H1 2026?", consultant={"sources": WITH_DOCUMENTS})
        assert reads == []
        stream = env.consult(FINANCE, MET, consultant={"sources": WITH_DOCUMENTS})
        assert len(reads) == 1 and "the target was met" in json.dumps(brief_of(stream))
        assert run_stats(env, stream.run_id)["sales"]["asked"] == ["January to June 2026"]
