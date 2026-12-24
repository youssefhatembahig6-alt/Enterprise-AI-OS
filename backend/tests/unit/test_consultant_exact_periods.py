"""A date that no calendar holds is never read as "no date" or as the longer period around it
(review of PR 2): impossible days, months, quarters and halves, in English, Arabic and numbers,
beside the real, yearless and undated questions that must keep their meaning."""

from __future__ import annotations

import time
from datetime import date

import pytest

from app.consultant import sales
from app.consultant.calendar_rules import impossible
from app.consultant.understand import read_frame
from app.reporting import analysis as an

VOCAB = an.vocab_from(
    [("region", "GULF"), ("region", "EUROPE"), ("country", "EG"), ("product", "Desert Switch 24"),
     ("product", "Q7 Relay"), ("tier", "Hardware")],
    ["Palm Trading (AC-201)"],
)  # fmt: skip
FIRST, LAST = date(2023, 4, 1), date(2026, 5, 31)


def reading(question: str) -> sales.Reading:
    frame = read_frame(question, None, company="Corvid")
    return sales.read(
        frame.question, frame.operation, frame.also, frame.gaps, VOCAB, FIRST, LAST, ("Corvid",)
    )


def periods(question: str) -> list[tuple[str, str]]:
    found = reading(question)
    assert found.requests, (question, found.gaps)
    return [(p.start.isoformat(), p.end.isoformat()) for p in found.requests[0].periods]


@pytest.mark.parametrize(
    "question",
    [
        # reported in the review
        "What were sales on 31 June 2025?",
        "What were sales on 2025-02-30?",
        "What were sales on February 29 2025?",
        "What were sales in Q5 2025?",
        "ما هي المبيعات في 31 يونيو 2025؟",
        # days that the month does not have
        "What were our sales on 31 November 2024?",
        "How much did we sell on April 31st, 2025?",
        "How much did we sell on the 30th of February 2024?",
        "What was revenue on 0 March 2025?",
        "What was revenue on 32 January 2025?",
        "Total turnover for Sept 31 2024",
        "What were sales on 31 June?",
        "What were sales on June 31?",
        # leap years
        "What were sales on 29 February 2023?",
        "What were sales on 29 Feb 2026?",
        "What were sales on 2026-02-29?",
        # numbers
        "What were sales on 2025-13-01?",
        "What were sales on 2025-00-10?",
        "What were sales in 2025-13?",
        "What were sales in 13/2025?",
        "What were sales on 31/06/2025?",
        "What were sales on 02/30/2025?",
        "What were sales on 31-04-2025?",
        "What were sales on 2025/02/30?",
        "What were sales on 2025.02.30?",
        "What were sales on 31.6.2025?",
        # quarters, halves and months that a year does not have
        "What were sales in Q0 2025?",
        "What were sales in 2024 Q7?",
        "What were sales in Q6-2024?",
        "What were sales in Q5?",
        "Q9 sales?",
        "What were sales in 5Q 2025?",
        "What were sales in quarter 5 of 2025?",
        "What were sales in the fifth quarter of 2025?",
        "What were sales in the 6th quarter of 2024?",
        "What were sales in FY2025 Q5?",
        "What were sales in H3 2025?",
        "What were sales in the third half of 2025?",
        "What were sales in month 13 of 2025?",
        "What were sales in the 13th month of 2025?",
        # one end of a range, a limit or one side of a comparison
        "What were sales from 1 June 2025 to 31 June 2025?",
        "What were sales from 1 to 31 June 2025?",
        "What were sales between 25 February and 30 February 2025?",
        "What were sales from 2025-02-01 to 2025-02-30?",
        "What were total sales up to 31 April 2025?",
        "What were sales since 31 September 2025?",
        "Compare sales in Q1 2025 with Q5 2025.",
        "Did sales grow from Q4 2025 to Q5 2025?",
        "Did sales rise on June 31, 2025?",
        # an order of customers, products or regions
        "Who were our top three customers on 31 November 2025?",
        "Which product sold best in Q6 2025?",
        "Rank our regions by sales for 2025-04-31.",
        "What were Gulf sales in Q5 2025?",
        # Arabic
        "ما هي المبيعات في ٣١ يونيو ٢٠٢٥؟",
        "ما هي المبيعات في 30 فبراير 2025؟",
        "كم بلغت المبيعات في 29 فبراير من عام 2025؟",
        "ما هي المبيعات في 31 حزيران 2025؟",
        "ما هي المبيعات في الربع الخامس من عام 2025؟",
        "ما هي المبيعات في الربع 6 من 2025؟",
        "ما هي المبيعات في النصف الثالث من 2025؟",
        "ما هي المبيعات في الشهر الثالث عشر من 2025؟",
        "ما هي المبيعات في 2025-02-30؟",
        "قارن مبيعات الربع الأول 2025 بالربع الخامس 2025",
        "من هم أكبر ثلاثة عملاء في 31 نوفمبر 2025؟",
    ],
)
def test_an_impossible_date_gives_no_request(question: str) -> None:
    found = reading(question)
    assert found.requests == () and "periods" in found.gaps


