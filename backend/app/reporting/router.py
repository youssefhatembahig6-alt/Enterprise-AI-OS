"""Rule-based request routing and period extraction.

The specification routes simple requests by rules and uses the model only when rules
are unsure. The report *intent* (period, statuses, date basis, currency) is always
derived here from the question and the tenant profile, never from model output, so a
model cannot widen or shift what is reported.

Outcomes:
* ``sales_report`` with a trusted intent;
* ``clarify`` when no single supported period is named;
* ``unsupported`` when the request asks for a different definition or grain
  (statuses other than the profile's, invoice/payment basis, breakdowns, other
  currencies, forecasts);
* ``ask_model`` when a period is present but the topic words are unrecognised.

Comparisons, averages, stated amounts, half years and years are understood only in the fixed
questions of ``app.reporting.asked``; in free words they are unsupported or clarified here.
"""

from __future__ import annotations

import calendar
import re
import unicodedata
from collections.abc import Container
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Literal

from app.reporting.asked import A_YEAR_EARLIER, Claim, Form, read_fixed
from app.reporting.contracts import Period, ReportProfile, SalesReportIntent

RouteKind = Literal["sales_report", "clarify", "unsupported", "ask_model"]

_MONTHS = {name.lower(): i for i, name in enumerate(calendar.month_name) if name}
_MONTHS.update({name.lower(): i for i, name in enumerate(calendar.month_abbr) if name})
_MONTH_RE = "|".join(sorted(_MONTHS, key=len, reverse=True))
_ORDINAL_Q = {
    "first": 1,
    "1st": 1,
    "second": 2,
    "2nd": 2,
    "third": 3,
    "3rd": 3,
    "fourth": 4,
    "4th": 4,
    "last": 4,  # only with "of <year>": "the last quarter of 2026"
    "final": 4,
}

