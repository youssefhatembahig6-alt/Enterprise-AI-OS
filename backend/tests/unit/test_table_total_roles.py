# ruff: noqa: RUF001
"""Plan PR 8, review of 9ad39ae: what a row is that has the amount of the rows around it. A
total is left out by any name it has, an item is counted, and where the file does not settle
it no single sum is given. Every table is read as CSV and as Excel; nothing calls a model."""

from __future__ import annotations

from collections.abc import Sequence

import pytest

from tests.unit.table_support import csv_file, excel, planned
from tests.unit.test_table_totals import refused, text, total

Patch = pytest.MonkeyPatch
Rows = Sequence[Sequence[str]]
HEAD = ["Item", "Cost (USD)"]


def file(label: str, amount: str = "15") -> list[list[str]]:
    """The reported file, with another name for its sum."""

    return [HEAD, ["Pen", "10"], ["Book", "5"], [label, amount], ["Router", "20"]]


# -- totals by other names -----------------------------------------------------------------------

REPORTED = [
    "Sum of costs",
    "HR aggregate",
    "Sum of above",
    "All items combined",
    "Combined cost",
    "حاصل الجمع",
    "Sum (USD)",
]
OTHERS = [
    "Sum of the above items",
    "SUM OF COSTS (USD)",
    "Sum-of-costs",
    "Costs, sum",
    "USD sum",
    "Sum of stationery",
    "IT sum",
    "Aggregate",
    "Aggregate cost",
    "Aggregate HR spend",
    "Finance department aggregate",
    "Overall cost",
    "Combined HR costs (USD)",
    "Costs combined",
    "Pens and books combined",
    "Stationery, altogether",
    "All stationery costs together",
    "Everything above",
    "Total of above",
    "Total so far",
    "∑",
    "Zwischensumme",
    "Stationery total",
    "Total of stationery",
    "Summed amount (US dollars)",
    "Aggregate of 2 rows",
    "التكلفة الكلية",
    "مجموع الموارد البشرية",
    "إجمالي القرطاسية",
    "حصيلة الموارد البشرية",
    "حاصل جمع التكاليف",
    "الحاصل (دولار)",
    "محصلة الموارد البشرية",
    "جمع ما سبق",
    "مجموع ما سبق",
    "إجمالي البنود أعلاه",
    "مجمل التكاليف",
    "كل البنود معًا",
    "جميع البنود مجتمعة",
]


@pytest.mark.parametrize("label", REPORTED + OTHERS)
def test_a_total_by_another_name_is_not_added_again(monkeypatch: Patch, label: str) -> None:
    said = text(total(monkeypatch, file(label)))
    assert "adds up to USD 35 (all 3 rows)" in said, said
    assert "50" not in said and "total row is not counted again" in said


@pytest.mark.parametrize("label", ["Total cost", "Total (USD)", "التكلفة الإجمالية", "الإجمالية"])
def test_a_plain_total_is_for_the_whole_table(monkeypatch: Patch, label: str) -> None:
    items = file(label)
    assert "outside the file's own total" in refused(total(monkeypatch, items))
    said = text(total(monkeypatch, [*items[:3], items[4], [label, "35"]]))
    assert "adds up to USD 35 (all 3 rows)" in said


@pytest.mark.parametrize("label", ["Sum of costs", "HR aggregate", "Sum (USD)", "حاصل الجمع"])
def test_a_total_that_the_rows_do_not_give_is_refused(monkeypatch: Patch, label: str) -> None:
    assert "may be a total itself" in refused(total(monkeypatch, file(label, "16")))


@pytest.mark.parametrize("label", ["Stationery sum", "Stationery aggregate", "Aggregate gift cost"])
def test_a_name_that_says_sum_has_to_fit_or_be_settled(monkeypatch: Patch, label: str) -> None:
    assert "USD 35 (all 3 rows)" in text(total(monkeypatch, file(label)))
    assert "may be a total itself" in refused(total(monkeypatch, file(label, "16")))
    said = text(total(monkeypatch, [*file(label, "16"), ["Total", "51"]]))
    assert "adds up to USD 51 (all 4 rows)" in said


