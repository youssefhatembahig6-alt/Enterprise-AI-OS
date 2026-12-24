"""Dates that no calendar holds: "31 June 2025", "2025-02-30", "Q5 2025", "الربع الخامس".

An employee who writes one means some real date, and only they know which. It is never read as
"no date", which would answer for every day of the data, nor as the month or the year that is
left of it. ``impossible`` finds them in English, Arabic and numbers; a date that is real but not
certain ("05/06/2025") is not one of them.
"""

from __future__ import annotations

import calendar
import re
from dataclasses import dataclass
from datetime import date
from typing import Literal

from app.consultant.amounts import DIGITS
from app.consultant.words import plain
from app.reporting.router import english_dates

_NAMES = ("january", "february", "march", "april", "may", "june", "july", "august", "september",
          "october", "november", "december")  # fmt: skip
_MONTH = "|".join((*_NAMES, *(n[:3] for n in _NAMES), "sept"))
_YEAR = r"(?:19|20)\d\d"
_ORDINALS = {
    "zeroth": 0, "third": 3, "fourth": 4, "fifth": 5, "sixth": 6, "seventh": 7, "eighth": 8,
    "ninth": 9, "tenth": 10, "eleventh": 11, "twelfth": 12, "thirteenth": 13, "fourteenth": 14,
    "fifteenth": 15,
}  # fmt: skip
_NUMBERS = {"zero": 0, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10}
_ORD = rf"(?:{'|'.join(_ORDINALS)}|\d{{1,2}}(?:st|nd|rd|th))"
_AR_ORDINALS = {
    "صفر": 0,
    "ثالث": 3,
    "رابع": 4,
    "خامس": 5,
    "سادس": 6,
    "سابع": 7,
    "ثامن": 8,
    "تاسع": 9,
    "عاشر": 10,
}
_AR_PART = {"ربع": "q", "نصف": "h", "شهر": "month "}
_AR_OF = r"(?:\s+من)?(?:\s+(?:ال)?(?:عام|سنه))?"
_AR_ORDINAL = re.compile(
    rf"(?<!\w)[وفبلك]{{0,2}}(?:ال|ل)?(ربع|نصف|شهر)\s+(?:ال)?({'|'.join(_AR_ORDINALS)})(\s+عشر)?(?!\w)"
    rf"{_AR_OF}"
)
_AR_NUMBER = re.compile(
    rf"(?<!\w)[وفبلك]{{0,2}}(?:ال|ل)?(ربع|نصف|شهر)\s+(?:رقم\s+)?(?:ال)?(\d{{1,2}})(?!\d){_AR_OF}"
)

# Written in numbers. A part that belongs to a longer number or word is none of these.
_YMD = re.compile(rf"(?<![\w/.-])({_YEAR})([-/.])(\d{{1,2}})\2(\d{{1,2}})(?![\w/-]|\.\d)")
_DMY = re.compile(rf"(?<![\w/.-])(\d{{1,2}})([-/.])(\d{{1,2}})\2({_YEAR}|\d\d)(?![\w/-]|\.\d)")
_YM = re.compile(rf"(?<![\w/.-])({_YEAR})[-/.](\d{{1,2}})(?![\w/-]|\.\d)")
_MY = re.compile(rf"(?<![\w/.-])(\d{{1,2}})[-/.]({_YEAR})(?![\w/-]|\.\d)")
_NUMERIC = (_YMD, _DMY, _YM, _MY)

_DAY_MONTH = re.compile(
    rf"(?<![\w/.])(\d{{1,2}})(st|nd|rd|th)?[ -]?(?:day )?(?:of )?(?:the month of )?({_MONTH})\b\.?"
    rf"(?:[,-]? ?(?:of |in )?({_YEAR})\b)?"
)
_MONTH_DAY = re.compile(
    rf"\b({_MONTH})\b\.? (?:the )?(\d{{1,2}})(st|nd|rd|th)?(?![\d:])\b"
    rf"(?:,? ?(?:of |in )?({_YEAR})\b)?"
)
_COUNT = re.compile(
    r"\b(?:top|bottom|best|worst|first|last|largest|biggest|smallest|highest|lowest|leading|our|the)"
    r"\s+$"
)
_ON = re.compile(r"\bon (?:the )?$")
_UNITS = {"q": ("quarter", 4), "quarter": ("quarter", 4), "h": ("half", 2), "half": ("half", 2),
          "month": ("month", 12)}  # fmt: skip