@pytest.mark.parametrize(
    "question",
    [
        # real days, but not a stretch that can be read
        "What were sales from 30 June 2025 to 1 June 2025?",
        "What were sales since 5 March?",
        # numbers beside a month that say neither a day nor a year for certain
        "What were sales in June 205?",
        "What were sales in June 25?",
        "What were sales in 06/2025?",
        "What were sales on 05/06/2025?",
        "What were sales on 30-06-2025?",
        "What were sales on 2025.06.30?",
        "What were sales in 20255?",
        "Who were our top 3 customers in June 205?",
    ],
)
def test_a_date_that_is_not_certain_is_not_replaced_by_a_longer_one(question: str) -> None:
    found = reading(question)
    assert found.requests == () and found.gaps & {"periods", "sales_scope"}


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        ("What were sales on 30 June 2025?", [("2025-06-30", "2025-06-30")]),
        ("What were sales on 2025-02-28?", [("2025-02-28", "2025-02-28")]),
        ("What were sales on February 29 2024?", [("2024-02-29", "2024-02-29")]),
        ("What were sales on 2024-02-29?", [("2024-02-29", "2024-02-29")]),
        ("What were sales on 31 December 2025?", [("2025-12-31", "2025-12-31")]),
        ("What were sales in Q4 2025?", [("2025-10-01", "2025-12-31")]),
        ("What were sales in Q12025?", [("2025-01-01", "2025-03-31")]),
        ("What were sales in the fourth quarter of 2025?", [("2025-10-01", "2025-12-31")]),
        ("What were sales in H2 2025?", [("2025-07-01", "2025-12-31")]),
        ("What were sales in February 2025?", [("2025-02-01", "2025-02-28")]),
        ("What were sales in 2025?", [("2025-01-01", "2025-12-31")]),
        ("What were sales from 1 June 2025 to 30 June 2025?", [("2025-06-01", "2025-06-30")]),
        ("What were sales from 5 May 2025 to 9 June 2025?", [("2025-05-05", "2025-06-09")]),
        ("What were total sales up to 30 April 2025?", [("2023-04-01", "2025-04-30")]),
        ("What were sales since January 2026?", [("2026-01-01", "2026-05-31")]),
        ("Compare sales in Q1 2025 with Q1 2026.",
         [("2025-01-01", "2025-03-31"), ("2026-01-01", "2026-03-31")]),
        ("Compare April with May 2026.",
         [("2026-04-01", "2026-04-30"), ("2026-05-01", "2026-05-31")]),
        # no year: the latest that the data covers
        ("What were sales in March?", [("2026-03-01", "2026-03-31")]),
        ("What were sales in Q1?", [("2026-01-01", "2026-03-31")]),
        ("What were sales on 5 March?", [("2026-03-05", "2026-03-05")]),
        ("What were sales on June 15?", [("2025-06-15", "2025-06-15")]),
        ("What were sales from 3 to 17 March?", [("2026-03-03", "2026-03-17")]),
        ("What were sales on 29 February?", [("2024-02-29", "2024-02-29")]),
        ("How much did we sell between January and March combined?",
         [("2026-01-01", "2026-03-31")]),
        # after the data: said later, with the days that it covers
        ("What were sales in Q1 2030?", [("2030-01-01", "2030-03-31")]),
        # no date at all: everything
        ("What is our total revenue?", []),
        ("Who are our top 5 customers?", []),
        ("Rank our 31 largest customers by revenue", []),
        ("Which customer bought the most Desert Switch 24?", []),
        ("What are the sales of the Q7 Relay?", []),
        ("What were sales of the Q7 Relay in Q4 2025?", [("2025-10-01", "2025-12-31")]),
        ("Top 12 products by sales in 2025", [("2025-01-01", "2025-12-31")]),
        ("Which 30 customers bought most in June 2025?", [("2025-06-01", "2025-06-30")]),
        ("ما هي المبيعات في 30 يونيو 2025؟", [("2025-06-30", "2025-06-30")]),
        ("ما هي المبيعات في ٣٠ يونيو ٢٠٢٥؟", [("2025-06-30", "2025-06-30")]),
        ("ما هي المبيعات في الربع الرابع من عام 2025؟", [("2025-10-01", "2025-12-31")]),
        ("ما هو إجمالي المبيعات؟", []),
        ("من هم أكبر خمسة عملاء حسب المبيعات؟", []),
    ],
)  # fmt: skip
def test_real_yearless_and_undated_questions_keep_their_days(
    question: str, expected: list[tuple[str, str]]
) -> None:
    assert periods(question) == expected


