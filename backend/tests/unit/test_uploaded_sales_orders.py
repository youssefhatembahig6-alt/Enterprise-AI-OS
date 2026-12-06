"""Order tables in uploaded files (live 2026-12-06: uploaded Q3/Q4 2026 registers were
documents only, so sales reports refused periods after the reference pack)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from app.documents.sales_orders import covered_until, extract, from_csv, from_text

REGISTER = """NileTech sales orders
Q3 2026 fulfilled sales
3 orders | USD 1,000.00 net
Includes fulfilled orders dated July 1 through September 30, regardless of invoice status.
Worked example
SO-002421 2026-07-01 FULFILLED 500.00 70.00 570.00
Sales order register
Order Order date Status Net Tax Gross
SO-002421 2026-07-01 FULFILLED 500.00 70.00 570.00
SO-002422 2026-08-13 FULFILLED 1,168,067.00 163,529.38 1,331,596.38
SO-002423 2026-09-02 PENDING 300.00 42.00 342.00
SO-002424 2026-09-29 CANCELLED 200.00 28.00 228.00
NileTech 0.1.6 / USD 2
"""


def test_register_rows_are_read_once_each_with_the_stated_period() -> None:
    table = from_text(REGISTER)
    assert table is not None and table.loadable
    assert [r.order_number for r in table.rows] == [
        "SO-002421",
        "SO-002422",
        "SO-002423",
        "SO-002424",
    ]
    assert table.rows[1].net == Decimal("1168067.00")
    assert (table.period_start, table.period_end) == (date(2026, 7, 1), date(2026, 9, 30))
    assert table.currency == "USD"


def test_without_a_stated_period_it_covers_the_whole_months_of_its_orders() -> None:
    table = from_text(REGISTER.replace("dated July 1 through September 30", ""))
    assert table is not None
    assert (table.period_start, table.period_end) == (date(2026, 7, 1), date(2026, 9, 30))
    december = from_text(
        "SO-1001 2026-12-04 FULFILLED 1.00 0.14 1.14\n"
        "SO-1002 2026-12-10 FULFILLED 1.00 0.14 1.14\n"
        "SO-1003 2026-12-20 FULFILLED 1.00 0.14 1.14\n"
    )
    assert december is not None
    assert (december.period_start, december.period_end) == (date(2026, 12, 1), date(2026, 12, 31))


def test_text_without_order_rows_is_not_an_order_table() -> None:
    assert from_text("Travel policy\nEmployees may book economy class.") is None


def test_inconsistent_rows_are_not_loaded() -> None:
    bad = REGISTER.replace("300.00 42.00 342.00", "300.00 42.00 343.00")
    table = from_text(bad)
    assert table is not None and not table.loadable
    assert table.problem == "SO-002423: net + tax is not gross"


def test_one_order_with_two_different_rows_is_not_loaded() -> None:
    bad = REGISTER.replace(
        "Worked example\nSO-002421 2026-07-01 FULFILLED 500.00 70.00 570.00",
        "Worked example\nSO-002421 2026-07-02 FULFILLED 500.00 70.00 570.00",
    )
    table = from_text(bad)
    assert table is not None and table.problem == "SO-002421 appears twice with different values"


def test_orders_outside_the_stated_period_are_not_loaded() -> None:
    table = from_text(REGISTER.replace("SO-002424 2026-09-29", "SO-002424 2026-10-02"))
    assert table is not None and table.problem == "orders fall outside the period the file states"


def test_too_few_rows_are_not_loaded() -> None:
    table = from_text(
        "SO-1001 2026-07-01 FULFILLED 1.00 0.14 1.14\nSO-1002 2026-07-02 FULFILLED 1.00 0.14 1.14"
    )
    assert table is not None and not table.loadable


def test_csv_with_register_headers() -> None:
    data = (
        b"Order,Order date,Status,Net,Tax,Gross\n"
        b'SO-1,2026-07-01,FULFILLED,"1,000.00",140.00,"1,140.00"\n'
        b"SO-2,2026-07-15,PENDING,10.00,1.40,11.40\n"
        b"SO-3,2026-07-31,fulfilled,20.00,2.80,22.80\n"
    )
    table = extract("q3.csv", data, "")
    assert table is not None and table.loadable
    assert (table.period_start, table.period_end) == (date(2026, 7, 1), date(2026, 7, 31))
    assert [r.status for r in table.rows] == ["FULFILLED", "PENDING", "FULFILLED"]
    assert table.rows[0].gross == Decimal("1140.00")


def test_csv_without_register_headers_is_not_an_order_table() -> None:
    assert from_csv(b"name,amount\nA,1\n") is None


def test_csv_with_a_bad_status_is_not_loaded() -> None:
    data = b"Order,Order date,Status,Net,Tax,Gross\nSO-1,2026-07-01,SHIPPED,1.00,0.14,1.14\n"
    table = from_csv(data)
    assert table is not None and not table.loadable


def test_coverage_extends_only_without_gaps() -> None:
    june = date(2026, 6, 30)
    q3 = (date(2026, 7, 1), date(2026, 9, 30))
    q4 = (date(2026, 10, 1), date(2026, 12, 31))
    assert covered_until(june, []) == june
    assert covered_until(june, [q4]) == june  # Q3 missing: Q4 does not count yet
    assert covered_until(june, [q4, q3]) == date(2026, 12, 31)
    assert covered_until(june, [(date(2026, 3, 1), date(2026, 5, 31))]) == june  # inside the pack
