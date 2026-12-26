"""Rules, client and gates of the point-in-time price universe. Offline."""
from __future__ import annotations

import re
from datetime import date, timedelta
from pathlib import Path

import httpx
import pytest

from shortlist.backtest import pit_run, pit_universe as pit
from shortlist.backtest.pit_universe import Candidate, Series
from shortlist.data.alpaca_bars import AlpacaData, AlpacaError

NOTE = Path(__file__).parents[1] / "docs/audits/2026-12-24-pit-price-universe-prereg.md"


def test_title_patterns_are_the_registered_ones():
    block = re.search(r"\n   ```\n(.*?)\n   ```", NOTE.read_text(), re.S)
    lines = [x.strip() for x in block[1].splitlines() if x.strip()]
    assert [pit._TITLE_1.pattern, pit._TITLE_2.pattern] == lines


@pytest.mark.parametrize("raw,want", [
    (" aapl ", "AAPL"), ("BRK-B", "BRK.B"), ("BRKA", "BRK.A"), ("BRKB", "BRK.B"), ("BF/B", "BF.B"),
    ("JPM-PC", None), ("ABC-W", None), ("TOOLONG", None), ("AB1", None), ("", None), (None, None)])
def test_symbol_forms(raw, want):
    assert pit.alpaca_symbol(raw) == want


def test_title_filter():
    assert pit.title_excluded("Churchill Capital Corp IV")
    assert pit.title_excluded("Gabelli Equity Trust Inc")
    assert pit.title_excluded("XYZ ACQUISITION CORP")
    assert not pit.title_excluded("Northern Trust Corp")
    assert not pit.title_excluded("Fundamental Global Inc")


def test_grids_match_the_registered_period_counts():
    assert [len(pit_run.grid(h)) for h in pit.HORIZONS] == [109, 36, 18]
    assert set(pit_run.grid(3)) | set(pit_run.grid(6)) <= set(pit_run.grid(1))


def test_one_security_per_issuer():
    c = [Candidate(1, "AAA", 5.0), Candidate(1, "AAAB", 9.0), Candidate(2, "ZZ", 7.0), Candidate(2, "YY", 7.0),
         Candidate(19617, "AMJ", 99.0), Candidate(19617, "JPM", 50.0), Candidate(312070, "VXX", 80.0),
         Candidate(948046, "DB", 3.0), Candidate(1159508, "DB", 3.0)]
    got = [(x.symbol, g) for x, g in pit.select_members(c)]
    assert got == [("JPM", "large"), ("AAAB", "large"), ("YY", "large"), ("DB", "large")]


def test_groups_split_at_500():
    got = pit.select_members(Candidate(i, f"S{i}", float(i)) for i in range(1, 503))
    assert [g for _, g in got] == ["large"] * 500 + ["small"] * 2


SPY = list(range(1000, 1400))


def test_segments_split_at_a_gap_of_20_missing_days():
    days = SPY[:50] + SPY[69:100] + SPY[120:130]      # 19 days missing, then 20
    s = Series(days, [1.0] * len(days))
    assert pit.segments(s, SPY) == [(0, 80), (81, 90)]
    assert pit.segment_at(s, pit.segments(s, SPY), SPY[125]) == (81, 86, 90)
    assert pit.segment_at(s, pit.segments(s, SPY), SPY[110]) is None


def test_zero_volume_filler_is_not_a_bar():
    s = pit.drop_untraded([1, 2, 3, 4], [10.0, 11.0, 11.0, 11.0], [5.0, 5.0, 0.0, 0.0])
    assert (list(s.days), list(s.closes)) == ([1, 2], [10.0, 11.0])


def _exit(closes, end, mergers=(), i0=0):
    s = Series(SPY[: len(closes)], closes)
    return pit.find_exit(s, i0, len(closes) - 1, SPY[end], mergers)


def test_a_live_name_exits_at_the_exit_day_with_no_loss():
    x = _exit([10.0] * 5 + [2.0] * 5, 7)
    assert (x.ratio, x.day, x.stopped, x.distress) == (0.2, SPY[7], False, False)
    assert pit.excess_return(x, 1.0, 100, 100, 110) == pytest.approx(0.2 - 1.1)


