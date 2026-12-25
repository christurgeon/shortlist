#!/usr/bin/env python3
"""Alpaca `indicative` option chains: coverage of IV and greeks, spreads, a 30-day IV and skew.

Evidence for `2026-12-24-alpaca-free-plan.md`. Read-only.
    uv run python docs/audits/scripts/probe_alpaca_options.py [TICKER ...]
"""
from __future__ import annotations

import math
import statistics as st
import sys
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone

from _alpaca import Alpaca

TICKERS = ["AAPL", "NVDA", "JPM", "KO", "BRK.B", "CROX", "CHRD", "IPAR", "CALM", "RES", "HDSN", "RBKB"]
TOL, MAX_SPREAD = 0.10, 40.0        # research.options defaults


def osi(sym: str) -> tuple[date, str, float]:
    b = sym[-15:]
    return date(2000 + int(b[:2]), int(b[2:4]), int(b[4:6])), b[6], int(b[7:]) / 1000


def chain(a: Alpaca, t: str, spot: float, lo: float, hi: float, days: int) -> list[dict]:
    today = date.today()
    rows = []
    for page in a.pages(f"/v1beta1/options/snapshots/{t}", "snapshots", feed="indicative", limit=1000,
                        expiration_date_gte=str(today + timedelta(days=1)),
                        expiration_date_lte=str(today + timedelta(days=days)),
                        strike_price_gte=round(spot * lo, 2), strike_price_lte=round(spot * hi, 2)):
        for sym, s in page.items():
            exp, right, k = osi(sym)
            q = s.get("latestQuote") or {}
            rows.append({"exp": exp, "dte": (exp - today).days, "r": right, "k": k,
                         "iv": s.get("impliedVolatility"), "d": (s.get("greeks") or {}).get("delta"),
                         "bid": q.get("bp") or 0, "ask": q.get("ap") or 0, "qt": q.get("t"),
                         "trade": (s.get("latestTrade") or {}).get("t")})
    return rows


def pick(rows, target):
    rows = [r for r in rows if r["iv"] and r["d"] is not None and r["bid"] and r["ask"]]
    best = min(rows, key=lambda r: abs(abs(r["d"]) - target), default=None)
    return best if best and abs(abs(best["d"]) - target) <= TOL else None


def spread(r):
    return (r["ask"] - r["bid"]) / ((r["ask"] + r["bid"]) / 2) * 100


def surface(rows, spot):
    """ATM IV per expiry, then a 30-day IV linear in total variance between two expiries."""
    by = defaultdict(lambda: {"C": [], "P": []})
    for r in rows:
        by[r["exp"]][r["r"]].append(r)
    atm = {}
    for _, s in sorted(by.items()):
        c, p = pick(s["C"], .5), pick(s["P"], .5)
        if c and p and c["dte"] >= 7:
            atm[c["dte"]] = ((c["iv"] + p["iv"]) / 2, spread(c), c, p)
    below, above = [d for d in atm if d <= 30], [d for d in atm if d >= 30]
    iv30 = None
    if below and above:
        x, y = max(below), min(above)
        vx, vy = atm[x][0] ** 2 * x, atm[y][0] ** 2 * y
        iv30 = math.sqrt((vx if x == y else vx + (vy - vx) * (30 - x) / (y - x)) / 30)
    near = min(by, key=lambda e: abs((e - date.today()).days - 30), default=None)
    skew = None
    if near:
        p, c = pick(by[near]["P"], .25), pick(by[near]["C"], .25)
        skew = (p["iv"] - c["iv"]) * 100 if p and c else None
    return len(by), atm, iv30, skew


def monthly(e: date) -> bool:
    return e.weekday() == 4 and 15 <= e.day <= 21


