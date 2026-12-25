#!/usr/bin/env python3
"""Can a past universe that includes later-dead names be priced from Alpaca?

Takes the SEC ticker file as archived at a past date (`edgar/symbology.py`), samples one ticker
per CIK, and asks Alpaca for monthly SIP bars over the next 24 months. "Gone" means the CIK is
not in today's SEC ticker file. The liquidity cut uses only the first month, so it has no
look-ahead. Evidence for `2026-12-24-alpaca-free-plan.md`. Read-only.
    uv run python docs/audits/scripts/probe_alpaca_pit_universe.py CACHE_DIR YYYY-MM-DD [...]
"""
from __future__ import annotations

import json
import random
import sys
from datetime import date
from pathlib import Path

import httpx
from _alpaca import Alpaca

from shortlist.backtest.prices import _add_months
from shortlist.edgar.symbology import cdx_snapshots, nearest_snapshot_before, snapshot_map

MIN_PRICE, MIN_DOLLAR_DAY, SAMPLE = 5.0, 2e6, 400


def main() -> None:
    cache, days = sys.argv[1], [date.fromisoformat(x) for x in sys.argv[2:]]
    live_file = max(Path(".cache/sec_tickers").glob("company_tickers-*.json"))
    live = {int(r["cik_str"]) for r in json.loads(live_file.read_text()).values()}
    a = Alpaca(per_minute=40)
    with httpx.Client(timeout=60, headers={"User-Agent": "research-probe"}) as web:
        snaps = cdx_snapshots(cache_dir=cache, client=web)
        print(f"archived SEC ticker files: {len(snaps)}, {snaps[0][1]} to {snaps[-1][1]}")
        for d in days:
            ts = nearest_snapshot_before(snaps, d)
            m = snapshot_map(ts, cache_dir=cache, client=web) if ts else {}
            if not m:
                print(f"\n{d}: no archived file")
                continue
            names = sorted((t.replace("-", "."), int(c)) for c, t in m.items() if t.replace("-", "").isalpha())
            random.seed(11)
            pick = random.sample(names, min(SAMPLE, len(names)))
            start = date.fromisoformat(f"{ts[:4]}-{ts[4:6]}-{ts[6:8]}").replace(day=1)
            start = _add_months(start, 1)
            end = min(_add_months(start, 25), date(2026, 12, 20))
            bars = {}
            for i in range(0, len(pick), 200):
                bars |= a.bars([t for t, _ in pick[i:i + 200]], timeframe="1Month", start=str(start), end=str(end), asof=str(start))
            print(f"\n{d}: file {ts[:8]}, {len(names)} issuers; sample {len(pick)}; bars from {start} to {end}")
            eligible = {}
            for lab, gone in (("still in today's SEC file", False), ("gone", True)):
                g = [t for t, c in pick if (c not in live) == gone]
                first = {t: bars[t][0] for t in g if t in bars and bars[t][0]["t"][:7] == str(start)[:7] and bars[t][0]["v"] > 0}
                ok = [t for t, b in first.items() if b["c"] >= MIN_PRICE and b["vw"] * b["v"] / 21 >= MIN_DOLLAR_DAY]
                eligible[gone] = ok
                ended = [t for t in ok if [b for b in bars[t] if b["v"] > 0][-1]["t"][:7] < str(end)[:7]]
                filler = [t for t in g if t in bars and any(b["v"] == 0 for b in bars[t])]
                print(f"  {lab:26} {len(g):4} issuers; traded in month 1: {len(first):4}; pass price and dollar-volume cut: {len(ok):4}; "
                      f"of these, trading stopped inside the window: {len(ended)}; with zero-volume filler months: {len(filler)}")
            n = sum(map(len, eligible.values()))
            print(f"  share of eligible names that are gone today: {len(eligible[True])}/{n} = {100 * len(eligible[True]) / max(n, 1):.0f}%; "
                  f"eligible names in the full file, scaled: ~{n * len(names) // len(pick)}")
            print("  examples of eligible gone names:", eligible[True][:12])
    a.footer()


if __name__ == "__main__":
    main()
