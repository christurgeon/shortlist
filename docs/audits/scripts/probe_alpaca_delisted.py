#!/usr/bin/env python3
"""Does Alpaca serve daily history for US names that no longer trade?

Three parts: known delistings (last bar against the known last day), a random sample of the
inactive exchange-listed assets, and the yearly count of merger and removal actions.
Evidence for `2026-12-24-alpaca-free-plan.md`. Read-only.
    uv run python docs/audits/scripts/probe_alpaca_delisted.py
"""
from __future__ import annotations

import random
from collections import Counter

from _alpaca import Alpaca

# ticker: (a date on which it still traded, what happened)
KNOWN = {
    "TWTR": ("2022-10-20", "cash deal"), "ATVI": ("2023-10-02", "cash deal"), "SIVB": ("2023-03-06", "bank failure"),
    "FRC": ("2023-04-20", "bank failure"), "SBNY": ("2023-03-06", "bank failure"), "BBBY": ("2023-04-20", "bankruptcy"),
    "RAD": ("2023-10-02", "bankruptcy"), "TUP": ("2024-09-10", "bankruptcy"), "SAVE": ("2024-11-08", "bankruptcy"),
    "BIG": ("2024-09-05", "bankruptcy"), "HTZ": ("2020-05-20", "bankruptcy, relisted"), "CHK": ("2020-06-20", "bankruptcy, relisted"),
    "JCP": ("2020-05-10", "bankruptcy"), "SHLD": ("2018-10-10", "bankruptcy"), "CELG": ("2019-11-15", "cash and stock"),
    "RTN": ("2020-04-01", "stock merger"), "XLNX": ("2022-02-10", "stock merger"), "PXD": ("2024-05-01", "stock merger"),
    "SPLK": ("2024-03-14", "cash deal"), "HES": ("2025-07-15", "stock merger"), "WBA": ("2025-08-25", "cash deal"),
    "MON": ("2018-06-05", "cash deal"), "TWX": ("2018-06-12", "cash and stock"), "YHOO": ("2017-06-14", "renamed, wound up"),
}


def main() -> None:
    a = Alpaca(per_minute=45)
    print("Part 1: known names, raw daily bars, `asof` = a date on which the name still traded")
    for t, (d, what) in KNOWN.items():
        try:
            b = a.bars([t], start="2016-01-01", end="2026-12-20", asof=d, adjustment="raw").get(t, [])
        except RuntimeError as e:
            print(f"  {t:5} {e}")
            continue
        msg = f"{len(b):5} bars {b[0]['t'][:10]} to {b[-1]['t'][:10]}, last close {b[-1]['c']}" if b else "no bars"
        jump = max(((y["c"] / x["c"], y["t"][:10]) for x, y in zip(b, b[1:], strict=False)), default=(0, ""))
        gap = max(((_days(x, y), y["t"][:10]) for x, y in zip(b, b[1:], strict=False)), default=(0, ""))
        print(f"  {t:5} {what:22} {msg}; largest one-day ratio {jump[0]:.2f} ({jump[1]}); longest gap {gap[0]}d ({gap[1]})")

    print("\nPart 2: random inactive exchange-listed assets")
    s, assets = a.get("/assets", base=a.trading, asset_class="us_equity", status="inactive")
    if s != 200:
        raise SystemExit(f"assets: HTTP {s} {assets}")
    pool = sorted({x["symbol"] for x in assets if x["exchange"] in ("NYSE", "NASDAQ", "AMEX") and x["symbol"].isalpha()})
    named = sum(bool(x.get("name")) for x in assets if x["symbol"] in set(pool))
    random.seed(7)
    pick = random.sample(pool, 150)
    got = {}
    for asof in ("-",):
        got = a.bars(pick, timeframe="1Month", start="2016-01-01", end="2026-12-20", asof=asof)
    print(f"  pool {len(pool)} alphabetic symbols ({named} with a name); sampled {len(pick)}; with bars {len(got)}")
    print("  last bar by year:", dict(sorted(Counter(v[-1]["t"][:4] for v in got.values()).items())))
    print("  no bars:", sorted(set(pick) - set(got))[:25])

    print("\nPart 3: actions that end a listing, by process year (US)")
    for y in range(2016, 2027):
        n: Counter = Counter()
        for page in a.pages("/v1/corporate-actions", "corporate_actions", start=f"{y}-01-01", end=f"{y}-12-31", limit=1000,
                            types="cash_merger,stock_merger,stock_and_cash_merger,worthless_removal"):
            n.update({k: len(v) for k, v in page.items()})
        print(f"  {y}: {dict(n)}")
    a.footer()


def _days(x: dict, y: dict) -> int:
    from datetime import date
    return (date.fromisoformat(y["t"][:10]) - date.fromisoformat(x["t"][:10])).days


if __name__ == "__main__":
    main()
