"""Which SEC registrant to read for a ticker.

After a reorganisation, one ticker has two registrants: the old one keeps the annual history,
and the new one files everything since. edgartools' bundled ticker table can still name the
old one, while SEC's live table names the new one, which at first can be an empty shell. So
neither table is enough; the filings decide, separately for each form.
"""
from __future__ import annotations

import os
import sys
from typing import Any, Union


def _read_table() -> dict:
    """SEC's live ticker table (day-cached), or {} without SEC_IDENTITY or on failure."""
    from .cik_tickers import load_raw_company_tickers

    identity = os.environ.get("SEC_IDENTITY", "")
    return load_raw_company_tickers(identity) if identity else {}


_table = _read_table             # the seam that tests replace


def registrants(ticker: str) -> list[Any]:
    """The edgartools `Company` for `ticker`, then the one SEC's live table names if it is
    another registrant. Raises only what `Company(ticker)` raises."""
    from edgar import Company  # lazy: optional [edgar] extra

    first = Company(ticker)
    try:
        symbol = ticker.upper().replace(".", "-")
        listed = next((int(r["cik_str"]) for r in _table().values()
                       if str(r["ticker"]).upper() == symbol), None)
        return [first] if listed is None or listed == int(first.cik) else [first, Company(listed)]
    except Exception as e:
        _log(ticker, e)
        return [first]


def company_for(ticker: str, form: Union[str, list[str]]) -> Any:
    """The registrant with the newest filing of `form`; the first one when that is not clear.
    A ticker with one registrant makes no request here."""
    found = registrants(ticker)
    if len(found) == 1:
        return found[0]
    try:
        newest = [str(getattr(c.get_filings(form=form).latest(1), "filing_date", "") or "")
                  for c in found]
    except Exception as e:
        _log(ticker, e)
        return found[0]
    return found[1] if newest[1] > newest[0] else found[0]


def _log(ticker: str, e: Exception) -> None:
    from ..env import redact_secrets

    print(f"edgar: second registrant of {ticker} not read: {type(e).__name__}: "
          f"{redact_secrets(e)}", file=sys.stderr)
