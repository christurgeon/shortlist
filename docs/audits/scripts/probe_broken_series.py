"""Broken-series probe: the largest one-day adjusted-close gains and drops in a backtest
universe. Evidence for docs/audits/2026-12-23-backtest-broken-series.md.

    uv run python docs/audits/scripts/probe_broken_series.py smallmid
    uv run python docs/audits/scripts/probe_broken_series.py largecap
"""
import asyncio
import sys
from datetime import date

from shortlist.backtest.cli import _load_histories
from shortlist.backtest.universe import load_universe


def main(universe: str, cache_dir: str = ".cache/yahoo") -> None:
    hists, _ = asyncio.run(_load_histories(load_universe(universe), cache_dir,
                                           date.today().isoformat()))
    moves = []
    for tk, h in hists.items():
        c = h.closes
        moves += [(c[k] / c[k - 1], tk, h.dates[k].isoformat())
                  for k in range(1, len(c)) if c[k - 1] > 0]
    moves.sort()
    print("largest one-day gains:", [(round(r, 2), t, d) for r, t, d in moves[::-1][:8]])
    print("largest one-day drops:", [(round(r, 3), t, d) for r, t, d in moves[:5]])


if __name__ == "__main__":
    main(*sys.argv[1:])
