"""The parts a sales question names, the plan the rules write for it, and the calculations
that answer those parts. Regression cases from the strict desktop run of 7 Dec 2026, with
fixture names and figures only here."""

from __future__ import annotations

import json
from datetime import date
from typing import Any

import pytest

from app.chat.routing import route_chat
from app.reporting import analysis as an
from app.reporting import requirements as req
from app.reporting.workflow import ReportWorkflow

PRODUCTS = [
    "Workflow Automation Platform",
    "Workflow Automation Platform 2",
    "Workflow Automation Platform 3",
]
VOCAB = an.vocab_from(
    [("region", r) for r in ["GULF", "EUROPE", "EMEA"]]
    + [("country", "AE"), ("country", "EG")]
    + [("tier", t) for t in ["Enterprise", "Standard"]]
    + [("product", p) for p in PRODUCTS]
    + [("order_status", s) for s in ["FULFILLED", "PENDING", "CANCELLED"]]
    + [("invoice_status", s) for s in ["OVERDUE", "PAID", "OPEN"]],
    [],
)
BASELINE = date(2026, 6, 30)  # the vendored data ends here
LIVE = date(2026, 9, 30)  # the live tenant, with uploaded orders, ends here


def ruled(question: str, reference: date = BASELINE) -> an.Plan:
    needs = req.read_needs(question, VOCAB)
    text = req.rule_plan(question, needs, reference, None)
    return req.complete(an.read_plan(text, question, VOCAB), needs)


def planned(raw: dict[str, Any], question: str) -> an.Plan:
    return an.read_plan(json.dumps(raw), question, VOCAB)


def column(name: str, kind: str) -> dict[str, str]:
    return {"name": name, "type": kind}


def facts_of(
    plan: an.Plan,
    columns: list[dict[str, str]],
    rows: list[list[Any]],
    totals: list[Any],
) -> list[an.Fact]:
    keyed = len(plan.group_dims)
    groups, found = an.read_groups(plan, columns, rows, columns[keyed:], [totals])
    return an.facts(plan, groups, found, "USD")


# -- F: one exact product, each order once; the plan the rules write ------------------------

F = (
    "In Q2 2025, how many fulfilled orders included Workflow Automation Platform 2, and how "
    "many units of that exact product sold? Count each order once even if the product "
    "appears twice, and exclude the unnumbered product and Platform 3."
)


def test_the_rules_plan_one_exact_product_counting_each_order_once() -> None:
    needs = req.read_needs(F, VOCAB)
    assert needs.entities == (("product", "Workflow Automation Platform 2"),)
    assert needs.measures == ("orders", "units")
    assert needs.splits == ()  # "count each order once" is not a split by order
    p = ruled(F)
    assert dict(p.filters)["product"] == ("Workflow Automation Platform 2",)
    assert req.unmet(p, needs) == []
    sql, _ = an.compile_sql(p)
    assert "count(DISTINCT o.id) AS orders" in sql and "sum(l.quantity) AS units" in sql
    assert "p.name IN ('Workflow Automation Platform 2')" in sql
    assert "only (no other product, however similar its name)" in p.describe()


def test_a_paraphrase_for_another_product_and_quarter_gets_the_same_plan() -> None:
    q = "Q3 2025: units of Workflow Automation Platform 3, and count the orders containing it."
    p = ruled(q)
    assert dict(p.filters)["product"] == ("Workflow Automation Platform 3",)
    assert set(p.measures) == {"orders", "units"}
    assert p.periods[0].label == "Q3 2025"


# -- B: a missing filter or calculation is named, never quietly dropped ---------------------

B = (
    "In Q4 2025, rank the two best-selling products in the Enterprise tier by net sales. What "
    "percentage of Enterprise-tier sales did those two make together? Use all fulfilled "
    "Enterprise sales that quarter as the denominator."
)


