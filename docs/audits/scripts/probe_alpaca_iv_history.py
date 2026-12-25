#!/usr/bin/env python3
"""Can a 30-day IV series be rebuilt from Alpaca's daily option bars (history from 2024-02)?

For each trading day: monthly expiries only, at-the-money strikes where call and put both
traded, the mean of the call and put Black-Scholes IV (this cancels a stale stock price to
first order), then linear in total variance to 30 days. No dividend; flat 4% rate.
Evidence for `2026-12-24-alpaca-free-plan.md`. Read-only.
    uv run python docs/audits/scripts/probe_alpaca_iv_history.py TICKER [TICKER ...]
"""
from __future__ import annotations

import math
import statistics as st
import sys
from collections import defaultdict
from datetime import date, timedelta

from _alpaca import Alpaca

RATE = 0.04
N = lambda x: 0.5 * (1 + math.erf(x / math.sqrt(2)))     # noqa: E731


def bs_iv(price: float, s: float, k: float, t: float, call: bool) -> float | None:
    df = math.exp(-RATE * t)
    lo, hi = 0.01, 4.0

    def value(v: float) -> float:
        d1 = (math.log(s / k) + (RATE + v * v / 2) * t) / (v * math.sqrt(t))
        d2 = d1 - v * math.sqrt(t)
        c = s * N(d1) - k * df * N(d2)
        return c if call else c - s + k * df

    if not value(lo) < price < value(hi):
        return None
    for _ in range(50):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if value(mid) < price else (lo, mid)
    return (lo + hi) / 2


def is_monthly(e: date) -> bool:
    return (e.weekday() == 4 and 15 <= e.day <= 21) or (e.weekday() == 3 and 14 <= e.day <= 20
                                                         and (e + timedelta(1)) in GOOD_FRIDAYS)


GOOD_FRIDAYS = {date(2025, 4, 18), date(2026, 6, 19)}    # third Fridays with no trading


def series(a: Alpaca, t: str) -> None:
    today = date.today()
    start = today - timedelta(days=372)
    before = a.requests
    px = {date.fromisoformat(b["t"][:10]): b["c"]
          for b in a.bars([t], start=str(start), end=str(today - timedelta(1)) + "T23:59:00Z", adjustment="raw")[t]}
    lo, hi = min(px.values()) * .96, max(px.values()) * 1.04
    strikes: dict[date, set[float]] = defaultdict(set)
    sym: dict[tuple, str] = {}
    for status in ("inactive", "active"):
        for page in a.pages("/options/contracts", "option_contracts", base=a.trading, underlying_symbols=t, status=status,
                            expiration_date_gte=str(start + timedelta(7)), expiration_date_lte=str(today + timedelta(66)),
                            strike_price_gte=round(lo, 2), strike_price_lte=round(hi, 2), limit=10000):
            for c in page:
                e = date.fromisoformat(c["expiration_date"])
                if is_monthly(e) and c["root_symbol"] == t:
                    k = float(c["strike_price"])
                    strikes[e].add(k)
                    sym[e, k, c["type"][0].upper()] = c["symbol"]
    ivs: dict[date, dict[int, float]] = defaultdict(dict)
    n_bars = 0
    for e, ks in sorted(strikes.items()):
        w0, w1 = max(start, e - timedelta(66)), min(today - timedelta(1), e - timedelta(7))
        window = [p for d, p in px.items() if w0 <= d <= w1]
        if not window:
            continue
        use = sorted(k for k in ks if min(window) * .97 <= k <= max(window) * 1.03)
        if len(use) > 50:
            use = [use[int(i * len(use) / 50)] for i in range(50)]
        want = {sym[e, k, r]: (k, r) for k in use for r in "CP" if (e, k, r) in sym}
        if not want:
            continue
        close: dict[date, dict[tuple, float]] = defaultdict(dict)
        for page in a.pages("/v1beta1/options/bars", "bars", symbols=",".join(want), timeframe="1Day",
                            start=str(w0), end=str(w1) + "T23:59:00Z", limit=10000):
            for s, rows in page.items():
                for b in rows:
                    close[date.fromisoformat(b["t"][:10])][want[s]] = b["c"]
                    n_bars += 1
        for d, q in close.items():
            s = px.get(d)
            if not s:
                continue
            tt = (e - d).days / 365
            got = []
            for k in sorted({k for k, _ in q}, key=lambda k: abs(k - s)):
                if abs(k / s - 1) > .05 or len(got) == 3:
                    break
                if (k, "C") in q and (k, "P") in q:
                    c, p = bs_iv(q[k, "C"], s, k, tt, True), bs_iv(q[k, "P"], s, k, tt, False)
                    if c and p:
                        got.append((c + p) / 2)
            if got:
                ivs[d][(e - d).days] = st.median(got)
    report(t, to_30_days(ivs), sorted(px), n_bars, a.requests - before)


