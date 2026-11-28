"""The day boundary is UTC: day keys must not depend on the host's local zone."""
import time
from datetime import date

import pytest

from shortlist._util import utc_today
from shortlist.data.sources.yahoo import YahooSource
from shortlist.research import earnings_moves as em


def test_yahoo_source_and_earnings_moves_use_the_same_cache_file(tmp_path, monkeypatch):
    seen = []

    def fake_read(path):
        seen.append(path)
        return {"chart": {"result": None}}
    monkeypatch.setattr(em, "read_json_cache", fake_read)
    em.daily_closes("aapl", cache_dir=str(tmp_path))
    src = YahooSource(cache_dir=str(tmp_path))
    assert seen == [src._cache_path("AAPL")]


# 26 hours apart, so at every instant at least one of them is on a different date than UTC.
_FAR_ZONES = ("Etc/GMT-14", "Etc/GMT+12")


@pytest.fixture
def far_zone(monkeypatch):
    if not hasattr(time, "tzset"):
        pytest.skip("time.tzset is POSIX-only")

    def use(zone):
        monkeypatch.setenv("TZ", zone)
        time.tzset()
    yield use
    monkeypatch.undo()      # restore TZ first, then tell the C library about it
    time.tzset()


def test_far_zones_really_shift_the_local_date(far_zone):
    local_days = set()
    for zone in _FAR_ZONES:
        far_zone(zone)
        local_days.add(date.today())
    assert local_days - {utc_today()}, "the fixture did not move the local date off UTC"


@pytest.mark.parametrize("zone", _FAR_ZONES)
def test_day_keys_follow_utc_in_any_local_zone(zone, far_zone, tmp_path):
    from shortlist.research import durability, options
    far_zone(zone)
    before = utc_today()
    name = YahooSource(cache_dir=str(tmp_path))._cache_path("X").name
    seams = {options._today(), durability._today()}
    days = {before, utc_today()}            # UTC midnight can fall between the reads
    assert name in {f"X-{d.isoformat()}.json" for d in days}
    assert seams <= days
