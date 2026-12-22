import sqlite3
from contextlib import closing
from datetime import date
from decimal import Decimal

import pytest

from app.business_data.source import verify_vendored
from app.reporting import analysis as an
from app.reporting.snapshot import invoice_plan, limitation, month_extreme, receivables
from app.reporting.sql_guard import validate_sql

START = date(2024, 7, 1)
END = date(2026, 6, 30)


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        ("How many invoices were overdue on 30 June 2026?", 151),
        ("How many were marked OVERDUE?", 151),
        ("How many overdue invoices were issued in Q1 2025?", 12),
        ("كم عدد الفواتير المتأخرة في 30 يونيو 2026؟", 151),
    ],
)
def test_snapshot_query(question: str, expected: int) -> None:
    plan = invoice_plan(question, START, END)
    assert plan and "2026-06-30" in plan.title()
    check_portfolio(plan, expected, "50019564.54" if expected == 151 else None)


def check_portfolio(plan: an.Plan, expected: int, value: str | None) -> None:
    sql, total = an.compile_sql(plan)
    validate_sql(sql)
    assert sql == total
    rows = verify_vendored().records("invoices")
    with closing(sqlite3.connect(":memory:")) as db:
        db.executescript("""
        ATTACH ':memory:' AS reporting;
        CREATE TABLE reporting.sales_invoices(order_id,issue_date,due_date,status,amount);
        CREATE TABLE reporting.sales_orders(id,status);
        """)
        db.executemany(
            "INSERT INTO reporting.sales_invoices VALUES (:order_id,:issue_date,:due_date,:status,:amount)",
            rows,
        )
        db.executemany(
            "INSERT INTO reporting.sales_orders VALUES (:id,:status)",
            verify_vendored().records("orders"),
        )
        count, amount = db.execute(sql.replace("DATE '", "'")).fetchone()
        assert count == expected
        if value:
            assert round(Decimal(str(amount)), 2) == Decimal(value)


def test_unsupported_scope() -> None:
    for question in (
        "How many OPEN invoices were past due?",
        "overdue on 2024-01-01",
        "How many overdue invoices were there on June 29 2026?",
        "How many overdue invoices were there in Egypt on June 30, 2026?",
        "overdue by customer",
        "overdue in Europe",
        "past due last year",
    ):
        assert invoice_plan(question, START, END) is None
    assert limitation("How much cash arrived in Q1?")
    assert limitation("Find Integration Hub sales")


def test_catalogue_grain() -> None:
    from app.reporting.snapshot import catalogue_plan

    source = verify_vendored()
    products = source.records("products")
    vocab = an.vocab_from(
        [(k, p[col]) for k, col in (("sku", "sku"), ("product", "name")) for p in products]
    )
    family = catalogue_plan("Sales for Workflow Automation Platform family", START, END, vocab)
    single = catalogue_plan("Sales for SKU NIL-0001", START, END, vocab)
    assert family and single
    assert len(dict(family.filters)["product"]) == 4
    assert dict(single.filters)["sku"] == ("NIL-0001",)
    assert catalogue_plan("Sales for SKU NIL-9999", START, END, vocab) is None
    for plan in (family, single):
        sql = an.compile_sql(plan)[0]
        validate_sql(sql)
        assert "sum(l.line_total)" in sql and "o.status IN ('FULFILLED')" in sql


def test_customer_country_is_not_region_and_product_lines_count_once() -> None:
    from app.chat.routing import route_chat
    from app.reporting.snapshot import catalogue_plan, territory_plan

    src = verify_vendored()
    products = src.records("products")
    vocab = an.vocab_from(
        [
            ("country", "EG"),
            ("region", "EUROPE"),
            *(("sku", p["sku"]) for p in products),
            *(("product", p["name"]) for p in products),
        ]
    )
    q = "Which customers are in Egypt but assigned to Europe?"
    assert route_chat(q, None).route == "report"
    territory = territory_plan(q, START, END, vocab)
    assert territory
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute("ATTACH ':memory:' AS reporting")
        for table, cols in (
            ("orders", "id customer_id order_date status"),
            ("customers", "id name country region"),
            ("products", "id name sku"),
            ("order_lines", "product_id order_id line_total"),
        ):
            names = cols.split()
            db.execute(f"CREATE TABLE reporting.sales_{table} ({','.join(names)})")
            db.executemany(
                f"INSERT INTO reporting.sales_{table} VALUES ({','.join(':' + k for k in names)})",  # noqa: S608 - fixed fixture schema
                src.records(table),
            )

        def query(plan: an.Plan) -> list[tuple[object, ...]]:
            sql = an.compile_sql(plan)[0]
            validate_sql(sql)
            return db.execute(sql.replace("DATE '", "'")).fetchall()

        expected = {
            c["name"]
            for c in src.records("customers")
            if c["country"] == "EG" and c["region"] == "EUROPE"
        }
        assert {r[0] for r in query(territory)} == expected
        assert len(expected) == 23
        fulfilled = {o["id"] for o in src.records("orders") if o["status"] == "FULFILLED"}
        for phrase, ids in (
            ("SKU NIL-0001", {p["id"] for p in products if p["sku"] == "NIL-0001"}),
            (
                "Integration Gateway family",
                {p["id"] for p in products if p["name"].startswith("Integration Gateway")},
            ),
        ):
            plan = catalogue_plan("Sales for " + phrase, START, END, vocab)
            assert plan
            actual = Decimal(str(query(plan)[0][0]))
            assert actual == sum(
                Decimal(line["unit_price"]) * line["quantity"]
                for line in src.records("order_lines")
                if line["product_id"] in ids and line["order_id"] in fulfilled
            )


