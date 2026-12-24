"""Plan PR 8: rows and totals read back from stored CSV and Excel text, and refused when a
file leaves anything open. No model and no database."""

from __future__ import annotations

from typing import Any

import pytest

from app.documents import table_rows
from app.documents.checked import Plan
from tests.integration.retrieval_support import ASSETS, budgets
from tests.unit.table_support import csv_file, excel, planned

ASSET_FILE = csv_file("Workshop assets", ASSETS)
BUDGETS = excel("Cost centre budgets", budgets(118400))
DEPOTS = excel("Depot budgets", budgets(41250))

Patch = pytest.MonkeyPatch


def texts(plan: Plan | None) -> str:
    assert plan is not None
    return "\n".join(s.text for s in plan.statements)


def money(*amounts: str, header: str = "Cost", **more: Any) -> Any:
    names = ("Drill", "Lathe", "Press", "Winch", "Hoist")
    rows = [["Item", header], *([n, a] for n, a in zip(names, amounts, strict=False))]
    return csv_file(more.get("title", "Tool costs"), rows)


# -- a named row --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("question", "said", "not_said"),
    [
        ("How much did the Forklift Kestrel cost and where is it?", "14,820.50 USD", "2,310"),
        ("Locate the forklift in our asset register.", "Cairo warehouse, bay 9", "14,820.50"),
        ("What purchase price appears beside Kestrel?", "14,820.50 USD", "Cairo"),
        ("Where is the pallet scale stored?", "Alexandria yard", "Cairo"),
        ("What did we pay for the label printer?", "640.34 USD", "14,820"),
        ("Who owns North Cedar?", "Owner: IT", "132500"),
        # A word found in another cell is part of what was asked, so that cell is shown.
        (
            "Give me the bay and the price of the Forklift Kestrel.",
            "bay 9; Purchase cost: 14",
            "WA-",
        ),
        ("What did the printer in the Cairo office cost?", "Location: Cairo office", "bay"),
        ("What is the status of Harbour Maple?", "Status: Draft", "91000"),
        ("What is the approved budget for the cost centre North Alder?", "77300", "132500"),
    ],
)
def test_a_named_row_gives_only_what_was_asked(
    monkeypatch: Patch, question: str, said: str, not_said: str
) -> None:
    text = texts(planned(monkeypatch, question, ASSET_FILE, BUDGETS))
    assert said in text and not_said not in text


def test_the_citation_is_the_exact_stored_row_and_its_header(monkeypatch: Patch) -> None:
    plan = planned(monkeypatch, "What purchase price appears beside Kestrel?", ASSET_FILE)
    assert plan is not None
    source = ASSET_FILE[0]
    assert [span.quote for span in plan.statements[0].spans] == [
        "WA-01 | Forklift Kestrel | Cairo warehouse, bay 9 | 14,820.50 | USD",
        "Asset ID | Asset | Location | Purchase cost | Currency",
    ]
    assert all(source.text[s.start : s.end] == s.quote for s in plan.statements[0].spans)


@pytest.mark.parametrize(
    "question",
    [
        "What is the serial number of the Forklift Kestrel?",  # no such column
        "Where is the Cairo office?",  # a place, not an asset
        "What is the cost of the Cairo office?",
        "What is the budget for the Muscat office?",  # no such row
        "Where is the insured forklift?",  # "insured" is nowhere: which one is open
        "How much more did the forklift cost than the compressor?",  # a comparison
        "Which asset is the most expensive?",
        "Why did the forklift cost 14,820.50?",
        "How do I request a forklift?",
        "What is the average purchase cost?",
        "Where should the forklift be stored?",
        "How many assets are in the register?",
    ],
)
def test_a_question_not_understood_in_full_is_left_to_the_model(
    monkeypatch: Patch, question: str
) -> None:
    assert planned(monkeypatch, question, ASSET_FILE, BUDGETS) is None


def test_a_blank_cell_is_not_an_answer(monkeypatch: Patch) -> None:
    file = csv_file("Tool list", [["Tool", "Location", "Cost"], ["Lathe", "", "900"]])
    assert planned(monkeypatch, "Where is the lathe?", file) is None
    assert "900" in texts(planned(monkeypatch, "How much did the lathe cost?", file))