def test_a_plan_without_the_named_tier_is_not_an_answer() -> None:
    needs = req.read_needs(B, VOCAB)
    assert needs.share and needs.top == 2
    loose = planned(
        {
            "measures": ["net_sales"],
            "group_by": ["product"],
            "periods": {"one": "Q4 2025"},
            "sort": "desc",
            "top": 2,
        },
        B,
    )
    assert req.unmet(loose, needs) == ["the product tier Enterprise"]
    p = ruled(B)
    assert dict(p.filters)["tier"] == ("Enterprise",) and p.top == 2
    assert req.unmet(p, needs) == []


def test_the_combined_share_of_the_top_two_uses_the_whole_tier() -> None:
    p = ruled(B)
    cols = [column("product", "text"), column("net_sales", "decimal")]
    rows = [
        ["Workflow Automation Platform 3", "7858682.00"],
        ["Workflow Automation Platform", "7425722.00"],
    ]
    found = facts_of(p, cols, rows, ["38958856.00"])
    text = " ".join(f.english for f in found)
    assert "39.23%" in text and "38,958,856.00" in text


# -- M: the matching orders' whole value, each order once ------------------------------------


def test_the_net_value_of_matching_orders_rolls_each_order_up_once() -> None:
    q = (
        "Among fulfilled orders in Q2 2025 containing Workflow Automation Platform 2, give "
        "the sales of that product's lines only, and the entire net value of the matching "
        "orders. Count each matching order once in the second total."
    )
    p = ruled(q)
    assert set(p.measures) == {"net_sales", "order_value"}
    sql, _ = an.compile_sql(p)
    assert sql.startswith("WITH m AS (SELECT o.id AS order_id")
    assert "GROUP BY o.id)" in sql  # one row per order before the order's value is added
    assert "sum(o.subtotal) AS order_value FROM m JOIN reporting.sales_orders o" in sql


# -- N: invoices by issue date, not by order date --------------------------------------------


def test_invoices_issued_in_a_quarter_are_dated_by_their_issue_date() -> None:
    q = "For overdue invoices issued in Q1 2025, show the total invoice amount and count."
    raw = {
        "measures": ["invoiced", "orders"],
        "group_by": [],
        "periods": {"one": "Q1 2025"},
        "filters": {"invoice_status": ["OVERDUE"]},
    }
    p = planned(raw, q)  # the model left the date basis out
    assert p.date_basis == "issue_date"
    assert p.describe().endswith("by invoice issue date")
    sql, _ = an.compile_sql(p)
    assert "i.issue_date >= DATE '2025-01-01' AND i.issue_date <= DATE '2025-03-31'" in sql
    assert "o.order_date" not in sql
    other = planned(raw, "Overdue invoice amount and count for Q1 2025 orders")
    assert other.date_basis == "order_date"
    assert "o.order_date >= DATE '2025-01-01'" in an.compile_sql(other)[0]


def test_issued_invoices_need_the_invoice_data() -> None:
    raw = {"measures": ["net_sales"], "group_by": [], "periods": {"one": "Q1 2025"}}
    with pytest.raises(an.PlanRejected) as caught:
        planned(raw, "Net sales of the invoices issued in Q1 2025")
    assert "issue date" in "; ".join(caught.value.problems)


# -- E, O: compared days keep a zero day; a zero baseline has no percentage -------------------

E = (
    "Compare fulfilled Gulf net sales on 31 March 2026 and 1 April 2026 separately. Include "
    "both days even if one has zero sales; give the dollar difference."
)
ZERO_START = (
    "Compare 1 April 2026 with 2 April 2026 for Gulf fulfilled net sales. Give each day's "
    "amount and the change. If the baseline is zero, say whether a percentage change is defined."
)
DAY_COLUMNS = [column("period", "text"), column("net_sales", "decimal")]


