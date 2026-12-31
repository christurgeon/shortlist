"""Run `statement_gaps` over the annual filings that the edgartools cache already holds.

    uv run python docs/audits/scripts/probe_read_gaps.py OUT_DIR < tickers.txt

Offline: each network request fails, so a company without a complete cached filing is counted and
skipped. Saves the frames as OUT_DIR/<ticker>.pkl and the result as one line of OUT_DIR/gaps.jsonl.
A second run continues after the last company. A child process handles each 14 companies, because
edgartools does not give its memory back."""
from __future__ import annotations

import json
import os
import pickle
import subprocess
import sys
from pathlib import Path

import httpx

_BATCH = 14
_MIN_FREE_MB = 350


def _refuse(self, request):
    raise httpx.ConnectError("offline by design")


def _free_mb() -> int:
    line = next(x for x in Path("/proc/meminfo").read_text().splitlines() if x.startswith("MemAvailable"))
    return int(line.split()[1]) // 1024


def _child(folder: Path, tickers: list[str]) -> None:
    httpx.HTTPTransport.handle_request = _refuse  # type: ignore[method-assign]
    from edgar import httpclient, set_identity

    from shortlist.env import redact_secrets
    from shortlist.providers._edgar_facts import extract_financials
    from shortlist.providers._edgar_gaps import statement_gaps
    from shortlist.sectors import extract_sic
    for rules in httpclient.CACHE_RULES.values():       # accept an old cached answer
        for pattern in rules:
            rules[pattern] = True
    set_identity("offline probe@example.com")
    from edgar import Company
    for t in tickers:
        if _free_mb() < _MIN_FREE_MB:
            raise SystemExit("low memory")
        out: dict = {"ticker": t}
        try:
            company = Company(t)
            fin = company.get_financials()
            frames = [getattr(fin, m)().to_dataframe()
                      for m in ("income_statement", "cash_flow_statement", "balance_sheet")]
            ef = extract_financials(*frames, shares_diluted=None)
            gaps, checked = statement_gaps(ef, *frames)
            with open(folder / f"{t}.pkl", "wb") as fh:
                pickle.dump(frames, fh)
            out |= {"cik": company.cik, "sic": extract_sic(company), "period": ef.fiscal_period_end[:1],
                    "total_debt": ef.total_debt[:1], "checked": sorted(checked),
                    "gaps": [{"item": g.item, "reason": g.reason, "rows": g.rows} for g in gaps]}
        except Exception as e:
            out["error"] = f"{type(e).__name__}: {redact_secrets(e)}"[:200]
        with open(folder / "gaps.jsonl", "a") as fh:
            fh.write(json.dumps(out) + "\n")


def main(folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    done = folder / "gaps.jsonl"
    have = {json.loads(x)["ticker"] for x in done.read_text().splitlines()} if done.exists() else set()
    todo = [t for t in dict.fromkeys(sys.stdin.read().split()) if t not in have]
    for i in range(0, len(todo), _BATCH):
        subprocess.run([sys.executable, __file__, "--child", str(folder), *todo[i:i + _BATCH]],
                       env={**os.environ, "EDGAR_VERBOSE_EXCEPTIONS": "0"}, stderr=subprocess.DEVNULL, check=False)


if __name__ == "__main__":
    if sys.argv[1] == "--child":
        _child(Path(sys.argv[2]), sys.argv[3:])
    else:
        main(Path(sys.argv[1]))
