"""Plan PR 8, review of d215558: which column a question means. A column that has the name wins
over one that only means something like it, the order of the columns never matters, and where
several still fit the employee is asked. Every case is read as CSV and as Excel, with the
columns in several orders; nothing calls a model."""

from __future__ import annotations

import itertools
import random
import re
from collections.abc import Sequence

import pytest

from app.documents import checked
from tests.unit.table_support import csv_file, excel, planned

Patch = pytest.MonkeyPatch
ROWS = (("Lamp", 3), ("Desk", 100))
ROWS_AR = (("مصباح", 3), ("مكتب", 100))
WORDS = {"Location": "Giza", "Address": "Nile Street", "Site": "Yard 4", "Owner": "Mona"}


def orders(head: Sequence[str]) -> list[tuple[str, ...]]:
    """The columns as given and reversed, and up to six more orders, with the name of the row
    in different places."""

    every = list(itertools.permutations(head))
    some = random.Random(len(head)).sample(every, min(6, len(every)))
    return list(dict.fromkeys([tuple(head), tuple(reversed(head)), *some]))


def cell(header: str, at: int, times: int) -> str:
    word = WORDS.get(header)
    return f"{word} {times}" if word else str((at + 2) * times)


def answers(
    monkeypatch: Patch,
    head: Sequence[str],
    question: str,
    original: str | None = None,
    few: bool = False,
) -> str:
    """What is said, the same for each order of the columns and for both kinds of file: the
    names of the columns with their values, "ask: " and the columns to choose from, or "-".
    ``few``: only as given, as CSV."""

    names = ROWS_AR if original else ROWS
    amounts = {h: n for n, h in enumerate(sorted(head[1:]))}
    out = set()
    for order in orders(head)[: 1 if few else None]:
        rows = [
            [name if h == head[0] else cell(h, amounts[h], times) for h in order]
            for name, times in names
        ]
        table = [list(order), *rows]
        made = [csv_file("Spend", table)]
        made += [] if few else [excel("Spend", {"Sheet1": table})]
        for file in made:
            plan = planned(monkeypatch, question, file, original=original)
            out.add(said(plan, head, amounts))
    assert len(out) == 1, out
    return out.pop()


def said(plan: checked.Plan | None, head: Sequence[str], amounts: dict[str, int]) -> str:
    if plan is None:
        return "-"
    if plan.refusal is not None:
        code, why, (english, arabic) = plan.refusal
        if (code, why) != ("clarification_needed", "several_columns"):
            return f"refused: {why}"
        assert not plan.statements and "Ask again" in english
        named, named_ar = re.findall("“(.+?)”", english), re.findall("«(.+?)»", arabic)
        assert [n.strip("\u2066\u2069") for n in named_ar] == named
        return "ask: " + " | ".join(n for n in named if n != "Spend")
    (statement,) = plan.statements
    found = []
    for h in sorted(head[1:]):
        value = cell(h, amounts[h], 3)
        if f"{h}: {value}" in statement.text:
            found.append(h)
        if f"“{h}” in “Spend”" in statement.text:
            assert f" {(amounts[h] + 2) * 103} (all 2 rows)" in statement.text.replace("USD ", "")
            found.append(f"sum of {h}")
    assert found, statement.text
    return " + ".join(found)


def row(word: str) -> str:
    return f"What is the {word} of the Lamp?"


def total(word: str) -> str:
    return f"What is the total {word} in the file?"


