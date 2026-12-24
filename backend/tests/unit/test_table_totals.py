# ruff: noqa: RUF001, RUF005
"""Plan PR 8, review of de29c3d: amounts keep their sign, digits and currency, and a row that
adds up others is never added again. Files are made up; nothing calls a model."""

from __future__ import annotations

import random
from collections.abc import Sequence
from decimal import Decimal

import pytest

from app.documents import checked, financial_math
from tests.unit.table_support import csv_file, excel, planned

Patch = pytest.MonkeyPatch
Rows = Sequence[Sequence[str]]
QUESTION = "What is the total cost in the file?"


def total(monkeypatch: Patch, rows: Rows, question: str = QUESTION) -> checked.Plan:
    """The same answer from the rows as a CSV file and as an Excel sheet."""

    plans = [
        planned(monkeypatch, question, csv_file("Spend", rows)),
        planned(monkeypatch, question, excel("Spend", {"Sheet1": rows})),
    ]
    first, second = plans
    assert first is not None and second is not None
    assert [s.text for s in first.statements] == [
        s.text.replace(", sheet “Sheet1”", "") for s in second.statements
    ]
    assert (first.refusal is None) == (second.refusal is None)
    return first


def text(plan: checked.Plan) -> str:
    return " ".join(s.text for s in plan.statements)


def refused(plan: checked.Plan) -> str:
    assert not plan.statements and plan.refusal is not None, text(plan)
    assert plan.refusal[0] == "verification_failed"
    return plan.refusal[2][0]


def costs(*cells: str, header: str = "Cost", above: Rows = ()) -> list[Sequence[str]]:
    return [*above, ["Item", header], *([f"Part {n}", c] for n, c in enumerate(cells))]


def test_a_row_with_the_amount_of_the_rows_above_it(monkeypatch: Patch) -> None:
    """A total in another language is left out, an item is counted and named, and no single
    sum is given for a row that can be either. See also ``test_table_total_roles``."""

    rows = [["Item", "Cost"], ["Pen", "10"], ["Book", "5"], ["Zwischensumme", "15"], ["Desk", "20"]]
    assert "adds up to 35 (all 3 rows)" in text(total(monkeypatch, rows))
    rows[3][0] = "Chair"
    said = text(total(monkeypatch, rows))
    assert "adds up to 50 (all 4 rows)" in said and "“Chair” is counted as an item" in said
    rows[3][0] = "Stationery"
    assert "no single total" in text(total(monkeypatch, rows))
    for other in ([*rows[:3], ["Chair", "16"]], [*rows[:2], ["Chair", "10"]]):
        assert "is counted as an item" not in text(total(monkeypatch, other))


def test_a_group_that_comes_back_in_another_part_of_the_table(monkeypatch: Patch) -> None:
    """ "Total HR" stands for the HR rows above it, not for those of the next region as well."""

    rows = [
        ["Region", "Department", "Item", "Cost"],
        ["North", "HR", "Pen", "10"],
        ["North", "HR", "Book", "5"],
        ["Total HR", "", "", "15"],
        ["North", "Legal", "Stamp", "4"],
        ["Total Legal", "", "", "4"],
        ["Total North", "", "", "19"],
        ["South", "HR", "Desk", "7"],
        ["Total HR", "", "", "7"],
        ["Total South", "", "", "7"],
        ["Grand total", "", "", "26"],
    ]
    assert "adds up to 26 (all 4 rows)" in text(total(monkeypatch, rows))
    rows[8] = ["Total HR", "", "", "8"]
    assert "“Total HR”" in refused(total(monkeypatch, rows))
    rows[8] = ["Total Legal", "", "", "7"]  # the amount of the HR rows, not of Legal
    assert "“Total Legal”" in refused(total(monkeypatch, rows))


