"""Business-day calendar: weekends plus the 11 federal holidays in 5 U.S.C. 6103(a).

Holidays are computed by rule for any year. Two assumptions are switchable:

* ``observe_weekend_holidays``: a holiday on Saturday is observed the Friday
  before, a holiday on Sunday the Monday after (so a Jan 1 that falls on a
  Saturday is observed on Dec 31 of the prior year).
* ``day_one_counts_start``: "a period of N business days beginning on day X"
  counts X as day 1 when X is a business day; otherwise day 1 is the next
  business day. When False, day 1 is always the first business day after X.
"""

from __future__ import annotations

from datetime import date, timedelta
from functools import lru_cache
from typing import NamedTuple

from .rules import DEFAULT_RULES, RulesProfile

ONE_DAY = timedelta(days=1)


def _nth_weekday(year: int, month: int, weekday: int, n: int) -> date:
    """The nth given weekday (Mon=0) of a month."""
    first = date(year, month, 1)
    offset = (weekday - first.weekday()) % 7
    return first + timedelta(days=offset + 7 * (n - 1))


def _last_weekday(year: int, month: int, weekday: int) -> date:
    nxt = date(year + 1, 1, 1) if month == 12 else date(year, month + 1, 1)
    last = nxt - ONE_DAY
    return last - timedelta(days=(last.weekday() - weekday) % 7)


def federal_holidays_actual(year: int) -> dict[date, str]:
    """The 11 federal holidays on their actual (not observed) dates."""
    mon, thu = 0, 3
    return {
        date(year, 1, 1): "New Year's Day",
        _nth_weekday(year, 1, mon, 3): "Birthday of Martin Luther King, Jr.",
        _nth_weekday(year, 2, mon, 3): "Washington's Birthday",
        _last_weekday(year, 5, mon): "Memorial Day",
        date(year, 6, 19): "Juneteenth National Independence Day",
        date(year, 7, 4): "Independence Day",
        _nth_weekday(year, 9, mon, 1): "Labor Day",
        _nth_weekday(year, 10, mon, 2): "Columbus Day",
        date(year, 11, 11): "Veterans Day",
        _nth_weekday(year, 11, thu, 4): "Thanksgiving Day",
        date(year, 12, 25): "Christmas Day",
    }


@lru_cache(maxsize=256)
def _observed_for_year(year: int, observe_weekend: bool) -> dict[date, str]:
    out: dict[date, str] = {}
    for day, name in federal_holidays_actual(year).items():
        if observe_weekend and day.weekday() == 5:
            out[day - ONE_DAY] = f"{name} (observed)"
        elif observe_weekend and day.weekday() == 6:
            out[day + ONE_DAY] = f"{name} (observed)"
        else:
            out[day] = name
    return out


def holiday_name(day: date, rules: RulesProfile = DEFAULT_RULES) -> str | None:
    """Name of the federal holiday observed on ``day``, or None."""
    obs = rules.observe_weekend_holidays
    # Dec 31 can carry the next year's observed New Year's Day.
    for year in (day.year, day.year + 1):
        name = _observed_for_year(year, obs).get(day)
        if name:
            return name
    return None


def is_business_day(day: date, rules: RulesProfile = DEFAULT_RULES) -> bool:
    return day.weekday() < 5 and holiday_name(day, rules) is None


def add_business_days(day: date, n: int, rules: RulesProfile = DEFAULT_RULES) -> date:
    """The nth business day strictly after ``day`` (or strictly before, if n < 0).

    ``n == 0`` returns ``day`` unchanged.
    """
    step = ONE_DAY if n >= 0 else -ONE_DAY
    remaining = abs(n)
    current = day
    while remaining:
        current += step
        if is_business_day(current, rules):
            remaining -= 1
    return current


def first_business_day_on_or_after(day: date, rules: RulesProfile = DEFAULT_RULES) -> date:
    while not is_business_day(day, rules):
        day += ONE_DAY
    return day


class Window(NamedTuple):
    first: date
    last: date

    def contains(self, day: date) -> bool:
        return self.first <= day <= self.last


def business_day_window(start: date, n: int, rules: RulesProfile = DEFAULT_RULES) -> Window:
    """The ``n`` business days beginning on ``start``; returns (first, last)."""
    if n < 1:
        raise ValueError("a window needs at least one business day")
    if rules.day_one_counts_start:
        first = first_business_day_on_or_after(start, rules)
    else:
        first = add_business_days(start, 1, rules)
    return Window(first, add_business_days(first, n - 1, rules))


def window_after(day: date, n: int, rules: RulesProfile = DEFAULT_RULES) -> Window:
    """The ``n`` business days beginning on the first business day strictly after ``day``.

    Used where the rule itself names the first day ("beginning on the first business
    day after ..."), so the ``day_one_counts_start`` switch does not apply.
    """
    if n < 1:
        raise ValueError("a window needs at least one business day")
    first = add_business_days(day, 1, rules)
    return Window(first, add_business_days(first, n - 1, rules))


def calendar_day_period_end(start: date, n: int) -> date:
    """Last day of an ``n`` calendar-day period with ``start`` as day 1."""
    if n < 1:
        raise ValueError("a period needs at least one day")
    return start + timedelta(days=n - 1)


def business_days_between(start: date, end: date, rules: RulesProfile = DEFAULT_RULES) -> int:
    """Signed count of business days in (start, end]; negative if end < start."""
    if end == start:
        return 0
    lo, hi, sign = (start, end, 1) if end > start else (end, start, -1)
    count = 0
    current = lo
    while current < hi:
        current += ONE_DAY
        if is_business_day(current, rules):
            count += 1
    return sign * count


def fmt(day: date) -> str:
    """Human date like 'Tue Jan 12, 2027'."""
    return f"{day:%a} {day:%b} {day.day}, {day.year}"
