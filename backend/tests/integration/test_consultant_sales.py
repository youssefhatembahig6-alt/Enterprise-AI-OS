"""The Consultant's verified sales analysis through the real API, row-level security and SQL.

Expected figures are worked out here from the rows of the isolated test database with their
own SQL (``oracle``), never copied from the live audit. The Chat's figures come from the
report workflow with a scripted plan, so both products are compared on one snapshot.
"""

from __future__ import annotations

import base64
import json
import re
from collections.abc import Callable
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

import pytest

from app.reporting.model_client import FakeModelClient
from tests.integration import test_consultant as base
from tests.integration import test_riyadh_evaluation as evaluation
from tests.integration.conftest import DbHarness, owner_exec
from tests.integration.document_support import auth, wait_status
from tests.integration.report_support import ask, replay
from tests.integration.test_consultant import EXEC, FINANCE, SALES, Env, brief_of, run_stats
from tests.integration.test_consultant_operations import purposes, states, talkative

env = base.env
model = base.model

UseModel = Callable[[FakeModelClient], None]
ONLY_SALES = {"sources": ["sales_reports"]}
TOP_THREE = "Based on our sales, which three customers should management focus on first, and why?"
GREW = "Did sales grow from Q1 2026 to Q2 2026, and what should we do next?"
OK = json.dumps({"answers": True})


@pytest.fixture(scope="module", autouse=True)
def statistics(env: Env) -> None:
    """The rows were loaded a moment ago: without statistics a query can be planned badly."""

    owner_exec(env.db, "ANALYZE")


def oracle(db: DbHarness, select: str, where: str, tail: str = "") -> list[Any]:
    """Rows of fulfilled orders, read as the owner with SQL written for the test."""

    return list(
        owner_exec(
            db,
            f"SELECT {select} FROM sales_orders o JOIN sales_customers c ON c.id = o.customer_id "  # noqa: S608
            f"WHERE o.status = 'FULFILLED' AND {where} {tail}",
        ).all()
    )


def by_product(db: DbHarness, where: str, order: str) -> list[tuple[str, Decimal]]:
    rows = owner_exec(
        db,
        "SELECT p.name, sum(l.line_total) FROM sales_order_lines l"  # noqa: S608
        " JOIN sales_orders o ON o.id = l.order_id JOIN sales_products p ON p.id = l.product_id"
        f" WHERE o.status = 'FULFILLED' AND {where} GROUP BY 1 ORDER BY 2 {order}, 1",
    ).all()
    return [(str(n), Decimal(v)) for n, v in rows]


def between(start: str, end: str) -> str:
    return f"o.order_date BETWEEN '{start}' AND '{end}'"


def net(db: DbHarness, start: str, end: str) -> Decimal:
    ((value,),) = oracle(db, "sum(o.subtotal)", between(start, end))
    return Decimal(value)


def usd(value: Decimal) -> str:
    shown = f"{value:,.2f}"
    return "USD " + (shown[:-3] if shown.endswith(".00") else shown)


def percent(before: Decimal, after: Decimal) -> str:
    value = ((after - before) * 100 / before).quantize(Decimal("0.1"), ROUND_HALF_UP)
    return f"{abs(value).normalize():f}%"


def text_of(brief: dict[str, Any]) -> str:
    return str(brief["recommendation"]["text"])


def plain_arabic(brief: dict[str, Any]) -> str:
    """The Arabic answer without the marks that keep a name or an amount in its own order."""

    return re.sub("[\u2066-\u2069]", "", str(brief["arabic"]["recommendation/text"]))


def told(env: Env, question: str, who: str = FINANCE) -> dict[str, Any]:
    return brief_of(env.consult(who, question, consultant=ONLY_SALES))


def saved(env: Env, run_id: Any) -> list[tuple[str, str]]:
    """(SQL, rows) of every query that a run kept as evidence, in the order they ran."""

    rows = owner_exec(
        env.db,
        "SELECT executed_sql, rows FROM report_evidence WHERE run_id = :r ORDER BY created_at",
        {"r": run_id},
    ).all()
    return [(str(sql), json.dumps(held, sort_keys=True)) for sql, held in rows]


