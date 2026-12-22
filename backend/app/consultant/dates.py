"""The dates a question names, and whether the report parser accounts for every one.

``extract_periods`` reads a month, quarter or range written with its year. A date it leaves
over ("in May", "last month", "the first quarter", "since Q1 2026") must be reported as not
read: the answer would otherwise be for other periods than the employee asked about. Working
those periods out is not done here.
"""

from __future__ import annotations

import re

from app.consultant.words import arabic, plain
from app.reporting.router import extract_periods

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
_LISTED = r"\s*(?:,\s*(?:and|or)\b|,|&|/|\+|\b(?:and|or|vs\.?|versus|with)\b)\s*(?:the )?"
_RANGE = r"\s*(?:[-\u2013\u2014]|\b(?:to|through|thru|until|till?|الي|حتي)\b)\s*(?:the )?"
# One or more parts that share the year at the end: "Q1", "July to September", "May and June".
_WRITTEN = re.compile(
    rf"\b\d{{4}}-\d\d-\d\d\b|\b{_PART}(?:(?:{_LISTED}|{_RANGE}){_PART})*,?\s*(?:of |in )?{_YEAR}\b"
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
    return bool(_NAMED.search(text) or _NAMED_AR.search(text) or _MAY.search(text))


def named(question: str) -> bool:
    """Whether the question names a date, a period or a relative time ("last month")."""

    return _any(plain(question))


def beyond_today(question: str) -> bool:
    """Whether it names a date other than today: "outstanding right now" names none."""

    return _any(_NOW.sub(" ", plain(question)))


def without(text: str) -> str:
    """``text`` (already ``plain``) without the dates it names."""

    rest, _, _ = _rest(text)
    for pattern in (_NAMED, _NAMED_AR, _MAY):
        rest = pattern.sub(" ", rest)
    return rest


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


__all__ = ["beyond_today", "named", "unread", "without"]
