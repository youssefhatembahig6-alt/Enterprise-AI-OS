"""Sales orders carried by an uploaded document.

Live 2026-12-06: uploaded order registers for Q3/Q4 2026 were searchable as documents,
but sales questions go to the sales database, which held only the reference pack (to
30 June 2026), so the assistant refused. An uploaded finance or sales file that holds
an order table is now also loaded into the sales data, the same tables the reference
pack fills, and removed from it again when the file is deleted.

An order table is a run of rows with the columns of the order register:
``Order  Order date  Status  Net  Tax  Gross`` (PDF/text layout, one order per line),
or a CSV with those headers. Every row must be consistent (net + tax = gross to the
cent); a file whose rows disagree, or where one order number has two different rows,
is not loaded. The period is the one the file states ("dated July 1 through
September 30") when present, else the whole months its orders fall in.

Coverage (2026-12-08 review): the first and last order dates cannot show that a month
is complete; a partial extract would otherwise be reported as the month's total. A
file's coverage is ``verified`` only when it states its period and its control totals
reconcile with the rows loaded: the register count ("list all 392 ... orders") equals
the orders read, and the fulfilled summary ("336 orders | USD 94,086,051.00 net")
equals the fulfilled orders' count and net. Anything else (a CSV, a register without
totals, totals that disagree) still loads its orders but never moves the coverage
cutoff (``covered_until`` only counts verified uploads).
"""

from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation

STATUSES = ("FULFILLED", "PENDING", "CANCELLED")
# Departments whose uploads may carry sales data. Other departments' files stay documents.
SALES_DEPARTMENTS = frozenset({"finance", "sales"})
MIN_ROWS = 3

_MONEY = r"-?[\d,]+\.\d{2}"
_ROW = re.compile(
    rf"^\s*(?P<order>[A-Z]{{2,6}}-\d{{3,10}})\s+(?P<date>\d{{4}}-\d{{2}}-\d{{2}})\s+"
    rf"(?P<status>{'|'.join(STATUSES)})\s+(?P<net>{_MONEY})\s+(?P<tax>{_MONEY})\s+"
    rf"(?P<gross>{_MONEY})\s*$"
)
_MONTHS = {
    m: i
    for i, m in enumerate(
        [
            "january",
            "february",
            "march",
            "april",
            "may",
            "june",
            "july",
            "august",
            "september",
            "october",
            "november",
            "december",
        ],
        start=1,
    )
}
_STATED = re.compile(
    r"dated\s+(?P<m1>[A-Za-z]+)\s+(?P<d1>\d{1,2})\s+(?:through|to|until|-)\s+"
    r"(?P<m2>[A-Za-z]+)\s+(?P<d2>\d{1,2})",
    re.IGNORECASE,
)
_CURRENCY = re.compile(r"\b(USD|EUR|GBP|EGP|AED|SAR)\b")
# Control totals the order register states (see the module docstring).
_REGISTER_COUNT = re.compile(r"\blist(?:s)?\s+all\s+([\d,]+)\b[^\n]*?\borders\b", re.I)
_FULFILLED_TOTAL = re.compile(
    rf"fulfilled sales\s*\n?\s*([\d,]+)\s+orders\s*\|\s*(?:[A-Z]{{3}}\s+)?({_MONEY})\s+net", re.I
)


@dataclass(frozen=True)
class OrderRow:
    order_number: str
    order_date: date
    status: str
    net: Decimal
    tax: Decimal
    gross: Decimal


@dataclass
class OrderTable:
    """What a file holds. ``problem`` set means it must not be loaded."""

    rows: list[OrderRow] = field(default_factory=list)
    period_start: date | None = None
    period_end: date | None = None
    currency: str = "USD"
    problem: str | None = None
    coverage: str = "unverified"  # "verified": stated period and reconciled control totals
    coverage_note: str = "no stated period and control totals"

    @property
    def loadable(self) -> bool:
        return self.problem is None and len(self.rows) >= MIN_ROWS


def _money(value: str) -> Decimal:
    return Decimal(value.replace(",", "").strip())


def _row(order: str, day: str, status: str, net: str, tax: str, gross: str) -> OrderRow:
    return OrderRow(
        order_number=order.strip().upper(),
        order_date=date.fromisoformat(day.strip()),
        status=status.strip().upper(),
        net=_money(net),
        tax=_money(tax),
        gross=_money(gross),
    )


def _finish(rows: list[OrderRow], text: str) -> OrderTable | None:
    if not rows:
        return None
    table = OrderTable()
    if m := _CURRENCY.search(text):
        table.currency = m.group(1)
    by_number: dict[str, OrderRow] = {}
    for row in rows:
        if row.net < 0 or row.tax < 0 or row.gross < 0:
            table.problem = f"{row.order_number} has a negative amount"
            break
        if row.net + row.tax != row.gross:
            table.problem = f"{row.order_number}: net + tax is not gross"
            break
        seen = by_number.get(row.order_number)
        if seen is not None and seen != row:
            table.problem = f"{row.order_number} appears twice with different values"
            break
        by_number[row.order_number] = row  # the same row twice (a worked example) is one order
    table.rows = sorted(by_number.values(), key=lambda r: (r.order_date, r.order_number))
    if table.rows:
        first, last = table.rows[0].order_date, table.rows[-1].order_date
        table.period_start, table.period_end = _whole_months(first, last)
        stated = _stated_period(text, first, last)
        if stated is not None:
            table.period_start, table.period_end = stated
        if not (table.period_start <= first and last <= table.period_end):
            table.problem = "orders fall outside the period the file states"
    if table.problem is None and len(table.rows) < MIN_ROWS:
        table.problem = f"fewer than {MIN_ROWS} orders"
    if table.problem is None:
        table.coverage, table.coverage_note = _coverage(table, text)
    return table


