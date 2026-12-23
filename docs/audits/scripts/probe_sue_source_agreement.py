"""SUE prerequisite checks: the Finnhub surprise sign, Finnhub against Alpha Vantage, and the
live decay anchor against the true report date. Reads the snapshot store and the Alpha Vantage
cache only, and uses no returns. Run from the repo root on the VPS.

→ docs/audits/2026-12-23-sue-source-agreement.md
"""
import glob
import gzip
import json
import os
import statistics as st
from collections import Counter
from datetime import date
from multiprocessing import Pool

STORE = "/opt/shortlist/state/snapshots"
AV = os.path.expanduser("~/.cache/shortlist/av_earnings")


_BANDS = _AV = None


def _init():
    global _BANDS, _AV
    from shortlist.backtest.earnings_history import cached_rows
    from shortlist.config import load_config
    _BANDS = load_config("config.yaml")["thresholds"]
    _AV = _av_rows(cached_rows)


def _av_rows(cached_rows):
    rows = {os.path.basename(p)[:-5]: cached_rows(os.path.basename(p)[:-5], AV)
            for p in glob.glob(f"{AV}/*.json")}
    return {t: v for t, v in rows.items() if v}


def _one(path):
    """Finnhub earnings rows, and (anchor gap, anchor-only change, whole-axis change) or None.
    Returns only small values: the snapshots do not fit in memory together."""
    from shortlist.backtest.earnings_history import earnings_asof
    from shortlist.data.bridge import snapshot_to_metrics
    from shortlist.data.models import TickerSnapshot
    from shortlist.scoring import sue_score

    with gzip.open(path) as f:
        d = json.load(f)
    fh = ((d.get("raw") or {}).get("finnhub") or {}).get("earnings") or []
    rows = _AV.get(path.split("/")[-2])
    if not rows:
        return fh, None
    snap = TickerSnapshot.from_dict(d)
    m = snapshot_to_metrics(snap)
    live = sue_score(m, _BANDS)
    as_of = date.fromisoformat(snap.as_of[:10])
    past = sorted(x["reportedDate"] for x in rows
                  if x.get("reportedDate") and x["reportedDate"] <= as_of.isoformat())
    if live is None or not past:
        return fh, None
    true_days = (as_of - date.fromisoformat(past[-1])).days
    gap = (m.earnings_days_since_last_report or 0) - true_days
    m.earnings_days_since_last_report = true_days
    anchor_only = sue_score(m, _BANDS) - live
    whole = None
    if (e := earnings_asof(rows, as_of)) is not None:
        snap.earnings = e
        if (w := sue_score(snapshot_to_metrics(snap), _BANDS)) is not None:
            whole = w - live
    return fh, (gap, anchor_only, whole)


def _close(a, b, rel=0.02):
    return abs(a - b) <= rel * max(abs(a), 0.05)


def _spearman(x, y):
    def ranks(v):
        r = [0] * len(v)
        for k, i in enumerate(sorted(range(len(v)), key=v.__getitem__)):
            r[i] = k
        return r
    return st.correlation(ranks(x), ranks(y))


def _summary(name, values):
    mags = sorted(abs(v) for v in values)
    print(f"{name}: n {len(values)}, median {st.median(values):.2f}, mean |.| {st.mean(mags):.2f}, "
          f"p90 |.| {mags[int(0.9 * len(mags))]:.2f}, max |.| {mags[-1]:.2f}, "
          f"share |.| <= 5 {sum(m <= 5 for m in mags) / len(mags):.3f}")


def main():
    from shortlist.backtest.earnings_history import cached_rows, surprise_pct

    paths = sorted(glob.glob(f"{STORE}/*/*.json.gz"))
    with Pool(2, initializer=_init) as pool:
        results = pool.map(_one, paths, chunksize=20)
    av = _av_rows(cached_rows)
    print(f"snapshots {len(paths)}, Alpha Vantage histories {len(av)}")

    quarters = {}
    for fh, _ in results:
        for r in fh:
            if isinstance(r, dict) and r.get("period"):
                quarters[(r.get("symbol"), r["period"])] = r

    # 1. The sign for a negative estimate.
    neg = [r for r in quarters.values()
           if isinstance(r.get("estimate"), (int, float)) and r["estimate"] < 0
           and isinstance(r.get("actual"), (int, float))]
    print(f"\n1. Finnhub quarters {len(quarters)}, with a negative estimate {len(neg)}")
    for r in neg:
        a, e = r["actual"], r["estimate"]
        print(f"   {r['symbol']} {r['period']}: surprisePercent {r['surprisePercent']}, "
              f"(a-e)/|e| {(a - e) / abs(e) * 100:.4f}, (a-e)/e {(a - e) / e * 100:.4f}")

    # 2. Agreement on shared quarters.
    pairs = []
    for (sym, period), r in quarters.items():
        end = date.fromisoformat(period)
        match = [x for x in av.get(sym, []) if x.get("fiscalDateEnding")
                 and abs((date.fromisoformat(x["fiscalDateEnding"]) - end).days) <= 10]
        if (match and isinstance(r.get("surprisePercent"), (int, float))
                and (sa := surprise_pct(match[0])) is not None):
            pairs.append((sym, period, r, match[0], r["surprisePercent"], sa))
    diffs = [abs(f - a) for *_, f, a in pairs]
    signed = [(f, a) for *_, f, a in pairs if f and a]
    print(f"\n2. shared quarters {len(pairs)} on {len({p[0] for p in pairs})} names")
    print(f"   |surprise difference| median {st.median(diffs):.2f}, "
          f"p90 {sorted(diffs)[int(0.9 * len(diffs))]:.1f}, max {max(diffs):.0f} points")
    print(f"   same sign {sum((f > 0) == (a > 0) for f, a in signed)} of {len(signed)}, "
          f"Spearman {_spearman([p[4] for p in pairs], [p[5] for p in pairs]):.2f}")
    fields = Counter()
    for _, _, r, x, _, _ in pairs:
        try:
            ra, re_ = float(x["reportedEPS"]), float(x["estimatedEPS"])
        except (TypeError, ValueError, KeyError):
            continue
        if r.get("actual") is None or r.get("estimate") is None:
            continue
        fields["compared"] += 1
        fields["reported EPS differs > 2%"] += not _close(ra, r["actual"])
        fields["estimated EPS differs > 2%"] += not _close(re_, r["estimate"])
    print(f"   {dict(fields)}")
    for p in sorted(pairs, key=lambda p: -abs(p[4] - p[5]))[:5]:
        print(f"   largest: {p[0]} {p[1]} Finnhub {p[4]:.1f}% (eps {p[2].get('actual')}, est "
              f"{p[2].get('estimate')}), AV {p[5]:.1f}% (eps {p[3].get('reportedEPS')}, est "
              f"{p[3].get('estimatedEPS')})")

    # 3. The decay anchor, and the whole Alpha Vantage axis, on the 0-100 leg score.
    scored = [x for _, x in results if x is not None]
    gaps = [x[0] for x in scored]
    anchor_only = [x[1] for x in scored]
    whole = [x[2] for x in scored if x[2] is not None]
    print("\n3.")
    _summary("   anchor gap, days (live - true)", gaps)
    _summary("   leg score change, true anchor only", anchor_only)
    _summary("   leg score change, whole Alpha Vantage axis", whole)


if __name__ == "__main__":
    main()