def test_a_longer_period_is_the_sum_of_its_parts(monkeypatch: Patch) -> None:
    rows = [["Period", "Cost (USD)"], ["Q1", "10"], ["Q2", "5"], ["H1", "15"], ["Q3", "20"]]
    assert "adds up to USD 35 (all 3 rows)" in text(total(monkeypatch, rows))
    rows[3][0] = "Q4"  # one quarter like the others
    assert "adds up to USD 50 (all 4 rows)" in text(total(monkeypatch, rows))


@pytest.mark.parametrize("label", ["Sum of costs", "All items combined", "حاصل الجمع"])
def test_where_the_total_stands_makes_no_difference(monkeypatch: Patch, label: str) -> None:
    items = [["Pen", "10"], ["Book", "5"], ["Router", "20"], ["Cable", "7"]]
    for rows in (
        [*items, [label, "42"]],  # at the end
        [[label, "42"], *items],  # at the start
        [*items[:2], [label, "15"], *items[2:], [label, "27"]],  # one for each part
        [items[0], *items[2:], [label, "27"], items[1]],  # of the two rows right above it
    ):
        assert "adds up to USD 42 (all 4 rows)" in text(total(monkeypatch, [HEAD, *rows]))


@pytest.mark.parametrize(
    "rows",
    [
        [["HR", "Aggregate", "15"]],
        [["HR", "Sum of costs", "15"]],
        [["HR aggregate", "", "15"]],
        [["Combined HR", "", "15"]],
        [["", "Sum of HR", "15"]],
        [["", "Combined HR costs", "15"]],
    ],
)
def test_a_total_that_names_its_group(monkeypatch: Patch, rows: Rows) -> None:
    head = ["Department", "Item", "Cost (USD)"]
    hr, it = [["HR", "Pen", "10"], ["HR", "Book", "5"]], [["IT", "Router", "20"]]
    assert "adds up to USD 35 (all 3 rows)" in text(total(monkeypatch, [head, *hr, *rows, *it]))
    # the rows of another group do not stand for it
    other = [[c.replace("HR", "IT") for c in r] for r in rows]
    refused(total(monkeypatch, [head, *hr, *other, *it]))


@pytest.mark.parametrize(
    "head", ["Category", "Type", "Location", "Owner", "Notes", "Status", "الموقع", "الفئة"]
)
def test_the_header_of_the_names_makes_no_difference(monkeypatch: Patch, head: str) -> None:
    def said(label: str) -> str:
        return text(total(monkeypatch, [[head, "Cost (USD)"], *file(label)[1:]]))

    for label in ("Sum of costs", "HR aggregate", "حاصل الجمع"):
        assert "adds up to USD 35 (all 3 rows)" in said(label), label
    assert "no single total" in said("Combined printer")
    assert "adds up to USD 50 (all 4 rows)" in said("Chair")


def test_a_total_in_a_column_that_names_no_item(monkeypatch: Patch) -> None:
    head = ["Date", "Location", "Cost (USD)"]
    rows = [["2026-01-05", "Cairo", "10"], ["2026-01-09", "Giza", "5"], ["", "Sum of costs", "15"]]
    last = ["2026-02-02", "Luxor", "20"]
    assert "USD 35 (all 3 rows)" in text(total(monkeypatch, [head, *rows, last]))
    rows[2][0] = "2026-01-31"
    assert "USD 35 (all 3 rows)" in text(total(monkeypatch, [head, *rows, last]))
    # a kind of material, not a sum
    rows = [["Item", "Type", "Cost (USD)"], ["Bag A", "Cement", "10"], ["Bag B", "Aggregate", "7"]]
    assert "USD 17 (all 2 rows)" in text(total(monkeypatch, rows))


def test_a_total_in_another_currency_settles_nothing(monkeypatch: Patch) -> None:
    head = ["Item", "Cost", "Currency"]
    body = [["Pen", "10", "USD"], ["Book", "5", "USD"], ["Stationery sum", "16", "USD"]]
    euro = [["Router", "20", "EUR"], ["Total", "20", "EUR"]]
    refused(total(monkeypatch, [head, *body, *euro]))
    body[2] = ["Combined printer", "15", "USD"]
    assert "no single total" in text(total(monkeypatch, [head, *body, *euro]))