# The columns beside "Item", what is asked for, and the answer for one row and for the sum.
CASES: list[tuple[str, ...]] = [
    # the name of the column, whatever stands before it
    ("Price, Cost", "cost", "Cost", "sum of Cost"),
    ("Price, Cost", "price", "Price", "sum of Price"),
    ("Price, Cost, Amount, Value", "cost", "Cost", "sum of Cost"),
    ("Price, Cost, Amount, Value", "price", "Price", "sum of Price"),
    ("Price, Cost, Amount, Value", "amount", "Amount", "sum of Amount"),
    ("Price, Cost, Amount, Value", "value", "Value", "sum of Value"),
    ("Cost, Purchase cost", "cost", "Cost", "sum of Cost"),
    ("Cost, Purchase cost", "purchase cost", "Purchase cost", "sum of Purchase cost"),
    ("Price, Selling price", "price", "Price", "sum of Price"),
    ("Price, Selling price", "selling price", "Selling price", "sum of Selling price"),
    ("Price, Selling price", "sale price", "Selling price", "sum of Selling price"),
    ("Price, Unit price, Qty", "price", "Price", "sum of Price"),
    ("Price, Unit price, Qty", "unit price", "Unit price", "refused: column_not_added"),
    ("Cost, Total cost", "cost", "Cost", "sum of Total cost"),
    ("Fee, Price", "fee", "Fee", "sum of Fee"),
    ("Price (USD), Cost (USD)", "cost", "Cost (USD)", "sum of Cost (USD)"),
    ("unit_price, cost, selling_price", "cost", "cost", "sum of cost"),
    ("unit_price, cost, selling_price", "selling price", "selling_price", "sum of selling_price"),
    ("UnitPrice, SellingPrice, Cost", "selling price", "SellingPrice", "sum of SellingPrice"),
    ("Price/unit, Cost", "cost", "Cost", "sum of Cost"),
    # a word that is in one name only
    ("Selling price, Purchase cost", "cost", "Purchase cost", "sum of Purchase cost"),
    ("Selling price, Purchase cost", "price", "Selling price", "sum of Selling price"),
    ("Selling price, Purchase cost", "purchase price", "Purchase cost", "sum of Purchase cost"),
    ("Unit price, Amount, Qty", "price", "Unit price", "sum of Amount"),
    ("Unit price, Amount, Qty", "amount", "Amount", "sum of Amount"),
    ("Unit price, Cost, Qty", "cost", "Cost", "sum of Cost"),
    ("Cost price, Selling price", "cost", "Cost price", "sum of Cost price"),
    ("Cost price, Selling price", "selling price", "Selling price", "sum of Selling price"),
    ("Unit cost, Total cost", "cost", "ask: Total cost | Unit cost", "sum of Total cost"),
    # one column that can be meant
    ("Price", "cost", "Price", "sum of Price"),
    ("Cost", "price", "Cost", "sum of Cost"),
    ("Amount", "cost", "Amount", "sum of Amount"),
    ("Purchase cost, Qty", "price", "Purchase cost", "sum of Purchase cost"),
    ("Price, Qty", "cost", "Price", "sum of Price"),
    ("Actual cost, Approved budget", "price", "Actual cost", "sum of Actual cost"),
    ("Price, Cost %", "cost", *["ask: Cost % | Price"] * 2),
    ("Unit price, Qty", "cost", "Unit price", "refused: column_not_added"),
    # several that can be meant
    ("Price, Amount", "cost", "ask: Amount | Price", "ask: Amount | Price"),
    ("Price, Value", "amount", "ask: Price | Value", "ask: Price | Value"),
    ("Price, Shipping cost", "cost", "ask: Price | Shipping cost", "ask: Price | Shipping cost"),
    (
        "Purchase price, Selling price",
        "price",
        "ask: Purchase price | Selling price",
        "ask: Purchase price | Selling price",
    ),
    (
        "Approved amount, Requested amount",
        "amount",
        "ask: Approved amount | Requested amount",
        "ask: Approved amount | Requested amount",
    ),
    ("Price (USD), Price (EGP)", "price", *["ask: Price (EGP) | Price (USD)"] * 2),
    ("Budget 2025, Budget 2026", "budget", *["ask: Budget 2025 | Budget 2026"] * 2),
    ("Price, Qty, Total", "cost", "ask: Price | Total", "ask: Price | Total"),
    ("Cost, VAT, Total", "cost", "Cost", "ask: Cost | Total"),
    ("Expense, Price", "cost", "Expense", "sum of Expense"),
    ("Expense, Actual cost", "cost", *["ask: Actual cost | Expense"] * 2),
    # a measure the file does not have
    ("Price, Cost", "selling price", "-", "-"),
    ("Price, Cost", "purchase price", "-", "-"),
    ("Price, Cost", "unit price", "-", "-"),
    ("Price, Cost", "shipping cost", "-", "-"),
    ("Selling price, Qty", "cost", "ask: Selling price", "ask: Selling price"),
    ("Selling price, Qty", "purchase cost", "-", "-"),
    ("Qty, Location", "cost", "-", "-"),
    # a name with its unit, or with what tells it apart
    ("Price (USD), Price (EGP)", "price in USD", "Price (USD)", "sum of Price (USD)"),
    (
        "Price (retail), Price (wholesale)",
        "wholesale price",
        "Price (wholesale)",
        "sum of Price (wholesale)",
    ),
    (
        "Price (selling), Price (purchase)",
        "selling price",
        "Price (selling)",
        "sum of Price (selling)",
    ),
    (
        "Price (selling), Price (purchase)",
        "price",
        *["ask: Price (purchase) | Price (selling)"] * 2,
    ),
    # an amount of its own is not the cost of the thing
    ("Shipping cost, Qty", "cost", *["ask: Shipping cost"] * 2),
    ("Shipping cost, Qty", "shipping cost", "Shipping cost", "sum of Shipping cost"),
    ("Cost incl. VAT, Qty", "cost", "Cost incl. VAT", "sum of Cost incl. VAT"),
    # one amount for each unit is not added up, and nothing else is passed off as it
    ("unit_price, Qty", "price", "unit_price", "refused: column_not_added"),
    ("Price each, Price", "price", "Price", "sum of Price"),
    ("Cost per item, Cost", "cost", "Cost", "sum of Cost"),
    ("Unit cost, Selling price", "cost", "Unit cost", *["ask: Selling price | Unit cost"] * 1),
    ("Unit cost, Amount, Total", "cost", "Unit cost", "ask: Amount | Total"),
    ("Price, Units", "unit price", "-", "-"),
    ("Price, Purchase date, Cost", "purchase price", "-", "-"),
    ("Budget 2025, Budget 2026", "budget for 2026", "Budget 2026", "sum of Budget 2026"),
]