def test_two_files_with_the_same_name_in_a_row_are_both_shown(monkeypatch: Patch) -> None:
    question = "What is the approved budget for the cost centre Harbour Larch?"
    plan = planned(monkeypatch, question, BUDGETS, DEPOTS)
    text = texts(plan)
    assert "118400 (“Cost centre budgets”" in text and "41250 (“Depot budgets”" in text
    assert plan is not None and "2 rows match" in plan.notes[0][0]
    one = planned(
        monkeypatch,
        "What is the approved budget for Harbour Larch in the depot budgets workbook?",
        BUDGETS,
        DEPOTS,
    )
    assert "41250" in texts(one) and "118400" not in texts(one)


def test_sheets_with_the_same_row_are_told_apart(monkeypatch: Patch) -> None:
    head = ["Cost centre", "Approved budget"]
    book = excel(
        "Yearly budgets", {"FY2025": [head, ["Larch", 100]], "FY2026": [head, ["Larch", 175]]}
    )
    both = texts(planned(monkeypatch, "What is the approved budget for Larch?", book))
    assert "100" in both and "175" in both and "sheet “FY2025”" in both
    one = texts(planned(monkeypatch, "What is the approved budget for Larch in FY2026?", book))
    assert "175" in one and "100" not in one


def test_a_duplicated_row_is_said_once_with_a_note(monkeypatch: Patch) -> None:
    rows = [["Tool", "Cost"], ["Grinder", "80"], ["Grinder", "80"]]
    plan = planned(monkeypatch, "How much did the grinder cost?", csv_file("Tool list", rows))
    assert plan is not None and len(plan.statements) == 1
    assert "more than once" in plan.notes[0][0]


def test_an_arabic_file_answers_in_its_own_words(monkeypatch: Patch) -> None:
    rows = [["الأصل", "الموقع", "التكلفة"], ["رافعة شوكية", "مخزن القاهرة", "9200"]]
    file = csv_file("سجل المعدات", rows)
    plan = planned(
        monkeypatch, "Where is the forklift?", file, original="أين توجد الرافعة الشوكية؟"
    )
    assert plan is not None
    said = plan.statements[0].arabic or ""
    assert "مخزن القاهرة" in said and "9200" not in said


def test_a_total_row_above_the_header_is_a_title(monkeypatch: Patch) -> None:
    rows = [["Asset list 2026", "", ""], ["Asset", "Location", "Cost"], ["Lathe", "Giza", "10"]]
    file = csv_file("Assets", rows)
    assert "Giza" in texts(planned(monkeypatch, "Where is the lathe?", file))


@pytest.mark.parametrize(
    "rows",
    [
        [["Lathe", "10"], ["Drill", "20"]],  # no header: "10" is a value, not a name
        [["Item", "Item"], ["Lathe", "Drill"]],
        [["Item"], ["Lathe"]],
    ],
)
def test_a_table_without_a_usable_header_is_not_read(
    monkeypatch: Patch, rows: list[list[str]]
) -> None:
    assert planned(monkeypatch, "How much did the lathe cost?", csv_file("List", rows)) is None


# -- the first or last row ----------------------------------------------------------------------


def test_the_last_row_of_a_kind(monkeypatch: Patch) -> None:
    text = texts(planned(monkeypatch, "Read the final approved row.", ASSET_FILE, BUDGETS))
    assert text.startswith("North Cedar:") and "132500" in text and "Alder" not in text
    first = texts(planned(monkeypatch, "What does the first approved row say?", BUDGETS))
    assert first.startswith("Harbour Larch:")


def test_a_row_asked_for_without_its_file_is_asked_about(monkeypatch: Patch) -> None:
    plan = planned(monkeypatch, "Read the final approved row.", BUDGETS, DEPOTS)
    assert plan is not None and not plan.statements and plan.refusal is not None
    assert plan.refusal[0] == "clarification_needed"
    assert "Cost centre budgets" in plan.refusal[2][0] and "Depot budgets" in plan.refusal[2][1]


