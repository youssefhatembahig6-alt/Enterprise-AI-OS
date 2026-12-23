"""Review of plan PR 7: what an answer says about a document it does not cite follows that
document's permissions, a scan that could not read every edition claims none, and a report's
figure is compared with the order register only for who may read both.

Real PostgreSQL, Qdrant and the vendored sales dataset, with the fake model."""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import date
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, text
from sqlalchemy.engine import Engine

from app.main import create_app
from app.reporting import service
from tests.integration.conftest import (
    DbHarness,
    disposable_database,
    document_settings,
    login,
    owner_exec,
    tenant_packs,
)
from tests.integration.coverage_support import EVERYONE, FINANCE, HIDDEN, Q3_REPORT, budget, seed
from tests.integration.document_support import auth
from tests.integration.report_support import Stream, ask, replay
from tests.integration.test_document_coverage import Counting, refusal, words

READER = "niletech/finance-reader"
MISSING = "niletech/sales-reader"  # may query the register, and opens no finance document


def report(period: str, amount: str) -> str:
    return Q3_REPORT.replace("Q3 2026", period).replace("$119,354,905.00", amount)


# The audit's two figures: the report's USD 119,354,905 and the register's USD 94,086,051.
# The register file has control totals, so the whole quarter counts as covered.
Q3_NET = "94,086,051.00"
Q3_ORDERS = f"""NileTech sales orders
Q3 2026 fulfilled sales
3 orders | USD {Q3_NET} net
Includes fulfilled orders dated July 1 through September 30, regardless of invoice status.
The following pages list all 4 Q3 2026 orders by order date.
Order Order date Status Net Tax Gross
SO-920001 2026-07-01 FULFILLED 94,000,000.00 0.00 94,000,000.00
SO-920002 2026-08-10 FULFILLED 86,000.00 0.00 86,000.00
SO-920003 2026-09-20 PENDING 500.00 0.00 500.00
SO-920004 2026-09-30 FULFILLED 51.00 0.00 51.00
NileTech 0.1.6 / USD
"""
Q1_NET = "80,934,385.00"  # the vendored dataset's fulfilled net sales for Q1 2026
DOCS: dict[str, tuple[str, str, str]] = {
    "q1": (FINANCE, "NileTech Sales Report Q1 2026", report("Q1 2026", f"${Q1_NET}")),
    "q2": (FINANCE, "NileTech Sales Report Q2 2026", report("Q2 2026", "$1,000.00")),
    "q3": (FINANCE, "NileTech Sales Report Q3 2026", Q3_REPORT),
    "q3-old": (
        FINANCE,
        "NileTech Sales Report Q3 2026 (superseded)",
        report("Q3 2026", "$118,000,000.00"),
    ),
    "gross": (
        FINANCE,
        "NileTech Sales Report Q4 2025",
        "# NileTech Sales Report Q4 2025\n\nGross sales were $5,000.00.\n",
    ),
    "early": (FINANCE, "NileTech Sales Report Q1 2019", report("Q1 2019", "$7,000.00")),
    "euro": (FINANCE, "NileTech Sales Report Q3 2025", report("Q3 2025", "EUR 9,000.00")),
    "q3-orders": (FINANCE, "Order lines July to September 2026", Q3_ORDERS),
    "hidden": (HIDDEN, "NileTech Sales Report Q4 2026", report("Q4 2026", "$177,077,707.00")),
    "budget": (
        FINANCE,
        "Engineering budget and spend FY2026",
        budget("Engineering", [(100, 50), (100, 50), (100, 50), (100, 150)]),
    ),
    # Nothing in it can be read as a quarter, so the answer names it as not compared.
    "budget-odd": (
        FINANCE,
        "Astronomy budget and spend FY2026",
        "# Astronomy budget and spend FY2026\n\nThe figures follow next month.\n",
    ),
    "door": (
        FINANCE,
        "Archive vault door procedure",
        "# Archive vault door procedure\n\nThe archive vault door opens with a badge. Badge in"
        " and badge out.\n",
    ),
    "cfo": (EVERYONE, "Leadership team", "# Leadership\n\n- Chief Financial Officer: Mona Adel\n"),
    "cfo-old": (
        FINANCE,
        "Finance handover 2025",
        "# Handover\n\nUntil 1 May 2025 the Chief Financial Officer was Omar Zaki.\n",
    ),
}

