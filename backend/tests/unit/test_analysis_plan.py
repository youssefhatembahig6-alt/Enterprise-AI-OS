"""Sales analysis plans (app.reporting.analysis): the model's plan is checked by rules, the
SQL is written here, results must add up, and every number in a summary is checked."""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal
from typing import Any

import pytest

from app.actions.figure import render_figure
from app.actions.pdf import build_html
from app.reporting import analysis as an
from app.reporting.analysis_prompts import check_messages, plan_messages, summary_messages
from app.reporting.provenance import needs_other_source
from app.reporting.router import names_time
from app.reporting.sql_guard import validate_sql

VOCAB = an.vocab_from(
    [
        ("region", "GULF"),
        ("region", "NORTH_AFRICA"),
        ("region", "EMEA"),
        ("region", "EUROPE"),
        ("country", "AE"),
        ("country", "EG"),
        ("tier", "Business"),
        ("tier", "Enterprise"),
        ("product", "Analytics Workspace"),
        ("product", "Integration Gateway 2"),
        ("order_status", "FULFILLED"),
        ("order_status", "PENDING"),
        ("order_status", "CANCELLED"),
        ("invoice_status", "OVERDUE"),
        ("invoice_status", "PAID"),
    ],
    ["Acme Trading LLC", "Nile Foods"],
)
TREND_Q = "Show the quarterly trend from Q1 2025 to Q1 2026"
TREND = {
    "measures": ["net_sales", "orders"],
    "group_by": ["quarter"],
    "periods": {"from": "Q1 2025", "to": "Q1 2026"},
    "filters": {},
    "sort": None,
    "top": None,
    "chart": "bars_line",
}


def plan(raw: dict[str, Any], question: str = TREND_Q) -> an.Plan:
    return an.read_plan(json.dumps(raw), question, VOCAB)


def rejected(raw: dict[str, Any], question: str = TREND_Q) -> str:
    with pytest.raises(an.PlanRejected) as caught:
        plan(raw, question)
    return "; ".join(caught.value.problems)


# -- reading plans -------------------------------------------------------------------------


def test_the_trend_question_becomes_a_quarterly_plan() -> None:
    p = plan(TREND)
    assert p.dims == ("quarter",)
    assert (p.periods[0].start.isoformat(), p.periods[0].end.isoformat()) == (
        "2025-01-01",
        "2026-03-31",
    )
    assert p.statuses == ("FULFILLED",) and p.source == "orders" and p.chart == "bars_line"
    assert p.describe() == (
        "net sales and orders by quarter, Q1 2025 to Q1 2026 (fulfilled orders)"
    )


@pytest.mark.parametrize(
    ("raw", "question", "problem"),
    [
        ({**TREND, "measures": ["profit"]}, TREND_Q, "unknown measures"),
        ({**TREND, "group_by": ["salesperson"]}, TREND_Q, "unknown group_by"),
        ({**TREND, "group_by": ["month", "quarter"]}, TREND_Q, "only one of day, month"),
        ({**TREND, "periods": {"one": "sometime"}}, TREND_Q, "could not read the period"),
        ({**TREND, "periods": {"from": "Q2 2026", "to": "Q1 2025"}}, TREND_Q, "is before"),
        ({**TREND, "filters": {"region": ["Mars"]}}, TREND_Q, "no region called 'Mars'"),
        (
            # Quarters a year apart split by month: neither the quarters nor one span.
            {**TREND, "group_by": ["month"], "periods": {"each": ["Q1 2025", "Q1 2026"]}},
            TREND_Q,
            "not both",
        ),
        (
            {**TREND, "periods": {"one": "2023"}},
            "Sales by quarter in 2025",
            "names 2025, not 2023",
        ),
        (
            {**TREND, "group_by": ["product"], "measures": ["tax"]},
            "Tax by product in 2025",
            "tax is not available by product",
        ),
        (
            {**TREND, "measures": ["units", "invoiced"], "group_by": []},
            TREND_Q,
            "cannot be combined",
        ),
        (
            {**TREND, "group_by": ["month"], "periods": {"from": "2020", "to": "2026"}},
            "monthly sales 2020 to 2026",
            "more than 36 months",
        ),
    ],
)
def test_a_plan_that_breaks_a_rule_is_refused_with_what_to_fix(
    raw: dict[str, Any], question: str, problem: str
) -> None:
    assert problem in rejected(raw, question)


