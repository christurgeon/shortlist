"""Probe: are per-name macro sensitivities stable enough to show in /deep?

Pre-registered (written before any data was fetched):
  Model, weekly (Fri-Fri) returns: r_i = a + bM*r_SPY + bY*dDGS10 + bC*dHYOAS + bO*r_WTI + bD*r_USD
  The credit factor was registered as the ICE BofA HY OAS. FRED serves that series only from
  2023-12, so the run uses Moody's Baa-10y spread (BAA10Y), fixed before any beta was seen.
  Test A (stability): Spearman of each beta between 2013-2019 and 2020-2026 windows.
     A beta is display-worthy if rho >= 0.5 in BOTH universes.
  Test B (2022 rate shock, out of sample): bY estimated 2017-2021. Spearman between bY and
     2022 market-adjusted return (r_i - bM*r_SPY over 2022). Rates rose, so expect rho > 0,
     significant (|t|>2) in BOTH universes. Also report whether bY adds to sector-free
     simple proxies (none here; noted as a limit).
"""
import asyncio, json, sys, math
from datetime import date, datetime, timezone
from pathlib import Path
import httpx, numpy as np
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "src"))
from shortlist.backtest.prices import fetch_history
from shortlist.backtest.universe import load_universe
from shortlist.env import load_env
import os

OUT = Path(".cache/probe_macro_sensitivity")  # run from the repo root
OUT.mkdir(parents=True, exist_ok=True)
CACHE = OUT / "px"; CACHE.mkdir(exist_ok=True)
TODAY = "2026-12-15"
FRED = {"y": "DGS10", "c": "BAA10Y", "o": "DCOILWTICO", "d": "DTWEXBGS"}

async def prices(syms):
    sem = asyncio.Semaphore(3); out = {}
    async with httpx.AsyncClient() as cl:
        async def one(s):
            async with sem:
                for k in range(3):
                    try:
                        h = await fetch_history(s, cl, cache_dir=str(CACHE), today=TODAY); out[s] = h; return
                    except Exception as e:
                        await asyncio.sleep(3 * (k + 1))
                print("FAIL", s, file=sys.stderr)
        await asyncio.gather(*(one(s) for s in syms))
    return out

def fred(sid, key):
    p = OUT / f"fred_{sid}.json"
    if not p.exists():
        r = httpx.get("https://api.stlouisfed.org/fred/series/observations",
                      params={"series_id": sid, "api_key": key, "file_type": "json",
                              "observation_start": "2011-01-01"}, timeout=60)
        r.raise_for_status(); p.write_text(r.text)
    obs = json.loads(p.read_text())["observations"]
    return {date.fromisoformat(o["date"]): float(o["value"]) for o in obs if o["value"] not in (".", "")}

def weekly(series: dict):
    """Last value on or before each Friday."""
    ds = sorted(series); fr = []; d0 = date(2012, 1, 6); i = 0; out = {}
    from datetime import timedelta
    d = d0; last = None
    while d <= date(2026, 12, 11):
        while i < len(ds) and ds[i] <= d:
            last = series[ds[i]]; i += 1
        if last is not None: out[d] = last
        d += timedelta(days=7)
    return out

def spearman(a, b):
    a, b = np.asarray(a), np.asarray(b)
    ra = a.argsort().argsort(); rb = b.argsort().argsort()
    r = np.corrcoef(ra, rb)[0, 1]; n = len(a)
    t = r * math.sqrt((n - 2) / max(1e-12, 1 - r * r))
    return r, t, n

def main():
    load_env(); key = os.environ["FRED_API_KEY"]
    macro = {k: weekly(fred(s, key)) for k, s in FRED.items()}
    unis = {u: load_universe(u) for u in ("largecap", "smallmid")}
    allsyms = sorted({s for v in unis.values() for s in v} | {"SPY"})
    px = asyncio.run(prices(allsyms))
    W = {s: weekly(dict(zip(h.dates, h.closes))) for s, h in px.items() if h.dates}
    weeks = sorted(set(W["SPY"]) & set.intersection(*(set(m) for m in macro.values())))
    def factors(w0, w1):
        idx = [i for i in range(1, len(weeks)) if w0 <= weeks[i] <= w1]
        X = []
        for i in idx:
            a, b = weeks[i - 1], weeks[i]
            X.append([1, math.log(W["SPY"][b] / W["SPY"][a]), macro["y"][b] - macro["y"][a],
                      macro["c"][b] - macro["c"][a],
                      math.log(max(macro["o"][b], 1) / max(macro["o"][a], 1)),
                      math.log(macro["d"][b] / macro["d"][a])])
        return idx, np.array(X)
    def betas(sym, w0, w1):
        idx, X = factors(w0, w1); s = W.get(sym)
        if not s: return None
        rows = [(k, math.log(s[weeks[i]] / s[weeks[i - 1]])) for k, i in enumerate(idx)
                if weeks[i] in s and weeks[i - 1] in s]
        if not rows or len(rows) < 0.9 * len(idx): return None
        k, y = zip(*rows); Xs = X[list(k)]
        b, *_ = np.linalg.lstsq(Xs, np.array(y), rcond=None)
        return b
    names = ["alpha", "mkt", "rate(per 1pp)", "baa_spread(1pp)", "oil", "usd"]
    res = {}
    for u, syms in unis.items():
        print(f"\n=== {u} ({len(syms)} names) ===")
        A = {s: betas(s, date(2013, 1, 1), date(2019, 12, 31)) for s in syms}
        B = {s: betas(s, date(2020, 1, 1), date(2026, 12, 31)) for s in syms}
        both = [s for s in syms if A[s] is not None and B[s] is not None]
        print("Test A  stability 2013-19 vs 2020-26 (Spearman rho, t, n)")
        for j in range(1, 6):
            r, t, n = spearman([A[s][j] for s in both], [B[s][j] for s in both])
            print(f"  {names[j]:18s} rho={r:+.2f} t={t:+.1f} n={n}  {'PASS' if r>=0.5 else 'fail'}")
        # Test B
        P = {s: betas(s, date(2017, 1, 1), date(2021, 12, 31)) for s in syms}
        def ret(s, a, b):
            h = W.get(s); ws = [w for w in weeks if a <= w <= b]
            return math.log(h[ws[-1]] / h[ws[0]]) if h and ws[0] in h and ws[-1] in h else None
        m22 = ret("SPY", date(2021, 12, 31), date(2022, 12, 30))
        ok = [s for s in syms if P[s] is not None and ret(s, date(2021,12,31), date(2022,12,30)) is not None]
        adj = [ret(s, date(2021,12,31), date(2022,12,30)) - P[s][1] * m22 for s in ok]
        for j in (2, 3, 4, 5):
            r, t, n = spearman([P[s][j] for s in ok], adj)
            print(f"Test B  2017-21 {names[j]:16s} vs 2022 mkt-adj return: rho={r:+.2f} t={t:+.1f} n={n}")
        res[u] = {s: {"A": None if A[s] is None else A[s].tolist(), "B": None if B[s] is None else B[s].tolist()} for s in syms}
    (OUT / "betas.json").write_text(json.dumps(res))
    print("\nFactor moves 2022: dDGS10=%.2f dBAA10Y=%.2f" % (
        macro["y"][date(2022,12,30)] - macro["y"][date(2021,12,31)],
        macro["c"][date(2022,12,30)] - macro["c"][date(2021,12,31)]))

main()
