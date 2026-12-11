"""Scheduled tasks: the next run of a clock rule (ADR 0603)."""

from __future__ import annotations

from datetime import UTC, datetime, time

import pytest

from app.actions.schedule_time import (
    EVERY_DAY,
    WORKDAYS_MON_FRI,
    WORKDAYS_SUN_THU,
    BadTimezone,
    describe,
    next_slot,
)

CAIRO = "Africa/Cairo"


def at(year: int, month: int, day: int, hour: int = 0, minute: int = 0) -> datetime:
    return datetime(year, month, day, hour, minute, tzinfo=UTC)


def test_later_today_when_the_time_has_not_passed() -> None:
    # 07:00 UTC is 09:00 in Cairo (UTC+2 in December).
    assert next_slot(at(2026, 12, 11, 5, 0), time(8, 0), EVERY_DAY, CAIRO) == at(2026, 12, 11, 6, 0)


def test_tomorrow_when_the_time_has_passed_or_is_now() -> None:
    assert next_slot(at(2026, 12, 11, 7, 0), time(8, 0), EVERY_DAY, CAIRO) == at(2026, 12, 12, 6, 0)
    assert next_slot(at(2026, 12, 11, 6, 0), time(8, 0), EVERY_DAY, CAIRO) == at(2026, 12, 12, 6, 0)


def test_working_days_skip_the_weekend() -> None:
    # Friday 11 Dec 2026 after the time: Sun-Thu goes to Sunday 13th, Mon-Fri to Monday 14th.
    friday = at(2026, 12, 11, 10, 0)
    assert next_slot(friday, time(9, 0), WORKDAYS_SUN_THU, CAIRO) == at(2026, 12, 13, 7, 0)
    assert next_slot(friday, time(9, 0), WORKDAYS_MON_FRI, CAIRO) == at(2026, 12, 14, 7, 0)


def test_one_day_a_week_can_be_a_week_away() -> None:
    friday_before = at(2026, 12, 11, 6, 0)  # 08:00 Cairo, Friday
    assert next_slot(friday_before, time(8, 0), 16, CAIRO) == at(2026, 12, 18, 6, 0)


def test_daylight_saving_gap_and_repeat() -> None:
    ny = "America/New_York"
    # 8 Mar 2026: 02:30 does not exist; it runs at 03:30 EDT (07:30 UTC).
    assert next_slot(at(2026, 3, 8, 0, 0), time(2, 30), EVERY_DAY, ny) == at(2026, 3, 8, 7, 30)
    # 1 Nov 2026: 01:30 happens twice; it runs once, at the first (EDT, 05:30 UTC).
    assert next_slot(at(2026, 11, 1, 0, 0), time(1, 30), EVERY_DAY, ny) == at(2026, 11, 1, 5, 30)


def test_bad_input() -> None:
    with pytest.raises(BadTimezone):
        next_slot(at(2026, 12, 11, 0, 0), time(8, 0), EVERY_DAY, "Mars/Olympus")
    with pytest.raises(ValueError):
        next_slot(at(2026, 12, 11, 0, 0), time(8, 0), 0, CAIRO)
    with pytest.raises(ValueError):
        next_slot(datetime(2026, 12, 11), time(8, 0), EVERY_DAY, CAIRO)


def test_descriptions() -> None:
    assert describe(time(8, 0), EVERY_DAY) == "Every day at 08:00"
    assert describe(time(9, 30), WORKDAYS_SUN_THU) == "Sun-Thu at 09:30"
    assert describe(time(17, 0), WORKDAYS_MON_FRI) == "Mon-Fri at 17:00"
    assert describe(time(17, 0), 1 | 4) == "Mon, Wed at 17:00"
