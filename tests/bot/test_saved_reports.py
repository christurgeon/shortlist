from datetime import date

import pytest
from shortlist.bot import saved_reports as sr


def test_the_newest_report_of_a_ticker_is_found_again(tmp_path):
    sr.save("<old>", ["NKE"], date(2026, 12, 1), tmp_path)
    sr.save("<new>", ["NKE", "AXON"], date(2026, 12, 26), tmp_path)
    (tmp_path / "NKE" / "brief.json").write_text("{}")
    path = sr.latest("NKE", tmp_path)
    assert path == tmp_path / "NKE" / "2026-12-26.report.html" and path.read_text() == "<new>"
    assert sr.latest("AXON", tmp_path).read_text() == "<new>"


def test_recent_lists_each_ticker_once_newest_first(tmp_path):
    for ticker, day in (("NKE", 1), ("NKE", 20), ("AXON", 25), ("LMT", 3)):
        sr.save("x", [ticker], date(2026, 12, day), tmp_path)
    assert sr.recent(tmp_path, 2) == [("AXON", "2026-12-25"), ("NKE", "2026-12-20")]


def test_no_reports(tmp_path):
    assert sr.recent(tmp_path) == [] and sr.recent(tmp_path / "none") == []
    assert sr.latest("NKE", tmp_path) is None


@pytest.mark.parametrize("bad", ["../NKE", "", "nke/..", "/etc"])
def test_a_bad_ticker_never_reaches_the_disk(tmp_path, bad):
    root = tmp_path / "research"
    sr.save("x", ["NKE"], date(2026, 12, 1), tmp_path)
    assert sr.latest(bad, root) is None
    with pytest.raises(ValueError):
        sr.save("x", [bad], date(2026, 12, 1), root)
