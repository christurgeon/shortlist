"""Realized post-announcement price moves, from 8-K Item 2.02 (research-only).

The anchor that makes an implied earnings move interpretable: "+/-8%" means little
alone, but a lot against a company that has moved 0.8% on its last six prints.

Prompt-only, never scored, never in the grounding haystack. Feeds
`research/options.py:context_line`. Design: docs/audits/2026-08-24-options-surface-design.md.

WHY 8-K ITEM 2.02 AND NOT THE VENDOR CALENDAR
----------------------------------------------
Finnhub's `stock/earnings` rows carry only the fiscal `period`, never the print date,
and the free-tier calendar holds no past entries (`data/sources/finnhub.py:_earnings`).
8-K Item 2.02 (Results of Operations and Financial Condition) is the announcement, and
it is free and authoritative.

KNOWN IMPRECISION — THE SESSION AMBIGUITY
------------------------------------------
An 8-K 2.02 filed after the close reacts on the NEXT session; one filed pre-open reacts
the same day. This module spans the last close on or before the filing date to the first
close after it. That is correct for after-close filers and shifts by one session for
pre-open filers. The filing's ACCEPTANCE TIMESTAMP would disambiguate and is not used.
Treat single readings as approximate and the median of six as sound.
"""
from __future__ import annotations

import datetime
import re
import threading
from pathlib import Path
from typing import Any, Optional

from .._util import run_with_deadline, utc_today
from ..data.diskcache import read_json_cache, write_json_cache
from .abstain import log_abstain
from .options import MAX_DEADLINE_S

# Item codes as filed, e.g. "2.02,9.01". Anchored so it does not match 12.02 or 2.021.
_ITEM_202 = re.compile(r"(?<![\d.])2\.02(?![\d])")
_DEFAULT_QUARTERS = 6
# 8-K filings scanned back from newest. Large filers post many non-2.02 8-Ks between prints.
_INDEX_SCAN = 40
# Shared with data/sources/yahoo.py: same directory, key format and params, so both hit
# the same day-cache entry.
_YAHOO_CACHE_DIR = ".cache/yahoo"
_YAHOO_CHART = "https://query1.finance.yahoo.com/v8/finance/chart"
_YAHOO_PARAMS = {"range": "5y", "interval": "1d"}


def is_results_8k(items: Optional[str]) -> bool:
    """True when an 8-K's item list includes Item 2.02 (Results of Operations)."""
    return bool(_ITEM_202.search(str(items or "")))


def realized_moves(closes: list, announcements: list,
                   quarters: int = _DEFAULT_QUARTERS) -> list:
    """Close-to-close moves spanning each announcement, newest first.

    `closes` is [(date, close)] ascending; `announcements` is a list of dates. Returns
    [(iso_date, pct)] and silently drops any announcement without a session on both
    sides — the newest print routinely post-dates the last available close. Pure."""
    if not closes or not announcements:
        return []
    dates = [d for d, _ in closes]
    px = dict(closes)
    out: list[tuple[str, float]] = []
    for announced in sorted(set(announcements), reverse=True):
        if len(out) >= quarters:
            break
        before = [d for d in dates if d <= announced]
        after = [d for d in dates if d > announced]
        if not before or not after:
            continue
        prior = px[before[-1]]
        if not prior:
            continue
        out.append((announced.isoformat(), round((px[after[0]] / prior - 1) * 100, 1)))
    return out


def _as_date(value: Any) -> Optional[datetime.date]:
    if isinstance(value, datetime.date):
        return value
    try:
        return datetime.date.fromisoformat(str(value)[:10])
    except (TypeError, ValueError):
        return None