@pytest.mark.parametrize(("columns", "word", "one", "every"), CASES)
def test_the_column_that_is_meant(
    monkeypatch: Patch, columns: str, word: str, one: str, every: str
) -> None:
    head = ["Item", *columns.split(", ")]
    assert answers(monkeypatch, head, row(word)) == one
    assert answers(monkeypatch, head, total(word)) == every


# The same in Arabic: the file, the question and its English form.
CASES_AR: list[tuple[str, str, str, str, str]] = [
    ("السعر, التكلفة", "تكلفة", "cost", "التكلفة", "sum of التكلفة"),
    ("السعر, التكلفة", "سعر", "price", "السعر", "sum of السعر"),
    ("السعر, التكلفة, المبلغ", "مبلغ", "amount", "المبلغ", "sum of المبلغ"),
    ("سعر البيع, تكلفة الشراء", "سعر بيع", "selling price", "سعر البيع", "sum of سعر البيع"),
    ("سعر البيع, تكلفة الشراء", "تكلفة", "cost", "تكلفة الشراء", "sum of تكلفة الشراء"),
    (
        "سعر البيع, تكلفة الشراء",
        "سعر شراء",
        "purchase price",
        "تكلفة الشراء",
        "sum of تكلفة الشراء",
    ),
    ("سعر الوحدة, المبلغ, الكمية", "سعر", "price", "سعر الوحدة", "sum of المبلغ"),
    ("السعر", "تكلفة", "cost", "السعر", "sum of السعر"),
    ("السعر, المبلغ", "تكلفة", "cost", "ask: السعر | المبلغ", "ask: السعر | المبلغ"),
    (
        "سعر البيع, سعر الشراء",
        "سعر",
        "price",
        "ask: سعر البيع | سعر الشراء",
        "ask: سعر البيع | سعر الشراء",
    ),
    ("السعر, التكلفة", "سعر بيع", "selling price", "-", "-"),
]