def grouped(rnd: random.Random, off: bool) -> tuple[list[list[str]], Decimal, bool]:
    """A table with one to three levels of groups, the sum of its items, and whether one of
    its subtotals was altered."""

    levels, every, place = rnd.randint(1, 3), rnd.random() < 0.5, rnd.randrange(3)
    rows: list[list[str]] = [["Region", "Department", "Item"][-levels:] + ["Cost"]]
    items: list[Decimal] = []
    altered = False

    def label(path: list[str]) -> list[str]:
        name = rnd.choice(["Subtotal", "Total", "المجموع الفرعي", "إجمالي"])
        cells = ([*path, name], [*path[:-1], f"{path[-1]} total"], [f"Total {path[-1]}"])[place]
        return cells + [""] * (levels - len(cells))

    def group(path: list[str]) -> Decimal:
        nonlocal altered
        amount = Decimal(0)
        if len(path) < levels - 1:
            names = ("HR", "Workshop", "Legal") if path else ("North", "South", "East")
            for name in names[: rnd.randint(1, 3)]:
                amount += group([*path, name])
        else:
            for n in range(rnd.randint(1, 4)):
                items.append(Decimal(rnd.randint(-20000, 900000)) / 100)
                above = path if every or not n else [""] * len(path)
                rows.append([*above, f"Part {len(items)}", f"{items[-1]:,.2f}"])
                amount += items[-1]
        if path:
            wrong = off and not altered
            altered = altered or wrong
            rows.append([*label(path), f"{amount + (Decimal('0.07') if wrong else 0):,.2f}"])
        return amount

    whole = group([])
    rows.append(["Grand total", *[""] * (levels - 1), f"{whole:,.2f}"])
    return rows, whole, altered


@pytest.mark.parametrize("seed", range(120))
def test_every_table_gives_the_sum_of_its_items_or_none(monkeypatch: Patch, seed: int) -> None:
    rnd = random.Random(seed)
    rows, whole, altered = grouped(rnd, off=seed % 4 == 0)
    plan = planned(monkeypatch, QUESTION, csv_file("Spend", rows))
    assert plan is not None
    if altered:
        assert "may be a total itself" in refused(plan)
    else:
        assert f"adds up to {whole:,.2f} (" in text(plan)


@pytest.mark.parametrize("name", ["Tot.", "Ttl", "Sub-tot", "Altogether", "الجمع", "المحصلة"])
def test_short_and_other_names_of_a_total(monkeypatch: Patch, name: str) -> None:
    rows = [["Item", "Cost"], ["Pen", "10"], ["Book", "5"], [name, "15"]]
    assert "adds up to 15 (all 2 rows)" in text(total(monkeypatch, rows))


# -- one amount per cell --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("cell", "value", "unit"),
    [
        ("(-10.00)", "-10.00", ""),
        ("(10.00)", "-10.00", ""),
        ("-10.00", "-10.00", ""),
        ("\u221210.00", "-10.00", ""),
        ("(USD -10.50)", "-10.50", "USD"),
        ("($10)", "-10", "USD"),
        ("-$10", "-10", "USD"),
        ("$-10", "-10", "USD"),
        ("USD (1,200.00)", "-1200.00", "USD"),
        ("(١٬٢٠٠٫٥٠)", "-1200.50", ""),
        ("1 234", "1234", ""),
        ("1\u00a0234\u202f567.80", "1234567.80", ""),
        ("1 234,50", "1234.50", ""),
        ("١٬٢٣٤", "1234", ""),
        ("١٫٢٣٤", "1.234", ""),
        ("٠٫٥", "0.5", ""),
        ("0.0050", "0.0050", ""),
        ("12345678901234567890.12", "12345678901234567890.12", ""),
        ("1,350 دولار", "1350", "USD"),
        ("٢٠٠ جنيه", "200", "EGP"),
        ("€5", "5", "EUR"),
        ("5 egp", "5", "EGP"),
    ],
)
def test_a_cell_keeps_its_sign_digits_and_currency(cell: str, value: str, unit: str) -> None:
    (figure,) = financial_math.column([cell])
    assert (str(figure.value), figure.unit) == (value, unit)