def _coverage(table: OrderTable, text: str) -> tuple[str, str]:
    """Whether the file shows it holds every order of its period (module docstring)."""

    first, last = table.rows[0].order_date, table.rows[-1].order_date
    if _stated_period(text, first, last) is None:
        return "unverified", "the file does not state the period it covers"
    count = _REGISTER_COUNT.search(text)
    total = _FULFILLED_TOTAL.search(text)
    if count is None or total is None:
        return "unverified", "the file states no control totals to reconcile"
    if int(count.group(1).replace(",", "")) != len(table.rows):
        return "unverified", (
            f"the file lists {count.group(1)} orders but {len(table.rows)} were read"
        )
    fulfilled = [r for r in table.rows if r.status == "FULFILLED"]
    net = sum((r.net for r in fulfilled), Decimal(0))
    if int(total.group(1).replace(",", "")) != len(fulfilled) or _money(total.group(2)) != net:
        return "unverified", "the fulfilled control total does not match the orders read"
    return "verified", "stated period; register count and fulfilled total reconcile"


def _whole_months(first: date, last: date) -> tuple[date, date]:
    """Without a stated period a file covers the whole months its orders fall in (a
    January file whose first order is on the 4th still covers January)."""

    following = date(last.year + last.month // 12, last.month % 12 + 1, 1)
    return first.replace(day=1), date.fromordinal(following.toordinal() - 1)


def _stated_period(text: str, first: date, last: date) -> tuple[date, date] | None:
    """The period a header states, in the year of the orders (one calendar year only)."""

    m = _STATED.search(text)
    if m is None or first.year != last.year:
        return None
    try:
        m1, m2 = _MONTHS[m["m1"].lower()], _MONTHS[m["m2"].lower()]
        start = date(first.year, m1, int(m["d1"]))
        end = date(first.year, m2, int(m["d2"]))
    except (KeyError, ValueError):
        return None
    return (start, end) if start <= end else None


def from_text(text: str) -> OrderTable | None:
    """Order rows in a text layer (PDF, TXT, Markdown). None when there are none."""

    rows = []
    for line in text.splitlines():
        if m := _ROW.match(line):
            try:
                rows.append(_row(*m.group("order", "date", "status", "net", "tax", "gross")))
            except (ValueError, InvalidOperation):
                continue
    return _finish(rows, text)


_HEADERS = {
    "order": ("order", "order number", "order_number", "order no", "order #"),
    "date": ("order date", "order_date", "date"),
    "status": ("status",),
    "net": ("net", "subtotal", "net amount"),
    "tax": ("tax", "vat"),
    "gross": ("gross", "total", "gross amount"),
}


def from_csv(data: bytes) -> OrderTable | None:
    """Order rows in a CSV whose header names the register columns. None otherwise."""

    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("cp1252", errors="replace")
    try:
        dialect: type[csv.Dialect] | csv.Dialect = csv.Sniffer().sniff(text[:4096], ",;\t|")
    except csv.Error:
        dialect = csv.excel
    reader = csv.reader(io.StringIO(text, newline=""), dialect)
    header = next(reader, None)
    if header is None:
        return None
    names = [h.strip().lower() for h in header]
    index: dict[str, int] = {}
    for key, options in _HEADERS.items():
        found = next((i for i, n in enumerate(names) if n in options), None)
        if found is None:
            return None
        index[key] = found
    rows = []
    for record in reader:
        if not any(cell.strip() for cell in record):
            continue
        try:
            cells = {k: record[i] for k, i in index.items()}
            if cells["status"].strip().upper() not in STATUSES:
                raise ValueError(cells["status"])
            columns = ("order", "date", "status", "net", "tax", "gross")
            rows.append(_row(*(cells[k] for k in columns)))
        except (IndexError, ValueError, InvalidOperation):
            table = _finish(rows, text) or OrderTable()
            table.problem = f"row {reader.line_num} is not a valid order"
            return table
    return _finish(rows, text)


def extract(filename: str, data: bytes, text: str) -> OrderTable | None:
    """The order table of an uploaded file, from CSV cells or its text layer."""

    if filename.lower().endswith(".csv"):
        return from_csv(data)
    return from_text(text)


def covered_until(reference: date, periods: list[tuple[date, date]]) -> date:
    """The last day the sales data holds in full: the dataset's reference date, moved
    on through uploaded periods that continue it without a gap (a Q4 file does not
    extend data that stops at Q2 until a Q3 file fills the gap)."""

    end = reference
    for start, stop in sorted(periods):
        if start.toordinal() <= end.toordinal() + 1 and stop > end:
            end = stop
    return end