@pytest.mark.parametrize(("columns", "word", "english", "one", "every"), CASES_AR)
def test_the_column_that_is_meant_in_arabic(
    monkeypatch: Patch, columns: str, word: str, english: str, one: str, every: str
) -> None:
    head = ["الصنف", *columns.split(", ")]
    assert answers(monkeypatch, head, row(english), f"ما {word} المصباح؟") == one
    first, _, rest = word.partition(" ")
    asked = f"ما إجمالي ال{first}{' ال' + rest if rest else ''} في الملف؟"
    asked = asked if not rest else f"ما إجمالي {first} ال{rest} في الملف؟"
    assert answers(monkeypatch, head, total(english), asked) == every


def test_an_english_question_reads_an_arabic_file(monkeypatch: Patch) -> None:
    table = [["الصنف", "السعر", "التكلفة"], ["Lamp", "6", "9"], ["Desk", "7", "8"]]
    for order in itertools.permutations(range(3)):
        rows = [[r[i] for i in order] for r in table]
        for made in (csv_file("المشتريات", rows), excel("المشتريات", {"ورقة": rows})):
            for word, value in (("cost", "التكلفة: 9"), ("price", "السعر: 6")):
                plan = planned(monkeypatch, row(word), made)
                assert plan is not None and value in plan.statements[0].text


@pytest.mark.parametrize(
    ("columns", "question", "said"),
    [
        ("Price, Cost", "How much did the Lamp cost?", "Cost"),
        ("Price, Cost", "How much did we pay for the Lamp?", "Cost"),
        ("Price, Cost", "What are the price and the cost of the Lamp?", "Cost + Price"),
        ("Price, Cost", "How much is the Lamp?", "ask: Cost | Price"),
        ("Price, Qty", "How much is the Lamp?", "Price"),
        ("Selling price, Qty", "How much does the Lamp cost?", "Selling price"),
        ("Purchase cost, Selling price", "How much was the Lamp sold for?", "Selling price"),
        ("Purchase cost, Selling price", "How much was the Lamp bought for?", "Purchase cost"),
        (
            "Purchase price, Selling price",
            "What are the purchase and selling prices of the Lamp?",
            "Purchase price + Selling price",
        ),
        ("Purchase price, Selling price", "How much is the Lamp?", None),
        ("Unit price, Price", "What is the price per unit of the Lamp?", "Unit price"),
        ("Price, Cost, Location", "Where is the Lamp and what does it cost?", "Cost + Location"),
        ("Location, Address", "What is the address of the Lamp?", "Address"),
        ("Location, Address", "What is the location of the Lamp?", "Location"),
        ("Location, Address", "Where is the Lamp?", "ask: Address | Location"),
        ("Location, Cost", "Where is the Lamp?", "Location"),
        ("Qty, Unit price", "What quantity of the Lamp is in the file?", "Qty"),
        ("Price, Unit price", "What is the cost per item of the Lamp?", "Unit price"),
        (
            "Purchase price, Cost",
            "What are the purchase price and the cost of the Lamp?",
            "Cost + Purchase price",
        ),
        ("Price, Cost, Total", "What does the Total column say for the Lamp?", "Total"),
        ("Price, Amount", "What are the price and the cost of the Lamp?", "ask: Amount | Price"),
        ("Price, Qty", "What is the cost price of the Lamp?", "ask: Price"),
        ("Price, Qty", "What price did we pay for the Lamp?", "Price"),
        ("Purchase price, Selling price", "What is the cost price of the Lamp?", None),
        # not understood in full: nothing to ask back about
        ("Price, Amount", "What is the cost of the Chair?", "-"),
        ("Price, Amount", "What is the insured cost of the Lamp?", "-"),
    ],
)
def test_other_ways_to_ask_for_a_row(
    monkeypatch: Patch, columns: str, question: str, said: str | None
) -> None:
    got = answers(monkeypatch, ["Item", *columns.split(", ")], question)
    assert got == (said or "ask: Purchase price | Selling price")


def test_the_sum_of_a_column_that_is_named(monkeypatch: Patch) -> None:
    head = ["Item", "Cost", "Total cost"]
    for question, want in (
        ("What is the total cost in the file?", "sum of Total cost"),
        ("What is the sum of the cost column in the file?", "sum of Cost"),
        ("Add up the costs in the file.", "sum of Cost"),
    ):
        assert answers(monkeypatch, head, question) == want


