"""Do stocks that several insiders buy beat similar stocks? One pre-registered run.

Rules: `docs/audits/2027-01-02-insider-cluster-prereg.md`.

    nice -n 19 uv run python docs/audits/scripts/probe_insider_clusters.py build|check|run \
        --cache <main checkout>/.cache --out <folder>

`build` and `check` print no return of a stock that insiders bought. `run` refuses to start before
`check` passes, and refuses a second run. It reads the saved bars of `backtest/pit_run.py` read-only.
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import sqlite3
import zipfile
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path

import numpy as np

from shortlist.backtest import pit_run as pr
from shortlist.backtest import pit_universe as pit
from shortlist.edgar.dera import parse_dera_date

HOLD = 6                            # months
LOOKBACK = 30                       # calendar days of filings before the start close
MIN_BUY = 25_000.0                  # dollars for each insider in the lookback
MAX_LAG = 30                        # days from trade to filing
COST = 0.005 / HOLD                 # a round trip of 0.5%, spread over the months of the holding
PAST_DAYS, PAST_BINS, VOL_BINS, DV_BINS = 126, 5, 3, 2
FILER_DAYS = 365                    # a control must have filed a Form 3, 4 or 5 in this time
NW_LAGS = HOLD - 1
LOSS = {"0%": 0, "-30%": 1, "-100%": 2}
DRAWS, SEED = 200, 20270102


def purchases(folder: Path, ciks: set[int]) -> tuple[dict[int, set], dict[int, set[int]], Counter]:
    """({issuer CIK: {(filed, traded, shares, price, owner, row)}} for open-market buys by officers and
    directors, {issuer CIK: filing days of any Form 3, 4 or 5}, counts)."""
    csv.field_size_limit(10**9)
    out: dict[int, set] = defaultdict(set)
    filed_on: dict[int, set[int]] = defaultdict(set)
    n: Counter = Counter()

    def rows(z, name):
        return csv.DictReader(io.TextIOWrapper(z.open(name), "utf-8", errors="replace"), delimiter="\t")

    for path in sorted(folder.glob("*_form345.zip")):
        with zipfile.ZipFile(path) as z:
            buys = defaultdict(list)
            for r in rows(z, "NONDERIV_TRANS.tsv"):
                if r["TRANS_CODE"] != "P" or r["TRANS_ACQUIRED_DISP_CD"] == "D":
                    continue
                try:
                    buys[r["ACCESSION_NUMBER"]].append(
                        (parse_dera_date(r["TRANS_DATE"]), float(r["TRANS_SHARES"]), float(r["TRANS_PRICEPERSHARE"]),
                         r["NONDERIV_TRANS_SK"]))
                except (TypeError, ValueError):
                    n["no value"] += 1
            subs = {}
            for r in rows(z, "SUBMISSION.tsv"):
                if int(r["ISSUERCIK"]) not in ciks:
                    continue
                if day := parse_dera_date(r["FILING_DATE"]):
                    filed_on[int(r["ISSUERCIK"])].add(day.toordinal())
                if r["ACCESSION_NUMBER"] in buys and r["DOCUMENT_TYPE"] == "4":
                    subs[r["ACCESSION_NUMBER"]] = r
            owners = defaultdict(list)
            for r in rows(z, "REPORTINGOWNER.tsv"):
                role = r["RPTOWNER_RELATIONSHIP"] or ""
                if r["ACCESSION_NUMBER"] in subs and ("Officer" in role or "Director" in role):
                    owners[r["ACCESSION_NUMBER"]].append(r["RPTOWNERCIK"].strip().zfill(10))
        for acc, s in subs.items():
            if str(s.get("AFF10B5ONE") or "").strip().lower() in ("1", "true"):
                n["10b5-1 plan"] += 1
                continue
            if not owners[acc]:
                n["no officer or director"] += 1
                continue
            filed = parse_dera_date(s["FILING_DATE"])
            for day, shares, price, row in buys[acc]:
                if filed is None or day is None or not 0 <= (filed - day).days <= MAX_LAG:
                    n["late or bad date"] += 1
                    continue
                n["purchases"] += 1
                out[int(s["ISSUERCIK"])].add((filed.toordinal(), day.toordinal(), shares, price, min(owners[acc]), row))
    return out, filed_on, n


def buyers(buys: set, start: int) -> tuple[int, int, bool]:
    """(insiders who bought at least MIN_BUY, the same without lots that share a day and a price with another
    insider, any purchase at all) in filings of the 30 days before `start`.

    Repeated lots of one insider all count. A lot that a second insider reports too (same day, shares
    and price) counts for the first one only.
    """
    lots = [b for b in buys if start - LOOKBACK <= b[0] < start]
    first: dict[tuple, str] = {}
    at_price: dict[tuple, set[str]] = defaultdict(set)
    for _, day, shares, price, owner, _ in lots:
        key = (day, shares, price)
        first[key] = min(owner, first.get(key, owner))
        at_price[day, price].add(owner)
    total: dict[str, float] = defaultdict(float)
    alone: dict[str, float] = defaultdict(float)
    for _, day, shares, price, owner, _ in lots:
        if first[day, shares, price] == owner:
            total[owner] += shares * price
            if len(at_price[day, price]) == 1:
                alone[owner] += shares * price
    return sum(v >= MIN_BUY for v in total.values()), sum(v >= MIN_BUY for v in alone.values()), bool(lots)


def path_returns(s: pit.Series, seg, spy: pr.Market, c: int, ends: list[int], gone) -> tuple[np.ndarray, bool]:
    """(monthly excess return over SPY, one row for each loss version; False when the 5x guard removes the name)."""
    first, i0, last = seg
    out = np.full((len(pit.LOSSES), HOLD), np.nan)
    prev, prev_spy, good = [1.0] * len(pit.LOSSES), spy.closes[c], True
    for j, e in enumerate(ends):
        x = pit.find_exit(s, i0, last, spy.days[e], gone, first)
        good &= x.broken_day is None
        spy_l = spy.closes[pr.bisect_right(spy.days, x.day) - 1]
        for k, loss in enumerate(pit.LOSSES):
            value = pit.excess_return(x, loss, spy.closes[c], spy_l, spy.closes[e]) + spy.closes[e] / spy.closes[c]
            out[k, j] = (value / prev[k] - 1 if prev[k] > 0 else 0.0) - (spy.closes[e] / prev_spy - 1)
            prev[k] = value
        prev_spy = spy.closes[e]
    return out, good


def bins(values: np.ndarray, n: int) -> np.ndarray:
    """Equal-count bins 0..n-1 by rank; ties keep the input order, which is by symbol."""
    rank = np.empty(len(values), dtype=int)
    rank[np.argsort(values, kind="stable")] = np.arange(len(values))
    return rank * n // max(1, len(values))


def build(db, cache: Path, out: Path) -> None:
    for old in ("panel.npz", "check.json"):
        (out / old).unlink(missing_ok=True)
    spy = pr.Market(*pr._spy_days(db))
    grid = pr.grid(1)
    months = [*grid, pr._add_months(grid[-1], 1)]
    at = [spy.start(t) for t in months]
    buys, filed_on, n = purchases(cache / "dera", {c for (c,) in db.execute("select distinct cik from member")})
    print("filings:", dict(n), flush=True)
    col: dict[str, list] = defaultdict(list)
    worst = 0.0
    index = {t.toordinal(): g for g, t in enumerate(grid)}
    for sym, asof in db.execute("select distinct symbol, asof from member order by symbol, asof").fetchall():
        s = pr.daily(db, sym, asof)
        segs = pit.segments(s, spy.days)
        gone = [d for (d,) in db.execute("select day from mergers where symbol=?", (sym,))]
        for tt, cik, grp, dv, vol in db.execute(
                "select m.t, m.cik, m.grp, m.dv, o.vol from member m join obs o on o.t=m.t and o.symbol=m.symbol "
                "where m.symbol=? and m.asof=?", (sym, asof)).fetchall():
            g = index[tt]
            seg = pit.segment_at(s, segs, spy.days[at[g]])
            assert seg is not None
            r, good = path_returns(s, seg, spy, at[g], at[g + 1: g + 1 + HOLD], gone)
            known = db.execute("select r30, broken from window where h=1 and t=? and symbol=?", (tt, sym)).fetchone()
            one, fine = path_returns(s, seg, spy, at[g], [spy.end(date.fromordinal(tt), 1)], gone)
            if known and known[1] is None and fine:
                worst = max(worst, abs(one[1, 0] - known[0]))
            start = spy.days[at[g]]
            k, alone, some = buyers(buys.get(cik, set()), start)
            filer = any(start - FILER_DAYS <= d < start for d in filed_on.get(cik, ()))
            i = seg[1]
            col["g"].append(g)
            col["large"].append(grp == "large")
            col["dv"].append(dv)
            col["past"].append(s.closes[i] / s.closes[i - PAST_DAYS] - 1)
            # -1: only purchases below the limit. -2: no insider filing, so a purchase would not show.
            col["k"].append(k if k else -1 if some else 0 if filer else -2)
            col["alone"].append(alone)
            col["vol"].append(vol)
            col["good"].append(good)
            col["cik"].append(cik)
            col["r"].append(r.astype("f4"))
    np.savez(out / "panel.npz", worst=worst, n_months=len(grid), **{k: np.array(v) for k, v in col.items()})
    print(f"rows {len(col['g'])}; peak {pr._rss_mb():.0f} MB")


def cells(p: dict) -> np.ndarray:
    """One id for each month x size group x past-return fifth x volatility third x dollar-volume half.

    Each split is inside the one before it, so that the cells of a month have nearly equal sizes."""
    out = np.empty(len(p["g"]), dtype=int)
    for g in range(int(p["n_months"])):
        for big in (False, True):
            at = np.flatnonzero((p["g"] == g) & (p["large"] == big))
            part = np.full(len(at), g * 2 + big)
            for name, n in (("past", PAST_BINS), ("vol", VOL_BINS), ("dv", DV_BINS)):
                inner = np.empty(len(at), dtype=int)
                for c in np.unique(part):
                    inner[part == c] = bins(p[name][at][part == c], n)
                part = part * n + inner
            out[at] = part
    return out


def spreads(p: dict, cell: np.ndarray, loss: int) -> np.ndarray:
    """Monthly return of each row minus the mean of its cell's stocks without any insider purchase."""
    r, size = p["r"][:, loss, :].astype(float), cell.max() + 1
    control = (p["k"] == 0) & p["good"]
    out = np.empty_like(r)
    for j in range(HOLD):
        ok = control & np.isfinite(r[:, j])
        total = np.bincount(cell[ok], r[ok, j], size)
        count = np.bincount(cell[ok], minlength=size)
        with np.errstate(invalid="ignore", divide="ignore"):
            out[:, j] = r[:, j] - (total / count)[cell]
    return out


