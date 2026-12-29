"""Alpha Vantage quarterly earnings history for the SUE backtest axis (`--source sue`).

One JSON file per ticker under `cache_dir`. The free key allows 25 requests a day for the
whole account, shared with `/deep`, so each run fetches at most `max_calls` missing tickers
through the shared budget (`shortlist/alphavantage.py`); a universe fills over several days.

`earnings_asof` rebuilds, at a past date, the same `Earnings` section the live Finnhub
source produces, so the axis runs through the real bridge and scorer. Pre-registration:
docs/audits/2026-12-14-sue-alphavantage-prereg.md.
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any, Optional

from .. import alphavantage as av
from .._util import atomic_write_text
from ..cache_paths import home_cache
from ..data.models import Earnings

# Outside any checkout, like the request budget: the timer runs in /opt/shortlist and a
# backtest may run from a dev checkout, and both must read one cache.
DEFAULT_CACHE_DIR = home_cache("av_earnings")
# A cached file older than this is fetched again when the budget allows; a new print adds
# one row a quarter, so a month-old file misses at most one recent report.
REFRESH_DAYS = 30
# The live Finnhub feed returns this many recent quarters; the axis must match it.
LIVE_QUARTERS = 4


def _path(ticker: str, cache_dir: str) -> Path:
    return Path(cache_dir).expanduser() / f"{ticker.upper()}.json"


def _read(ticker: str, cache_dir: str) -> Optional[dict]:
    try:
        body = json.loads(_path(ticker, cache_dir).read_text())
    except (OSError, json.JSONDecodeError):
        return None
    return body if isinstance(body, dict) else None


def cached_rows(ticker: str, cache_dir: str) -> Optional[list]:
    """The cached `quarterlyEarnings` rows, or None for no file or a failure marker."""
    rows = (_read(ticker, cache_dir) or {}).get("quarterlyEarnings")
    return rows if isinstance(rows, list) else None


def vendor_empty(ticker: str, cache_dir: str) -> bool:
    """True when the vendor answered with no history (a marker file)."""
    return (_read(ticker, cache_dir) or {}).get("failed") == "empty"


def _write(ticker: str, cache_dir: str, body: dict) -> None:
    atomic_write_text(_path(ticker, cache_dir), json.dumps(body))


def age_days(ticker: str, cache_dir: str) -> Optional[float]:
    try:
        return (time.time() - _path(ticker, cache_dir).stat().st_mtime) / 86400
    except OSError:
        return None


@dataclass
class FetchReport:
    fetched: list[str] = field(default_factory=list)
    cached: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)      # not fetched: budget or a failure
    empty: list[str] = field(default_factory=list)        # the vendor has no history
    stop_reason: str = ""

    def summary(self, total: int) -> str:
        have = len(self.fetched) + len(self.cached)
        text = (f"earnings history: {have}/{total} tickers ({len(self.fetched)} fetched now, "
                f"{len(self.cached)} cached, {len(self.empty)} with no vendor history, "
                f"{len(self.missing)} still missing)")
        return text + (f"; stopped: {self.stop_reason}" if self.stop_reason else "")


def _priority(tk: str, cache_dir: str) -> tuple:
    """Never-tried tickers first, then failures and stale files, oldest first, so a ticker
    the vendor cannot serve never takes the day's requests ahead of untried ones."""
    body = _read(tk, cache_dir)
    tried = body is not None
    return (tried, -(age_days(tk, cache_dir) or 0))


STOP_STATUSES = (av.QUOTA, av.NO_KEY, av.DENIED)


def refresh(ticker: str, cache_dir: str, client: Any) -> Any:
    """One EARNINGS request for `ticker`; returns the client's Result. A good answer replaces
    the file. A failure writes a marker only when the file holds no rows, so it never hides
    rows already cached; a quota, key or denial answer writes nothing."""
    res = client.earnings(ticker)
    if res.status == av.OK:
        _write(ticker, cache_dir, {"symbol": ticker.upper(), "quarterlyEarnings": res.rows})
    elif res.status not in STOP_STATUSES and cached_rows(ticker, cache_dir) is None:
        _write(ticker, cache_dir, {"symbol": ticker.upper(),
                                   "failed": "empty" if res.status == av.EMPTY else res.status})
    return res


def fetch_missing(tickers: list[str], cache_dir: str, client: Any, max_calls: int) -> FetchReport:
    """Fetch up to `max_calls` tickers with no file, then failures and stale files older than
    REFRESH_DAYS. A failure leaves a marker file, so it is retried only after REFRESH_DAYS.
    Stops at the first quota answer. Never raises on a vendor failure."""
    rep = FetchReport()
    Path(cache_dir).expanduser().mkdir(parents=True, exist_ok=True)
    calls = 0
    for tk in sorted(tickers, key=lambda t: _priority(t, cache_dir)):
        body = _read(tk, cache_dir)
        rows = cached_rows(tk, cache_dir)
        due = body is None or (age_days(tk, cache_dir) or 0) > REFRESH_DAYS
        if not due or calls >= max_calls or rep.stop_reason:
            if rows is not None:
                rep.cached.append(tk)
            elif vendor_empty(tk, cache_dir):
                rep.empty.append(tk)
            else:
                rep.missing.append(tk)
            continue
        calls += 1
        res = refresh(tk, cache_dir, client)
        if res.status == av.OK:
            rep.fetched.append(tk)
            continue
        if res.status in STOP_STATUSES:
            rep.stop_reason = f"{res.status}: {res.detail}"[:200]
        if res.status == av.EMPTY and rows is None:
            rep.empty.append(tk)
        else:
            (rep.cached if rows is not None else rep.missing).append(tk)
    return rep


def _num(v: Any) -> Optional[float]:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if f == f else None


def _day(v: Any) -> Optional[date]:
    try:
        return date.fromisoformat(str(v)[:10])
    except ValueError:
        return None


def _known(d: date, r: dict, close: date) -> bool:
    """Was this report public at the close of trading day `close`? A report on that day
    counts only before the open."""
    return d < close or (d == close and r.get("reportTime") == "pre-market")


def surprise_pct(r: dict) -> Optional[float]:
    """The surprise in percent of |estimate|, so a beat is positive for a loss-making name
    too; the vendor's own percentage when either EPS is missing."""
    rep, est = _num(r.get("reportedEPS")), _num(r.get("estimatedEPS"))
    if rep is not None and est is not None and est != 0:
        return (rep - est) / abs(est) * 100
    return _num(r.get("surprisePercentage"))


def earnings_asof(rows: list, close: date) -> Optional[Earnings]:
    """The `Earnings` section as it was knowable at the close of trading day `close`: the
    newest LIVE_QUARTERS reports public by then, surprises newest first with unusable ones
    skipped. `close` must be a trading day (the forward return starts at its close). None
    when no report is public yet."""
    parsed = ((_day(r.get("reportedDate")), r) for r in rows if isinstance(r, dict))
    dated = sorted(((d, r) for d, r in parsed if d is not None and _known(d, r, close)
                    and _num(r.get("reportedEPS")) is not None),
                   key=lambda x: x[0], reverse=True)[:LIVE_QUARTERS]
    if not dated:
        return None
    surprises = [s for _, r in dated if (s := surprise_pct(r)) is not None]
    return Earnings(
        as_of=close.isoformat(), recent_surprise_pcts=surprises,
        quarters=len(surprises) or None,
        beats=sum(1 for s in surprises if s > 0) if surprises else None,
        last_surprise_pct=surprises[0] if surprises else None,
        last_report_date=dated[0][0].isoformat(), last_report_date_estimated=False)