def test_each_compared_day_is_a_row_even_with_no_sales() -> None:
    p = ruled(E)
    assert [x.label for x in p.periods] == ["31 March 2026", "1 April 2026"]
    sql, _ = an.compile_sql(p)
    assert sql.count("coalesce(sum(o.subtotal), 0.00)") == 2 and " UNION ALL " in sql
    found = facts_of(
        p, DAY_COLUMNS, [["31 March 2026", "12384.00"], ["1 April 2026", "0.00"]], ["12384.00"]
    )
    assert "a change of \u2212USD 12,384.00" in found[0].english


def test_a_zero_baseline_says_the_percentage_change_is_not_defined() -> None:
    p = ruled(ZERO_START)
    found = facts_of(
        p, DAY_COLUMNS, [["1 April 2026", "0.00"], ["2 April 2026", "972802.00"]], ["972802.00"]
    )
    change = next(f for f in found if f.kind == "zero_base")
    assert change.required
    assert "a change of USD 972,802.00; a percentage change is not defined" in change.english
    assert "%" not in change.english and "%" not in change.arabic
    assert "\u2068\u2069" not in change.arabic  # no empty isolate
    problems, _ = an.check_summary(
        ["Sales rose from USD 0.00 to USD 972,802.00, up 100%."],
        p,
        *an.read_groups(
            p,
            DAY_COLUMNS,
            [["1 April 2026", "0.00"], ["2 April 2026", "972802.00"]],
            DAY_COLUMNS[1:],
            [["972802.00"]],
        ),
        found,
    )
    assert problems  # an invented percentage is refused


# -- D: rates, and a zero denominator ---------------------------------------------------------

RATE_COLUMNS = [
    column("month", "date"),
    column("cancelled_orders", "integer"),
    column("orders", "integer"),
]
D = "For 2025, which month had the highest cancellation rate? Divide cancelled by all orders."


def test_the_highest_rate_gives_its_counts() -> None:
    p = planned(
        {
            "measures": ["cancellation_rate"],
            "group_by": ["month"],
            "periods": {"one": "2025"},
            "sort": "desc",
            "top": 1,
        },
        D,
    )
    assert p.statuses == ()  # every status counts in the denominator
    rows = [["2025-03-01", 14, 82], ["2025-05-01", 1, 50]]
    (leader, *_) = facts_of(p, RATE_COLUMNS, rows, [15, 132])
    assert leader.english == (
        "Mar 2025 had the highest cancellation rate (cancelled ÷ all orders): 17.07% "
        "(14 cancelled of 82 orders)."
    )


def test_a_zero_denominator_is_not_defined_and_has_no_rank() -> None:
    raw = {"measures": ["cancellation_rate"], "group_by": ["month"], "periods": {"one": "2025"}}
    p = planned({**raw, "sort": "desc"}, D)
    rows = [
        ["2025-03-01", 14, 82],
        ["2025-04-01", 0, 0],
        ["2025-05-01", 1, 50],
        ["2025-06-01", 2, 40],
    ]
    groups, totals = an.read_groups(p, RATE_COLUMNS, rows, RATE_COLUMNS[1:], [[17, 172]])
    april = next(g for g in groups if g.label == "Apr 2025")
    assert "cancellation_rate" not in april.values  # not a zero
    found = an.facts(p, groups, totals, "USD")
    undefined = next(f for f in found if f.kind == "undefined")
    assert undefined.required and "not defined for Apr 2025" in undefined.english
    lowest = next(f for f in found if f.kind == "lowest")
    assert "May 2025" in lowest.english  # not April at 0%
    top = planned({**raw, "sort": "desc", "top": 1}, D)
    groups, _ = an.read_groups(top, RATE_COLUMNS, rows, RATE_COLUMNS[1:], [[17, 172]])
    assert [g.label for g in groups] == ["Mar 2025"]


def test_an_average_over_no_orders_is_not_defined() -> None:
    p = planned(
        {"measures": ["average_order"], "group_by": ["region"], "periods": {"one": "Q1 2025"}},
        "Average order value by region in Q1 2025",
    )
    cols = [column("region", "text"), column("net_sales", "decimal"), column("orders", "integer")]
    found = facts_of(p, cols, [["GULF", "100.00", 2], ["EUROPE", "0.00", 0]], ["100.00", 2])
    assert any(f.kind == "undefined" and "Europe" in f.english for f in found)
    assert not any("USD 0.00" in f.english for f in found)