def test_a_leap_day_without_a_year_is_not_moved_to_another_day() -> None:
    frame = read_frame("What were sales on 29 February?", None, company="Corvid")
    # No February of these days has 29 days.
    found = sales.read(
        frame.question, frame.operation, frame.also, frame.gaps, VOCAB,
        date(2024, 7, 1), date(2026, 5, 31), ("Corvid",),
    )  # fmt: skip
    assert found.requests == () and "periods" in found.gaps


# -- wordings that the rules were not written from ------------------------------------------------


@pytest.mark.parametrize(
    "question",
    [
        "Sales on 2025/02/30",
        "Sales on 30/02/2025",
        "What did we sell on Feb 30th, 2025?",
        "Net sales for Q0 2025",
        "Sales in 2025-Q5",
        "Sales in 2025Q6",
        "Sales in Q 7 of 2025",
        "Sales for week 54 of 2025",
        "Sales on the 32nd of May 2025",
        "Sales from 31 June to 5 July 2025",
        "Sales from Q1 to Q5 2025",
        "Compare Q4 2025 and Q5 2025",
        "Compare sales in June 2025 with sales on 31 June 2025",
        "Sales in 13/2025",
        "Sales in the 13th month of 2025",
        "Sales since 31 April 2025",
        "Sales until 30 February 2025",
        "Top 5 customers in Q5 2025",
        "Sales in the Gulf in H3 2025",
        "Sales on 31.06.2025",
        "Sales on 2025-13-01",
        "Sales by region on 29/02/2025",
        "Which customers bought most in the fifth quarter of 2025?",
        "Sales between 1 June 2025 and 31 June 2025",
        "Sales on September thirty-first 2025",
        "Sales in Smarch 2025",
        "كم بلغت المبيعات في 30 فبراير 2025؟",
        "مبيعات ٣١ يونيو ٢٠٢٥",
        "ما مبيعات الربع السادس 2025؟",
        "ما مبيعات الشهر الثالث عشر 2025؟",
        "المبيعات من 1 يونيو إلى 31 يونيو 2025",
        "ما مبيعات النصف الثالث من 2025؟",
        "قارن الربع الرابع 2025 والربع الخامس 2025",
        "أعلى 5 عملاء في 31 نيسان 2025",
        "ما هي المبيعات في ٣٠/٠٢/٢٠٢٥؟",
        "Sales figures for the 31st of September 2025 please",
        "How were our sales on Feb 30?",
        "Give me revenue for 29.02.2025",
        "Revenue for 2025-06-31",
        "Net sales on 45 May 2025",
        "What did we sell on 2025-11-31?",
        "What were our sales on the 31st of April?",
        "What were total sales between Q3 2025 and Q5 2025?",
        "What was revenue in quarter five of 2025?",
        "How did 2025 Q5 sales compare with 2025 Q4?",
        "Sales for Q 5 2025",
        "Sales in the 5th quarter 2025",
        "Sales in H4 2024",
        "Sales in 2025-H3",
        "Sales in the 14th month of 2025",
        "Sales in 2025/13",
        "Sales in 00/2025",
        "Sales on 1/32/2025",
        "Sales on 32.1.2025",
        "Which customers bought most between 1 February 2025 and 29 February 2025?",
        "Net sales by region for 31 June 2025",
        "Were sales on 30 June 2025 higher than on 31 June 2025?",
        "What share of 2025 sales came from the Gulf on 31 November 2025?",
        "Sales until February 30, 2026",
        "Sales before 31 June 2025",
        "Sales in February 29-30, 2024",
        "How much did we sell on June 31 last year?",
        "What were sales on the 0th of June 2025?",
        "كم بعنا في 31 أبريل 2025؟",
        "كم بعنا يوم 30/02/2025؟",
        "المبيعات في الربع السابع من سنة 2024",
        "قارن بين 31 سبتمبر 2025 و30 سبتمبر 2025",
        "ما إجمالي الإيرادات للربع الخامس 2025؟",
        "ما هي المبيعات في الشهر 14 من عام 2025؟",
        "ما مبيعات 29 شباط 2025؟",
        "المبيعات حتى ٣١ نوفمبر ٢٠٢٥",
        "ما هي المبيعات في الربع الـ5 من 2025؟",  # noqa: RUF001
        "من أفضل عميل في الربع التاسع 2025؟",
        "المبيعات من 1 إلى 31 يونيو 2025",
        "ما هي مبيعات النصف الثالث لعام 2025؟",
        "ما هي المبيعات في 0 مايو 2025؟",
        "كم بلغت المبيعات في الربع صفر من 2025؟",
    ],
)
def test_other_wordings_of_an_impossible_date(question: str) -> None:
    found = reading(question)
    assert found.requests == () and found.gaps & {"periods", "sales_scope"}