# -- order: customers, products and places ----------------------------------------------------


def test_a_customer_ranking_names_the_customers_and_their_figures(env: Env) -> None:
    rows = oracle(
        env.db,
        "c.name, sum(o.subtotal)",
        "c.name <> 'Uploaded file'",
        "GROUP BY c.name ORDER BY 2 DESC, 1 LIMIT 4",
    )
    brief = told(env, TOP_THREE)
    said = text_of(brief)
    places = [said.index(f"{n}. {name} ({usd(value)}") for n, (name, value) in
              enumerate(rows[:3], start=1)]  # fmt: skip
    assert places == sorted(places) and rows[3][0] not in said
    assert "Uploaded file" not in json.dumps(brief)
    # The advice that past sales support, and what they do not show.
    assert "Review these accounts first, for their historical contribution." in said
    assert "nothing about the profit of a customer or its future demand" in said
    assert any("profit of each customer" in m for m in brief["missing"])
    assert any("July 2024 to June 2026" in f["text"] for f in brief["facts"])
    (source,) = {e["title"] for e in brief["evidence"]}
    assert source == "Verified sales report"
    assert all(e["verification"] == "verified_query" for e in brief["evidence"])
    assert set(brief["recommendation"]["basis"]) <= {e["id"] for e in brief["evidence"]}


def test_the_same_question_gives_the_same_brief_and_calls_no_model(
    env: Env, model: UseModel
) -> None:
    fake = talkative()
    model(fake)

    def bare(question: str) -> dict[str, Any]:
        brief = told(env, question)
        for e in brief["evidence"]:
            e["facts"].pop("query_evidence")
            e.pop("retrieved_at")
        return {k: v for k, v in brief.items() if k not in ("as_of",)}

    assert bare(TOP_THREE) == bare(TOP_THREE)
    assert bare(GREW) == bare(GREW)
    assert purposes(fake) == []


@pytest.mark.parametrize(
    ("question", "count"),
    [
        ("Rank our four largest accounts by net revenue.", 4),
        ("Who are the top 2 customers by sales?", 2),
        ("List our seven biggest clients by revenue", 7),
    ],
)
def test_the_number_asked_for_is_the_number_ranked(env: Env, question: str, count: int) -> None:
    rows = oracle(
        env.db,
        "c.name, sum(o.subtotal)",
        "c.name <> 'Uploaded file'",
        f"GROUP BY c.name ORDER BY 2 DESC, 1 LIMIT {count + 1}",
    )
    said = text_of(told(env, question))
    assert [name in said for name, _ in rows] == [True] * count + [False]
    assert f"The {count} named customers with the highest" in said


def test_the_product_that_earned_least_is_not_called_a_loss(env: Env) -> None:
    lowest = by_product(env.db, between("2026-01-01", "2026-06-30"), "ASC")
    said = text_of(told(env, "Which product earned least in H1 2026?"))
    assert said.startswith(f"{lowest[0][0]} has the lowest verified net sales")
    assert usd(lowest[0][1]) in said and "January to June 2026" in said
    everything = by_product(env.db, "true", "ASC")
    brief = told(env, "Should we stop selling the least successful product?")
    said = text_of(brief)
    assert said.startswith(everything[0][0]) and usd(everything[0][1]) in said
    assert "Low sales alone do not show a loss" in said
    assert "stop selling" not in said.lower()
    assert any(s["text"].startswith("Check the cost, the margin") for s in brief["next_steps"])


def test_a_market_share_is_a_share_of_every_order(env: Env) -> None:
    rows = oracle(env.db, "o.region, sum(o.subtotal)", "true", "GROUP BY 1 ORDER BY 2 DESC")
    total = sum(Decimal(v) for _, v in rows)
    said = text_of(told(env, "Which market had the largest sales share?"))
    share = (Decimal(rows[0][1]) * 100 / total).quantize(Decimal("0.1"), ROUND_HALF_UP)
    assert usd(Decimal(rows[0][1])) in said and f"{share}% of the total" in said