def test_filters_match_the_values_the_data_holds() -> None:
    p = plan(
        {**TREND, "filters": {"region": ["gulf", "North Africa"], "country": ["UAE"]}},
        "Gulf and North Africa sales in the UAE from Q1 2025 to Q1 2026",
    )
    assert dict(p.filters) == {"country": ("AE",), "region": ("GULF", "NORTH_AFRICA")}
    assert "region Gulf and North Africa" in p.describe()
    assert "country United Arab Emirates" in p.describe()


def test_order_status_and_invoice_plans_count_the_right_orders() -> None:
    by_status = plan({**TREND, "group_by": ["order_status"], "periods": {"one": "2025"}}, "2025")
    assert by_status.statuses == ()
    pending = plan(
        {**TREND, "group_by": [], "filters": {"order_status": ["pending"]}, "periods": "2025"},
        "pending orders in 2025",
    )
    assert pending.statuses == ("PENDING",) and pending.filters == ()
    overdue = plan(
        {
            "measures": ["invoiced"],
            "group_by": [],
            "periods": {"one": "2025"},
            "filters": {"invoice_status": ["overdue"]},
        },
        "overdue invoices in 2025",
    )
    assert overdue.source == "invoices" and overdue.statuses == ("FULFILLED",)


def test_customers_are_always_a_top_list_and_products_use_order_lines() -> None:
    p = plan(
        {"measures": ["net_sales"], "group_by": ["customer"], "periods": {"one": "2025"}},
        "sales by customer in 2025",
    )
    assert (p.top, p.order) == (an.DEFAULT_CUSTOMER_TOP, "desc")
    products = plan(
        {
            "measures": ["net_sales", "units"],
            "group_by": ["product"],
            "periods": {"one": "2025"},
            "top": 5,
        },
        "Top 5 products in 2025",
    )
    assert products.source == "lines" and products.order == "desc"
    assert products.describe().startswith("the top 5 products by net sales (with units sold)")


def test_the_model_can_say_the_data_cannot_answer() -> None:
    with pytest.raises(an.PlanUnsupported):
        an.read_plan('{"unsupported": "forecasts"}', "forecast 2027", VOCAB)


@pytest.mark.parametrize(
    ("raw", "asked", "chosen"),
    [
        (TREND, "line", "line"),
        ({**TREND, "group_by": ["region"], "periods": {"one": "2025"}}, "line", "bars"),
        ({**TREND, "group_by": ["region", "quarter"], "periods": {"one": "2025"}}, "pie", None),
        ({**TREND, "group_by": [], "periods": {"one": "Q1 2026"}}, "bars", "table"),
        ({**TREND, "group_by": ["tier"], "periods": {"one": "2025"}}, "pie", "pie"),
        ({**TREND, "group_by": ["tier"], "periods": {"one": "2025"}, "top": 2}, "pie", "bars"),
    ],
)
def test_the_chart_must_fit_the_data(raw: dict[str, Any], asked: str, chosen: str | None) -> None:
    p = plan({**raw, "chart": asked}, "2025 2026 Q1 2026 Q1 2025")
    assert p.chart == (chosen or "grouped_bars")
    if p.chart != asked:
        assert p.notes and p.notes[0].startswith("Shown as")


# -- the query -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    "raw",
    [
        TREND,
        {**TREND, "group_by": ["product"], "measures": ["net_sales", "units"], "top": 5},
        {**TREND, "group_by": ["customer", "quarter"], "filters": {"country": ["Egypt"]}},
        {**TREND, "group_by": [], "periods": {"each": ["Q1 2025", "Q2 2025", "Q1 2026"]}},
        {**TREND, "measures": ["average_order"], "group_by": ["region"]},
        {"measures": ["invoiced"], "periods": {"one": "2025"}, "group_by": ["invoice_status"]},
    ],
)
def test_the_sql_is_written_from_the_plan_and_passes_the_guard(raw: dict[str, Any]) -> None:
    p = plan(raw, "Q1 2025 to Q1 2026 Q2 2025 2025")
    grouped, totals = an.compile_sql(p)
    for sql in (grouped, totals):
        validated = validate_sql(sql)
        assert validated.relations <= {
            "sales_orders",
            "sales_order_lines",
            "sales_products",
            "sales_customers",
            "sales_invoices",
        }
    assert "GROUP BY" not in totals and "LIMIT" not in totals
    if p.statuses:
        assert "o.status IN ('FULFILLED')" in grouped