def main() -> None:
    a = Alpaca()
    tickers = sys.argv[1:] or TICKERS
    st_, snaps = a.get("/v2/stocks/snapshots", symbols=",".join(tickers), feed="delayed_sip")
    start = str(date.today() - timedelta(days=375))
    end = (datetime.now(timezone.utc) - timedelta(minutes=20)).isoformat()
    hist = a.bars(tickers, start=start, end=end, adjustment="all")
    print(f"{datetime.now(timezone.utc):%Y-%m-%d %H:%M}Z  all rows: expiry 1-75 days, strike 50%-150% of spot")
    print(f"{'':6}{'spot':>8}{'n':>6}{'IV%':>5}{'2side%':>7}{'n10':>5}{'IV10%':>6}{'exps':>5}{'atm':>4}"
          f"{'sprd%':>6}{'<=40':>6}{'iv30':>6}{'rv252':>6}{'ratio':>6}{'skew':>6}{'iv30m':>7}  quote age (median min)")
    why = Counter()
    for t in tickers:
        spot = ((snaps or {}).get(t) or {}).get("latestTrade", {}).get("p")
        if not spot:
            print(f"{t:6} no spot (HTTP {st_})")
            continue
        try:
            rows = chain(a, t, spot, .5, 1.5, 75)
        except RuntimeError as e:
            print(f"{t:6} {e}")
            continue
        if not rows:
            print(f"{t:6}{spot:8.2f}     0  no listed contracts")
            continue
        n10 = [r for r in rows if abs(r["k"] / spot - 1) <= .10]
        nexp, atm, iv30, skew = surface(rows, spot)
        iv30m = surface([r for r in rows if monthly(r["exp"])], spot)[2]
        cl = [b["c"] for b in hist.get(t, [])][-253:]
        rv = st.stdev([y / x - 1 for x, y in zip(cl, cl[1:], strict=False)]) * 252 ** .5 if len(cl) > 200 else None
        sp = [v[1] for v in atm.values()]
        now = datetime.now(timezone.utc)
        age = [(now - datetime.fromisoformat(r["qt"][:19] + "+00:00")).total_seconds() / 60 for r in rows if r["qt"]]
        pct = lambda xs, f: 100 * sum(map(f, xs)) / len(xs) if xs else float("nan")   # noqa: E731
        f = lambda v, w, p=1: f"{v:{w}.{p}f}" if v is not None else f"{'-':>{w}}"     # noqa: E731
        print(f"{t:6}{spot:8.2f}{len(rows):6}{pct(rows, lambda r: bool(r['iv'])):5.0f}"
              f"{pct(rows, lambda r: bool(r['bid'] and r['ask'])):7.0f}{len(n10):5}"
              f"{pct(n10, lambda r: bool(r['iv'])):6.0f}{nexp:5}{len(atm):4}{f(st.median(sp) if sp else None, 6)}"
              f"{sum(s <= MAX_SPREAD for s in sp):3}/{len(sp):<2}{f(iv30 and iv30 * 100, 6)}{f(rv and rv * 100, 6)}"
              f"{f(iv30 / rv if iv30 and rv else None, 6, 2)}{f(skew, 6)}"
              f"{f(iv30m and iv30m * 100, 7)}  {st.median(age):.0f}")
        for r in rows:
            m = (r["k"] / spot - 1) * (1 if r["r"] == "C" else -1)      # > 0 is out of the money
            why[("deep ITM >10%" if m < -.1 else "OTM >10%" if m > .1 else "within 10%",
                 "two-sided" if r["bid"] and r["ask"] else "one-sided",
                 "IV" if r["iv"] else "no IV")] += 1
    print("\nWhere IV is missing (all tickers):")
    for k, v in sorted(why.items()):
        print(f"  {v:6}  {' | '.join(k)}")
    s, body = a.get("/v1beta1/options/snapshots/AAPL", feed="indicative")
    if s == 200:
        first = [osi(x) for x in body["snapshots"]]
        print(f"\nUnfiltered AAPL: {len(first)} contracts, expiries {sorted({str(x[0]) for x in first})}, "
              f"rights {sorted({x[1] for x in first})}, strikes {min(x[2] for x in first)}-{max(x[2] for x in first)}, "
              f"with IV {sum('impliedVolatility' in v for v in body['snapshots'].values())}")
    a.footer()


if __name__ == "__main__":
    main()