def test_one_region_is_not_answered_with_the_company(env: Env) -> None:
    first = between("2026-01-01", "2026-03-31")
    ((gulf,),) = oracle(env.db, "sum(o.subtotal)", f"o.region = 'GULF' AND {first}")
    said = text_of(told(env, "How much did the Gulf sell in Q1 2026?"))
    assert usd(gulf) in said and "Gulf" in said
    assert usd(net(env.db, "2026-01-01", "2026-03-31")) not in said


def test_the_region_that_grew_most_is_found_from_both_quarters(env: Env) -> None:
    by = {
        q: dict(oracle(env.db, "o.region, sum(o.subtotal)", between(*q), "GROUP BY 1"))
        for q in (("2026-01-01", "2026-03-31"), ("2026-04-01", "2026-06-30"))
    }
    before, after = by.values()
    moved = {region: after[region] - before[region] for region in before}
    up, down = max(moved, key=lambda r: moved[r]), min(moved, key=lambda r: moved[r])
    grew = text_of(told(env, "Which region grew most from Q1 to Q2 2026?"))
    fell = text_of(told(env, "Which region declined the most between Q1 and Q2 2026?"))
    assert usd(before[up]) in grew and usd(after[up]) in grew and usd(moved[up]) in grew
    assert usd(before[down]) in fell and usd(abs(moved[down])) in fell and "down" in fell


# -- periods -------------------------------------------------------------------------------------


def test_growth_compares_the_two_quarters_that_were_asked(env: Env) -> None:
    before = net(env.db, "2026-01-01", "2026-03-31")
    after = net(env.db, "2026-04-01", "2026-06-30")
    brief = told(env, GREW)
    said = text_of(brief)
    assert usd(before) in said and usd(after) in said and usd(abs(after - before)) in said
    assert "Q1 2026" in said and "Q2 2026" in said and "Q3 2026" not in json.dumps(brief)
    assert percent(before, after) in said
    kinds = {c["kind"]: c for c in brief["calculations"]}
    assert set(kinds) == {"difference", "percent_change"}
    assert Decimal(str(kinds["difference"]["result"])) == after - before
    assert [i["shown"] for i in kinds["difference"]["inputs"]] == [usd(before), usd(after)]
    # What changed is not why it changed, and money comes after the contributors are known.
    assert any("before any new spending" in s["text"] for s in brief["next_steps"])
    assert not any(w in json.dumps(brief).lower() for w in ("because of", "caused by", "due to"))


def test_a_single_month_is_compared_with_the_month_before(env: Env) -> None:
    before = net(env.db, "2026-04-01", "2026-04-30")
    after = net(env.db, "2026-05-01", "2026-05-31")
    brief = told(env, "Why did our sales change in May 2026?")
    said = text_of(brief)
    assert "April 2026" in said and "May 2026" in said
    assert usd(before) in said and usd(after) in said and "not why" in said
    assert any("causes" in m for m in brief["missing"])
    assert any("May 2026 is set beside April 2026" in f["text"] for f in brief["facts"])


def test_two_months_are_compared_and_a_range_is_added_up(env: Env) -> None:
    may, june = net(env.db, "2026-05-01", "2026-05-31"), net(env.db, "2026-06-01", "2026-06-30")
    said = text_of(told(env, "Compare May with June 2026."))
    assert usd(may) in said and usd(june) in said and usd(abs(june - may)) in said
    quarter = net(env.db, "2026-01-01", "2026-03-31")
    brief = told(env, "How much did we sell between January and March combined?")
    assert usd(quarter) in text_of(brief) and "Q1 2026" in text_of(brief)
    assert not brief["calculations"]
    assert any("gives no year" in f["text"] for f in brief["facts"])


def test_an_undated_total_covers_every_day_of_the_data(env: Env) -> None:
    ((first, last, total),) = oracle(
        env.db, "min(o.order_date), max(o.order_date), sum(o.subtotal)", "true"
    )
    said = text_of(told(env, "What are our total sales?"))
    assert usd(total) in said
    assert str(first.year) in said and str(last.year) in said