@pytest.mark.parametrize(
    "cell",
    [
        "1 2",
        "12 34",
        "1 23",
        "1 2345",
        "1234 567",
        "1  234",
        "0 123",
        "1,234 567",
        "1 234,567.8",
        "1 234.5 6",
        "١ ٢",
        "1,23",  # next to 1,234.50 below: neither a thousand nor a fraction
        "1,2,3",
        "10 -",
        "-(10)",
        "(10",
        "10)",
        "--10",
        "10 USD EUR",
        "USD 10 EUR",
        "10-12",
        "١٢٬٣٤",
        "1٫2٫3",
    ],
)
def test_a_malformed_number_is_no_amount(monkeypatch: Patch, cell: str) -> None:
    with pytest.raises(financial_math.NotWorked):
        financial_math.column([cell, "1,234.50"])
    assert "I can't add up" in refused(total(monkeypatch, costs("1,234.50", cell, "3")))


def test_a_broken_number_does_not_hide_a_short_column(monkeypatch: Patch) -> None:
    assert "a cell is not one amount" in refused(total(monkeypatch, costs("1 2", "5")))


def test_an_arabic_thousands_mark_stays_one_beside_decimal_commas() -> None:
    found = financial_math.column(["1.234,50", "١٬٢٣٤", "٢٫٥"])
    assert [f.value for f in found] == [Decimal("1234.50"), Decimal(1234), Decimal("2.5")]


@pytest.mark.parametrize(
    ("cells", "said"),
    [
        (("(-10.00)", "25.00"), "15.00"),
        (("-10", "(5)", "3"), "-12"),
        (("0.10", "0.20", "-0.30"), "0.00"),
        (("0.12345", "1"), "1.12345"),
        (("99999999999999999999.99", "0.01"), "100,000,000,000,000,000,000.00"),
    ],
)
def test_negative_and_precise_amounts_add_up(
    monkeypatch: Patch, cells: tuple[str, ...], said: str
) -> None:
    assert f"adds up to {said} (" in text(total(monkeypatch, costs(*cells)))


# -- the unit of a column -------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("header", "said"),
    [
        ("Cost (USD thousands)", "USD 15,500"),
        ("Cost (USD '000)", "USD 15,500"),
        ("Cost ($000s)", "USD 15,500"),
        ("Cost (kUSD)", "USD 15,500"),
        ("Cost, EGP k", "EGP 15,500"),
        ("Cost in thousands of euros", "EUR 15,500"),
        ("Cost (USD x 1,000)", "USD 15,500"),
        ("Cost (thousands)", "15,500"),
        ("Cost (USD m)", "USD 15,500,000"),
        ("Cost (EUR million)", "EUR 15,500,000"),
        ("Cost (€bn)", "EUR 15,500,000,000"),
        ("التكلفة (بالألف دولار)", "USD 15,500"),
        ("التكلفة (مليون جنيه)", "EGP 15,500,000"),
        ("Cost (US dollars)", "USD 15.5"),
        ("Cost (usd)", "USD 15.5"),
        ("التكلفة بالريال", "SAR 15.5"),
    ],
)
def test_a_header_that_scales_its_amounts_is_applied(
    monkeypatch: Patch, header: str, said: str
) -> None:
    said_now = text(total(monkeypatch, costs("10", "5.5", header=header)))
    whole = said if "15,5" in said else said.replace("15.5", "15.50")
    assert f"adds up to {whole} (all 2 rows)" in said_now
    assert ("add up to 15.50" in said_now) == ("15,5" in said)  # what the cells themselves give


@pytest.mark.parametrize(
    "header",
    ["Cost (USD/EUR)", "Cost (m)", "Cost (USD thousands, EUR)", "Cost (US cents)", "Cost (000 m)"],
)
def test_a_header_with_an_unclear_unit_has_no_total(monkeypatch: Patch, header: str) -> None:
    assert "unclear unit" in refused(total(monkeypatch, costs("10", "5", header=header)))