_QUARTER_PATTERNS = (
    re.compile(r"\bq\s?([1-4])\s*(?:of\s+)?(?:fy\s*)?(\d{4})\b", re.I),
    re.compile(r"\b(\d{4})\s*[-/ ]?\s*q([1-4])\b", re.I),
    re.compile(
        r"\b(first|1st|second|2nd|third|3rd|fourth|4th)\s+quarters?\s+(?:of\s+)?(\d{4})\b", re.I
    ),
    re.compile(r"\b(last|final)\s+quarter\s+(?:of|in)\s+(\d{4})\b", re.I),
)
_HALF_PATTERNS = (
    re.compile(r"\bh([12])\s*(?:of\s+)?(?:fy\s*)?(\d{4})\b", re.I),
    re.compile(r"\b(\d{4})\s*[-/ ]?\s*h([12])\b", re.I),
    re.compile(r"\b(first|1st|second|2nd)\s+half\s+(?:of\s+|in\s+)?(\d{4})\b", re.I),
)
_MONTH_PATTERN = re.compile(rf"\b({_MONTH_RE})\.?\s+(?:of\s+)?(\d{{4}})\b", re.I)
# "July and" before "September 2025", "Q1 to" before "Q2 2026", "May with" before "June 2026":
# the year covers both, so the request is for more than the one period written with its year.
_ORDINALS = r"first|1st|second|2nd|third|3rd|fourth|4th"
_JOIN_WORDS = (
    r"(?:and|or|versus|vs\.?|against|than|beat|(?:compared?\s+)?(?:to|with)|[-\u2013\u2014,&+/])"
)
_BEFORE_PART = r"\s*(?:(?:in|for|of|during)\s+)?(?:the\s+)?"
_JOINED = re.compile(
    rf"\b(?:({_MONTH_RE})\.?|q\s?([1-4])|({_ORDINALS})(?:\s+quarter)?)"
    rf"\s*(?:{_JOIN_WORDS}|till?|until|through|thru){_BEFORE_PART}$",
    re.I,
)
# The same with the year on the first one: "March 2025 with April". Never "and may rise".
_JOINED_AFTER = re.compile(
    rf"\s*{_JOIN_WORDS}{_BEFORE_PART}(?!(?-i:may)\b)"
    rf"(?:({_MONTH_RE})\b\.?|q\s?([1-4])\b|({_ORDINALS})\s+quarter\b)(?!\s*(?:of\s+|in\s+)?\d)",
    re.I,
)
# The fixed forms the chat writes for a question without a year ("net sales in the first
# quarter", "last month"). They are resolved against the data's reference date.
_LATEST = re.compile(r"\blatest full (quarter|month)\b", re.I)
_RECENT = re.compile(rf"\bmost recent (?:q([1-4])|({_MONTH_RE}))\b(?! to )", re.I)
_BEFORE_LATEST = re.compile(r"the (quarter|month) before the latest full one", re.I)
_YEAR_TO_DATE = re.compile(r"the year so far", re.I)
_LAST_YEAR = re.compile(r"the last calendar year", re.I)
# "Q3 last year", "the second half of this year": a part of a year named without its number.
_PART_OF_CALENDAR_YEAR = re.compile(
    rf"(?:q([1-4])|the (first|second) half|({_MONTH_RE})) of (the last|this) calendar year", re.I
)
_RECENT_SPAN = re.compile(rf"the most recent ({_MONTH_RE}) to ({_MONTH_RE})", re.I)
# Natural relative period expressions, resolved against the data's reference date.
_REL_LAST_N = re.compile(
    r"\b(?:the\s+)?(?:last|past|previous|trailing)\s+(\d{1,2})\s+(months?|quarters?)\b",
    re.I,
)
_REL_BEFORE_LAST = re.compile(
    r"\b(quarter|month)\s+before\s+(?:the\s+)?(?:last|latest|previous|most\s+recent)\b"
    r"|\b(?:two|2)\s+(quarter|month)s\s+ago\b",
    re.I,
)
_REL_LATEST_NAT = re.compile(
    r"\b(?:last|previous|prior|latest|most\s+recent)\s+(?:full\s+)?(quarter|month)\b"
    r"(?!\s+(?:of|in)\s+\d{4}\b)",
    re.I,
)
_REL_PART_YEAR_NAT = re.compile(
    rf"\b(?:q\s?([1-4])|(?:the\s+)?(first|1st|second|2nd)\s+half|h([12])|({_MONTH_RE}))"
    r"\s+(?:of\s+)?(last|previous|prior|this|current)\s+(?:calendar\s+)?(?:yr|year)\b",
    re.I,
)
_REL_YTD_NAT = re.compile(
    r"\b(?:ytd|year[- ]to[- ]date)(?:\s+(\d{4}))?\b|\b(\d{4})\s+(?:ytd|year[- ]to[- ]date)\b"
    r"|\b(?:this|current)\s+(?:calendar\s+)?year(?:\s+to\s+date|\s+so\s+far)?\b",
    re.I,
)
_REL_LAST_YEAR_NAT = re.compile(r"\b(?:last|previous|prior)\s+(?:calendar\s+)?year\b", re.I)
# Unsupported relative granularities that must never silently fall back to annual/YTD totals.
_UNSUPPORTED_RELATIVE = re.compile(
    r"\b(?:last|past|previous|this|current|trailing)\s+(?:\d{1,2}\s+)?(?:weeks?|days?)\b"
    r"|\byesterday\b|\btoday\b",
    re.I,
)
# Written with years: "January to June 2026", "November 2025 to February 2026", "2025".
_SPAN = re.compile(rf"({_MONTH_RE})(?: (\d{{4}}))? to ({_MONTH_RE}) (\d{{4}})", re.I)
_RANGE_CONN_RE = r"(?:to|through|thru|till?|until|[-\u2013\u2014])"
# The year may be written on either end, or on both ("from May 2025 to July").
_MONTH_END = rf"({_MONTH_RE})\b(?:\.?\s+(?:of\s+)?(\d{{4}})\b|(?<!(?-i:may))\.?(?!\s+\d))"
_MONTH_RANGE = re.compile(
    rf"\b({_MONTH_RE})\.?(?:\s+(?:of\s+)?(\d{{4}}))?\s*({_RANGE_CONN_RE})\s*{_MONTH_END}",
    re.I,
)
_BETWEEN_MONTH_RANGE = re.compile(
    rf"\bbetween\s+({_MONTH_RE})\.?(?:\s+(?:of\s+)?(\d{{4}}))?\s+and\s+{_MONTH_END}",
    re.I,
)
_Q_PART = r"(?:q\s?([1-4])|(first|1st|second|2nd|third|3rd|fourth|4th)\s+quarter)"
_Q_YEAR = r"(?:\s+(?:of\s+)?(?:fy\s*)?(\d{4})\b)?"
_QUARTER_RANGE = re.compile(
    rf"\b{_Q_PART}{_Q_YEAR}\s*({_RANGE_CONN_RE})\s*(?:the\s+)?{_Q_PART}\b{_Q_YEAR}", re.I
)
_BETWEEN_QUARTER_RANGE = re.compile(
    rf"\bbetween\s+(?:the\s+)?{_Q_PART}{_Q_YEAR}\s+and\s+(?:the\s+)?{_Q_PART}\b{_Q_YEAR}", re.I
)
# A movement of the figure itself: "did sales grow", "revenue went down", "a drop in orders".
_MOVED = (
    r"(?:grow(?:n|ing|th)?|grew|ris(?:e|en|ing)|rose|climb(?:ed|ing)?|jump(?:ed)?|"
    r"increas(?:e|ed|ing)|improv(?:e|ed|ing|ement)|fall(?:en|ing)?|fell|drop(?:ped|ping)?|"
    r"declin(?:e|ed|ing)|decreas(?:e|ed|ing)|shr[aiu]nk|slip(?:ped)?|dip(?:ped)?|"
    r"chang(?:e|ed|ing)|(?:go|goes|going|gone|went)\s+(?:up|down))"
)
# What may stand between the movement and its two ends: "increase in net sales from",
# "grew by how much from". Not "our growth plan needs the total from".
_MOVED_WORDS = (
    r"(?:\s+(?:in|of|our|the|any|net|total|overall|company|sales|revenues?|turnover|orders|by|how|"
    r"much|at|all|or|not|up|down|sharply|slightly|steadily|significantly|most|least|fastest|"
    r"slowest|more|less|[\u0600-\u06ff]+)){0,6}"
)
_EXPLICIT_COMPARE = re.compile(
    r"\b(?:compar(?:e|ed|ing|ison)|versus|vs\.?|difference\s+between|gap\s+between"
    rf"|{_MOVED}{_MOVED_WORDS}\s+from)\b",
    re.I,
)
_COMPARE_BETWEEN = re.compile(
    r"\b(?:difference|gap|compar(?:e|ed|ing|ison)|ratio)\s+(?:[\w\s]{0,30}\s+)?$"
    rf"|\b{_MOVED}{_MOVED_WORDS}\s+$",
    re.I,
)
# "The monthly change from January to June": every step of the range, not its two ends.
_EACH_STEP = re.compile(
    r"\b(?:trends?|daily|weekly|monthly|quarterly|yearly|over\s+time"
    r"|(?:by|per|each|every)\s+(?:day|week|month|quarter|year)"
    r"|(day|week|month|quarter|year)[- ](?:by|on|over|to|after)[- ]\1)\b"
    r"|شهريا|شهر بشهر|كل شهر|لكل شهر|حسب الشهر",
    re.I,
)
_COMPARE_PAIR_SEP = re.compile(
    r"\b(?:with|vs\.?|versus|against|compared\s+(?:to|with))\b",
    re.I,
)
_WHOLE_YEAR = re.compile(r"(?:19|20)\d{2}")
_YEAR_ONLY = re.compile(r"\b(?:in|for|during)\s+(\d{4})\b", re.I)

