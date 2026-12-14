"""The SUE backtest axis from Alpha Vantage earnings history: point-in-time rebuild, the
cached fetch, the signal source and the accumulate step. Hermetic."""
import json
import os
import time
from datetime import date, timedelta

from shortlist import alphavantage as av
from shortlist import scoring
from shortlist.backtest import earnings_history as eh
from shortlist.backtest.prices import PriceHistory
from shortlist.backtest.signals import SueSignalSource
from shortlist.data.bridge import snapshot_to_metrics
from shortlist.data.models import TickerSnapshot

THRESH = {"price_vs_200dma": [-0.10, 0.30], "rel_strength_6m": [-0.15, 0.25],
          "eps_revision": [-0.05, 0.10], "sue": [-2.0, 2.0]}


def _row(fde, reported, surprise, eps="1.0"):
    return {"fiscalDateEnding": fde, "reportedDate": reported, "reportedEPS": eps,
            "estimatedEPS": "0.9", "surprise": "0.1", "surprisePercentage": surprise,
            "reportTime": "post-market"}


ROWS = [_row("2020-06-30", "2020-07-20", "10"), _row("2020-03-31", "2020-04-20", "2"),
        _row("2019-12-31", "2020-01-20", "-4"), _row("2019-09-30", "2019-10-20", "None"),
        _row("2019-06-30", "2019-07-20", "6"), _row("2019-03-31", "2019-04-20", "1")]


def test_only_reports_before_the_date_count_and_at_most_four():
    e = eh.earnings_asof(ROWS, date(2020, 7, 20))       # the 07-20 print is not yet known
    assert e.last_report_date == "2020-04-20" and not e.last_report_date_estimated
    assert e.recent_surprise_pcts == [2.0, -4.0, 6.0]   # 4 newest reports, "None" skipped
    assert e.quarters == 3 and e.beats == 2 and e.last_surprise_pct == 2.0
    e = eh.earnings_asof(ROWS, date(2020, 7, 21))
    assert e.recent_surprise_pcts == [10.0, 2.0, -4.0] and e.last_report_date == "2020-07-20"
    assert eh.earnings_asof(ROWS, date(2019, 4, 20)) is None


def test_the_rebuilt_section_matches_the_live_sue_definition():
    e = eh.earnings_asof(ROWS, date(2020, 7, 30))
    snap = TickerSnapshot(ticker="AAA", as_of="2020-07-30")
    snap.earnings = e
    m = snapshot_to_metrics(snap)
    assert m.earnings_days_since_last_report == 10
    assert scoring.sue_score(m, THRESH) is not None


def _hist(ticker, n=400, step=0.5):
    d0 = date(2019, 6, 1)
    return PriceHistory(ticker, [d0 + timedelta(days=i) for i in range(n)],
                        [100 + i * step for i in range(n)])


def test_source_ages_the_report_against_the_observation_date_not_the_clock():
    src = SueSignalSource({"AAA": _hist("AAA")}, _hist("SPY", step=0.1), THRESH,
                          {"AAA": ROWS}, min_history=200)
    fresh = src.observe("AAA", date(2020, 7, 25))
    stale = src.observe("AAA", date(2020, 10, 15))      # past the 60-day decay
    assert fresh.signals["sue"] > 50 and "momentum" in fresh.signals
    assert stale.signals["sue"] == 50.0                 # decayed to exactly 0 -> band middle
    assert src.observe("ZZZ", date(2020, 7, 25)) is None


class FakeClient:
    def __init__(self, answers):
        self.answers, self.asked = answers, []

    def earnings(self, symbol):
        self.asked.append(symbol)
        return self.answers.get(symbol, av.Result(av.OK, ROWS))


def test_fetch_respects_the_cap_stops_on_quota_and_keeps_files(tmp_path):
    d = str(tmp_path)
    client = FakeClient({"BBB": av.Result(av.EMPTY), "CCC": av.Result(av.QUOTA, detail="x")})
    rep = eh.fetch_missing(["AAA", "BBB", "CCC", "DDD", "EEE"], d, client, max_calls=4)
    assert rep.fetched == ["AAA"] and rep.empty == ["BBB"]
    assert client.asked == ["AAA", "BBB", "CCC"]        # stopped at the quota answer
    assert set(rep.missing) == {"CCC", "DDD", "EEE"} and rep.stop_reason.startswith("quota")
    assert eh.cached_rows("AAA", d) == ROWS
    again = eh.fetch_missing(["AAA"], d, FakeClient({}), max_calls=5)
    assert again.cached == ["AAA"] and again.fetched == []


def test_a_stale_file_is_refreshed_only_within_the_cap(tmp_path):
    d = str(tmp_path)
    eh.fetch_missing(["AAA"], d, FakeClient({}), max_calls=1)
    old = time.time() - (eh.REFRESH_DAYS + 1) * 86400
    os.utime(tmp_path / "AAA.json", (old, old))
    rep = eh.fetch_missing(["AAA"], d, FakeClient({}), max_calls=0)
    assert rep.cached == ["AAA"]
    rep = eh.fetch_missing(["AAA"], d, FakeClient({}), max_calls=1)
    assert rep.fetched == ["AAA"]


def test_accumulate_step_exits_zero_without_a_key(tmp_path, capsys):
    from shortlist.data.accumulate import main
    assert main(["av-earnings", "--universes", "largecap", "--max-calls", "2",
                 "--cache-dir", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert "earnings history: 0/" in out and "no_key" in out


def test_cli_source_builds_from_the_cache_and_flags_low_coverage(tmp_path, capsys):
    from types import SimpleNamespace
    from shortlist.backtest.cli import _sue_source
    (tmp_path / "AAA.json").write_text(json.dumps({"quarterlyEarnings": ROWS}))
    args = SimpleNamespace(av_cache_dir=str(tmp_path), av_max_calls=0)
    hists = {"AAA": _hist("AAA"), "BBB": _hist("BBB")}
    src = _sue_source(args, ["AAA", "BBB"], hists, _hist("SPY"), THRESH, {})
    assert isinstance(src, SueSignalSource) and set(src.earnings) == {"AAA"}
    assert "EXPLORATORY" in capsys.readouterr().err
