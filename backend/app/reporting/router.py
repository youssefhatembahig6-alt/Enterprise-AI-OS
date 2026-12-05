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
        r"\b(first|1st|second|2nd|third|3rd|fourth|4th)\s+quarter\s+(?:of\s+)?(\d{4})\b", re.I
    ),
    re.compile(r"\b(last|final)\s+quarter\s+(?:of|in)\s+(\d{4})\b", re.I),
)
_MONTH_PATTERN = re.compile(rf"\b({_MONTH_RE})\.?\s+(?:of\s+)?(\d{{4}})\b", re.I)
# "July and" before "September 2025", "Q1 to" before "Q2 2026": the year covers both, so the
# request is for more than the one period that is written with its year.
_JOINED = re.compile(
    rf"\b(?:({_MONTH_RE})\.?|q\s?([1-4])|(first|1st|second|2nd|third|3rd)(?:\s+quarter)?)"
    r"\s*(?:and|or|to|till?|until|through|thru|versus|vs\.?|[-\u2013\u2014,&+/])\s*(?:the\s+)?$",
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
# Written with years: "January to June 2026", "November 2025 to February 2026", "2025".
_SPAN = re.compile(rf"({_MONTH_RE})(?: (\d{{4}}))? to ({_MONTH_RE}) (\d{{4}})", re.I)
_WHOLE_YEAR = re.compile(r"(?:19|20)\d{2}")
_YEAR_ONLY = re.compile(r"\b(?:in|for|during)\s+(\d{4})\b", re.I)

_TOPIC = re.compile(r"\b(sales|sold|sell|revenue|turnover|orders?|bookings?)\b", re.I)

# Requests for a different definition or grain than the supported report.
_UNSUPPORTED = (
    (
        "grain",
        re.compile(
            r"\b(by|per|each|breakdown|broken down|split)\s+"
            r"(region|customer|product|sku|month|week|day|rep|salesperson|country|tier)\b",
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
            r"\b(paid|collected|collections|cash|receipts|outstanding|overdue|unpaid|receivable)\b",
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

    text = text.strip()
    if _WHOLE_YEAR.fullmatch(text):
        return span((int(text), 1), (int(text), 12))
    if match := _SPAN.fullmatch(text):
        m1, y1, m2, y2 = match.groups()
        return span((int(y1 or y2), _MONTHS[m1.lower()]), (int(y2), _MONTHS[m2.lower()]))
    if not any(p.fullmatch(text) for p in (*_QUARTER_PATTERNS, _MONTH_PATTERN)):
        return None
    found = extract_periods(text)
    return found[0] if len(found) == 1 else None


def _year_earlier(period: Period) -> Period | None:
    return span(
        (period.start.year - 1, period.start.month), (period.end.year - 1, period.end.month)
    )


def next_to(period: Period, step: Literal[-1, 1]) -> Period | None:
    """The month, quarter or calendar year before or after this one."""

    if period.kind == "range":
        year = period.start.year + step
        return span((year, 1), (year, 12)) if period.label == str(period.start.year) else None
    day = (period.end if step > 0 else period.start) + timedelta(days=step)
    if period.kind == "month":
        return _month(day.month, day.year)
    return _quarter((day.month + 2) // 3, day.year)


def extract_periods(question: str) -> list[Period]:
    found: dict[tuple[date, date], Period] = {}

    def add(period: Period, start: int) -> None:
        found[(period.start, period.end)] = period
        while joined := _JOINED.search(question, 0, start):
            month, digit, ordinal = joined.groups()
            other = (
                _month(_MONTHS[month.lower()], period.start.year)
                if month
                else _quarter(int(digit or _ORDINAL_Q[ordinal.lower()]), period.start.year)
            )
            found[(other.start, other.end)] = other
            start = joined.start()

    for pattern in _QUARTER_PATTERNS:
        for match in pattern.finditer(question):
            a, b = match.group(1), match.group(2)
            if a.isdigit() and len(a) == 4:
                q, year = int(b), int(a)
            elif a.lower() in _ORDINAL_Q:
                q, year = _ORDINAL_Q[a.lower()], int(b)
            else:
                q, year = int(a), int(b)
            add(_quarter(q, year), match.start())
    for match in _MONTH_PATTERN.finditer(question):
        add(_month(_MONTHS[match.group(1).lower()], int(match.group(2))), match.start())
    return list(found.values())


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
    return ("month" if period.kind == "range" else period.kind) in profile.periods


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