def test_filter_values_cannot_break_out_of_the_query() -> None:
    vocab = an.vocab_from([("region", "O'BRIEN")])
    p = an.read_plan(json.dumps({**TREND, "filters": {"region": ["O'BRIEN"]}}), TREND_Q, vocab)
    grouped, _ = an.compile_sql(p)
    assert "IN ('O''BRIEN')" in grouped
    validate_sql(grouped)


# -- results -------------------------------------------------------------------------------

QUARTERS = [
    ("2025-01-01", "47720077.00", 166),
    ("2025-04-01", "72745185.00", 248),
    ("2025-07-01", "66567980.00", 238),
    ("2025-10-01", "80487170.00", 298),
    ("2026-01-01", "80934385.00", 291),
]
COLUMNS = [
    {"name": "quarter", "type": "date"},
    {"name": "net_sales", "type": "decimal"},
    {"name": "orders", "type": "integer"},
]
TOTAL_COLUMNS = COLUMNS[1:]


def trend_result() -> tuple[an.Plan, list[an.Group], dict[str, Decimal]]:
    p = plan(TREND)
    net = sum(Decimal(n) for _, n, _ in QUARTERS)
    orders = sum(o for _, _, o in QUARTERS)
    groups, totals = an.read_groups(
        p,
        COLUMNS,
        [list(row) for row in reversed(QUARTERS)],
        TOTAL_COLUMNS,
        [[format(net, "f"), orders]],
    )
    return p, groups, totals


def test_groups_come_back_in_time_order_with_labels() -> None:
    _p, groups, totals = trend_result()
    assert [g.label for g in groups] == ["Q1 2025", "Q2 2025", "Q3 2025", "Q4 2025", "Q1 2026"]
    assert totals["orders"] == 1241


def test_groups_that_do_not_add_up_to_the_totals_are_refused() -> None:
    p = plan(TREND)
    with pytest.raises(an.ResultRejected, match="groups_do_not_add_up"):
        an.read_groups(p, COLUMNS, [list(r) for r in QUARTERS], TOTAL_COLUMNS, [["1.00", 1]])


def test_wrong_columns_or_rounded_money_are_refused() -> None:
    p = plan(TREND)
    with pytest.raises(an.ResultRejected, match="wrong_output_types"):
        an.read_groups(
            p,
            [COLUMNS[0], {"name": "net_sales", "type": "integer"}, COLUMNS[2]],
            [["2025-01-01", 1, 1]],
            TOTAL_COLUMNS,
            [["1.00", 1]],
        )
    with pytest.raises(an.ResultRejected, match="value_changing_cast"):
        an.read_groups(p, COLUMNS, [["2025-01-01", "1.5", 1]], TOTAL_COLUMNS, [["1.5", 1]])


def test_the_calculations_are_exact() -> None:
    p, groups, totals = trend_result()
    found = an.facts(p, groups, totals, "USD")
    change = next(f for f in found if f.kind == "change")
    assert change.english == (
        "Net sales (tax-exclusive) rose from USD 47,720,077.00 in Q1 2025 to "
        "USD 80,934,385.00 in Q1 2026, a change of USD 33,214,308.00 (69.6%)."
    )
    assert change.percents == (Decimal("69.6"),) and change.sign == 1
    highest = next(f for f in found if f.kind == "highest")
    assert highest.labels == ("Q1 2026",)
    assert "ارتفع" in change.arabic


