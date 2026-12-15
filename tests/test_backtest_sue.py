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


def _row(fde, reported, rep, est, when="post-market"):
    return {"fiscalDateEnding": fde, "reportedDate": reported, "reportedEPS": rep,
            "estimatedEPS": est, "surprise": "x", "surprisePercentage": "None",
            "reportTime": when}


# Surprises (% of |estimate|): +10, +2, -4, unusable, +6, +1.
ROWS = [_row("2020-06-30", "2020-07-20", "1.10", "1.00"),
        _row("2020-03-31", "2020-04-20", "1.02", "1.00"),
        _row("2019-12-31", "2020-01-20", "0.96", "1.00"),
        _row("2019-09-30", "2019-10-20", "1.00", "None"),
        _row("2019-06-30", "2019-07-20", "1.06", "1.00"),
        _row("2019-03-31", "2019-04-20", "1.01", "1.00")]


def _pcts(e):
    return [round(x, 6) for x in e.recent_surprise_pcts]


def test_only_reports_public_by_the_close_count_and_at_most_four():
    e = eh.earnings_asof(ROWS, date(2020, 7, 20))       # the 07-20 post-market print
    assert e.last_report_date == "2020-04-20" and not e.last_report_date_estimated
    assert _pcts(e) == [2.0, -4.0, 6.0]                 # 4 newest reports, unusable skipped
    assert e.quarters == 3 and e.beats == 2
    e = eh.earnings_asof(ROWS, date(2020, 7, 21))
    assert _pcts(e) == [10.0, 2.0, -4.0] and e.last_report_date == "2020-07-20"
    assert eh.earnings_asof(ROWS, date(2019, 4, 20)) is None


def test_a_pre_market_print_counts_on_its_own_day():
    rows = [_row("2020-06-30", "2020-07-20", "1.10", "1.00", "pre-market")] + ROWS[1:]
    assert eh.earnings_asof(rows, date(2020, 7, 20)).last_report_date == "2020-07-20"


def test_a_beat_on_a_loss_is_positive_whatever_the_vendor_says():
    r = _row("2020-06-30", "2020-07-20", "-0.50", "-1.00")
    r["surprisePercentage"] = "-50"
    assert eh.surprise_pct(r) == 50.0
    r2 = _row("2020-06-30", "2020-07-20", "0.10", "0")
    r2["surprisePercentage"] = "12"
    assert eh.surprise_pct(r2) == 12.0


def test_the_rebuilt_section_matches_the_live_sue_definition():
    e = eh.earnings_asof(ROWS, date(2020, 7, 30))
    snap = TickerSnapshot(ticker="AAA", as_of="2020-07-30")
    snap.earnings = e
    m = snapshot_to_metrics(snap)
    assert m.earnings_days_since_last_report == 10
    assert scoring.sue_score(m, THRESH) is not None


def _hist(ticker, n=700, step=0.5):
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
    src, cov = _sue_source(args, ["AAA", "BBB"], hists, _hist("SPY"), THRESH, {})
    assert isinstance(src, SueSignalSource) and set(src.earnings) == {"AAA"}
    assert cov["share"] == 0.5 and not cov["evaluable"]
    assert "EXPLORATORY" in capsys.readouterr().err


def test_a_weekend_date_uses_the_previous_close(tmp_path):
    # Friday 2020-07-24 post-market print; grid date Sunday 07-26. The return starts at
    # Friday's close, so the print must not count.
    rows = [_row("2020-06-30", "2020-07-24", "1.50", "1.00")] + ROWS[1:]
    d0 = date(2019, 6, 3)
    days = [d0 + timedelta(days=i) for i in range(500) if (d0 + timedelta(days=i)).weekday() < 5]
    hist = PriceHistory("AAA", days, [100 + i * 0.1 for i in range(len(days))])
    spy = PriceHistory("SPY", days, [100 + i * 0.05 for i in range(len(days))])
    src = SueSignalSource({"AAA": hist}, spy, THRESH, {"AAA": rows}, min_history=200)
    sunday = src.observe("AAA", date(2020, 7, 26))
    monday = src.observe("AAA", date(2020, 7, 27))
    assert sunday.signals["sue"] != monday.signals["sue"]
    assert eh.earnings_asof(rows, date(2020, 7, 24)).last_report_date == "2020-04-20"


def test_unservable_tickers_never_starve_untried_ones(tmp_path):
    d = str(tmp_path)
    bad = {f"B{i}": av.Result(av.EMPTY) for i in range(3)}
    bad.update({f"E{i}": av.Result(av.ERROR, detail="Invalid API call") for i in range(2)})
    eh.fetch_missing(list(bad), d, FakeClient(bad), max_calls=10)
    client = FakeClient(bad)
    rep = eh.fetch_missing([*bad, "AAA", "BBB"], d, client, max_calls=2)
    assert client.asked == ["AAA", "BBB"] and rep.fetched == ["AAA", "BBB"]
    assert sorted(rep.empty) == ["B0", "B1", "B2"] and eh.vendor_empty("B0", d)
    assert not list(tmp_path.glob("*.tmp"))


def test_coverage_excludes_vendor_empty_and_disabled_block_spends_nothing(tmp_path):
    from types import SimpleNamespace
    from shortlist.backtest.cli import _sue_source
    for t in ("AAA", "BBB"):
        (tmp_path / f"{t}.json").write_text(json.dumps({"quarterlyEarnings": ROWS}))
    (tmp_path / "CCC.json").write_text(json.dumps({"failed": "empty"}))
    args = SimpleNamespace(av_cache_dir=str(tmp_path), av_max_calls=5)
    hists = {t: _hist(t) for t in ("AAA", "BBB", "CCC")}
    src, cov = _sue_source(args, ["AAA", "BBB", "CCC"], hists, _hist("SPY"), THRESH,
                           {"alphavantage": {"enabled": False}})
    assert cov == {"with_history": 2, "universe": 3, "vendor_empty": 1, "share": 1.0,
                   "evaluable": True}


def test_accumulate_step_leaves_the_deep_reserve(tmp_path, monkeypatch, capsys):
    import yaml

    from shortlist import alphavantage as av
    from shortlist.data.accumulate import main
    budget = tmp_path / "av_budget.json"       # the path the conftest isolation gives
    from shortlist._util import utc_today
    budget.write_text(json.dumps({"day": utc_today().isoformat(), "used": 15, "empty": {}}))
    cfg = tmp_path / "config.yaml"
    cfg.write_text(yaml.safe_dump({"alphavantage": {
        "enabled": True, "daily_budget": 25, "reserve_for_deep": 10, "min_interval_s": 0,
        "budget_path": str(budget), "health_path": str(tmp_path / "h.json")}}))
    monkeypatch.setenv("ALPHAVANTAGE_API_KEY", "KEY")
    sent = []
    monkeypatch.setattr(av, "_http_get", lambda *a, **k: sent.append(a) or (200, {}))
    assert main(["av-earnings", "--universes", "largecap", "--max-calls", "5",
                 "--cache-dir", str(tmp_path / "c"), "--config", str(cfg)]) == 0
    assert "reserved for /deep" in capsys.readouterr().out
    assert json.loads(budget.read_text())["used"] == 15 and not sent
