#!/usr/bin/env python3
"""Alpaca SIP daily bars against today's cached Yahoo history, for both committed universes.

Compares returns, not levels, because each vendor adjusts to its own last date. Sends no Yahoo
request: it reads the backtest cache. Evidence for `2026-12-24-alpaca-free-plan.md`. Read-only.
    uv run python docs/audits/scripts/probe_alpaca_prices.py [YYYY-MM-DD cache day]
"""
from __future__ import annotations

import json
import re
import statistics as st
import sys
from collections import Counter
from datetime import date, timedelta
from pathlib import Path

from _alpaca import Alpaca

from shortlist.backtest.prices import parse_chart, parse_splits
from shortlist.data.yahoo_chart import CACHE_DIR

START = "2024-12-02"


def main() -> None:
    day = sys.argv[1] if len(sys.argv) > 1 else str(date.today())
    files = {re.sub(r"-fullhist.*", "", p.name): p for p in Path(CACHE_DIR).glob(f"*-fullhist-splits-{day}.json")}
    a = Alpaca(per_minute=40)
    end = str(date.fromisoformat(day) - timedelta(days=1))
    sym = {t: t.replace("-", ".") for t in files}
    bars = {}
    ts = sorted(files)
    for i in range(0, len(ts), 60):
        bars |= a.bars([sym[t] for t in ts[i:i + 60]], start=START, end=end + "T23:59:00Z", adjustment="all")
    corp: dict[str, list] = {}
    for i in range(0, len(ts), 100):
        for page in a.pages("/v1/corporate-actions", "corporate_actions", symbols=",".join(sym[t] for t in ts[i:i + 100]),
                            types="forward_split,reverse_split,spin_off,stock_dividend", start=START, end=end, limit=1000):
            for kind, rows in page.items():
                for r in rows:
                    corp.setdefault(r.get("symbol") or r.get("source_symbol") or r.get("old_symbol"), []).append((kind[:-1], r["ex_date"]))
    res, absent = [], []
    for t in ts:
        raw = json.loads(files[t].read_text())
        yd, yc, _ = parse_chart(raw)
        y = {str(d): c for d, c in zip(yd, yc, strict=True) if START <= str(d) <= end}
        al = {b["t"][:10]: b["c"] for b in bars.get(sym[t], [])}
        both = sorted(set(y) & set(al))
        if len(both) < 130:
            absent.append((t, len(y), len(al)))
            continue
        daily = [((al[q] / al[p] - y[q] / y[p]) * 1e4, q) for p, q in zip(both, both[1:], strict=False)]
        gap = {k: abs(al[both[-1]] / al[both[i]] - y[both[-1]] / y[both[i]]) * 100 for k, i in (("r6", -127), ("full", 0))}
        res.append({"t": t, "n": len(both), "only_y": len(set(y) - set(al)), "only_a": len(set(al) - set(y)),
                    "max": max(daily, key=lambda x: abs(x[0])), **gap,
                    "splits": [str(d) for d, _ in parse_splits(raw) if START <= str(d) <= end]})
    q = lambda k, p: sorted(r[k] for r in res)[min(len(res) - 1, int(p * len(res)))]   # noqa: E731
    print(f"{len(res)} names compared, {START} to {end}; not comparable: {absent}")
    print(f"trading days: only Yahoo {sum(r['only_y'] for r in res)}, only Alpaca {sum(r['only_a'] for r in res)}")
    for k, lab in (("r6", "126-day return"), ("full", "whole-window return")):
        print(f"|difference| in {lab}, percentage points: median {q(k, .5):.3f}, p90 {q(k, .9):.3f}, p99 {q(k, .99):.3f}, max {q(k, 1):.3f}")
    big = sorted(res, key=lambda r: -abs(r["max"][0]))
    print(f"names whose largest one-day difference is >= 50 bp: {sum(abs(r['max'][0]) >= 50 for r in res)}; "
          f"median largest difference {st.median(abs(r['max'][0]) for r in res):.1f} bp")
    print("\nlargest one-day differences:")
    for r in big[:12]:
        print(f"  {r['t']:6} {r['max'][0]:+9.1f} bp on {r['max'][1]}  6m diff {r['r6']:.2f}pp  Alpaca actions {corp.get(sym[r['t']], [])}")
    print("\nnames with a split or spin-off in the window:")
    for r in res:
        acts = corp.get(sym[r["t"]], [])
        if r["splits"] or acts:
            print(f"  {r['t']:6} Yahoo splits {r['splits']}  Alpaca {acts}  max {r['max'][0]:+.1f} bp on {r['max'][1]}, window diff {r['full']:.2f}pp")
    dividends(a, files, sym, end)
    a.footer()


def dividends(a: Alpaca, files: dict, sym: dict, end: str) -> None:
    """Alpaca cash dividends against the dividend implied by Yahoo's own adjclose/close step.
    Both on the traded share basis of the ex-date. Yahoo-only rows include renamed tickers,
    because Alpaca files an action under the symbol of its day."""
    rate: dict[tuple, float] = {}
    ts = sorted(files)
    back = {v: k for k, v in sym.items()}
    for i in range(0, len(ts), 100):
        for page in a.pages("/v1/corporate-actions", "corporate_actions", symbols=",".join(sym[t] for t in ts[i:i + 100]),
                            types="cash_dividend", start=START, end="2027-06-30", limit=1000):
            for r in page.get("cash_dividends", []):
                k = back.get(r["symbol"], r["symbol"]), r["ex_date"]
                rate[k] = rate.get(k, 0) + r["rate"]
    n, absent, smaller, yahoo_only = 0, [], [], Counter()
    for t in ts:
        raw = json.loads(files[t].read_text())
        ds, adj, nom = parse_chart(raw)
        splits = dict(parse_splits(raw))
        for i in range(1, len(ds)):
            d = str(ds[i])
            if not START < d <= end or not nom[i] or not nom[i - 1] or ds[i] in splits:
                continue
            implied = nom[i - 1] - nom[i] * adj[i - 1] / adj[i]
            got = rate.get((t, d), 0)
            if got:
                n += 1
                (absent if implied < .05 * got else smaller if implied < .9 * got else []).append((t, d, round(got, 4), round(implied, 3)))
            elif implied / nom[i - 1] > 5e-4:
                yahoo_only[t] += 1
    print(f"\ndividends in Alpaca on a shared ex-date: {n}; Yahoo applied none: {len(absent)}; Yahoo applied < 90%: {len(smaller)}")
    print("  none (ticker, ex-date, Alpaca, Yahoo):", absent)
    print("  smaller:", smaller)
    print("  Yahoo only, by ticker:", dict(yahoo_only))


if __name__ == "__main__":
    main()