def test_shares_and_the_average_order_value() -> None:
    p = plan(
        {"measures": ["net_sales", "average_order"], "group_by": ["region"], "periods": "2025"},
        "sales by region in 2025",
    )
    rows = [["GULF", "300.00", 3], ["EUROPE", "100.00", 1]]
    columns = [
        {"name": "region", "type": "text"},
        {"name": "net_sales", "type": "decimal"},
        {"name": "orders", "type": "integer"},
    ]
    groups, totals = an.read_groups(p, columns, rows, columns[1:], [["400.00", 4]])
    assert groups[0].values["average_order"] == Decimal("100.00")
    found = an.facts(p, groups, totals, "USD")
    highest = next(f for f in found if f.kind == "highest")
    assert highest.english == (
        "The highest net sales (tax-exclusive) was Gulf: USD 300.00, 75.0% of the total USD 400.00."
    )


# -- summaries -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("sentence", "problem"),
    [
        ("Net sales grew 69.6% from Q1 2025 to Q1 2026, reaching USD 80.9M.", None),
        ("Net sales rose from USD 47,720,077.00 in Q1 2025 to USD 80,934,385.00.", None),
        ("Q1 2026 was the highest quarter with 291 orders.", None),
        ("Net sales grew 72% over the year.", "72% is not a calculated value"),
        ("Net sales reached USD 95.2M in Q1 2026.", "is not the figure of Q1 2026"),
        ("Net sales fell from Q1 2025 to Q1 2026.", "rose, they did not fall"),
        ("Q2 2025 was the highest quarter.", "Q2 2025 is not the highest"),
        ("Q3 2025 had USD 80.9M of net sales.", "is not the figure of Q3 2025"),
        ("Sales grew because of the new Gulf customers.", "no causes"),
    ],
)
def test_every_number_in_a_summary_is_checked(sentence: str, problem: str | None) -> None:
    p, groups, totals = trend_result()
    found = an.facts(p, groups, totals, "USD")
    problems, _cites = an.check_summary([sentence], p, groups, totals, found)
    if problem is None:
        assert problems == []
    else:
        assert any(problem in x for x in problems), problems


@pytest.mark.parametrize(
    ("sentence", "right"),
    [
        ("A had the highest units sold at 144, followed by B with 152 units.", False),  # live
        ("B had the highest units sold at 152, followed by A with 144 units.", True),
        ("A had the highest net sales at USD 400.00, while B had the most units at 152.", True),
        ("B had the fewest units at 152.", False),
    ],
)
def test_the_leader_of_a_second_figure_is_checked(sentence: str, right: bool) -> None:
    p = plan(
        {"measures": ["net_sales", "units"], "group_by": ["product"], "periods": "2025"},
        "net sales and units by product in 2025",
    )
    columns = [
        {"name": "product", "type": "text"},
        {"name": "net_sales", "type": "decimal"},
        {"name": "units", "type": "integer"},
    ]
    rows = [["A", "400.00", 144], ["B", "300.00", 152]]
    groups, totals = an.read_groups(p, columns, rows, columns[1:], [["700.00", 296]])
    found = an.facts(p, groups, totals, "USD")
    problems, _cites = an.check_summary([sentence], p, groups, totals, found)
    assert (problems == []) is right, problems


def test_a_checked_summary_cites_the_cells_it_states() -> None:
    p, groups, totals = trend_result()
    found = an.facts(p, groups, totals, "USD")
    _problems, cites = an.check_summary(
        ["Q1 2026 net sales were USD 80,934,385.00."], p, groups, totals, found
    )
    assert cites == [[(4, "net_sales")]]


def test_the_prompts_carry_the_catalogue_the_plan_and_the_figures() -> None:
    messages = plan_messages(TREND_Q, VOCAB, date(2024, 7, 1), date(2026, 6, 30))
    system = messages[0]["content"]
    assert "average_order" in system and "grouped_bars" in system
    assert "Gulf" in system and "30 June 2026" in system
    assert '"Show the quarterly trend from Q1 2025 to Q1 2026"' in system
    p, groups, totals = trend_result()
    assert p.describe() in check_messages(TREND_Q, p, date(2026, 6, 30))[1]["content"]
    found = an.facts(p, groups, totals, "USD")
    content = summary_messages(TREND_Q, p, groups, totals, found, "USD")[1]["content"]
    assert "Q1 2026: Net sales (tax-exclusive): USD 80,934,385.00; Orders: 291" in content


