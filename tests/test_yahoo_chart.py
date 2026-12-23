import asyncio
from datetime import date

import httpx
import pytest

from shortlist._util import utc_today
from shortlist.backtest.prices import fetch_history
from shortlist.data import yahoo_chart as yc
from shortlist.data.cache_prune import Pruned, prune
from shortlist.data.sources.yahoo import YahooSource
from shortlist.forecast import prices as forecast_prices
from shortlist.research import earnings_moves as em

UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) shortlist/0.1"
URL = "https://query1.finance.yahoo.com/v8/finance/chart/"
FIVE_YEARS = {"range": "5y", "interval": "1d"}
EMPTY = {"chart": {"result": None, "error": {"code": "Not Found"}}}
TS = 1_700_000_000


def _resp(status, payload=None):
    return httpx.Response(status, json=payload, request=httpx.Request("GET", URL + "X"))


def test_url_and_params():
    assert yc.chart_url("brk-b") == URL + "brk-b"
    assert yc.FIVE_YEAR_PARAMS == FIVE_YEARS
    assert yc.period_params(1, 2) == {"period1": 1, "period2": 2, "interval": "1d",
                                      "events": "splits"}


def test_cache_file_names():
    day = date(2026, 1, 2)
    assert str(yc.day_cache_path(yc.CACHE_DIR, "aapl", day)) == ".cache/yahoo/AAPL-2026-01-02.json"
    assert (str(yc.history_cache_path("c", "aapl", "2026-01-02"))
            == "c/AAPL-fullhist-splits-2026-01-02.json")


def test_pruning_matches_the_day_file_and_not_the_history_file(tmp_path):
    directory = tmp_path / "yahoo"
    directory.mkdir()
    old = date(2020, 1, 1)
    day = yc.day_cache_path(directory, "brk-b", old)
    history = yc.history_cache_path(directory, "brk-b", old)
    day.write_text("x")
    history.write_text("x")
    assert prune(tmp_path, date(2026, 1, 1)) == {"yahoo": Pruned(1, 1)}
    assert not day.exists() and history.exists()


def test_a_404_is_the_empty_envelope():
    assert yc.payload_or_empty(_resp(404)) == EMPTY
    assert yc.payload_or_empty(_resp(200, {"a": 1})) == {"a": 1}


@pytest.mark.parametrize("status", [429, 500])
def test_other_http_errors_raise(status):
    with pytest.raises(httpx.HTTPStatusError):
        yc.payload_or_empty(_resp(status))


def test_series_are_named():
    raw = {"chart": {"result": [{"timestamp": [TS], "indicators": {
        "adjclose": [{"adjclose": [1.0]}], "quote": [{"close": [2.0]}]}}]}}
    assert yc.timestamps_and_series(raw, "adjclose") == ([TS], [1.0])
    assert yc.timestamps_and_series(raw, "quote_close") == ([TS], [2.0])
    with pytest.raises(ValueError):
        yc.timestamps_and_series(raw, "close")


@pytest.mark.parametrize("raw", [
    None, {}, EMPTY, {"chart": {"result": []}},
    {"chart": {"result": [{"indicators": {"quote": [{"close": [1.0]}]}}]}},
    {"chart": {"result": [{"timestamp": [TS], "indicators": {}}]}},
])
def test_series_of_a_malformed_payload_raises(raw):
    with pytest.raises((KeyError, IndexError, TypeError)):
        yc.timestamps_and_series(raw, "quote_close")


def test_daily_closes_caches_a_404_once(tmp_path, monkeypatch):
    calls, writes = [], []
    write = em.write_json_cache
    monkeypatch.setattr("httpx.get", lambda url, **kw: calls.append(url) or _resp(404))
    monkeypatch.setattr(em, "write_json_cache",
                        lambda path, raw: writes.append(raw) or write(path, raw))
    assert em.daily_closes("DEAD", cache_dir=str(tmp_path)) == []
    assert em.daily_closes("DEAD", cache_dir=str(tmp_path)) == []
    assert len(calls) == 1
    assert writes == [EMPTY]


def test_daily_closes_does_not_cache_a_429(tmp_path, monkeypatch):
    monkeypatch.setattr("httpx.get", lambda url, **kw: _resp(429))
    with pytest.raises(httpx.HTTPStatusError):
        em.daily_closes("AAPL", cache_dir=str(tmp_path))
    assert list(tmp_path.iterdir()) == []


def test_forecast_fetch_raises_on_a_404():
    with pytest.raises(httpx.HTTPStatusError):
        forecast_prices.fetch("DEAD", date(2026, 1, 1), date(2026, 2, 1),
                              get=lambda url, **kw: _resp(404))


def test_the_four_callers_send_the_same_wire_request(tmp_path, monkeypatch):
    sent = []

    class Client:
        def __init__(self, timeout=None, headers=None):
            self.headers = headers or {}

        async def get(self, url, params=None, headers=None, timeout=None):
            sent.append((url, params, (headers or self.headers)["User-Agent"]))
            return _resp(404)

    def get(url, params=None, headers=None, timeout=None):
        sent.append((url, params, headers["User-Agent"]))
        return _resp(200, EMPTY)

    monkeypatch.setattr("httpx.AsyncClient", Client)
    monkeypatch.setattr("httpx.get", get)

    asyncio.run(YahooSource(cache_dir=str(tmp_path / "a"))._get_chart("aapl"))
    asyncio.run(fetch_history("aapl", Client(), cache_dir=str(tmp_path / "b"),
                              today=utc_today().isoformat()))
    em.daily_closes("aapl", cache_dir=str(tmp_path / "c"))
    forecast_prices.fetch("aapl", date(2026, 1, 1), date(2026, 1, 31), get=get)

    source, history, moves, forecast = sent
    assert source == (URL + "aapl", FIVE_YEARS, UA)
    assert moves == (URL + "AAPL", FIVE_YEARS, UA)
    now = history[1].pop("period2")
    assert isinstance(now, int) and now > TS
    assert history == (URL + "aapl", {"period1": 0, "interval": "1d", "events": "splits"}, UA)
    assert forecast == (URL + "aapl", {"period1": 1767225600, "period2": 1769904000,
                                       "interval": "1d", "events": "splits"}, UA)
