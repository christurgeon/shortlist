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
from ..data.models import Earnings

DEFAULT_CACHE_DIR = ".cache/av_earnings"
# A cached file older than this is fetched again when the budget allows; a new print adds
# one row a quarter, so a month-old file misses at most one recent report.
REFRESH_DAYS = 30
# The live Finnhub feed returns this many recent quarters; the axis must match it.
LIVE_QUARTERS = 4


def _path(ticker: str, cache_dir: str) -> Path:
    return Path(cache_dir) / f"{ticker.upper()}.json"


def cached_rows(ticker: str, cache_dir: str) -> Optional[list]:
    """The cached `quarterlyEarnings` rows, or None when there is no readable file."""
    try:
        body = json.loads(_path(ticker, cache_dir).read_text())
    except (OSError, json.JSONDecodeError):
        return None
    rows = body.get("quarterlyEarnings") if isinstance(body, dict) else None
    return rows if isinstance(rows, list) else None


def _age_days(ticker: str, cache_dir: str) -> Optional[float]:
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


def fetch_missing(tickers: list[str], cache_dir: str, client: Any, max_calls: int) -> FetchReport:
    """Fetch up to `max_calls` tickers whose file is missing, then refresh stale ones. Stops
    at the first quota answer. Never raises on a vendor failure."""
    rep = FetchReport()
    Path(cache_dir).mkdir(parents=True, exist_ok=True)
    order = sorted(tickers, key=lambda t: (cached_rows(t, cache_dir) is not None,
                                           -(_age_days(t, cache_dir) or 0)))
    calls = 0
    for tk in order:
        rows = cached_rows(tk, cache_dir)
        stale = rows is not None and (_age_days(tk, cache_dir) or 0) > REFRESH_DAYS
        if rows is not None and not stale:
            rep.cached.append(tk)
            continue
        if calls >= max_calls or rep.stop_reason:
            (rep.cached if rows is not None else rep.missing).append(tk)
            continue
        calls += 1
        res = client.earnings(tk)
        if res.status == av.OK:
            _path(tk, cache_dir).write_text(json.dumps({"symbol": tk.upper(),
                                                        "quarterlyEarnings": res.rows}))
            rep.fetched.append(tk)
            continue
        if res.status == av.EMPTY:
            rep.empty.append(tk)
            continue
        (rep.cached if rows is not None else rep.missing).append(tk)
        if res.status in (av.QUOTA, av.NO_KEY, av.DENIED):
            rep.stop_reason = f"{res.status}: {res.detail}"[:200]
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


def earnings_asof(rows: list, as_of: date) -> Optional[Earnings]:
    """The `Earnings` section as it was knowable at the close of `as_of`: only reports dated
    strictly before `as_of` (a print on `as_of` itself may come after the close), the newest
    LIVE_QUARTERS of them, surprises newest first with unusable ones skipped. None when no
    report is old enough."""
    dated = sorted(((d, r) for r in rows if isinstance(r, dict)
                    and (d := _day(r.get("reportedDate"))) is not None and d < as_of
                    and _num(r.get("reportedEPS")) is not None),
                   key=lambda x: x[0], reverse=True)[:LIVE_QUARTERS]
    if not dated:
        return None
    surprises = [s for _, r in dated if (s := _num(r.get("surprisePercentage"))) is not None]
    return Earnings(
        as_of=as_of.isoformat(), recent_surprise_pcts=surprises,
        quarters=len(surprises) or None,
        beats=sum(1 for s in surprises if s > 0) if surprises else None,
        last_surprise_pct=surprises[0] if surprises else None,
        last_report_date=dated[0][0].isoformat(), last_report_date_estimated=False)