# -- totals -------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "question",
    [
        "What is the total purchase cost of all assets in the workshop assets file?",
        "Add the acquisition costs in this sheet.",
        "What do the purchase costs in the asset register add up to altogether?",
        "Sum the purchase cost column of the workshop assets spreadsheet.",
    ],
)
def test_a_total_covers_every_row(monkeypatch: Patch, question: str) -> None:
    plan = planned(monkeypatch, question, ASSET_FILE, BUDGETS)
    text = texts(plan)
    assert "USD 26,570.84 (all 4 rows)" in text
    assert plan is not None and "WA-04 | Compressor Heron" in plan.statements[0].spans[0].quote


@pytest.mark.parametrize(
    ("amounts", "said"),
    [
        (("1,234.50", "2,000"), "3,234.50"),
        (("1.234,50", "2.000,00"), "3,234.50"),
        (("١٬٢٣٤٫٥٠", "٢٬٠٠٠"), "3,234.50"),  # noqa: RUF001
        (("(1,200.00)", "2,000.00"), "800.00"),
        (("0.10", "0.20"), "0.30"),  # exact, not a binary fraction
        (("$5", "$7.25"), "USD 12.25"),
        (("0.005", "0.006"), "0.011"),
    ],
)
def test_amounts_are_added_exactly(monkeypatch: Patch, amounts: tuple[str, ...], said: str) -> None:
    plan = planned(monkeypatch, "What is the total cost in the file?", money(*amounts))
    assert f"adds up to {said} (" in texts(plan)


@pytest.mark.parametrize(
    ("amounts", "why"),
    [
        (("100", ""), "has no amount"),
        (("100", "TBC", "5"), "a cell is not one amount"),
        (("100", "5 or 6", "7"), "a cell is not one amount"),
        (("1.234", "2.345"), "ambiguous"),  # one thousand, or one and a bit
        (("1,234.50", "1.234,50"), "two ways"),
        (("USD 5", "7"), "states no currency"),
        (("5%", "7%"), "unclear unit"),
        (("12,34.5", "1.5"), "a cell is not one amount"),
    ],
)
def test_a_column_that_leaves_anything_open_has_no_total(
    monkeypatch: Patch, amounts: tuple[str, ...], why: str
) -> None:
    plan = planned(monkeypatch, "What is the total cost in the file?", money(*amounts))
    assert plan is not None and not plan.statements and plan.refusal is not None
    assert plan.refusal[0] == "verification_failed" and why in plan.refusal[2][0]


def test_currencies_are_never_added_together(monkeypatch: Patch) -> None:
    rows = [
        ["Item", "Cost", "Currency"],
        ["A1", "10", "USD"],
        ["B2", "7", "EUR"],
        ["C3", "5", "USD"],
    ]
    plan = planned(monkeypatch, "What is the total cost in the file?", csv_file("Costs", rows))
    text = texts(plan)
    assert "USD 15 (the 2 rows in USD)" in text and "EUR 7 (the 1 row in EUR)" in text
    assert "22" not in text
    assert plan is not None and "not added together" in plan.notes[0][0]


def test_a_missing_currency_is_said(monkeypatch: Patch) -> None:
    plan = planned(monkeypatch, "What is the total cost in the file?", money("10", "5"))
    assert "adds up to 15 (all 2 rows). The file names no currency." in texts(plan)


def test_the_files_own_total_row_is_not_counted_twice(monkeypatch: Patch) -> None:
    rows = [
        ["Item", "Cost"],
        ["A1", "10"],
        ["B2", "5"],
        ["Subtotal", "15"],
        ["C3", "4"],
        ["Total", "19"],
    ]
    question = "What is the total cost in the file?"
    text = texts(planned(monkeypatch, question, csv_file("Costs", rows)))
    assert "adds up to 19 (all 3 rows)" in text and "own total" not in text
    rows[-1][1] = "21"
    text = texts(planned(monkeypatch, question, csv_file("Costs", rows)))
    assert "adds up to 19" in text and "own total row says 21, which is more" in text
    rows[-1][0] = "Total (est.)"
    plan = planned(monkeypatch, question, csv_file("Costs", rows))
    assert plan is not None and plan.refusal is not None
    assert "may be a total itself" in plan.refusal[2][0]


