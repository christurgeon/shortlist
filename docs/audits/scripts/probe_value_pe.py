"""Point-in-time 12-month diluted EPS from SEC companyfacts, and how it changes the value score.

Evidence for docs/audits/2026-12-25-value-pe-prereg.md. Computes no forward return. Run from the
repo root with warm Yahoo and companyfacts caches:

    uv run python docs/audits/scripts/probe_value_pe.py largecap 2026-12-24
"""
import asyncio
import json
import sys
from collections import Counter
from datetime import date, timedelta
from statistics import mean, median

from shortlist import scoring
from shortlist.backtest.cli import _grid_start, _load_companyfacts, _load_histories
from shortlist.backtest.engine import observation_grid
from shortlist.backtest.metrics import spearman_ic
from shortlist.backtest.universe import load_universe
from shortlist.backtest.xbrl import cik_for, read_companyfacts_cache
from shortlist.config import load_config
from shortlist.env import load_env
from shortlist.providers._xbrl_facts import extract_panel, panel_to_metrics

_TOL = 10            # days: 52/53-week years move a period boundary
_QUARTERLY = {"10-Q", "10-Q/A"}


def quarterly_rows(facts):
    """Diluted-EPS rows of the 10-Qs as (start, end, filed, value, accession)."""
    node = facts.get("facts", {}).get("us-gaap", {}).get("EarningsPerShareDiluted", {})
    out = []
    for f in node.get("units", {}).get("USD/shares", []):
        if f.get("form") not in _QUARTERLY:
            continue
        try:
            out.append((date.fromisoformat(f["start"]), date.fromisoformat(f["end"]),
                        date.fromisoformat(f["filed"]), float(f["val"]), f.get("accn")))
        except (KeyError, TypeError, ValueError):
            continue
    return out


def _near(a, b):
    return abs((a - b).days) <= _TOL


def ttm_eps(panel, rows, split_ratio):
    """(eps, basis date, status). Last fiscal year + this year to date - the same period of last
    year, from filings public at `panel.as_of`. The EPS is on the share basis of the basis date.
    Status: "year" = no later 10-Q, "ttm", "no_prior" = the earlier period is missing."""
    if not panel.diluted_eps:
        return None, None, "no_eps"
    fy_iso = max(panel.diluted_eps)
    fy_end, fy, filed = date.fromisoformat(fy_iso), panel.diluted_eps[fy_iso], panel.eps_filed[fy_iso]
    known = [r for r in rows if r[2] <= panel.as_of and r[1] <= panel.as_of]
    now = [r for r in known if r[1] > fy_end and _near(r[0], fy_end + timedelta(days=1))
           and (r[1] - r[0]).days <= 300]
    if not now:
        return fy, filed, "year"
    cur = max(now, key=lambda r: (r[1], r[2]))
    prior = [r for r in known if _near(r[0], cur[0] - timedelta(days=365))
             and _near(r[1], cur[1] - timedelta(days=365))]
    if not prior:
        return fy, filed, "no_prior"
    old = max(prior, key=lambda r: (r[4] == cur[4], r[2]))
    basis = cur[2]
    return (fy / split_ratio(filed, basis) + cur[3] - old[3] / split_ratio(old[2], basis),
            basis, "ttm")


def both_metrics(facts, rows, hist, ticker, as_of):
    """(metrics on the last fiscal year, metrics on the last 12 months, status) or None."""
    panel = extract_panel(facts, as_of)
    if not panel.revenue:
        return None
    price = hist.nominal_close_asof(as_of)

    def build():
        return panel_to_metrics(panel, ticker=ticker, sic=None, price=price,
                                price_at=hist.nominal_price_on, split_ratio=hist.split_ratio)
    base, new = build(), build()
    eps, basis, status = ttm_eps(panel, rows, hist.split_ratio)
    if status == "ttm" and price:
        new.pe_ttm = price * hist.split_ratio(basis, as_of) / eps if eps else None
    return base, new, status


def main():
    load_env()
    universe, today = sys.argv[1], sys.argv[2]
    tickers = load_universe(universe)
    t = load_config("config.yaml", required_keys=("thresholds",))["thresholds"]
    hists, _ = asyncio.run(_load_histories(tickers, ".cache/yahoo", today))
    hists = {k: v for k, v in hists.items() if v.dates}
    _, idx = asyncio.run(_load_companyfacts(tickers, ".cache/sec_xbrl", today[:7]))
    start = _grid_start(min(min(h.dates) for h in hists.values()))
    grid = observation_grid(start, date.fromisoformat(today), 3)
    status, years, moves, legs, pairs = Counter(), {}, [], Counter(), {}
    for tk in sorted(hists):
        facts = read_companyfacts_cache(cik_for(tk, idx), cache_dir=".cache/sec_xbrl", month=today[:7])
        if facts is None:
            status["no_facts"] += 1
            continue
        rows = quarterly_rows(facts)
        for d in grid:
            got = both_metrics(facts, rows, hists[tk], tk, d)
            if got is None or got[0].price is None:
                continue
            base, new, st = got
            status[st] += 1
            years.setdefault(d.year, Counter())[st] += 1
            if base.pe_ttm and new.pe_ttm and base.pe_ttm > 0 and st == "ttm":
                moves.append(abs(base.pe_ttm / new.pe_ttm - 1))
            a, b = base.pe_vs_history(), new.pe_vs_history()
            legs[(a is not None, b is not None)] += 1
            va, vb = scoring.value_score(base, t), scoring.value_score(new, t)
            if va is not None and vb is not None:
                pairs.setdefault(d, []).append((va, vb))
    rho = [spearman_ic([p[0] for p in v], [p[1] for p in v]) for v in pairs.values() if len(v) >= 30]
    flat = [p for v in pairs.values() for p in v]
    print(json.dumps({
        "universe": universe, "names": len(hists), "grid": [str(grid[0]), str(grid[-1]), len(grid)],
        "status": dict(status), "by_year": {y: dict(c) for y, c in sorted(years.items())},
        "pe_change_median": round(median(moves), 3), "pe_change_over_25pct": round(mean(m > .25 for m in moves), 3),
        "leg_present_base_new": {str(k): v for k, v in legs.items()},
        "value_rank_corr_mean": round(mean(rho), 4), "dates_with_30_names": len(rho),
        "names_per_date": round(mean(len(v) for v in pairs.values() if len(v) >= 30), 1),
        "value_moves_10_points": round(mean(abs(a - b) >= 10 for a, b in flat), 3)}, indent=1))


if __name__ == "__main__":
    main()
