from datetime import date

import pytest

from shortlist.data.sources.finnhub import _insider_sentiment


def _rows(*items):
    return [{"year": y, "month": m, "mspr": v} for y, m, v in items]


def test_rows_outside_the_window_do_not_count():
    """Finnhub returns the whole calendar year for any window inside it."""
    rows = _rows((2026, 1, 100), (2026, 5, 100), (2026, 6, -50), (2026, 12, -30))
    assert _insider_sentiment(rows, date(2026, 12, 24)) == pytest.approx(-0.40)


def test_the_window_crosses_a_year_end():
    rows = _rows((2026, 7, 100), (2026, 8, -20), (2027, 2, -40), (2027, 3, 100))
    assert _insider_sentiment(rows, date(2027, 2, 10)) == pytest.approx(-0.30)


def test_no_row_in_the_window_gives_none():
    assert _insider_sentiment(_rows((2026, 1, -100)), date(2026, 12, 24)) is None
    assert _insider_sentiment([{"year": 2026, "month": 12, "mspr": None}], date(2026, 12, 24)) is None