def test_summary_and_check_replies_are_read_strictly() -> None:
    assert an.parse_summary('{"sentences": ["One.", {"text": "Two."}]}') == ["One.", "Two."]
    assert an.plan_check_answer('{"answers": false, "problem": "no split"}') == (
        False,
        "no split",
    )
    with pytest.raises(ValueError):
        an.plan_check_answer('{"answers": "yes"}')


# -- what is published ---------------------------------------------------------------------


def published(p: an.Plan, groups: list[an.Group]) -> dict[str, Any]:
    built = an.build_table(p, groups, "00000000-0000-0000-0000-000000000001", "USD")
    return {
        "title": p.title(),
        "period": p.whole.model_dump(mode="json"),
        "definition": {
            "date_basis": "order_date",
            "included_statuses": ["FULFILLED"],
            "excluded_statuses": ["PENDING", "CANCELLED"],
            "currency": "USD",
            "tax_treatment": "net is tax-exclusive",
            "grain": "by_quarter",
        },
        "table": {"columns": built.columns, "rows": built.rows, "row_labels": built.row_labels},
        "narrative": [{"text": "Net sales grew 69.6%.", "citations": ["c1"]}],
        "citations": built.citations,
        "verification": {"label": "figures_verified_summary_numbers_checked"},
        "evidence": {"evidence_id": "e1", "result_sha256": "a", "dataset_fingerprint": "d"},
        "more_evidence": [{"evidence_id": "e2", "result_sha256": "b", "dataset_fingerprint": "d"}],
        "analysis": {"plan": p.describe()},
        "chart": an.chart_spec(p, groups),
    }


@pytest.mark.parametrize("kind", ["bars_line", "bars", "line", "pie", "table"])
def test_each_chart_kind_draws_from_the_table(kind: str) -> None:
    p, groups, _totals = trend_result()
    result = published(p, groups)
    result["chart"]["kind"] = kind
    if kind == "table":
        with pytest.raises(Exception, match=r"no table|missing money|chart"):
            render_figure(result)
        return
    rendered = render_figure(result)
    assert rendered.png.startswith(b"\x89PNG")
    assert rendered.spec.kind == kind and "Exact figures are in the table" in rendered.spec.caption


def test_grouped_bars_and_the_pdf_of_an_analysis() -> None:
    p = plan(
        {"measures": ["net_sales"], "group_by": ["region", "quarter"], "periods": "2025"},
        "sales by region each quarter of 2025",
    )
    columns = [
        {"name": "region", "type": "text"},
        {"name": "quarter", "type": "date"},
        {"name": "net_sales", "type": "decimal"},
    ]
    rows = [
        [region, quarter, "100.00"]
        for region in ("GULF", "EUROPE")
        for quarter in ("2025-01-01", "2025-04-01")
    ]
    groups, _ = an.read_groups(p, columns, rows, columns[2:], [["400.00"]])
    result = published(p, groups)
    assert result["chart"]["kind"] == "grouped_bars"
    assert result["chart"]["x"] == ["Q1 2025", "Q2 2025", "Q1 2025", "Q2 2025"]
    assert render_figure(result).png.startswith(b"\x89PNG")
    html, _labels = build_html(result, "Finance Reader")
    assert "Totals" in html and "Net sales by region and quarter" in html


def test_months_may_be_named_in_full_and_are_still_checked() -> None:
    p = plan(
        {"measures": ["orders"], "group_by": ["month"], "periods": {"one": "2025"}},
        "Monthly orders in 2025",
    )
    columns = [{"name": "month", "type": "date"}, {"name": "orders", "type": "integer"}]
    rows: list[list[Any]] = [[f"2025-{m:02d}-01", 30 + m] for m in range(1, 13)]
    total = sum(30 + m for m in range(1, 13))
    groups, totals = an.read_groups(p, columns, rows, columns[1:], [[total]])
    found = an.facts(p, groups, totals, "USD")
    ok, _ = an.check_summary(["November had 41 orders."], p, groups, totals, found)
    assert ok == []
    wrong, _ = an.check_summary(["November had 42 orders."], p, groups, totals, found)
    assert any("is not the figure of Nov 2025" in w for w in wrong)


