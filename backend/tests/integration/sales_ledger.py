"""A small set of sales records with known amounts, in place of the imported ones: ties, equal
and empty quarters, orders without a customer, a region or product lines, a second currency, a
last month covered in part, and invoices that are open, overdue and paid. Amounts, names and
dates belong to these tests only."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date
from decimal import Decimal
from typing import Any
from uuid import NAMESPACE_URL, UUID, uuid5

from sqlalchemy import text

from tests.integration.conftest import DbHarness

LAST_DAY = date(2026, 7, 20)
PALM, DELTA, ORCHID, SPHINX = "Palm Trading", "Delta Foods", "Orchid Labs", "Sphinx Motors"
UNNAMED = "Uploaded file"  # orders loaded from a register that gives no customer
CUSTOMERS = {
    PALM: ("GULF", "AE"),
    DELTA: ("EUROPE", "EG"),
    ORCHID: ("EUROPE", "EG"),
    SPHINX: ("NORTH_AFRICA", "EG"),
    UNNAMED: ("UNSPECIFIED", "ZZ"),
}
ROUTER, SWITCH, CAMERA = "Tern Router", "Heron Switch", "Ibis Camera"

# (number, day, customer, status, currency, {product: amount}); a bare amount has no lines.
ORDERS: list[tuple[str, str, str, str, str, dict[str, int] | int]] = [
    ("L-01", "2025-01-05", PALM, "FULFILLED", "USD", {ROUTER: 1000}),
    ("L-02", "2025-03-09", DELTA, "FULFILLED", "EUR", {SWITCH: 700}),
    # The second quarter of 2025 has no order at all; the third and fourth are equal.
    ("L-03", "2025-07-01", DELTA, "FULFILLED", "USD", {ROUTER: 3000, CAMERA: 2000}),
    ("L-04", "2025-12-31", ORCHID, "FULFILLED", "USD", {ROUTER: 5000}),
    ("L-05", "2026-01-01", PALM, "FULFILLED", "USD", {ROUTER: 40000}),
    ("L-06", "2026-02-14", DELTA, "FULFILLED", "USD", {SWITCH: 25000, CAMERA: 15000}),
    ("L-07", "2026-03-31", ORCHID, "FULFILLED", "USD", {CAMERA: 25000}),
    ("L-08", "2026-03-15", UNNAMED, "FULFILLED", "USD", 90000),
    ("L-09", "2026-03-16", SPHINX, "CANCELLED", "USD", {ROUTER: 999000}),
    ("L-10", "2026-04-01", PALM, "FULFILLED", "USD", {ROUTER: 30000}),
    ("L-11", "2026-05-20", DELTA, "FULFILLED", "USD", {SWITCH: 55000}),
    ("L-12", "2026-06-30", ORCHID, "FULFILLED", "USD", {CAMERA: 45000}),
    ("L-13", "2026-06-02", SPHINX, "FULFILLED", "USD", {CAMERA: 5000}),
    ("L-14", "2026-07-20", PALM, "FULFILLED", "USD", {ROUTER: 12000}),
]
# (order, due, amount, status)
INVOICES = [
    ("L-05", "2026-01-31", 40000, "PAID"),
    ("L-06", "2026-03-16", 9000, "OVERDUE"),
    ("L-11", "2026-08-20", 21000, "OPEN"),
    ("L-13", "2026-07-02", 5700, "OVERDUE"),
    ("L-14", "2026-08-31", 5700, "OPEN"),
]


def _id(*parts: object) -> UUID:
    return uuid5(NAMESPACE_URL, "/".join(map(str, ("ledger", *parts))))


def _amount(held: dict[str, int] | int) -> int:
    return held if isinstance(held, int) else sum(held.values())


def fill(db: DbHarness) -> None:
    """Replace the imported sales records of the disposable database with the ones above."""

    tenant = db.foundation.tenants["niletech"].id
    with db.owner_engine.begin() as conn:

        def run(sql: str, **values: Any) -> None:
            conn.execute(text(sql), {"t": tenant, **values})

        for table in ("invoices", "order_lines", "orders", "products", "customers"):
            run(f"DELETE FROM sales_{table} WHERE tenant_id = :t")  # noqa: S608 - fixed names
        run("UPDATE business_dataset_imports SET reference_date = :d WHERE tenant_id = :t",
            d=LAST_DAY)  # fmt: skip
        for name, (region, country) in CUSTOMERS.items():
            run(
                "INSERT INTO sales_customers (tenant_id, id, name, region, country, since_date)"
                " VALUES (:t, :i, :n, :r, :c, DATE '2024-01-01')",
                i=_id("customer", name), n=name, r=region, c=country,
            )  # fmt: skip
        for sku, name in (("T-1", ROUTER), ("H-1", SWITCH), ("I-1", CAMERA)):
            run(
                "INSERT INTO sales_products (tenant_id, id, sku, name, tier, unit_price, currency,"
                " is_active) VALUES (:t, :i, :s, :n, 'Hardware', 100, 'USD', true)",
                i=_id("product", name), s=sku, n=name,
            )  # fmt: skip
        for number, day, customer, status, currency, held in ORDERS:
            run(
                "INSERT INTO sales_orders (tenant_id, id, order_number, customer_id, order_date,"
                " region, status, subtotal, tax, total, currency) VALUES (:t, :i, :n, :c, :d, :r,"
                " :s, :a, 0, :a, :cur)",
                i=_id("order", number), n=number, c=_id("customer", customer), d=day,
                r=CUSTOMERS[customer][0], s=status, a=_amount(held), cur=currency,
            )  # fmt: skip
            for product, amount in held.items() if isinstance(held, dict) else ():
                run(
                    "INSERT INTO sales_order_lines (tenant_id, id, order_id, product_id, quantity,"
                    " unit_price, line_total) VALUES (:t, :i, :o, :p, 1, :a, :a)",
                    i=_id("line", number, product), o=_id("order", number),
                    p=_id("product", product), a=amount,
                )  # fmt: skip
        for number, due, amount, status in INVOICES:
            run(
                "INSERT INTO sales_invoices (tenant_id, id, order_id, invoice_number, issue_date,"
                " due_date, amount, currency, status) SELECT tenant_id, :i, id, :n, order_date,"
                " :due, :a, 'USD', :s FROM sales_orders WHERE tenant_id = :t AND id = :o",
                i=_id("invoice", number), n=f"INV-{number}", o=_id("order", number), due=due,
                a=amount, s=status,
            )  # fmt: skip
        run("ANALYZE")


@contextmanager
def changed(db: DbHarness, number: str, amount: int) -> Iterator[None]:
    """One order with another amount, on it and on its only product line."""

    def put(value: Decimal | int) -> Decimal:
        with db.owner_engine.begin() as conn:
            before = conn.execute(
                text("SELECT subtotal FROM sales_orders WHERE id = :o"), {"o": _id("order", number)}
            ).scalar_one()
            for sql in (
                "UPDATE sales_orders SET subtotal = :a, total = :a WHERE id = :o",
                "UPDATE sales_order_lines SET line_total = :a WHERE order_id = :o",
            ):
                conn.execute(text(sql), {"a": value, "o": _id("order", number)})
        return Decimal(before)

    old = put(amount)
    try:
        yield
    finally:
        put(old)


__all__ = [
    "CAMERA",
    "DELTA",
    "LAST_DAY",
    "ORCHID",
    "PALM",
    "ROUTER",
    "SPHINX",
    "SWITCH",
    "UNNAMED",
    "changed",
    "fill",
]