# Months that the register has orders for, so only the report's own words stand against a
# comparison.
QUALIFIED = {
    "August 2024": "(forecast)",
    "September 2024": "(target)",
    "October 2024": "(budget)",
    "November 2024": "(projected)",
    "January 2025": "(gross)",
    "February 2025": "(North America only)",
    "March 2025": "(not actual)",
}
PLAIN_MONTH, NOTED_MONTH, UNSETTLED_MONTH = "December 2024", "April 2025", "June 2025"
FORECASTS = "The figures below are forecasts."
UNSETTLED = f"{UNSETTLED_MONTH} figures are preliminary until the year-end audit."


def monthly(month: str, after: str = "", note: str = "") -> tuple[str, str, str]:
    title = f"NileTech Monthly Sales Report {month}"
    total = f"Total revenue was $125,000.00{after and f' {after}'}."
    return FINANCE, title, "\n\n".join(filter(None, [f"# {title}", note, total])) + "\n"


DOCS |= {month: monthly(month, after) for month, after in QUALIFIED.items()}
DOCS |= {
    PLAIN_MONTH: monthly(PLAIN_MONTH),
    NOTED_MONTH: monthly(NOTED_MONTH, note=FORECASTS),
    UNSETTLED_MONTH: monthly(UNSETTLED_MONTH, note=UNSETTLED),
}


@pytest.fixture(scope="module")
def review_db() -> Iterator[DbHarness]:
    from app.business_data.loader import import_sales_dataset
    from app.business_data.model import normalize
    from app.business_data.source import verify_vendored

    with disposable_database(seed=True) as db:
        source = verify_vendored()
        import_sales_dataset(db.owner_engine, source, normalize(source), environment="test")
        yield db


Seeded = tuple[TestClient, dict[str, str]]


@pytest.fixture(scope="module")
def seeded(
    review_db: DbHarness,
    stub_http_url: str,
    qdrant_url: str,
    tmp_path_factory: pytest.TempPathFactory,
) -> Iterator[Seeded]:
    settings = document_settings(
        review_db,
        stub_http_url,
        qdrant_url,
        str(tmp_path_factory.mktemp("objects")),
        "tr" + uuid.uuid4().hex[:8],
        REPORT_DATABASE_URL=review_db.report_url,
    )
    with TestClient(create_app(settings)) as client:
        ids = seed(client, review_db, DOCS)
        workflow(client).deps.today = lambda: date(2026, 12, 23)
        yield client, ids
        client.app.state.documents._qdrant.delete_collection(  # type: ignore[attr-defined]
            workflow(client).collection()
        )


def workflow(client: TestClient) -> Any:
    return client.app.state.report_runner.documents_workflow  # type: ignore[attr-defined]


@pytest.fixture
def use(
    seeded: Seeded, monkeypatch: pytest.MonkeyPatch
) -> Callable[[dict[str, list[Any]]], Counting]:
    def model(script: dict[str, list[Any]]) -> Counting:
        fake = Counting(script)
        monkeypatch.setattr(workflow(seeded[0]).deps, "model", fake)
        monkeypatch.setattr(seeded[0].app.state, "model", fake)  # type: ignore[attr-defined]
        return fake

    return model


FIN_21 = "Which departments went over budget in any quarter of FY2026?"


def trp_06(period: str) -> str:
    return (
        f"What was {period} revenue according to the quarterly sales report, and does it match"
        " the order register?"
    )


# -- changes of permission, and where they strike -------------------------------------------

Change = Callable[[DbHarness, str], Any]


@contextmanager
def deleted(db: DbHarness, document_id: str) -> Iterator[None]:
    change = "UPDATE documents SET deleted_at = {} WHERE id = :d"
    owner_exec(db, change.format("now()"), {"d": document_id})
    try:
        yield
    finally:
        owner_exec(db, change.format("NULL"), {"d": document_id})