_AR_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
_AR_FOLD = str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ى": "ي", "ة": "ه", "ـ": None})  # noqa: RUF001
_AR_PREFIX = r"(?<!\w)[وفبلك]{0,2}"
_AR_MONTH_MAP: tuple[tuple[str, str], ...] = (
    ("يناير|كانون الثاني", "January"),
    ("فبراير|شباط", "February"),
    ("مارس|اذار", "March"),
    ("ابريل|نيسان", "April"),
    ("مايو|ايار", "May"),
    ("يونيو|يونيه|حزيران", "June"),
    ("يوليو|يوليه|تموز", "July"),
    ("اغسطس|اب", "August"),
    ("سبتمبر|ايلول", "September"),
    ("اكتوبر|تشرين الاول", "October"),
    ("نوفمبر|تشرين الثاني", "November"),
    ("ديسمبر|كانون الاول", "December"),
)
_AR_MONTH_NAMES = "|".join(names for names, _english in _AR_MONTH_MAP)
_AR_REPLACEMENTS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"(?<!\w)(?:ال)?فرق\s+بين(?!\w)"), " difference between "),
    (re.compile(r"(?<!\w)مقارنه\s+ب"), " compare "),
    (re.compile(r"(?<!\w)مقارنه(?!\w)"), " compare "),
    (re.compile(r"(?<!\w)مقابل(?!\w)"), " versus "),
    (
        re.compile(
            r"(?<!\w)[وف]?(?:ارتفعت?|ارتفاع|زادت?|ازدادت?|زياده|نما|نمت|نمو|انخفضت?|انخفاض|تراجعت?|"
            r"هبطت?|هبوط|تغيرت?|تحسنت?)(?!\w)"
        ),
        " changed ",
    ),
    # "الربع الاول والربع الثاني", "مايو بيونيو": the joining letter stays a word.
    (re.compile(rf"(?<!\w)و(?=(?:ال|ل)?ربع\s|(?:{_AR_MONTH_NAMES})(?!\w))"), " و "),
    (re.compile(rf"(?<!\w)ب(?=(?:ال)?ربع\s|(?:{_AR_MONTH_NAMES})(?!\w))"), " with "),
    (re.compile(r"(?<!\w)(?:ال)?ربع\s+(?:ال)?(?:ماضي|سابق|اخير)(?!\w)"), " last quarter "),
    (re.compile(r"(?<!\w)(?:ال)?شهر\s+(?:ال)?(?:ماضي|سابق|اخير)(?!\w)"), " last month "),
    (
        re.compile(r"(?<!\w)(?:ال)?(?:عام|سنه)\s+(?:ال)?(?:ماضي|ماضيه|سابق|سابقه)(?!\w)"),
        " last year ",
    ),
    (
        re.compile(
            r"(?<!\w)(?:هذا\s+(?:ال)?عام|هذه\s+(?:ال)?سنه|"
            r"(?:ال)?عام\s+(?:ال)?حالي|(?:ال)?سنه\s+(?:ال)?حاليه)(?!\w)"
        ),
        " this year ",
    ),
    (
        re.compile(r"(?<!\w)(?:منذ|من)\s+بدايه\s+(?:ال)?(?:عام|سنه)(?!\w)"),
        " year to date ",
    ),
    (re.compile(r"(?<!\w)اخر\s+(\d{1,2})\s+(?:اشهر|شهور)(?!\w)"), r" last \1 months "),
    (re.compile(r"(?<!\w)اخر\s+(\d{1,2})\s+ارباع(?!\w)"), r" last \1 quarters "),
    (
        re.compile(r"(?<!\w)(?:ال)?نصف\s+(?:ال)?اول(?:\s+من)?(?:\s+(?:عام|سنه))?(?!\w)"),
        " first half of ",
    ),
    (
        re.compile(r"(?<!\w)(?:ال)?نصف\s+(?:ال)?(?:ثاني|تاني)(?:\s+من)?(?:\s+(?:عام|سنه))?(?!\w)"),
        " second half of ",
    ),
    (
        re.compile(
            rf"{_AR_PREFIX}(?:ال|ل)?ربع\s+(?:(?:ال)?اول|1)(?!\w)|{_AR_PREFIX}اول\s+ربع(?!\w)"
        ),
        " Q1 ",
    ),
    (
        re.compile(
            rf"{_AR_PREFIX}(?:ال|ل)?ربع\s+(?:(?:ال)?(?:ثاني|تاني)|2)(?!\w)|"
            rf"{_AR_PREFIX}(?:ثاني|تاني)\s+ربع(?!\w)"
        ),
        " Q2 ",
    ),
    (
        re.compile(
            rf"{_AR_PREFIX}(?:ال|ل)?ربع\s+(?:(?:ال)?(?:ثالث|تالت)|3)(?!\w)|"
            rf"{_AR_PREFIX}(?:ثالث|تالت)\s+ربع(?!\w)"
        ),
        " Q3 ",
    ),
    (
        re.compile(
            rf"{_AR_PREFIX}(?:ال|ل)?ربع\s+(?:(?:ال)?(?:رابع|اخير|اخر)|4)(?!\w)|"
            rf"{_AR_PREFIX}رابع\s+ربع(?!\w)"
        ),
        " Q4 ",
    ),
    *(
        (re.compile(rf"{_AR_PREFIX}(?:{pattern})(?!\w)"), f" {english} ")
        for pattern, english in _AR_MONTH_MAP
    ),
    # "الربع الثاني من عام 2026", "مارس في 2025": the year of that quarter or month.
    (
        re.compile(
            rf"\b(Q[1-4]|{'|'.join(e for _names, e in _AR_MONTH_MAP)})\s+(?:من|في)\s+"
            r"(?:(?:ال)?(?:عام|سنه)\s+)?(\d{4})\b"
        ),
        r" \1 \2 ",
    ),
    (re.compile(r"(?<!\w)(?:عام|لعام|سنه|لسنه)\s+(\d{4})\b"), r" \1"),
    (re.compile(r"(?<!\w)بين(?!\w)"), " between "),
    (re.compile(r"(?<!\w)من(?!\w)"), " from "),
    (re.compile(r"(?<!\w)(?:الي|حتي)(?!\w)"), " to "),
    (re.compile(r"(?<!\w)و(?!\w)"), " and "),
)


def _normalize_arabic_dates(text: str) -> str:
    """Normalize Arabic digits, months, quarters, halves and connectors for date parsing."""

    if not any("\u0600" <= ch <= "\u06ff" for ch in text):
        return text
    folded = text.translate(_AR_DIGITS).translate(_AR_FOLD)
    folded = "".join(ch for ch in folded if unicodedata.category(ch) != "Mn")
    for pattern, repl in _AR_REPLACEMENTS:
        folded = pattern.sub(repl, folded)
    return " ".join(folded.split())


def english_dates(text: str) -> str:
    """The text with its Arabic digits, months and quarters as the English words read here."""

    return _normalize_arabic_dates(text)


