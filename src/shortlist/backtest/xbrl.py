"""SEC XBRL companyfacts I/O for the backtest: ticker->CIK resolution and a
disk-cached companyfacts fetch. Keyless; SEC fair-access requires a descriptive
User-Agent carrying a contact email (SEC_IDENTITY)."""
from __future__ import annotations

import contextlib
import json
from enum import Enum
from pathlib import Path
from typing import Final, Optional

from .._util import atomic_write_text
from ..edgar.cik_tickers import fetch_company_tickers_raw
from ..edgar.sec_throttle import sec_throttle

_FACTS_URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK{cik}.json"


def build_cik_index(raw: dict) -> dict[str, str]:
    """{TICKER -> zero-padded 10-digit CIK} from SEC company_tickers.json."""
    idx = {}
    for row in raw.values():
        tk = str(row.get("ticker", "")).upper()
        cik = row.get("cik_str")
        if not tk or cik is None:
            continue
        try:
            idx[tk] = f"{int(cik):010d}"
        except (ValueError, TypeError):
            continue   # skip malformed rows, don't abort the whole index
    return idx


def cik_for(ticker: str, index: dict[str, str]) -> Optional[str]:
    """The zero-padded CIK for a ticker (case-insensitive), or None if unknown."""
    return index.get(ticker.upper())


def _facts_cache_path(cache_dir: str, cik: str, month: str) -> Path:
    return Path(cache_dir) / f"CIK{cik}-{month}.json"


# Marker persisted for a CIK whose companyfacts carry no us-gaap section (IFRS /
# 20-F foreign issuers). Caching the miss stops a full-universe backtest re-hitting
# SEC for the same never-resolving issuers every run; it's month-scoped like the
# positive cache, so a newcomer to us-gaap is picked up next month.
_NO_US_GAAP = {"_shortlist_no_us_gaap": True}


def _write_cache(cp: Path, payload: dict) -> None:
    with contextlib.suppress(Exception):   # cache write failure is non-fatal
        atomic_write_text(cp, json.dumps(payload))


class _Miss(Enum):
    MISS = 0


_MISS: Final = _Miss.MISS


def _cached_facts(cp: Path) -> "dict | None | _Miss":
    """The cached payload, None for the no-us-gaap marker, or _MISS when the file is
    absent or corrupt."""
    try:
        if cp.exists():
            cached = json.loads(cp.read_text())
            if isinstance(cached, dict) and cached.get("_shortlist_no_us_gaap"):
                return None
            return cached
    except (ValueError, OSError):
        pass
    return _MISS


def read_companyfacts_cache(cik: Optional[str], *, cache_dir: str,
                            month: str) -> Optional[dict]:
    """Disk-only read of a month-cached companyfacts payload (no network) — the
    lazy counterpart to fetch_companyfacts, for a memory-bounded backtest that
    loads one ticker's facts at a time. Returns None for the no-us-gaap marker,
    a missing/corrupt file, or a None cik."""
    if not cik:
        return None
    cached = _cached_facts(_facts_cache_path(cache_dir, cik, month))
    return None if cached is _MISS else cached


async def fetch_companyfacts(cik: str, client, *, cache_dir: str,
                             month: str) -> Optional[dict]:
    """companyfacts JSON for a zero-padded CIK, month-cached on disk. Returns
    None on empty payload (no us-gaap facts, e.g. IFRS 20-F issuers) — that miss
    is cached too (negative marker) so the next run within the month doesn't refetch.
    A true 404 raises from raise_for_status() and is handled by the caller."""
    cp = _facts_cache_path(cache_dir, cik, month)
    cached = _cached_facts(cp)
    if cached is not _MISS:
        return cached
    sec_throttle()("backtest_companyfacts")
    resp = await client.get(_FACTS_URL.format(cik=cik))
    resp.raise_for_status()
    raw = resp.json()
    if not raw or "us-gaap" not in raw.get("facts", {}):
        _write_cache(cp, _NO_US_GAAP)
        return None
    _write_cache(cp, raw)
    return raw


async def fetch_cik_index(client, *, cache_dir: str, month: str) -> dict[str, str]:
    """SEC company_tickers.json -> {TICKER: CIK}, month-cached. Thin wrapper over
    fetch_company_tickers_raw (same cache file/keys) + the build_cik_index transform."""
    raw = await fetch_company_tickers_raw(client, cache_dir=cache_dir, month=month)
    return build_cik_index(raw)
