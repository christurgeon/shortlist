from __future__ import annotations

import asyncio
from datetime import date
from pathlib import Path
from typing import Any, Optional

from ..._util import utc_today
from ...env import redact_secrets
from .. import yahoo_chart
from ..diskcache import read_json_cache, write_json_cache
from ..models import SourceResult, TickerSnapshot
from .base import Source
from .yahoo_prices import (
    _closes_from_chart,
    _dates_from_chart,
    _monthly_closes_from_chart,
    _normalize_yahoo,
)


class YahooSource(Source):
    """Keyless Yahoo chart OHLCV. Computes momentum/risk (rel strength vs SPY,
    realized vol, max drawdown, 200dma) ourselves so the signals are auditable
    and immune to FMP's per-symbol gating. Day-cached on disk; the SPY benchmark
    is fetched once per run and reused across tickers."""

    name = "yahoo"

    def __init__(self, timeout: float = 15.0, cache_dir: str = yahoo_chart.CACHE_DIR):
        import httpx  # lazy: only needed for live runs
        self._client = httpx.AsyncClient(timeout=timeout, headers=yahoo_chart.HEADERS)
        self._cache_dir = Path(cache_dir)
        self._spy_closes: Optional[list[float]] = None
        self._spy_dates: Optional[list[date]] = None
        # Stops concurrent cold-cache tickers from each fetching SPY.
        self._load_lock = asyncio.Lock()

    async def aclose(self) -> None:
        await self._client.aclose()

    def _cache_path(self, symbol: str) -> Path:
        return yahoo_chart.day_cache_path(self._cache_dir, symbol, utc_today())

    async def _get_chart(self, symbol: str) -> Any:
        """Raw chart payload, day-cached on disk. Override target in tests."""
        cp = self._cache_path(symbol)
        cached = read_json_cache(cp)
        if cached is not None:
            return cached
        r = await self._client.get(yahoo_chart.chart_url(symbol),
                                   params=yahoo_chart.FIVE_YEAR_PARAMS)
        raw = yahoo_chart.payload_or_empty(r)
        write_json_cache(cp, raw)
        return raw

    async def _closes(self, symbol: str) -> list[float]:
        return _closes_from_chart(await self._get_chart(symbol))

    async def _spy(self) -> list[float]:
        """SPY closes, fetched once per run. Also populates `_spy_dates` from the same
        payload so the residual-momentum leg can date-inner-join stock vs SPY."""
        if self._spy_closes is None:
            async with self._load_lock:
                if self._spy_closes is None:   # re-check: another task may have loaded
                    raw = await self._get_chart("SPY")
                    self._spy_dates = _dates_from_chart(raw)
                    self._spy_closes = _closes_from_chart(raw)
        return self._spy_closes

    async def fetch(self, ticker: str) -> SourceResult:
        res = SourceResult(source=self.name)
        try:
            raw = await self._get_chart(ticker)
            closes = _closes_from_chart(raw)
            try:
                spy = await self._spy()
            except Exception as e:
                # The benchmark only feeds the relative legs; the ticker's own series stands.
                res.errors.append(f"yahoo.spy: {redact_secrets(e)}")
                spy = []
            # _dates_from_chart returns [] for a date-less or misaligned payload; the
            # leg then abstains (residual_momentum None).
            dates = _dates_from_chart(raw)
            spy_dates = self._spy_dates
            if not dates or not spy_dates:
                dates = spy_dates = None
            res.partial = _normalize_yahoo(ticker, closes, spy, dates, spy_dates)
            if res.partial.price is not None:
                res.partial.price.monthly_closes = _monthly_closes_from_chart(raw)
            res.raw = {"close_count": len(closes)}
        except Exception as e:
            res.errors.append(f"yahoo: {redact_secrets(e)}")
            res.partial = TickerSnapshot(ticker=ticker)
        return res
