"""Daily closes and split dates from the Yahoo chart, for P, the redaction band and the split
check. Every close is `quote.close`: adjusted for splits, not for dividends. The model never
sees a value from this module."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable, Optional

from .._util import finite_number
from ..data import yahoo_chart
from . import rules


@dataclass
class Quotes:
    closes: list[tuple[date, float]] = field(default_factory=list)
    splits: list[date] = field(default_factory=list)


def parse(raw: Any) -> Quotes:
    try:
        result = raw["chart"]["result"][0]
        stamps = result.get("timestamp") or []
        closes = result["indicators"]["quote"][0].get("close") or []
    except (KeyError, IndexError, TypeError):
        return Quotes()
    rows = [(yahoo_chart.utc_day(int(t)), c)
            for t, v in zip(stamps, closes, strict=False) if (c := finite_number(v))]
    events = (result.get("events") or {}).get("splits") or {}
    splits = sorted(yahoo_chart.utc_day(int(t)) for t in events)
    return Quotes(sorted(rows), splits)


def fetch(symbol: str, start: date, end: date, *, get: Optional[Callable] = None) -> Quotes:
    """Raises on a transport or HTTP failure; the caller turns it into a skip reason."""
    import httpx

    def period(d: date) -> int:
        return int(datetime(d.year, d.month, d.day, tzinfo=timezone.utc).timestamp())

    params = {"period1": period(start), "period2": period(end + timedelta(days=1)),
              "interval": "1d", "events": "splits"}
    get = get or httpx.get
    resp = get(yahoo_chart.chart_url(symbol), params=params, headers=yahoo_chart.HEADERS,
               timeout=30.0)
    # Not payload_or_empty: a 404 must raise here, so that the run records a skip reason.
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
