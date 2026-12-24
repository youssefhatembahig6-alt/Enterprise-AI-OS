"""The periods a sales question names: comparison endpoints, range totals and single periods.

"Did sales grow from Q1 to Q2 2026" compares two quarters; "what did we sell from Q1 to Q2
2026" is one total of six months. The words decide, never the audit's own sentences: every
case here uses other periods and other wording than the live questions.
"""

from __future__ import annotations

import time

import pytest

from app.reporting.router import extract_periods


def labels(question: str) -> list[str]:
    return [p.label for p in extract_periods(question)]


COMPARED = [
    ("Did sales grow from Q1 2026 to Q2 2026?", ["Q1 2026", "Q2 2026"]),
    ("Did revenue climb from Q3 2024 to Q4 2024?", ["Q3 2024", "Q4 2024"]),
    ("Did revenue rise from the first quarter to the second quarter of 2025?", ["Q1 2025", "Q2 2025"]),
    ("Have orders fallen from March 2025 to April 2025?", ["March 2025", "April 2025"]),
    ("Did net sales decline from May to June 2025?", ["May 2025", "June 2025"]),
    ("Our turnover dropped from Q2 to Q3 2025, by how much?", ["Q2 2025", "Q3 2025"]),
    ("Did sales go up from January 2026 to February 2026?", ["January 2026", "February 2026"]),
    ("Did sales improve between Q1 2025 and Q2 2025?", ["Q1 2025", "Q2 2025"]),
    ("Sales growth between Q3 and Q4 2025", ["Q3 2025", "Q4 2025"]),
    ("Did sales rise from December to January 2026?", ["December 2025", "January 2026"]),
    ("Has revenue changed from Q4 to Q1 2026?", ["Q4 2025", "Q1 2026"]),
    ("Did sales grow from H1 2025 to H2 2025?", ["January to June 2025", "July to December 2025"]),
    ("Compare May with June 2026.", ["May 2026", "June 2026"]),
    ("Compare March 2025 with April.", ["March 2025", "April 2025"]),
    ("How does July compare with August 2025?", ["July 2025", "August 2025"]),
    ("Were sales higher in May than in June 2025?", ["May 2025", "June 2025"]),
    ("Q1 against Q3 2025", ["Q1 2025", "Q3 2025"]),
    ("هل ارتفعت المبيعات من الربع الأول إلى الربع الثاني من عام ٢٠٢٦؟", ["Q1 2026", "Q2 2026"]),
    ("هل انخفضت المبيعات من مارس إلى أبريل من عام 2025؟", ["March 2025", "April 2025"]),
]  # fmt: skip

TOTALS = [
    ("How much did we sell between January and March 2026 combined?", ["Q1 2026"]),
    ("Total sales from Q1 2026 to Q2 2026", ["January to June 2026"]),
    ("What did we sell from the first quarter to the third quarter of 2025?", ["January to September 2025"]),
    ("Revenue from May 2025 to July", ["May to July 2025"]),
    ("Net sales from November to February 2026", ["November 2025 to February 2026"]),
    ("Sales between April and June 2025 in total", ["Q2 2025"]),
    ("كم بلغت المبيعات من يناير إلى مارس 2026؟", ["Q1 2026"]),
]  # fmt: skip

# Near misses: a word of change that does not make the range two endpoints.
STILL_ONE = [
    ("Show the monthly change from January 2026 to June 2026", ["January to June 2026"]),
    ("How did sales grow month by month from January to June 2025?", ["January to June 2025"]),
    ("Sales trend from January to June 2026", ["January to June 2026"]),
    ("Why did our sales increase in August 2026?", ["August 2026"]),
    ("Sales in Q2 2026", ["Q2 2026"]),
    ("Our growth plan needs the total from Q1 2025 to Q3 2025", ["January to September 2025"]),
]


@pytest.mark.parametrize(("question", "wanted"), COMPARED)
def test_a_change_from_one_period_to_another_names_two_periods(
    question: str, wanted: list[str]
) -> None:
    assert labels(question) == wanted


@pytest.mark.parametrize(("question", "wanted"), TOTALS)
def test_a_total_over_a_range_stays_one_period(question: str, wanted: list[str]) -> None:
    assert labels(question) == wanted


@pytest.mark.parametrize(("question", "wanted"), STILL_ONE)
def test_near_misses_keep_their_one_period(question: str, wanted: list[str]) -> None:
    assert labels(question) == wanted


@pytest.mark.parametrize(
    "text",
    ["grow from " * 800, "from Q1 to " * 700, "May with " * 900, "between Q1 and " * 500],
)
def test_long_input_is_read_in_linear_time(text: str) -> None:
    started = time.perf_counter()
    extract_periods(text)
    assert time.perf_counter() - started < 2
