"""Compare the single-row capex pick with `capex_series` on real 10-K / 20-F cash-flow statements.

    uv run python docs/audits/scripts/probe_capex_rows.py DIR TICKER [TICKER ...]

Saves each statement as DIR/<ticker>.pkl (about one second and one SEC request set each; a second
run reads the files), then prints every company whose newest year differs, and the counts."""
from __future__ import annotations

import os
import sys
from collections import Counter
from pathlib import Path

import pandas as pd

from shortlist.env import load_env, redact_secrets
from shortlist.providers import _edgar_facts as facts
from shortlist.providers._edgar_capex import capex_series


def statement(ticker: str, folder: Path) -> pd.DataFrame | None:
    path = folder / f"{ticker}.pkl"
    if not path.exists():
        from shortlist.edgar.registrant import company_for
        try:
            financials = company_for(ticker, "10-K").get_financials()
            financials.cash_flow_statement().to_dataframe().to_pickle(path)
        except Exception as e:
            print(f"{ticker}: {type(e).__name__} {redact_secrets(e)}"[:160], file=sys.stderr)
            return None
    return pd.read_pickle(path)


def main(folder: Path, tickers: list[str]) -> None:
    from edgar import set_identity
    load_env()
    set_identity(os.environ["SEC_IDENTITY"])
    folder.mkdir(parents=True, exist_ok=True)
    counts: Counter = Counter()
    for t in tickers:
        df = statement(t, folder)
        cols = facts._fy_columns(df) if df is not None else []
        ocf = facts._series(facts._row_by_concept_or_bucket(
            df, facts._OPERATING_CASH_FLOW_CONCEPTS, "NetCashFromOperatingActivities", cols), cols) if cols else []
        if not ocf:
            counts["no statement or operating cash flow"] += 1
            continue
        row = facts._row_capex(df)
        old = facts._series(row, cols)
        old = [] if any(v > 0 for v in old) else old
        new, reason = capex_series(df, cols, ocf, row)
        a, b = old[0] if old else None, new[0] if new else None
        kind = ("same" if a == b or (a is not None and b is not None and abs(a - b) <= 0.005 * abs(a) + 1e4)
                else "gained" if a is None else "lost" if b is None else "changed")
        counts[kind] += 1
        if kind != "same":
            print(f"{t:6} {kind:8} {a} -> {b}  ocf={ocf[0]}  {reason or ''}"[:300])
    print(dict(counts))


if __name__ == "__main__":
    main(Path(sys.argv[1]), sys.argv[2:])
