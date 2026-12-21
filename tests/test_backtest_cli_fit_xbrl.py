"""Offline runs of the backtest CLI's XBRL source, CSV writer and `--fit` path."""
import asyncio
import csv
import json
from datetime import date

import httpx
import pytest

from shortlist.backtest import cli
from shortlist.backtest.engine import BacktestReport, SignalReport
from shortlist.backtest.metrics import ICStats, QuantileResult
from shortlist.backtest.prices import PriceHistory, _add_months
from shortlist.backtest.signals import Observation

CIKS = {"AAA": 1, "BBB": 2, "CCC": 3, "IFRS": 4, "DOWN": 5}
REVENUE_GROWTH = {"AAA": 0.15, "BBB": 0.10, "CCC": 0.05}


def _companyfacts(growth):
    rows = [{"start": f"{y}-01-01", "end": f"{y}-12-31", "val": 1000 * (1 + growth) ** i,
             "filed": f"{y + 1}-02-01", "form": "10-K"}
            for i, y in enumerate((2020, 2021, 2022))]
    return {"facts": {"us-gaap": {"Revenues": {"units": {"USD": rows}}}}}


@pytest.fixture
def sec(monkeypatch):
    """Serve SEC from memory. Yields the requests, so a test can assert on them."""
    requests = []

    def handler(request):
        requests.append(request)
        path = request.url.path
        if path.endswith("company_tickers.json"):
            return httpx.Response(200, json={
                str(i): {"ticker": t, "cik_str": c} for i, (t, c) in enumerate(CIKS.items())})
        ticker = next(t for t, c in CIKS.items() if path.endswith(f"CIK{c:010d}.json"))
        if ticker == "DOWN":
            return httpx.Response(500)
        if ticker == "IFRS":
            return httpx.Response(200, json={"facts": {"ifrs-full": {}}})
        return httpx.Response(200, json=_companyfacts(REVENUE_GROWTH[ticker]))

    real = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: real(
        **kw, transport=httpx.MockTransport(handler)))
    monkeypatch.setenv("SEC_IDENTITY", "test@example.com")
    return requests


def _monthly_history(ticker, rate, start=date(2020, 1, 1), months=60):
    """One close on the first of each month, so a 1-month forward return is `rate`."""
    closes = [100.0 * (1 + rate) ** i for i in range(months)]
    return PriceHistory(ticker, [_add_months(start, i) for i in range(months)], closes,
                        nominal_closes=list(closes))


def test_load_companyfacts_resolves_only_us_gaap_filers(sec, tmp_path, capsys):
    load = cli._load_companyfacts(["AAA", "IFRS", "DOWN", "NOPE", "BBB"], str(tmp_path), "2026-06")
    resolved, index = asyncio.run(load)

    assert resolved == ["AAA", "BBB"]
    assert index == {t: f"{c:010d}" for t, c in CIKS.items()}
    assert json.loads((tmp_path / "CIK0000000001-2026-06.json").read_text()) == _companyfacts(0.15)
    assert not (tmp_path / "CIK0000000005-2026-06.json").exists()
    assert {r.headers["User-Agent"] for r in sec} == {"test@example.com"}
    assert capsys.readouterr().err.splitlines() == [
        "warn: IFRS has no us-gaap companyfacts (IFRS/20-F foreign issuer or recent spin-off)",
        "warn: DOWN companyfacts fetch failed: HTTPStatusError",
        "warn: NOPE not in SEC ticker map",
    ]


def test_load_companyfacts_returns_empty_when_the_ticker_map_fails(monkeypatch, tmp_path, capsys):
    async def boom(*a, **k):
        raise RuntimeError("down")

    monkeypatch.setenv("SEC_IDENTITY", "test@example.com")
    monkeypatch.setattr(cli, "fetch_cik_index", boom)
    assert asyncio.run(cli._load_companyfacts(["AAA"], str(tmp_path), "2026-06")) == ([], {})
    assert "SEC ticker map fetch failed: RuntimeError" in capsys.readouterr().err


def test_load_companyfacts_requires_a_contact_identity(monkeypatch, tmp_path):
    monkeypatch.delenv("SEC_IDENTITY", raising=False)
    with pytest.raises(RuntimeError, match="SEC_IDENTITY"):
        asyncio.run(cli._load_companyfacts(["AAA"], str(tmp_path), "2026-06"))


def test_write_csv_leaves_absent_statistics_blank(tmp_path):
    report = BacktestReport(
        universe=["AAA"], price_asof=None, horizons=[3], return_mode="excess",
        reports=[
            SignalReport("growth", 3, ts_ic=ICStats(0.05, 0.2, 0.25, 1.2, 0.6, 30),
                         xs_ic=ICStats(0.03, 0.1, 0.3, 2.1, 0.7, 40),
                         spread=QuantileResult([0.0, 0.1], 0.1, True, 2, 60),
                         n_obs=60, breadth=2.0, notes=[]),
            SignalReport("value", 3, ts_ic=None, xs_ic=None, spread=None,
                         n_obs=0, breadth=0.0, notes=[]),
        ], caveats=[])
    path = tmp_path / "out.csv"
    cli._write_csv(report, path)

    with open(path, newline="") as f:
        assert list(csv.reader(f)) == [
            ["signal", "horizon", "ts_ic_mean", "ts_t", "xs_ic_mean", "xs_t", "hit_rate",
             "spread", "n_obs", "breadth"],
            ["growth", "3", "0.05", "1.2", "0.03", "2.1", "0.6", "0.1", "60", "2.0"],
            ["value", "3", "", "", "", "", "", "", "0", "0.0"],
        ]


