"""One small daily test for each source that the nightly capture does not read.

Each test asks for something that must exist, through the reader that the real command uses.
It returns when the source is healthy and raises when it is not. `Changed` means a new format.
"""
from __future__ import annotations

import os
import re
import tempfile
import threading
from collections.abc import Callable
from datetime import timedelta
from typing import NamedTuple

import httpx

from .. import source_health
from .._util import utc_today

_STOCK, _NAME = "AAPL", "Apple Inc."
_RESULTS_DAYS = 21          # Finnhub can have no published results from before Christmas until after New Year
_MIN_SECTION = 2_000        # characters; a real 10-K section is much longer
_FMP_PARTS = ("profile", "fundamentals", "statements", "analyst", "price")


class Changed(RuntimeError):
    """The source answered, but not with the data that it always has."""


class SelfRecorded(RuntimeError):
    """The client of this source writes its own source_health record."""


def _need(ok: object, what: str) -> None:
    if not ok:
        raise Changed(what)


def _env(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        raise RuntimeError(f"{name} is not set")
    return value


def _finnhub_key() -> str:
    return _env("FINNHUB_API_KEY")


def _news(config: dict) -> None:
    from ..research import news
    today = utc_today()
    rows = news._get(_finnhub_key(), {"symbol": _STOCK, "from": (today - timedelta(days=7)).isoformat(),
                                      "to": today.isoformat()}, 20.0, None)
    _need(isinstance(rows, list) and any(
        isinstance(r, dict) and isinstance(r.get("datetime"), (int, float)) and r.get("headline")
        for r in rows), f"no news with a date and a headline for {_STOCK}")


def _peers(config: dict) -> None:
    from ..research import peers
    with httpx.Client(timeout=20, headers={"X-Finnhub-Token": _finnhub_key()}) as client:
        vendor = peers._Vendor(client, peers.config_block(config), threading.Event())
        try:
            found = peers.peer_list(vendor.get("/stock/peers", {"symbol": _STOCK}), _STOCK)
        except ValueError as e:
            raise Changed(str(e)) from None
        _need(found, f"no peers for {_STOCK}")
        _need(vendor.metrics(_STOCK), f"no metrics for {_STOCK}")


def _results(config: dict) -> None:
    from ..ideas import leads
    # A limit below -1 keeps each company that has the forecast and the result of both numbers.
    _need(leads.results(utc_today(), {"results_days": _RESULTS_DAYS, "min_eps_beat": -1e9, "min_sales_beat": -1e9}),
          "no results with a forecast")


def _tenk(config: dict) -> None:
    from ..research.filings import fetch_10k
    filing = fetch_10k(_STOCK)
    short = [n for n in ("business", "risk_factors", "mda") if len(getattr(filing, n, "")) < _MIN_SECTION]
    _need(not short, f"10-K of {_STOCK} without: {', '.join(short)}")


def _fred(config: dict) -> None:
    from .macro import _fetch_series
    key = _env("FRED_API_KEY")
    series = (config.get("macro") or {}).get("series") or {}
    empty = [sid for sid in series.values() if _fetch_series(sid, key)[1] is None]
    _need(series and not empty, f"no values for {', '.join(empty) or 'any series'}")


def _wikipedia(config: dict) -> None:
    from ..ideas import leads
    with tempfile.TemporaryDirectory() as cache:        # the real cache would hide a fault
        views = leads.page_views([_NAME], utc_today(), cache=cache)
    _need(len(views[_NAME]) >= 5 * 7, f"no page views for {_NAME}")


def _wikidata(config: dict) -> None:
    from ..ideas import leads
    with tempfile.TemporaryDirectory() as cache:
        found = leads.article_map({_STOCK: _NAME}, utc_today(), cache=cache)
    _need(found, f"no article for {_STOCK}")


def _alpaca(config: dict) -> None:
    from ..ideas import leads
    got = leads.quotes(["SPY"], utc_today()).get("SPY")
    _need(got and got.closes, "no prices for SPY")


def _fmp(config: dict) -> None:
    import asyncio

    from ..cache import NoOpCache
    from .collector import collect_async
    from .sources.fmp import FMPSource
    (snap,) = asyncio.run(collect_async([_STOCK], [FMPSource(cache=NoOpCache(), config=config)]))
    empty = [part for part in _FMP_PARTS if getattr(snap, part) is None]
    if empty and snap.errors:
        raise RuntimeError("; ".join(snap.errors))
    _need(not empty, f"nothing for {', '.join(empty)}")


def _alphavantage(config: dict) -> None:
    from .. import alphavantage
    from ..cache import NoOpCache
    cfg = alphavantage.config_block(config)
    if cfg["enabled"]:
        alphavantage.Client(cfg, cache=NoOpCache(),
                            reserve=alphavantage.background_reserve(cfg)).earnings_estimates(_STOCK)
    raise SelfRecorded


class Probe(NamedTuple):
    key: str                # in the `source_tests` block of config.yaml
    label: str              # in the alert
    check: Callable[[dict], None]
    default: bool = True


# The comments in the `source_tests` block of config.yaml give the requests of each test.
PROBES = (
    Probe("finnhub_news", "Finnhub news", _news),
    Probe("finnhub_peers", "Finnhub peers", _peers),
    Probe("finnhub_results", "Finnhub results calendar", _results),
    Probe("sec_10k", "SEC 10-K text", _tenk),
    Probe("fred", "FRED", _fred),
    Probe("wikipedia", "Wikipedia", _wikipedia),
    Probe("wikidata", "Wikidata", _wikidata),
    Probe("alpaca", "Alpaca prices", _alpaca),
    Probe("fmp", "FMP", _fmp, False),
    Probe("alphavantage", "Alpha Vantage", _alphavantage, False),
)


def status_of(e: Exception) -> str:
    """The source_health status for a failed test. A refusal and a page that moved do not go away by themselves."""
    from ..ideas.leads import FormatChanged
    if isinstance(e, (Changed, FormatChanged)):
        return source_health.SCHEMA
    code = re.search(r"\bHTTP (\d{3})\b", str(e))
    number = e.response.status_code if isinstance(e, httpx.HTTPStatusError) else int(code[1]) if code else 0
    return {401: source_health.DENIED, 402: source_health.DENIED, 403: source_health.DENIED,
            404: source_health.SCHEMA, 410: source_health.SCHEMA}.get(number, source_health.ERROR)


def enabled(config: dict, key: str, default: bool = True) -> bool:
    block = config.get("source_tests")
    return bool(block.get(key, default)) if isinstance(block, dict) else default