def test_a_scale_above_the_table_counts_and_is_said(monkeypatch: Patch) -> None:
    rows = costs("10", "5", above=[["All figures in USD thousands", ""]])
    said = text(total(monkeypatch, rows))
    assert "adds up to USD 15,000" in said and "All figures in USD thousands" in said
    one = planned(monkeypatch, "What is the cost of part 1 in the file?", csv_file("S", rows))
    assert one is not None and "All figures in USD thousands" in text(one)
    vague = costs("10", "5", above=[["Bought from the 2 million USD grant", ""]])
    said = text(total(monkeypatch, vague))
    assert "adds up to 15 (" in said and "The rows name no currency" in said


def test_a_header_and_a_cell_in_two_currencies_are_not_added(monkeypatch: Patch) -> None:
    rows = costs("EUR 10", "EUR 5", header="Cost (USD)")
    assert "unclear unit" in refused(total(monkeypatch, rows))


def test_a_currency_the_code_does_not_know_keeps_its_name(monkeypatch: Patch) -> None:
    rows = [["Item", "Cost", "Currency"], ["A", "10", "TRY"], ["B", "5", "TRY"], ["C", "1", "SEK"]]
    said = text(total(monkeypatch, rows))
    assert "TRY 15 (the 2 rows in TRY)" in said and "SEK 1 (the 1 row in SEK)" in said


# -- the file's own total and its currency --------------------------------------------------------


def with_currency(*rows: Sequence[str]) -> Rows:
    return [["Item", "Cost", "Currency"], *rows]


@pytest.mark.parametrize("own", ["EUR 15", "EUR 14", "EUR 900"])
def test_a_total_row_in_another_currency_is_said_and_not_compared(
    monkeypatch: Patch, own: str
) -> None:
    said = text(total(monkeypatch, costs("USD 10", "USD 5") + [["Total", own]]))
    assert "adds up to USD 15 (all 2 rows)" in said
    assert f"own total row says {own}" in said and "another currency" in said
    assert "less than" not in said and "more than" not in said and "USD 900" not in said


def test_the_currency_of_a_total_comes_from_its_label_or_its_column(monkeypatch: Patch) -> None:
    rows = with_currency(["A", "10", "USD"], ["B", "5", "USD"], ["Total", "15", "EUR"])
    assert "own total row says EUR 15" in text(total(monkeypatch, rows))
    rows = with_currency(["A", "10", "USD"], ["B", "5", "USD"], ["Total EUR", "15", ""])
    assert "own total row says EUR 15" in text(total(monkeypatch, rows))
    rows = with_currency(["A", "10", "USD"], ["B", "5", "USD"], ["Total (USD)", "16", ""])
    assert "own total row says USD 16, which is more" in text(total(monkeypatch, rows))


def test_each_currency_is_compared_with_its_own_total(monkeypatch: Patch) -> None:
    body = [["A", "10", "USD"], ["B", "7", "EUR"], ["C", "5", "USD"]]
    good = [*body, ["Total USD", "15", "USD"], ["Total EUR", "7", "EUR"]]
    said = text(total(monkeypatch, with_currency(*good)))
    assert "USD 15 (the 2 rows in USD)" in said and "EUR 7 (the 1 row in EUR)" in said
    assert "own total" not in said and "22" not in said
    wrong = [*body, ["Total USD", "15", "USD"], ["Total EUR", "8", "EUR"]]
    said = text(total(monkeypatch, with_currency(*wrong)))
    assert "own total row says EUR 8, which is more" in said
    mixed = text(total(monkeypatch, with_currency(*body, ["Total", "22", ""])))
    assert "own total row says 22 and names no currency" in mixed
    assert "more than" not in mixed and "less than" not in mixed


def test_only_the_total_row_names_the_currency(monkeypatch: Patch) -> None:
    said = text(total(monkeypatch, [*costs("10", "5"), ["Total", "USD 15"]]))
    assert "adds up to 15 (all 2 rows)" in said and "own total row says USD 15" in said
    assert "The file names no currency" not in said


# -- rows that add up others ----------------------------------------------------------------------

