"""When a scheduled task runs next: a clock time in the owner's time zone, on chosen
weekdays (``weekdays`` bitmask, Monday = 1, Tuesday = 2, ... Sunday = 64).

A local time that does not exist (spring forward) runs as many minutes after the gap;
one that happens twice (fall back) runs once, at the first.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

EVERY_DAY = 127
WORKDAYS_SUN_THU = 1 | 2 | 4 | 8 | 64  # Egypt's working week
WORKDAYS_MON_FRI = 1 | 2 | 4 | 8 | 16
DAY_NAMES = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


class BadTimezone(ValueError):
    pass


def zone(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise BadTimezone(name) from exc


def runs_on(weekdays: int, day: date) -> bool:
    return bool(weekdays & (1 << day.weekday()))


def _at(day: date, at: time, tz: ZoneInfo) -> datetime:
    # fold=0: a repeated local time (fall back) is its first occurrence; a missing one
    # (spring forward) maps past the gap, e.g. 02:30 to 03:30.
    return datetime.combine(day, at.replace(tzinfo=None), tzinfo=tz).astimezone(UTC)


def next_slot(after: datetime, at: time, weekdays: int, timezone: str) -> datetime:
    """The first run strictly after ``after`` (an aware datetime), in UTC."""

    if after.tzinfo is None:
        raise ValueError("after must be timezone-aware")
    if not 1 <= weekdays <= EVERY_DAY:
        raise ValueError("weekdays must be 1..127")
    tz = zone(timezone)
    day = after.astimezone(tz).date()
    for offset in range(8):
        candidate_day = day + timedelta(days=offset)
        if not runs_on(weekdays, candidate_day):
            continue
        candidate = _at(candidate_day, at, tz)
        if candidate > after:
            return candidate
    raise AssertionError("unreachable: every weekday mask has a day within 8 days")


def describe(at: time, weekdays: int) -> str:
    """'Every day at 08:00', 'Sun-Thu at 09:30', 'Mon, Wed at 17:00'."""

    clock = at.strftime("%H:%M")
    if weekdays == EVERY_DAY:
        return f"Every day at {clock}"
    if weekdays == WORKDAYS_SUN_THU:
        return f"Sun-Thu at {clock}"
    if weekdays == WORKDAYS_MON_FRI:
        return f"Mon-Fri at {clock}"
    days = ", ".join(name for i, name in enumerate(DAY_NAMES) if weekdays & (1 << i))
    return f"{days} at {clock}"