@pytest.mark.parametrize(
    ("question", "period"),
    [
        ("What was total revenue in Q3 2026?", "Q3 2026"),
        ("Why did our sales increase in August 2026?", "July 2026 and August 2026"),
        ("How did sales in Q2 2027 compare with Q2 2026?", "Q2 2027"),
        ("What were sales in June 2024?", "June 2024"),  # the day before the first order
    ],
)
def test_a_period_the_data_does_not_hold_is_named_and_never_replaced(
    env: Env, question: str, period: str
) -> None:
    brief = told(env, question)
    said = text_of(brief)
    assert brief["status"] == "insufficient_evidence" and period in said
    assert "USD" not in json.dumps(brief) and not brief["evidence"]
    assert any("covers July 2024 to June 2026" in m for m in brief["missing"])


def test_a_plan_for_next_year_gets_history_and_no_forecast(env: Env) -> None:
    rows = oracle(env.db, "o.region, sum(o.subtotal)", "true", "GROUP BY 1 ORDER BY 2 DESC")
    brief = told(env, "Which region should we prioritise in 2027?")
    said = text_of(brief)
    assert "holds nothing for 2027" in said and "not a forecast" in said
    assert usd(Decimal(rows[0][1])) in said
    assert any("expected demand and costs for 2027" in m for m in brief["missing"])
    # Its sales, not its priority, are asked for here.
    plain = told(env, "Which region will sell the most in 2027?")
    assert plain["status"] == "insufficient_evidence" and "USD" not in json.dumps(plain)


def test_a_change_without_two_periods_asks_for_them(env: Env) -> None:
    brief = told(env, "Which region grew fastest?")
    assert brief["status"] == "insufficient_evidence" and "USD" not in json.dumps(brief)
    assert any("two periods to compare" in m for m in brief["missing"])


# -- the same figures as the Chat --------------------------------------------------------------


@pytest.fixture
def chat(env: Env) -> Callable[[str, dict[str, Any]], Any]:
    """Ask the Chat, with the plan its model would write for the question."""

    deps = env.client.app.state.report_runner.workflow.deps  # type: ignore[attr-defined]
    original = (deps.model, deps.settings)

    def run(question: str, plan: dict[str, Any]) -> Any:
        deps.model = FakeModelClient({"plan": [json.dumps(plan)] * 3, "plan_check": [OK] * 3})
        deps.settings = deps.settings.model_copy(update={"report_planner": True})
        try:
            stream = ask(env.client, env.token(FINANCE), question, mode="report")
        finally:  # the Consultant does not depend on the Chat's planner
            deps.model, deps.settings = original
        assert stream.done["outcome"] == "published", stream.raw[-900:]
        return stream

    return run


H1 = {"one": "H1 2026"}
SAME = [
    (
        "Who are our top 5 customers in the first half of 2026?",
        {"measures": ["net_sales", "orders"], "group_by": ["customer"], "periods": H1,
         "sort": "desc", "top": 5},
    ),
    (
        "Top 3 products by revenue in Q2 2026",
        {"measures": ["net_sales"], "group_by": ["product"], "periods": {"one": "Q2 2026"},
         "sort": "desc", "top": 3},
    ),
    (
        "What were net sales by region in Q1 2026?",
        {"measures": ["net_sales"], "group_by": ["region"], "periods": {"one": "Q1 2026"},
         "sort": "desc"},
    ),
    (
        "Who are our top 3 customers in the Gulf in H1 2026?",
        {"measures": ["net_sales"], "group_by": ["customer"], "periods": H1,
         "filters": {"region": ["Gulf"]}, "sort": "desc", "top": 3},
    ),
    (
        "Did sales grow from Q1 2026 to Q2 2026?",
        {"measures": ["net_sales", "orders"], "group_by": [],
         "periods": {"each": ["Q1 2026", "Q2 2026"]}},
    ),
]  # fmt: skip