# Day-level dates: "3 Feb 2026", "February 3, 2026", "2026-02-03", and ranges of them
# ("from 3 Feb to 17 Mar 2026", "3-17 March 2026", "March 3 to 17, 2026"). They are read
# before months and quarters, so "17 Mar 2026" is never taken for the whole of March.
_ORD = r"(?:st|nd|rd|th)?"
_CONN = r"\s*(?:to|till?|until|through|thru|[-\u2013\u2014])\s*"
_DAY_DATE = re.compile(
    r"\b(?P<iy>\d{4})-(?P<im>\d{1,2})-(?P<id>\d{1,2})\b"
    rf"|\b(?P<dd>\d{{1,2}}){_ORD}\s+(?:of\s+)?(?P<dm>{_MONTH_RE})\b\.?(?:,?\s+(?P<dy>\d{{4}})\b)?"
    rf"|\b(?P<md>{_MONTH_RE})\.?\s+(?:the\s+)?(?P<mdd>\d{{1,2}})(?P<mo>st|nd|rd|th)?(?![\d:])\b"
    r"(?:,?\s+(?P<my>\d{4})\b)?",
    re.I,
)
# "3 to 17 March 2026", "3rd-17th of March": two days of one month.
_DAYS_OF_MONTH = re.compile(
    rf"\b(?P<a>\d{{1,2}}){_ORD}(?:{_CONN}|\s+and\s+)(?P<b>\d{{1,2}}){_ORD}\s+(?:of\s+)?"
    rf"(?P<m>{_MONTH_RE})\b\.?(?:,?\s+(?P<y>\d{{4}})\b)?",
    re.I,
)
# "March 3 to 17, 2026", "Mar 3-17".
_MONTH_DAYS = re.compile(
    rf"\b(?P<m>{_MONTH_RE})\.?\s+(?P<a>\d{{1,2}}){_ORD}(?:{_CONN}|\s+and\s+)"
    rf"(?P<b>\d{{1,2}}){_ORD}(?![\d:])\b(?:,?\s+(?P<y>\d{{4}})\b)?",
    re.I,
)
_BETWEEN = re.compile(r"\bbetween\s+$", re.I)
_DAY_YEAR = re.compile(r"\b(?:19|20)\d{2}\b")


@dataclass(frozen=True, slots=True)
class _DayRef:
    day: int
    month: int
    year: int | None


def _day_ref(match: re.Match[str]) -> _DayRef:
    if match.group("iy"):
        return _DayRef(int(match.group("id")), int(match.group("im")), int(match.group("iy")))
    if match.group("dd"):
        year = match.group("dy")
        return _DayRef(
            int(match.group("dd")), _MONTHS[match.group("dm").lower()], int(year) if year else None
        )
    year = match.group("my")
    return _DayRef(
        int(match.group("mdd")), _MONTHS[match.group("md").lower()], int(year) if year else None
    )


def _on(ref: _DayRef, year: int) -> date | None:
    try:
        return date(year, ref.month, ref.day)
    except ValueError:
        return None  # 30 February


def day_period(start: date, end: date) -> Period:
    """The days from ``start`` to ``end``; whole months keep their usual name and kind."""

    whole = start.day == 1 and (end + timedelta(days=1)).day == 1
    if whole and (months := span((start.year, start.month), (end.year, end.month))):
        return months

    def name(d: date, year: bool = True) -> str:
        return f"{d.day} {calendar.month_name[d.month]}" + (f" {d.year}" if year else "")

    if start == end:
        label = name(start)
    elif (start.year, start.month) == (end.year, end.month):
        label = f"{start.day} to {name(end)}"
    else:
        label = f"{name(start, start.year != end.year)} to {name(end)}"
    return Period(kind="days", start=start, end=end, label=label)


def _resolve(first: _DayRef, last: _DayRef | None, years: set[int]) -> Period | None:
    """The period of one day or two, with a year taken from the other end (or the only
    year written in the question); None when the year is unknown or a date is not real."""

    if last is None:
        year = first.year if first.year is not None else (min(years) if len(years) == 1 else None)
        day = _on(first, year) if year is not None else None
        return day_period(day, day) if day else None
    y1, y2 = first.year, last.year
    if y1 is None and y2 is None and len(years) == 1:
        y2 = next(iter(years))
    if y2 is None and y1 is not None:
        y2 = y1 + ((last.month, last.day) < (first.month, first.day))
    if y1 is None and y2 is not None:
        y1 = y2 - ((first.month, first.day) > (last.month, last.day))
    if y1 is None or y2 is None:
        return None
    start, end = _on(first, y1), _on(last, y2)
    if start is None or end is None or end < start:
        return None
    return day_period(start, end)


@dataclass(frozen=True, slots=True)
class DayMention:
    """Day-level dates in a question: where they are, and their period (None when the
    year is missing or a date is not real: the question then needs clarifying)."""

    start: int
    end: int
    period: Period | None


def day_mentions(text: str) -> list[DayMention]:
    """The day-level dates and date ranges written in ``text``, in order."""

    years = {int(y) for y in _DAY_YEAR.findall(text)}
    found: list[DayMention] = []
    masked = text
    for pattern in (_DAYS_OF_MONTH, _MONTH_DAYS):
        for match in pattern.finditer(masked):
            if " and " in match.group(0).lower() and not _BETWEEN.search(masked[: match.start()]):
                continue
            month, year = _MONTHS[match.group("m").lower()], match.group("y")
            y = int(year) if year else None
            period = _resolve(
                _DayRef(int(match.group("a")), month, y),
                _DayRef(int(match.group("b")), month, y),
                years,
            )
            found.append(DayMention(match.start(), match.end(), period))
        for m in found:
            masked = masked[: m.start] + " " * (m.end - m.start) + masked[m.end :]
    dates = list(_DAY_DATE.finditer(masked))

    def weak(d: re.Match[str]) -> bool:
        # "march 25" is March 2025 (as the chat reads it), not 25 March: alone, a bare day
        # of 20 or more after a month name counts only with an ordinal or a year.
        return bool(
            d.group("md") and not d.group("mo") and not d.group("my") and int(d.group("mdd")) >= 20
        )

    i = 0
    while i < len(dates):
        here = dates[i]
        after = dates[i + 1] if i + 1 < len(dates) else None
        between = masked[here.end() : after.start()] if after else ""
        joined = after is not None and (
            re.fullmatch(_CONN, between, re.I)
            or (
                re.fullmatch(r"\s+and\s+", between, re.I)
                and _BETWEEN.search(masked[: here.start()])
            )
        )
        if joined and after is not None:
            period = _resolve(_day_ref(here), _day_ref(after), years)
            found.append(DayMention(here.start(), after.end(), period))
            i += 2
            continue
        if not weak(here):
            period = _resolve(_day_ref(here), None, years)
            found.append(DayMention(here.start(), here.end(), period))
        i += 1
    return sorted(found, key=lambda m: m.start)