def test_sign_scale_and_currency_hold_for_such_a_total(monkeypatch: Patch) -> None:
    rows = [["Item", "Cost (USD thousands)"], ["Pen", "10.5"], ["Refund", "(-4.25)"]]
    said = text(total(monkeypatch, [*rows, ["Sum of costs", "6.25"], ["Router", "٢٠"]]))
    assert "adds up to USD 26,250 (all 3 rows)" in said
    head = ["Item", "Cost", "Currency"]
    body = [["Pen", "10", "USD"], ["Book", "5", "USD"], ["Router", "20", "EUR"]]
    said = text(total(monkeypatch, [head, *body, ["Sum of costs", "15", "USD"]]))
    assert "USD 15 (the 2 rows in USD)" in said and "EUR 20 (the 1 row in EUR)" in said
    said = text(total(monkeypatch, [head, *body[:2], ["Combined cost", "15", "EUR"]]))
    assert "adds up to USD 15 (all 2 rows)" in said and "another currency" in said
    refused(total(monkeypatch, [head, *body[:2], ["Combined cost", "15", "EUR"], body[2]]))


# -- names that could be either -------------------------------------------------------------------

EITHER = [
    "Combined printer",
    "Combined printer and scanner",
    "Concrete aggregate",
    "All-weather jacket",
    "Net cost",
    "Amount due",
    "Pen and book",
    "جمع النفايات",
    "صافي المبلغ",
]


@pytest.mark.parametrize("label", EITHER)
def test_an_unclear_role_gives_both_sums_and_no_single_one(monkeypatch: Patch, label: str) -> None:
    plan = total(monkeypatch, file(label))
    (statement,) = plan.statements
    for said, yes, no in (
        (statement.text, "If it is a total, ", "If it is an item of its own, "),
        (statement.arabic, "إن كان إجماليًا", "وإن كان بندًا مستقلًا"),
    ):
        assert said is not None and label in said
        # each sum stands behind its condition
        assert -1 < said.index(yes) < said.index("35") < said.index(no) < said.index("50")
    assert statement.text.startswith("“Cost (USD)” in “Spend” has no single total")
    assert "adds up to USD 35 (3 rows)" in statement.text
    assert "adds up to USD 50 (all 4 rows)" in statement.text


@pytest.mark.parametrize("label", EITHER)
def test_such_a_name_is_an_item_when_its_amount_fits_nothing(
    monkeypatch: Patch, label: str
) -> None:
    said = text(total(monkeypatch, file(label, "16")))
    assert "adds up to USD 51 (all 4 rows)" in said and " If " not in said


def test_the_files_own_total_settles_the_role(monkeypatch: Patch) -> None:
    for label in ("Combined printer", "Chair", "Stationery", "طابعة مجمعة"):
        said = text(total(monkeypatch, [*file(label), ["Total", "50"]]))
        assert "adds up to USD 50 (all 4 rows)" in said and " If " not in said
        said = text(total(monkeypatch, [*file(label), ["Total", "35"]]))
        assert "adds up to USD 35 (all 3 rows)" in said and " If " not in said
        assert "own total row says" not in said
        why = refused(total(monkeypatch, [*file(label), ["Subtotal", "36"]]))
        assert "I can't add up" in why
    # 20 + 15 is 35 as well, but a sum of all items is not for the last two only
    said = text(total(monkeypatch, [*file("Combined printer"), ["Sum of all items", "35"]]))
    assert "adds up to USD 35 (all 3 rows)" in said and " If " not in said
    # neither sum is what the file says: the role stays open, and nothing is added up
    refused(total(monkeypatch, [*file("Combined printer"), ["Total", "60"]]))


