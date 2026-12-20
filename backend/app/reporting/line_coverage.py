"""Shared order-line completeness query for the dashboard and its investigations."""


def lines_sql(where: str) -> str:
    """One row per order first, so an order's amount is never counted once per line."""

    return (
        "SELECT count(*) AS orders, count(*) FILTER (WHERE x.net IS NULL) AS missing,"  # noqa: S608
        " count(*) FILTER (WHERE x.net IS NOT NULL AND (x.net <> o.subtotal OR x.unknown > 0))"
        " AS mismatched, coalesce(sum(x.net), 0) AS net"
        " FROM reporting.sales_orders o LEFT JOIN ("
        "SELECT l.order_id, sum(l.line_total) AS net,"
        " count(*) FILTER (WHERE p.id IS NULL OR l.line_total IS NULL OR l.quantity IS NULL)"
        " AS unknown"
        " FROM reporting.sales_order_lines l LEFT JOIN reporting.sales_products p"
        f" ON p.id = l.product_id GROUP BY l.order_id) x ON x.order_id = o.id WHERE {where}"
    )
