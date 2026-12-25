"""The one pre-registered run of docs/audits/2026-12-25-value-pe-prereg.md: does the value score rank
stocks better with the EPS of the last 12 months? Run from the repo root with warm caches:

    uv run python docs/audits/scripts/probe_value_pe_returns.py largecap 2026-12-24 > largecap.json

It stops before any paired number if the current value IC does not reproduce the 2026-12-16 table.
"""
import asyncio
import json
import sys
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path

from probe_composite_weights import VARIANTS, CompositeSource, _blend, _floored_ic, _stats
from probe_value_pe import both_metrics, quarterly_rows

from shortlist import scoring
from shortlist.backtest.cli import _grid_start, _load_companyfacts, _load_histories
from shortlist.backtest.engine import fwd_return, observation_grid
from shortlist.backtest.signals import Observation
from shortlist.backtest.universe import load_universe
from shortlist.backtest.xbrl import cik_for, read_companyfacts_cache
from shortlist.config import load_config
from shortlist.env import load_env

HORIZONS = (1, 3, 6, 12)
_CHECK_TOL = 0.005
_REFERENCE = Path(__file__).parent.parent / "raw-2026-12-16-value"


class _Fundamentals:
    """The four fundamental axes on the current definition; keeps the 12-month value beside them."""

    def __init__(self, facts, rows, hist, t):
        self.args, self.t, self.value_12m = (facts, rows, hist), t, None

    def observe(self, ticker, as_of):
        self.value_12m = None
        got = both_metrics(*self.args, ticker, as_of)
        if got is None:
            return None
        base, new, _ = got
        self.value_12m = scoring.value_score(new, self.t)
        sig = {"quality": scoring.quality_score(base, self.t), "moat": scoring.moat_score(base, self.t),
               "growth": scoring.growth_score(base, self.t), "value": scoring.value_score(base, self.t)}
        sig = {k: v for k, v in sig.items() if v is not None}
        return Observation(as_of, ticker, sig) if sig else None


def main():
    load_env()
    universe, today = sys.argv[1], sys.argv[2]
    tickers = load_universe(universe)
    t = load_config("config.yaml", required_keys=("thresholds",))["thresholds"]
    hists, spy = asyncio.run(_load_histories(tickers, ".cache/yahoo", today))
    hists = {k: v for k, v in hists.items() if v.dates}
    _, idx = asyncio.run(_load_companyfacts(tickers, ".cache/sec_xbrl", today[:7]))
    start, end = _grid_start(min(min(h.dates) for h in hists.values())), date.fromisoformat(today)
    grids = {h: observation_grid(start, end, h) for h in HORIZONS}
    weights = VARIANTS["no_risk"]
    current, paired = defaultdict(list), defaultdict(list)
    one_sided = Counter()
    for tk in sorted(hists):
        facts = read_companyfacts_cache(cik_for(tk, idx), cache_dir=".cache/sec_xbrl", month=today[:7])
        if facts is None:
            continue
        fund = _Fundamentals(facts, quarterly_rows(facts), hists[tk], t)
        src, seen = CompositeSource(fund, hists, spy, t), {}
        for h in HORIZONS:
            for d in grids[h]:
                if d not in seen:
                    obs = src.observe(tk, d)
                    seen[d] = (obs.signals if obs else None, fund.value_12m)
                sig, v12 = seen[d]
                if not sig:
                    continue
                fr = fwd_return(hists[tk], spy, d, h, "excess")
                if fr is None:
                    continue
                v = sig.get("value")
                if v is not None:
                    current[h].append((d, tk, v, fr))
                if h == 1 and (v is None) != (v12 is None):
                    one_sided["only_current" if v12 is None else "only_12m"] += 1
                if v is not None and v12 is not None:
                    paired[h, "value", "old"].append((d, tk, v, fr))
                    paired[h, "value", "new"].append((d, tk, v12, fr))
                axes = {k: x for k, x in sig.items() if k in weights and k != "value"}
                old = _blend(sig, weights)
                new = _blend(axes if v12 is None else {**axes, "value": v12}, weights)
                if old is not None and new is not None:
                    paired[h, "composite", "old"].append((d, tk, old, fr))
                    paired[h, "composite", "new"].append((d, tk, new, fr))
    ref = json.loads((_REFERENCE / f"{universe}.json").read_text())["xs_ic"]
    check = {}
    for h in (1, 3, 6):
        got = _stats(list(_floored_ic(current[h]).values()))
        check[f"h{h}"] = {"now": got, "reference": ref[f"h{h} value"],
                          "ok": abs(got["mean"] - ref[f"h{h} value"]["mean"]) <= _CHECK_TOL}
    out = {"universe": universe, "names": len(hists), "price_asof": today, "check_1": check,
           "check_3_observations_with_one_score_h1": dict(one_sided)}
    if not all(c["ok"] for c in check.values()):
        out["stopped"] = "check 1 failed"
        print(json.dumps(out, indent=1))
        return 1
    for name in ("value", "composite"):
        for h in HORIZONS:
            a, b = (_floored_ic(paired[h, name, k]) for k in ("old", "new"))
            days = sorted(set(a) & set(b))
            out[f"h{h} {name}"] = {"old": _stats([a[d] for d in days]), "new": _stats([b[d] for d in days]),
                                   "new - old": _stats([b[d] - a[d] for d in days])}
    print(json.dumps(out, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