# -- P: a range partly after the data, for either end of the data -----------------------------


@pytest.mark.parametrize(
    ("reference", "question", "covered", "uncovered"),
    [
        (
            LIVE,
            "Show fulfilled sales for 15 September through 15 October 2026.",
            ("2026-09-15", "2026-09-30"),
            ("2026-10-01", "2026-10-15"),
        ),
        (
            BASELINE,
            "Fulfilled sales from 15 June to 15 July 2026, please.",
            ("2026-06-15", "2026-06-30"),
            ("2026-07-01", "2026-07-15"),
        ),
    ],
    ids=["live-tenant", "vendored-data"],
)
def test_days_partly_after_the_data_keep_their_covered_part(
    reference: date, question: str, covered: tuple[str, str], uncovered: tuple[str, str]
) -> None:
    p = ruled(question, reference)
    workflow = ReportWorkflow.__new__(ReportWorkflow)  # _clip reads only the run's dataset
    state: Any = {"dataset": {"reference_date": reference, "first_date": date(2024, 1, 1)}}
    clipped = workflow._clip(state, p)["plan"]
    ((start, end),) = [(x.start.isoformat(), x.end.isoformat()) for x in clipped.periods]
    assert (start, end) == covered
    ((u_start, u_end),) = [(x.start.isoformat(), x.end.isoformat()) for x in clipped.uncovered]
    assert (u_start, u_end) == uncovered
    cols = [column("net_sales", "decimal")]
    groups, totals = an.read_groups(clipped, cols, [["16539167.00"]], cols, [["16539167.00"]])
    found = an.facts(clipped, groups, totals, "USD")
    partial = an.partial_fact(clipped, totals, reference, "USD")
    assert partial.required
    assert "partial" in partial.english.lower()
    assert found  # the covered part is still answered


def test_days_wholly_after_the_data_are_refused() -> None:
    p = ruled("Fulfilled sales from 1 to 15 October 2026", LIVE)
    workflow = ReportWorkflow.__new__(ReportWorkflow)
    state: Any = {"dataset": {"reference_date": LIVE, "first_date": date(2024, 1, 1)}}
    assert "terminal" in workflow._clip(state, p)


# -- the smaller cases: labels, ties, mixed units, Arabic, sales reps -------------------------


def test_a_time_split_is_not_labelled_highest_first() -> None:  # case 1
    p = planned(
        {
            "measures": ["net_sales"],
            "group_by": ["month"],
            "periods": {"one": "2025"},
            "sort": "desc",
        },
        "Monthly net sales in 2025, highest first",
    )
    assert "highest first" not in p.describe()


def test_a_tie_for_the_highest_names_both() -> None:  # case 10
    p = planned(
        {
            "measures": ["orders"],
            "group_by": ["month"],
            "periods": {"one": "2025"},
            "filters": {"order_status": ["CANCELLED"]},
        },
        "Which month of 2025 had the most cancelled orders?",
    )
    cols = [column("month", "date"), column("orders", "integer")]
    rows = [["2025-01-01", 4], ["2025-02-01", 2], ["2025-04-01", 4]]
    highest = next(f for f in facts_of(p, cols, rows, [10]) if f.kind == "highest")
    assert highest.required
    assert (
        highest.english
        == "The highest number of orders was a tie between Jan 2025 and Apr 2025, at 4 each."
    )


def test_the_gap_reads_as_more_in_arabic() -> None:  # case 20
    p = planned(
        {"measures": ["net_sales"], "group_by": ["region"], "periods": {"one": "2025"}},
        "ما صافي المبيعات حسب المنطقة في 2025؟",
    )
    cols = [column("region", "text"), column("net_sales", "decimal")]
    rows = [["GULF", "295.50"], ["EUROPE", "100.00"]]
    gap = next(f for f in facts_of(p, cols, rows, ["395.50"]) if f.kind == "gap")
    assert "(195.5% more)" in gap.english
    assert "أعلى بنسبة 195.5%" in gap.arabic and "more" not in gap.arabic


