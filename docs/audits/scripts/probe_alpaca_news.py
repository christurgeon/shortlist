#!/usr/bin/env python3
"""Alpaca news against the Finnhub `company-news` feed that `/deep` uses, last 30 days.

A pair matches when the content words of the headlines have Jaccard similarity >= 0.4 within
4 days. Evidence for `2026-12-24-alpaca-free-plan.md`. Read-only.
    uv run python docs/audits/scripts/probe_alpaca_news.py [TICKER ...]
"""
from __future__ import annotations

import os
import re
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone

import httpx
from _alpaca import Alpaca

TICKERS = ["AAPL", "KO", "JPM", "CROX", "CHRD", "IPAR", "HDSN", "RBKB"]
STOP = frozenset({"the", "a", "an", "of", "to", "in", "on", "for", "and", "as", "at", "is", "its", "with", "by",
                  "from", "after", "stock", "shares", "inc", "corp"})


def words(s: str) -> frozenset:
    return frozenset(w for w in re.findall(r"[a-z0-9]+", s.lower()) if w not in STOP)


def main() -> None:
    a = Alpaca(per_minute=30)
    now = datetime.now(timezone.utc)
    start = now - timedelta(days=30)
    src: Counter = Counter()
    for t in sys.argv[1:] or TICKERS:
        al = []
        try:
            for page in a.pages("/v1beta1/news", "news", symbols=t, start=f"{start:%Y-%m-%dT%H:%M:%SZ}", limit=50, max_pages=8):
                al += page
        except RuntimeError as e:
            print(f"{t}: Alpaca {e}")
        try:
            r = httpx.get("https://finnhub.io/api/v1/company-news", timeout=30,
                          headers={"X-Finnhub-Token": os.environ["FINNHUB_API_KEY"]},
                          params={"symbol": t, "from": f"{start:%Y-%m-%d}", "to": f"{now:%Y-%m-%d}"})
            r.raise_for_status()
            fh = r.json()
        except httpx.HTTPError as e:
            print(f"{t}: Finnhub {type(e).__name__}")
            continue
        fw = [(words(x["headline"]), datetime.fromtimestamp(x["datetime"], tz=timezone.utc)) for x in fh]
        fmin = min((d for _, d in fw), default=None)
        miss, seen = [], 0
        for x in al:
            src[x["source"]] += 1
            if fmin is None or datetime.fromisoformat(x["created_at"].replace("Z", "+00:00")) < fmin:
                continue            # Finnhub's 250-article cap hides this period
            seen += 1
            w, d = words(x["headline"]), datetime.fromisoformat(x["created_at"].replace("Z", "+00:00"))
            if not any(abs((d - fd).total_seconds()) < 4 * 86400 and len(w & f) >= .4 * len(w | f) for f, fd in fw if w | f):
                miss.append(x)
        s, old = a.get("/v1beta1/news", symbols=t, start="2015-01-01", sort="asc", limit=1)
        first = old["news"][0]["created_at"][:10] if s == 200 and old.get("news") else "-"
        print(f"\n{t}: Alpaca {len(al)} (with body {sum(bool(x['content']) for x in al)}; oldest article {first}); "
              f"Finnhub {len(fh)} (oldest {fmin and f'{fmin:%Y-%m-%d}'}); inside the Finnhub window {seen}, with no match {len(miss)}")
        for x in miss[:6]:
            print(f"   {x['created_at'][:10]} [{len(x['symbols'])} symbols] {x['headline'][:120]}")
    print("\nAlpaca sources:", dict(src))
    a.footer()


if __name__ == "__main__":
    main()