HEAD = ["Department", "Item", "Cost"]
HR = [["HR", "Pen", "10"], ["HR", "Book", "5"]]
IT = [["IT", "Router", "20"], ["IT", "Switch", "7"]]


@pytest.mark.parametrize(
    ("rows", "said"),
    [
        # the reported file
        ([HEAD, *HR, ["HR", "Subtotal", "15"], ["IT", "Router", "20"]], "35 (all 3 rows)"),
        # one for each group, and a grand total
        (
            [HEAD, *HR, ["HR", "Subtotal", "15"], *IT, ["IT", "Sub-total", "27"]]
            + [["", "Grand total", "42"]],
            "42 (all 4 rows)",
        ),
        ([HEAD, *HR, ["HR total", "", "15"], *IT, ["Total IT", "", "27"]], "42 (all 4 rows)"),
        ([HEAD, *HR, ["Subtotal: HR", "", "15"], *IT], "42 (all 4 rows)"),
        ([HEAD, *HR, ["HR", "Total", "15"], *IT, ["IT", "Total", "27"]], "42 (all 4 rows)"),
        # the group is written once, and the subtotal has no group
        (
            [HEAD, ["HR", "Pen", "10"], ["", "Book", "5"], ["", "Subtotal", "15"]]
            + [["IT", "Router", "20"], ["", "Switch", "7"], ["", "Subtotal", "27"]]
            + [["Total", "", "42"]],
            "42 (all 4 rows)",
        ),
        # a subtotal above its rows
        ([HEAD, ["HR", "Subtotal", "15"], *HR, ["IT", "Subtotal", "27"], *IT], "42 (all 4 rows)"),
        # the grand total first
        ([HEAD, ["Grand total", "", "42"], *HR, *IT], "42 (all 4 rows)"),
        # each part closed by a plain "Total"
        ([HEAD, *HR, ["", "Total", "15"], *IT, ["", "Total", "27"]], "42 (all 4 rows)"),
        # a group of one row
        ([HEAD, ["HR", "Pen", "10"], ["HR", "Subtotal", "10"], *IT], "37 (all 3 rows)"),
        # negative rows
        (
            [HEAD, ["HR", "Pen", "10"], ["HR", "Refund", "(-4.00)"], ["HR", "Subtotal", "6.00"]],
            "6.00 (all 2 rows)",
        ),
    ],
)
def test_subtotals_are_not_counted_again(monkeypatch: Patch, rows: Rows, said: str) -> None:
    now = text(total(monkeypatch, rows))
    assert f"adds up to {said}" in now and "own total row says" not in now
    assert "not counted again" in now


def test_nested_subtotals_in_columns_of_their_own(monkeypatch: Patch) -> None:
    rows = [
        ["Region", "Department", "Item", "Kind", "Cost"],
        ["North", "HR", "Pen", "Line", "10"],
        ["North", "HR", "Book", "Line", "5"],
        ["North", "HR", "", "Subtotal", "15"],
        ["North", "IT", "Router", "Line", "20"],
        ["North", "IT", "", "Subtotal", "20"],
        ["North", "", "", "Subtotal", "35"],
        ["South", "HR", "Desk", "Line", "8"],
        ["South", "HR", "", "Subtotal", "8"],
        ["South", "", "", "Subtotal", "8"],
        ["", "", "", "Grand total", "43"],
    ]
    now = text(total(monkeypatch, rows))
    assert "adds up to 43 (all 4 rows)" in now and "own total row says" not in now
    rows[-1][-1] = "44"
    now = text(total(monkeypatch, rows))
    assert "adds up to 43" in now and "own total row says 44, which is more" in now