@contextmanager
def denied(db: DbHarness, resource_id: str, action: str = "resource.read") -> Iterator[None]:
    """A new deny grant for the reader on one resource: a permission that changed."""

    tenant = db.foundation.tenants["niletech"]
    who = {"t": tenant.id, "r": resource_id, "u": tenant.users["finance-reader"].id, "a": action}
    owner_exec(
        db,
        "INSERT INTO resource_grants (tenant_id, resource_id, user_id, effect, action)"
        " VALUES (:t, :r, :u, 'deny', :a)",
        who,
    )
    try:
        yield
    finally:
        owner_exec(
            db,
            "DELETE FROM resource_grants WHERE tenant_id = :t AND resource_id = :r"
            " AND user_id = :u AND effect = 'deny' AND action = :a",
            who,
        )


@contextmanager
def left_the_team(db: DbHarness, _: str) -> Iterator[None]:
    tenant = db.foundation.tenants["niletech"]
    who = {
        "t": tenant.id,
        "g": tenant.groups["finance-team"].id,
        "u": tenant.users["finance-reader"].id,
    }
    owner_exec(
        db,
        "DELETE FROM group_memberships WHERE tenant_id = :t AND group_id = :g AND user_id = :u",
        who,
    )
    try:
        yield
    finally:
        owner_exec(
            db,
            "INSERT INTO group_memberships (tenant_id, group_id, user_id) VALUES (:t, :g, :u)",
            who,
        )


CHANGES: dict[str, Change] = {
    "revoked": left_the_team,
    "deleted": deleted,
    "denied": denied,
}

# (what the text is, question, the document it speaks of without citing it, words of it)
UNCITED: list[tuple[str, str, str, tuple[str, ...]]] = [
    (
        "clarification",
        "What revenue did the quarterly report publish?",
        "early",
        ("Q1 2019", "Q3 2025", "Which report"),
    ),
    (
        "note",
        "What was revenue in the Q3 2026 sales report?",
        "q3-old",
        ("superseded", "119,354,905"),
    ),
    ("gap", FIN_21, "budget-odd", ("Astronomy", "Engineering exceeded")),
    (
        "refusal",
        "How do I get access to the archive vault room?",
        "door",
        ("how to apply for access",),
    ),
]


def cited_ids(stream: Stream) -> set[str]:
    return {f.data["document_id"] for f in stream.of("citation") if "document_id" in f.data}


@pytest.mark.parametrize("change", CHANGES)
@pytest.mark.parametrize("case", UNCITED, ids=[c[0] for c in UNCITED])
def test_text_about_an_uncited_document_follows_its_permission(
    seeded: Seeded,
    review_db: DbHarness,
    use: Any,
    monkeypatch: pytest.MonkeyPatch,
    case: Any,
    change: str,
) -> None:
    _, question, key, told = case
    client, ids = seeded
    use({})
    token = login(client, review_db, READER)
    stream = ask(client, token, question, mode="documents")
    assert all(w in stream.raw for w in told), stream.raw
    assert ids[key] not in cited_ids(stream)  # only spoken of
    url = f"/api/v1/runs/{stream.run_id}"
    assert replay(client, token, str(stream.run_id)).frames == stream.frames

    # After publication: the replay and the stored run show nothing of it any more.
    with CHANGES[change](review_db, ids[key]):
        again = replay(client, token, str(stream.run_id))
        assert "access_revoked" in again.raw
        assert not any(w in again.raw for w in told)
        assert not again.of("token") and not again.of("citation") and not again.of("done")
        stored = client.get(url, headers=auth(token))
        assert not any(w in stored.text for w in told), stored.text
    assert client.get(url, headers=auth(token)).status_code == 200  # and it comes back

    # After retrieval and before publication: it is never published.
    held: list[Any] = []

    def before(node: str, _: Any) -> None:
        if node in ("publish", "finish") and not held:
            held.append(CHANGES[change](review_db, ids[key]))
            held[0].__enter__()

    monkeypatch.setattr(workflow(client).deps, "before_node", before)
    try:
        late = ask(client, token, question, mode="documents")
    finally:
        held[0].__exit__(None, None, None)
    assert late.done["outcome"] != "published" and not late.of("token")
    assert not any(w in late.raw for w in told), late.raw
    with review_db.owner_engine.connect() as conn:
        row = conn.execute(
            text("SELECT status, result FROM report_runs WHERE id = :r"), {"r": late.run_id}
        ).one()
    assert row.status != "published" and row.result is None


