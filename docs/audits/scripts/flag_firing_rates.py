"""Print how often each advisory flag fires on the snapshot store. Offline: no network.

Scores the latest snapshot of every ticker in the store with the current config.yaml.
Used by the dated threshold checks in TODO.md §6. `risk_off_regime` never fires here,
because replay passes no macro overlay.

    uv run python docs/audits/scripts/flag_firing_rates.py [--store DIR] [--day YYYY-MM-DD]
"""
from __future__ import annotations

import argparse
from collections import Counter
from pathlib import Path

from shortlist.config import load_config
from shortlist.data.bridge import snapshot_to_metrics
from shortlist.data.models import TickerSnapshot
from shortlist.data.store import load
from shortlist.scoring import KNOWN_FLAGS, score

DEFAULT_STORE = "/opt/shortlist/state/snapshots"
REPO = Path(__file__).resolve().parents[3]


def firing_rates(store: str | Path, config: dict, day: str | None = None
                 ) -> tuple[int, Counter, dict[str, list[str]]]:
    """Return (tickers scored, fire count per flag, tickers per flag).

    A ticker without a snapshot (for `day`, or at all) is skipped, not counted.
    """
    counts: Counter = Counter()
    names: dict[str, list[str]] = {}
    scored = 0
    for tdir in sorted(p for p in Path(store).iterdir() if p.is_dir()):
        try:
            raw = load(tdir.name, store, day=day)
        except (FileNotFoundError, OSError):
            continue
        card = score(snapshot_to_metrics(TickerSnapshot.from_dict(raw)), config)
        scored += 1
        for flag in card.flags:
            counts[flag] += 1
            names.setdefault(flag, []).append(tdir.name)
    return scored, counts, names


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--store", default=DEFAULT_STORE)
    ap.add_argument("--config", default=str(REPO / "config.yaml"))
    ap.add_argument("--day", default=None, help="score this capture day, not the latest")
    args = ap.parse_args(argv)

    n, counts, names = firing_rates(args.store, load_config(args.config), args.day)
    if n == 0:
        print(f"no snapshots under {args.store}")
        return 1
    print(f"{n} tickers scored from {args.store}")
    for flag in sorted(KNOWN_FLAGS, key=lambda f: (-counts[f], f)):
        who = ",".join(names.get(flag, [])[:8])
        more = " ..." if len(names.get(flag, [])) > 8 else ""
        print(f"{flag:24} {counts[flag]:3}/{n} {100 * counts[flag] / n:5.1f}%  {who}{more}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
