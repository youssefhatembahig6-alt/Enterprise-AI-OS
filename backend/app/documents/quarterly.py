"""Evidence selection for company-wide fulfilled order totals.

The invoice snapshot is the historical export cutoff. Later complete quarters
can have verified order registers with no corresponding invoice snapshot.
"""

import re
from typing import Any
from uuid import UUID

from sqlalchemy import Connection, text

from app.documents import reconciliations
from app.reporting.contracts import Period
from app.reporting.router import extract_periods


def total_period(question: str) -> Period | None:
    """Only handle aggregate requests. Other documents remain searchable by topic."""
    periods = extract_periods(question)
    if len(periods) != 1 or periods[0].kind != "quarter":
        return None
    if not re.search(r"\bfulfilled\b", question, re.I):
        return None
    if not re.search(r"\b(?:orders|sales)\b", question, re.I):
        return None
    rest = re.sub(
        r"\b(?:how|many|much|what|were|was|is|are|our|the|number|count|of|value|"
        r"total|company|overall|all|net|before|tax|sales|fulfilled|orders|order|"
        r"please|show|give|me|find|for|in|during|from|usd|first|second|third|fourth|"
        r"quarter|q[1-4]|20\d{2})\b",
        "",
        question,
        flags=re.I,
    )
    return None if rest.strip(" ?.\t") else periods[0]


def register_headers(conn: Connection, period: Period, allowed: tuple[UUID, ...]) -> set[UUID]:
    """Use the current generation of the exact import version, never a similar title."""
    if not allowed:
        return set()
    return set(
        conn.execute(
            text("""
        SELECT c.point_id FROM sales_upload_imports i
        JOIN documents d ON d.tenant_id=i.tenant_id AND d.id=i.document_id
                         AND d.current_version=i.version
        JOIN document_chunks c ON c.tenant_id=d.tenant_id AND c.document_id=d.id
                              AND c.version=i.version AND c.generation=d.active_generation
        WHERE i.status='imported' AND i.coverage='verified'
          AND i.period_start=:start AND i.period_end=:end
          AND c.ordinal=0 AND c.point_id=ANY(:allowed) AND d.deleted_at IS NULL
    """),
            {"start": period.start, "end": period.end, "allowed": list(allowed)},
        ).scalars()
    )


def summaries(
    period: Period, headers: set[UUID], passages: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Prefer complete period statements, never a regional subset or an example row."""
    if headers:
        return (
            [
                p
                for p in passages
                if UUID(p["point_id"]) in headers
                and re.search(r"\bfulfilled sales\b", p["span_text"], re.I)
                and re.search(r"\b[\d,]+ orders\b", p["span_text"], re.I)
            ]
            if len(headers) == 1
            else []
        )
    return [
        p
        for p in passages
        if p.get("dataset_bound")
        and reconciliations.quarter(period.start) in p["title"]
        and reconciliations.aggregate(p["title"], p["span_text"])
    ]