def test_a_row_is_called_by_the_name_it_was_found_by(monkeypatch: Patch) -> None:
    table = [["Supplier", "Item", "Cost"], ["Acme", "Lamp", "5"], ["Beta", "Desk", "7"]]
    for order in itertools.permutations(range(3)):
        rows = [[r[i] for i in order] for r in table]
        plan = planned(monkeypatch, row("cost"), csv_file("Spend", rows))
        assert plan is not None and "Lamp" in plan.statements[0].text.split(":")[0]
        plan = planned(monkeypatch, "What is the cost for Beta?", csv_file("Spend", rows))
        assert plan is not None and "Beta" in plan.statements[0].text.split(":")[0]


def test_what_is_asked_back(monkeypatch: Patch) -> None:
    rows = [["Item", "Amount", "Price"], ["Lamp", "5", "9"]]
    plan = planned(monkeypatch, row("cost"), csv_file("Spend", rows))
    assert plan is not None and plan.refusal is not None
    english, arabic = plan.refusal[2]
    assert english == (
        "Which column of “Spend” do you mean, “Amount” or “Price”? Ask again with the name of"
        " the column."
    )
    assert "5" not in english and "9" not in english
    assert (
        arabic.startswith("أي عمود في «Spend» تقصد") and "اسأل مرة أخرى مع ذكر اسم العمود" in arabic
    )


def test_a_file_that_has_the_name_answers_beside_one_that_does_not(monkeypatch: Patch) -> None:
    clear = csv_file("Costs", [["Item", "Price", "Cost"], ["Lamp", "4", "6"]])
    open_ = csv_file("Amounts", [["Item", "Price", "Amount"], ["Lamp", "3", "8"]])
    for files in ((clear, open_), (open_, clear)):
        plan = planned(monkeypatch, row("cost"), *files)
        assert plan is not None and [s.text for s in plan.statements] == [
            "Lamp: Cost: 6 (“Costs”)."
        ]
        # a sum is for one file
        plan = planned(monkeypatch, total("cost"), *files)
        assert plan is not None and plan.refusal is not None
        assert plan.refusal[1] == "several_files"
        assert "“Costs”" in plan.refusal[2][0] and "“Amounts”" in plan.refusal[2][0]


@pytest.mark.parametrize(
    ("name", "question", "want"),
    [
        ("Unit heater", "What is the price of the unit heater?", "Price"),
        ("Unit heater", "What is the unit price of the heater?", "Unit price"),
        ("Unit heater", "What is the unit price of the unit heater?", "Unit price"),
        ("Value Street sign", "What is the price of the Value Street sign?", "Price"),
        ("وحدة التدفئة", "ما سعر وحدة التدفئة؟", "السعر"),
        ("وحدة التدفئة", "ما سعر الوحدة لوحدة التدفئة؟", "سعر الوحدة"),
    ],
)
def test_a_word_of_the_rows_name_names_no_column(
    monkeypatch: Patch, name: str, question: str, want: str
) -> None:
    arabic = want in ("السعر", "سعر الوحدة")
    head = ["الصنف", "السعر", "سعر الوحدة"] if arabic else ["Item", "Price", "Unit price"]
    table = [head, [name, "40", "8"], ["Lamp", "30", "7"]]
    value = "40" if want in ("Price", "السعر") else "8"
    for order in itertools.permutations(range(3)):
        rows = [[r[i] for i in order] for r in table]
        for made in (csv_file("Spend", rows), excel("Spend", {"Sheet1": rows})):
            plan = planned(monkeypatch, question, made)
            assert plan is not None and f": {want}: {value} (" in plan.statements[0].text