def test_no_bar_on_the_exit_day_but_later_bars_uses_the_bar_before():
    s = Series([SPY[0], SPY[3], SPY[8]], [10.0, 12.0, 99.0])
    x = pit.find_exit(s, 0, 2, SPY[5], [])
    assert (x.ratio, x.day, x.stopped) == (1.2, SPY[3], False)


def test_a_distress_exit_takes_the_loss_and_then_the_spy_return():
    x = _exit([10.0, 10.0, 5.0], 20)
    assert x.stopped and x.distress and not x.merger
    assert pit.excess_return(x, 0.30, 100, 110, 121) == pytest.approx(0.5 * 0.7 * 1.1 - 1.21)
    assert pit.excess_return(x, 1.0, 100, 110, 121) == pytest.approx(-1.21)


def test_no_loss_with_a_merger_record_or_a_high_last_close():
    assert not _exit([10.0, 10.0, 5.0], 20, [SPY[2] + 30]).distress
    assert _exit([10.0, 10.0, 5.0], 20, [SPY[2] + 31]).distress
    x = _exit([10.0, 10.0, 5.01], 20)
    assert x.stopped and not x.distress
    assert pit.excess_return(x, 1.0, 100, 100, 100) == pytest.approx(0.501 - 1.0)


def test_five_times_gain_marks_the_window():
    assert _exit([1.0, 1.0, 5.0, 5.0], 3).broken_day == SPY[2]
    assert _exit([1.0, 5.0, 5.0, 5.0], 3, i0=1).broken_day is None


def test_history_rules():
    calm = [10.0 + 0.001 * (i % 2) for i in range(250)]
    moving = [10.0 + 0.2 * (i % 2) for i in range(250)]
    assert pit.passes_history(calm) == (True, False)
    assert pit.passes_history(moving) == (True, True)
    assert pit.passes_history(moving[:199]) == (False, False)


def test_pack_round_trip():
    days, closes, vols = pit_run.unpack(pit_run.pack([(5, 1.5, 2.0), (6, 2.5, 0.0)]))
    assert (list(days), list(closes), list(vols)) == ([5, 6], [1.5, 2.5], [2.0, 0.0])
    assert [len(x) for x in pit_run.unpack(pit_run.pack([]))] == [0, 0, 0]


def test_liquidity_uses_only_the_month_before_the_grid_date(tmp_path):
    db = pit_run.open_store(tmp_path)
    bar = lambda m, c, v: {"t": f"2017-{m:02d}-01T04:00:00Z", "c": c, "v": v, "vw": 10.0}  # noqa: E731
    months = pit_run.Counter({(2017, m): 20 for m in range(1, 13)})
    pit_run._save(db, "monthly", "A", "x", [bar(8, 5.0, 4e6), bar(9, 4.99, 9e9), bar(10, 9.0, 3.9e6)])
    got = pit_run.monthly_dollar_volume(db, "A", "x", months)
    assert list(got[:4]) == [2e6, 0.0, 0.0, 0.0]


def _stats(m1, t1, m3):
    return {(s, g, v, h): {"mean": m1 if h == 1 else m3, "t": t1} for s in pit_run.SIGNALS
            for g in ("large", "small") for v in pit_run._VERSIONS for h in pit.HORIZONS}


def test_judge():
    ic = _stats(0.02, 2.0, 0.01)
    assert pit_run.judge(ic, "risk") == "pass"
    ic["risk", "small", "-100%", 1] = {"mean": 0.02, "t": 1.99999}
    assert pit_run.judge(ic, "risk") == "inconclusive"
    assert pit_run.judge(ic, "momentum") == "pass"
    assert pit_run.judge(_stats(0.0, 0.0, 1.0), "risk") == "not supported"


def test_run_needs_the_checks_and_runs_once(tmp_path):
    db = pit_run.open_store(tmp_path)
    with pytest.raises(SystemExit, match="checks have not passed"):
        pit_run.run(db, {}, "config.yaml", tmp_path / "r.json")
    db.executemany("insert into done values(?, '')", [("check",), ("run",)])
    (tmp_path / "r.json").write_text("{}")
    with pytest.raises(SystemExit, match="already ran"):
        pit_run.run(db, {}, "config.yaml", tmp_path / "r.json")


