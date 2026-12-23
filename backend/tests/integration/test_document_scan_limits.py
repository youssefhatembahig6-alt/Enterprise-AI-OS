"""Review of plan PR 7: more matching records than one scan reads, and records too long for
it, on real PostgreSQL with the documents pack. No answer may call an edition the newest, the
only one or the one in force when another one was left out (``checked.MAX_SOURCES`` records,
``checked.MAX_CHARS`` characters)."""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterator
from datetime import date
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.documents import checked
from app.main import create_app
from tests.integration.conftest import DbHarness, disposable_database, document_settings, login
from tests.integration.coverage_support import EVERYONE, FINANCE, HIDDEN, Q3_REPORT, budget, seed
from tests.integration.report_support import Stream, ask
from tests.integration.test_document_coverage import Counting, refusal, words

READER = "niletech/finance-reader"
MANY = checked.MAX_SOURCES + 2


def report(period: str, amount: str) -> str:
    return Q3_REPORT.replace("Q3 2026", period).replace("$119,354,905.00", amount)


def long(body: str) -> str:
    """The same text with an appendix that makes it longer than one scan reads."""

    line = "This appendix repeats the delivery notes of the period, without any amount.\n\n"
    return body + "\n" + line * (checked.MAX_CHARS // len(line) + 1)


def month(name: str, amount: str) -> str:
    return (
        f"# {name} management report\n\nPeriod: {name}. Currency: USD.\n\n"
        f"Total sales in {name} were {amount} from 9 orders.\n"
    )


DOCS: dict[str, tuple[str, str, str]] = {
    # 62 versions of one report: the last one is in force.
    **{
        f"may-{n}": (
            FINANCE,
            f"May 2026 management report v{n}",
            month("May 2026", f"${1_000_000 + n:,}.00"),
        )
        for n in range(1, MANY + 1)
    },
    # 62 reports with the same name, and nothing that says which one stands.
    **{
        f"april-{n}": (
            FINANCE,
            "April 2026 management report",
            month("April 2026", "$2,000,001.00" if n == 1 else "$2,000,000.00"),
        )
        for n in range(1, MANY + 1)
    },
    # A corrected edition too long to read, beside the readable first one.
    "q1": (FINANCE, "NileTech Sales Report Q1 2026", report("Q1 2026", "$3,000,000.00")),
    "q1-corrected": (
        FINANCE,
        "NileTech Sales Report Q1 2026 (corrected)",
        long(report("Q1 2026", "$3,333,333.00")),
    ),
    # A newer quarter too long to read: the readable one is not the latest.
    "q2": (FINANCE, "NileTech Sales Report Q2 2026", report("Q2 2026", "$4,000,000.00")),
    "q3-long": (FINANCE, "NileTech Sales Report Q3 2026", long(report("Q3 2026", "$5,000,000.00"))),
    # The board's own long edition, which the finance reader must not learn of.
    "q2-hidden": (
        HIDDEN,
        "NileTech Sales Report Q2 2026 (restated)",
        long(report("Q2 2026", "$4,444,444.00")),
    ),
    "budget": (
        FINANCE,
        "Engineering budget and spend FY2026",
        budget("Engineering", [(100, 50), (100, 50), (100, 50), (100, 90)]),
    ),
    "budget-long": (
        FINANCE,
        "Legal budget and spend FY2026",
        long(budget("Legal", [(100, 50), (100, 50), (100, 50), (100, 150)])),
    ),
    "cfo": (EVERYONE, "Leadership team", "# Leadership\n\n- Chief Financial Officer: Mona Adel\n"),
    "cfo-long": (
        EVERYONE,
        "Leadership changes",
        long("# Leadership changes\n\n- Chief Financial Officer: Omar Zaki\n"),
    ),
}


@pytest.fixture(scope="module")
def seeded(
    stub_http_url: str, qdrant_url: str, tmp_path_factory: pytest.TempPathFactory
) -> Iterator[tuple[TestClient, DbHarness]]:
    with disposable_database(seed=True) as db:
        settings = document_settings(
            db,
            stub_http_url,
            qdrant_url,
            str(tmp_path_factory.mktemp("objects")),
            "ts" + uuid.uuid4().hex[:8],
        )
        with TestClient(create_app(settings)) as client:
            seed(client, db, DOCS)
            workflow(client).deps.today = lambda: date(2026, 12, 23)
            yield client, db
            client.app.state.documents._qdrant.delete_collection(  # type: ignore[attr-defined]
                workflow(client).collection()
            )


def workflow(client: TestClient) -> Any:
    return client.app.state.report_runner.documents_workflow  # type: ignore[attr-defined]


@pytest.fixture
def put(
    seeded: tuple[TestClient, DbHarness], monkeypatch: pytest.MonkeyPatch
) -> Callable[..., Stream]:
    client, db = seeded

    def question(asked: str, who: str = READER) -> Stream:
        fake = Counting({})
        monkeypatch.setattr(workflow(client).deps, "model", fake)
        monkeypatch.setattr(client.app.state, "model", fake)  # type: ignore[attr-defined]
        stream = ask(client, login(client, db, who), asked, mode="documents")
        assert "restated" not in stream.raw or who != READER
        return stream

    return question


def private_reason(db: DbHarness, stream: Stream) -> Any:
    with db.owner_engine.connect() as conn:
        return conn.execute(
            text("SELECT stats ->> 'private_reason' FROM report_runs WHERE id = :r"),
            {"r": stream.run_id},
        ).scalar_one()


def incomplete(db: DbHarness, stream: Stream) -> None:
    code, message = refusal(stream)
    assert code == "no_sources" and "could not read every document" in message, stream.raw
    assert private_reason(db, stream) == "report_scan_incomplete"
    assert "$" not in stream.raw


def test_the_newest_of_more_versions_than_one_scan_reads_is_the_one_quoted(put: Any) -> None:
    said = words(put("Read the May 2026 management report and give its sales total."))
    assert f"$1,000,0{MANY}.00" in said and f"v{MANY}" in said, said
    assert said.count("$1,0") == 1  # and no other version's figure
    assert "and 56 more" in said and len(said) < 1_500, said


def test_more_reports_of_one_name_than_one_scan_reads_are_not_summed_up(
    seeded: Any, put: Any
) -> None:
    incomplete(seeded[1], put("Read the April 2026 management report and give its sales total."))


@pytest.mark.parametrize(
    "question",
    [
        "What was revenue in the Q1 2026 sales report?",
        "What was revenue in the latest quarterly sales report?",
        "What was Q1 2026 revenue according to the sales report, and does it match the order"
        " register?",
    ],
)
def test_an_edition_too_long_to_read_leaves_no_edition_in_force(
    seeded: Any, put: Any, question: str
) -> None:
    incomplete(seeded[1], put(question))


def test_an_edition_the_employee_may_not_open_is_not_mentioned(put: Any) -> None:
    mine = put("What was revenue in the Q2 2026 sales report?")
    assert "$4,000,000.00" in words(mine) and "could not read" not in mine.raw
    board = put("What was revenue in the Q2 2026 sales report?", who="niletech/board-member")
    assert "$4,000,000.00" not in board.raw and "$4,444,444.00" not in words(board)


def test_budgets_say_that_a_record_was_not_read(put: Any) -> None:
    said = words(put("Which departments went over budget in any quarter of FY2026?"))
    raw = put("Were any budgets exceeded in FY2026?").raw
    for body in (said, raw):
        assert "could not read every matching document" in body, body
        assert "No department" not in body and '"No.' not in body


def test_one_of_two_leadership_records_is_not_the_only_one(put: Any) -> None:
    for question in ("Who is our CFO?", "Do our records agree on the CFO?"):
        stream = put(question)
        assert "Only one document" not in stream.raw and "Yes." not in stream.raw
        assert "could not read every document that mentions this role" in stream.raw
