"""Prompts of a sales analysis: plan it, check the plan, summarise the verified result."""

from __future__ import annotations

import json
from collections.abc import Sequence
from datetime import date
from decimal import Decimal
from typing import Any

from app.reporting.analysis import (
    ALL_DIMS,
    CHARTS,
    Fact,
    Group,
    Plan,
    Vocab,
    display,
    measure,
    show_value,
)

PLAN_MAX_TOKENS = 300
CHECK_MAX_TOKENS = 120
SUMMARY_MAX_TOKENS = 300


def _day(value: date) -> str:
    return f"{value.day} {value:%B %Y}"


_EXAMPLE_PLANS: tuple[tuple[str, dict[str, Any]], ...] = (
    (
        "Show the quarterly trend from Q1 2025 to Q1 2026",
        {
            "measures": ["net_sales", "orders"],
            "group_by": ["quarter"],
            "periods": {"from": "Q1 2025", "to": "Q1 2026"},
            "chart": "bars_line",
        },
    ),
    (
        "Top 5 products in 2025",
        {
            "measures": ["net_sales", "units"],
            "group_by": ["product"],
            "periods": {"one": "2025"},
            "sort": "desc",
            "top": 5,
            "chart": "bars",
        },
    ),
    (
        "Which region sold most in Q2 2026?",
        {
            "measures": ["net_sales"],
            "group_by": ["region"],
            "periods": {"one": "Q2 2026"},
            "sort": "desc",
            "chart": "bars",
        },
    ),
    (
        "Monthly orders in Egypt in 2025",
        {
            "measures": ["orders"],
            "group_by": ["month"],
            "periods": {"one": "2025"},
            "filters": {"country": ["Egypt"]},
            "chart": "line",
        },
    ),
    (
        "Compare Q1, Q2 and Q3 2025",
        {
            "measures": ["net_sales", "orders"],
            "group_by": [],
            "periods": {"each": ["Q1 2025", "Q2 2025", "Q3 2025"]},
            "chart": "bars_line",
        },
    ),
    (
        "Sales by region each quarter of 2025",
        {
            "measures": ["net_sales"],
            "group_by": ["region", "quarter"],
            "periods": {"one": "2025"},
            "chart": "grouped_bars",
        },
    ),
    (
        "What share of 2025 sales came from each tier?",
        {
            "measures": ["net_sales"],
            "group_by": ["tier"],
            "periods": {"one": "2025"},
            "sort": "desc",
            "chart": "pie",
        },
    ),
    (
        "Fulfilled sales in March 2026",
        {
            "measures": ["net_sales", "tax", "gross_sales", "orders"],
            "group_by": [],
            "periods": {"one": "March 2026"},
            "chart": "table",
        },
    ),
    (
        "Average order value per quarter in 2025",
        {
            "measures": ["average_order"],
            "group_by": ["quarter"],
            "periods": {"one": "2025"},
            "chart": "line",
        },
    ),
    (
        "Which month of 2025 had the most orders?",
        {
            "measures": ["orders"],
            "group_by": ["month"],
            "periods": {"one": "2025"},
            "sort": "desc",
            "top": 1,
            "chart": "table",
        },
    ),
    ("Forecast sales for next year", {"unsupported": "forecasts"}),
)
_DEFAULTS: dict[str, Any] = {"filters": {}, "sort": None, "top": None}


def _examples() -> str:
    lines = ["Examples (question -> plan):"]
    for question, plan in _EXAMPLE_PLANS:
        full = plan if "unsupported" in plan else {**_DEFAULTS, **plan}
        lines.append(f'"{question}" ->\n{json.dumps(full, separators=(",", ":"))}')
    return "\n".join(lines)


_EXAMPLES = _examples()


