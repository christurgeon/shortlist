"""The daily tests of the sources that the capture does not read: faults, switches and alerts."""
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
import yaml

from shortlist import source_health as sh
from shortlist.data import source_check as sc
from shortlist.data import source_probes as sp
from shortlist.ideas import leads

CONFIG = yaml.safe_load((Path(__file__).parents[1] / "config.yaml").read_text())
PAID = {"fmp", "alphavantage"}


@pytest.fixture(autouse=True)
def keys(monkeypatch):
    for name in ("FINNHUB_API_KEY", "FRED_API_KEY"):
        monkeypatch.setenv(name, "k")


def _error(code):
    request = httpx.Request("GET", "https://x.test")
    return httpx.HTTPStatusError("bad", request=request, response=httpx.Response(code, request=request))


@pytest.mark.parametrize("error, status", [
    (sp.Changed("x"), sh.SCHEMA), (leads.FormatChanged("x"), sh.SCHEMA),
    (leads.LeadError("finnhub.io: HTTP 404"), sh.SCHEMA), (leads.LeadError("finnhub.io: HTTP 403"), sh.DENIED),
    (RuntimeError("HTTP 503"), sh.ERROR), (RuntimeError("HTTP 429"), sh.ERROR), (_error(410), sh.SCHEMA),
    (_error(500), sh.ERROR), (httpx.ConnectTimeout("slow"), sh.ERROR)])
def test_a_change_alerts_at_once_and_an_outage_waits(error, status):
    assert sp.status_of(error) == status


@pytest.mark.parametrize("body, ok", [
    ([{"datetime": 1, "headline": "A"}], True), ([], False), ({"error": "x"}, False),
    ([{"time": 1, "title": "A"}], False)])
def test_news_in_a_new_format_is_found(monkeypatch, body, ok):
    monkeypatch.setattr("shortlist.research.news._get", lambda *a: body)
    if ok:
        sp._news({})
    else:
        with pytest.raises(sp.Changed):
            sp._news({})


def test_results_without_the_known_fields_are_found(monkeypatch):
    row = {"symbol": "A", "date": "2026-12-30", "epsActual": 1, "epsEstimate": 2, "revenueActual": 9e9, "revenueEstimate": 9e9}
    real = leads.results

    def answer(rows):
        monkeypatch.setattr(leads, "results", lambda day, cfg: real(day, cfg, get=lambda *a: {"earningsCalendar": rows}))
    answer([row])               # below the forecast: healthy all the same
    sp._results({})
    answer([{**row, "epsEstimate": None}])
    with pytest.raises(sp.Changed):
        sp._results({})


def test_the_holidays_without_results_are_not_a_fault(monkeypatch):
    row = {"symbol": "A", "epsActual": 1, "epsEstimate": 1, "revenueActual": 9e9, "revenueEstimate": 9e9}
    real = leads.results

    def answer(url, params, headers):
        last = "2026-12-21"
        return {"earningsCalendar": [{**row, "date": last}] if params["from"] <= last <= params["to"] else []}
    monkeypatch.setattr(leads, "results", lambda day, cfg: real(day, cfg, get=answer))
    monkeypatch.setattr(sp, "utc_today", lambda: date(2027, 1, 5))
    sp._results({})


def test_a_report_with_a_missing_section_is_found(monkeypatch):
    text = "x" * sp._MIN_SECTION
    monkeypatch.setattr("shortlist.research.filings.fetch_10k",
                        lambda t: SimpleNamespace(business=text, risk_factors="", mda=text))
    with pytest.raises(sp.Changed, match="risk_factors"):
        sp._tenk({})


def test_one_economic_series_that_stops_is_found(monkeypatch):
    monkeypatch.setattr("shortlist.data.macro._fetch_series", lambda sid, key: ("d", None if sid == "VIXCLS" else 1.0))
    with pytest.raises(sp.Changed, match="VIXCLS"):
        sp._fred(CONFIG)


@pytest.mark.parametrize("snap, error", [
    ({}, None), ({"statements": None}, sp.Changed), ({"statements": None, "errors": ["fmp.income: HTTP 402"]}, RuntimeError)])
def test_fmp(monkeypatch, snap, error):
    full = {**dict.fromkeys(sp._FMP_PARTS, 1), "errors": []}

    async def collect(tickers, sources):
        return [SimpleNamespace(**{**full, **snap})]
    monkeypatch.setenv("FMP_API_KEY", "k")
    monkeypatch.setattr("shortlist.data.collector.collect_async", collect)
    if error is None:
        sp._fmp(CONFIG)
    else:
        with pytest.raises(error):
            sp._fmp(CONFIG)


def test_the_config_has_a_switch_for_each_test_and_only_the_paid_ones_are_off():
    keys = {p[0] for p in sc.PROBES} | {p.key for p in sp.PROBES}
    assert set(CONFIG["source_tests"]) == keys
    assert {k for k, on in CONFIG["source_tests"].items() if not on} == PAID
    assert {p.key for p in sp.PROBES if not p.default} == PAID


def _run(tmp_path, monkeypatch, tests, check):
    monkeypatch.setattr(sc, "PROBES", (("wsb", "SPY", "social"),))
    monkeypatch.setattr(sp, "PROBES", (sp.Probe("fmp", "FMP", check, False),))
    (tmp_path / "s").mkdir(exist_ok=True)
    asked = []

    def collect(tickers, sources):
        asked.extend(sources)
        return [SimpleNamespace(errors=[], social=1)]
    sc.run(tmp_path / "s", "2026-12-30", health_path=str(tmp_path / "h.json"), collect=collect,
           config={"source_tests": tests})
    return asked


def test_a_test_that_is_off_makes_no_request_and_stops_its_alert(tmp_path, monkeypatch):
    def broken(config):
        raise sp.Changed("new format")
    path = str(tmp_path / "h.json")
    assert _run(tmp_path, monkeypatch, {"fmp": True}, broken) == ["wsb"]
    assert any("FMP" in a and "new format" in a for a in sh.pending_alerts(path=path))

    def never(config):
        raise AssertionError("asked")
    assert _run(tmp_path, monkeypatch, {"wsb": False}, never) == []
    assert "FMP" not in Path(path).read_text() and "wsb" not in Path(path).read_text()


def test_alpha_vantage_keeps_its_own_record(tmp_path, monkeypatch):
    asked = []
    monkeypatch.setattr("shortlist.alphavantage.Client", lambda cfg, **kw: SimpleNamespace(earnings_estimates=asked.append))
    with pytest.raises(sp.SelfRecorded):
        sp._alphavantage({"alphavantage": {"enabled": True}})
    assert asked == [sp._STOCK]
    _run(tmp_path, monkeypatch, {"fmp": True}, sp._alphavantage)
    assert "FMP" not in Path(tmp_path / "h.json").read_text()