@pytest.mark.parametrize(("question", "plan"), SAME)
def test_the_chat_and_the_consultant_read_the_same_figures(
    env: Env, chat: Any, question: str, plan: dict[str, Any]
) -> None:
    report = chat(question, plan)
    stream = env.consult(FINANCE, question, consultant=ONLY_SALES)
    said = text_of(brief_of(stream))
    theirs, ours = saved(env, report.run_id), saved(env, stream.run_id)

    def figures(kept: list[tuple[str, str]]) -> list[Any]:
        rows = json.loads(kept[0][1])
        return [[c for c in row if not str(c).isdigit()] for row in rows]

    assert figures(theirs) == figures(ours), (theirs, ours)
    # Every amount that the brief opens with stands in the Chat's rows or its sentences.
    published = report.raw.replace(".00", "")
    names = [n for n, _ in oracle(env.db, "c.name, 1", "true", "GROUP BY 1") if n in said]
    assert all(n in published for n in names)
    amounts = re.findall(r"USD ([\d,]+(?:\.\d+)?)", said)
    assert amounts and all(a in published or a.replace(",", "") in published for a in amounts)


# -- access --------------------------------------------------------------------------------------


@pytest.mark.parametrize("who", [EXEC, SALES])
def test_without_access_to_the_data_every_sales_question_ends_the_same_way(
    env: Env, model: UseModel, who: str
) -> None:
    fake = talkative()
    model(fake)
    names = [n for n, _ in oracle(env.db, "c.name, 1", "true", "GROUP BY 1")]
    seen = set()
    for question in (
        TOP_THREE,
        GREW,
        "What was total revenue in Q2 2026?",
        "Which region should we prioritise in 2027?",
        "How much did the Gulf sell in Q1 2026?",
        "What was total revenue in Q3 2026?",
    ):
        stream = env.consult(who, question, consultant=ONLY_SALES)
        brief = brief_of(stream)
        blob = json.dumps(brief)
        assert brief["status"] == "insufficient_evidence" and not brief["evidence"]
        assert "USD" not in blob and "June 2026" not in blob and not any(n in blob for n in names)
        assert states(brief)["sales_reports"] == "none"
        assert "sales_queries" not in run_stats(env, stream.run_id)
        assert saved(env, stream.run_id) == []
        seen.add(text_of(brief))
    assert len(seen) == 1 and purposes(fake) == []


