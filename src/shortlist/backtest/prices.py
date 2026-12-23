"""Dated daily price history from Yahoo (keyless) and forward-return math.

Uses period1=0 epoch params for full daily history. NEVER range=max (it silently
degrades to quarterly bars). Parses timestamp PAIRED with adjclose so a null close
never desynchronizes dates from closes. Returns and momentum use the adjusted `closes`.

Yahoo's quote[0].close is NOT the traded price: it is split-adjusted (only dividends are
left in). `nominal_closes` multiplies it back by every split after each date, from the
chart's `events=splits`, so point-in-time market_cap/PE use the price a live observer saw.
"""
from __future__ import annotations

import calendar
import json
import sys
from bisect import bisect_right
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Optional

from .._util import atomic_write_text, finite_number, is_finite_number

_BASE = "https://query1.finance.yahoo.com/v8/finance/chart/{sym}"
# A one-day adjusted-close gain this large is a broken series, not a trade: a bankruptcy
# relisting joined to the old equity, or a bad print. Upward only, so real crashes stay in.
_MAX_DAILY_GAIN = 5.0
_UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) shortlist/0.1"


def _utc_day(ts: float) -> date:
    return datetime.fromtimestamp(ts, tz=timezone.utc).date()


def parse_splits(raw: Any) -> list[tuple[date, float]]:
    """[(ex_date, new shares per old share)] ascending; a malformed event is skipped. The
    event timestamp is the first bar that trades on the post-split basis."""
    try:
        events = raw["chart"]["result"][0].get("events") or {}
        items = (events.get("splits") or {}).values()
    except (KeyError, IndexError, TypeError, AttributeError):
        return []
    out = []
    for ev in items:
        if not isinstance(ev, dict):
            continue
        ts, num, den = ev.get("date"), ev.get("numerator"), ev.get("denominator")
        if not (is_finite_number(ts) and is_finite_number(num) and is_finite_number(den)):
            continue
        if not (num > 0 and den > 0):
            continue
        try:
            day = _utc_day(ts)
        except (OverflowError, OSError, ValueError):
            continue
        out.append((day, float(num) / float(den)))
    return sorted(out)


def parse_chart(raw: Any) -> tuple[list[date], list[float], list[Optional[float]]]:
    """Return (dates, closes, nominal_closes) PAIRED — drop a row only when its ADJUSTED
    close is non-numeric. `closes` are split/dividend-ADJUSTED (for returns/momentum).
    `nominal_closes` are the traded prices: `quote[0].close` times every later split
    ratio, aligned 1:1 to `dates`, None where `quote[0].close` is absent/non-numeric."""
    try:
        result = raw["chart"]["result"][0]
        ts = result["timestamp"]
        adj = result["indicators"]["adjclose"][0]["adjclose"]
    except (KeyError, IndexError, TypeError):
        return [], [], []
    try:
        quote = result["indicators"]["quote"][0]["close"]
    except (KeyError, IndexError, TypeError):
        quote = []
    splits = parse_splits(raw)
    dates: list[date] = []
    closes: list[float] = []
    nominal: list[Optional[float]] = []
    for i, (t, c) in enumerate(zip(ts, adj, strict=False)):
        if is_finite_number(c) and is_finite_number(t):
            d = _utc_day(t)
            dates.append(d)
            closes.append(float(c))
            q = finite_number(quote[i] if i < len(quote) else None)
            if q is not None:
                for ex, k in splits:
                    if ex > d:
                        q *= k
            nominal.append(q)
    return dates, closes, nominal


def _add_months(d: date, months: int) -> date:
    m = d.month - 1 + months
    y = d.year + m // 12
    m = m % 12 + 1
    day = min(d.day, calendar.monthrange(y, m)[1])
    return date(y, m, day)


