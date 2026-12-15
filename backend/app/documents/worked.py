"""Worked-out sentences in document answers: a figure, a date or a time slot that the
documents do not state but that follows from their rules and the employee's own case.

Every published document sentence is an exact quote that the checker confirms entails it.
The checker cannot do arithmetic, so "USD 1.8 million over 18 months is USD 100,000 a month"
or "BD5 after 31 December 2026 is 7 January 2027" used to be left out. Here the model
states the calculation as data (``calc``) next to its quote; fixed rules then:

* take every argument only from the sentence's own quote or the question (an amount, a
  date, a day range "Sunday-Thursday", a window "10:00-15:00");
* recompute the result (four operations, the Nth business day after a date, the next
  allowed day and time) and compare it with the one the model gave;
* require the sentence to show its working: each amount argument and the result appear in
  its text, and it has no other number that neither the quote nor the question gives.

A sentence that passes is published with its quote as the citation and is not sent to the
checker; one that fails gets feedback like any refused sentence. Nothing here reads more
than the sentence, its quote and the question, so it cannot widen what an employee sees.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

OPS = ("add", "subtract", "multiply", "divide", "business_day", "next_allowed", "days_between")
_ARITHMETIC = ("add", "subtract", "multiply", "divide")
MAX_ARGS = 4

_SCALE = {
    "thousand": Decimal(1000),
    "k": Decimal(1000),
    "million": Decimal(1_000_000),
    "m": Decimal(1_000_000),
    "mn": Decimal(1_000_000),
    "billion": Decimal(1_000_000_000),
    "bn": Decimal(1_000_000_000),
}
_AMOUNT = re.compile(
    r"(?<![\w.])(\d{1,3}(?:,\d{3})+|\d+)(\.\d+)?(?![\d,]*\d)"
    r"(?:\s*(%|percent\b|per\s+cent\b))?"
    r"(?:\s*(thousand|million|billion|bn|mn|k|m)\b)?",
    re.I,
)
_DAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
_MONTH_NAMES = (
    "january february march april may june july august september october november december"
)
_MONTHS = _MONTH_NAMES.split()
_MONTH_RE = r"(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|" + (
    r"sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
)
_DAY_MONTH_YEAR = re.compile(
    rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?{_MONTH_RE}\s*,?\s+(\d{{4}})\b", re.I
)
_MONTH_DAY_YEAR = re.compile(
    rf"\b{_MONTH_RE}\s+(\d{{1,2}})(?:st|nd|rd|th)?\s*,?\s+(\d{{4}})\b", re.I
)
_ISO = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")
_CLOCK = re.compile(r"\b([01]?\d|2[0-3]):([0-5]\d)\b")
_DASH = r"\s*(?:-|\u2013|\u2014|to|through|until)\s*"
_DAY_NAME = r"(mon(?:day)?|tue(?:s(?:day)?)?|wed(?:nesday)?|thu(?:rs(?:day)?)?|fri(?:day)?|" + (
    r"sat(?:urday)?|sun(?:day)?)"
)
_DAY_RANGE = re.compile(rf"\b{_DAY_NAME}\b{_DASH}{_DAY_NAME}\b", re.I)
_WINDOW = re.compile(rf"\b([01]?\d|2[0-3]):([0-5]\d){_DASH}([01]?\d|2[0-3]):([0-5]\d)\b", re.I)


@dataclass(frozen=True)
class Amount:
    value: Decimal
    percent: bool


@dataclass(frozen=True)
class Worked:
    """A calculation the fixed rules redid and found as the model gave it."""

    op: str
    result: Decimal | date | datetime
    percent: bool = False
    stated: str = ""  # the sentence the rules write for it

    def public(self) -> dict[str, Any]:
        shown = (
            self.result.isoformat()
            if isinstance(self.result, date | datetime)
            else f"{self.result.normalize():f}" + ("%" if self.percent else "")
        )
        return {"op": self.op, "result": shown}


class NotWorked(ValueError):
    """Why the calculation is refused, said back to the model as feedback."""


class NotShown(NotWorked):
    """The calculation holds, but the sentence does not show it as worked out (a result the
    rules did not get, or an argument left out). Where that is safe the rules write the
    sentence themselves (``stated``) rather than refuse it."""


# -- reading values ------------------------------------------------------------------------


def amounts(text: str) -> list[Amount]:
    """Every amount in the text, scaled ("USD 1.8 million" -> 1800000) and also as written
    (1.8), so an argument may be given either way."""

    out: list[Amount] = []
    for m in _AMOUNT.finditer(text):
        whole, frac, pct, scale = m.group(1), m.group(2) or "", m.group(3), m.group(4)
        try:
            raw = Decimal(whole.replace(",", "") + frac)
        except InvalidOperation:
            continue
        out.append(Amount(raw, bool(pct)))
        if scale and not pct:
            out.append(Amount(raw * _SCALE[scale.lower()], False))
    return out


def amount(arg: str) -> Amount:
    found = amounts(arg)
    if not found:
        raise NotWorked(f"argument {arg!r} is not an amount")
    return found[-1] if len(found) > 1 else found[0]  # the scaled reading when there is one


def _month(name: str) -> int:
    prefix = name.lower()[:3]
    return next(i for i, m in enumerate(_MONTHS, start=1) if m.startswith(prefix))


def a_date(arg: str) -> date:
    if m := _ISO.search(arg):
        return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    if m := _DAY_MONTH_YEAR.search(arg):
        return date(int(m.group(3)), _month(m.group(2)), int(m.group(1)))
    if m := _MONTH_DAY_YEAR.search(arg):
        return date(int(m.group(3)), _month(m.group(1)), int(m.group(2)))
    raise NotWorked(f"argument {arg!r} is not a date with day, month and year")


_DAY_MONTH = re.compile(rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?{_MONTH_RE}\b", re.I)
_MONTH_DAY = re.compile(rf"\b{_MONTH_RE}\s+(\d{{1,2}})(?:st|nd|rd|th)?\b(?!\s*,?\s*\d{{4}})", re.I)


def _day_month(arg: str) -> tuple[int, int]:
    """(month, day) of a date written without its year ("June 9", "9 June")."""

    if m := _DAY_MONTH.search(arg):
        return _month(m.group(2)), int(m.group(1))
    if m := _MONTH_DAY.search(arg):
        return _month(m.group(1)), int(m.group(2))
    raise NotWorked(f"argument {arg!r} is not a date with day and month")


def _given_day_month(month: int, day: int, sources: list[str]) -> bool:
    name = _MONTHS[month - 1][:3]
    return any(
        re.search(rf"\b{name}\w*\s+{day}(?:st|nd|rd|th)?(?!\d)", _flat(s))
        or re.search(rf"(?<!\d){day}(?:st|nd|rd|th)?\s+(?:of\s+)?{name}\w*\b", _flat(s))
        for s in sources
    )


def _days_between(args: list[str], sources: list[str]) -> Worked:
    """Days from the first date to the second. Each date is in the quote, the question or
    another passage the sentence cites; dates without a year count within one year, and
    only when the leap day cannot change the count."""

    if len(args) != 2:
        raise NotWorked("days_between takes exactly two dates")
    try:
        first, second = a_date(args[0]), a_date(args[1])
        for arg, day in zip(args, (first, second), strict=True):
            if not _given_date(day, sources):
                raise NotWorked(f"{arg!r} is in neither the quote, the question nor a cited source")
        days = (second - first).days
    except NotWorked as exc:
        if "is in neither" in str(exc):
            raise
        (m1, d1), (m2, d2) = _day_month(args[0]), _day_month(args[1])
        for arg, (m, d) in zip(args, ((m1, d1), (m2, d2)), strict=True):
            if not _given_day_month(m, d, sources):
                raise NotWorked(
                    f"{arg!r} is in neither the quote, the question nor a cited source"
                ) from None
        try:
            counts = {(date(y, m2, d2) - date(y, m1, d1)).days for y in (2001, 2004)}
        except ValueError:
            raise NotWorked("not a calendar date") from None
        if len(counts) != 1:
            raise NotWorked("give the years: the count depends on a leap day") from None
        (days,) = counts
        first, second = date(2001, m1, d1), date(2001, m2, d2)
    if days < 0:
        raise NotWorked("the first date must come before the second")
    unit = "day" if days == 1 else "days"
    stated = (
        f"{second.day} {_MONTHS[second.month - 1].title()} is {days} {unit} after "
        f"{first.day} {_MONTHS[first.month - 1].title()}."
    )
    return Worked("days_between", Decimal(days), stated=stated)


def a_time(arg: str) -> time:
    m = _CLOCK.search(arg)
    if not m:
        raise NotWorked(f"argument {arg!r} has no time (HH:MM)")
    return time(int(m.group(1)), int(m.group(2)))


def _weekday(name: str) -> int:
    prefix = name.lower()[:3]
    return next(i for i, d in enumerate(_DAYS) if d.startswith(prefix))


def weekdays(arg: str) -> frozenset[int]:
    m = _DAY_RANGE.search(arg)
    if not m:
        raise NotWorked(f"argument {arg!r} is not a range of days such as Sunday-Thursday")
    first, last = _weekday(m.group(1)), _weekday(m.group(2))
    days, day = {first}, first
    while day != last:
        day = (day + 1) % 7
        days.add(day)
    return frozenset(days)


def window(arg: str) -> tuple[time, time]:
    m = _WINDOW.search(arg)
    if not m:
        raise NotWorked(f"argument {arg!r} is not a time window such as 10:00-15:00")
    start = time(int(m.group(1)), int(m.group(2)))
    end = time(int(m.group(3)), int(m.group(4)))
    if end <= start:
        raise NotWorked(f"argument {arg!r} ends before it starts")
    return start, end


# -- where each argument comes from -------------------------------------------------------


def _flat(text: str) -> str:
    return " ".join(text.replace("*", " ").replace("_", " ").split()).lower()


def _given_amount(value: Amount, sources: list[str]) -> bool:
    return any(a.value == value.value for s in sources for a in amounts(s))


def _given_date(day: date, sources: list[str]) -> bool:
    """The day number, month and year all appear in one of the texts ("December 2026 ends
    on Thursday the 31st" gives 31 December 2026)."""

    for text_ in sources:
        flat = _flat(text_)
        if day.isoformat() in flat:
            return True
        month = _MONTHS[day.month - 1]
        has_month = re.search(rf"\b{month[:3]}\w*\b", flat)
        has_day = re.search(rf"(?<!\d){day.day}(?:st|nd|rd|th)?(?!\d)", flat)
        if has_month and has_day and str(day.year) in flat:
            return True
    return False


def _given_time(at: time, sources: list[str]) -> bool:
    return any(
        (int(m.group(1)), int(m.group(2))) == (at.hour, at.minute)
        for s in sources
        for m in _CLOCK.finditer(s)
    )


def _given_days(days: frozenset[int], quote: str) -> bool:
    return any(weekdays(m.group(0)) == days for m in _DAY_RANGE.finditer(_flat(quote)))


def _given_window(span: tuple[time, time], quote: str) -> bool:
    return any(window(m.group(0)) == span for m in _WINDOW.finditer(_flat(quote)))


# -- the calculations ----------------------------------------------------------------------


def _number(value: Decimal, percent: bool = False) -> str:
    """100000 -> "100,000"; 20.30 -> "20.3%"; at most two decimals."""

    rounded = value.quantize(Decimal("0.01")).normalize()
    if rounded == rounded.to_integral_value():
        rounded = rounded.quantize(Decimal(1))
    return f"{rounded:,f}" + ("%" if percent else "")


def _with_unit(arg: str, sources: list[str]) -> str:
    """ "18" -> "18 months" when the sources only give 18 as a number of months."""

    value = amount(arg)
    if value.percent or re.search(r"[A-Za-z]", arg):
        return arg
    given = set().union(*(units(value.value, s) for s in sources))
    if len(given) == 1 and None not in given:
        (unit,) = given
        word = next(
            m.group(1)
            for s in sources
            for m in re.finditer(rf"(?<![\d.]){re.escape(arg)}\s*-?\s*([A-Za-z]+)", s)
            if m.group(1).lower().rstrip("s")[:6] == unit
        )
        return f"{arg} {word}"
    return arg


_OP_WORDS = {"add": "plus", "subtract": "minus", "multiply": "times", "divide": "divided by"}


def _arithmetic(
    op: str, args: list[str], sources: list[str], *, as_percent: bool = False
) -> Worked:
    values = [amount(a) for a in args]
    for arg, value in zip(args, values, strict=True):
        if not _given_amount(value, sources):
            raise NotWorked(f"{arg!r} is in neither the quote nor the question")
    if op in ("multiply", "divide") and len(values) != 2:
        raise NotWorked(f"{op} takes exactly two arguments")
    if len(values) < 2:
        raise NotWorked(f"{op} takes at least two arguments")
    numbers = [v.value for v in values]
    if op == "add":
        computed = sum(numbers, Decimal(0))
    elif op == "subtract":
        computed = numbers[0] - sum(numbers[1:], Decimal(0))
    elif op == "multiply":
        computed = numbers[0] * numbers[1]
    else:
        if numbers[1] == 0:
            raise NotWorked("division by zero")
        computed = numbers[0] / numbers[1]
        if as_percent:
            computed *= Decimal(100)
    # A sum of percentages is a percentage; a share expressed with "%" is also a percentage.
    percent = (op in ("add", "subtract") and all(v.percent for v in values)) or (
        op == "divide" and as_percent
    )
    result = Decimal(_number(computed).replace(",", ""))
    shown = f" {_OP_WORDS[op]} ".join(_with_unit(a, sources) for a in args)
    stated = f"{shown} is {_number(result, percent)}."
    return Worked(op, result, percent, stated[:1].upper() + stated[1:])


def nth_business_day(start: date, n: int, days: frozenset[int]) -> date:
    """The Nth working day strictly after ``start`` (BD1 is the first one after it)."""

    if not days:
        raise NotWorked("no business days")
    day, found = start, 0
    while found < n:
        day += timedelta(days=1)
        if day.weekday() in days:
            found += 1
    return day


def next_allowed(at: datetime, days: frozenset[int], span: tuple[time, time]) -> datetime:
    """The asked moment if it is on an allowed day inside the window, else the start of the
    next allowed window."""

    start, end = span
    if at.weekday() in days and start <= at.time() < end:
        return at
    day = at.date()
    if not (at.weekday() in days and at.time() < start):
        day += timedelta(days=1)
        while day.weekday() not in days:
            day += timedelta(days=1)
    return datetime.combine(day, start)


def _day_names(days: frozenset[int]) -> str:
    """{6, 0, 1, 2, 3} -> "Sunday-Thursday" with an en dash (the run of days, from its first)."""

    first = next(d for d in days if (d - 1) % 7 not in days)
    last = next(d for d in days if (d + 1) % 7 not in days)
    return f"{_DAYS[first].title()}\u2013{_DAYS[last].title()}"


def _long(day: date) -> str:
    return f"{_DAYS[day.weekday()].title()} {day.day} {_MONTHS[day.month - 1].title()} {day.year}"


def _business_day(args: list[str], quote: str, question: str) -> Worked:
    if len(args) != 3:
        raise NotWorked("business_day takes a date, a number and a range of days")
    start, n, days = a_date(args[0]), amount(args[1]), weekdays(args[2])
    if not _given_date(start, [question, quote]):
        raise NotWorked(f"{args[0]!r} is in neither the question nor the quote")
    if not _given_amount(n, [quote]) or n.value != int(n.value) or not 1 <= n.value <= 60:
        raise NotWorked(f"business day {args[1]!r} is not in the quote")
    if not _given_days(days, quote):
        raise NotWorked(f"{args[2]!r} is not the quote's business days")
    computed = nth_business_day(start, int(n.value), days)
    stated = (
        f"Business day {int(n.value)} after {start.day} {_MONTHS[start.month - 1].title()} "
        f"{start.year}, counting {_day_names(days)} as business days, is {_long(computed)}."
    )
    return Worked("business_day", computed, stated=stated)


def _next_allowed(args: list[str], quote: str, question: str) -> Worked:
    if len(args) != 3:
        raise NotWorked("next_allowed takes a date and time, a range of days and a window")
    at = datetime.combine(a_date(args[0]), a_time(args[0]))
    days, span = weekdays(args[1]), window(args[2])
    if not _given_date(at.date(), [question]) or not _given_time(at.time(), [question]):
        raise NotWorked(f"{args[0]!r} is not the date and time of the question")
    if not _given_days(days, quote):
        raise NotWorked(f"{args[1]!r} is not the quote's days")
    if not _given_window(span, quote):
        raise NotWorked(f"{args[2]!r} is not the quote's window")
    computed = next_allowed(at, days, span)
    when = "is allowed" if computed == at else "is not allowed; the next allowed time is"
    stated = (
        f"{_long(at.date())} at {at:%H:%M} {when} "
        + ("" if computed == at else f"{_long(computed.date())} at {computed:%H:%M} ")
        + f"({_day_names(days)}, {span[0]:%H:%M}\u2013{span[1]:%H:%M})."
    )
    return Worked("next_allowed", computed, stated=stated)


# -- the sentence shows its working --------------------------------------------------------


_FILLER_WORDS = (
    "a an the of for to in on at by and or per each is are was were with over from as its "
    "it this that be"
)
_FILLER = frozenset(_FILLER_WORDS.split())
_AFTER = re.compile(r"\s*-?\s*([A-Za-z]+)")


def units(value: Decimal, text_: str) -> set[str | None]:
    """The word each occurrence of the amount counts ("18 months" -> "month", "12 hires" ->
    "hire", "12-month" -> "month"); None for an occurrence with no such word."""

    found: set[str | None] = set()
    for m in _AMOUNT.finditer(text_):
        if m.group(3):
            continue  # a percentage counts nothing
        try:
            raw = Decimal(m.group(1).replace(",", "") + (m.group(2) or ""))
        except InvalidOperation:
            continue
        scaled = raw * _SCALE[m.group(4).lower()] if m.group(4) else raw
        if value not in (raw, scaled):
            continue
        after = _AFTER.match(text_, m.end())
        word = after.group(1).lower() if after else ""
        found.add(None if not word or word in _FILLER else word.rstrip("s")[:6])
    return found


def _same_units(arg: str, text_: str, sources: list[str]) -> None:
    """An amount the sources only ever give with a unit ("12 hires") is used with that unit
    in the sentence, so "USD 1.8 million over 12" cannot divide by the hires."""

    value = amount(arg)
    if value.percent:
        return
    given = set().union(*(units(value.value, s) for s in sources))
    if not given or None in given:
        return
    said = units(value.value, text_)
    if not (said & given):
        shown = " or ".join(sorted(u for u in given if u))
        raise NotWorked(f"{arg!r} counts {shown} in the source; say so in the sentence")


def _shows_date(text_: str, day: date) -> bool:
    return _given_date(day, [text_])


def _shows_day(text_: str, at: datetime) -> bool:
    """ "Sunday 13 December at 10:00" without a year: the day number, month and weekday."""

    flat = _flat(text_)
    month = _MONTHS[at.month - 1][:3]
    return bool(
        re.search(rf"(?<!\d){at.day}(?:st|nd|rd|th)?(?!\d)", flat)
        and re.search(rf"\b{month}\w*\b", flat)
        and _DAYS[at.weekday()] in flat
    )


def _shows(
    worked: Worked,
    args: list[str],
    text_: str,
    quote: str,
    question: str,
    cited: tuple[str, ...] = (),
) -> None:
    """The sentence gives the result and every amount it works from, used with the unit the
    source gives it, and no other number. NotShown for what the rules may write instead."""

    if isinstance(worked.result, datetime):
        if not (_shows_date(text_, worked.result.date()) or _shows_day(text_, worked.result)):
            raise NotShown("the sentence does not give the worked-out date")
        if not _given_time(worked.result.time(), [text_]):
            raise NotShown("the sentence does not give the worked-out time")
        return
    if isinstance(worked.result, date):
        if not _shows_date(text_, worked.result):
            raise NotShown("the sentence does not give the worked-out date")
        return
    sources = [quote, question, *cited]
    said = amounts(text_)
    values = {a.value for a in said}
    for arg in args:
        if amount(arg).value in values:
            _same_units(arg, text_, sources)  # a wrong unit is never rewritten
    accepted_results = {worked.result}
    if worked.percent and worked.op == "divide":
        for a in said:
            if a.percent and abs(a.value - worked.result) <= Decimal("0.05"):
                accepted_results.add(a.value)
    if not (values & accepted_results):
        raise NotShown("the sentence does not give the worked-out figure")
    for arg in args:
        if amount(arg).value not in values:
            raise NotShown(f"the sentence does not show {arg!r}, which it works from")
    known = (
        {a.value for s in sources for a in amounts(s)}
        | {amount(a).value for a in args}
        | accepted_results
    )
    for a in said:
        if a.value not in known:
            raise NotShown(
                f"number {a.value.normalize():f} is in neither the quote nor the question"
            )


def parse_calc(raw: object) -> dict[str, Any] | None:
    """The ``calc`` of a drafted sentence, or None when it has none; ValueError when it is
    not ``{"op": one of OPS, "args": [1-4 short strings], "result": string}``."""

    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise ValueError("calc")
    op, args, result = raw.get("op"), raw.get("args"), raw.get("result")
    if op not in OPS or not isinstance(result, str) or not result.strip() or len(result) > 80:
        raise ValueError("calc")
    if not isinstance(args, list) or not 1 <= len(args) <= MAX_ARGS:
        raise ValueError("calc")
    if not all(isinstance(a, str) and a.strip() and len(a) <= 80 for a in args):
        raise ValueError("calc")
    return {"op": op, "args": [a.strip() for a in args], "result": result.strip()}


def _rewritable(worked: Worked, args: list[str]) -> bool:
    """Whether the rules may write the sentence when the model's does not show the working:
    dates and slots, and sums of percentages. A share or product of amounts is not, because
    what an amount counts ("18 months" or "12 hires") is the model's reading, which only its
    own sentence can show."""

    return worked.op in ("business_day", "next_allowed", "days_between") or (
        worked.op in ("add", "subtract") and all(amount(a).percent for a in args)
    )


def _same_result(worked: Worked, given: str) -> bool:
    try:
        if isinstance(worked.result, datetime):
            return datetime.combine(a_date(given), a_time(given)) == worked.result
        if isinstance(worked.result, date):
            return a_date(given) == worked.result
        parsed = amount(given)
        if worked.percent and worked.op == "divide":
            return parsed.percent and abs(parsed.value - worked.result) <= Decimal("0.05")
        return parsed.value == worked.result
    except NotWorked:
        return False


def check(
    calc: dict[str, Any], text_: str, quote: str, question: str, cited: tuple[str, ...] = ()
) -> tuple[Worked, str]:
    """Recompute the calculation from the quote, cited passages and question and return it with
    the sentence to publish: the model's own when it shows the working and the right result,
    else one the rules write where that is safe. NotWorked says why it is refused."""

    op, args = calc["op"], calc["args"]
    if op in _ARITHMETIC:
        as_percent = op == "divide" and (
            "%" in calc["result"] or "percent" in calc["result"].lower()
        )
        worked = _arithmetic(op, args, [quote, question, *cited], as_percent=as_percent)
    elif op == "business_day":
        worked = _business_day(args, quote, question)
    elif op == "days_between":
        worked = _days_between(args, [quote, question, *cited])
    else:
        worked = _next_allowed(args, quote, question)
    arithmetic_args = args if op in _ARITHMETIC else []
    try:
        if not _same_result(worked, calc["result"]):
            raise NotShown(f"the result is {worked.public()['result']}, not {calc['result']}")
        _shows(worked, arithmetic_args, text_, quote, question, cited)
    except NotShown:
        if not _rewritable(worked, args):
            raise
        return worked, worked.stated
    return worked, text_
