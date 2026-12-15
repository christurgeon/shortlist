"""The quarter key "YYYY-MM": the month in which a fiscal quarter ends, by the
`period_month` rule, so 52/53-week calendars keep one key."""
from __future__ import annotations

from datetime import date

from .._util import period_month
from . import rules


def quarter_key(end: date) -> str:
    y, m = period_month(end)
    return f"{y:04d}-{m:02d}"


def next_key(key: str) -> str:
    y, m = int(key[:4]), int(key[5:7]) + 3
    if m > 12:
        y, m = y + 1, m - 12
    return f"{y:04d}-{m:02d}"


def group_of(key: str) -> str:
    return f"{key[:4]}Q{(int(key[5:7]) - 1) // 3 + 1}"


def in_window(key: str) -> bool:
    return rules.FIRST_TARGET_MONTH <= key <= rules.LAST_TARGET_MONTH


def month_end(key: str) -> date:
    """The last calendar day of the key's month."""
    y, m = int(key[:4]), int(key[5:7])
    nxt = date(y + (m == 12), m % 12 + 1, 1)
    return date.fromordinal(nxt.toordinal() - 1)
