from datetime import date

import pytest

from shortlist.edgar.calendar import is_trading_day, last_session


@pytest.mark.parametrize("day, session", [
    (date(2026, 5, 30), date(2026, 5, 29)),    # Saturday
    (date(2026, 5, 31), date(2026, 5, 29)),    # Sunday
    (date(2026, 7, 4), date(2026, 7, 2)),      # a Saturday holiday, observed on Friday
    (date(2022, 5, 30), date(2022, 5, 27)),    # Memorial Day, after a weekend
])
def test_last_session_walks_back_over_closed_days(day, session):
    assert last_session(day) == session


@pytest.mark.parametrize("day, is_open", [
    (date(2026, 5, 29), True),
    (date(2026, 1, 1), False),      # New Year's Day
    (date(2022, 4, 15), False),     # Good Friday
    (date(2022, 4, 14), True),      # the day before Good Friday
    (date(2022, 6, 20), False),     # Juneteenth on a Sunday, observed on Monday
    (date(2024, 11, 28), False),    # Thanksgiving
    (date(2023, 1, 2), False),      # New Year's Day on a Sunday, observed on Monday
    (date(2022, 1, 3), True),       # New Year's Day on a Saturday is not observed
])
def test_is_trading_day(day, is_open):
    assert is_trading_day(day) is is_open