def test_arabic_subtotals(monkeypatch: Patch) -> None:
    question = "ما إجمالي التكلفة في الملف؟"
    rows = [
        ["القسم", "الصنف", "التكلفة"],
        ["الموارد البشرية", "أقلام", "١٠"],
        ["الموارد البشرية", "كتب", "٥"],
        ["الموارد البشرية", "المجموع الفرعي", "١٥"],
        ["تقنية المعلومات", "موجّه", "٢٠"],
        ["إجمالي تقنية المعلومات", "", "٢٠"],
        ["الإجمالي الكلي", "", "٣٥"],
    ]
    for label in ("المجموع الفرعي", "إجمالي جزئي", "مجموع فرعي", "الإجمالي الفرعي", "الإجمالي"):
        rows[3][1] = label
        plan = planned(
            monkeypatch,
            "What is the total cost in the file?",
            csv_file("مصروفات", rows),
            original=question,
        )
        assert plan is not None and "adds up to 35 (all 3 rows)" in text(plan), label
        assert "own total row says" not in text(plan)


@pytest.mark.parametrize(
    "rows",
    [
        [HEAD, *HR, ["HR", "Subtotal", "16"], *IT],  # agrees with none of the rows
        [HEAD, ["HR", "Subtotal", "15"], ["IT", "Router", "20"], ["IT", "Subtotal", "20"]],
        [HEAD, *HR, ["Total", "Engine oil", "40"]],  # a supplier called Total?
        [HEAD, *HR, ["HR", "Total station", "15"]],  # an instrument, or a total?
        [HEAD, *HR, ["", "", "15"]],  # no label at all
        [HEAD, *HR, ["HR", "", "15"], *IT],  # no item, and just what the others give
        [HEAD, *HR, ["", "Total", "15"], ["", "Of that, capital", "10"]],  # after the total
        [HEAD, *HR, ["HR", "of which imported", "5"], *IT],
        [HEAD, *HR, ["", "Average", "7.50"]],
        [HEAD, *HR, ["", "Carried forward", "15"], *IT],
        [HEAD, *HR, ["", "All items", "15"]],
        [HEAD, *HR, ["", "Total incl. VAT", "17.10"]],
        [HEAD, *HR, ["", "Total", "15"], ["", "VAT", "2"], ["", "Total", "18"]],
        [["القسم", "الصنف", "Cost"], ["أ", "قلم", "10"], ["ب", "منها مستورد", "5"]],
    ],
)
def test_a_total_that_could_count_twice_is_refused(monkeypatch: Patch, rows: Rows) -> None:
    why = refused(total(monkeypatch, rows))
    assert "I can't add up" in why


def test_a_subtotal_is_held_against_rows_of_its_currency_only(monkeypatch: Patch) -> None:
    head = ["Department", "Item", "Cost", "Currency"]
    body = [["HR", "Pen", "10", "USD"], ["HR", "Book", "5", "EUR"]]
    each = [["HR", "Subtotal", "10", "USD"], ["HR", "Subtotal", "5", "EUR"]]
    said = text(total(monkeypatch, [head, *body, *each]))
    assert "USD 10 (the 1 row in USD)" in said and "EUR 5 (the 1 row in EUR)" in said
    refused(total(monkeypatch, [head, *body, ["HR", "Subtotal", "15", ""]]))
    refused(total(monkeypatch, [head, *body, ["HR", "Subtotal", "15", "USD"]]))


def test_ordinary_rows_that_happen_to_add_up_are_kept(monkeypatch: Patch) -> None:
    rows = [HEAD, ["HR", "Pen", "5"], ["HR", "Book", "5"], ["HR", "Desk", "10"]]
    assert "adds up to 20 (all 3 rows)" in text(total(monkeypatch, rows))
    rows = [[*HEAD, "Notes"], ["HR", "Pen", "5", "total of 3 boxes"], ["HR", "Book", "5", ""]]
    assert "adds up to 10 (all 2 rows)" in text(total(monkeypatch, rows))


def test_a_named_row_says_which_row_it_is(monkeypatch: Patch) -> None:
    file = csv_file("Spend", [HEAD, *HR, ["HR", "Subtotal", "15"], *IT])
    plan = planned(monkeypatch, "What is the cost of the book in the file?", file)
    assert plan is not None and "HR, Book: Cost: 5" in text(plan)
    plan = planned(monkeypatch, "What is the cost for HR in the file?", file)
    assert plan is not None and "HR, Subtotal: Cost: 15" in text(plan)
