"""The free cash flow (FCF) growth that today's price needs, for the research brief.

Two-stage model: FCF grows at one constant rate for `years`, then at `terminal_growth`
forever. The trade plan (research/trade_plan.py) uses the same present value. NOT a scored
signal; never feeds the composite or rank.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from statistics import fmean, median
from typing import Any, Optional, Sequence

from .._util import is_finite_number
from .abstain import log_abstain

# The solver's range. Outside it the text names the limit, never a rate.
MIN_GROWTH, MAX_GROWTH = -0.50, 1.00


@dataclass(frozen=True)
class Terms:
    """The model's assumptions, from `research.reverse_dcf`."""
    disc: float                    # the main yearly return
    second_disc: Optional[float]   # the second yearly return; None when it is not usable
    years: int
    terminal: float


@dataclass(frozen=True)
class FcfBase:
    amount: float                  # median of the newest positive years, or a mean when `losses`
    n_years: int                   # how many years are in `amount`
    latest: float                  # newest finite FCF; can be negative
    above_base: bool               # latest > run_rate_flag_ratio x amount
    below_base: bool               # amount > run_rate_flag_ratio x latest
    losses: int = 0                # years without positive FCF in the mean; 0 for a median
    years: tuple[str, ...] = ()    # labels of the years in `amount`, newest first, when known
    middle: str = ""               # label of the one year that is the median, when known

    @property
    def use_latest(self) -> bool:
        """The latest FCF is far from the median, and a growth rate can start from it. Never
        with a loss year: the latest year can then be the peak that the mean must correct."""
        return self.latest > 0 and not self.losses and (self.above_base or self.below_base)

    @property
    def run_rate(self) -> Optional[float]:
        """The FCF that growth starts from: `latest` with `use_latest`, else `amount`. None when
        the latest FCF is not positive, because the median would then hide the fall, and when
        the mean is not positive."""
        if self.latest <= 0 or self.amount <= 0:
            return None
        return self.latest if self.use_latest else self.amount


@dataclass(frozen=True)
class ImpliedGrowth:
    """Rates are yearly fractions for `terms.years`, or -inf / +inf below / above the solver's
    range. Print them with `rate_text` only."""
    rate: float                          # on base.amount, at terms.disc
    second_rate: Optional[float]         # same, at terms.second_disc
    latest_rate: Optional[float]         # on the latest FCF; None unless base.use_latest
    latest_second_rate: Optional[float]
    base: FcfBase
    terms: Terms


def terms(cfg: Optional[dict]) -> Optional[Terms]:
    """The configured assumptions. None when the block is off or not usable: the discount rate
    must be above the terminal growth, or the present value has no limit."""
    if not cfg or not cfg.get("enabled", False):
        return None
    disc, terminal = cfg.get("discount_rate", 0.10), cfg.get("terminal_growth", 0.03)
    second, years = cfg.get("second_discount_rate", 0.08), cfg.get("years", 10)
    if not (is_finite_number(disc) and is_finite_number(terminal) and is_finite_number(years)
            and disc > terminal > -1 and years >= 1):
        log_abstain("reverse_dcf is off", "config",
                    ValueError("discount_rate must be above terminal_growth, and years at least 1"))
        return None
    if not (is_finite_number(second) and second > terminal):
        if second is not None:
            log_abstain("the second reverse_dcf rate is off", "config",
                        ValueError("second_discount_rate must be above terminal_growth"))
        second = None
    return Terms(disc=float(disc), second_disc=second, years=int(years), terminal=float(terminal))


def present_value(fcf: float, growth: float, disc: float, years: int, terminal: float) -> float:
    """Value today of FCF that grows at `growth` for `years`, then at `terminal` forever.
    `fcf` is the last year's, so the first payment is fcf x (1 + growth)."""
    if disc <= terminal:
        raise ValueError("the discount rate must be above the terminal growth")
    step = (1 + growth) / (1 + disc)
    grown = sum(step ** t for t in range(1, years + 1))
    return fcf * (grown + step ** years * (1 + terminal) / (disc - terminal))


def solve_growth(fcf: float, market_cap: float, disc: float, years: int, terminal: float) -> float:
    """The growth that makes the present value equal to `market_cap`; -inf / +inf when it is
    below MIN_GROWTH / above MAX_GROWTH. `fcf` must be positive."""
    lo, hi = MIN_GROWTH, MAX_GROWTH
    if present_value(fcf, lo, disc, years, terminal) > market_cap:
        return -math.inf
    if present_value(fcf, hi, disc, years, terminal) < market_cap:
        return math.inf
    for _ in range(60):
        mid = (lo + hi) / 2
        if present_value(fcf, mid, disc, years, terminal) < market_cap:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


def fcf_column(series: Optional[Sequence]) -> list:
    """The free_cash_flow column of a newest-first financial_series."""
    return [row.get("free_cash_flow") for row in (series or [])]


def year_column(series: Optional[Sequence]) -> list[str]:
    """A label for each row of a newest-first financial_series; "" without a fiscal year."""
    return [f"FY{y}" if (y := row.get("fiscal_year")) else "" for row in (series or [])]