@pytest.mark.parametrize("case", UNCITED, ids=[c[0] for c in UNCITED])
def test_another_version_of_an_uncited_document_before_publication(
    seeded: Seeded,
    review_db: DbHarness,
    use: Any,
    monkeypatch: pytest.MonkeyPatch,
    case: Any,
) -> None:
    """What was read is what must still be in force: a new version may say something else."""

    _, question, key, told = case
    client, ids = seeded
    use({})
    change = "UPDATE documents SET active_generation = active_generation {} 1 WHERE id = :d"
    done: list[str] = []

    def before(node: str, _: Any) -> None:
        if node in ("publish", "finish") and not done:
            done.append(node)
            owner_exec(review_db, change.format("+"), {"d": ids[key]})

    monkeypatch.setattr(workflow(client).deps, "before_node", before)
    try:
        late = ask(client, login(client, review_db, READER), question, mode="documents")
    finally:
        owner_exec(review_db, change.format("-"), {"d": ids[key]})
    assert done and not any(w in late.raw for w in told), late.raw


def test_a_change_between_two_events_ends_the_stream(
    seeded: Seeded, review_db: DbHarness, use: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each content event is authorized by itself, also for a document that is not cited."""

    client, ids = seeded
    use({})
    token = login(client, review_db, READER)
    stream = ask(client, token, FIN_21, mode="documents")
    total = len(stream.of("token")) + len(stream.of("citation"))
    real, calls = service.content_decision, []
    change = denied(review_db, ids["budget-odd"])

    def decide(*args: Any) -> Any:
        calls.append(1)
        if len(calls) == 2:
            change.__enter__()
        return real(*args)

    monkeypatch.setattr(service, "content_decision", decide)
    try:
        again = replay(client, token, str(stream.run_id))
    finally:
        change.__exit__(None, None, None)
    sent = len(again.of("token")) + len(again.of("citation"))
    assert sent == 1 < total and "access_revoked" in again.raw and not again.of("done")
    assert "Astronomy" not in again.raw


def test_a_refusal_that_speaks_of_no_document_is_not_tied_to_one(
    seeded: Seeded, review_db: DbHarness, use: Any
) -> None:
    client, _ = seeded
    use({})
    token = login(client, review_db, READER)
    hidden = ask(client, token, "What was revenue in the Q4 2026 sales report?", mode="documents")
    assert refusal(hidden)[0] == "no_sources" and "177,077,707" not in hidden.raw
    with review_db.owner_engine.connect() as conn:
        found = conn.execute(
            text("SELECT count(*) FROM report_run_sources WHERE run_id = :r"), {"r": hidden.run_id}
        ).scalar_one()
    assert found == 0  # nothing in the record tells that the hidden report exists
    with left_the_team(review_db, ""):
        assert refusal(replay(client, token, str(hidden.run_id))) == refusal(hidden)


# -- TRP-06: the report beside the register -------------------------------------------------

LIMITATION = "I could not compare this figure with the order register."


def columns(stream: Stream) -> list[dict[str, Any]]:
    return [f.data for f in stream.of("citation") if "evidence_id" in f.data]


@pytest.mark.parametrize("mode", ["auto", "documents"])
@pytest.mark.parametrize(
    ("period", "wanted"),
    [
        (
            "Q3 2026",  # the audited case
            [
                "$119,354,905.00",
                f"USD {Q3_NET}",
                "does not match",
                "USD 25,268,854.00 lower",
                "definition",
            ],
        ),
        ("Q1 2026", [f"${Q1_NET}", f"USD {Q1_NET}", "the same amount as the report"]),
        ("Q2 2026", ["$1,000.00", "USD 89,841,424.00", "USD 89,840,424.00 higher"]),
    ],
)
def test_the_report_and_the_register_are_compared_with_their_own_sources(
    seeded: Seeded, review_db: DbHarness, use: Any, period: str, wanted: list[str], mode: str
) -> None:
    client, ids = seeded
    model = use({})
    token = login(client, review_db, READER)
    stream = ask(client, token, trp_06(period), mode=mode)
    assert stream.done["outcome"] == "published", stream.raw
    said = words(stream)
    assert all(w in said for w in wanted), said
    assert LIMITATION not in said and "separate sources" in said
    assert (model.calls, model.embeds, model.checks) == ([], 0, 0)
    # One passage of the report and one stored figure of the register, each with its own source.
    assert len(stream.of("citation")) == 2 and len(cited_ids(stream)) == 1
    (figure,) = columns(stream)
    assert figure["column"] == "net_sales"
    evidence = client.get(f"/api/v1/evidence/{figure['evidence_id']}", headers=auth(token))
    assert evidence.status_code == 200, evidence.text
    with review_db.owner_engine.connect() as conn:
        run = conn.execute(
            text("SELECT resource_id, report_key FROM report_runs WHERE id = :r"),
            {"r": stream.run_id},
        ).one()
        spoken = conn.execute(
            text("SELECT document_id FROM report_run_sources WHERE run_id = :r"),
            {"r": stream.run_id},
        ).scalars()
        used = {str(i) for i in spoken}
    assert (
        run.resource_id == review_db.foundation.tenants["niletech"].resources["sales-reporting"].id
    )
    # The register's Q3 figure was loaded from a file, which its readers must still open.
    assert (ids["q3-orders"] in used) == (period == "Q3 2026")


def test_the_comparison_is_also_given_in_arabic(
    seeded: Seeded, review_db: DbHarness, use: Any
) -> None:
    client, _ = seeded
    model = use({"translate": [json.dumps({"english": trp_06("Q3 2026")})]})
    typed = (
        "كم كانت إيرادات الربع الثالث 2026 حسب تقرير المبيعات الربع سنوي، وهل تطابق سجل الطلبات؟"
    )
    stream = ask(client, login(client, review_db, READER), typed)
    arabic = "".join(str(f.data["arabic"]) for f in stream.of("token"))
    assert "$119,354,905.00" in arabic and f"USD {Q3_NET}" in arabic, stream.raw
    assert "أقل" in arabic and "مصدرين منفصلين" in arabic
    assert [p for p, _ in model.calls] == ["translate"]


def limited(stream: Stream) -> list[str]:
    """The answer when the register's figure is not shown: the report's own, and one fixed
    sentence."""

    assert stream.done["outcome"] == "published", stream.raw
    assert not columns(stream)
    assert "94,086,051" not in stream.raw and "25,268,854" not in stream.raw
    return [f.data["text"] for f in stream.of("token") if LIMITATION in f.data["text"]]


def test_the_limitation_is_the_same_whatever_the_reason(
    seeded: Seeded, review_db: DbHarness, use: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, _ = seeded
    use({})
    token = login(client, review_db, READER)
    question = trp_06("Q3 2026")
    dataset = str(review_db.foundation.tenants["niletech"].resources["sales-reporting"].id)
    said = []
    with denied(review_db, dataset, "dataset.query"):  # no permission on the register
        said.append(limited(ask(client, token, question)))
    packs = ["documents", "general", "actions", "code", "legal"]
    with tenant_packs(review_db, "niletech", packs):  # sales reports are switched off
        said.append(limited(ask(client, token, question)))
    with monkeypatch.context() as patch:  # no connection to the register at all
        patch.setattr(workflow(client).deps, "executor", None)
        said.append(limited(ask(client, token, question)))
    # A period without orders, and a report in another currency than the register.
    for period in ("Q1 2019", "Q3 2025"):
        (other,) = limited(ask(client, token, trp_06(period)))
        said.append([other.replace(period, "Q3 2026")])
    assert len({tuple(s) for s in said}) == 1 and len(said[0]) == 1, said
    assert not any(w in said[0][0] for w in ("permission", "allowed", "access", "no data"))


def test_a_gross_figure_is_not_compared_with_net_sales(
    seeded: Seeded, review_db: DbHarness, use: Any
) -> None:
    client, _ = seeded
    use({})
    token = login(client, review_db, READER)
    stream = ask(client, token, trp_06("Q4 2025"))
    assert "$5,000.00" in words(stream) and "gross" in words(stream) and not columns(stream)
    dataset = str(review_db.foundation.tenants["niletech"].resources["sales-reporting"].id)
    with denied(review_db, dataset, "dataset.query"):  # said before any permission is read
        assert words(ask(client, token, trp_06("Q4 2025"))) == words(stream)


def in_month(month: str) -> str:
    return (
        f"What was {month} revenue according to the monthly sales report, and does it match the"
        " order register?"
    )


def drafts(*said: str) -> list[str]:
    quote = "Total revenue was $125,000.00"  # cut before what the report adds to it
    return [
        json.dumps(
            {"answerable": True, "sentences": [{"text": t, "cites": ["s1"], "quote": quote}]}
        )
        for t in said
    ]


def test_a_plain_monthly_total_is_compared(seeded: Seeded, review_db: DbHarness, use: Any) -> None:
    client, _ = seeded
    model = use({})
    stream = ask(client, login(client, review_db, READER), in_month(PLAIN_MONTH))
    assert "$125,000.00" in words(stream) and "does not match" in words(stream), stream.raw
    assert len(columns(stream)) == 1 and model.calls == []


@pytest.mark.parametrize(("month", "qualifier"), QUALIFIED.items())
def test_a_qualified_total_keeps_its_words_and_is_not_compared(
    seeded: Seeded, review_db: DbHarness, use: Any, month: str, qualifier: str
) -> None:
    client, _ = seeded
    token = login(client, review_db, READER)
    bare = f"Total revenue in {month} was $125,000.00."
    model = use({"answer": drafts(bare, bare, bare)})
    dropped = ask(client, token, in_month(month))
    assert model.calls and bare not in dropped.raw and "$125,000.00" not in words(dropped)
    whole = f"Total revenue in {month} was $125,000.00 {qualifier}."
    use({"answer": drafts(bare, whole)})  # the first draft is sent back with the reason
    kept = ask(client, token, in_month(month))
    assert kept.done["outcome"] == "published", kept.raw
    assert f"$125,000.00 {qualifier}" in words(kept) and words(kept).count(LIMITATION) == 1
    for stream in (dropped, kept):
        assert not columns(stream) and "net sales of" not in stream.raw
        assert "does not match" not in stream.raw and "same amount" not in stream.raw


def test_a_note_that_all_figures_are_forecasts_is_said_with_the_figure(
    seeded: Seeded, review_db: DbHarness, use: Any
) -> None:
    client, ids = seeded
    use({"answer": drafts(f"Total revenue in {NOTED_MONTH} was $125,000.00.")})
    token = login(client, review_db, READER)
    stream = ask(client, token, in_month(NOTED_MONTH))
    assert stream.done["outcome"] == "published", stream.raw
    assert FORECASTS in words(stream) and words(stream).count(LIMITATION) == 1
    assert not columns(stream) and "does not match" not in stream.raw
    with denied(review_db, ids[NOTED_MONTH]):
        assert FORECASTS not in replay(client, token, str(stream.run_id)).raw


def test_preliminary_figures_are_compared_and_said_to_be_preliminary(
    seeded: Seeded, review_db: DbHarness, use: Any
) -> None:
    client, _ = seeded
    model = use({})
    stream = ask(client, login(client, review_db, READER), in_month(UNSETTLED_MONTH))
    assert UNSETTLED in words(stream) and "does not match" in words(stream), stream.raw
    assert len(columns(stream)) == 1 and model.calls == []
    assert len(stream.of("citation")) == 3  # the total, the register's row and the note


def test_a_comparison_whose_quote_is_qualified_is_not_published(
    seeded: Seeded, review_db: DbHarness, use: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The last check reads the cited words again, so a total taken wrongly stops there."""

    client, _ = seeded
    use({})

    def before(node: str, state: Any) -> None:
        if node == "verify" and state.get("planned"):
            passage = state["passages"][0]
            passage["span_text"] = passage["span_text"].replace(".00.", ".00 (forecast).")

    monkeypatch.setattr(workflow(client).deps, "before_node", before)
    monkeypatch.setattr("app.documents.answers.checked.problem", lambda *_: None)
    stream = ask(client, login(client, review_db, READER), in_month(PLAIN_MONTH))
    assert stream.done["outcome"] != "published" and "$125,000.00" not in words(stream)


def test_the_register_is_not_shown_in_place_of_a_report_that_cannot_be_opened(
    seeded: Seeded, review_db: DbHarness, use: Any
) -> None:
    client, _ = seeded
    use({})
    for who, period in ((READER, "Q4 2026"), (READER, "Q2 2018"), (MISSING, "Q3 2026")):
        stream = ask(client, login(client, review_db, who), trp_06(period))
        assert refusal(stream)[0] == "no_sources", stream.raw
        assert "94,086,051" not in stream.raw and "119,354,905" not in stream.raw
        assert "177,077,707" not in stream.raw


@pytest.mark.parametrize("lost", ["report", "register file", "dataset"])
def test_losing_either_source_hides_the_comparison(
    seeded: Seeded,
    review_db: DbHarness,
    use: Any,
    monkeypatch: pytest.MonkeyPatch,
    lost: str,
) -> None:
    client, ids = seeded
    use({})
    token = login(client, review_db, READER)
    dataset = str(review_db.foundation.tenants["niletech"].resources["sales-reporting"].id)

    def change() -> Any:
        if lost == "dataset":
            return denied(review_db, dataset, "dataset.query")
        return denied(review_db, ids["q3" if lost == "report" else "q3-orders"])

    figures = ("94,086,051", "119,354,905", "25,268,854")
    stream = ask(client, token, trp_06("Q3 2026"))
    (figure,) = columns(stream)
    row = f"/api/v1/evidence/{figure['evidence_id']}"
    assert "94086051" in client.get(row, headers=auth(token)).text
    with change():
        again = replay(client, token, str(stream.run_id))
        assert "access_revoked" in again.raw and not any(f in again.raw for f in figures)
        denial = client.get(row, headers=auth(token))
        assert denial.status_code in (403, 404) and not any(f in denial.text for f in figures)
    assert replay(client, token, str(stream.run_id)).frames == stream.frames
    held: list[Any] = []

    def before(node: str, _: Any) -> None:
        if node == "publish" and not held:
            held.append(change())
            held[0].__enter__()

    monkeypatch.setattr(workflow(client).deps, "before_node", before)
    try:
        late = ask(client, token, trp_06("Q3 2026"))
    finally:
        held[0].__exit__(None, None, None)
    assert late.done["outcome"] != "published" and not any(f in late.raw for f in figures)


def test_a_register_figure_that_no_longer_matches_its_evidence_is_not_published(
    seeded: Seeded, review_db: DbHarness, use: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, _ = seeded
    use({})

    def before(node: str, state: Any) -> None:
        if node == "verify":
            owner_exec(
                review_db,
                "UPDATE report_evidence SET rows = replace(rows::text, '94086051',"
                " '94086052')::jsonb WHERE run_id = :r",
                {"r": state["run_id"]},
            )

    monkeypatch.setattr(workflow(client).deps, "before_node", before)
    stream = ask(client, login(client, review_db, READER), trp_06("Q3 2026"))
    assert "94,086,05" not in stream.raw and not columns(stream)


# -- statements -----------------------------------------------------------------------------


@contextmanager
def counted() -> Iterator[list[str]]:
    seen: list[str] = []

    def note(_: Any, __: Any, statement: str, *___: Any) -> None:
        seen.append(statement)

    event.listen(Engine, "before_cursor_execute", note)
    try:
        yield seen
    finally:
        event.remove(Engine, "before_cursor_execute", note)


def test_nine_records_cost_few_more_statements_than_one(
    seeded: Seeded, review_db: DbHarness, use: Any
) -> None:
    """The scan, the checks at publication and the records of what was used take one set of
    statements each, however many documents there are. Each event is still authorized."""

    client, _ = seeded
    use({})
    token = login(client, review_db, READER)
    events, totals, writes = [], [], []
    for question in ("Read the Q1 2026 sales report and give its total.", FIN_21):
        with counted() as seen:
            stream = ask(client, token, question, mode="documents")
        assert stream.done["outcome"] == "published"
        content = [f for f in stream.frames if f.event in ("token", "citation", "done")]
        events.append(len(content))
        decided = [s for s in seen if "FROM answer_sources WHERE run_id" in s]
        assert len(decided) >= len(content)  # one decision before each event is sent
        totals.append(len(seen))
        writes.append(sum(s.lstrip().startswith("INSERT INTO report_run_events") for s in seen))
    assert writes[0] == writes[1]
    # What is left is the authorization of the events that the longer answer has more of.
    assert totals[1] - totals[0] <= 11 * (events[1] - events[0]) + 5, (totals, events)