def region_quarters() -> tuple[an.Plan, list[an.Group], dict[str, Decimal]]:
    p = plan(
        {"measures": ["net_sales"], "group_by": ["region", "quarter"], "periods": "2025"},
        "sales by region each quarter of 2025",
    )
    columns = [
        {"name": "region", "type": "text"},
        {"name": "quarter", "type": "date"},
        {"name": "net_sales", "type": "decimal"},
    ]
    values = {
        "EMEA": ("12.00", "15.00", "19.40", "19.20"),
        "GULF": ("9.00", "8.00", "7.00", "6.00"),
    }
    rows: list[list[Any]] = [
        [region, f"2025-{3 * q + 1:02d}-01", amount]
        for region, amounts in values.items()
        for q, amount in enumerate(amounts)
    ]
    total = sum(Decimal(r[2]) for r in rows)
    groups, totals = an.read_groups(p, columns, rows, columns[2:], [[format(total, "f")]])
    return p, groups, totals


@pytest.mark.parametrize(
    ("sentence", "problem"),
    [
        ("EMEA rose from 12.00 in Q1 to 19.40 in Q3, then 19.20 in Q4.", None),
        ("EMEA rose from 12.00 in Q1 to 19.20 in Q3.", "19.20 is not the figure of EMEA · Q3"),
        ("Gulf grew over the year, ending at 6.00 in Q4.", "fell, they did not rise"),
        ("EMEA grew from 12.00 in Q1 to 19.20 in Q4, a 60.0% rise.", None),
    ],
)
def test_two_splits_check_each_number_against_the_nearest_group(
    sentence: str, problem: str | None
) -> None:
    p, groups, totals = region_quarters()
    found = an.facts(p, groups, totals, "USD")
    assert sum(f.kind == "change" for f in found) == 2  # one per region
    problems, _ = an.check_summary([sentence], p, groups, totals, found)
    if problem is None:
        assert problems == []
    else:
        assert any(problem in x for x in problems), problems


def test_the_top_month_reads_as_a_sentence_with_its_share() -> None:
    p = plan(
        {
            "measures": ["orders"],
            "group_by": ["month"],
            "periods": {"one": "2025"},
            "sort": "desc",
            "top": 1,
        },
        "Which month of 2025 had the most orders?",
    )
    assert p.describe().startswith("the month with the highest orders, 2025")
    columns = [{"name": "month", "type": "date"}, {"name": "orders", "type": "integer"}]
    groups, totals = an.read_groups(p, columns, [["2025-11-01", 115]], columns[1:], [[950]])
    found = an.facts(p, groups, totals, "USD")
    assert found[0].english == "Nov 2025 had the highest orders: 115."
    problems, _ = an.check_summary(
        ["November had the most orders, 115, which is 12.1% of 950."], p, groups, totals, found
    )
    assert problems == []


def test_top_products_with_nested_names_and_their_combined_share() -> None:
    p = plan(
        {
            "measures": ["net_sales"],
            "group_by": ["product"],
            "periods": {"one": "2025"},
            "sort": "desc",
            "top": 3,
        },
        "Top 3 products by net sales in 2025",
    )
    columns = [{"name": "product", "type": "text"}, {"name": "net_sales", "type": "decimal"}]
    rows: list[list[Any]] = [["Platform", "35.50"], ["Platform 2", "33.40"], ["Suite", "29.60"]]
    groups, totals = an.read_groups(p, columns, rows, columns[1:], [["200.00"]])
    found = an.facts(p, groups, totals, "USD")
    together = next(f for f in found if f.kind == "together")
    assert together.numbers == (Decimal("98.50"), Decimal("200.00"))
    ok = [
        "The top 3 products were Platform (35.50), Platform 2 (33.40) and Suite (29.60).",
        "Together the top 3 sold 98.50, which is 49.3% of 200.00.",
    ]
    problems, _ = an.check_summary(ok, p, groups, totals, found)
    assert problems == []
    listed = ["Platform (USD 35.50), Platform 2 (USD 33.40) and Suite (USD 29.60) led."]
    assert an.check_summary(listed, p, groups, totals, found)[0] == []
    colon = ["Platform: USD 35.50, Platform 2: USD 33.40, Suite: USD 29.60."]
    assert an.check_summary(colon, p, groups, totals, found)[0] == []
    swapped = ["Platform (USD 33.40), Platform 2 (USD 35.50)."]
    assert an.check_summary(swapped, p, groups, totals, found)[0] != []
    wrong, _ = an.check_summary(["Platform 2 sold 35.50."], p, groups, totals, found)
    assert any("not the figure of Platform 2" in w for w in wrong), wrong