def by_month(p: dict, pick: np.ndarray, values: np.ndarray) -> np.ndarray:
    """For each calendar month, the mean over all picks of the last HOLD start dates."""
    n = int(p["n_months"])
    total, count = np.zeros(n), np.zeros(n)
    for j in range(HOLD):
        at = pick & p["good"] & np.isfinite(values[:, j])
        m = p["g"][at] + j
        total += np.bincount(m, values[at, j], n)[:n]
        count += np.bincount(m, minlength=n)[:n]
    with np.errstate(invalid="ignore", divide="ignore"):
        return total / count


def stat(x: np.ndarray) -> dict:
    """Mean, the plain t and the Newey-West t with NW_LAGS."""
    x = x[np.isfinite(x)]
    n, e = len(x), x - x.mean()
    var = e @ e / n
    lrv = var + 2 * sum((1 - j / (NW_LAGS + 1)) * (e[j:] @ e[:-j]) / n for j in range(1, NW_LAGS + 1))
    return {"mean": float(x.mean()), "t": float(x.mean() / np.sqrt(var / (n - 1))),
            "t_nw": float(x.mean() / np.sqrt(lrv / n)) if lrv > 0 else None, "n": n}


def load(out: Path) -> dict:
    with np.load(out / "panel.npz") as z:
        return {k: z[k] for k in z.files}


