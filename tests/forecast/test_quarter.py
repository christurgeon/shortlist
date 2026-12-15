"""The quarter key: one name for a fiscal quarter across the store, consensus, settlement
and the score groups."""
from datetime import date

import pytest

from shortlist.forecast import panel, rules
from shortlist.forecast.quarter import group_of, in_window, next_key, quarter_key


@pytest.mark.parametrize("end, key", [
    (date(2026, 12, 31), "2026-12"),
    (date(2026, 12, 27), "2026-12"),     # AAPL 52/53-week quarter
    (date(2027, 1, 1), "2026-12"),       # a period end in the first week names the month before
    (date(2027, 1, 26), "2027-01"),      # NVDA, January fiscal year end
    (date(2026, 11, 23), "2026-11"),     # COST 12-week quarter
    (date(2027, 3, 15), "2027-03"),      # COST 16-week quarter ends mid-March
])
def test_a_period_end_names_its_month(end, key):
    assert quarter_key(end) == key


def test_the_next_quarter_is_three_months_later():
    assert next_key("2026-11") == "2027-02"
    assert next_key("2026-12") == "2027-03"
    assert next_key("2027-01") == "2027-04"


def test_a_group_is_the_calendar_quarter_of_the_end():
    assert group_of("2027-01") == "2027Q1"
    assert group_of("2027-03") == "2027Q1"
    assert group_of("2028-12") == "2028Q4"


def test_the_window_is_the_registered_one():
    assert not in_window("2026-12")
    assert in_window("2027-01") and in_window("2028-12")
    assert not in_window("2029-01")


def test_the_panel_is_frozen_and_complete():
    assert len(panel.PANEL) == 42 and len(set(panel.PANEL)) == 42
    assert {"AAPL", "COST", "NVDA", "JPM", "XOM"} <= set(panel.PANEL)
    assert isinstance(panel.PANEL, tuple)


def test_the_critical_values_cover_six_to_eight_groups():
    assert set(rules.T_CRIT_ONE_SIDED_05) == {5, 6, 7}
    assert rules.T_CRIT_ONE_SIDED_05[5] == pytest.approx(2.015, abs=1e-3)