def to_30_days(ivs: dict[date, dict[int, float]]) -> dict[date, float]:
    out = {}
    for d, m in ivs.items():
        below, above = [x for x in m if x <= 30], [x for x in m if x >= 30]
        if below and above:
            x, y = max(below), min(above)
            vx, vy = m[x] ** 2 * x, m[y] ** 2 * y
            out[d] = math.sqrt((vx if x == y else vx + (vy - vx) * (30 - x) / (y - x)) / 30) * 100
        elif above and min(above) <= 45:
            out[d] = m[min(above)] * 100
    return out


def report(t: str, out: dict[date, float], days: list[date], n_bars: int, requests: int) -> None:
    v = [out[d] for d in sorted(out)]
    if len(v) < 5:
        print(f"{t:6} {len(v)}/{len(days)} days; bars {n_bars}; requests {requests}")
        return
    chg = [abs(y / x - 1) * 100 for x, y in zip(v, v[1:], strict=False)]
    last = max(out)
    rank = 100 * (out[last] - min(v)) / (max(v) - min(v))
    pctl = 100 * sum(x < out[last] for x in v) / len(v)
    print(f"{t:6} {len(v)}/{len(days)} days ({100 * len(v) / len(days):.0f}%); IV30 min {min(v):.1f} median {st.median(v):.1f} "
          f"max {max(v):.1f}; last {last} {out[last]:.1f}; rank {rank:.0f}, percentile {pctl:.0f}; "
          f"daily change median {st.median(chg):.1f}%, p95 {sorted(chg)[int(.95 * len(chg))]:.0f}%; "
          f"bars {n_bars}; requests {requests}", flush=True)


def main() -> None:
    a = Alpaca(per_minute=40)
    if "--depth" in sys.argv:
        for y, sy in (("2024-01-16", "AAPL240216C00185000"), ("2024-02-05", "AAPL240621C00185000")):
            s, b = a.get("/v1beta1/options/bars", symbols=sy, timeframe="1Day", start=y, limit=2)
            print(sy, s, [(x["t"][:10], x["c"]) for x in (b.get("bars") or {}).get(sy, [])] if s == 200 else b)
        for lo, hi in (("2022-01-01", "2023-12-31"), ("2024-01-01", "2024-02-28"), ("2024-03-01", "2024-03-31")):
            s, b = a.get("/options/contracts", base=a.trading, underlying_symbols="KO", status="inactive",
                         expiration_date_gte=lo, expiration_date_lte=hi, limit=100)
            print(f"inactive KO contracts expiring {lo} to {hi}: {len(b['option_contracts']) if s == 200 else b}")
        for ep, p in (("/v1beta1/options/quotes", {"symbols": "KO261218C00094000"}),
                      ("/v1beta1/options/trades", {"symbols": "KO261218C00094000", "start": "2026-12-10"})):
            s, b = a.get(ep, limit=1, **p)
            print(ep, s, str(b)[:260])
    for t in [x for x in sys.argv[1:] if not x.startswith("-")]:
        try:
            series(a, t)
        except (RuntimeError, KeyError) as e:
            print(f"{t:6} failed: {a.clean(e)}")
    a.footer()


if __name__ == "__main__":
    main()
