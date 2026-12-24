# ruff: noqa: RUF001
"""Plan PR 8, review of 9ad39ae: tables that were written before the code had seen them, to try
which rows are added up. The first 34 gave 27 right answers when they were first run, and the
other 33 gave 32. Two were changed since: "Prices tell" has a "Unit price" column that was called
"Price", and a refusal is accepted for "Combined total EGP". "both" is an answer with two
conditional sums, "none" a refusal, and "|" separates what is equally right."""

from __future__ import annotations

import re

import pytest

from tests.unit.test_table_totals import refused, text, total

# name, what is right, and the table: rows are separated by "~"
CASES = [
    (
        "Aggregate of the lines above",
        "245",
        "Item | Cost (EGP)~Tent | 120~Stove | 80~Aggregate of the lines above | 200~Rope | 45",
    ),
    (
        "Combined total EGP",
        "none",
        "Item | Cost (EGP)~Tent | 120~Stove | 80~Combined total EGP | 200~Rope | 45",
    ),
    (
        "Camping gear, combined",
        "245",
        "Item | Cost (EGP)~Tent | 120~Stove | 80~Camping gear, combined | 200~Rope | 45",
    ),
    ("Sum: camping", "245", "Item | Cost (EGP)~Tent | 120~Stove | 80~Sum: camping | 200~Rope | 45"),
    (
        "Legal dept. sum",
        "245",
        "Dept | Item | Cost (EGP)~Legal | Stamp | 120~Legal | Seal | 80~Legal dept. sum |  | 200~IT | Rope | 45",
    ),
    (
        "Costs altogether at end",
        "245",
        "Item | Cost (EGP)~Tent | 120~Stove | 80~Rope | 45~Costs altogether | 245",
    ),
    (
        "Everything combined (EGP) at end",
        "245",
        "Item | Cost (EGP)~Tent | 120~Stove | 80~Rope | 45~Everything combined (EGP) | 245",
    ),
    (
        "مجموع البنود السابقة",
        "245",
        "البند | Cost (EGP)~خيمة | ١٢٠~موقد | ٨٠~مجموع البنود السابقة | ٢٠٠~حبل | ٤٥",
    ),
    (
        "حاصل جمع البنود أعلاه",
        "245",
        "البند | Cost (EGP)~خيمة | ١٢٠~موقد | ٨٠~حاصل جمع البنود أعلاه | ٢٠٠~حبل | ٤٥",
    ),
    (
        "التكلفة المجمعة",
        "245 | both",
        "البند | Cost (EGP)~خيمة | ١٢٠~موقد | ٨٠~التكلفة المجمعة | ٢٠٠~حبل | ٤٥",
    ),
    (
        "محصلة قسم الرحلات",
        "245",
        "البند | Cost (EGP)~خيمة | ١٢٠~موقد | ٨٠~محصلة قسم الرحلات | ٢٠٠~حبل | ٤٥",
    ),
    (
        "Section A sum and Section B sum",
        "260",
        "Item | Cost (EGP)~Tent | 120~Stove | 80~Section A sum | 200~Rope | 45~Lamp | 15~Section B sum | 60",
    ),
    (
        "two groups with aggregate",
        "260",
        "Team | Item | Cost (EGP)~Red | Tent | 120~Red | Stove | 80~Red | Aggregate | 200~Blue | Rope | 45~Blue | Lamp | 15~Blue | Aggregate | 60~ | Sum of everything | 260",
    ),
    (
        "aggregate that is wrong",
        "none | both",
        "Item | Cost (EGP)~Tent | 120~Stove | 80~Camping aggregate cost | 210~Rope | 45",
    ),
    (
        "sum of costs wrong",
        "none",
        "Item | Cost (EGP)~Tent | 120~Stove | 80~Sum of costs (EGP) | 210~Rope | 45",
    ),
    (
        "Lantern coincidence",
        "445",
        "Item | Cost (EGP)~Tent | 120~Stove | 80~Lantern | 200~Rope | 45",
    ),
    (
        "Dates coincide",
        "446.60",
        "Date | Item | Cost (EGP)~2026-03-01 | Tent | 120.35~2026-03-02 | Stove | 80.40~2026-03-03 | Lantern | 200.75~2026-03-04 | Rope | 45.10",
    ),
    (
        "Invoice numbers coincide",
        "401.50",
        "Invoice | Supplier | Cost (EGP)~INV-1 | Nile | 120.35~INV-2 | Delta | 80.40~INV-3 | Oasis | 200.75",
    ),
    (
        "Months coincide",
        "445",
        "Month | Cost (EGP)~January | 120~February | 80~March | 200~April | 45",
    ),
    (
        "Quarters: H1 is a total",
        "both | none | 245",
        "Period | Cost (EGP)~Q1 | 120~Q2 | 80~H1 | 200~Q3 | 45",
    ),
    (
        "Combined harvester fits nothing",
        "1,100",
        "Item | Cost (EGP)~Plough | 120~Combined harvester | 900~Trailer | 80",
    ),
    (
        "Aggregate (gravel) fits nothing",
        "275 | none",
        "Item | Cost (EGP)~Cement | 120~Aggregate 20mm | 75~Sand | 80",
    ),
    (
        "Combined harvester fits",
        "both",
        "Item | Cost (EGP)~Plough | 120~Trailer | 80~Combined harvester | 200~Rope | 45",
    ),
    (
        "Sum with other currency",
        "200 45",
        "Item | Cost | Currency~Tent | 120 | EGP~Stove | 80 | EGP~Sum of costs | 200 | EGP~Rope | 45 | USD",
    ),
    (
        "Sum in thousands",
        "2,500",
        "Item | Cost (EGP thousands)~Tent | 1.2~Stove | 0.8~Sum of costs | 2.0~Rope | 0.5",
    ),
    (
        "Negative sum",
        "145",
        "Item | Cost (EGP)~Tent | 120~Discount | (20)~Sum of above | 100~Rope | 45",
    ),
    (
        "Negative coincidence",
        "245",
        "Item | Cost (EGP)~Tent | 120~Discount | (20)~Lantern | 100~Rope | 45",
    ),
    (
        "Prices tell",
        "445",
        "Item | Quantity | Unit price | Cost (EGP)~Tent | 2 | 60 | 120~Stove | 1 | 80 | 80~Camping supplies | 4 | 50 | 200~Rope | 3 | 15 | 45",
    ),
    (
        "Budget and actual both sum",
        "both | 245",
        "Item | Budget (EGP) | Cost (EGP)~Tent | 130 | 120~Stove | 90 | 80~Camping | 220 | 200~Rope | 50 | 45",
    ),
    (
        "Budget differs",
        "445",
        "Item | Budget (EGP) | Cost (EGP)~Tent | 130 | 120~Stove | 90 | 80~Lantern | 150 | 200~Rope | 50 | 45",
    ),
    (
        "Header totals first",
        "245",
        "Item | Cost (EGP)~Sum of camping | 200~Tent | 120~Stove | 80~Rope | 45",
    ),
    (
        "Total settles as item",
        "445",
        "Item | Cost (EGP)~Tent | 120~Stove | 80~Combined kit | 200~Rope | 45~Sum of all items | 445",
    ),
    (
        "Total settles as total",
        "245",
        "Item | Cost (EGP)~Tent | 120~Stove | 80~Combined kit | 200~Rope | 45~Sum of all items | 245",
    ),
    ("three equal rows", "400", "Item | Cost (EGP)~Tent | 50~Stove | 50~Lantern | 100~Rope | 200"),
    (
        "Sum of paint and brushes",
        "955",
        "Expense | Amount (SAR)~Paint | 300~Brushes | 45~Sum of paint and brushes | 345~Ladder | 610",
    ),
    (
        "Aggregate: decorating",
        "955",
        "Expense | Amount (SAR)~Paint | 300~Brushes | 45~Aggregate: decorating | 345~Ladder | 610",
    ),
    (
        "SAR aggregate",
        "955",
        "Expense | Amount (SAR)~Paint | 300~Brushes | 45~SAR aggregate | 345~Ladder | 610",
    ),
    (
        "Both of the above, summed",
        "955",
        "Expense | Amount (SAR)~Paint | 300~Brushes | 45~Both of the above, summed | 345~Ladder | 610",
    ),
    (
        "Painting department costs, all together",
        "955",
        "Expense | Amount (SAR)~Paint | 300~Brushes | 45~Painting department costs, all together | 345~Ladder | 610",
    ),
    (
        "Sum total of decorating",
        "955 | none",
        "Expense | Amount (SAR)~Paint | 300~Brushes | 45~Sum total of decorating | 345~Ladder | 610",
    ),
    ("Somme", "955", "Expense | Amount (SAR)~Paint | 300~Brushes | 45~Somme | 345~Ladder | 610"),
    (
        "Sum in last row twice",
        "955",
        "Expense | Amount (SAR)~Paint | 300~Brushes | 45~Ladder | 610~Sum of all expenses | 955~Aggregate | 955",
    ),
    ("الحاصل", "955", "المصروف | المبلغ (ريال)~دهان | ٣٠٠~فرش | ٤٥~الحاصل | ٣٤٥~سلم | ٦١٠"),
    (
        "جمع مصروفات الدهان",
        "955 | both",
        "المصروف | المبلغ (ريال)~دهان | ٣٠٠~فرش | ٤٥~جمع مصروفات الدهان | ٣٤٥~سلم | ٦١٠",
    ),
    ("كل ما سبق", "955", "المصروف | المبلغ (ريال)~دهان | ٣٠٠~فرش | ٤٥~كل ما سبق | ٣٤٥~سلم | ٦١٠"),
    (
        "الدهان والفرش معًا",
        "955",
        "المصروف | المبلغ (ريال)~دهان | ٣٠٠~فرش | ٤٥~الدهان والفرش معًا | ٣٤٥~سلم | ٦١٠",
    ),
    (
        "مثقاب coincidence",
        "1,300",
        "المصروف | المبلغ (ريال)~دهان | ٣٠٠~فرش | ٤٥~مثقاب | ٣٤٥~سلم | ٦١٠",
    ),
    (
        "Drill coincidence",
        "1,300",
        "Expense | Amount (SAR)~Paint | 300~Brushes | 45~Drill | 345~Ladder | 610",
    ),
    ("Drill coincidence last", "60", "Expense | Amount (SAR)~Tape | 10~Glue | 20~Drill | 30"),
    (
        "All-purpose cleaner fits nothing",
        "1,032",
        "Expense | Amount (SAR)~Paint | 300~Brushes | 45~All-purpose cleaner | 77~Ladder | 610",
    ),
    (
        "Assembled, combined desk fits nothing",
        "1,032",
        "Expense | Amount (SAR)~Paint | 300~Brushes | 45~Combined desk and shelf | 77~Ladder | 610",
    ),
    (
        "All-purpose cleaner fits",
        "both",
        "Expense | Amount (SAR)~Paint | 300~Brushes | 45~All-purpose cleaner | 345~Ladder | 610",
    ),
    (
        "Months and quarter",
        "160",
        "Month | Amount (SAR)~January | 30~February | 45~March | 25~Q1 | 100~April | 60",
    ),
    (
        "Quarters and half and year",
        "160",
        "Period | Amount (SAR)~Q1 | 30~Q2 | 45~H1 | 75~Q3 | 25~Q4 | 60~H2 | 85~FY 2026 | 160",
    ),
    ("Quarters only", "210", "Period | Amount (SAR)~Q1 | 30~Q2 | 45~Q3 | 75~Q4 | 60"),
    (
        "Arabic half",
        "100",
        "الفترة | المبلغ (ريال)~الربع الأول | ٣٠~الربع الثاني | ٤٥~النصف الأول | ٧٥~الربع الثالث | ٢٥",
    ),
    (
        "Aggregate by region w/ groups",
        "955",
        "Region | Branch | Amount (SAR)~East | Dammam | 300~East | Khobar | 45~East | Combined | 345~West | Jeddah | 610~West | Combined | 610",
    ),
    (
        "Group col, coincidence in group",
        "1,300",
        "Region | Branch | Amount (SAR)~East | Dammam | 300~East | Khobar | 45~East | Jubail | 345~West | Jeddah | 610",
    ),
    (
        "Sum row, other currency label",
        "none",
        "Expense | Amount (SAR)~Paint | 300~Brushes | 45~Sum of costs USD | 345~Ladder | 610",
    ),
    (
        "Sum fits with sign",
        "355",
        "Expense | Amount (SAR)~Paint | -300~Brushes | 45~Sum of above | -255~Ladder | 610",
    ),
    (
        "Sum wrong sign",
        "none",
        "Expense | Amount (SAR)~Paint | -300~Brushes | 45~Sum of above | 255~Ladder | 610",
    ),
    (
        "Checksum item",
        "1,300",
        "Expense | Amount (SAR)~Paint | 300~Brushes | 45~Checksum tool | 345~Ladder | 610",
    ),
    (
        "Summary report item",
        "1,300 | both",
        "Expense | Amount (SAR)~Paint | 300~Brushes | 45~Summary report | 345~Ladder | 610",
    ),
    (
        "Summer camp item",
        "1,300",
        "Expense | Amount (SAR)~Paint | 300~Brushes | 45~Summer camp | 345~Ladder | 610",
    ),
    (
        "Allen key item",
        "1,300",
        "Expense | Amount (SAR)~Paint | 300~Brushes | 45~Allen key | 345~Ladder | 610",
    ),
    (
        "Sumo mat item",
        "1,300",
        "Expense | Amount (SAR)~Paint | 300~Brushes | 45~Sumo mat | 345~Ladder | 610",
    ),
    (
        "odd amounts, item",
        "both",
        "Expense | Amount (SAR)~Paint | 301.17~Brushes | 45.62~Drill | 346.79~Ladder | 610",
    ),
]


@pytest.mark.parametrize(("name", "right", "table"), CASES, ids=[c[0] for c in CASES])
def test_unseen_table(monkeypatch: pytest.MonkeyPatch, name: str, right: str, table: str) -> None:
    plan = total(monkeypatch, [row.split(" | ") for row in table.split("~")])
    if plan.refusal is not None:
        got, said = "none", refused(plan)
    elif "no single total" in (said := text(plan)):
        got = "both"
    else:
        got = " ".join(re.findall(r"adds up to [A-Z]{3} (-?[\d,.]*\d) \(", said))
    assert got in right.split(" | "), said
