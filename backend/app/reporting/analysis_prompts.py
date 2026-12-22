"""Prompts of a sales analysis: plan it, check the plan, summarise the verified result."""

from __future__ import annotations

import json
import re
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
from app.reporting.router import latest_period, next_to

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
    (
        "How did each tier's sales change from Q1 2025 to Q1 2026?",
        {
            "measures": ["net_sales"],
            "group_by": ["tier"],
            "periods": {"each": ["Q1 2025", "Q1 2026"]},
            "chart": "grouped_bars",
        },
    ),
    (
        "Which quarter of 2025 had the highest average order value, and how far above the "
        "lowest was it?",
        {
            "measures": ["average_order"],
            "group_by": ["quarter"],
            "periods": {"one": "2025"},
            "sort": "desc",
            "chart": "bars",
        },
    ),
    (
        "Overdue invoices by customer in 2025, top 10",
        {
            "measures": ["invoiced"],
            "group_by": ["customer"],
            "periods": {"one": "2025"},
            "filters": {"invoice_status": ["Overdue"]},
            "sort": "desc",
            "top": 10,
            "chart": "bars",
        },
    ),
    ("Forecast sales for next year", {"unsupported": "forecasts"}),
    ("Which sales rep closed the most deals?", {"unsupported": "sales reps"}),
)
_DEFAULTS: dict[str, Any] = {"filters": {}, "sort": None, "top": None}


def _examples() -> str:
    lines = ["Examples (question -> plan):"]
    for question, plan in _EXAMPLE_PLANS:
        full = plan if "unsupported" in plan else {**_DEFAULTS, **plan}
        lines.append(f'"{question}" ->\n{json.dumps(full, separators=(",", ":"))}')
    return "\n".join(lines)


_EXAMPLES = _examples()


def _relative(reference: date) -> str:
    """What "last quarter" and the like mean for this data, worked out here, not by the model."""

    month, quarter = latest_period("month", reference), latest_period("quarter", reference)
    before = next_to(quarter, -1)
    q_number = (quarter.start.month + 2) // 3
    return (
        f"Relative times, from the end of the data ({_day(reference)}): last month = "
        f"{month.label}; last quarter = {quarter.label}; the quarter before = "
        f"{before.label if before else '-'}; the same quarter last year = Q{q_number} "
        f"{quarter.start.year - 1}; this year = {reference.year}; last year = "
        f"{reference.year - 1}."
    )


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
    if matched_customers := vocab.values.get("customer"):
        known["customer"] = ", ".join(matched_customers[:8])
    since = _day(first) if first else "the first order"
    relative = _relative(reference) + "\n"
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
        "- cancellation_rate: cancelled / all orders; cancelled_orders\n"
        "- order_value: whole net value of orders holding a filtered product (each once)\n"
        "- largest_order: the single largest order's net value; largest_order_pct: that "
        "order's share of the group's net sales\n"
        "- tax_pct: tax as a percentage of net sales\n"
        f"group_by (0 to 2): {', '.join(ALL_DIMS)}. At most one of day, month, quarter, "
        "year; day only for spans up to 36 days.\n"
        'periods: {"from": "Q1 2025", "to": "Q1 2026"} for one span (split it with month, '
        'quarter or year for a trend); {"each": ["Q1 2025", "Q1 2026"]} to compare separate '
        'periods (no time split then); {"one": "2025"} for one period. Write periods as '
        '"Q1 2026", "March 2026", "2025", "H1 2026" or "3 Feb 2026 to 17 Mar 2026". When the '
        f"question names no time, use all available data: the data ends {_day(reference)}.\n"
        + relative
        + 'A change or comparison between named periods ("compare Q1 2025 and Q1 2026", "Q2 vs '
        'Q3") uses "each" with only those periods; a total or trend across a continuous span '
        '("from July 2024 to June 2026") uses "from"/"to" (with a time split only if asked for a '
        "trend or breakdown). There is no week split: use month for it.\n"
        "filters: {dimension: [values]} with values from the data:\n"
        + "\n".join(f"- {dim}: {values}" for dim, values in known.items())
        + "\n- product, customer: their names as the question writes them\n"
        "Only fulfilled orders are counted unless the question asks about order status.\n"
        'Invoices "issued" in a period: add "date": "issue_date".\n'
        "Plan days partly after the data anyway: the system reports the covered part.\n"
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


_NO_SPLIT_WORDS = re.compile(r"\bweek(?=s?\b|ly\b)", re.I)


def check_messages(question: str, plan: Plan, reference: date) -> list[dict[str, str]]:
    system = (
        "You review analysis plans before they run. Say whether the planned analysis answers "
        "the question as asked: the same figures, the same split, the same periods and the "
        "same filters. Extra figures next to the asked ones are fine; a missing split, a "
        "different period, a missing filter or a different figure is not. In this data "
        '"sales" and "revenue" mean net sales, and tax, gross sales and order counts are '
        "usual extras; only fulfilled orders count unless the question is about order "
        "status; for invoices the invoice status (such as overdue) is the filter that counts. "
        "A question without a time must use all available data. A split sorted by the figure "
        "answers which one is highest or lowest and how far apart they are. The data has no "
        "weekly split, so a month split is right for it. The system always "
        "works out totals, each item's share of the total, changes, the highest and lowest "
        "and the gap between them, so a plan need not name these, nor what it lists after "
        '"also" (it works those out too). '
        "A product filter counts that exact product only. "
        + _relative(reference)
        + " Reply with JSON only: "
        '{"answers": true} or {"answers": false, "problem": "<what is missing or different>"}.'
    )
    if any(n.startswith("The data has no") for n in plan.notes):
        # The rules chose month for a weekly split; the review is of the rest.
        question = _NO_SPLIT_WORDS.sub("month", question)
    user = f"Question: {question}\nPlanned analysis: {plan.describe()}."
    said = [n for n in plan.notes if not n.startswith("Shown as")]
    if said:
        user += " Note: " + " ".join(said)
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


def _table(plan: Plan, groups: Sequence[Group], currency: str) -> str:
    lines = []
    for g in groups:
        cells = "; ".join(
            f"{measure(m).label}: "
            + (
                display(measure(m).kind, g.values[m], currency)
                if m in g.values
                else "not defined (nothing to divide by)"
            )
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
        "smaller amounts in full or as thousands (USD 287.5K). Round to the nearest digit "
        "(54,956,563 is USD 55.0M). Do not explain causes, predict, or add advice. Answer the "
        "question first. When the question asks which grew most, say whether by amount or by "
        "percent, using the calculations given; a change between neighbouring periods is not "
        "the change over the whole span. Write month names in full (for example, January 2025 "
        "rather than Jan 2025).\n"
        'Reply with JSON only: {"sentences": ["...", "..."]} with 1 to 3 short sentences.'
    )
    total_line = "; ".join(  # the plan's own columns (a difference too), never helper keys
        f"{plan.column_label(m)}: {display(plan.column_kind(m), totals[m], currency)}"
        for m in plan.columns()
        if m in totals
    )
    user = (
        f"Question: {question}\nAnalysis: {plan.describe()}\n"
        f"Table:\n{_table(plan, groups, currency)}\n"
        f"Totals over everything counted: {total_line}\n"
        "Calculations:\n" + "\n".join(f"- {f.english}" for f in found)
    )
    if "product_tier" in plan.extras:
        user += (
            "\nProduct names end with their tier in brackets. The same name in another tier "
            "is a different product; do not say whether other tiers share a name."
        )
    if feedback:
        user += "\nYour last summary was refused: " + "; ".join(feedback) + ". Fix it."
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]
