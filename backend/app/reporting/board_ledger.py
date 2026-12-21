"""Snapshot series from the existing restricted order and invoice views."""

from __future__ import annotations

from collections import defaultdict
from datetime import date
from decimal import Decimal

from app.reporting.dashboard_scope import covered_months, percent
from app.reporting.executor import FixedQuery, Select
from app.reporting.ledger_scope import INVOICE_JOIN, invoice_population
from app.schemas.boards import BoardSection

_ORDERS = """
 SELECT currency, date_trunc('month', order_date)::date AS month,
        count(*) AS orders, count(*) FILTER (WHERE status='FULFILLED') AS fulfilled,
        count(*) FILTER (WHERE status='PENDING') AS pending,
        count(*) FILTER (WHERE status='CANCELLED') AS cancelled,
        coalesce(sum(subtotal) FILTER (WHERE status='FULFILLED'),0) AS net
 FROM reporting.sales_orders
 WHERE order_date BETWEEN %(first)s AND %(last)s
 GROUP BY currency, month ORDER BY currency, month
"""
_INVOICES = f"""
 SELECT i.currency, i.status, count(*) AS invoices, sum(i.amount) AS amount
 FROM {INVOICE_JOIN}
 WHERE {invoice_population("%(as_of)s")}
 GROUP BY i.currency, i.status ORDER BY i.currency, i.status
"""  # noqa: S608 - fixed ledger scope


def _pct(a: Decimal, b: Decimal) -> str:
    value = percent(a, b)
    return "—" if value is None else f"{value}%"


def ledger_sections(
    select: Select, first: date | None, last: date, snapshot: date, dataset: str
) -> list[BoardSection]:
    sections: list[BoardSection] = []
    if snapshot <= last:
        ledger: dict[str, dict[str, tuple[int, Decimal]]] = defaultdict(dict)
        for currency, status, count, amount in select(
            FixedQuery(_INVOICES, {"as_of": snapshot}, 150)
        ).rows:
            ledger[currency][status] = (count, Decimal(amount))
        for currency, by_state in ledger.items():
            if set(by_state) - {"PAID", "OPEN", "OVERDUE"}:
                continue
            rows = []
            for status in ("PAID", "OPEN", "OVERDUE"):
                invoice_count, value = by_state.get(status, (0, Decimal(0)))
                rows.append([status.title(), str(invoice_count), f"{value:.2f}"])
            paid, opened, late = (Decimal(row[2]) for row in rows)
            sections.append(
                BoardSection(
                    board="finance",
                    title="Invoice status",
                    period=snapshot.isoformat(),
                    currency=currency,
                    note="Fulfilled orders only. Outstanding includes open and overdue "
                    "invoices at face value. Paid status does not establish a receipt date.",
                    metrics={
                        "Invoiced": f"{paid + opened + late:.2f}",
                        "Marked paid": f"{paid:.2f}",
                        "Outstanding": f"{opened + late:.2f}",
                        "Overdue": f"{late:.2f}",
                    },
                    columns=["Status", "Invoices", "Amount"],
                    rows=rows,
                    chart=[2, 1],
                    sources=[dataset + " · sales_invoices + sales_orders"],
                )
            )
    if not first or first > last:
        return sections
    months = list(reversed(covered_months(first, last)[:12]))
    if not months:
        return sections
    values = {"first": months[0].start, "last": months[-1].end}
    orders: dict[str, dict[str, list[object]]] = defaultdict(dict)
    for currency, month, *counts in select(FixedQuery(_ORDERS, values, 600)).rows:
        orders[currency][month] = counts
    for currency, series in orders.items():
        performance: list[list[str]] = []
        fulfillment: list[list[str]] = []
        for m in months:
            key = m.start.isoformat()
            n, filled, pending, cancelled, net = map(str, series.get(key, [0, 0, 0, 0, "0.00"]))
            performance.append([key[:7], f"{Decimal(net):.2f}", filled])
            fulfillment.append([key[:7], n, filled, pending, cancelled])
        current = Decimal(performance[-1][1])
        growth = "—"
        if len(performance) > 1:
            prev = Decimal(performance[-2][1])
            growth = _pct(current - prev, prev)
        period = months[-1].label
        source = [dataset + " · sales_orders"]
        sections.append(
            BoardSection(
                board="executive",
                title="Business performance",
                period=period,
                currency=currency,
                note="Latest complete month and monthly history. Net sales exclude tax "
                "and include fulfilled orders only.",
                metrics={
                    "Net sales": performance[-1][1],
                    "Monthly change": growth,
                    "Fulfilled orders": performance[-1][2],
                    "Pending orders": fulfillment[-1][3],
                },
                columns=["Month", "Net sales", "Fulfilled orders"],
                rows=performance,
                chart=[1, 2],
                sources=source,
            )
        )
        _, total, done, waiting, dropped = fulfillment[-1]
        sections.append(
            BoardSection(
                board="operations",
                title="Order fulfillment",
                period=period,
                currency=currency,
                note="Latest complete month. Fulfillment is the share of all orders "
                "marked fulfilled, grouped by order date.",
                metrics={
                    "Orders": total,
                    "Fulfillment rate": _pct(Decimal(done), Decimal(total)),
                    "Pending": waiting,
                    "Cancelled": dropped,
                },
                columns=["Month", "Orders", "Fulfilled", "Pending", "Cancelled"],
                rows=fulfillment,
                chart=[2, 3, 4, 1],
                sources=source,
            )
        )
    return sections
