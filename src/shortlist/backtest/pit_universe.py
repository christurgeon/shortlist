"""Rules for the point-in-time price universe: membership, segments and exits.

Every limit is fixed by `docs/audits/2026-12-24-pit-price-universe-prereg.md`. Do not tune one.
Pure functions. Dates are ordinals (`date.toordinal`) to keep the arrays small.
"""
from __future__ import annotations

import re
from bisect import bisect_left, bisect_right
from dataclasses import dataclass
from datetime import date
from typing import Iterable, Optional, Sequence

from ..data.sources.yahoo_prices import _yh_annualized_vol
from .prices import _MAX_DAILY_GAIN

DATA_START, DATA_END = date(2016, 1, 4), date(2026, 11, 30)
GRID_START, LAST_EXIT_TARGET = date(2017, 9, 1), date(2026, 10, 30)
HORIZONS = (1, 3, 6)
LOSSES = (0.0, 0.30, 1.0)
HEADLINE_LOSS = 0.30
MIN_PRICE, MIN_DOLLAR_VOLUME = 5.0, 2e6
MIN_CLOSES, MIN_VOL = 200, 0.05
LARGE_N = 500
GAP_DAYS = 20
EXIT_TOL_DAYS = 5
MERGER_DAYS = 30
DISTRESS_RATIO, DISTRESS_WINDOW = 0.5, 252

_PLAIN = re.compile(r"[A-Z]{1,5}")
_CLASS = re.compile(r"([A-Z]{1,4})[-./]([A-C])")
_RENAMED = {"BRKA": "BRK.A", "BRKB": "BRK.B"}

_TITLE_1 = re.compile(
    r"\b(acquisitions?|blank check|spac|etf|etfs|etn|fund|funds|ishares|spdr|proshares|index)\b",
    re.IGNORECASE)
_TITLE_2 = re.compile(
    r"\b(qqq|grayscale|currencyshares|sprott physical|merk gold trust|hedosophia|tontine|"
    r"merger (corp|co)|(churchill|warburg pincus|perception|motive) capital corp|"
    r"(gores|landcadia) (holdings|metropoulos|technology|guggenheim)|reinvent technology|"
    r"growth opportunit(y|ies) corp|partnering corp|"
    r"(blackrock|invesco|nuveen|eaton vance|putnam|mfs|dws|pimco|western asset|gabelli|gamco|"
    r"guggenheim|calamos|angel oak|pioneer|allspring|wells fargo)\b.*\btrust)\b",
    re.IGNORECASE)

# Issuers whose notes trade more than the stock, and issuers of notes only.
FIXED_TICKER = {19617: "JPM", 927971: "BMO", 1159510: "CS", 948046: "DB", 1159508: "DB"}
NOTE_ISSUERS = frozenset({312070, 1053092, 1114446})


def alpaca_symbol(raw: object) -> Optional[str]:
    """The Alpaca symbol of an SEC ticker, or None for a form outside rule 1."""
    s = str(raw or "").strip().upper()
    if s in _RENAMED:
        return _RENAMED[s]
    if _PLAIN.fullmatch(s):
        return s
    m = _CLASS.fullmatch(s)
    return f"{m[1]}.{m[2]}" if m else None


def title_excluded(title: object) -> bool:
    s = str(title or "")
    return bool(_TITLE_1.search(s) or _TITLE_2.search(s))


@dataclass(frozen=True)
class Candidate:
    """A security that passes rules 1 to 5 at one grid date."""
    cik: int
    symbol: str
    dollar_volume: float