@pytest.mark.parametrize(
    "question",
    [
        "Which sales rep closed the most deals in 2025?",
        "Rank our salespeople by revenue last quarter",
        "Who was the top account executive in Q1 2026?",
    ],
)
def test_a_sales_rep_ranking_goes_to_the_report_that_says_reps_are_not_recorded(
    question: str,
) -> None:  # case 17
    assert req.asks_sales_reps(question)
    route = route_chat(question, None)
    assert route.route == "report"


def test_the_sales_rep_commission_policy_stays_a_document_question() -> None:
    assert route_chat("What is the sales rep commission policy?", None).route != "report"


QUARTER_COLUMNS = [
    column("quarter", "date"),
    column("net_sales", "decimal"),
    column("orders", "integer"),
]
QUARTER_ROWS = [
    ["2025-01-01", "47720077.00", 166],
    ["2025-04-01", "72745185.00", 248],
    ["2025-07-01", "66567980.00", 238],
    ["2025-10-01", "80487170.00", 298],
]
CASE_1 = (
    "Which quarter of 2025 had the highest average order value, and by how much did it beat "
    "the lowest?"
)


def test_how_far_the_highest_beat_the_lowest_is_part_of_the_answer() -> None:  # case 1
    needs = req.read_needs(CASE_1, VOCAB)
    assert needs.spread
    raw = {"measures": ["average_order"], "group_by": ["quarter"], "periods": {"one": "2025"}}
    p = req.complete(planned({**raw, "sort": "desc"}, CASE_1), needs)
    assert req.unmet(p, needs) == []
    groups, totals = an.read_groups(
        p, QUARTER_COLUMNS, QUARTER_ROWS, QUARTER_COLUMNS[1:], [["267520412.00", 950]]
    )
    first = an.lead_facts(an.facts(p, groups, totals, "USD"))[0]
    assert first.english == (
        "The highest, Q2 2025, is USD 23,236.19 above the lowest, Q4 2025 (8.6% more)."
    )
    # A plan for the top quarter only is widened: the question names the lowest too.
    top = req.complete(planned({**raw, "sort": "desc", "top": 1}, CASE_1), needs)
    assert top.top is None and req.unmet(top, needs) == []


@pytest.mark.parametrize(
    ("sentence", "problem"),
    [
        ("Q2 2025's average order value beat Q4 2025's by USD 23.2K (8.6%).", None),
        ("Q2 2025 was USD 23.2K higher than Q4 2025.", None),
        ("Q4 2025's average order value was higher than Q2 2025's.", "is not above"),
        ("Average order value fell from Q1 2025 to Q4 2025.", None),
        ("Average order value rose from Q1 2025 to Q4 2025.", "they did not rise"),
    ],
)
def test_two_groups_compared_are_checked_by_their_order_not_the_trend(
    sentence: str, problem: str | None
) -> None:
    p = planned(
        {"measures": ["average_order"], "group_by": ["quarter"], "periods": {"one": "2025"}},
        CASE_1,
    )
    groups, totals = an.read_groups(
        p, QUARTER_COLUMNS, QUARTER_ROWS, QUARTER_COLUMNS[1:], [["267520412.00", 950]]
    )
    found = an.facts(p, groups, totals, "USD")
    problems, _ = an.check_summary([sentence], p, groups, totals, found)
    if problem is None:
        assert problems == []
    else:
        assert any(problem in x for x in problems), problems