def check(out: Path) -> bool:
    p = load(out)
    cell = cells(p)
    sp = spreads(p, cell, LOSS["-30%"])
    group, control = p["k"] >= 2, p["k"] == 0
    need = np.bincount(cell[group], minlength=cell.max() + 1)
    free = np.bincount(cell[control & p["good"]], minlength=cell.max() + 1)
    held = by_month(p, group, np.ones_like(sp))
    counts = sum(np.bincount(p["g"][group] + j, minlength=int(p["n_months"]) + HOLD) for j in range(HOLD))[:int(p["n_months"])]
    rng, means, ts = np.random.default_rng(SEED), [], []
    pool = {c: np.flatnonzero(control & (cell == c)) for c in np.flatnonzero(need)}
    for _ in range(DRAWS):
        pick = np.zeros(len(cell), dtype=bool)
        for c, rows in pool.items():
            pick[rng.choice(rows, min(need[c], len(rows)), replace=False)] = True
        s = stat(by_month(p, pick, sp))
        means.append(s["mean"])
        ts.append(min(s["t"], s["t_nw"] or s["t"]))
    means, ts = np.array(means), np.array(ts)
    spy_gap = by_month(p, pick, p["r"][:, LOSS["-30%"], :].astype(float)) - COST
    ok = {"1 returns equal the earlier test": float(p["worst"]) < 1e-9,
          "2 at least 5 control stocks for each group purchase": int(free[need > 0].min()) >= 5,
          "3 at least 20 group purchases held in each month from the sixth": int(counts[HOLD - 1:].min()) >= 20,
          "4 random stocks show no gain": abs(means.mean()) < 0.0005 and np.mean(ts >= 2) <= 0.06}
    print(f"rows {len(cell)}; groups {group.sum()} ({(group & p['large']).sum()} large); one buyer {(p['k'] == 1).sum()}; "
          f"small buys only {(p['k'] == -1).sum()}; no insider filing {(p['k'] == -2).sum()}; "
          f"removed by the 5x guard {(~p['good']).sum()}")
    print(f"largest return difference {float(p['worst']):.1e}; fewest controls {free[need > 0].min()}; "
          f"held per month min {counts[HOLD - 1:].min()} median {np.median(counts):.0f}; months {np.isfinite(held).sum()}")
    print(f"random stocks: mean {means.mean():+.5f}; sd of the mean {means.std():.5f}; share with t >= 2 {np.mean(ts >= 2):.3f}")
    print(f"random stocks against SPY, net: {stat(spy_gap)}")
    print(f"a true monthly gain of about {2.8 * means.std():.4f} gives t >= 2 in 8 of 10 cases, before the cost")
    for name, good in ok.items():
        print("PASS" if good else "FAIL", name)
    (out / "check.json").write_text(json.dumps({k: bool(v) for k, v in ok.items()}))
    return all(ok.values())