def test_two_unclear_rows_are_both_named(monkeypatch: Patch) -> None:
    rows = [*file("Combined printer"), ["Cable", "7"], ["Net cost", "27"]]
    said = text(total(monkeypatch, rows))
    assert "“Combined printer” and “Net cost”" in said
    assert "If all of them are totals, the column adds up to USD 42 (4 rows)" in said
    assert "If all of them are items of their own, it adds up to USD 84 (all 6 rows)" in said
    assert "If only some of them are totals, neither sum is right." in said


def test_an_unclear_row_in_one_currency_leaves_the_other_sum_alone(monkeypatch: Patch) -> None:
    head = ["Item", "Cost", "Currency"]
    body = [["Pen", "10", "USD"], ["Book", "5", "USD"], ["Combined printer", "15", "USD"]]
    said = text(total(monkeypatch, [head, *body, ["Router", "20", "EUR"]]))
    assert "adds up to USD 15 (2 rows)" in said and "adds up to USD 30 (the 3 rows in USD)" in said
    assert "“Cost” in “Spend” adds up to EUR 20 (the 1 row in EUR)" in said


@pytest.mark.parametrize(
    "label",
    ["Stationery", "Office supplies", "Pens and books", "Lump sum", "Contract sum", "قرطاسية"],
)
def test_a_name_that_is_no_item_beside_its_rows_can_be_either(
    monkeypatch: Patch, label: str
) -> None:
    said = text(total(monkeypatch, file(label)))
    assert "no single total" in said and "USD 35 (3 rows)" in said and "USD 50" in said
    # one kind of cost among others is an item like them
    rows = [HEAD, ["Travel", "10"], ["Services", "5"], ["Supplies", "15"], ["Training", "20"]]
    assert "adds up to USD 50 (all 4 rows)" in text(total(monkeypatch, rows))


def test_sections_that_make_up_the_whole_table_are_not_a_coincidence(monkeypatch: Patch) -> None:
    pens, network = [["Pen", "10"], ["Book", "5"]], [["Router", "20"], ["Switch", "7"]]
    after = [*pens, ["Chair", "15"], *network, ["Lamp", "27"]]
    before = [["Chair", "15"], *pens, ["Lamp", "27"], *network]
    for rows in (after, before):
        said = text(total(monkeypatch, [HEAD, *rows]))
        assert "“Chair” and “Lamp”" in said and "USD 42 (4 rows)" in said and "USD 84" in said


def test_rows_that_cannot_both_be_totals_are_refused(monkeypatch: Patch) -> None:
    """The second is the sum of all three rows above it, when the first is an item."""

    rows = [HEAD, ["Pen", "10"], ["Book", "5"], ["Combined printer", "15"], ["Net cost", "30"]]
    assert "may be a total itself" in refused(total(monkeypatch, rows))


def test_quantities_and_prices_tell_an_item_from_a_total(monkeypatch: Patch) -> None:
    head = ["Item", "Qty", "Unit price", "Cost (USD)"]
    pen, book, router = (
        ["Pen", "2", "5", "10"],
        ["Book", "1", "5", "5"],
        ["Router", "1", "20", "20"],
    )

    def said(*row: str) -> str:
        return text(total(monkeypatch, [head, pen, book, [*row], router]))

    for name in ("Chair", "Combined printer", "Stationery"):
        # a price of its own
        assert "adds up to USD 50 (all 4 rows)" in said(name, "1", "15", "15")
        # none, where every other row has one
        assert "no single total" in said(name, "", "", "15")
        assert "no single total" in said(name, "3", "", "15")
    # a name that says it is a sum is not taken at its word against them
    assert "no single total" in said("Stationery sum", "1", "15", "15")
    assert "adds up to USD 35 (all 3 rows)" in said("Sum of costs", "3", "", "15")
    # numbers of rows say nothing
    rows = [["No.", "Item", "Cost (USD)"], ["1", "Pen", "10"], ["2", "Book", "5"]]
    rows += [["3", "Chair", "15"], ["4", "Router", "20"]]
    assert "adds up to USD 50 (all 4 rows)" in text(total(monkeypatch, rows))