def select_members(cands: Iterable[Candidate]) -> list[tuple[Candidate, str]]:
    """Rule 6 and the two groups: [(candidate, "large" or "small")], most traded first."""
    best: dict[int, Candidate] = {}
    for c in cands:
        if c.cik in NOTE_ISSUERS or FIXED_TICKER.get(c.cik, c.symbol) != c.symbol:
            continue
        old = best.get(c.cik)
        if old is None or (-c.dollar_volume, c.symbol) < (-old.dollar_volume, old.symbol):
            best[c.cik] = c
    by_symbol: dict[str, Candidate] = {}
    for cik in sorted(best):
        by_symbol.setdefault(best[cik].symbol, best[cik])
    ranked = sorted(by_symbol.values(), key=lambda c: (-c.dollar_volume, c.symbol))
    return [(c, "large" if i < LARGE_N else "small") for i, c in enumerate(ranked)]


@dataclass
class Series:
    """Bars with volume, oldest first. `days` are ordinals."""
    days: Sequence[int]
    closes: Sequence[float]

    def index_on(self, day: int) -> Optional[int]:
        i = bisect_left(self.days, day)
        return i if i < len(self.days) and self.days[i] == day else None


def drop_untraded(days: Sequence[int], closes: Sequence[float],
                  volumes: Sequence[float]) -> Series:
    keep = [i for i, v in enumerate(volumes) if v > 0 and closes[i] > 0]
    return Series([days[i] for i in keep], [closes[i] for i in keep])


def segments(s: Series, spy_days: Sequence[int]) -> list[tuple[int, int]]:
    """[(first, last)] index pairs. A gap is the count of SPY days with no bar between two bars."""
    if not s.days:
        return []
    out, first = [], 0
    for i in range(1, len(s.days)):
        missing = bisect_left(spy_days, s.days[i]) - bisect_right(spy_days, s.days[i - 1])
        if missing >= GAP_DAYS:
            out.append((first, i - 1))
            first = i
    out.append((first, len(s.days) - 1))
    return out


def segment_at(s: Series, segs: list[tuple[int, int]], day: int) -> Optional[tuple[int, int, int]]:
    """(first, index of `day`, last) of the segment with a bar on `day`, or None."""
    i = s.index_on(day)
    if i is None:
        return None
    return next((a, i, b) for a, b in segs if a <= i <= b)


def passes_history(closes: Sequence[float]) -> tuple[bool, bool]:
    """(rule 4 closes, rule 5 volatility) for the segment closes through C."""
    enough = len(closes) >= MIN_CLOSES
    vol = _yh_annualized_vol(list(closes)) if enough else None
    return enough, vol is not None and vol >= MIN_VOL


@dataclass(frozen=True)
class Exit:
    """One forward window. `ratio` is exit close / start close, before a loss or the SPY carry."""
    ratio: float
    day: int
    stopped: bool
    distress: bool
    merger: bool
    broken_day: Optional[int]     # the day of a gain at the 5x guard: the window is removed


def find_exit(s: Series, i0: int, last: int, exit_day: int, merger_days: Sequence[int],
              first: int = 0) -> Exit:
    """The exit of a window from bar `i0` to `exit_day`, inside the segment [first, last]."""
    stopped = s.days[last] < exit_day
    i1 = last if stopped else bisect_right(s.days, exit_day) - 1
    broken = next((s.days[k] for k in range(i0 + 1, i1 + 1)
                   if s.closes[k] / s.closes[k - 1] >= _MAX_DAILY_GAIN), None)
    merger = stopped and any(abs(d - s.days[last]) <= MERGER_DAYS for d in merger_days)
    distress = False
    if stopped and not merger:
        window = s.closes[max(first, last - DISTRESS_WINDOW + 1): last + 1]
        distress = s.closes[last] <= DISTRESS_RATIO * max(window)
    return Exit(s.closes[i1] / s.closes[i0], s.days[i1], stopped, distress, merger, broken)


def excess_return(x: Exit, loss: float, spy_c: float, spy_l: float, spy_e: float) -> float:
    """Excess over SPY from C to E. A stopped name earns SPY from its last bar to E."""
    r = x.ratio - 1.0
    if x.stopped:
        r = x.ratio * (1.0 - (loss if x.distress else 0.0)) * (spy_e / spy_l) - 1.0
    return r - (spy_e / spy_c - 1.0)