@dataclass
class PriceHistory:
    ticker: str
    dates: list[date]          # ascending, aligned with closes
    closes: list[float]
    nominal_closes: list[Optional[float]] = field(default_factory=list)
    splits: list[tuple[date, float]] = field(default_factory=list)  # (ex_date, ratio)
    _jumps: Optional[list[int]] = field(default=None, init=False, repr=False, compare=False)

    def _idx_asof(self, d: date) -> Optional[int]:
        """Index of the latest trading day with dates[i] <= d, else None."""
        i = bisect_right(self.dates, d) - 1
        return i if i >= 0 else None

    def close_asof(self, d: date) -> Optional[float]:
        i = self._idx_asof(d)
        return self.closes[i] if i is not None else None

    def split_ratio(self, a: date, b: date) -> float:
        """Shares on `b`'s basis per share on `a`'s basis: the product of split ratios with
        ex-date in (a, b], or its reciprocal when b < a. A price on day d restated to the
        share basis of day x is nominal(d) * split_ratio(x, d)."""
        if b < a:
            return 1.0 / self.split_ratio(b, a)
        out = 1.0
        for ex, k in self.splits:
            if a < ex <= b:
                out *= k
        return out

    def nominal_close_asof(self, d: date) -> Optional[float]:
        """Latest traded close with dates[i] <= d, for point-in-time market_cap/PE. None if
        absent."""
        i = self._idx_asof(d)
        if i is None or i >= len(self.nominal_closes):
            return None
        return self.nominal_closes[i]

    def closes_through(self, d: date) -> list[float]:
        i = self._idx_asof(d)
        return self.closes[: i + 1] if i is not None else []

    def through(self, d: date) -> tuple[list[date], list[float]]:
        """(dates, closes) PAIRED and truncated to dates <= d — the dated counterpart
        of closes_through, for the date-aligned residual-momentum regression."""
        i = self._idx_asof(d)
        if i is None:
            return [], []
        return self.dates[: i + 1], self.closes[: i + 1]

    def _nearest_trading_idx(self, target: date, tol_days: int) -> Optional[int]:
        """Index into `self.dates` of the trading day nearest `target`, within
        +/- tol_days, else None. Shared search behind price_on/nominal_price_on
        (identical scan over self.dates; only the series indexed differs)."""
        if not self.dates:
            return None
        anchor = bisect_right(self.dates, target)
        lo = max(0, anchor - tol_days - 2)
        hi = min(len(self.dates), anchor + tol_days + 2)
        best_i, best_gap = None, None
        for i in range(lo, hi):
            gap = abs((self.dates[i] - target).days)
            if gap <= tol_days and (best_gap is None or gap < best_gap):
                best_i, best_gap = i, gap
        return best_i

    def price_on(self, target: date, tol_days: int = 5) -> Optional[float]:
        """Close on the nearest trading day to target, within +/- tol_days."""
        i = self._nearest_trading_idx(target, tol_days)
        return self.closes[i] if i is not None else None

    def nominal_price_on(self, target: date, tol_days: int = 5) -> Optional[float]:
        """Traded close on the nearest trading day within +/- tol_days, on `target`'s
        share basis (a split between the two days is undone). For the per-year
        pe_median_5y join."""
        if not self.nominal_closes:
            return None
        i = self._nearest_trading_idx(target, tol_days)
        if i is None or i >= len(self.nominal_closes):
            return None
        px = self.nominal_closes[i]
        return None if px is None else px * self.split_ratio(target, self.dates[i])

    def forward_return(self, t: date, horizon_months: int,
                       tol_days: int = 5) -> Optional[float]:
        """Total return from close_asof(t) to the nearest trading day at
        t + horizon_months calendar months. None if either leg is unavailable
        (e.g. past series end) or the window holds a broken-series day — never imputed."""
        i0 = self._idx_asof(t)
        if i0 is None or self.closes[i0] <= 0:
            return None
        i1 = self._nearest_trading_idx(_add_months(t, horizon_months), tol_days)
        if i1 is None:
            return None
        if any(i0 < k <= i1 for k in self._jump_indices()):
            return None
        return self.closes[i1] / self.closes[i0] - 1.0

    def _jump_indices(self) -> list[int]:
        if self._jumps is None:
            c = self.closes
            self._jumps = [k for k in range(1, len(c))
                           if c[k - 1] > 0 and c[k] / c[k - 1] >= _MAX_DAILY_GAIN]
        return self._jumps


def _cache_path(cache_dir: str, symbol: str, today: str) -> Path:
    # A distinct name, because a cache written without events=splits looks split-free.
    return Path(cache_dir) / f"{symbol.upper()}-fullhist-splits-{today}.json"


async def fetch_history(symbol: str, client, *, cache_dir: str, today: str,
                        period1: int = 0) -> PriceHistory:
    """Fetch full daily history (period1=0) with day-caching under a DISTINCT
    filename so it never collides with the 2y harness cache. `client` is an
    httpx.AsyncClient. `today` pins the fetch as-of for reproducibility."""
    path = _cache_path(cache_dir, symbol, today)
    raw: Any = None
    if path.exists():
        try:
            raw = json.loads(path.read_text())
        except (ValueError, OSError):
            raw = None
    fetched = False
    if raw is None:
        now = int(datetime.now(tz=timezone.utc).timestamp())
        resp = await client.get(
            _BASE.format(sym=symbol),
            params={"period1": period1, "period2": now, "interval": "1d",
                    "events": "splits"},
            headers={"User-Agent": _UA},
            timeout=30.0,
        )
        try:
            resp.raise_for_status()
        except Exception as exc:  # noqa: BLE001 — status is inspected, non-404 re-raised
            # Only 404 is a definitive answer about the symbol (delisted/unknown). Treat
            # it as an empty envelope so it is day-cached; otherwise dead tickers are
            # re-fetched every run and bait the WAF
            # (docs/audits/2026-08-05-cohort-price-coverage.md §5).
            # Anything else (429, 5xx, timeout) describes the connection and MUST
            # propagate uncached, or a block would cache a day of fake no-data.
            if getattr(getattr(exc, "response", None), "status_code", None) != 404:
                raise
            raw = {"chart": {"result": None, "error": {"code": "Not Found"}}}
        else:
            raw = resp.json()
        fetched = True
    dates, closes, nominal = parse_chart(raw)
    if fetched:
        # Parse before caching: never cache a malformed payload. A well-formed envelope
        # with no rows is definitive (delisted/unknown), so cache it.
        definitive = bool(dates) or isinstance(
            (raw or {}).get("chart") if isinstance(raw, dict) else None, dict)
        if definitive:
            atomic_write_text(path, json.dumps(raw))
        if not dates:
            print(f"backtest: empty{'' if definitive else '/unparseable'} Yahoo "
                  f"history for {symbol} — "
                  f"{'cached for today' if definitive else 'not cached'}, ticker "
                  "will have no price history this run", file=sys.stderr)
    return PriceHistory(symbol.upper(), dates, closes, nominal_closes=nominal,
                        splits=parse_splits(raw))