def fcf_base(fcf_series: Optional[Sequence], cfg: Optional[dict],
             labels: Optional[Sequence[str]] = None) -> Optional[FcfBase]:
    """The normalized FCF from a newest-first series, or None without a positive year.

    The median of the newest positive years. When the latest year is positive and one of the
    newest `base_years` is not, the mean of those years, which can be zero or negative."""
    cfg = cfg or {}
    names = list(labels or [])
    finite = [(f, names[i] if i < len(names) else "")
              for i, f in enumerate(fcf_series or []) if is_finite_number(f)]
    size = int(cfg.get("base_years", 3))
    newest, positive = finite[:size], [x for x in finite if x[0] > 0][:size]
    if not positive:
        return None
    latest = finite[0][0]
    losses = sum(f <= 0 for f, _ in newest) if latest > 0 else 0
    window = newest if losses else positive
    values = [f for f, _ in window]
    amount = fmean(values) if losses else median(values)
    if not is_finite_number(amount):
        return None
    years = tuple(n for _, n in window)
    middle = "" if losses else next((n for f, n in window if f == amount), "")
    ratio = float(cfg.get("run_rate_flag_ratio", 1.5))
    return FcfBase(amount=amount, n_years=len(window), latest=latest,
                   above_base=latest > ratio * amount, below_base=amount > ratio * latest,
                   losses=losses, years=years if all(years) else (), middle=middle)


def usd_market_cap(m: Any) -> Optional[float]:
    """The market cap to compare with statement amounts, or None when those are not in dollars."""
    return None if getattr(m, "foreign_currency", None) else getattr(m, "market_cap", None)


def implied_growth(fcf_series: Optional[Sequence], market_cap, cfg: Optional[dict],
                   labels: Optional[Sequence[str]] = None) -> Optional[ImpliedGrowth]:
    """The growth that the price needs, or None on any degenerate input. `fcf_series` is
    newest-first free_cash_flow."""
    t = terms(cfg)
    if t is None or not is_finite_number(market_cap) or market_cap <= 0:
        return None
    base = fcf_base(fcf_series, cfg, labels)
    if base is None or base.amount <= 0:
        return None

    def solve(fcf: float, disc: Optional[float]) -> Optional[float]:
        return None if disc is None else solve_growth(fcf, market_cap, disc, t.years, t.terminal)

    return ImpliedGrowth(
        rate=solve_growth(base.amount, market_cap, t.disc, t.years, t.terminal),
        second_rate=solve(base.amount, t.second_disc),
        latest_rate=solve(base.latest, t.disc) if base.use_latest else None,
        latest_second_rate=solve(base.latest, t.second_disc) if base.use_latest else None,
        base=base, terms=t)


def pct(x: float) -> str:
    """At most one decimal: 0.03 reads "3%" and 0.075 reads "7.5%"."""
    return f"{round(x * 100, 1) + 0.0:g}%"


def rate_text(rate: float, *, decimals: int = 1, sign: bool = False) -> str:
    """A solved rate, or the limit that it is past."""
    if rate == math.inf:
        return f"over {pct(MAX_GROWTH)}"
    if rate == -math.inf:
        return f"below {pct(MIN_GROWTH)}"
    shown = round(rate * 100, decimals) + 0.0    # + 0.0 turns -0.0 into 0.0
    return f"{shown:{'+' if sign and shown else ''}.{decimals}f}%"


def money_m(x: float) -> str:
    return f"${x / 1e6:,.{0 if abs(x) >= 1e6 else 2}f}M"


def base_text(b: FcfBase) -> str:
    """What the base is, with its years when they are known."""
    if b.losses:
        years = f" ({', '.join(b.years)})" if b.years else ""
        return (f"mean of the last {b.n_years} years{years}, {money_m(b.amount)}, because "
                f"{b.losses} of them had no positive FCF")
    middle = f", which is {b.middle}" if b.middle and b.n_years > 1 else ""
    return (f"median of {b.n_years} positive {'year' if b.n_years == 1 else 'years'}, "
            f"{money_m(b.amount)}{middle}")


def format_line(ig: ImpliedGrowth, base_rate: str = "") -> str:
    """The prompt line. `base_rate` is a finished `expectations.base_rate_line`, or ""."""
    t, b = ig.terms, ig.base

    def second(rate: Optional[float]) -> str:
        if rate is None or t.second_disc is None:
            return ""
        return f" For a yearly return of {pct(t.second_disc)}, it needs {rate_text(rate)} a year."

    line = (f"Price-implied FCF growth: the price needs FCF growth of {rate_text(ig.rate)} a year "
            f"for {t.years} years, then {pct(t.terminal)} a year, for a yearly return of "
            f"{pct(t.disc)}.{second(ig.second_rate)} FCF base: {base_text(b)}.")
    if ig.latest_rate is not None:
        side = "above" if b.above_base else "below"
        line += (f" The latest FCF, {money_m(b.latest)}, is well {side} that base. On the latest FCF, "
                 f"the price needs {rate_text(ig.latest_rate)} a year for a yearly return of "
                 f"{pct(t.disc)}.{second(ig.latest_second_rate)}")
    elif b.losses:
        line += (f" The latest FCF, {money_m(b.latest)}, is only one of these years, so the "
                 "growth does not start from it.")
    elif b.latest <= 0:
        line += (f" The latest FCF, {money_m(b.latest)}, is not positive, so FCF must first recover "
                 "to that base.")
    if base_rate:
        return (f"{line} {base_rate} It is revenue growth for one year, not FCF growth, and it covers "
                f"survivors only, so it is optimistic as a guide to {t.years} years.")
    return line + " No base rate is available for this company's size and growth."