_NUMBERED = re.compile(
    rf"(?<![a-z])(?P<a>[qh]) ?-?(?P<n>\d{{1,2}})(?={_YEAR}(?!\d)|(?!\d))"
    r"|(?<![\w.,])(?P<n2>\d{1,2}) ?(?P<b>[qh])(?![a-z0-9])"
    r"|\b(?P<c>quarter|half|month) (?:number |no\.? ?|# ?)?"
    rf"(?P<n3>\d{{1,2}}(?![\d,.:]*\d)|(?:{'|'.join(_NUMBERS)})\b)"
    rf"|\b(?P<o>{_ORD}) (?:(?:fiscal|financial|calendar|full) )?(?P<d>quarter|half|month)\b"
)
_YEAR_BEFORE = re.compile(rf"(?:\b{_YEAR}|\bfy ?'?\d\d(?:\d\d)?)[ ,/-]*(?:(?:the|in) )*$")
_YEAR_AFTER = re.compile(rf"^[ ,/-]*(?:(?:of|in|from) )?(?:the )?(?:year |fy ?)?{_YEAR}(?!\d)")
# Without a year beside it, "Q5" is a time after such a word or before a word for sales.
_WHEN = re.compile(
    r"(?:^|\b(?:in|for|during|since|until|till|to|and|or|with|from|than|vs\.?|versus|between|"
    r"through|by|before|after|compare)|,)\s*(?:the )?$"
)
_THEN = re.compile(
    r"^\s*(?:$|[?.!,;:)]|(?:and|or|to|with|vs\.?|versus|than|compared|sales|revenues?|turnover|net|"
    r"total|orders|figures|results)\b)"
)
_BESIDE = 40  # how many characters before or after a part are read for what it belongs to
_RELATIVE = re.compile(
    r"\b(?:last|past|this|previous|next|current|coming|latest|prior|each|every|per|a|by)\s+$"
)


@dataclass(frozen=True)
class Unreal:
    """A date that does not exist, by the name it was given."""

    name: str
    unit: Literal["day", "month", "quarter", "half"]
    month: int = 0  # of a day: the month that has no such day
    year: int | None = None


def _one_form(text: str) -> str:
    """The text in lower case with its Arabic months, quarters and digits in English."""

    def part(m: re.Match[str], number: int) -> str:
        return f" {_AR_PART[m[1]]}{number} "

    text = plain(text.translate(DIGITS))
    text = _AR_ORDINAL.sub(lambda m: part(m, _AR_ORDINALS[m[2]] + (10 if m[3] else 0)), text)
    text = _AR_NUMBER.sub(lambda m: part(m, int(m[2])), text)
    return " ".join(english_dates(text).lower().split())


def _month_number(name: str) -> int:
    return next(n for n, full in enumerate(_NAMES, 1) if full.startswith(name[:3]))


def _real(year: int, month: int, day: int) -> bool:
    try:
        date(year, month, day)
    except ValueError:
        return False
    return True


def _days(month: int, year: int | None) -> int:
    return calendar.monthrange(year or 2000, month)[1]  # 2000 was a leap year


def _around(text: str, m: re.Match[str]) -> tuple[str, str]:
    return text[max(0, m.start() - _BESIDE) : m.start()], text[m.end() : m.end() + _BESIDE]


