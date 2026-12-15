"""Build `src/shortlist/growth_base_rates.json`: what revenue growth did in the next fiscal
year, by company size and by growth in the current year.

    uv run python docs/audits/scripts/build_growth_base_rates.py

Input: the committed 10-K facts panel of the durability study. Banks, insurers and REITs are
left out with the production sector table. A firm that stopped reporting has no next year, so
the table covers survivors only, and the brief says so. A description of the past: nothing is
fitted and no signal is tested."""
import gzip
import json
from datetime import date
from pathlib import Path

from shortlist.config import load_config
from shortlist.durability import panel_rows
from shortlist.research.expectations import (
    GROWTH_EDGES,
    MASKED_BUCKETS,
    REVENUE_EDGES,
    growth_class,
    revenue_class,
)
from shortlist.sectors import resolve_bucket

ROOT = Path(__file__).resolve().parents[3]
RAW = ROOT / "docs/audits/raw-2026-10-04-durability"
TABLE = ROOT / "src/shortlist/growth_base_rates.json"
AS_OF = date(2026, 10, 1)


def _cell(values: list[float]) -> list:
    v = sorted(values)
    return [len(v), *(round(v[int(len(v) * p)], 4) for p in (0.1, 0.5, 0.9))]


def main() -> None:
    config = load_config(str(ROOT / "config.yaml"))
    sic = json.loads((RAW / "sic.json").read_text())
    cells: dict[str, list[float]] = {}
    growth: dict[str, list[float]] = {}
    years: list[int] = []
    with gzip.open(RAW / "companyfacts-10k.jsonl.gz", "rt") as f:
        for line in f:
            record = json.loads(line)
            if resolve_bucket(sic.get(str(record["cik"]).zfill(10)), config) in MASKED_BUCKETS:
                continue
            panel = panel_rows(record, AS_OF)
            for y in panel:
                r0, r1, r2 = (getattr(panel.get(y + i), "revenue", None) for i in (-1, 0, 1))
                if None in (r0, r1, r2) or r0 <= 0 or r1 < REVENUE_EDGES[0]:
                    continue
                size, now = revenue_class(r1), growth_class(r1 / r0 - 1)
                cells.setdefault(f"{size}|{now}", []).append(r2 / r1 - 1)
                growth.setdefault(str(now), []).append(r2 / r1 - 1)
                years.append(y)
    table = {"revenue_edges": REVENUE_EDGES, "growth_edges": GROWTH_EDGES,
             "years": [min(years), max(years)],
             "cells": {k: _cell(v) for k, v in sorted(cells.items())},
             "growth": {k: _cell(v) for k, v in sorted(growth.items())}}
    TABLE.write_text(json.dumps(table, indent=1) + "\n")
    print(len(years), "firm-years;", {k: v[0] for k, v in table["cells"].items()})


if __name__ == "__main__":
    main()