def announcement_dates(ticker: str, quarters: int = _DEFAULT_QUARTERS,
                       identity: Optional[str] = None) -> list:
    """8-K Item 2.02 filing dates for `ticker`, newest first. Raises only if
    SEC_IDENTITY is unset (like its filings.py siblings); the caller guards that."""
    from ..edgar.registrant import registrants
    from .filings import require_identity

    require_identity(identity)
    found: set[datetime.date] = set()
    for filing in (f for company in registrants(ticker)
                   for f in company.get_filings(form="8-K").head(_INDEX_SCAN)):
        if not is_results_8k(getattr(filing, "items", None)):
            continue
        filed = _as_date(getattr(filing, "filing_date", None))
        if filed is not None:
            found.add(filed)
    return sorted(found, reverse=True)[:quarters]


def daily_closes(ticker: str, timeout: float = 20.0,
                 cache_dir: str = _YAHOO_CACHE_DIR) -> list:
    """Daily closes as [(date, close)] ascending.

    REUSES THE PRICE SOURCE'S DAY-CACHED PAYLOAD — same path, same request params — so a
    /deep costs ZERO extra Yahoo requests: `data/sources/yahoo.py` has already fetched
    and cached this exact chart earlier in the same run. Do not add a second fetch (Yahoo
    answers the v8 chart slowly from a datacenter IP, adding tens of seconds per brief),
    and do not change `range`/`interval` here without changing them in the source too, or
    the two will write different payloads to the same cache key.

    Falls back to a live fetch (and populates the shared cache) when the file is absent,
    which is the `--provider`-narrowed or research-only path. `timeout` is the wall-clock
    limit of that fetch; past it, raises TimeoutError."""
    path = Path(cache_dir) / f"{ticker.upper()}-{utc_today().isoformat()}.json"
    raw = read_json_cache(path)
    if raw is None:
        import httpx

        deadline_s = min(max(timeout, 0.1), MAX_DEADLINE_S)

        def work(_stop: threading.Event) -> Any:
            r = httpx.get(f"{_YAHOO_CHART}/{ticker.upper()}",
                          params=_YAHOO_PARAMS,
                          headers={"User-Agent": "Mozilla/5.0 (shortlist research)"},
                          timeout=deadline_s)
            r.raise_for_status()
            return r.json()

        raw = run_with_deadline(work, deadline_s, name="earnings-closes-fetch")
        # Written by the caller only: an abandoned worker must not write the shared cache.
        write_json_cache(path, raw)
    return _closes_from_payload(raw)


def _closes_from_payload(raw: Any) -> list:
    """[(date, close)] ascending from a Yahoo chart envelope; [] when it carries no
    result (the 404 envelope the price source day-caches for a dead ticker)."""
    results = ((raw or {}).get("chart") or {}).get("result") or []
    if not results:
        return []
    result = results[0]
    stamps = result.get("timestamp") or []
    quote = (result.get("indicators") or {}).get("quote") or [{}]
    values = quote[0].get("close") or []
    return [(datetime.datetime.fromtimestamp(t, datetime.timezone.utc).date(), c)
            # strict=False: Yahoo can return fewer closes than timestamps; truncate.
            for t, c in zip(stamps, values, strict=False) if c is not None]


def fetch_moves(ticker: str, cfg: Optional[dict] = None,
                as_of: Optional[str] = None,
                today: Optional[datetime.date] = None) -> list:
    """Realized post-announcement moves for `ticker`, or []. Never raises — the clause
    simply abstains, but the reason reaches stderr so a systematic failure does not look
    like "this company has never reported".

    POINT-IN-TIME: the price series is fetched live and has no as-of control, so a past
    `as_of` abstains rather than splicing today's prices into a historical snapshot —
    the same guard as `options.fetch_surface`."""

    cfg = cfg or {}
    today = today or utc_today()
    if as_of and as_of[:10] != today.isoformat():
        return []
    quarters = int(cfg.get("earnings_lookback_quarters", _DEFAULT_QUARTERS))
    try:
        announcements = announcement_dates(ticker, quarters)
        if not announcements:
            return []
        return realized_moves(daily_closes(ticker, float(cfg.get("timeout", 20))),
                              announcements, quarters)
    except Exception as e:      # noqa: BLE001 — never-raises contract
        log_abstain("realized earnings moves failed", ticker, e)
        return []