def _api(monkeypatch, handler):
    monkeypatch.setenv("APCA_API_KEY_ID", "KEYVALUE")
    monkeypatch.setenv("APCA_API_SECRET_KEY", "SECRETVALUE")
    monkeypatch.setattr("time.sleep", lambda _s: None)
    return AlpacaData(client=httpx.Client(transport=httpx.MockTransport(handler)))


def _bars(api):
    return api.bars(["A"], timeframe="1Day", start="2016-01-04", end="2016-02-01", asof="2016-02-01",
                    adjustment="all")


def test_client_joins_pages_and_sends_get_only(monkeypatch):
    seen = []

    def handler(req):
        seen.append(req.method)
        second = "page_token" in req.url.params
        return httpx.Response(200, json={"bars": {"A": [{"c": 2 if second else 1}]},
                                         "next_page_token": None if second else "p2"})
    assert _bars(_api(monkeypatch, handler)) == {"A": [{"c": 1}, {"c": 2}]}
    assert seen == ["GET", "GET"]


def test_client_refuses_a_partial_result_and_hides_the_keys(monkeypatch):
    def handler(req):
        if "page_token" in req.url.params:
            return httpx.Response(403, text="denied for KEYVALUE SECRETVALUE")
        return httpx.Response(200, json={"bars": {"A": [{"c": 1}]}, "next_page_token": "p2"})
    with pytest.raises(AlpacaError) as e:
        _bars(_api(monkeypatch, handler))
    assert "403" in str(e.value) and "VALUE" not in str(e.value)


def test_client_waits_for_the_rate_limit_reset_and_retries(monkeypatch):
    replies = [httpx.Response(429, headers={"x-ratelimit-reset": "1012"}),
               httpx.Response(200, json={"bars": {"A": [{"c": 1}]}})]
    api, waits = _api(monkeypatch, lambda _req: replies.pop(0)), []
    monkeypatch.setattr("time.sleep", waits.append)
    monkeypatch.setattr("time.time", lambda: 1000.0)
    assert _bars(api) == {"A": [{"c": 1}]}
    assert 12.0 in waits


def test_client_stops_when_the_rate_limit_does_not_clear(monkeypatch):
    api = _api(monkeypatch, lambda _req: httpx.Response(429))
    with pytest.raises(AlpacaError, match="429"):
        _bars(api)
    assert api.requests == 4


@pytest.mark.parametrize("body", [{"message": "x"}, {"bars": None}, []])
def test_client_refuses_a_response_without_the_data_field(monkeypatch, body):
    with pytest.raises(AlpacaError, match="bars"):
        _bars(_api(monkeypatch, lambda _req: httpx.Response(200, json=body)))


def test_client_accepts_an_empty_result(monkeypatch):
    assert _bars(_api(monkeypatch, lambda _req: httpx.Response(200, json={"bars": {}}))) == {}


def test_later_bars_do_not_change_a_signal():
    from shortlist.config import load_config
    config = load_config(Path(__file__).parents[1] / "config.yaml")
    days = [date(2016, 1, 4) + timedelta(days=i) for i in range(600)]
    closes = [100 + 10 * ((i * 7919) % 13) / 13 + i / 50 for i in range(600)]
    spy = [200 + 5 * ((i * 104729) % 11) / 11 + i / 40 for i in range(600)]
    full = pit_run.Market([d.toordinal() for d in days], spy)
    cut = pit_run.Market([d.toordinal() for d in days[:401]], spy[:401])
    a = pit_run.signals(config, "A", days[:401], closes[:401], full, 400)
    assert a == pit_run.signals(config, "A", days[:401], closes[:401], cut, 400)
    assert a["risk"] is not None and a["momentum"] is not None


LIVE = ["AAA", "BBB", "CCC", "DDD", "EEE", "FFF", "GGG"]


