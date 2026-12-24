"""The dates a question names, and whether the report parser accounts for every one.

``extract_periods`` reads a month, quarter or range written with its year. A date it leaves
over ("in May", "last month", "the first quarter", "since Q1 2026") is ``unread`` until the days
the sales records cover are known; ``resolve`` then works out the periods it can mean, and says
how. What it cannot settle stays unread and is reported so: no other period takes its place.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from datetime import date, timedelta

from app.consultant.amounts import DIGITS
from app.consultant.calendar_rules import impossible, in_numbers
from app.consultant.words import arabic, plain
from app.reporting.contracts import Period
from app.reporting.router import (
    DayMention,
    day_mentions,
    day_period,
    english_dates,
    extract_periods,
    natural_relative_period,
    next_to,
    span,
)

_MONTHS = (
    r"january|february|march|april|june|july|august|september|october|november|december|"
    r"jan|feb|mar|apr|jun|jul|aug|sept?|oct|nov|dec"
)
_ORDINAL = r"first|second|third|fourth|last|final|1st|2nd|3rd|4th"
_YEAR = r"(?:19|20)\d\d"
_PART = (
    rf"(?:q\s?[1-4]|h[12]|(?:{_ORDINAL}) (?:quarter|half)|"
    rf"(?:\d{{1,2}}(?:st|nd|rd|th)?(?: of)? )?(?:{_MONTHS}|may)\b\.?"
    r"(?: \d{1,2}(?:st|nd|rd|th)?\b,?)?)"
)
_LISTED = (
    r"\s*(?:,\s*(?:and|or)\b|,|&|/|\+|\b(?:and|or|vs\.?|versus|against|than|beat|"
    r"(?:compared? )?(?:to|with))\b)\s*(?:(?:in|for|of|during) )?(?:the )?"
)
_RANGE = r"\s*(?:[-\u2013\u2014]|\b(?:to|through|thru|until|till?|الي|حتي)\b)\s*(?:the )?"
# One or more parts that share the year at the end: "Q1", "July to September", "May and June".
_WRITTEN = re.compile(
    r"\b\d{4}-\d{1,2}-\d{1,2}\b"
    rf"|\b{_PART}(?:(?:{_LISTED}|{_RANGE}){_PART})*,?\s*(?:of |in )?{_YEAR}\b"
    rf"|\b{_YEAR}[- /]?[qh][1-4]\b"
)
_AR_BOUND = arabic(
    "منذ", "بعد", "قبل", "حتي", "باستثناء", "ماعدا", "اوائل", "اواخر", "بدايه", "نهايه", "منتصف"
)
_AR_NOW = arabic("اليوم", "الان", "حاليا")
# What makes a date a boundary, not the period itself: "since Q1 2026", "early May 2026".
_BOUND = re.compile(
    r"(?:\b(?:since|after|before|until|till|up to|prior to|by|excluding|except(?: for)?|without|"
    r"outside|other than|early|late|mid|(?:start|beginning|end|middle|rest) of)\b"
    rf"|{_AR_BOUND})"
    r"[\s-]+(?:the |in |of |شهر |سنه |عام )*$"
)  # fmt: skip
_NUMBER = r"\d{1,3}|one|two|three|four|five|six|seven|eight|nine|ten|twelve|few|couple of|several"
_UNIT = r"(?:day|week|weekend|fortnight|month|quarter|season|year|decade)s?"
# "last month", "the first three months", "a year ago", "Ramadan". "By quarter" is no date.
_NAMED = re.compile(
    rf"\b(?:{_YEAR}|q\s?[1-4]|[1-4]q|h[12]|[12]h|fy\s?'?\d\d(?:\d\d)?|{_MONTHS}|"
    rf"(?:{_ORDINAL}|past|previous|prior|preceding|this|current|next|coming|latest|trailing|same|"
    rf"the|that|whole|entire)\s+(?:(?:calendar|fiscal|financial|full|complete|whole|{_NUMBER})\s+)*"
    rf"{_UNIT}|(?:{_ORDINAL}|past|this|next)\s+(?:half|halves)|{_UNIT} \d{{1,2}}|"
    rf"(?:{_NUMBER}|a) {_UNIT} (?:ago|earlier|before)|"
    r"yesterday|today|tomorrow|tonight|daily|weekly|monthly|yearly|annual(?:ly)?|"
    r"(?:by|per|each|every) (?:day|week|month|year)|"
    r"(?:year|month|quarter|week)[- ]to[- ]date|[ymq]td|year[- ]o(?:n|ver)[- ]year|yoy|"
    r"spring|summer|autumn|winter|ramadan|eid|christmas|easter|holidays?|black friday|new year|"
    r"weekends?|(?:mon|tues|wednes|thurs|fri|satur|sun)days?)\b"
    r"|(?<![\d,.])\d{1,2}[/.]\d{1,2}(?:[/.]\d{2,4})?(?![\d,%])"
)
_AR_UNIT = r"(?:ال)?(?:يوم|يومين|ايام|اسبوع|اسبوعين|اسابيع|شهر|شهرين|شهور|اشهر|ربع|ربعين|ارباع|نصف|سنه|سنتين|سنوات|عام|عامين|اعوام)"  # noqa: E501
_NAMED_AR = re.compile(
    rf"(?<!\w)[وفبلك]{{0,2}}{_AR_UNIT}\s+(?:\w+\s+){{0,2}}?(?:ال)?(?:ماضي|ماضيه|ماضيين|فائت|فائته|فايت|"
    r"سابق|سابقه|حالي|حاليه|جاري|قادم|قادمه|مقبل|منصرم|اخير|اخيره|اخيرين|اول|اولي|ثاني|ثانيه|ثالث|"
    r"رابع)(?!\w)"
    rf"|(?<!\w)[وفبلك]{{0,2}}(?:هذا|هذه|نفس|اخر|طوال)\s+(?:\w+\s+)?{_AR_UNIT}(?!\w)"
    rf"|(?<!\w)قبل\s+{_AR_UNIT}(?!\w)"
    rf"|{arabic('يناير', 'فبراير', 'مارس', 'ابريل', 'مايو', 'يونيو', 'يوليو', 'اغسطس', 'سبتمبر', 'اكتوبر', 'نوفمبر', 'ديسمبر', 'شباط', 'اذار', 'نيسان', 'ايار', 'حزيران', 'تموز', 'ايلول', 'امس', 'غدا', 'رمضان', 'العيد', 'صيف', 'شتاء', 'خريف', 'شهريا', 'شهريه', 'سنويا', 'سنويه', 'اسبوعيا', 'اسبوعيه', 'يوميا', 'يوميه', 'الاثنين', 'الثلاثاء', 'الاربعاء', 'الخميس', 'الجمعه', 'السبت', 'الاحد', 'عطله', 'عطلات', 'اعياد')}"  # noqa: E501
    r"|(?<!\w)(?:اليوم)(?!\w)"
)  # fmt: skip
# "May" is a month after a preposition, beside another month or before a sales word, and
# never in "May we ...", "may be", "may fall".
_VERB = (
    r"(?:we|i|you|it|they|he|she|the|our|be|have|not|also|still|even|well|need|fall|drop|rise|"
    r"grow|increase|decrease|continue|change|exceed|reach|affect|cause|lead|want|go|get|help|"
    r"require|happen)\b"
)
_MAY = re.compile(
    rf"\b(?:in|of|during|for|since|until|till|by|before|after|from|to|and|or|vs\.?|versus|with|"
    rf"than|last|next|this|early|late|mid|end|on|through|between|compare|{_MONTHS}|"
    rf"\d{{1,2}}(?:st|nd|rd|th)?)[\s-]+may\b(?!\s+{_VERB})"
    rf"|\bmay(?:'s|\s+(?:\d|and\s+(?:{_MONTHS})|to\s+(?:{_MONTHS})|vs|versus|with|compared))"
    r"|\bmay\s+(?:net\s+|total\s+)?(?:sales|revenues?|orders?|figures?|results?|invoices?|"
    rf"receivables?)\b(?!\s+(?:\w+\s+)?{_VERB})"
    r"|\bhow (?:did|was|were|is) may\b(?!\s+(?:we|i|you|it|they|be)\b)"
    r"|[\u0600-\u06ff]\s+may(?!\w)"
)
_NOW = re.compile(rf"\b(?:as of |up to )?(?:today|now|right now|at present|to date)\b|{_AR_NOW}")


def _rest(text: str) -> tuple[str, int, bool]:
    """``text`` without its written dates, how many periods they are, and whether one of
    them is only a boundary."""

    count, bounded = 0, False
    parts: list[str] = []
    at = 0
    for m in _WRITTEN.finditer(text):
        ranged = re.search(_RANGE + _PART, m.group(0)) or re.search(
            r"\bbetween (?:the )?$", text[: m.start()]
        )
        # "January 2026 to March 2026" is one range written with two years.
        if not (count and re.fullmatch(_RANGE, text[at : m.start()])):
            count += 1 if ranged else len(re.findall(_PART, m.group(0))) or 1
            bounded = bounded or bool(_BOUND.search(text[: m.start()]))
        parts.append(text[at : m.start()])
        at = m.end()
    return " ".join([*parts, text[at:]]), count, bounded


def _any(text: str) -> bool:
    return bool(
        _NAMED.search(text) or _NAMED_AR.search(text) or _MAY.search(text)
        or in_numbers(text) or impossible(text)
    )  # fmt: skip


def named(question: str) -> bool:
    """Whether the question names a date, a period or a relative time ("last month")."""

    return _any(plain(question))


def beyond_today(question: str) -> bool:
    """Whether it names a date other than today: "outstanding right now" names none."""

    return _any(_NOW.sub(" ", plain(question)))


def without(text: str) -> str:
    """``text`` (already ``plain``) without the dates it names, "than the month before" too."""

    text = _DAYS.sub(" ", _PERIOD_BEFORE.sub(" ", _YEAR_EARLIER.sub(" ", text)))
    rest, _, _ = _rest(_CALLED.sub("", text))
    for pattern in (_NAMED, _NAMED_AR, _MAY):
        rest = pattern.sub(" ", rest)
    return rest


# A number in figures: "20255", "12.5", "3-7"; not one that is part of a word or a percentage.
_FIGURES = re.compile(r"(?<![\w.,-])\d+(?:[.,/-]\d+)*(?![\w%])")


def numbers_left(text: str) -> set[str]:
    """The numbers of ``text`` (already ``plain``) that belong to none of its dates."""

    return set(_FIGURES.findall(without(_DAYS.sub(" ", _english_months(text.translate(DIGITS))))))


def digits_left(text: str) -> bool:
    """Whether ``text`` (already ``plain``) holds any digit once its dates are taken out: a
    percentage, an end of a range or a tolerance, which ``numbers_left`` does not count."""

    rest = without(_DAYS.sub(" ", _english_months(text.translate(DIGITS))))
    return any(c.isdigit() for c in rest)


def unread(question: str, comparison: bool) -> bool:
    """Whether the periods read are not all, or not exactly, the dates the question names:
    one is left over or is only a boundary, one side of a comparison is missing, or there are
    more than the two a brief reads."""

    found = len(extract_periods(question))
    rest, written, bounded = _rest(_english_months(plain(question)))
    if bounded or found > 2 or _any(rest):
        return True
    if found == 0:
        return written > 0
    return found == 1 and (comparison or written > 1)


# -- the periods they mean -----------------------------------------------------------------------


@dataclass(frozen=True)
class Asked:
    """The periods a question asks for, in the order it names them, and how each was found."""

    periods: tuple[Period, ...] = ()  # none: it names no date
    latest: bool = False  # written without a year: the latest that the data covers in full
    relative: bool = False  # counted back from the last day of the data ("last quarter")
    before: bool = False  # the first one was not named: it is the period before the other
    bounded: bool = False  # "since January 2026", "until May 2026": one stretch of days


_YEARLESS = re.compile(
    rf"\b(?:q\s?(?P<q>[1-4])|h(?P<h>[12])|(?P<o>first|second|third|fourth|1st|2nd|3rd|4th) "
    rf"(?P<u>quarters?|half)|(?P<m>{_MONTHS}|may))\b\.?(?!,? ?(?:of |in )?{_YEAR}\b)"
)
_ORDINALS = {"first": 1, "1st": 1, "second": 2, "2nd": 2, "third": 3, "3rd": 3, "fourth": 4,
             "4th": 4}  # fmt: skip
_FIRST_LETTERS = (
    "jan",
    "feb",
    "mar",
    "apr",
    "may",
    "jun",
    "jul",
    "aug",
    "sep",
    "oct",
    "nov",
    "dec",
)
# "للربع الأول" (for the first quarter) is "الربع الأول".
_AR_FOR = re.compile(r"(?<!\w)لل(?=(?:ربع|نصف|شهر|عام|سنة|سنه|فترة|فتره)(?!\w))")
# "June 25", "June 205": a day, a year or a slip. No month is read from it.
_MONTH_AND_NUMBER = re.compile(rf"\b(?:{_MONTHS}|may)\b\.?,? (?:of |in )?\d")
_LONE_YEAR = re.compile(rf"(?<![\d,.-]){_YEAR}(?![\d,]\d|-\d)")
_YEARS_RANGE = re.compile(
    rf"(?<!\d)({_YEAR})\s*(?:[-\u2013\u2014]|\b(?:to|through|until|till?)\b)\s*({_YEAR})(?!\d)"
)
_SINCE = re.compile(r"\b(?:since|from)\s+(?:the )?(?:start of |beginning of )?$|(?<!\w)منذ\s+$")
_ONWARD = re.compile(r"^\s*(?:onwards?|on|and later|until now|to date|up to now)\b")
_AFTER = re.compile(r"\bafter\s+(?:the )?(?:end of )?$|(?<!\w)بعد\s+$")
_UNTIL = re.compile(r"\b(?:until|till|up to|through)\s+(?:the )?(?:end of )?$|(?<!\w)حتي\s+$")
_BEFORE = re.compile(r"\b(?:before|prior to)\s+(?:the )?$|(?<!\w)قبل\s+$")
_YEAR_EARLIER = re.compile(
    r"\byear[- ]o(?:n|ver)[- ]year\b|\byoy\b|\b(?:the )?same (?:period|month|quarter|time) "
    r"(?:of |in )?(?:the )?(?:last|previous|prior|preceding) year\b|"
    r"\b(?:a|one) year (?:earlier|ago|before)\b|"
    r"\b(?:last|the previous|the prior) year's (?:same )?(?:period|month|quarter)\b"
)
_PERIOD_BEFORE = re.compile(
    r"\b(?:with|to|than|against|versus|vs\.?|on|from|over) (?:the )?"
    r"(?:month|quarter|year|period|one) (?:before|earlier)\b"
    r"|\b(?:the )?(?:previous|prior|preceding) (?:month|quarter|year|period)\b"
    r"|\b(?:month|quarter)[- ]o(?:n|ver)[- ](?:month|quarter)\b"
    r"|(?<!\w)[بل]?(?:ال)?(?:شهر|ربع|فتره) (?:ال)?(?:سابق|سابقه)(?!\w)"
)
_ON_DAYS = r"\d{1,2}(?:st|nd|rd|th)?"
_DAYS = re.compile(
    rf"\b{_ON_DAYS}(?:(?:{_RANGE}|\s+and\s+){_ON_DAYS})?\s+(?:of\s+)?(?:{_MONTHS}|may)\b\.?"
    rf"|\b(?:{_MONTHS}|may)\b\.?\s+(?:the\s+)?{_ON_DAYS}(?:(?:{_RANGE}|\s+and\s+){_ON_DAYS})?\b"
)
# "By month" and "over time" ask for steps, not for a date.
_STEPS = re.compile(
    r"\b(?:daily|weekly|monthly|quarterly|yearly|(?:by|per|each|every) (?:day|week|month|quarter|"
    r"year)|(?:month|quarter|year) by (?:month|quarter|year))\b"
)


def _numbered(m: re.Match[str]) -> tuple[str, int]:
    if m["m"]:
        return "month", _FIRST_LETTERS.index(m["m"][:3]) + 1
    if m["o"]:
        return ("half" if m["u"] == "half" else "quarter"), _ORDINALS[m["o"]]
    return ("quarter", int(m["q"])) if m["q"] else ("half", int(m["h"]))


def _of_year(unit: str, number: int, year: int) -> Period | None:
    months = {"month": 1, "quarter": 3, "half": 6}[unit]
    last = number * months
    return span((year, last - months + 1), (year, last)) if last <= 12 else None


def _yearless(text: str, found: list[Period]) -> list[tuple[str, int]]:
    """The months, quarters and halves written without a year that no period read covers."""

    may = [(m.start(), m.end()) for m in _MAY.finditer(text)]
    out = []
    for m in _YEARLESS.finditer(text):
        if m["m"] == "may" and not any(a <= m.start() < b for a, b in may):
            continue  # "may we"
        unit, number = _numbered(m)
        own = _of_year(unit, number, 2000)
        if own is None or any(
            own.start.month in (p.start.month, p.end.month)
            or own.end.month in (p.start.month, p.end.month)
            for p in found
        ):
            continue
        out.append((unit, number))
    return list(dict.fromkeys(out))


def _in_years(parts: list[tuple[str, int]], year: int) -> list[Period]:
    """The parts, the last one in ``year``: "from December to January" starts the year before."""

    out: list[Period] = []
    for unit, number in reversed(parts):
        later = out[0] if out else None
        period = _of_year(unit, number, later.start.year if later else year)
        if period and later and unit == "month" and period.start > later.start and len(parts) == 2:
            period = _of_year(unit, number, later.start.year - 1)
        if period is not None:
            out.insert(0, period)
    return out


def _latest(parts: list[tuple[str, int]], first: date, last: date) -> list[Period]:
    """Those parts of the latest year whose days the data all covers."""

    for year in range(last.year, first.year - 1, -1):
        found = _in_years(parts, year)
        if len(found) == len(parts) and all(
            p.end <= last and p.start >= first.replace(day=1) for p in found
        ):
            return found
    return []


def _limited(text: str, first: date, last: date) -> list[Period] | None:
    """The days "since", "until", "before" or "after" one written period; None for other
    words around it ("early May 2026", "except Q1 2026")."""

    dated = list(_WRITTEN.finditer(text))
    written = dated or list(_LONE_YEAR.finditer(text))
    if len(written) != 1:
        return None
    m = written[0]
    # A written date that is not read is not its year instead: "up to 31 April 2025".
    found = extract_periods(m.group(0)) if dated else [
        p for y in _LONE_YEAR.findall(m.group(0)) if (p := span((int(y), 1), (int(y), 12)))
    ]  # fmt: skip
    if len(found) != 1:
        return None
    at, before, after = found[0], text[: m.start()], text[m.end() :]
    if _SINCE.search(before) and ("since" in before or "منذ" in before or _ONWARD.search(after)):
        start, end = at.start, last
    elif _AFTER.search(before):
        start, end = at.end + timedelta(days=1), last
    elif _UNTIL.search(before):
        start, end = first, at.end
    elif _BEFORE.search(before):
        start, end = first, at.start - timedelta(days=1)
    else:
        return None
    return [day_period(start, end)] if start <= end else None


def _years(text: str, found: list[Period], change: bool) -> list[Period]:
    """The whole years named by themselves: one, two set side by side, or a run of them."""

    text = _WRITTEN.sub(" ", text)
    if ranged := _YEARS_RANGE.search(text):
        first, last = int(ranged[1]), int(ranged[2])
        if first < last:
            if not change:
                return [p] if (p := span((first, 1), (last, 12))) else []
            return [p for y in range(first, last + 1) if (p := span((y, 1), (y, 12)))]
    held = {y for p in found for y in (p.start.year, p.end.year)}
    names = dict.fromkeys(int(y) for y in _LONE_YEAR.findall(text))
    return [p for y in names if y not in held and (p := span((y, 1), (y, 12)))]


def resolve(question: str, first: date, last: date, change: bool = False) -> Asked | None:
    """The periods ``question`` asks for, given the days the sales records cover; None when a
    date in it stays unread, or does not exist. ``change``: it asks how a figure moved, so that
    one month or quarter alone is set beside the one before it."""

    if impossible(question):
        return None
    question = _AR_FOR.sub("\u0627\u0644", question.translate(DIGITS))
    text = _english_months(plain(question))
    steps = _STEPS.sub(" ", text)
    yearly = bool(_YEAR_EARLIER.search(steps))
    beside = bool(_PERIOD_BEFORE.search(steps))
    steps = _PERIOD_BEFORE.sub(" ", _YEAR_EARLIER.sub(" ", steps))
    if _bounded(steps):
        limited = _limited(steps, first, last)
        if not limited or yearly or beside:
            return None
        return Asked(tuple(limited), bounded=True)
    found = extract_periods(question)
    days = _yearless_days(question, first, last)
    if days is None:
        return None
    if days:
        found, steps = [m.period for m in days if m.period], _without_days(steps, days)
    left = _WRITTEN.sub(" ", steps)
    if (left != steps and not found) or in_numbers(left) or _MONTH_AND_NUMBER.search(left):
        return None  # a date is written there, and it was not read
    yearless = _yearless(steps, found)
    years = _years(steps, found, change)
    rest = _LONE_YEAR.sub(" ", _YEARLESS.sub(" ", left))
    latest, relative = bool(days), False
    if yearless:
        if found or len(years) > 1:
            return None
        placed = (
            _in_years(yearless, years[0].start.year) if years else _latest(yearless, first, last)
        )
        if not placed:
            return None
        latest, found = not years, _joined(steps, placed, change)
    elif years:
        if found:
            return None
        found = years
    if _any(rest):
        counted = natural_relative_period(question, last)
        if found or counted is None or len(_NAMED.findall(rest)) > 1:
            return None
        found, relative = [counted], True
    asked = Asked(tuple(found), latest=latest, relative=relative)
    if len(found) == 1 and (yearly or beside or change):
        other = _year_earlier(found[0]) if yearly else next_to(found[0], -1)
        if other is not None:
            return replace(asked, periods=(other, found[0]), before=True)
    return asked if not (yearly or beside) or len(found) == 1 else None


def _yearless_days(question: str, first: date, last: date) -> list[DayMention] | None:
    """The days written without a year ("5 March", "3 to 17 March"), each in the latest year
    whose days the data holds; none when every day has its year; None when they cannot be placed
    or their range runs backwards."""

    text = english_dates(plain(question))
    open_ = [m for m in day_mentions(text) if m.period is None]
    if not open_:
        return []
    if re.search(rf"\b{_YEAR}\b", text) or any(_BOUND.search(text[: m.start]) for m in open_):
        return None
    for year in range(last.year, first.year - 1, -1):
        placed = day_mentions(f"{text} ; {year}")
        if placed and all(m.period and first <= m.period.start and m.period.end <= last
                          for m in placed):  # fmt: skip
            # "Since 5 March" and "from 5 March" name only where a stretch begins.
            begins = any(m.period and m.period.start == m.period.end
                         and _SINCE.search(text[: m.start]) for m in placed)  # fmt: skip
            return None if begins else placed
    return None


def _without_days(text: str, days: list[DayMention]) -> str:
    """``text`` without its days; the month they are of belongs to them."""

    return " " if not days else _DAYS.sub(" ", text)


def _bounded(text: str) -> bool:
    return any(
        _BOUND.search(text[: m.start()]) or (_SINCE.search(text[: m.start()])
                                             and _ONWARD.search(text[m.end() :]))
        for pattern in (_WRITTEN, _LONE_YEAR, _YEARLESS)
        for m in pattern.finditer(text)
    )  # fmt: skip


def _joined(text: str, placed: list[Period], change: bool) -> list[Period]:
    """ "Between January and March" is one run of months, unless a change between its two ends is
    asked for."""

    if len(placed) != 2 or change:
        return placed
    parts = list(_YEARLESS.finditer(text))
    between = text[parts[0].end() : parts[-1].start()]
    ranged = re.fullmatch(_RANGE, between) or (
        re.fullmatch(r"\s*and\s*(?:the )?", between)
        and re.search(r"\bbetween (?:the )?$", text[: parts[0].start()])
    )
    a, b = placed
    whole = span((a.start.year, a.start.month), (b.end.year, b.end.month)) if ranged else None
    return [whole] if whole else placed


def _year_earlier(period: Period) -> Period | None:
    a, b = period.start, period.end
    if period.kind == "days":
        return None
    return span((a.year - 1, a.month), (b.year - 1, b.month))


_AR_MONTHS = dict(
    zip(
        ("يناير", "فبراير", "مارس", "ابريل", "مايو", "يونيو", "يوليو", "اغسطس", "سبتمبر", "اكتوبر",
         "نوفمبر", "ديسمبر"),
        ("january", "february", "march", "april", "may", "june", "july", "august", "september",
         "october", "november", "december"),
        strict=True,
    )
)  # fmt: skip
_AR_QUARTERS = {"الاول": "q1", "الثاني": "q2", "الثالث": "q3", "الرابع": "q4"}
_AR_HALVES = {"الاول": "h1", "الثاني": "h2"}

# "The month of June", "the year 2026": the noun belongs to the date.
_CALLED = re.compile(
    rf"\b(?:months? of|year|years) (?=(?:{_MONTHS}|may|{_YEAR})\b)"
    rf"|(?<!\w)(?:ال)?(?:شهر|عام|سنه) (?=(?:{'|'.join(_AR_MONTHS)}|{_MONTHS}|{_YEAR})(?!\w))"
)


def _english_months(text: str) -> str:
    """Arabic months, quarters and halves as the English forms ``_WRITTEN`` knows."""

    text = re.sub(
        r"(?<!\w)([وفبل]?)(?:ال)?ربع (الاول|الثاني|الثالث|الرابع)(?: من)?(?: عام| سنه)?",
        lambda m: f"{'and ' if m.group(1) == 'و' else ''}{_AR_QUARTERS[m.group(2)]}",
        text,
    )
    text = re.sub(
        r"(?<!\w)[فبل]?(?:ال)?نصف (الاول|الثاني)(?: من)?(?: عام| سنه)?",
        lambda m: _AR_HALVES[m.group(1)],
        text,
    )
    return re.sub(
        rf"(?<!\w)(و?)({'|'.join(_AR_MONTHS)})(?: من)?(?: عام| سنه)?(?!\w)",
        lambda m: f"{'and ' if m.group(1) else ''}{_AR_MONTHS[m.group(2)]}",
        text,
    )


__all__ = ["Asked", "beyond_today", "digits_left", "named", "resolve", "unread", "without"]