def _without_days(text: str, mentions: list[DayMention]) -> str:
    for m in mentions:
        text = text[: m.start] + " " * (m.end - m.start) + text[m.end :]
    return text


def has_undated_days(text: str) -> bool:
    """Whether ``text`` names a day whose period is not certain (no year, not a real date)."""

    return any(m.period is None for m in day_mentions(_normalize_arabic_dates(text)))


_TIME_WORDS = re.compile(
    r"(?<!\d)(?:19|20)\d{2}(?!\d)|\bq\s?[1-4]\b|\bh[12]\b"
    r"|\b(?:first|second|third|fourth|last|1st|2nd|3rd|4th) (?:quarter|half)\b"
    r"|\b(?:last|this|latest|recent|recently|previous|prior|past|next|ago|so far|current|"
    r"year[- ]to[- ]date|ytd|today|yesterday|tomorrow|since|until|"
    r"summer|winter|spring|autumn|ramadan)\b"
    rf"|\b(?!may\b)(?:{_MONTH_RE})\b"
    r"|\b(?:in|of|for|during|since|until|to|and|by|through|before|after) may\b",
    re.I,
)
_MAY = re.compile(r"(?<=\s)May\b")


def names_time(text: str) -> bool:
    """Whether the question names any time, even one that cannot be resolved ("in May")."""

    text = _normalize_arabic_dates(text)
    return bool(_TIME_WORDS.search(text) or _MAY.search(text) or has_undated_days(text))


_TOPIC = re.compile(r"\b(sales|sold|sell|revenue|turnover|orders?|bookings?)\b", re.I)

# Requests for a different definition or grain than the supported report.
_UNSUPPORTED = (
    (
        "grain",
        re.compile(
            r"\b(by|per|each|breakdown|broken down|split)\s+"
            r"(region|customer|product|sku|month|week|day|rep|salesperson|country|tier|"
            r"department|division)\b"
            r"|\bdepartments?\b|\bdivisions?\b",
            re.I,
        ),
    ),
    ("grain", re.compile(r"\b(top|bottom)\s+\d+\b|\branking\b|\bmedian\b", re.I)),
    ("average", re.compile(r"\baverage\b", re.I)),
    (
        "comparison",
        re.compile(
            r"\b(compare|comparison|versus|vs\.?|growth|change from|increase|decrease|trend)\b",
            re.I,
        ),
    ),
    (
        "forecast",
        re.compile(r"\b(forecast|predict|projection|expected|next quarter|next month)\b", re.I),
    ),
    (
        "payment_basis",
        re.compile(
            r"\b(paid|collected|collections|cash|receipts)\b",
            re.I,
        ),
    ),
    (
        "currency",
        re.compile(
            r"\b(eur|euros?|egp|aed|gbp|sar|jpy|yen|dirhams?|riyals?|pounds?|sterling|convert"
            r"|exchange rate|other currency|another currency)\b|[\u20ac\u00a3\u00a5]",
            re.I,
        ),
    ),
    # One region, country, city or office: "was EMEA over 5 million", "Gulf vs Europe".
    # The report has company totals only; it must not answer them for a place.
    (
        "place",
        re.compile(
            r"\b(emea|gulf|gcc|europe|european|north\s+africa|n\.?\s?africa|mena|middle\s+east"
            r"|apac|asia|americas?|regions?|regional|egypt|uae|emirates|saudi(?:\s+arabia)?|ksa"
            r"|cairo|alexandria|alex|dubai|abu\s+dhabi|riyadh|countr(?:y|ies)|branch(?:es)?"
            r"|offices?)\b",
            re.I,
        ),
    ),
)
# "all regions together", "across every country": the company total, not one place.
_ALL_PLACES = re.compile(
    r"\b(?:all|every|each\s+and\s+every|across(?:\s+all)?(?:\s+the)?|both)\s+"
    r"(?:of\s+the\s+|the\s+|our\s+)?(?:regions?|countr(?:y|ies)|offices?|branch(?:es)?)\b"
    r"(?:\s+(?:together|combined|in\s+total))?"
    r"|\b(?:regions?|countr(?:y|ies)|offices?)\s+(?:together|combined)\b",
    re.I,
)
_NEGATION = re.compile(
    r"\b(excluding|exclude|excludes|excluded|without|except|not|no|ignoring|ignore"
    r"|regardless of|irrespective of)\b[\w\s/,-]{0,40}$",
    re.I,
)
_STATUS_WORDS = re.compile(
    r"\b(pending|cancell?ed|unfulfilled|all statuses|all orders|every order|any status)\b", re.I
)
_INVOICE_DATE = re.compile(r"\b(invoice[ds]?|invoicing|billed|billing)\b", re.I)


@dataclass(frozen=True, slots=True)
class RouteDecision:
    kind: RouteKind
    reason: str
    intent: SalesReportIntent | None = None
    form: Form = "total"
    compared: SalesReportIntent | None = None  # the second period of a comparison
    claim: Claim | None = None  # the amount the employee asked to confirm
    relative: bool = False  # a period was counted back from the end of the data


def _quarter(q: int, year: int) -> Period:
    start = date(year, 3 * (q - 1) + 1, 1)
    end_month = 3 * q
    end = date(year, end_month, calendar.monthrange(year, end_month)[1])
    return Period(kind="quarter", start=start, end=end, label=f"Q{q} {year}")


def _month(m: int, year: int) -> Period:
    return Period(
        kind="month",
        start=date(year, m, 1),
        end=date(year, m, calendar.monthrange(year, m)[1]),
        label=f"{calendar.month_name[m]} {year}",
    )