def test_two_different_figures_are_not_called_the_same() -> None:  # case 13
    p = planned(
        {
            "measures": ["net_sales", "orders"],
            "group_by": [],
            "periods": {"each": ["Q3 2025", "Q3 2026"]},
        },
        "Sales last quarter compared with the same quarter last year.",
    )
    cols = [column("period", "text"), column("net_sales", "decimal"), column("orders", "integer")]
    rows = [["Q3 2025", "66567980.00", 238], ["Q3 2026", "94071120.00", 336]]
    groups, totals = an.read_groups(p, cols, rows, cols[1:], [["160639100.00", 574]])
    found = an.facts(p, groups, totals, "USD")
    problems, _ = an.check_summary(
        ["Both net sales and orders grew by the same percentage, 41.3% and 41.2% respectively."],
        p,
        groups,
        totals,
        found,
    )
    assert any("do not call them the same" in x for x in problems), problems


def test_a_region_by_quarter_table_is_not_labelled_highest_first() -> None:  # case 8
    p = planned(
        {
            "measures": ["net_sales"],
            "group_by": ["region", "quarter"],
            "periods": {"one": "2025"},
            "sort": "desc",
        },
        "Sales by region each quarter of 2025. Which region grew the most from Q1 to Q4?",
    )
    assert "highest first" not in p.describe()


def test_the_plan_ranks_by_the_rate_the_question_ranks_by() -> None:  # case D
    q = (
        "For 2025, which month had the highest cancellation rate? Divide cancelled orders by "
        "all orders placed that month, including pending orders. Give the winning month, "
        "cancelled count, total count and percentage."
    )
    needs = req.read_needs(q, VOCAB)
    assert needs.ranked_by == "cancellation_rate"
    # The model listed the count first, so a top-1 cut ranked by cancelled orders (May).
    p = req.complete(
        planned(
            {
                "measures": ["cancelled_orders", "orders", "cancellation_rate"],
                "group_by": ["month"],
                "periods": {"one": "2025"},
                "sort": "desc",
                "top": 1,
            },
            q,
        ),
        needs,
    )
    assert p.measures[0] == "cancellation_rate"
    rows = [["2025-03-01", 14, 82], ["2025-05-01", 15, 115]]
    groups, _totals = an.read_groups(p, RATE_COLUMNS, rows, RATE_COLUMNS[1:], [[29, 197]])
    assert [g.label for g in groups] == ["Mar 2025"]


def test_the_leader_by_units_is_ranked_first_before_its_rank_by_sales() -> None:  # case S
    q = (
        "In 2025, find the product with the most fulfilled units, then give its rank by net "
        "sales among all products that year. Name any tie."
    )
    assert req.read_needs(q, VOCAB).ranked_by == "units"


def test_the_asked_combined_share_is_stated_exactly() -> None:  # case B
    p = ruled(B)
    assert "together" in p.extras
    cols = [column("product", "text"), column("net_sales", "decimal")]
    rows = [
        ["Workflow Automation Platform 3", "7858682.00"],
        ["Workflow Automation Platform", "7425722.00"],
    ]
    groups, totals = an.read_groups(p, cols, rows, cols[1:], [["38958856.00"]])
    found = an.facts(p, groups, totals, "USD")
    rounded = ["Together, they made up 39.2% of Enterprise-tier net sales (USD 39.0M)."]
    (missing,) = an.required_facts(found, rounded)
    assert missing.kind == "together_asked" and "39.23%" in missing.english
    exact = ["Together they sold USD 15,284,404.00, 39.23% of the tier's USD 38,958,856.00."]
    assert all(f.kind != "together_asked" for f in an.required_facts(found, exact))


