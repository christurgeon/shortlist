"""Daily closes and split dates from the Yahoo chart, for P, the redaction band and the split
check. Every close is `quote.close`: adjusted for splits, not for dividends. The model never
sees a value from this module."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable, Optional

from .._util import finite_number
from ..backtest.prices import _BASE, _UA
from . import rules


@dataclass
class Quotes:
    closes: list[tuple[date, float]] = field(default_factory=list)
    splits: list[date] = field(default_factory=list)


def _day(ts: Any) -> date:
    return datetime.fromtimestamp(int(ts), tz=timezone.utc).date()


def parse(raw: Any) -> Quotes:
    try:
        result = raw["chart"]["result"][0]
        stamps = result.get("timestamp") or []
        closes = result["indicators"]["quote"][0].get("close") or []
    except (KeyError, IndexError, TypeError):
        return Quotes()
    rows = [(_day(t), c) for t, v in zip(stamps, closes, strict=False) if (c := finite_number(v))]
    splits = sorted(_day(t) for t in ((result.get("events") or {}).get("splits") or {}))
    return Quotes(sorted(rows), splits)


def fetch(symbol: str, start: date, end: date, *, get: Optional[Callable] = None) -> Quotes:
    """Raises on a transport or HTTP failure; the caller turns it into a skip reason."""
    import httpx

    def period(d: date) -> int:
        return int(datetime(d.year, d.month, d.day, tzinfo=timezone.utc).timestamp())

    params = {"period1": period(start), "period2": period(end + timedelta(days=1)),
              "interval": "1d", "events": "splits"}
    get = get or httpx.get
    resp = get(_BASE.format(sym=symbol), params=params, headers={"User-Agent": _UA},
               timeout=30.0)
    resp.raise_for_status()
    return parse(resp.json())


def last_close_before(q: Quotes, day: date) -> Optional[tuple[date, float]]:
    before = [r for r in q.closes if r[0] < day]
    return before[-1] if before else None


def close_on(q: Quotes, day: date) -> Optional[float]:
    return next((c for d, c in q.closes if d == day), None)


def band_for(q: Quotes, day: date) -> tuple[Optional[tuple[float, float]], str]:
    """(low, high) of dollar figures that may be a price, or (None, reason)."""
    start = day - timedelta(days=rules.SPLIT_LOOKBACK_DAYS)
    if any(start <= s <= day for s in q.splits):
        return None, "recent split"
    year = [c for d, c in q.closes if start <= d < day]
    if len(year) < rules.MIN_PRICE_DAYS:
        return None, "no price"
    return (rules.PRICE_BAND[0] * min(year), rules.PRICE_BAND[1] * max(year)), ""