def test_each_column_that_is_offered_can_be_asked_for(monkeypatch: Patch) -> None:
    offered = 0
    for columns, word, *_ in CASES:
        head = ["Item", *columns.split(", ")]
        for ask, form in ((row, "{}"), (total, "sum of {}")):
            got = answers(monkeypatch, head, ask(word), few=True)
            for name in got.removeprefix("ask: ").split(" | ") if "ask: " in got else ():
                if name == "Total":
                    question = f"What is the sum of the {name} column in the file?"
                    question = question if ask is total else f"Show the {name} column for the Lamp."
                elif "%" in name:
                    continue  # a share is not read by these rules
                else:
                    question = (
                        ask(name)
                        if ask is row
                        else f"What is the sum of the {name} column in the file?"
                    )
                want = {form.format(name), "refused: column_not_added"}
                assert answers(monkeypatch, head, question, few=True) in want, (question, head)
                offered += 1
    assert offered > 40


def test_several_sheets_of_one_file(monkeypatch: Patch) -> None:
    open_ = [["Item", "Price", "Amount"], ["Lamp", "4", "6"]]
    for sheets in (
        {"North": [["Item", "Cost"], ["Lamp", "9"]], "South": open_},
        {"South": open_, "North": [["Item", "Cost"], ["Lamp", "9"]]},
    ):
        # A sum of one sheet only would leave the other out without a word.
        plan = planned(monkeypatch, total("cost"), excel("Spend", sheets))
        assert plan is not None and not plan.statements and plan.refusal is not None
        assert plan.refusal[1] == "several_columns" and "“Amount” or “Price”" in plan.refusal[2][0]


def test_a_rows_own_total_is_read_and_not_added_up(monkeypatch: Patch) -> None:
    question = "What is the total cost of the Lamp?"
    head = ["Item", "Unit cost", "Total cost", "Qty"]
    assert answers(monkeypatch, head, question) == "Total cost"
    assert answers(monkeypatch, ["Item", "Cost", "Qty"], question) == "-"
    twice = [head, ["Lamp", "2", "4", "2"], ["Lamp", "3", "9", "3"], ["Desk", "1", "1", "1"]]
    assert planned(monkeypatch, question, csv_file("Spend", twice)) is None


@pytest.mark.parametrize(
    ("title", "question", "want"),
    [
        ("Tool costs", "What is the price of the Lamp in the tool costs file?", "Price: 6"),
        (
            "Tool costs",
            "What is the total price in the tool costs file?",
            "“Price” in “Tool costs” adds up to 13",
        ),
        ("Tool costs", "What is the cost of the Lamp in the tool costs file?", "Cost: 9"),
        ("Tool costs", "What is the price of the Lamp in Tool costs?", "Price: 6"),
        ("Costs", "What is the total price in the costs file?", "“Price” in “Costs” adds up to 13"),
        ("Costs", "What is the total cost in the costs file?", "“Cost” in “Costs” adds up to 17"),
        (
            "Costs",
            "What is the sum of the cost column in the file?",
            "“Cost” in “Costs” adds up to 17",
        ),
        ("Unit price list", "What is the cost of the Lamp in the unit price list?", "Cost: 9"),
        ("Office spend", "ما سعر المصباح في ملف Office spend؟", "السعر: 6"),
        (
            "Office spend",
            "ما إجمالي السعر في ملف Office spend؟",
            "“السعر” in “Office spend” adds up to 13",
        ),
        (
            "Office spend",
            "ما إجمالي التكلفة في ملف Office spend؟",
            "“التكلفة” in “Office spend” adds up to 17",
        ),
    ],
)
def test_the_name_of_the_file_names_no_column(
    monkeypatch: Patch, title: str, question: str, want: str
) -> None:
    arabic = title == "Office spend"
    head = ["الصنف", "السعر", "التكلفة"] if arabic else ["Item", "Price", "Cost"]
    names = ("مصباح", "مكتب") if arabic else ("Lamp", "Desk")
    table = [head, [names[0], "6", "9"], [names[1], "7", "8"]]
    for order in itertools.permutations(range(3)):
        rows = [[r[i] for i in order] for r in table]
        for made in (csv_file(title, rows), excel(title, {"Sheet1": rows})):
            text = "What is asked?" if arabic else question
            plan = planned(monkeypatch, text, made, original=question if arabic else None)
            assert plan is not None and plan.statements, plan
            said_ = plan.statements[0].text.replace(", sheet “Sheet1”", "")
            assert want in said_ and "; " not in said_