def test_access_taken_away_during_the_run_publishes_nothing(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.reporting import workflow as report

    real: Any = vars(report)["authorize_dataset"]
    asked: list[Any] = []

    def later(conn: Any, user: Any, resource: Any) -> Any:
        asked.append(resource)
        decision = real(conn, user, resource)
        if len(asked) < 2:  # the check before the first query passes
            return decision
        return type(decision)(**{**vars(decision), "allowed": False})

    monkeypatch.setattr(report, "authorize_dataset", later)
    stream = env.consult(FINANCE, TOP_THREE, consultant=ONLY_SALES)
    assert stream.done["outcome"] != "published" and not stream.of("token")
    assert "Coleman" not in stream.raw and "USD" not in stream.raw


# -- Arabic ----------------------------------------------------------------------------------------


def test_the_arabic_ranking_has_the_same_customers_and_amounts(env: Env, model: UseModel) -> None:
    fake = evaluation.translator("Who are our five largest customers by sales?")
    model(fake)
    rows = oracle(
        env.db,
        "c.name, sum(o.subtotal)",
        "c.name <> 'Uploaded file'",
        "GROUP BY c.name ORDER BY 2 DESC, 1 LIMIT 5",
    )
    brief = told(env, "من هم أكبر خمسة عملاء حسب المبيعات؟")
    arabic = plain_arabic(brief)
    for name, value in rows:
        assert name in arabic and usd(value) in arabic
    assert arabic.startswith("أعلى 5 من العملاء المسمّين في صافي المبيعات الموثّق")
    # One reading of the question; the sentences are written in Arabic by the rules.
    assert purposes(fake) == ["translate"]


def test_the_arabic_comparison_and_the_arabic_month_are_read(env: Env, model: UseModel) -> None:
    before = net(env.db, "2026-01-01", "2026-03-31")
    after = net(env.db, "2026-04-01", "2026-06-30")
    model(evaluation.translator("Did sales rise from the first quarter to the second quarter of "
                                "2026?"))  # fmt: skip
    question = "هل ارتفعت المبيعات من الربع الأول إلى الربع الثاني من عام ٢٠٢٦؟"
    arabic = plain_arabic(told(env, question))
    assert usd(before) in arabic and usd(after) in arabic and percent(before, after) in arabic
    assert ("ارتفع" if after > before else "انخفض") in arabic
    model(evaluation.translator("Which product sold the least in June?"))
    lowest = by_product(env.db, between("2026-06-01", "2026-06-30"), "ASC")
    brief = told(env, "ما المنتج الأقل مبيعًا خلال شهر يونيو؟")
    assert text_of(brief).startswith(lowest[0][0]) and usd(lowest[0][1]) in text_of(brief)
    assert "June 2026" in text_of(brief)
    assert any("لا يذكر السؤال السنة" in v for v in brief["arabic"].values())


# -- uploaded order registers ------------------------------------------------------------------

JULY = """NileTech sales orders
July 2026 fulfilled sales
2 orders | USD {net:,.2f} net
Includes fulfilled orders dated July 1 through July 31, regardless of invoice status.
The following pages list all 3 July 2026 orders by order date.
Order Order date Status Net Tax Gross
SO-910001 2026-07-04 FULFILLED {a:,.2f} 0.00 {a:,.2f}
SO-910002 2026-07-31 FULFILLED {b:,.2f} 0.00 {b:,.2f}
SO-910003 2026-07-09 PENDING 777.00 0.00 777.00
NileTech 0.1.6 / USD
"""


def test_a_figure_from_an_uploaded_register_depends_on_that_file(env: Env) -> None:
    question = "Did sales grow from June 2026 to July 2026?"
    assert told(env, question)["status"] == "insufficient_evidence"
    uploader = auth(env.token("niletech/access-admin"))
    made = env.client.post(
        "/api/v1/documents",
        json={
            "filename": "july-2026-register.txt",
            "content_base64": base64.b64encode(
                JULY.format(net=61250, a=60000, b=1250).encode()
            ).decode(),
            "department": "finance",
            "permissions": {
                "classification": "internal",
                "department_restricted": False,
                "allowed_countries": ["*"],
                "grants": [{"effect": "allow", "group": "all-staff"}],
            },
        },
        headers=uploader,
    )
    assert made.status_code == 202, made.text
    document = str(made.json()["document_id"])
    try:
        assert wait_status(env.db, document, {"ready", "failed"}) == "ready"
        june = net(env.db, "2026-06-01", "2026-06-30")
        stream = env.consult(FINANCE, question, consultant=ONLY_SALES)
        said = text_of(brief_of(stream))
        assert usd(june) in said and "USD 61,250 in July 2026" in said
        used = owner_exec(
            env.db,
            "SELECT document_id FROM report_run_sources WHERE run_id = :r",
            {"r": stream.run_id},
        ).scalars()
        assert [str(d) for d in used] == [document]
        # The register names no customer: counted in the total, never ranked.
        ranked = told(env, "Which customer bought the most in July 2026?")
        assert "Uploaded file" not in text_of(ranked) and "61,250" not in text_of(ranked)
        # A brief about other days does not depend on the file.
        other = env.consult(FINANCE, "What were sales in Q1 2026?", consultant=ONLY_SALES)
        brief_of(other)
    finally:
        gone = env.client.delete(f"/api/v1/documents/{document}", headers=uploader)
        assert gone.status_code in (200, 202, 204), gone.text
    again = replay(env.client, env.token(FINANCE), str(stream.run_id))
    assert "61,250" not in again.raw and not again.of("token")
    assert replay(env.client, env.token(FINANCE), str(other.run_id)).of("token")
