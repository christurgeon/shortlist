"""How much a saved number changed. A change is computed when it is read, and never stored."""
from __future__ import annotations

import calendar
from datetime import date, timedelta
from typing import NamedTuple, Optional

# Longer than a holiday weekend and shorter than a month, so a missing month gives no comparison.
_MAX_GAP = timedelta(days=10)


class Reading(NamedTuple):
    period: date
    now: float
    month_ago: Optional[float]      # None when no value is near that date
    year_ago: Optional[float]


def _before(day: date, months: int) -> date:
    year, month = divmod(day.year * 12 + day.month - 1 - months, 12)
    return date(year, month + 1, min(day.day, calendar.monthrange(year, month + 1)[1]))


def latest(values: dict[str, float]) -> Optional[Reading]:
    """The newest value of `store.load`, and the values one month and one year before its date."""
    if not values:
        return None
    period = max(values)

    def ago(months: int) -> Optional[float]:
        target = _before(date.fromisoformat(period), months)
        near = max((p for p in values if p <= target.isoformat()), default=None)
        if near is None or target - date.fromisoformat(near) > _MAX_GAP:
            return None
        return values[near]
    return Reading(date.fromisoformat(period), values[period], ago(1), ago(12))