def judge(r: dict) -> str:
    main = r["net of cost, against similar stocks"]
    if (min(main["-30%"]["t"], main["-30%"]["t_nw"] or 0) >= 2 and all(v["mean"] > 0 for v in main.values())
            and r["against SPY"]["mean"] > 0 and r["group minus one buyer"]["mean"] > 0
            and r["first half"]["mean"] > 0 and r["second half"]["mean"] > 0):
        return "pass"
    return "not supported" if main["-30%"]["mean"] <= 0 else "inconclusive"


def run(out: Path) -> None:
    target = out / "result.json"
    if target.exists():
        raise SystemExit("stop: the one run is done")
    state = out / "check.json"
    if not state.exists() or not all(json.loads(state.read_text()).values()):
        raise SystemExit("stop: the checks did not pass")
    p = load(out)
    cell, group, one = cells(p), p["k"] >= 2, p["k"] == 1
    sp = {v: spreads(p, cell, i) for v, i in LOSS.items()}
    head = by_month(p, group, sp["-30%"]) - COST
    half = len(head) // 2
    raw = p["r"][:, LOSS["-30%"], :].astype(float)
    r: dict = {
        "net of cost, against similar stocks": {v: stat(by_month(p, group, x) - COST) for v, x in sp.items()},
        "against SPY": stat(by_month(p, group, raw) - COST),
        "group minus one buyer": stat(by_month(p, group, sp["-30%"]) - by_month(p, one, sp["-30%"])),
        "first half": stat(head[:half]), "second half": stat(head[half:]),
        "reported": {
            "one buyer, net": stat(by_month(p, one, sp["-30%"]) - COST),
            "three or more, net": stat(by_month(p, p["k"] >= 3, sp["-30%"]) - COST),
            "two or more that do not share a day and a price, net": stat(by_month(p, p["alone"] >= 2, sp["-30%"]) - COST),
            "large, net": stat(by_month(p, group & p["large"], sp["-30%"]) - COST),
            "small, net": stat(by_month(p, group & ~p["large"], sp["-30%"]) - COST),
            "without start dates 2020-03 to 2020-05, net": stat(by_month(p, group & ~np.isin(p["g"], (30, 31, 32)), sp["-30%"]) - COST)}}
    for j in range(HOLD):
        only = np.full_like(sp["-30%"], np.nan)
        only[:, j] = sp["-30%"][:, j]
        r["reported"][f"month {j + 1} of the holding, before cost"] = stat(by_month(p, group, only))
    full = group & p["good"] & np.isfinite(raw).all(axis=1)
    ctl = (p["k"] == 0) & p["good"] & np.isfinite(raw).all(axis=1)
    r["reported"]["share of stocks with a positive sum of 6 monthly returns over SPY"] = {
        "group": float((raw[full].sum(axis=1) > 0).mean()), "no insider": float((raw[ctl].sum(axis=1) > 0).mean())}
    r["verdict"] = judge(r)
    target.write_text(json.dumps(r, indent=1))
    print(json.dumps(r, indent=1))


def main() -> None:
    a = argparse.ArgumentParser()
    a.add_argument("stage", choices=("build", "check", "run"))
    a.add_argument("--cache", type=Path, required=True)
    a.add_argument("--out", type=Path, required=True)
    args = a.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    if args.stage == "build":
        build(sqlite3.connect(f"file:{args.cache}/alpaca/pit.sqlite?mode=ro", uri=True), args.cache, args.out)
    elif args.stage == "check":
        raise SystemExit(0 if check(args.out) else 1)
    else:
        run(args.out)


if __name__ == "__main__":
    main()
