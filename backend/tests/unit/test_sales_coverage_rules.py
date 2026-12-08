"""2026-12-08 review: sales coverage rules, upload control totals, partial document
answers, quotes taken from answers, and separate worker queues."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from app.chat.history import quoted_from
from app.documents import sales_orders as so
from app.documents.answers import partial_sentence, question_parts, unaddressed_parts
from app.reporting import analysis as an
from app.reporting import coverage as cov
from app.tasks.queues import BACKGROUND, DEFAULT, INTERACTIVE, queue_for, task_routes


@pytest.mark.parametrize(
    ("question", "year", "full"),
    [
        ("Sales of 2026", 2026, False),
        ("Total sales in 2026", 2026, False),
        ("total sales", None, False),
        ("Total sales", None, False),
        ("What were total sales?", None, False),
        ("Total revenue to date", None, False),
        ("Total sales for the full year 2026", 2026, True),
        ("Full-year 2026 sales actuals", 2026, True),
        ("complete 2026 sales", 2026, True),
        ("إجمالي المبيعات في 2026", 2026, False),
    ],
)
def test_plain_totals_are_recognised(question: str, year: int | None, full: bool) -> None:
    assert cov.read_total_ask(question) == cov.TotalAsk(year, full)


@pytest.mark.parametrize(
    "question",
    [
        "Sales of Q1 2026",
        "Sales by month in 2026",
        "Sales of 2025 vs 2026",
        "Sales in Egypt in 2026",
        "Total sales this year",
        "Total sales for the year",
        "Top products 2026",
        "What is the travel policy?",
        "Sales of March 2026",
        "What were our sales?",
        "sales",
    ],
)
def test_anything_more_than_a_plain_total_is_left_to_the_planner(question: str) -> None:
    assert cov.read_total_ask(question) is None


def test_cover_splits_a_year_at_the_data_edges() -> None:
    year = cov.year_period(2026)
    part = cov.cover(year, date(2024, 7, 1), date(2026, 6, 30))
    assert part.partial and part.covered is not None
    assert (part.covered.start, part.covered.end) == (date(2026, 1, 1), date(2026, 6, 30))
    assert [(p.start, p.end) for p in part.uncovered] == [(date(2026, 7, 1), date(2026, 12, 31))]

    head = cov.cover(cov.year_period(2024), date(2024, 7, 1), date(2026, 6, 30))
    assert head.covered is not None and head.covered.start == date(2024, 7, 1)
    assert [(p.start, p.end) for p in head.uncovered] == [(date(2024, 1, 1), date(2024, 6, 30))]

    whole = cov.cover(cov.year_period(2025), date(2024, 7, 1), date(2026, 6, 30))
    assert not whole.partial and whole.covered == cov.year_period(2025)

    none = cov.cover(cov.year_period(2027), date(2024, 7, 1), date(2026, 6, 30))
    assert none.covered is None and none.uncovered == (cov.year_period(2027),)


def test_the_cutoff_is_never_after_today() -> None:
    assert cov.cutoff(date(2026, 12, 31), date(2026, 12, 8)) == date(2026, 12, 8)
    assert cov.cutoff(date(2026, 6, 30), date(2026, 12, 8)) == date(2026, 6, 30)


def test_full_year_and_unavailable_messages_say_what_is_covered() -> None:
    part = cov.cover(cov.year_period(2026), date(2024, 7, 1), date(2026, 6, 30))
    english, arabic = cov.full_year_message(2026, part.covered, date(2026, 6, 30))
    assert "1 January to 30 June 2026" in english and "Sales of 2026" in english
    assert arabic
    english, _ = cov.uncovered_message(cov.year_period(2027), date(2024, 7, 1), date(2026, 6, 30))
    assert "not a zero-sales result" in english


REGISTER = """NileTech sales orders
July 2026 fulfilled sales
2 orders | USD 3,000.00 net
Includes fulfilled orders dated July 1 through July 31, regardless of invoice status.
The following pages list all 4 July 2026 orders by order date.
SO-910001 2026-07-01 FULFILLED 1,000.00 140.00 1,140.00
SO-910002 2026-07-10 FULFILLED 2,000.00 280.00 2,280.00
SO-910003 2026-07-20 PENDING 500.00 70.00 570.00
SO-910004 2026-07-31 CANCELLED 400.00 56.00 456.00
"""


def test_reconciled_control_totals_verify_an_uploads_coverage() -> None:
    table = so.from_text(REGISTER)
    assert table is not None and table.loadable
    assert table.coverage == "verified", table.coverage_note


@pytest.mark.parametrize(
    ("text", "why"),
    [
        (
            REGISTER.replace("SO-910002 2026-07-10 FULFILLED 2,000.00 280.00 2,280.00\n", ""),
            "lists 4",
        ),
        (REGISTER.replace("2 orders | USD 3,000.00", "2 orders | USD 3,500.00"), "fulfilled"),
        (
            REGISTER.replace(
                "The following pages list all 4 July 2026 orders by order date.\n", ""
            ),
            "control",
        ),
        (
            REGISTER.replace("Includes fulfilled orders dated July 1 through July 31", "Orders"),
            "period",
        ),
    ],
)
def test_first_and_last_dates_alone_never_verify_coverage(text: str, why: str) -> None:
    table = so.from_text(text)
    assert table is not None and table.loadable  # the orders still load
    assert table.coverage == "unverified"
    assert why in table.coverage_note


def test_a_csv_extract_has_no_verified_coverage() -> None:
    data = (
        b"Order,Order date,Status,Net,Tax,Gross\n"
        b"SO-1,2026-07-01,FULFILLED,1.00,0.14,1.14\n"
        b"SO-2,2026-07-02,FULFILLED,1.00,0.14,1.14\n"
        b"SO-3,2026-07-31,FULFILLED,1.00,0.14,1.14\n"
    )
    table = so.from_csv(data)
    assert table is not None and table.loadable and table.coverage == "unverified"
    # Only verified uploads extend the cutoff (``dataset_info`` filters them).
    assert so.covered_until(date(2026, 6, 30), []) == date(2026, 6, 30)


def test_partial_and_zero_facts_state_dates_and_cutoff() -> None:
    plan = an.Plan(
        measures=("net_sales",),
        dims=(),
        periods=(cov.cover(cov.year_period(2026), None, date(2026, 6, 30)).covered,),  # type: ignore[arg-type]
        filters=(),
        statuses=("FULFILLED",),
        source="orders",
        top=None,
        order=None,
        chart="table",
        uncovered=cov.cover(cov.year_period(2026), None, date(2026, 6, 30)).uncovered,
    )
    fact = an.partial_fact(plan, {"net_sales": Decimal("123.45")}, date(2026, 6, 30), "USD")
    assert fact.english == (
        "2026 sales through 30 June were USD 123.45 (net sales (tax-exclusive)), covering "
        "1 January to 30 June 2026. This is a partial result: data after 30 June 2026 is "
        "unavailable (coverage cutoff 30 June 2026)."
    )
    zero = an.zero_fact(an.replace_plan(plan, uncovered=()), "USD")
    assert zero.english.startswith("Verified zero:") and "USD 0.00" in zero.english
    every = an.all_data_fact(plan, {"net_sales": Decimal("5.00")}, "USD", ["March 2025"])
    assert "No orders at all are recorded in March 2025" in every.english


def test_a_dropped_part_of_a_document_answer_is_named() -> None:
    question = "What is the travel per diem? And when must expense reports be submitted?"
    assert question_parts(question) == [
        "What is the travel per diem",
        "when must expense reports be submitted",
    ]
    verified = [{"text": "The travel per diem is USD 75.", "quote": "per diem of USD 75"}]
    missing = unaddressed_parts(question, verified)
    assert missing == ["when must expense reports be submitted"]
    sentence = partial_sentence(missing)
    assert sentence.startswith("This answer is partial")
    assert "“when must expense reports be submitted”" in sentence
    assert unaddressed_parts("What is the travel per diem?", verified) == []
    assert "partial" in partial_sentence([])


def test_a_quote_is_matched_to_the_answer_it_came_from() -> None:
    result = {
        "narrative": [{"text": "2026 sales through 30 June were USD 264,861,860.00."}],
        "citations": [{"quote": "Employees may carry over up to five days of leave."}],
    }
    assert quoted_from("USD 264,861,860.00", result)
    assert quoted_from("carry over up to five days", result)
    assert quoted_from("“Employees may carry   over up to five days of leave.”", result)
    assert not quoted_from("please compare with last year", result)


def test_interactive_and_background_work_use_separate_queues() -> None:
    assert queue_for("app.tasks.reports.run_report") == INTERACTIVE
    assert queue_for("app.tasks.actions.deliver_email") == INTERACTIVE
    assert queue_for("app.tasks.documents.ingest_document") == BACKGROUND
    assert queue_for("app.tasks.connectors.sync_source") == BACKGROUND
    assert queue_for("app.tasks.worker.purge_expired_sessions") == DEFAULT
    assert task_routes()["app.tasks.connectors.sync_source"] == {"queue": BACKGROUND}


def test_a_background_backlog_cannot_take_the_interactive_workers_slots() -> None:
    """Compose runs two Celery workers: the interactive one never consumes the background
    queue, so queued syncs and ingestion leave its slots to chat and reports."""

    from pathlib import Path

    import yaml  # type: ignore[import-untyped]

    path = Path(__file__).parents[3] / "compose.yaml"
    if not path.exists():  # the staged test context (scripts/test_context.py) has none
        pytest.skip("compose.yaml is not in this test context")
    compose = yaml.safe_load(path.read_text())
    services = compose["services"]

    def queues(name: str) -> set[str]:
        command = services[name]["command"]
        return set(command[command.index("-Q") + 1].split(","))

    assert queues("worker") == {INTERACTIVE, DEFAULT}
    assert queues("worker-background") == {BACKGROUND}
    for task, queue in task_routes().items():
        consumers = [n for n in ("worker", "worker-background") if queue["queue"] in queues(n)]
        assert consumers, task
        if queue["queue"] == INTERACTIVE:
            assert consumers == ["worker"]


def test_a_plan_for_one_currency_reads_only_that_currencys_orders() -> None:
    import json
    from dataclasses import replace

    from app.reporting.sql_guard import validate_sql
    from tests.unit.test_analysis_plan import VOCAB

    raw = {"measures": ["net_sales"], "periods": {"one": "2025"}, "group_by": ["region"]}
    planned = an.read_plan(json.dumps(raw), "Sales by region in 2025", VOCAB)
    for sql in an.compile_sql(replace(planned, currency="EUR")):
        assert "o.currency = 'EUR'" in sql
        validate_sql(sql)
    assert all("currency" not in sql for sql in an.compile_sql(planned))
