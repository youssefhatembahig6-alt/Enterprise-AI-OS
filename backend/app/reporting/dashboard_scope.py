"""The sales dashboard's period, comparison and chart steps (pure rules, no data access).

* The default period is the latest calendar month the data covers in full for the caller;
  with no whole month, the latest covered days, labelled partial.
* A calendar month compares with the calendar month before it. Any other period compares
  with the equally long run of days just before it.
* Daily points line up by their place in the period, so a 30-day month beside a 31-day one
  shows a 31st day that only the longer month has.
"""

from __future__ import annotations

import calendar
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Literal

from app.reporting.router import day_period

MAX_DAYS = 366
DAILY_DAYS = 92  # longer periods are charted in 7-day steps
DAY = timedelta(days=1)
Grain = Literal["day", "week", "month"]


@dataclass(frozen=True, slots=True)
class Window:
    start: date
    end: date  # inclusive

    @property
    def days(self) -> int:
        return (self.end - self.start).days + 1

    @property
    def label(self) -> str:
        return day_period(self.start, self.end).label

    @property
    def whole_month(self) -> bool:
        return (
            self.start.day == 1
            and (self.start.year, self.start.month) == (self.end.year, self.end.month)
            and self.end.day == calendar.monthrange(self.end.year, self.end.month)[1]
        )


def month_of(day: date) -> Window:
    last = calendar.monthrange(day.year, day.month)[1]
    return Window(day.replace(day=1), day.replace(day=last))


def covered_from(base: date | None, uploads: Iterable[Window]) -> date | None:
    """The first covered day. The base data covers whole months, so its first order's month
    counts from day 1. A verified uploaded file moves that back to its own stated start,
    which may be mid-month, when no gap lies between them (``covered_until`` for the end)."""

    start = base.replace(day=1) if base else None
    for period in sorted(uploads, key=lambda p: p.end, reverse=True):
        if start is None or period.start < start <= period.end + DAY:
            start = period.start
    return start


def covered_months(first: date, last: date) -> list[Window]:
    """The calendar months the data covers in full, latest first."""

    found, month = [], month_of(last)
    while month.start >= first:
        if month.end <= last:
            found.append(month)
        month = month_of(month.start - DAY)
    return found


def default_window(first: date, last: date) -> tuple[Window, bool]:
    """(period, whether it is only part of a month)."""

    months = covered_months(first, last)
    if months:
        return months[0], False
    return Window(max(first, last.replace(day=1)), last), True


def comparison_window(window: Window) -> Window:
    end = window.start - DAY
    if window.whole_month:
        return month_of(end)
    return Window(end - timedelta(days=window.days - 1), end)


def series_grain(window: Window) -> Grain:
    return "day" if window.days <= DAILY_DAYS else "week"


def steps(window: Window, grain: Grain) -> list[Window]:
    """The period cut into days or 7-day steps from its first day; the last step may be
    shorter and says so in its dates."""

    size = 1 if grain == "day" else 7
    found, start = [], window.start
    while start <= window.end:
        end = min(start + timedelta(days=size - 1), window.end)
        found.append(Window(start, end))
        start = end + DAY
    return found


def calendar_parts(window: Window) -> tuple[Grain, list[Window]]:
    """Calendar weeks (Monday to Sunday) of the period, or its months when it is long."""

    found, start = [], window.start
    weekly = window.days <= DAILY_DAYS
    while start <= window.end:
        stop = start + timedelta(days=6 - start.weekday()) if weekly else month_of(start).end
        end = min(stop, window.end)
        found.append(Window(start, end))
        start = end + DAY
    return ("week" if weekly else "month"), found


def short_label(window: Window) -> str:
    def name(day: date) -> str:
        return f"{calendar.month_abbr[day.month]} {day.day}"

    if window.start == window.end:
        return name(window.start)
    if window.whole_month:
        return f"{calendar.month_abbr[window.start.month]} {window.start.year}"
    if window.start.month == window.end.month and window.start.year == window.end.year:
        return f"{name(window.start)}\N{EN DASH}{window.end.day}"
    return f"{name(window.start)} \N{EN DASH} {name(window.end)}"


def average(net: Decimal, orders: int) -> Decimal | None:
    """Average order value; not defined (never zero) without orders."""

    if orders == 0:
        return None
    return (net / orders).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def percent(part: Decimal, whole: Decimal) -> Decimal | None:
    """``part`` as a percentage of ``whole`` to one decimal; None for a zero whole."""

    if whole == 0:
        return None
    return (part * 100 / whole).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