def test_the_summary_prompt_lists_a_difference_and_an_undefined_rate() -> None:  # case R
    from app.reporting.analysis_prompts import summary_messages

    q = (
        "In Q1 2026, what is the difference between the number of completed orders from the "
        "UAE and the number of unique customers? Give me the two numbers and the difference."
    )
    p = ruled(q)
    assert "difference" in p.extras
    cols = [column("orders", "integer"), column("customers", "integer")]
    groups, totals = an.read_groups(p, cols, [[73, 30]], cols, [[73, 30]])
    found = an.facts(p, groups, totals, "USD")
    assert any(f.kind == "difference" and "43" in f.english for f in found)
    messages = summary_messages(q, p, groups, totals, found, "USD", None)
    assert "43" in messages[-1]["content"]

    rate = planned(
        {"measures": ["cancellation_rate"], "group_by": ["month"], "periods": {"one": "2025"}}, D
    )
    rows = [["2025-03-01", 14, 82], ["2025-04-01", 0, 0], ["2025-05-01", 1, 50]]
    groups, totals = an.read_groups(rate, RATE_COLUMNS, rows, RATE_COLUMNS[1:], [[15, 132]])
    found = an.facts(rate, groups, totals, "USD")
    text = summary_messages(D, rate, groups, totals, found, "USD", None)[-1]["content"]
    assert "not defined" in text


@pytest.mark.parametrize(
    ("question", "outside"),
    [
        ("What was our profit margin by product in 2025?", True),
        ("Forecast sales for Q3 2026.", True),
        ("Convert Q1 2026 net sales into Egyptian pounds.", True),
        ("Gulf net sales on 1 April 2026 versus 2 April 2026, and the change?", False),
        ("Is a percentage change defined when the first day is zero?", False),
    ],
)
def test_what_the_sales_data_does_not_hold(question: str, outside: bool) -> None:
    assert req.outside_the_data(question) is outside


# -- the 28-question hard test of 7 Dec 2026 --------------------------------------------------

UNITS_AND_SALES = [
    column("product", "text"),
    column("units", "integer"),
    column("net_sales", "decimal"),
]
# Units rank 1, 2, 3; sales rank 3, 1, 2: every product's two ranks differ.
PRODUCT_ROWS = [
    ["Workflow Automation Platform", 30, "100.00"],
    ["Workflow Automation Platform 2", 20, "300.00"],
    ["Workflow Automation Platform 3", 10, "200.00"],
]


def completed(raw: dict[str, Any], question: str) -> an.Plan:
    return req.complete(planned(raw, question), req.read_needs(question, VOCAB))


@pytest.mark.parametrize(
    "question",
    [
        "Take the top 5 products by 2025 units. For each, give its net sales rank among all "
        "products, and say which of the five has the biggest gap between its units rank and "
        "its sales rank.",
        "Top 3 products by units in 2025 and their sales ranking among every product",
        "Which product sold the most units in 2025, and where does it rank among all products "
        "by net sales?",
    ],
)
def test_a_rank_among_all_products_is_a_named_part(question: str) -> None:  # Q28
    assert req.read_needs(question, VOCAB).dependent_rank


def test_ranks_are_taken_among_every_product_before_the_top_list_is_cut() -> None:  # Q28
    q = "Top 2 products by units in 2025; give each one's net sales rank among all products."
    p = completed(
        {
            "measures": ["units", "net_sales"],
            "group_by": ["product"],
            "periods": {"one": "2025"},
            "sort": "desc",
            "top": 2,
        },
        q,
    )
    assert "dependent_rank" in p.extras
    assert "LIMIT" not in an.compile_sql(p)[0]  # every product is queried, then cut here
    groups, totals = an.read_groups(
        p, UNITS_AND_SALES, PRODUCT_ROWS, UNITS_AND_SALES[1:], [[60, "600.00"]]
    )
    assert [g.label for g in groups] == PRODUCTS[:2]
    found = an.facts(p, groups, totals, "USD")
    ranks = next(f for f in found if f.kind == "dependent_rank")
    assert ranks.required
    assert ranks.english == (
        "Ranks among all 3: Workflow Automation Platform (1st by units sold, 3rd by net sales "
        "(tax-exclusive)); Workflow Automation Platform 2 (2nd by units sold, 1st by net sales "
        "(tax-exclusive))."
    )
    gap = next(f for f in found if f.kind == "rank_gap")
    assert gap.labels == ("Workflow Automation Platform",) and gap.required
    problems, _ = an.check_summary(
        ["Workflow Automation Platform 2 ranks 3rd by net sales."], p, groups, totals, found
    )
    assert problems == ["sentence 1: Workflow Automation Platform 2 ranks 1st or 2nd, not 3rd"]
    problems, _ = an.check_summary(
        [
            "Workflow Automation Platform has the biggest gap: 1st by units but 3rd by net "
            "sales, 2 places apart."
        ],
        p,
        groups,
        totals,
        found,
    )
    assert problems == []