def test_repeated_rows_are_added_as_listed_and_said(monkeypatch: Patch) -> None:
    rows = [["Item", "Cost"], ["A1", "10"], ["A1", "10"], ["B2", "5"]]
    text = texts(planned(monkeypatch, "What is the total cost in the file?", csv_file("C", rows)))
    assert "adds up to 25" in text and "1 row repeats" in text and "gives 15" in text


def test_amounts_per_unit_are_not_a_total(monkeypatch: Patch) -> None:
    question = "What is the total cost in the file?"
    plan = planned(monkeypatch, question, money("10", "5", header="Unit cost"))
    assert plan is not None and plan.refusal is not None
    assert "not parts of one total" in plan.refusal[2][0]
    rows = [["Item", "Cost", "Quantity"], ["A1", "10", "3"], ["B2", "5", "1"]]
    text = texts(planned(monkeypatch, question, csv_file("Costs", rows)))
    assert "adds up to 15" in text and "not multiplied by “Quantity”" in text


def test_rows_with_a_status_are_also_added_by_it(monkeypatch: Patch) -> None:
    question = "What is the total approved budget of the cost centres in the workbook?"
    text = texts(planned(monkeypatch, question, BUDGETS))
    assert "USD 419,200 (all 4 rows)" in text and "Approved USD 250,900 (2)" in text


@pytest.mark.parametrize(
    "question",
    [
        "What is the total cost of the assets in Cairo in the file?",  # some rows only
        "What is the total purchase cost of the insured assets in the file?",
        "What is the total cost per location in the file?",
        "What is the total number of employees?",
        "What were total sales in Q1 2026?",
    ],
)
def test_a_total_of_something_else_is_not_the_whole_column(
    monkeypatch: Patch, question: str
) -> None:
    assert planned(monkeypatch, question, ASSET_FILE, BUDGETS) is None


def test_a_total_that_two_files_could_give_is_asked_about(monkeypatch: Patch) -> None:
    other = csv_file("Tool costs", [["Tool", "Cost"], ["Lathe", "9"], ["Drill", "8"]])
    plan = planned(monkeypatch, "What is the total cost in the file?", ASSET_FILE, other)
    assert plan is not None and not plan.statements and plan.refusal is not None
    assert "Workshop assets" in plan.refusal[2][0] and "Tool costs" in plan.refusal[2][0]
    named = planned(
        monkeypatch, "What is the total cost in the tool costs file?", ASSET_FILE, other
    )
    assert "adds up to 17" in texts(named)


def test_a_table_with_a_broken_row_or_too_many_rows_has_no_total(monkeypatch: Patch) -> None:
    source, chunks = money("10", "5")
    broken = table_rows.rows_of(source.text + "\nHoist | 4 | 5", 0, len(source.text) + 14)
    assert broken is not None and broken[3] is False
    question = "What is the total cost in the file?"
    many = [["Item", "Cost"], *([f"Part {n}", "1"] for n in range(table_rows.MAX_ROWS + 1))]
    plan = planned(monkeypatch, question, csv_file("Parts", many))
    assert plan is not None and plan.refusal is not None and "too long" in plan.refusal[2][0]
    assert chunks


def test_a_long_table_is_read_across_its_passages(monkeypatch: Patch) -> None:
    rows = [["Item", "Location", "Cost"]]
    rows += [[f"Pump Teal-{n:03d}", f"Hall {n % 7}", f"{n}.25"] for n in range(1, 201)]
    source, chunks = file = csv_file("Pump list", rows)
    assert len(chunks) > 5
    total = texts(planned(monkeypatch, "What is the total cost in the file?", file))
    assert "20,150.00 (all 200 rows)" in total
    last = texts(planned(monkeypatch, "Where is the pump Teal-200?", file))
    assert "Hall 4" in last and "Teal-199" not in last
    assert source.text.count("\n") == 200


