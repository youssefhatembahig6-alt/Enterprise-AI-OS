"""Published report results used to test (and preview) the PDF attachment.

Synthetic test data in the exact shape ``ReportWorkflow._build_result`` publishes. The
amounts are made up for layout review; they are not NileTech figures.
"""

from __future__ import annotations

import copy
from typing import Any

FAKE = "FAKE INFERENCE (deterministic development double, not model output)"
COLUMNS = [
    {"key": "order_count", "label": "Fulfilled orders", "type": "integer"},
    {"key": "net_sales", "label": "Net sales (tax-exclusive)", "type": "money"},
    {"key": "tax_amount", "label": "Tax", "type": "money"},
    {"key": "gross_sales", "label": "Gross sales (tax-inclusive)", "type": "money"},
]


def _money(currency: str, value: str) -> str:
    whole, _, frac = value.partition(".")
    sign = "-" if whole.startswith("-") else ""
    return f"{currency} {sign}{int(whole.lstrip('-')):,}.{frac}"


def _row(
    currency: str, orders: int, net: str, tax: str, gross: str, ev: str, suffix: str = ""
) -> list[dict[str, Any]]:
    cells: list[dict[str, Any]] = []
    values: tuple[tuple[str, int | str], ...] = (
        ("order_count", orders),
        ("net_sales", net),
        ("tax_amount", tax),
        ("gross_sales", gross),
    )
    for column, value in values:
        display = f"{value:,}" if column == "order_count" else _money(currency, str(value))
        cells.append(
            {
                "column": column,
                "value": value,
                "display": display,
                "ref": {"evidence_id": ev, "row": 0, "column": column},
                "citation_id": f"c{len(cells) + 1}{suffix}",
            }
        )
    return cells


def _evidence(ev: str, sha: str) -> dict[str, str]:
    return {
        "evidence_id": ev,
        "result_sha256": sha,
        "dataset_fingerprint": "niletech_sales_v1:3f0c9a7e5d21b84c",
    }


DEFINITION = {
    "date_basis": "fulfilled_at",
    "included_statuses": ["fulfilled"],
    "excluded_statuses": ["cancelled", "pending", "refunded"],
    "currency": "USD",
    "tax_treatment": "net is tax-exclusive; gross = net + tax",
    "grain": "total",
}

VERIFICATION = {
    "label": "figures_verified_structured_only",
    "figures": "exact_decimal_match_to_evidence",
    "query_semantics": "verified_against_report_definition",
    "join_multiplicity": "verified_no_fan_out",
    "narrative": "structured_only",
    "inference_mode": "fake",
    "checker": None,
    "inference_label": FAKE,
}

EV1 = "ev-5a1f2c3d-q1-2026"
EV2 = "ev-9b7e6d5c-q2-2026"
SHA1 = "4be1c2f0a9d84e7b6c5a3f2e1d0c9b8a7f6e5d4c3b2a19087f6e5d4c3b2a1908"
SHA2 = "0d9c8b7a6f5e4d3c2b1a09f8e7d6c5b4a39281706f5e4d3c2b1a0918273645ff"

SINGLE: dict[str, Any] = {
    "message_id": "00000000-0000-4000-8000-000000000001",
    "report_key": "sales_summary",
    "title": "Sales summary, Q1 2026",
    "period": {"kind": "quarter", "start": "2026-01-01", "end": "2026-03-31", "label": "Q1 2026"},
    "definition": DEFINITION,
    "table": {
        "columns": COLUMNS,
        "rows": [_row("USD", 41208, "80934385.00", "11330813.90", "92265198.90", EV1)],
    },
    "narrative": [],
    "citations": [],
    "verification": VERIFICATION,
    "evidence": _evidence(EV1, SHA1),
}

COMPARISON: dict[str, Any] = {
    **SINGLE,
    "title": "Sales summary, Q1 2026 compared with Q2 2026",
    "table": {
        "columns": COLUMNS,
        "rows": [
            _row("USD", 41208, "80934385.00", "11330813.90", "92265198.90", EV1),
            _row("USD", 43377, "84512940.50", "11831811.67", "96344752.17", EV2, "b"),
        ],
        "row_labels": ["Q1 2026", "Q2 2026"],
    },
    "narrative": [
        {
            "text": "Net sales rose from USD 80,934,385.00 in Q1 2026 to USD 84,512,940.50 in"
            " Q2 2026, an increase of USD 3,578,555.50 (4.42%).",
            "citations": ["c2", "c2b"],
        }
    ],
    "verification": {
        **VERIFICATION,
        "label": "figures_verified_sentences_calculated",
        "narrative": "calculated",
    },
    "evidence": _evidence(EV1, SHA1),
    "more_evidence": [_evidence(EV2, SHA2)],
}

ZERO: dict[str, Any] = {
    **SINGLE,
    "title": "Sales summary, January 2026",
    "period": {
        "kind": "month",
        "start": "2026-01-01",
        "end": "2026-01-31",
        "label": "January 2026",
    },
    "table": {"columns": COLUMNS, "rows": [_row("USD", 0, "0.00", "0.00", "0.00", EV1)]},
}

# Arabic in every text field the source can carry (labels, title, narrative), with
# Egyptian pound amounts: mixed right-to-left text, currency codes and numbers.
ARABIC: dict[str, Any] = {
    **COMPARISON,
    "title": "ملخص المبيعات، الربع الأول 2026 مقارنة بالربع الثاني 2026",
    "definition": {**DEFINITION, "currency": "EGP"},
    "table": {
        "columns": [
            {"key": "order_count", "label": "الطلبات المنفذة", "type": "integer"},
            {"key": "net_sales", "label": "صافي المبيعات (بدون ضريبة)", "type": "money"},
            {"key": "tax_amount", "label": "الضريبة", "type": "money"},
            {"key": "gross_sales", "label": "إجمالي المبيعات (شامل الضريبة)", "type": "money"},
        ],
        "rows": [
            _row("EGP", 1520, "2450000.75", "343000.11", "2793000.86", EV1),
            _row("EGP", 1688, "2711250.00", "379575.00", "3090825.00", EV2, "b"),
        ],
        "row_labels": ["الربع الأول 2026", "الربع الثاني 2026"],
    },
    "narrative": [
        {
            "text": "ارتفع صافي المبيعات من EGP 2,450,000.75 في الربع الأول 2026 إلى"
            " EGP 2,711,250.00 في الربع الثاني 2026.",
            "citations": ["c2", "c2b"],
        }
    ],
}


def sample(name: str) -> dict[str, Any]:
    return copy.deepcopy(
        {"single": SINGLE, "comparison": COMPARISON, "zero": ZERO, "arabic": ARABIC}[name]
    )
