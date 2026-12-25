"""The 30-day revision counts, checked against the vendor's own 30-day average."""
import pytest

from shortlist.research import consensus


def _text(now, then, up, down):
    return consensus._row_text({
        "eps_estimate_average": now, "eps_estimate_average_30_days_ago": then,
        "eps_estimate_revision_up_trailing_30_days": up,
        "eps_estimate_revision_down_trailing_30_days": down})


@pytest.mark.parametrize("now, then, up, down", [
    ("15.0799", "15.0792", "15", "0"),       # all up, but the average did not move
    ("3.8298", "3.8284", "3", "10"),
    ("0.6764", "0.6762", None, "28"),
    ("2.00", "1.90", "0", "9"),              # the average moved the other way
])
def test_counts_that_the_average_contradicts_are_not_shown(now, then, up, down):
    text = _text(now, then, up, down)
    assert "counts not shown" in text and " up, " not in text and "vs 30 days ago" in text


@pytest.mark.parametrize("now, then, up, down, shown", [
    ("1.10", "1.00", "12", "1", "12 up, 1 down"),
    ("0.90", "1.00", "0", "8", "0 up, 8 down"),
    ("-1.20", "-1.00", "0", "8", "0 up, 8 down"),     # a larger loss is a cut
    ("1.6382", "1.6382", "7", "9", "7 up, 9 down"),   # mixed changes can cancel
    ("1.00", "1.00", "2", "0", "2 up, 0 down"),
    ("1.00", None, "9", "0", "9 up, 0 down"),
    ("1.00", "1.00", None, None, "n/a up, n/a down"),
])
def test_other_counts_stay(now, then, up, down, shown):
    assert f"30-day revisions {shown}" in _text(now, then, up, down)
