"""Invoice population shared by the board and the checked analysis compiler."""

INVOICE_JOIN = "reporting.sales_invoices i JOIN reporting.sales_orders o ON o.id = i.order_id"
FULFILLED = ("FULFILLED",)


def invoice_population(as_of_sql: str) -> str:
    # Caller supplies a bind marker or an ISO date literal produced from a date.
    return f"i.issue_date <= {as_of_sql} AND o.status='{FULFILLED[0]}'"
