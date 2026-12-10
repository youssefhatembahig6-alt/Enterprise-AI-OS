"""What sales data covers, and plain total questions answered over that coverage.

Live 2026-12-08: "Sales of 2026" and "Total sales" were refused ("can't report 2026
yet") because the planner asked for the whole of 2026 and the data ends 30 September.
An ordinary question about a year is now answered for the part of the year the data
covers, labelled as partial with its exact dates; only an explicit request for complete
full-year actuals is refused (with the covered part offered). "Total sales" with no
date is the total over every day the data covers for the caller.

The coverage cutoff is the earlier of today and the last day the data holds in full
(``reporting.store.dataset_info``: the reference pack's date, moved on only by uploaded
periods with verified coverage that the caller may read).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, timedelta

from app.reporting.contracts import Period
from app.reporting.router import day_period, span

_YEAR = re.compile(r"(?<!\d)((?:19|20)\d{2})(?!\d)")
# Words a plain total question may use besides one year. Anything else (a product, a
# region, "by month", "compare", "last") leaves the question to the planner.
_PLAIN_WORDS = frozenset(
    [
        "what",
        "whats",
        "what's",
        "is",
        "are",
        "was",
        "were",
        "the",
        "a",
        "total",
        "totals",
        "overall",
        "all",
        "time",
        "sales",
        "sale",
        "revenue",
        "revenues",
        "net",
        "fulfilled",
        "of",
        "in",
        "for",
        "during",
        "year",
        "our",
        "company",
        "niletech",
        "niletech's",
        "show",
        "me",
        "give",
        "please",
        "tell",
        "how",
        "much",
        "did",
        "we",
        "sell",
        "sold",
        "make",
        "made",
        "to",
        "date",
        "available",
        "calendar",
        "actual",
        "actuals",
        "full",
        "whole",
        "entire",
        "complete",
        "figure",
        "figures",
        "amount",
        "number",
        "value",
        "so",
        "far",
        "ever",
    ]
)
_ARABIC_WORDS = frozenset(
    [
        "ما",
        "هي",
        "هو",
        "كم",
        "كانت",
        "كان",
        "بلغت",
        "إجمالي",
        "اجمالي",
        "مجموع",
        "المبيعات",
        "مبيعات",
        "في",
        "عام",
        "لعام",
        "سنة",
        "لسنة",
        "العام",
        "السنة",
        "الكامل",
        "الكاملة",
        "كامل",
        "كاملة",
        "الشركة",
        "كل",
    ]
)
_SALES = re.compile(r"\b(?:sales?|revenues?|sell|sold|actuals)\b|مبيعات|المبيعات", re.I)
# "full-year 2026 actuals", "the complete 2026", "whole year": complete actuals asked for.
_FULL_YEAR = re.compile(
    r"\b(?:full|whole|entire|complete)[\s-]*(?:calendar\s+|fiscal\s+)?(?:year|(?:19|20)\d{2})\b"
    r"|\bfull[\s-]*year\b|\bactuals\b|\bcomplete\s+(?:sales|figures)\b"
    r"|العام\s+الكامل|السنة\s+الكاملة|كامل\s+(?:عام|العام|سنة|السنة)",
    re.I,
)


# No year: only an explicit total of everything ("Total sales", "overall revenue").
_ALL_TIME = re.compile(
    r"\b(?:total|totals|overall|all\s+time|to\s+date|so\s+far|ever)\b|إجمالي|اجمالي|مجموع", re.I
)


@dataclass(frozen=True, slots=True)
class TotalAsk:
    """A plain company sales total: of one year, or (``year`` None) of all the data."""

    year: int | None
    full_year: bool  # complete full-year actuals were asked for explicitly


def asks_full_year(question: str) -> bool:
    return _FULL_YEAR.search(question) is not None


def read_total_ask(question: str) -> TotalAsk | None:
    """``question`` as a plain total, or None when it asks for anything more."""

    text = " ".join(question.split()).strip()
    if not text or not _SALES.search(text):
        return None
    years = sorted({int(y) for y in _YEAR.findall(text)})
    if len(years) > 1:
        return None
    rest = _YEAR.sub(" ", text).lower()
    words = re.findall(r"[\w'؀-ۿ]+", rest.replace("-", " "))
    if not words or any(w not in _PLAIN_WORDS and w not in _ARABIC_WORDS for w in words):
        return None
    if "year" in words and not years:
        return None  # "sales this year" / "total sales for the year": which year is unsaid
    if not years and not _ALL_TIME.search(rest):
        return None  # "What were our sales?" asks which period, not every day of the data
    return TotalAsk(years[0] if years else None, asks_full_year(text))


def cutoff(reference: date, today: date) -> date:
    """The last day a report may include: complete data, and never a day after today."""

    return min(reference, today)


@dataclass(frozen=True, slots=True)
class Coverage:
    """The days of an asked period the data covers, and the asked days it does not."""

    asked: Period
    covered: Period | None
    uncovered: tuple[Period, ...]

    @property
    def partial(self) -> bool:
        return self.covered is not None and bool(self.uncovered)


def year_period(year: int) -> Period:
    found = span((year, 1), (year, 12))
    assert found is not None  # noqa: S101 - years come from a four-digit match
    return found


def span_of_years(first_year: int, last_year: int) -> Period:
    found = span((first_year, 1), (last_year, 12))
    assert found is not None  # noqa: S101 - years come from planned whole-year periods
    return found


def cover(asked: Period, first: date | None, last: date) -> Coverage:
    """Split ``asked`` at the data's first day and at the cutoff ``last``."""

    start = max(asked.start, first) if first else asked.start
    end = min(asked.end, last)
    if start > end:
        return Coverage(asked, None, (asked,))
    uncovered: list[Period] = []
    if start > asked.start:
        uncovered.append(day_period(asked.start, start - timedelta(days=1)))
    if end < asked.end:
        uncovered.append(day_period(end + timedelta(days=1), asked.end))
    return Coverage(asked, day_period(start, end), tuple(uncovered))


