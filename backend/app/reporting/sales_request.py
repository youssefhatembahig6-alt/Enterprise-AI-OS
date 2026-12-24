"""One typed request for verified sales figures, and the plan that answers it.

The Consultant states what a question asks of the sales records as a ``SalesRequest``: the
measure, the periods, one dimension, filters, an order and a limit, and whether periods are
set side by side. ``build`` turns it into the same checked ``analysis.Plan`` that a Chat report
uses (``analysis.read_plan``), so the SQL, the coverage rules, the access checks, the currency
split and every calculation are the report workflow's own (``ReportWorkflow.run_plan``).
Nothing here writes SQL, adds anything up or asks a model.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from typing import Literal

from app.reporting import analysis as an
from app.reporting.contracts import Period
from app.reporting.router import day_period

MEASURES = ("net_sales", "orders", "units")
DIMENSIONS = ("customer", "product", "region", "country", "tier", "month", "quarter", "year")
MAX_COMPARED = 8


@dataclass(frozen=True, slots=True)
class SalesRequest:
    """What is asked of the sales records. No period means every day they cover."""

    measures: tuple[str, ...] = ("net_sales", "orders")
    periods: tuple[Period, ...] = ()
    dimension: str | None = None
    filters: tuple[tuple[str, str], ...] = ()  # (dimension, stored value)
    order: Literal["desc", "asc"] | None = None
    limit: int | None = None
    comparison: bool = False  # the periods side by side; without any, quarter by quarter
    share: bool = False  # each one's part of the whole
    single: bool = False  # "which customer": the first of the order is the answer

    @property
    def ranked(self) -> bool:
        return self.order is not None


def whole_data(first: date, last: date) -> Period:
    return day_period(first, last)


def build(
    request: SalesRequest, vocab: an.Vocab, first: date, last: date, statuses: Sequence[str]
) -> an.Plan:
    """The checked plan of ``request``; ``PlanRejected`` when no rule of the reports allows it."""

    periods = request.periods or (whole_data(first, last),)
    group_by = [request.dimension] if request.dimension else []
    if request.comparison and not request.periods and not group_by:
        group_by = ["quarter"]
    if len(periods) > MAX_COMPARED:
        raise an.PlanRejected([f"at most {MAX_COMPARED} periods can be set side by side"])
    filters: dict[str, list[str]] = {}
    for dimension, value in request.filters:
        filters.setdefault(dimension, []).append(an.show_value(dimension, value))
    raw: dict[str, object] = {
        "measures": list(request.measures),
        "group_by": group_by,
        "periods": {"each": [_exact(p) for p in periods]},
        "filters": filters,
        "sort": request.order,
        "top": request.limit,
        "chart": None,
    }
    # The words of the question decide nothing more: only a share needs every group.
    return an.read_plan(json.dumps(raw), "share" if request.share else "", vocab, statuses)


def _exact(period: Period) -> str:
    """A period by its own dates when its name alone would not give them back."""

    read = an.read_period(period.label)
    if read is not None and (read.start, read.end) == (period.start, period.end):
        return period.label
    return f"{period.start.isoformat()} to {period.end.isoformat()}"


__all__ = ["DIMENSIONS", "MAX_COMPARED", "MEASURES", "SalesRequest", "build", "whole_data"]