def test_the_fewest_units_product_is_ranked_among_all_of_them() -> None:  # Q7
    q = (
        "In 2025, which product sold the fewest fulfilled units, and where did it rank by net "
        "sales among all products?"
    )
    p = completed(
        {
            "measures": ["units", "net_sales"],
            "group_by": ["product"],
            "periods": {"one": "2025"},
            "sort": "asc",
            "top": 1,
        },
        q,
    )
    groups, totals = an.read_groups(
        p, UNITS_AND_SALES, PRODUCT_ROWS, UNITS_AND_SALES[1:], [[60, "600.00"]]
    )
    (rank,) = [f for f in an.facts(p, groups, totals, "USD") if f.kind == "dependent_rank"]
    assert rank.english == (
        "Workflow Automation Platform 3 had the fewest units sold: 10. By net sales "
        "(tax-exclusive) it ranks 2 of 3 (USD 200.00)."
    )
    assert "had the bottom" not in p.describe()
    problems, _ = an.check_summary(
        ["Workflow Automation Platform 3 sold the fewest units and ranked 1st by net sales."],
        p,
        groups,
        totals,
        an.facts(p, groups, totals, "USD"),
    )
    assert any("not 1st" in x for x in problems)


def test_a_year_that_frames_the_named_months_needs_no_answer_of_its_own() -> None:  # Q27
    q = (
        "In Q1 2026, how many distinct customers ordered from the Gulf in January, in "
        "February, in both months, and in either month? Don't add the monthly counts."
    )
    assert req.unmet(ruled(q), req.read_needs(q, VOCAB)) == []


def test_a_bottom_list_is_worded_as_the_bottom_in_english_and_arabic() -> None:  # Q19
    q = "Bottom 2 regions by net sales in 2025, each one's share, and their share together"
    p = completed(
        {
            "measures": ["net_sales"],
            "group_by": ["region"],
            "periods": {"one": "2025"},
            "sort": "asc",
            "top": 2,
        },
        q,
    )
    cols = [column("region", "text"), column("net_sales", "decimal")]
    rows = [["EMEA", "100.00"], ["GULF", "150.00"]]
    found = facts_of(p, cols, rows, ["1000.00"])
    together = next(f for f in found if f.kind in ("together", "together_asked"))
    assert together.english.startswith("The bottom 2 together")
    assert together.arabic.startswith("أقل 2 معًا")
    assert not any(f.kind == "highest" for f in found)


@pytest.mark.parametrize(
    ("question", "margin"),
    [
        ("What was our gross margin on Workflow Automation Platform in 2025?", True),
        ("Profit by region in Q1 2026", True),
        ("How much profit did the Enterprise tier make in 2025?", True),
        ("ما هامش الربح في 2025؟", True),
        ("What is our minimum margin policy for discounts?", False),
        ("Why did margins fall last year? Explain the memo.", False),
        ("Net sales by region in Q1 2026", False),
    ],
)
def test_a_margin_figure_is_a_report_question_the_data_cannot_answer(
    question: str, margin: bool
) -> None:  # Q21: once sent to a document search
    assert req.asks_margin(question) is margin
    if margin:
        assert route_chat(question, None).route == "report"


@pytest.mark.parametrize(
    ("n", "word"),
    [
        (1, "1st"),
        (2, "2nd"),
        (3, "3rd"),
        (4, "4th"),
        (11, "11th"),
        (13, "13th"),
        (21, "21st"),
        (112, "112th"),
    ],
)
def test_ordinals(n: int, word: str) -> None:
    assert an.ordinal(n) == word