# -- before publication -------------------------------------------------------------------------


def test_a_changed_row_is_noticed_before_publication(monkeypatch: Patch) -> None:
    plan = planned(monkeypatch, "What purchase price appears beside Kestrel?", ASSET_FILE)
    assert plan is not None
    statement, source = plan.statements[0], ASSET_FILE[0]
    sentence = {"text": statement.text, "rows": statement.rows}
    row: Any = type("Row", (), {})()
    row.document_id, row.version, row.generation = source.document_id, 1, 1
    row.canonical_text, row.text_sha256 = source.text.replace("14,820.50", "14,820.51"), "0" * 64
    assert table_rows.problem(sentence, source.title, row) is not None
    row.canonical_text = source.text
    assert table_rows.problem(sentence, source.title, row) is None
    wrong = {**sentence, "text": statement.text.replace("14,820.50", "14,820.51")}
    assert table_rows.problem(wrong, source.title, row) is not None


# -- routing words ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("question", "file"),
    [
        ("Locate the forklift in our asset register.", True),
        ("What purchase price appears beside Kestrel?", True),
        ("Add the acquisition costs in this sheet.", True),
        ("Read the final approved row.", True),
        ("What is the total cost listed in the equipment file?", True),
        ("What is our total revenue in this file?", False),
        ("What were total sales in Q1 2026?", False),
        ("What is the total of all invoices in the file?", False),
        ("Where is the retry function in the code file?", False),
        ("Hello there!", False),
        ("What is the price of gold?", False),
        ("Add a friendly closing line to this email.", False),
    ],
)
def test_a_table_file_is_recognised_by_words(question: str, file: bool) -> None:
    assert table_rows.recognised(question) is file


# -- a row that a model tidied up ---------------------------------------------------------------

TABLE = ASSET_FILE[0].text
PASSAGE = {"span_text": TABLE, "prefix": ""}
LATER = {"span_text": TABLE.split("\n", 1)[1], "prefix": TABLE.split("\n", 1)[0] + "\n"}


@pytest.mark.parametrize("passage", [PASSAGE, LATER], ids=["with-header", "later-part"])
@pytest.mark.parametrize(
    ("quote", "row"),
    [
        ("Forklift Kestrel, Cairo warehouse, bay 9, USD 14,820.50", "WA-01"),
        ("Pallet scale Finch: Purchase cost 2,310.00", "WA-02"),
        ("Asset: Compressor Heron; Location: Giza workshop", "WA-04"),
    ],
)
def test_a_tidied_quote_is_bound_to_its_stored_row(
    passage: dict[str, Any], quote: str, row: str
) -> None:
    bound = table_rows.bind(quote, passage)
    assert bound is not None
    (start, end), view = bound
    line = passage["span_text"][start:end]
    assert line.startswith(row) and "\n" not in line and line in TABLE
    assert "Purchase cost: " in view


@pytest.mark.parametrize(
    "quote",
    [
        "Forklift Kestrel, Cairo warehouse, bay 9, USD 14,820.05",  # another amount
        "Forklift Kestrel, Alexandria yard",  # cells of two rows
        "Kestrel, 14,820.50",  # part of a cell
        "Forklift Kestrel",  # one cell names no fact
        "Forklift Kestrel, 14,820.50, fully insured",  # says more than the row
        "Pallet scale Finch, 2310",
    ],
)
def test_a_quote_the_row_does_not_say_is_never_made_to_fit(quote: str) -> None:
    assert table_rows.bind(quote, PASSAGE) is None


def test_a_quote_that_fits_two_rows_is_not_bound() -> None:
    twice = {
        "span_text": f"{TABLE}\nWA-09 | Forklift Kestrel | Luxor | 14,820.50 | USD",
        "prefix": "",
    }
    assert table_rows.bind("Forklift Kestrel, 14,820.50", twice) is None
    assert table_rows.bind("Forklift Kestrel, Luxor, 14,820.50", twice) is not None