def _in_numbers(text: str) -> list[Unreal]:
    out = []
    for m in _YMD.finditer(text):
        year, month, day = int(m[1]), int(m[3]), int(m[4])
        if not _real(year, month, day):
            out.append(Unreal(m[0], "day", month if 1 <= month <= 12 else 0, year))
    for m in _DMY.finditer(text):
        a, b, year = int(m[1]), int(m[3]), int(m[4]) + (2000 if len(m[4]) == 2 else 0)
        if not _real(year, b, a) and not _real(year, a, b):  # the month may come first
            month = next((n for n in (b, a) if 1 <= n <= 12), 0)
            out.append(Unreal(m[0], "day", month, year))
    for m in _YM.finditer(text):
        year, month = int(m[1]), int(m[2])
        if month == 0 or 12 < month <= year % 100:  # "2025-26" is two years
            out.append(Unreal(m[0], "month", 0, year))
    for m in _MY.finditer(text):
        if not 1 <= int(m[1]) <= 12:
            out.append(Unreal(m[0], "month", 0, int(m[2])))
    return out


def _by_name(text: str) -> list[Unreal]:
    """ "31 June 2025", "February 29, 2025": a day that its month does not have."""

    years = {int(y) for y in re.findall(rf"\b{_YEAR}\b", text)}
    lone = years.pop() if len(years) == 1 else None
    out = []
    for m in _DAY_MONTH.finditer(text):
        day, month = int(m[1]), _month_number(m[3])
        year = int(m[4]) if m[4] else lone
        if m[4] is None and not m[2] and (day > 31 or m[3] == "may"):
            continue  # "our 40 June orders", "the top 5 may change"
        if not m[2] and _COUNT.search(_around(text, m)[0]) and day > 31:
            continue
        if not 1 <= day <= _days(month, year):
            shown = f"{day} {_NAMES[month - 1].title()}" + (f" {year}" if year else "")
            out.append(Unreal(shown, "day", month, year))
    for m in _MONTH_DAY.finditer(text):
        day, month = int(m[2]), _month_number(m[1])
        year = int(m[4]) if m[4] else None
        # "June 45" alone may be a year; "June 31" is a day that June does not have.
        told = m[4] or m[3] or 29 <= day <= 31 or day == 0 or _ON.search(_around(text, m)[0])
        if told and not 1 <= day <= _days(month, year):
            shown = f"{day} {_NAMES[month - 1].title()}" + (f" {year}" if year else "")
            out.append(Unreal(shown, "day", month, year))
    return out


def _by_number(text: str) -> list[Unreal]:
    """ "Q5 2025", "the third half of 2025", "month 13": more parts than a year has."""

    out = []
    for m in _NUMBERED.finditer(text):
        letter = m["a"] or m["b"] or m["c"] or m["d"]
        unit, most = _UNITS[letter]
        word = m["o"]
        if word:
            number = _ORDINALS[word] if word in _ORDINALS else int(re.sub(r"\D", "", word))
        else:
            told = m["n"] or m["n2"] or m["n3"]
            number = _NUMBERS[told] if told in _NUMBERS else int(told)
        if 1 <= number <= most:
            continue
        before, after = _around(text, m)
        beside = _YEAR_AFTER.search(after) or _YEAR_BEFORE.search(before)
        if not beside and (
            word or m["n2"] or _RELATIVE.search(before)
            or not (_WHEN.search(before) and _THEN.search(after))
        ):  # fmt: skip
            continue
        year = int(found[0]) if beside and (found := re.findall(_YEAR, beside[0])) else None
        name = {"quarter": f"Q{number}", "half": f"H{number}", "month": f"month {number}"}[unit]
        of = " of" if unit == "month" and year else ""
        out.append(Unreal(name + (f"{of} {year}" if year else ""), unit, 0, year))  # type: ignore[arg-type]
    return out


def impossible(text: str) -> tuple[Unreal, ...]:
    """Every date in ``text`` that does not exist, each once."""

    text = _one_form(text)
    return tuple(dict.fromkeys((*_in_numbers(text), *_by_name(text), *_by_number(text))))


def in_numbers(text: str) -> bool:
    """Whether a date is written in numbers alone ("06/2025", "30.06.2025")."""

    return any(p.search(text) for p in _NUMERIC)


__all__ = ["Unreal", "impossible", "in_numbers"]
