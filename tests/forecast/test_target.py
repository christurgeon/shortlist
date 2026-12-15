"""Which quarter to forecast, and whether it may be forecast tonight."""
from datetime import date

from shortlist.forecast import target as tg
from shortlist.forecast.target import Filing


def _q(period, filed, form="10-Q"):
    return Filing(form, date.fromisoformat(filed), date.fromisoformat(period), f"a-{filed}", ())


def _r(filed, items=("2.02", "9.01")):
    return Filing("8-K", date.fromisoformat(filed), None, f"r-{filed}", tuple(items))


def _target(rows, today):
    return tg.target_for("XYZ", date.fromisoformat(today), index=lambda t: rows)


def test_the_next_quarter_after_the_last_periodic_filing():
    rows = [_q("2026-09-30", "2026-10-30"), _r("2026-10-21")]
    t, why = _target(rows, "2026-11-05")
    assert why == "" and t.key == "2026-12" and t.last_key == "2026-09"
    assert t.periodic.accession == "a-2026-10-30" and t.release.accession == "r-2026-10-21"


def test_an_earnings_release_without_its_periodic_filing_waits():
    rows = [_q("2026-09-30", "2026-10-30"), _r("2026-10-21"), _r("2027-01-28")]
    t, why = _target(rows, "2027-02-20")
    assert t is None and "waiting" in why


def test_a_recent_release_waits_for_analysts():
    rows = [_q("2026-12-31", "2027-02-01", form="10-K"), _r("2027-01-28")]
    t, why = _target(rows, "2027-02-05")
    assert t is None and "too recent" in why
    t, why = _target(rows, "2027-02-07")
    assert t is not None and t.key == "2027-03"


def test_no_periodic_filing_or_no_period():
    assert _target([_r("2026-10-21")], "2026-11-05") == (None, "no 10-Q or 10-K")
    rows = [Filing("10-Q", date(2026, 10, 30), None, "a", ())]
    assert _target(rows, "2026-11-05") == (None, "no 10-Q or 10-K")


def test_an_old_release_is_not_used():
    rows = [_q("2026-03-31", "2026-04-30"), _r("2026-04-20")]
    t, why = _target(rows, "2026-11-05")
    assert t is None and "no recent" in why


def test_an_item_202_is_required_for_the_release():
    rows = [_q("2026-09-30", "2026-10-30"), _r("2026-10-21", items=("8.01",))]
    t, why = _target(rows, "2026-11-05")
    assert t is None and "no recent" in why


def test_a_52_53_week_quarter_keeps_its_key():
    rows = [_q("2026-09-26", "2026-10-31", form="10-K"), _r("2026-10-30")]
    t, _ = _target(rows, "2026-11-12")
    assert t.key == "2026-12"
    rows = [_q("2027-01-04", "2027-01-31"), _r("2027-01-28")]   # a first-week end names December
    t, _ = _target(rows, "2027-02-10")
    assert t.key == "2027-03"


def test_the_index_never_raises():
    def boom(_t):
        raise RuntimeError("https://efts.sec.gov/x?token=abc")
    t, why = tg.target_for("XYZ", date(2026, 11, 5), index=boom)
    assert t is None and "index" in why and "abc" not in why