def plan_messages(
    question: str,
    vocab: Vocab,
    first: date | None,
    reference: date,
    feedback: Sequence[str] | None = None,
) -> list[dict[str, str]]:
    known = {
        dim: ", ".join(show_value(dim, v) for v in vocab.values.get(dim, ()))
        for dim in ("region", "country", "tier", "order_status", "invoice_status")
    }
    since = _day(first) if first else "the first order"
    system = (
        "You plan analyses of NileTech's sales data. Read the question and choose the building "
        "blocks that answer it exactly. You never write SQL or numbers: the system runs your "
        "plan and checks every figure.\n\n"
        f"Data: orders from {since} up to {_day(reference)}, in USD, dated by order date.\n"
        "measures (1 to 3, the first is the main one):\n"
        "- net_sales: tax-exclusive sales; tax; gross_sales: tax-inclusive\n"
        "- orders: number of orders; customers: customers who ordered\n"
        "- average_order: average order value (net sales / orders)\n"
        "- units: units sold (with products); invoiced: invoice amounts (with invoices)\n"
        f"group_by (0 to 2): {', '.join(ALL_DIMS)}. At most one of month, quarter, year.\n"
        'periods: {"from": "Q1 2025", "to": "Q1 2026"} for one span (split it with month, '
        'quarter or year for a trend); {"each": ["Q1 2025", "Q1 2026"]} to compare separate '
        'periods (no time split then); {"one": "2025"} for one period. Write periods as '
        '"Q1 2026", "March 2026", "2025", "H1 2026" or "3 Feb 2026 to 17 Mar 2026". When the '
        f"question names no time, use the latest data: the data ends {_day(reference)}.\n"
        "filters: {dimension: [values]} with values from the data:\n"
        + "\n".join(f"- {dim}: {values}" for dim, values in known.items())
        + "\n- product, customer: their names as the question writes them\n"
        "Only fulfilled orders are counted unless the question asks about order status.\n"
        'sort: "desc", "asc" or null. top: a number for "top 5", "best 3", "lowest 2", or null.\n'
        f"chart: one of {', '.join(CHARTS)}: bars to compare items, line for a trend, "
        "bars_line for an amount and a count over time, grouped_bars for two splits, pie for "
        "shares of a whole (6 parts at most), table for one total.\n"
        "If the data cannot answer it (forecasts, profit or margins, costs, sales reps, targets, "
        'other currencies), reply {"unsupported": "<what is missing>"}.\n\n'
        f"{_EXAMPLES}\n\n"
        "Reply with one JSON object only, with the keys measures, group_by, periods, filters, "
        "sort, top and chart."
    )
    user = f"Question: {question}"
    if feedback:
        user += "\nYour last plan was refused: " + "; ".join(feedback) + ". Fix it."
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


def check_messages(question: str, plan: Plan) -> list[dict[str, str]]:
    system = (
        "You review analysis plans before they run. Say whether the planned analysis answers "
        "the question as asked: the same figures, the same split, the same periods and the "
        "same filters. Extra figures next to the asked ones are fine; a missing split, a "
        "different period, a missing filter or a different figure is not. In this data "
        '"sales" and "revenue" mean net sales, and tax, gross sales and order counts are '
        "usual extras; only fulfilled orders count unless the question is about order "
        "status. A question without a time may use the latest data. Reply with JSON only: "
        '{"answers": true} or {"answers": false, "problem": "<what is missing or different>"}.'
    )
    user = f"Question: {question}\nPlanned analysis: {plan.describe()}."
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


def _table(plan: Plan, groups: Sequence[Group], currency: str) -> str:
    lines = []
    for g in groups:
        cells = "; ".join(
            f"{measure(m).label}: {display(measure(m).kind, g.values[m], currency)}"
            for m in plan.shown()
        )
        lines.append(f"- {g.label}: {cells}")
    return "\n".join(lines)


def summary_messages(
    question: str,
    plan: Plan,
    groups: Sequence[Group],
    totals: dict[str, Decimal],
    found: Sequence[Fact],
    currency: str,
    feedback: Sequence[str] | None = None,
) -> list[dict[str, str]]:
    system = (
        "You write the short summary of a verified sales analysis for an employee. Use only "
        "the figures and calculations given; every number you write is checked against them. "
        "Write amounts of a million or more as millions with one decimal (USD 80.9M) and "
        "smaller amounts in full or as thousands (USD 287.5K). Do not explain causes, "
        "predict, or add advice. Answer the question first.\n"
        'Reply with JSON only: {"sentences": ["...", "..."]} with 1 to 3 short sentences.'
    )
    total_line = "; ".join(
        f"{measure(m).label}: {display(measure(m).kind, v, currency)}" for m, v in totals.items()
    )
    user = (
        f"Question: {question}\nAnalysis: {plan.describe()}\n"
        f"Table:\n{_table(plan, groups, currency)}\n"
        f"Totals over everything counted: {total_line}\n"
        "Calculations:\n" + "\n".join(f"- {f.english}" for f in found)
    )
    if feedback:
        user += "\nYour last summary was refused: " + "; ".join(feedback) + ". Fix it."
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]
