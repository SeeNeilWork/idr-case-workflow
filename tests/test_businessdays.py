from dataclasses import replace
from datetime import date

import pytest

from idr_case_workflow.businessdays import (
    add_business_days,
    business_day_window,
    business_days_between,
    calendar_day_period_end,
    federal_holidays_actual,
    fmt,
    holiday_name,
    is_business_day,
    window_after,
)
from idr_case_workflow.rules import DEFAULT_RULES

NO_OBSERVE = replace(DEFAULT_RULES, observe_weekend_holidays=False)


def test_weekends_are_not_business_days():
    assert not is_business_day(date(2027, 2, 6))  # Saturday
    assert not is_business_day(date(2027, 2, 7))  # Sunday
    assert is_business_day(date(2027, 2, 8))  # Monday


@pytest.mark.parametrize(
    ("day", "name"),
    [
        (date(2027, 1, 1), "New Year's Day"),
        (date(2027, 1, 18), "Birthday of Martin Luther King, Jr."),  # 3rd Monday
        (date(2027, 2, 15), "Washington's Birthday"),  # 3rd Monday
        (date(2027, 5, 31), "Memorial Day"),  # last Monday
        (date(2027, 9, 6), "Labor Day"),  # 1st Monday
        (date(2027, 10, 11), "Columbus Day"),  # 2nd Monday
        (date(2027, 11, 11), "Veterans Day"),
        (date(2027, 11, 25), "Thanksgiving Day"),  # 4th Thursday
        (date(2026, 6, 19), "Juneteenth National Independence Day"),
        (date(2026, 12, 25), "Christmas Day"),
    ],
)
def test_every_federal_holiday_rule(day, name):
    assert holiday_name(day) == name
    assert not is_business_day(day)


def test_holidays_computed_by_rule_for_any_year():
    holidays = federal_holidays_actual(2031)
    assert len(holidays) == 11
    assert date(2031, 5, 26) in holidays  # last Monday of May 2031
    assert date(2031, 11, 27) in holidays  # 4th Thursday of Nov 2031


def test_saturday_holiday_observed_friday():
    # Juneteenth 2027 is a Saturday -> observed Friday Jun 18.
    assert holiday_name(date(2027, 6, 18)) == "Juneteenth National Independence Day (observed)"
    assert is_business_day(date(2027, 6, 18), NO_OBSERVE)


def test_sunday_holiday_observed_monday():
    # Independence Day 2027 is a Sunday -> observed Monday Jul 5.
    assert holiday_name(date(2027, 7, 5)) == "Independence Day (observed)"
    assert not is_business_day(date(2027, 7, 5))
    assert is_business_day(date(2027, 7, 5), NO_OBSERVE)


def test_jan_1_on_saturday_observed_dec_31_prior_year():
    # Jan 1, 2028 is a Saturday -> observed Friday Dec 31, 2027.
    assert date(2028, 1, 1).weekday() == 5
    assert holiday_name(date(2027, 12, 31)) == "New Year's Day (observed)"
    assert not is_business_day(date(2027, 12, 31))
    assert is_business_day(date(2027, 12, 31), NO_OBSERVE)


def test_add_business_days_strictly_after():
    assert add_business_days(date(2027, 2, 5), 1) == date(2027, 2, 8)  # Fri -> Mon
    assert add_business_days(date(2027, 2, 12), 1) == date(2027, 2, 16)  # skips Presidents Day
    assert add_business_days(date(2027, 2, 8), 0) == date(2027, 2, 8)
    assert add_business_days(date(2027, 2, 8), -1) == date(2027, 2, 5)


def test_window_day_one_is_start_when_business_day():
    w = business_day_window(date(2027, 2, 8), 4)
    assert (w.first, w.last) == (date(2027, 2, 8), date(2027, 2, 11))
    assert w.contains(date(2027, 2, 11)) and not w.contains(date(2027, 2, 12))


def test_window_starting_on_weekend_begins_next_business_day():
    w = business_day_window(date(2027, 2, 6), 1)
    assert w == (date(2027, 2, 8), date(2027, 2, 8))


def test_day_one_switch_off_starts_the_day_after():
    rules = replace(DEFAULT_RULES, day_one_counts_start=False)
    w = business_day_window(date(2027, 2, 8), 4, rules)
    assert (w.first, w.last) == (date(2027, 2, 9), date(2027, 2, 12))


def test_window_after_ignores_day_one_switch():
    rules = replace(DEFAULT_RULES, day_one_counts_start=False)
    assert window_after(date(2027, 2, 5), 4, rules) == (date(2027, 2, 8), date(2027, 2, 11))


def test_invalid_lengths_raise():
    with pytest.raises(ValueError):
        business_day_window(date(2027, 2, 8), 0)
    with pytest.raises(ValueError):
        window_after(date(2027, 2, 8), 0)
    with pytest.raises(ValueError):
        calendar_day_period_end(date(2027, 2, 8), 0)


def test_business_days_between_signed():
    assert business_days_between(date(2027, 2, 5), date(2027, 2, 8)) == 1
    assert business_days_between(date(2027, 2, 8), date(2027, 2, 5)) == -1
    assert business_days_between(date(2027, 2, 8), date(2027, 2, 8)) == 0


def test_fmt():
    assert fmt(date(2027, 1, 12)) == "Tue Jan 12, 2027"