def all_data(first: date, last: date) -> Period | None:
    """Every day the data covers, by its usual name."""

    return day_period(first, last) if first <= last else None


def _day(value: date, year: bool = True) -> str:
    return f"{value.day} {value:%B}" + (f" {value.year}" if year else "")


def full_year_message(year: int, covered: Period | None, last: date) -> tuple[str, str]:
    """The refusal for complete full-year actuals that the data does not hold, offering the
    verified partial total of the covered days."""

    if covered is None:
        english = (
            f"Full-year {year} actuals are not available: the sales data has no verified "
            f"days in {year} (data is complete through {_day(last)})."
        )
        arabic = (
            f"أرقام عام {year} الكاملة غير متاحة: لا توجد أيام موثقة في {year} "
            f"(البيانات مكتملة حتى {_day(last)})."
        )
        return english, arabic
    english = (
        f"Full-year {year} actuals are not available yet: verified sales data covers "
        f"{_day(covered.start, False)} to {_day(covered.end)}, and data after "
        f"{_day(last)} is unavailable. I can give the verified partial total for "
        f"{_day(covered.start, False)} to {_day(covered.end)}: ask “Sales of {year}”."
    )
    arabic = (
        f"أرقام عام {year} الكاملة غير متاحة بعد: البيانات الموثقة تغطي من "
        f"{_day(covered.start, False)} إلى {_day(covered.end)}، والبيانات بعد "
        f"{_day(last)} غير متاحة. يمكنني إعطاء الإجمالي الجزئي الموثق لهذه الفترة: "
        f"اسأل “مبيعات {year}”."
    )
    return english, arabic


def full_years_message(
    first_year: int, last_year: int, covered: Period | None, last: date
) -> tuple[str, str]:
    """The refusal for complete full-year actuals over a range of years the data holds
    only in part, offering the verified partial figures by year."""

    years = f"{first_year} to {last_year}"
    years_ar = f"{first_year} إلى {last_year}"
    if covered is None:
        english = (
            f"Full-year actuals for {years} are not available: the sales data has no "
            f"verified days in those years (data is complete through {_day(last)})."
        )
        arabic = (
            f"الأرقام الكاملة للأعوام من {years_ar} غير متاحة: لا توجد أيام موثقة في "
            f"هذه الأعوام (البيانات مكتملة حتى {_day(last)})."
        )
        return english, arabic
    english = (
        f"Full-year actuals for {years} are not available: verified sales data covers "
        f"{_day(covered.start)} to {_day(covered.end)}, so not every year is complete. "
        f"I can give the verified figures by year, with each partial year named: ask "
        f"“How did yearly sales change from {years}?”."
    )
    arabic = (
        f"الأرقام الكاملة للأعوام من {years_ar} غير متاحة: البيانات الموثقة تغطي من "
        f"{_day(covered.start)} إلى {_day(covered.end)}، فليست كل الأعوام مكتملة. "
        f"يمكنني إعطاء الأرقام الموثقة لكل عام مع تسمية الأعوام الجزئية: "
        f"اسأل “كيف تغيرت المبيعات السنوية من {years_ar}؟”."
    )
    return english, arabic


def uncovered_message(asked: Period, first: date | None, last: date) -> tuple[str, str]:
    """No verified day of the asked period: unavailable, which is not the same as zero."""

    since = f"from {_day(first)} " if first else ""
    english = (
        f"Sales data for {asked.label} is unavailable: the verified data covers {since}"
        f"through {_day(last)}. This is not a zero-sales result; no figure is reported."
    )
    arabic = (
        f"بيانات المبيعات لفترة {asked.label} غير متاحة: البيانات الموثقة تغطي "
        f"{('من ' + _day(first) + ' ') if first else ''}حتى {_day(last)}. "
        "هذه ليست نتيجة مبيعات صفرية؛ لا يوجد رقم."
    )
    return english, arabic