@pytest.mark.parametrize(
    "question",
    [
        "How many invoices are overdue and what is their total value?",
        "total of late invoices",
        "Customers who haven't paid us past the due date: how much is that in total?",
        "ما إجمالي الفواتير المتأخرة؟",
        "overdue invocies count and sum",
    ],
)
def test_overdue_wordings(question: str) -> None:
    from app.chat.routing import route_chat

    assert route_chat(question, None).route == "report"
    p = invoice_plan(question, START, END)
    assert p and p.statuses == ("FULFILLED",)
    assert "all data" in p.title() and "30 June 2026" in p.title()
    check_portfolio(p, 151, "50019564.54")


@pytest.mark.parametrize(
    "question",
    [
        "How much money are customers currently owing us?",
        "What do they still owe us?",
        "What is the outstanding balance?",
        "Total unpaid invoices",
        "How much is owed to us?",
    ],
)
def test_outstanding(question: str) -> None:
    from app.chat.routing import route_chat

    assert route_chat(question, None).route == "report"
    p = invoice_plan(question, START, END)
    assert p and p.all_invoices and "Outstanding" in p.title()
    check_portfolio(p, 464, "153074780.22")


def test_invoice_queries_keep_the_requested_grain() -> None:
    highest = invoice_plan("Which client has the highest outstanding balance?", START, END)
    assert highest and highest.dims == ("customer",) and highest.top == 1
    percent = invoice_plan("What percentage of invoices are overdue?", START, END)
    assert percent and percent.dims == ("invoice_status",) and not percent.filters
    for p in (highest, percent):
        for sql in an.compile_sql(p):
            validate_sql(sql)
    assert not invoice_plan("How much do we owe?", START, END)


def test_unscoped_balance_reads_the_board_population() -> None:
    from app.reporting.board_ledger import _INVOICES

    p = invoice_plan("Total outstanding?", START, END)
    assert p
    board = _INVOICES.replace("%(as_of)s", f"DATE '{END}'")
    population = board[board.index("FROM ") : board.index("GROUP BY")].split()
    sql = an.compile_sql(p)[0].split("FROM ", 1)[1].split()
    assert sql[: len(population) - 1] == population[1:]
    assert sql[len(population) - 1 :] == ["AND", "i.status", "IN", "('OPEN',", "'OVERDUE')"]


@pytest.mark.parametrize(
    ("question", "dims", "top"),
    [
        ("Which customers owe us the most?", ("customer",), 5),
        ("Top 3 customers by overdue amount", ("customer",), 3),
        ("Overdue invoices by region", ("region",), None),
        ("Total overdue in USD", (), None),
    ],
)
def test_balances_ranked_and_split(question: str, dims: tuple[str, ...], top: int | None) -> None:
    p = invoice_plan(question, START, END)
    assert p and (p.dims, p.top) == (dims, top) and p.all_invoices
    for sql in an.compile_sql(p):
        validate_sql(sql)


@pytest.mark.parametrize(
    "question", ["outstanding orders", "outstanding achievements", "overdue tasks"]
)
def test_other_outstanding_things_are_not_invoices(question: str) -> None:
    assert not receivables(question)


def test_best_month_keeps_the_year_asked() -> None:
    assert month_extreme("What was our best month?") == ("desc", None)
    assert month_extreme("Weakest month in 2025?") == ("asc", 2025)
    assert month_extreme("Which was the best month to take leave?") is None
