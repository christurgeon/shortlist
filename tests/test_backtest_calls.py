import dataclasses
import json
from datetime import date, timedelta

from shortlist.backtest import calls as C
from shortlist.backtest.prices import PriceHistory
from shortlist.research.models import QualitativeAssessment, ScreeningCall

START = date(2026, 1, 1)


def _series(ticker, n, daily, start=START, skip=()):
    dates, closes = [], []
    for i in range(n):
        d = start + timedelta(days=i)
        if d not in skip:
            dates.append(d)
            closes.append(100.0 * (1 + daily) ** i)
    return PriceHistory(ticker, dates, closes)


def _write(root, ticker, as_of, stance, conviction="MEDIUM", key="acc-pdeadbeef-cabc", **kw):
    a = QualitativeAssessment(ticker=ticker, as_of=f"{as_of}T15:00:00Z",
                              filing_accession="x", filing_date="2026-01-01", model="m",
                              cache_key=f"{key}-{as_of}")
    a.screening_call = ScreeningCall(stance=stance, conviction=conviction, **kw)
    d = root / ticker
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{as_of}.json").write_text(json.dumps(dataclasses.asdict(a), default=str))


def test_load_calls_reads_report_records(tmp_path):
    _write(tmp_path, "AAA", "2026-01-05", "BUY", model_stance="BUY", composite=62.0)
    _write(tmp_path, "BBB", "2026-01-05", "AVOID", model_stance="BUY", stance_clamped=True)
    (tmp_path / "CCC").mkdir()
    (tmp_path / "CCC" / "k.json").write_text(json.dumps({"ticker": "CCC", "as_of": "2026-01-05"}))
    calls = {c.ticker: c for c in C.load_calls(tmp_path)}
    assert set(calls) == {"AAA", "BBB"}
    assert calls["AAA"].as_of == date(2026, 1, 5)
    assert calls["AAA"].model_stance is None          # not clamped: model stance ignored
    assert calls["AAA"].composite == 62.0 and calls["AAA"].prompt == "deadbeef"
    assert calls["BBB"].model_stance == "BUY"


def test_dedupe_keeps_one_call_per_window():
    mk = lambda d: C.Call("AAA", d, "BUY", "LOW")  # noqa: E731
    kept = C.dedupe([mk(date(2026, 1, 1)), mk(date(2026, 1, 2)), mk(date(2026, 2, 1)),
                     mk(date(2026, 2, 5))], horizon_months=1)
    assert [c.as_of for c in kept] == [date(2026, 1, 1), date(2026, 2, 1)]


def test_outcome_enters_after_as_of_and_waits_for_maturity():
    stock, spy = _series("AAA", 200, 0.002), _series("SPY", 200, 0.001)
    call = C.Call("AAA", date(2026, 1, 10), "BUY", "HIGH")
    st, o = C.outcome(call, stock, spy, 1)
    assert st == C.MATURED and o.entry == date(2026, 1, 11)   # no same-day fill
    assert o.exit == date(2026, 2, 11) and o.excess > 0
    assert C.outcome(call, stock, spy, 12) == (C.PENDING, None)


def test_delisted_stock_exits_at_last_close_not_dropped():
    spy = _series("SPY", 200, 0.0)
    stock = _series("DEAD", 60, -0.01)                # stops ~140 days before SPY
    st, o = C.outcome(C.Call("DEAD", date(2026, 1, 5), "BUY", "LOW"), stock, spy, 6)
    assert st == C.DELISTED and o.delisted
    assert o.exit == stock.dates[-1] and o.excess < 0


def test_missing_history_is_counted_as_lost():
    spy = _series("SPY", 200, 0.0)
    call = C.Call("GONE", date(2026, 1, 5), "BUY", "LOW")
    assert C.outcome(call, None, spy, 1) == (C.NO_HISTORY, None)
    assert C.outcome(call, PriceHistory("GONE", [], []), spy, 1) == (C.NO_HISTORY, None)
    rep = C.score([call], {}, spy, [1])
    assert rep["horizons"]["1"]["no_history"] == 1 and rep["horizons"]["1"]["lost_share"] == 1.0


def test_spy_gap_on_entry_day_uses_prior_close():
    stock = _series("AAA", 200, 0.002)
    spy = _series("SPY", 200, 0.001, skip={date(2026, 1, 11)})
    st, o = C.outcome(C.Call("AAA", date(2026, 1, 10), "BUY", "HIGH"), stock, spy, 1)
    assert st == C.MATURED and o.entry == date(2026, 1, 11)


def test_score_separates_buy_from_rest_with_monthly_clustering():
    spy = _series("SPY", 300, 0.0)
    hists = {"UP": _series("UP", 300, 0.003), "DN": _series("DN", 300, -0.003)}
    calls = []
    for m in (1, 2, 3):
        calls += [C.Call("UP", date(2026, m, 5), "BUY", "HIGH", composite=40.0),
                  C.Call("DN", date(2026, m, 5), "AVOID", "MEDIUM", model_stance="BUY",
                         composite=70.0)]
    rep = C.score(calls, hists, spy, [1])
    h1 = rep["horizons"]["1"]
    assert h1["matured"] == 6 and h1["pending"] == 0
    rows = {b["label"]: b for b in h1["buckets"]}
    assert rows["all"]["n"] == 6 and rows["BUY"]["hit_rate"] == 1.0
    assert rows["bullish"]["months"] == 3 and rows["bullish"]["exploratory"]
    assert rows["clamped-from-bullish"]["n"] == 3
    assert h1["bull_vs_rest"]["months"] == 3 and h1["bull_vs_rest"]["mean"] > 0
    assert h1["stance_ic"]["ic"] > 0 and h1["composite_ic"]["ic"] < 0
    assert "EXPLORATORY" in C.render(rep)


def test_to_date_uses_latest_call():
    spy = _series("SPY", 200, 0.0)
    hists = {"AAA": _series("AAA", 200, 0.001)}
    calls = [C.Call("AAA", date(2026, 1, 5), "BUY", "LOW"),
             C.Call("AAA", date(2026, 3, 5), "AVOID", "LOW")]
    rows = {b["label"]: b for b in C.score(calls, hists, spy, [3])["to_date"]["buckets"]}
    assert "AVOID" in rows and "BUY" not in rows


def test_main_filters_and_reports_empty_root(tmp_path, capsys):
    assert C.main(["--root", str(tmp_path)]) == 1
    assert "no screening calls" in capsys.readouterr().err
    _write(tmp_path, "AAA", "2026-01-05", "BUY")
    assert C.main(["--root", str(tmp_path), "--since", "2026-02-01"]) == 1
    assert C.main(["--root", str(tmp_path), "--horizons", "x"]) == 2
