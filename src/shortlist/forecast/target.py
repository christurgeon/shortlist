"""The target quarter of a panel name and whether it may be forecast today.

A quarter is reported when a 10-Q or 10-K covers it, or when an item 2.02 8-K was filed after
it ended. The target is the quarter after the last periodic filing. A forecast waits while the
next quarter is reported by 8-K only, and for `MIN_DAYS_AFTER_RELEASE` after the latest
release, so analysts can revise consensus before it is frozen."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Any, Callable, Optional

from ..env import redact_secrets
from . import rules
from .quarter import month_end, next_key, quarter_key

PERIODIC = ("10-Q", "10-K")
FORMS = [*PERIODIC, "8-K"]


@dataclass(frozen=True)
class Filing:
    form: str
    filed: date
    period: Optional[date]
    accession: str
    items: tuple[str, ...]
    obj: Any = None


@dataclass(frozen=True)
class Target:
    ticker: str
    key: str
    last_key: str
    periodic: Filing
    release: Filing


def _day(v: Any) -> Optional[date]:
    try:
        return date.fromisoformat(str(v)[:10]) if v else None
    except ValueError:
        return None


def _rows(company: Any, full: bool) -> list[Filing]:
    out = []
    for f in company.get_filings(form=FORMS, amendments=False, trigger_full_load=full):
        filed = _day(getattr(f, "filing_date", None))
        if filed is None or str(getattr(f, "form", "")) not in FORMS:
            continue
        items = tuple(i.strip() for i in str(getattr(f, "items", "") or "").split(",") if i.strip())
        out.append(Filing(str(f.form), filed, _day(getattr(f, "report_date", None)),
                          str(getattr(f, "accession_no", "")), items, f))
    return out


def edgar_index(ticker: str) -> list[Filing]:
    """The 10-Q, 10-K and 8-K rows of every registrant of `ticker`, read from the filing
    index (no document download). The full history loads only when the recent rows hold no
    periodic filing."""
    from ..edgar.registrant import registrants

    companies = registrants(ticker)
    rows = [r for c in companies for r in _rows(c, full=False)]
    if not any(r.form in PERIODIC for r in rows):
        rows = [r for c in companies for r in _rows(c, full=True)]
    return rows


def target_for(ticker: str, today: date, *,
               index: Callable[[str], list[Filing]]) -> tuple[Optional[Target], str]:
    """(target, "") when a forecast may be made today, else (None, reason). Never raises."""
    try:
        rows = index(ticker)
    except Exception as e:  # noqa: BLE001 — a dead index is a skip reason
        return None, redact_secrets(f"index failed: {type(e).__name__}: {e}")[:300]
    periodic = [r for r in rows if r.form in PERIODIC and r.period]
    if not periodic:
        return None, "no 10-Q or 10-K"
    last = max(periodic, key=lambda r: (r.period, r.filed))
    last_key = quarter_key(last.period)
    key = next_key(last_key)
    releases = sorted((r for r in rows if r.form == "8-K" and "2.02" in r.items),
                      key=lambda r: r.filed)
    if releases and releases[-1].filed > month_end(key):
        return None, f"waiting for the periodic filing of {key}"
    if not releases or (today - releases[-1].filed).days > rules.MAX_RELEASE_AGE_DAYS:
        return None, "no recent item 2.02 8-K"
    release = releases[-1]
    if (today - release.filed).days < rules.MIN_DAYS_AFTER_RELEASE:
        return None, f"release too recent ({release.filed.isoformat()})"
    return Target(ticker, key, last_key, last, release), ""