class _FakeCopies:
    """Two copies; DEAD and SOLD leave the second one."""

    def __init__(self):
        self.pairs = [(i, s) for i, s in enumerate([*LIVE, "DEAD", "SOLD", "FUND"], 1)]
        months = pit_run.grid(1)
        self.days = ["2017-08-28", "2021-01-01"]
        self.at = [0 if t < date(2021, 1, 1) else 1 for t in months]
        self.rows = [{p: p == 9 for p in range(10)}, {p: p == 9 for p in (*range(7), 9)}]
        self.first = dict.fromkeys(range(10), self.days[0])
        self.last = {p: self.days[p in self.rows[1]] for p in range(10)}
        self.wanted = list(range(9))

    asofs = pit_run.Copies.asofs


def _fill(db):
    import random
    days = [d for i in range((pit.DATA_END - pit.DATA_START).days + 1)
            if (d := pit.DATA_START + timedelta(days=i)).weekday() < 5]
    copies = _FakeCopies()
    ends = {"DEAD": date(2020, 3, 18), "SOLD": date(2020, 6, 17)}
    for k, sym in enumerate(["SPY", *LIVE, "DEAD", "SOLD"]):
        rng, px, bars, month = random.Random(k), 50.0, [], {}
        for d in days:
            if d > ends.get(sym, pit.DATA_END):
                break
            px = max(8.0, px * (1 + rng.gauss(0.0004, 0.004 * (k % 5 + 1))))
            close = px * (0.4 if d == ends.get(sym) else 1.0)
            bars.append({"t": f"{d}T04:00:00Z", "c": close, "v": 1e6, "vw": close})
            month[d.replace(day=1)] = {"t": f"{d.replace(day=1)}T04:00:00Z", "c": 50.0, "v": 1e8 * k, "vw": 5.0}
        for asof in [*copies.days, pit.DATA_END.isoformat()]:
            pit_run._save(db, "daily", sym, asof, bars)
            pit_run._save(db, "monthly", sym, asof, list(month.values()))
    db.execute("insert into mergers values('SOLD', ?)", (ends["SOLD"].toordinal(),))
    return copies, ends


def test_every_stage_on_synthetic_bars(tmp_path, monkeypatch):
    monkeypatch.setattr(pit, "LARGE_N", 5)
    # The guard reads the peak of the whole test process, not of this stage.
    monkeypatch.setattr(pit_run, "MAX_RSS_MB", float("inf"))
    from shortlist.config import load_config
    config = load_config(Path(__file__).parents[1] / "config.yaml")
    db = pit_run.open_store(tmp_path)
    copies, ends = _fill(db)
    pit_run.build_universe(db, copies, None)
    count = dict(db.execute("select symbol, count(*) from member group by symbol"))
    assert count == {**dict.fromkeys(LIVE, 109), "DEAD": 31, "SOLD": 34}
    pit_run.build_observations(db, config, None)
    w = {(h, s): (st, d, m, r0, r30) for h, s, st, d, m, r0, r30 in db.execute(
        "select h, symbol, stopped, distress, merger, r0, r30 from window where t=?",
        (date(2020, 3, 1).toordinal(),))}
    assert w[1, "DEAD"][:3] == (1, 1, 0) and w[1, "DEAD"][4] < w[1, "DEAD"][3]
    assert w[3, "SOLD"][:3] == (0, 0, 0) and w[6, "SOLD"][:3] == (1, 0, 1)
    out = pit_run.summarize(db)
    n = {(x["signal"], x["group"], x["loss"], x["h"]): x["n"] for x in out["ic"]}
    assert (n["risk", "all", "0%", 1], n["momentum", "large", "-30%", 3], n["risk", "large", "-100%", 6]) == (109, 36, 18)
    assert out["years"]["2020"]["exits"] == 2 and out["years"]["2020"]["distress"] == 1
    assert out["years"]["2020"]["merger"] == 1
    assert out["removed_share"]["title_filter"] == pytest.approx((40 * 1 + 69 * 1) / (40 * 10 + 69 * 8))
    assert dict(db.execute("select symbol, max(ended) from member group by symbol")) == {
        **dict.fromkeys(LIVE, 0), "DEAD": 1, "SOLD": 1}
    assert set(out["verdict"]) == {"risk", "momentum"}


def test_memory_guard_stops(monkeypatch):
    monkeypatch.setattr(pit_run, "MAX_RSS_MB", 1)
    with pytest.raises(SystemExit, match="peak memory"):
        pit_run._guard_memory()