@pytest.fixture
def xbrl_argv(sec, monkeypatch, tmp_path):
    """`--source xbrl` arguments for three names whose growth score ranks as their return."""
    async def fake_load(tickers, cache_dir, today):
        rates = {"AAA": 0.03, "BBB": 0.02, "CCC": 0.01}
        return ({t: _monthly_history(t, rates[t]) for t in tickers},
                _monthly_history("SPY", 0.0))

    monkeypatch.setattr(cli, "_load_histories", fake_load)
    return ["--tickers", "AAA,BBB,CCC", "--source", "xbrl", "--horizons", "1",
            "--start", "2023-06-01", "--end", "2023-09-01", "--buckets", "3",
            "--xbrl-cache-dir", str(tmp_path / "xbrl"), "--json"]


def test_main_xbrl_scores_cached_facts_against_forward_returns(xbrl_argv, tmp_path, capsys):
    path = tmp_path / "out.csv"
    assert cli.main([*xbrl_argv, "--csv", str(path)]) == 0

    signals = {s["signal"]: s for s in json.loads(capsys.readouterr().out)["signals"]}
    growth = signals["growth"]
    assert growth["n_obs"] == 12                      # 3 names x 4 monthly dates
    assert growth["spread"]["buckets"] == [0.01, 0.02, 0.03]
    assert growth["spread"]["spread"] == 0.02
    with open(path, newline="") as f:
        rows = {r["signal"]: r for r in csv.DictReader(f)}
    assert rows.keys() == signals.keys()
    assert (rows["growth"]["spread"], rows["growth"]["n_obs"]) == ("0.02", "12")


def test_main_fit_refuses_a_short_history(xbrl_argv, capsys):
    argv = [*xbrl_argv, "--fit", "--fit-horizon", "1", "--fit-axes", "growth"]
    assert cli.main(argv) == 0
    out = capsys.readouterr()
    assert out.out == ""
    assert "need >= 36 periods to fit weights, have 4" in out.err
    assert "do not change config" in out.err


class _PlantedSource:
    """With equal weights, the first two of five names rank in the wrong order. One step of
    weight toward `quality` corrects the order."""
    name = "planted"
    SIGNALS = {"A": (10, 31), "B": (20, 20), "C": (30, 30), "D": (40, 40), "E": (50, 50)}

    def observe(self, ticker, as_of):
        quality, growth = self.SIGNALS[ticker]
        return Observation(as_of, ticker, {"quality": quality, "growth": growth})


def _run_planted_fit(*extra, config=None):
    args = cli.build_arg_parser().parse_args(
        ["--source", "xbrl", "--fit", "--fit-horizon", "1", "--fit-axes", "quality,growth",
         *extra])
    hists = {t: _monthly_history(t, 0.01 * i) for i, t in enumerate("ABCDE", start=1)}
    weights = {"quality": 0.2, "growth": 0.2, "momentum": 0.6}
    return cli._run_fit(args, _PlantedSource(), hists, _monthly_history("SPY", 0.0),
                        date(2020, 1, 1), date(2023, 6, 1),
                        {"weights": weights} if config is None else config)


def test_run_fit_reports_the_planted_weights(capsys):
    assert _run_planted_fit("--json") == 0
    d = json.loads(capsys.readouterr().out)

    # One 1.25x step from 0.5/0.5, then half of the move back toward the prior.
    quality, growth = d["axes"]["quality"], d["axes"]["growth"]
    assert (quality["prior_within_block"], growth["prior_within_block"]) == (0.5, 0.5)
    assert (quality["fitted_preshrink"], growth["fitted_preshrink"]) == (0.5556, 0.4444)
    assert (quality["fitted_shrunk"], growth["fitted_shrunk"]) == (0.5278, 0.4722)
    # The two axes hold 0.4 of the config weight; the momentum weight stays out of the fit.
    assert d["config_mapped"] == {"quality": 0.2111, "growth": 0.1889}

    assert d["oos"]["n_periods"] == 42
    assert d["oos"]["prior_oos_ic"] == pytest.approx(0.9)    # one adjacent swap in five names
    assert d["oos"]["shrunk_oos_ic"] == pytest.approx(1.0)
    assert d["oos"]["fold_diffs"] == [0.1] * 5


def test_run_fit_text_report_goes_to_stderr(capsys):
    assert _run_planted_fit() == 0
    out = capsys.readouterr()
    assert out.out == ""
    row = next(line for line in out.err.splitlines() if "quality" in line)
    assert [c.strip() for c in row.strip("│ ").split("│")][:5] == [
        "quality", "0.500", "0.556", "0.528", "0.211"]


def test_run_fit_rejects_a_non_fundamental_axis(capsys):
    assert _run_planted_fit("--fit-axes", "quality,momentum") == 2
    assert "got ['momentum']" in capsys.readouterr().err


def test_run_fit_rejects_a_config_without_weights(capsys):
    assert _run_planted_fit(config={"thresholds": {}}) == 2
    assert "'weights' block is missing/invalid" in capsys.readouterr().err