def test_customer_ranking_keeps_unnamed_sales_only_in_totals() -> None:
    p = plan({**TREND, "group_by": ["customer"], "measures": ["net_sales"], "top": 2})
    grouped, totals = an.compile_sql(p)
    for sql in (grouped, totals, an.customer_names_sql(p)):
        validate_sql(sql)
    assert "c.name <> 'Uploaded file'" in grouped.split("GROUP BY")[0]
    assert "Uploaded file" not in totals
    assert "placeholder_amount" in an.customer_names_sql(p)
    fact = an.customer_names_fact(p, [5, 2, 3, Decimal("1234.56")], 2, "USD")
    assert "USD 1,234.56" in fact.english and fact.required


@pytest.mark.parametrize(
    "claim",
    [
        "According to the quarterly report, Q1 2026 revenue was USD 80,934,385.00.",
        "The figures match the register.",
        "The spreadsheet confirms sales of USD 80,934,385.00.",
    ],
)
def test_register_cannot_verify_another_source(claim: str) -> None:
    p, groups, totals = trend_result()
    problems, _ = an.check_summary([claim], p, groups, totals, an.facts(p, groups, totals, "USD"))
    assert any("source" in problem for problem in problems)


@pytest.mark.parametrize(
    "question",
    [
        "Compare the workbook against the order register.",
        "Does the quarterly sales report match the register?",
        "What does the Q3 report say about revenue?",
        "Compare 2025 sales to the annual report.",
        "Q3 2026 revenue in the quarterly sales report",
        "What was revenue according to last year's statement?",
        "Is our revenue the same as in the finance spreadsheet?",
    ],
)
def test_a_figure_asked_from_another_source(question: str) -> None:
    assert needs_other_source(question)


@pytest.mark.parametrize(
    "question",
    [
        "Generate a sales report comparing Q1 and Q2.",
        "I need a sales report from January 2026 to March 2026",
        "Give me the monthly sales report for 2026 versus 2025",
        "Compare Q1 and Q2 2026 in a report",
        "What were net sales in Q2 2026 per region? Put it in a document",
        "Generate a quarterly sales report from the register for Q2 2026",
        "Net sales from the order register in Q2 2026",
        "اعمل تقرير مبيعات عن الربع الثاني 2026",
    ],
)
def test_a_report_asked_for_as_output(question: str) -> None:
    assert not needs_other_source(question)


@pytest.mark.parametrize(
    ("question", "named"),
    [
        ("What were net sales in May?", True),
        ("Net sales in ٢٠٢٦", True),
        ("Sales so far this year", True),
        ("مبيعات الربع الثاني", True),
        ("Sales since the summer", True),
        ("Net sales by month", False),
        ("Sales by region from Egypt customers", False),
        ("May I see net sales by region?", False),
        ("Which customers generate the most revenue?", False),
    ],
)
def test_only_a_question_without_a_time_means_all_data(question: str, named: bool) -> None:
    assert names_time(question) is named


def test_the_period_of_all_data_is_stated_even_when_the_draft_omits_it() -> None:
    label = "July 2024 to September 2026"
    scope = an.Fact(f"All available data: {label}.", "", (), (), (label,), (), "coverage")
    assert an.required_facts([scope], ["EMEA sold the most."]) == [scope]
    assert an.required_facts([scope], [f"EMEA sold the most in {label}."]) == []