def span(first: tuple[int, int], last: tuple[int, int]) -> Period | None:
    """The whole months from ``first`` to ``last`` (year, month), by their usual name."""

    (y1, m1), (y2, m2) = first, last
    if not (first <= last and 1 <= m1 <= 12 and 1 <= m2 <= 12 and y1 >= 1900 and y2 <= 2100):
        return None
    if first == last:
        return _month(m1, y1)
    if y1 == y2 and m2 - m1 == 2 and m2 % 3 == 0:
        return _quarter(m2 // 3, y1)
    if y1 == y2:
        label = f"{calendar.month_name[m1]} to {calendar.month_name[m2]} {y2}"
        if (m1, m2) == (1, 12):
            label = str(y1)
    else:
        label = f"{calendar.month_name[m1]} {y1} to {calendar.month_name[m2]} {y2}"
    return Period(kind="range", start=_month(m1, y1).start, end=_month(m2, y2).end, label=label)


def written_period(text: str) -> Period | None:
    """The period that ``text`` alone names, with its year."""

    text = _normalize_arabic_dates(text).strip()
    days = day_mentions(text)
    if len(days) == 1 and (days[0].start, days[0].end) == (0, len(text)):
        return days[0].period
    if _WHOLE_YEAR.fullmatch(text):
        return span((int(text), 1), (int(text), 12))
    if match := _SPAN.fullmatch(text):
        m1, y1, m2, y2 = match.groups()
        first_m, last_m, end_y = _MONTHS[m1.lower()], _MONTHS[m2.lower()], int(y2)
        start_y = int(y1) if y1 else end_y - (first_m > last_m)
        return span((start_y, first_m), (end_y, last_m))
    if match := _QUARTER_RANGE.fullmatch(text):
        q1_d, q1_o, y1, _conn, q2_d, q2_o, y2 = match.groups()
        q1 = int(q1_d) if q1_d else _ORDINAL_Q[q1_o.lower()]
        q2 = int(q2_d) if q2_d else _ORDINAL_Q[q2_o.lower()]
        end_y = int(y2)
        start_y = int(y1) if y1 else end_y - (q1 > q2)
        return span((start_y, 3 * q1 - 2), (end_y, 3 * q2))
    if not any(p.fullmatch(text) for p in (*_QUARTER_PATTERNS, *_HALF_PATTERNS, _MONTH_PATTERN)):
        return None
    found = extract_periods(text)
    return found[0] if len(found) == 1 else None


def _a_year_before(day: date) -> date:
    return day.replace(year=day.year - 1, day=min(day.day, 28 if day.month == 2 else day.day))


def _year_earlier(period: Period) -> Period | None:
    if period.kind == "days":
        return day_period(_a_year_before(period.start), _a_year_before(period.end))
    return span(
        (period.start.year - 1, period.start.month), (period.end.year - 1, period.end.month)
    )


def next_to(period: Period, step: Literal[-1, 1]) -> Period | None:
    """The month, quarter or calendar year before or after this one."""

    if period.kind == "days":
        return None  # no fixed "next" for a run of days
    if period.kind == "range":
        year = period.start.year + step
        return span((year, 1), (year, 12)) if period.label == str(period.start.year) else None
    day = (period.end if step > 0 else period.start) + timedelta(days=step)
    if period.kind == "month":
        return _month(day.month, day.year)
    return _quarter((day.month + 2) // 3, day.year)


def _mask_span(text: str, start: int, end: int) -> str:
    return text[:start] + " " * (end - start) + text[end:]


def _is_endpoint_compare(question: str, match: re.Match[str], total_ranges: int, conn: str) -> bool:
    """Whether a single ``A to B`` match is a comparison of endpoints rather than a span."""

    if conn.lower() not in ("to", "-"):
        return False
    if total_ranges >= 2 or _EACH_STEP.search(question):
        return False
    if not _EXPLICIT_COMPARE.search(question):
        return False
    before = question[: match.start()]
    after = question[match.end() :]
    return not (_COMPARE_PAIR_SEP.search(before) or _COMPARE_PAIR_SEP.search(after))


def _years_of(first: int, y1: str | None, last: int, y2: str | None) -> tuple[int, int] | None:
    """The years of "A to B" with the year written on either end; None without any."""

    if y2:
        return int(y1) if y1 else int(y2) - (first > last), int(y2)
    return (int(y1), int(y1) + (last < first)) if y1 else None


def _part(unit: str, number: int, year: int) -> Period:
    return _quarter(number, year) if unit == "quarter" else _month(number, year)


def _range_ends(unit: str, match: re.Match[str]) -> tuple[int, str | None, str, int, str | None]:
    """(first, its year, the joining word, last, its year) of a range match. "Between A and
    B" has no joining word."""

    g = list(match.groups())
    if unit == "month":
        first, last = _MONTHS[g[0].lower()], _MONTHS[g[-2].lower()]
        return first, g[1], g[2] if len(g) == 5 else "", last, g[-1]
    first = int(g[0]) if g[0] else _ORDINAL_Q[g[1].lower()]
    last = int(g[-3]) if g[-3] else _ORDINAL_Q[g[-2].lower()]
    return first, g[2], g[3] if len(g) == 7 else "", last, g[-1]


def _months_between(first: Period, last: Period) -> Period | None:
    return span((first.start.year, first.start.month), (last.end.year, last.end.month))


def _extract_periods_and_mask(question: str) -> tuple[list[Period], str]:  # noqa: PLR0915 - ordered date passes
    """Extract periods in order and return the text with matched range spans masked out."""

    question = _normalize_arabic_dates(question)
    found: dict[tuple[date, date], tuple[int, Period]] = {}
    days = day_mentions(question)
    for mention in days:
        if mention.period is not None:
            found[(mention.period.start, mention.period.end)] = (mention.start, mention.period)
    question = _without_days(question, days)
    years = set(_DAY_YEAR.findall(question))
    lone = years.pop() if len(years) == 1 else None

    def add(period: Period, start: int, end: int) -> None:
        year = period.start.year

        def also(match: re.Match[str], at: int) -> bool:
            month, digit, ordinal = match.groups()
            other = (
                _month(_MONTHS[month.lower()], year)
                if month
                else _quarter(int(digit or _ORDINAL_Q[ordinal.lower()]), year)
            )
            if at >= end and other.start <= period.start:
                return False  # "December 2025 with January": of which year is not said
            found.setdefault((other.start, other.end), (at, other))
            return True

        found.setdefault((period.start, period.end), (start, period))
        while joined := _JOINED.search(question, 0, start):
            also(joined, joined.start())
            start = joined.start()
        after = end
        while (joined := _JOINED_AFTER.match(question, after)) and also(joined, joined.end()):
            after = joined.end()

    # 1. Explicit ranges of quarters, then of months: "from Q1 2025 to Q2 2026", "from January
    #    to June 2026", "between January 2025 and May 2025". A change "from A to B" or "between
    #    A and B" names its two ends instead, unless every step between them is asked for.
    for unit, pattern in (
        ("quarter", _QUARTER_RANGE),
        ("quarter", _BETWEEN_QUARTER_RANGE),
        ("month", _MONTH_RANGE),
        ("month", _BETWEEN_MONTH_RANGE),
    ):
        ranges = list(pattern.finditer(question))
        masked = question
        for match in ranges:
            first, y1, conn, last, y2 = _range_ends(unit, match)
            held = _years_of(first, y1, last, y2 or (None if y1 else lone))
            if held is None:
                continue
            one, other = _part(unit, first, held[0]), _part(unit, last, held[1])
            ends = (
                _is_endpoint_compare(question, match, len(ranges), conn)
                if conn
                else bool(_COMPARE_BETWEEN.search(question[: match.start()]))
                and not _EACH_STEP.search(question)
            )
            if ends and one != other:
                found.setdefault((one.start, one.end), (match.start(), one))
                found.setdefault((other.start, other.end), (match.start() + 1, other))
            elif ranged := _months_between(one, other):
                found.setdefault((ranged.start, ranged.end), (match.start(), ranged))
            else:
                continue
            masked = _mask_span(masked, match.start(), match.end())
        question = masked

    masked = question
    # 3. Half-year periods ("H1 2026", "2025 H2", "first half of 2026").
    for pattern in _HALF_PATTERNS:
        for match in pattern.finditer(question):
            a, b = match.group(1), match.group(2)
            if a.isdigit() and len(a) == 4:
                half, year = int(b), int(a)
            elif a.lower() in ("first", "1st", "1"):
                half, year = 1, int(b)
            else:
                half, year = 2, int(b)
            ranged = span((year, 1 if half == 1 else 7), (year, 6 if half == 1 else 12))
            if ranged is not None:
                found.setdefault((ranged.start, ranged.end), (match.start(), ranged))
                masked = _mask_span(masked, match.start(), match.end())
    question = masked

    # 4. Individual quarters and months.
    for pattern in _QUARTER_PATTERNS:
        for match in pattern.finditer(question):
            a, b = match.group(1), match.group(2)
            if a.isdigit() and len(a) == 4:
                q, year = int(b), int(a)
            elif a.lower() in _ORDINAL_Q:
                q, year = _ORDINAL_Q[a.lower()], int(b)
            else:
                q, year = int(a), int(b)
            add(_quarter(q, year), match.start(), match.end())
    for match in _MONTH_PATTERN.finditer(question):
        month = _month(_MONTHS[match.group(1).lower()], int(match.group(2)))
        add(month, match.start(), match.end())
    ordered = [period for _pos, period in sorted(found.values(), key=lambda item: item[0])]
    return ordered, question


def extract_periods(question: str) -> list[Period]:
    periods, _masked = _extract_periods_and_mask(question)
    return periods


def has_unsupported_relative(question: str) -> bool:
    """Whether ``question`` asks for a relative granularity (e.g. last week/days) that
    the report does not resolve and must not silently replace with annual/YTD totals."""

    return bool(_UNSUPPORTED_RELATIVE.search(_normalize_arabic_dates(question)))


def latest_period(kind: str, reference: date) -> Period:
    """The latest whole quarter or month that the data covers."""

    if kind == "month":
        period = _month(reference.month, reference.year)
        if period.end > reference:
            previous = period.start - timedelta(days=1)
            period = _month(previous.month, previous.year)
        return period
    period = _quarter((reference.month + 2) // 3, reference.year)
    if period.end > reference:
        previous = period.start - timedelta(days=1)
        period = _quarter((previous.month + 2) // 3, previous.year)
    return period


def _shift_months(year: int, month: int, delta: int) -> tuple[int, int]:
    total = year * 12 + (month - 1) + delta
    return divmod(total, 12)[0], divmod(total, 12)[1] + 1


def relative_period(question: str, reference: date) -> Period | None:
    """The period of a fixed form without a year, from the end of the data."""

    if match := _LATEST.search(question):
        return latest_period(match.group(1).lower(), reference)
    if match := _BEFORE_LATEST.fullmatch(question):
        return next_to(latest_period(match.group(1).lower(), reference), -1)
    if _YEAR_TO_DATE.fullmatch(question):
        latest = latest_period("month", reference).end
        return span((latest.year, 1), (latest.year, latest.month))
    if _LAST_YEAR.fullmatch(question):
        return span((reference.year - 1, 1), (reference.year - 1, 12))
    if match := _PART_OF_CALENDAR_YEAR.fullmatch(question):
        quarter, half, month, which = match.groups()
        this = latest_period("month", reference).end.year
        year = this if which.lower() == "this" else reference.year - 1
        if quarter:
            return _quarter(int(quarter), year)
        if half:
            first = 1 if half.lower() == "first" else 7
            return span((year, first), (year, first + 5))
        return _month(_MONTHS[month.lower()], year)
    if match := _RECENT_SPAN.fullmatch(question):
        first, last = (_MONTHS[m.lower()] for m in match.groups())
        for year in (reference.year, reference.year - 1):
            months = span((year, first), (year, last))
            if months is not None and months.end <= reference:
                return months
    if match := _RECENT.search(question):
        for year in (reference.year, reference.year - 1):
            period = (
                _quarter(int(match.group(1)), year)
                if match.group(1)
                else _month(_MONTHS[match.group(2).lower()], year)
            )
            if period.end <= reference:
                return period
    return None


def natural_relative_period(question: str, reference: date) -> Period | None:
    """Resolve natural English or Arabic relative period wording against ``reference``."""

    if fixed := relative_period(question, reference):
        return fixed
    question = _normalize_arabic_dates(question)
    if match := _REL_LAST_N.search(question):
        count, unit = int(match.group(1)), match.group(2).lower()
        if unit.startswith("month") and 1 <= count <= 36:
            end_m = latest_period("month", reference)
            sy, sm = _shift_months(end_m.start.year, end_m.start.month, -(count - 1))
            return span((sy, sm), (end_m.end.year, end_m.end.month))
        if unit.startswith("quarter") and 1 <= count <= 12:
            end_q = latest_period("quarter", reference)
            sy, sm = _shift_months(end_q.start.year, end_q.start.month, -3 * (count - 1))
            return span((sy, sm), (end_q.end.year, end_q.end.month))
        return None
    if match := _REL_PART_YEAR_NAT.search(question):
        q, half_w, half_n, month, which = match.groups()
        this = latest_period("month", reference).end.year
        year = this if which.lower() in ("this", "current") else reference.year - 1
        if q:
            return _quarter(int(q), year)
        if half_w or half_n:
            first = 1 if (half_w or "").lower() in ("first", "1st") or half_n == "1" else 7
            return span((year, first), (year, first + 5))
        return _month(_MONTHS[month.lower()], year)
    if match := _REL_BEFORE_LAST.search(question):
        unit = (match.group(1) or match.group(2)).lower()
        return next_to(latest_period(unit, reference), -1)
    if match := _REL_LATEST_NAT.search(question):
        return latest_period(match.group(1).lower(), reference)
    if match := _REL_YTD_NAT.search(question):
        explicit_year = match.group(1) or match.group(2)
        if explicit_year:
            year = int(explicit_year)
            if year == reference.year:
                return day_period(date(year, 1, 1), reference)
            return span((year, 1), (year, 12))
        return day_period(date(reference.year, 1, 1), reference)
    if _REL_LAST_YEAR_NAT.search(question):
        return span((reference.year - 1, 1), (reference.year - 1, 12))
    return None


# "Actually scratch that, I need Q2 2026 only": the employee replaced a period they named.
# Not "instead of", which names the period to drop after the marker.
_CORRECTION = re.compile(
    r"\b(?:scratch|strike|forget|ignore|disregard)\s+(?:that|it)\b|\bno,?\s+wait\b"
    r"|\bcorrection\b|\b(?:sorry,?\s+)?i\s+meant?\b|\binstead\b(?!\s+of\b)"
    r"|\bactually,?\s+(?:i|we|make\s+(?:it|that))\b|\bmake\s+(?:it|that)\b",
    re.I,
)
_SENTENCE_END = re.compile(r"[.?!;]\s")


def after_correction(text: str) -> str:
    """The part of ``text`` after an explicit correction of its period, or ``text``.

    Only when the corrected part still names a period itself: "Q1 2026. Actually scratch
    that, I need Q2 2026 only" asks about Q2 2026; "Q1 or Q2 2026?" has no correction and
    stays two periods (a clarifying question)."""

    marks = list(_CORRECTION.finditer(text))
    if not marks:
        return text
    last = marks[-1]
    ends = [m.end() for m in _SENTENCE_END.finditer(text, 0, last.start())]
    for rest in (text[last.start() :], text[ends[-1] if ends else 0 :]):
        if extract_periods(rest):
            return rest
    return text


def _unnegated(pattern: re.Pattern[str], question: str) -> bool:
    for match in pattern.finditer(question):
        if not _NEGATION.search(question[: match.start()]):
            return True
    return False


def unsupported_reason(text: str, answered: Container[str] = ()) -> str | None:
    """The other definition or grain the question asks for, if any. ``answered`` names the
    reasons that a fixed question takes care of."""

    for reason, pattern in _UNSUPPORTED:
        if reason in answered:
            continue
        if reason == "payment_basis":
            if _unnegated(pattern, text):
                return reason
        elif reason == "place":
            if pattern.search(_ALL_PLACES.sub(" ", text)):
                return "grain"
        elif pattern.search(text):
            return reason
    if _unnegated(_STATUS_WORDS, text):
        return "status_definition"
    if _unnegated(_INVOICE_DATE, text):
        return "invoice_basis"
    return None


def _intent(profile: ReportProfile, period: Period) -> SalesReportIntent:
    return SalesReportIntent(
        report_key=profile.report_key,
        period=period,
        date_basis=profile.date_basis,
        included_statuses=tuple(profile.included_statuses),
        currency=profile.currency,
    )


def _supported(profile: ReportProfile, period: Period) -> bool:
    # A range of whole months or of days is reported from the same order dates as a month.
    return ("month" if period.kind in ("range", "days") else period.kind) in profile.periods


def _route_fixed(text: str, profile: ReportProfile, reference: date | None) -> RouteDecision | None:
    """One of the fixed questions of ``app.reporting.asked``, if every period is certain."""

    asked = read_fixed(text)
    if asked is None:
        return None
    periods: list[Period] = []
    relative = False
    for written in asked.periods:
        period = written_period(written)
        if period is None and periods and written.lower() == A_YEAR_EARLIER:
            period = _year_earlier(periods[0])
        if period is None and reference is not None:
            period = relative_period(written, reference)
            relative = True
        if period is None:
            return None
        periods.append(period)
    if not all(_supported(profile, p) for p in periods):
        return RouteDecision("unsupported", "period_kind")
    if asked.form == "unranked" and periods[0].kind != "month":
        return RouteDecision("unsupported", "period_kind")  # "the best month" names a month
    if len(periods) == 2 and periods[0] == periods[1]:
        return RouteDecision("clarify", "same_period_twice")
    intents = [_intent(profile, p) for p in periods]
    compared = intents[1] if asked.form == "compare" else None
    return RouteDecision(
        "sales_report", "rules", intents[0], asked.form, compared, asked.claim, relative
    )


def route(question: str, profile: ReportProfile, reference: date | None = None) -> RouteDecision:
    text = " ".join(question.split())
    if (fixed := _route_fixed(text, profile, reference)) is not None:
        return fixed
    if (reason := unsupported_reason(text)) is not None:
        return RouteDecision("unsupported", reason)

    text = after_correction(text)
    if has_undated_days(text):
        return RouteDecision("clarify", "no_period")  # a day without its year, or 30 February
    periods = extract_periods(text)
    if not periods and reference is not None:
        relative = relative_period(text, reference)
        periods = [relative] if relative else []
    if len(periods) != 1:
        if not periods and _YEAR_ONLY.search(text):
            return RouteDecision("clarify", "year_only")
        return RouteDecision("clarify", "no_single_period" if periods else "no_period")
    period = periods[0]
    if not _supported(profile, period):
        return RouteDecision("unsupported", "period_kind")
    intent = _intent(profile, period)
    if not _TOPIC.search(text):
        return RouteDecision("ask_model", "topic_unrecognised", intent)
    return RouteDecision("sales_report", "rules", intent, relative=not extract_periods(text))
