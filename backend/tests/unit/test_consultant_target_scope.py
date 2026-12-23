"""A sales target is set beside the sales only when nothing the document says about it makes it
something else (review of PR 2): an amount per month or day, a target of one region that the
sentence before or after names, a heading, or a target that was withdrawn."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest

from app.consultant import targets
from app.consultant.decide import Decision, Draft, SalesFact
from app.consultant.evidence import Item, from_passages
from app.consultant.sales_answer import SalesRead
from app.reporting.contracts import Period
from app.reporting.router import span

FIRST, LAST = date(2023, 4, 1), date(2026, 5, 31)
TODAY = date(2026, 6, 2)
Q1 = span((2025, 1), (2025, 3))
MAY = span((2025, 5), (2025, 5))
YEAR = span((2025, 1), (2025, 12))
GOOD = "The net sales target for Q1 2025 is USD 1,000,000."


READ: dict[str, str] = {}  # the whole text of the documents of one test, by their id


def passages(
    text: str, title: str = "Sales targets 2025", path: tuple[str, ...] = ()
) -> list[Item]:
    """The evidence items of one approved document, as the retrieval gives them."""

    body = f"Status: Approved\nApproval date: 2025-01-04\n\n{text}"
    passage = {
        "document_id": uuid.uuid4(), "title": title, "span_text": body, "version": 1,
        "generation": 1, "point_id": uuid.uuid4(), "char_start": 0, "char_end": len(body),
        "text_sha256": "0" * 64, "page": None, "heading_path": list(path),
    }  # fmt: skip
    READ[str(passage["document_id"])] = body
    return from_passages([passage], ["sales", "target"], start=1, now=datetime.now(UTC),
                         policy_epoch=1, policy=False)  # fmt: skip


def read_beside(items: list[Item], wanted: Period | None = Q1, sold: str = "900000",
                texts: dict[str, str] | None = None) -> tuple[Draft, SalesRead]:  # fmt: skip
    assert wanted
    draft = Draft(Decision("conditional", "facts_only"), [], [], [], [], [], [], [], [], [])
    read = SalesRead(gaps=("target",), periods=(wanted,))
    fact = SalesFact("Net sales", "e9", ar="", values={wanted.label: (Decimal(sold), "USD")})
    whole = {str(i.document_id): READ[str(i.document_id)] for i in items}
    for n, item in enumerate(items, start=1):
        item.id = f"e{n}"
    targets.compare(draft, items, [fact], read, (FIRST, LAST), TODAY, ("Corvid",),
                    whole if texts is None else texts)  # fmt: skip
    return draft, read


def compared(items: list[Item], wanted: Period | None = Q1, sold: str = "900000") -> bool:
    draft, read = read_beside(items, wanted, sold)
    assert bool(draft.calculations) == bool(read.leads) == ("target" not in read.gaps)
    return "target" not in read.gaps


# -- how often ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "The net sales target for Q1 2025 is USD 1,000,000 per month.",
        "The net sales target for Q1 2025 is USD 1,000,000 per day.",
        "The net sales target for Q1 2025 is USD 1,000,000 a month.",
        "The net sales target for Q1 2025 is USD 1,000,000 each week.",
        "The net sales target for Q1 2025 is USD 1,000,000/month.",
        "The net sales target for Q1 2025 is USD 1,000,000 monthly.",
        "The monthly net sales target for Q1 2025 is USD 1,000,000.",
        "The daily net sales target for Q1 2025 is USD 1,000,000.",
        "The average net sales target for Q1 2025 is USD 1,000,000.",
        "The net sales target for Q1 2025 is USD 1,000,000 per year.",
        "The annual net sales target for Q1 2025 is USD 1,000,000.",
        "The net sales target for Q1 2025 is USD 1,000,000 each.",
        "The net sales target for Q1 2025 is USD 1,000,000 per branch.",
        GOOD + " This is a monthly amount.",
        GOOD + " All figures are per month.",
        GOOD + " The amount applies to each month of the quarter.",
        "All amounts below are monthly.\n\n" + GOOD,
        GOOD + " Amounts are in thousands.",
        "مستهدف صافي المبيعات للربع الأول 2025 هو 1,000,000 دولار شهريا.",
        "مستهدف صافي المبيعات للربع الأول 2025 هو USD 1,000,000 في الشهر.",
        "مستهدف صافي المبيعات للربع الأول 2025 هو USD 1,000,000 لكل شهر.",
        "مستهدف صافي المبيعات اليومي للربع الأول 2025 هو USD 1,000,000.",
    ],
)
def test_an_amount_for_another_length_of_time_is_not_compared(text: str) -> None:
    assert not compared(passages(text))


@pytest.mark.parametrize(
    ("text", "wanted"),
    [
        ("The quarterly net sales target for Q1 2025 is USD 1,000,000.", Q1),
        ("The net sales target for Q1 2025 is USD 1,000,000 for the quarter.", Q1),
        ("The monthly net sales target for May 2025 is USD 1,000,000.", MAY),
        ("The annual net sales target for 2025 is USD 1,000,000.", YEAR),
        ("The net sales target for 2025 is USD 1,000,000 per year.", YEAR),
    ],
)
def test_the_same_length_of_time_is_compared(text: str, wanted: Period) -> None:
    assert compared(passages(text), wanted)


def test_a_monthly_target_is_not_multiplied() -> None:
    assert not compared(passages("The monthly net sales target for 2025 is USD 1,000,000."), YEAR)
    assert not compared(passages("The annual net sales target for 2025 is USD 4,000,000."), Q1)


# -- of what -------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        # before
        "This section covers the Gulf only. " + GOOD,
        "The following target applies to the Gulf region. " + GOOD,
        "For the Gulf region, the board agreed the following. " + GOOD,
        "This plan is for Alexandria.\n\n" + GOOD,
        "Region: Gulf\n\n" + GOOD,
        "Scope: Europe\nOwner: Finance\n\n" + GOOD,
        "Our Gulf business is growing. " + GOOD,
        # after
        GOOD + " This target applies to Europe only.",
        GOOD + " It covers wholesale customers.",
        GOOD + "\n\nThis target is limited to the European market.",
        GOOD + " Europe only.",
        GOOD + " Egypt is excluded.",
        GOOD + " It does not include online sales.",
        GOOD + " The target relates to the Desert Switch range.",
        GOOD + " It is for the Zamalek branch.",
        GOOD + " This target includes tax.",
        GOOD + " It is a gross figure.",
        # further away, but about this target
        GOOD + " Progress is reviewed monthly.\n\nThe board thanks everyone.\n\n"
        "The Q1 2025 sales target applies to the Gulf only.",
        # headings
        "# Gulf\n\n" + GOOD,
        "## Targets for Europe\n\n" + GOOD,
        # Arabic
        "يخص هذا القسم منطقة الخليج فقط. " + GOOD,
        "مستهدف صافي المبيعات للربع الأول 2025 هو USD 1,000,000. يقتصر هذا المستهدف على أوروبا.",
        "مستهدف صافي المبيعات للربع الأول 2025 هو USD 1,000,000. ينطبق المستهدف على فرع جدة.",
    ],
)
def test_a_target_of_one_part_of_the_company_is_not_compared(text: str) -> None:
    assert not compared(passages(text))


@pytest.mark.parametrize(
    ("title", "path"),
    [
        ("Gulf sales targets 2025", ()),
        ("Sales targets 2025", ("Sales targets 2025", "Europe")),
        ("Sales targets 2025", ("Regional targets", "Gulf region")),
        ("Alexandria branch plan", ()),
        ("Monthly sales targets", ()),
        ("Sales targets 2025", ("Draft targets",)),
        ("مستهدفات مبيعات الخليج", ()),
    ],
)
def test_a_title_or_heading_that_names_a_part_is_read(title: str, path: tuple[str, ...]) -> None:
    assert not compared(passages(GOOD, title, path))


# -- whether it stands -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        GOOD + " This target was withdrawn on 3 March 2025.",
        GOOD + " The target was withdrawn in April 2025.",
        GOOD + " It is no longer in force.",
        GOOD + " It has been suspended.",
        GOOD + " This target is provisional.",
        GOOD + " The target is still subject to approval.",
        GOOD + " It was later raised to USD 1,200,000.",
        GOOD + " The revised target is USD 1,200,000.",
        GOOD + "\n\nProgress is reviewed monthly.\n\nAll targets for 2025 were cancelled in June.",
        "The following target was not approved. " + GOOD,
        "مستهدف صافي المبيعات للربع الأول 2025 هو USD 1,000,000. تم سحب هذا المستهدف.",
        "مستهدف صافي المبيعات للربع الأول 2025 هو USD 1,000,000. تم إلغاء المستهدف في أبريل 2025.",
    ],
)
def test_a_target_that_does_not_stand_is_not_compared(text: str) -> None:
    assert not compared(passages(text))


def test_a_withdrawal_in_another_document_is_read() -> None:
    memo = passages("The Q1 2025 net sales target was withdrawn.", "Board memo")
    assert compared(passages(GOOD))
    assert not compared([*passages(GOOD), *memo])


# -- genuine targets of the whole company ------------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        GOOD,
        "The board approved the following target. " + GOOD,
        GOOD + " This target applies to the whole company.",
        GOOD + " It covers all regions.",
        GOOD + " It was approved by the board on 4 January 2025.",
        GOOD + " Progress is reviewed monthly.",
        GOOD + " Progress against the target is reported to the board every month.",
        GOOD + " The sales team is responsible for meeting this target.",
        GOOD + " This is higher than the USD 900,000 sold in Q1 2024.",
        # other targets, each with its own amount or its own name
        GOOD + " The net sales target for Q1 2025 in the Gulf is USD 400,000.",
        GOOD + "\nThe net sales target for Q2 2025 is USD 1,100,000.",
        GOOD + " The Q2 2025 target was withdrawn.",
        GOOD + " The Gulf target is still a draft.",
        GOOD + "\n\nThe marketing budget for 2025 is USD 90,000 per month.",
        GOOD + "\n\nThe Gulf office opened in March 2024.",
        "Scope: company-wide\n\n" + GOOD,
        "The net sales target of Corvid for Q1 2025 is USD 1,000,000.",
        "# Sales targets\n\n" + GOOD,
        "مستهدف صافي المبيعات للربع الأول 2025 هو USD 1,000,000.",
        "مستهدف صافي المبيعات للربع الأول 2025 هو USD 1,000,000. اعتمد مجلس الإدارة هذا المستهدف.",
        "مستهدف صافي المبيعات للربع الأول 2025 هو USD 1,000,000. ينطبق هذا المستهدف على الشركة كلها.",
    ],
)
def test_a_target_of_the_whole_company_is_still_compared(text: str) -> None:
    assert compared(passages(text))


@pytest.mark.parametrize(
    ("title", "path"),
    [
        ("Corvid annual plan 2025", ()),
        ("Board resolution 12", ("Board resolution 12", "Sales targets")),
        ("sales-targets-2025.pdf", ("1. Financial targets", "Company")),
        ("مستهدفات المبيعات 2025", ()),
    ],
)
def test_ordinary_titles_and_headings_change_nothing(title: str, path: tuple[str, ...]) -> None:
    assert compared(passages(GOOD, title, path))
