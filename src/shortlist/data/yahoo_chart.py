"""Wire facts of the Yahoo v8 chart endpoint: URL, headers, parameters, the 404 rule, cache
paths and the timestamp arrays. Parsing rules stay with each caller."""
from __future__ import annotations

from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Literal

from ..cache_paths import repo_cache

_URL = "https://query1.finance.yahoo.com/v8/finance/chart/{}"
USER_AGENT = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) shortlist/0.1"
HEADERS = {"User-Agent": USER_AGENT}
CACHE_DIR = repo_cache("yahoo")

# Never use range=max: it silently degrades to quarterly bars. Use period_params for full history.
FIVE_YEAR_PARAMS = {"range": "5y", "interval": "1d"}

# quote_close is adjusted for splits only. adjclose is also adjusted for dividends.
_SERIES = {"adjclose": ("adjclose", "adjclose"), "quote_close": ("quote", "close")}


def chart_url(symbol: str) -> str:
    return _URL.format(symbol)


def period_params(period1: int, period2: int) -> dict[str, Any]:
    """Daily bars and split events between two epoch times."""
    return {"period1": period1, "period2": period2, "interval": "1d", "events": "splits"}


def payload_or_empty(resp: Any) -> Any:
    """The response JSON, or the empty envelope for a 404. Other HTTP errors raise."""
    try:
        resp.raise_for_status()
    except Exception as exc:  # noqa: BLE001 — status is inspected, non-404 re-raised
        # Only a 404 is an answer about the symbol, so the caller can cache it. A 429 or 5xx
        # describes the connection, and a cached copy would fabricate a day of no data.
        # (docs/audits/2026-08-05-cohort-price-coverage.md)
        if getattr(getattr(exc, "response", None), "status_code", None) != 404:
            raise
        return {"chart": {"result": None, "error": {"code": "Not Found"}}}
    return resp.json()


def day_cache_path(cache_dir: str | Path, symbol: str, day: date | str) -> Path:
    """The FIVE_YEAR_PARAMS payload. `data/cache_prune.py` deletes old files with this name."""
    return Path(cache_dir) / f"{symbol.upper()}-{day}.json"


def history_cache_path(cache_dir: str | Path, symbol: str, day: date | str) -> Path:
    """The full-history payload with split events. Cache pruning must not match this name."""
    # A distinct name, because a cache written without events=splits looks split-free.
    return Path(cache_dir) / f"{symbol.upper()}-fullhist-splits-{day}.json"


def utc_day(ts: float) -> date:
    return datetime.fromtimestamp(ts, tz=timezone.utc).date()


def timestamps_and_series(raw: Any,
                          series: Literal["adjclose", "quote_close"]) -> tuple[Any, Any]:
    """The first result's timestamp array and the named close array, as stored. A malformed
    payload raises KeyError, IndexError or TypeError."""
    if series not in _SERIES:
        raise ValueError(f"unknown series: {series}")
    block, key = _SERIES[series]
    result = raw["chart"]["result"][0]
    return result["timestamp"], result["indicators"][block][0][key]