@pytest.mark.parametrize(
    ("question", "days"),
    [
        ("What were sales on the 30th of June 2025?", ("2025-06-30", "2025-06-30")),
        ("Sales on Feb 28, 2025", ("2025-02-28", "2025-02-28")),
        ("Sales from 28 February 2024 to 1 March 2024", ("2024-02-28", "2024-03-01")),
        ("Sales in the first half of 2025", ("2025-01-01", "2025-06-30")),
        ("Sales in 2025 Q3", ("2025-07-01", "2025-09-30")),
        ("What were sales in May?", ("2026-05-01", "2026-05-31")),
        ("How many orders did we get in April 2026?", ("2026-04-01", "2026-04-30")),
        ("Top 10 customers in May 2026", ("2026-05-01", "2026-05-31")),
        ("Who were our 40 biggest customers in June 2025?", ("2025-06-01", "2025-06-30")),
        ("Sales on 31 May 2026", ("2026-05-31", "2026-05-31")),
        ("Sales on 1 January 2026", ("2026-01-01", "2026-01-01")),
        ("What were sales on March 5th?", ("2026-03-05", "2026-03-05")),
        ("كم بعنا في مايو 2026؟", ("2026-05-01", "2026-05-31")),
        ("ما هي المبيعات للربع الأول 2025؟", ("2025-01-01", "2025-03-31")),
        ("المبيعات في 28 فبراير 2025", ("2025-02-28", "2025-02-28")),
        ("المبيعات في 29 فبراير 2024", ("2024-02-29", "2024-02-29")),
        ("المبيعات من 1 إلى 30 يونيو 2025", ("2025-06-01", "2025-06-30")),
        ("ما هي مبيعات النصف الثاني لعام 2025؟", ("2025-07-01", "2025-12-31")),
        ("من هم أفضل 5 عملاء في 2025؟", ("2025-01-01", "2025-12-31")),
    ],
)
def test_other_wordings_of_a_real_date(question: str, days: tuple[str, str]) -> None:
    assert periods(question) == [days]


def test_a_product_a_count_or_a_record_number_is_no_date() -> None:
    for text in (
        "Which 5 customers bought the Q5 Switch in 2025?", "Order 2025-0042 sales",
        "Our 12 quarterly reviews of 2025 sales", "Sales of model 2025-13B",
        "What about invoice INV-2025-99?", "We sold 45 units in May 2025",
        "The 5th quarter in a row of growth", "Compare 2024-25 with 2025-26",
        "Is this the 3rd half-price sale in 2025?", "24/7 support sales in 2025",
    ):  # fmt: skip
        assert impossible(text) == (), text


def test_long_and_hostile_dates_are_read_quickly() -> None:
    started = time.monotonic()
    for part in ("31 june ", "q5 ", "1 ", "2025-", "the ", "\u0627\u0644\u0631\u0628\u0639 "):
        impossible(part * 1500)
    assert time.monotonic() - started < 2