def test_each_alternative_has_its_own_details(monkeypatch: Patch) -> None:
    head = ["Item", "Status", "Cost (USD thousands)"]
    rows = [["Pen", "Paid", "10"], ["Book", "Open", "5"], ["Net cost", "Open", "15"]]
    said = text(total(monkeypatch, [head, *rows, ["Pen", "Paid", "10"]]))
    first, second = said.split(" If it is an item of its own, ")
    assert "adds up to USD 25,000 (3 rows)" in first and "its cells add up to 25." in first
    assert "Paid USD 20,000 (2); Open USD 5,000 (1)" in first
    assert "counting each only once gives USD 15,000" in first
    assert "adds up to USD 40,000 (all 4 rows)" in second and "its cells add up to 40." in second
    assert "Paid USD 20,000 (2); Open USD 20,000 (2)" in second
    assert "counting each only once gives USD 30,000" in second


# -- amounts that happen to be equal --------------------------------------------------------------


@pytest.mark.parametrize(
    "rows",
    [
        file("Chair"),
        [["البند", "Cost (USD)"], ["قلم", "١٠"], ["كتاب", "٥"], ["كرسي", "١٥"], ["موجّه", "٢٠"]],
        # the same kind of name on every row
        [HEAD, ["Finance", "10"], ["Legal", "5"], ["HR", "15"], ["IT", "20"]],
        [HEAD, ["Finance costs", "10"], ["Legal costs", "5"], ["HR costs", "15"], ["Fees", "20"]],
        # bought three times
        [HEAD, ["Pen", "10"], ["Pen", "5"], ["Pen", "15"], ["Router", "20"]],
        [
            ["Department", "Item", "Cost (USD)"],
            ["HR", "Pen", "10"],
            ["HR", "Book", "5"],
            ["HR", "Chair", "15"],
            ["IT", "Router", "20"],
        ],
    ],
)
def test_an_item_with_an_equal_amount_is_counted(monkeypatch: Patch, rows: Rows) -> None:
    said = text(total(monkeypatch, rows))
    assert "adds up to USD 50 (all 4 rows)" in said, said
    for hedge in (" If ", "no single total", "too high", "not counted again", "35"):
        assert hedge not in said
    if "is counted as an item" in said:  # how it was read is not kept from the reader
        assert "nothing in the file marks it as a total" in said


def test_an_item_with_a_code_of_its_own_is_counted(monkeypatch: Patch) -> None:
    head = ["Asset ID", "Asset", "Cost (USD)"]
    rows = [["A-1", "Scale", "1,234.56"], ["A-2", "Printer", "987.10"], ["A-3", "Oven", "2,221.66"]]
    said = text(total(monkeypatch, [head, *rows]))
    assert "adds up to USD 4,443.32 (all 3 rows)" in said and " If " not in said
    # a total has none
    rows[2][0] = ""
    assert "no full label" in refused(total(monkeypatch, [head, *rows]))


@pytest.mark.parametrize("name", ["Office supplies", "Warenkorb", "قرطاسية"])
def test_an_amount_that_is_hardly_equal_by_chance_leaves_the_role_open(
    monkeypatch: Patch, name: str
) -> None:
    rows = [HEAD, ["Pen", "1,234.56"], ["Book", "987.10"], [name, "2,221.66"], ["Router", "20.05"]]
    said = text(total(monkeypatch, rows))
    assert "adds up to USD 2,241.71 (3 rows)" in said
    assert "adds up to USD 4,463.37 (all 4 rows)" in said and "no single total" in said


def test_the_arabic_answer_is_conditional_as_well(monkeypatch: Patch) -> None:
    rows = [["البند", "التكلفة (دولار)"], ["قلم", "١٠"], ["كتاب", "٥"]]
    rows += [["جمع النفايات", "١٥"], ["موجّه", "٢٠"]]
    for made in (csv_file("مصروفات", rows), excel("مصروفات", {"ورقة": rows})):
        plan = planned(
            monkeypatch,
            "What is the total cost in the file?",
            made,
            original="ما إجمالي التكلفة في الملف؟",
        )
        assert plan is not None
        arabic = plan.statements[0].arabic or ""
        assert "35" in arabic and "50" in arabic and "إجمالي واحد مؤكد" in arabic
