"""Signal sources for the backtest. Every source emits Observations whose values
are 0-100 sub-scores produced by the REAL scoring functions, so IC is comparable
across heterogeneous sources.
"""
from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
from datetime import date
from typing import Callable, Optional, Protocol

from .. import scoring
from ..data.bridge import snapshot_to_metrics
from ..data.models import TickerSnapshot
from ..data.sources import snapshot_from_closes_dated
from ..data.store import load
from ..providers._xbrl_facts import extract_panel, panel_to_metrics
from .prices import PriceHistory


@dataclass(frozen=True)
class Observation:
    """A point-in-time signal reading.

    as_of: the first date this value was PUBLICLY KNOWABLE. For price-reconstructed
    signals that is the price date; for filing-based signals it must be on or after the
    filing date, NOT the fiscal-period end (or look-ahead leaks).
    """
    as_of: date
    ticker: str
    signals: dict[str, float]


class SignalSource(Protocol):
    name: str

    def observe(self, ticker: str, as_of: date) -> Optional[Observation]: ...


_AXIS_SCORERS: dict[str, Callable[..., Optional[float]]] = {
    "residual_momentum": scoring.residual_momentum_score,
    "pct_to_52w_high": scoring.pct_to_52w_high_score,
    "max_daily_return": scoring.max_daily_return_score,
    "vol_scaled_momentum": scoring.vol_scaled_momentum_score,
    "price_vs_200dma": scoring.price_vs_200dma_score,
    "rel_strength_6m": scoring.rel_strength_6m_score,
    "quality": scoring.quality_score,
    "moat": scoring.moat_score,
    "growth": scoring.growth_score,
    "value": scoring.value_score,
    "piotroski": scoring.piotroski_score,
    "share_count": scoring.share_count_score,
    "net_debt_to_ebitda": scoring.net_debt_to_ebitda_score,
    "ebit_ev_yield": scoring.ebit_ev_yield_score,
    "value_fcf_yield": scoring.value_fcf_yield_score,
    "value_pe_vs_history": scoring.value_pe_vs_history_score,
    "value_plus_evebit": scoring.value_plus_evebit_score,
    "asset_growth": scoring.asset_growth_score,
    "accruals": scoring.accruals_score,
    "shareholder_yield": scoring.shareholder_yield_score,
}


def _score_axes(m, thresholds: dict, axes: tuple[str, ...]) -> dict[str, float]:
    """{axis: score} for every `axis` in `axes` whose scorer does not return None
    (dropped, never zeroed)."""
    sig: dict[str, float] = {}
    for axis in axes:
        v = _AXIS_SCORERS[axis](m, thresholds)
        if v is not None:
            sig[axis] = v
    return sig


class MomentumSignalSource:
    """Reconstructs the base-leg momentum sub-score at a historical date from
    price history alone — by reusing snapshot_from_closes -> snapshot_to_metrics
    -> scoring.momentum_score on closes truncated at `as_of`. No reimplementation.
    Omits the optional legs that production adds (`docs/BACKTEST.md`).
    """
    name = "momentum"
    _AXES = ("residual_momentum", "pct_to_52w_high", "max_daily_return",
             "vol_scaled_momentum", "price_vs_200dma", "rel_strength_6m")

    def __init__(self, histories: dict[str, PriceHistory], spy: PriceHistory,
                 thresholds: dict, min_history: int = 200):
        self.histories = {k.upper(): v for k, v in histories.items()}
        self.spy = spy
        self.thresholds = thresholds
        self.min_history = min_history

    def observe(self, ticker: str, as_of: date) -> Optional[Observation]:
        hist = self.histories.get(ticker.upper())
        if hist is None:
            return None
        dates, closes = hist.through(as_of)          # strict: dates <= as_of, PAIRED
        if len(closes) < self.min_history:
            return None                               # dropped, never zeroed
        spy_dates, spy_closes = self.spy.through(as_of)
        # Dated seam: residual_momentum needs the date-aligned stock and SPY series.
        snap = snapshot_from_closes_dated(ticker.upper(), dates, closes, spy_dates, spy_closes)
        m = snapshot_to_metrics(snap)
        score = scoring.momentum_score(m, self.thresholds)
        if score is None:
            return None
        sig: dict[str, float] = {"momentum": score}
        # Standalone measurement axes: residual momentum, the price refinements and the
        # two production legs on their own (for collinearity checks).
        sig.update(_score_axes(m, self.thresholds, self._AXES))
        return Observation(as_of, ticker.upper(), sig)


class SueSignalSource:
    """Reconstructs the SUE axis at a historical date from Alpha Vantage earnings history
    (`backtest/earnings_history.py`) through the live bridge and scorer, beside the
    base-leg momentum sub-score for the `sue~momentum` pair. `earnings` maps a ticker to
    its cached `quarterlyEarnings` rows. The decay anchor is the true report date, not the
    live leg's quarter-end proxy (see the pre-registration).
    """
    name = "sue"

    def __init__(self, histories: dict[str, PriceHistory], spy: PriceHistory,
                 thresholds: dict, earnings: dict[str, list], min_history: int = 200):
        self.histories = {k.upper(): v for k, v in histories.items()}
        self.spy = spy
        self.thresholds = thresholds
        self.earnings = {k.upper(): v for k, v in earnings.items()}
        self.min_history = min_history

    def observe(self, ticker: str, as_of: date) -> Optional[Observation]:
        from .earnings_history import earnings_asof
        rows = self.earnings.get(ticker.upper())
        hist = self.histories.get(ticker.upper())
        if not rows or hist is None:
            return None
        dates, closes = hist.through(as_of)
        if len(closes) < self.min_history:
            return None
        # The forward return starts at the last close on or before as_of, so a weekend or
        # holiday as_of must not admit a report made after that close.
        close_day = dates[-1]
        e = earnings_asof(rows, close_day)
        if e is None:
            return None
        spy_dates, spy_closes = self.spy.through(as_of)
        snap = snapshot_from_closes_dated(ticker.upper(), dates, closes, spy_dates, spy_closes)
        # The bridge ages the report against snap.as_of, which defaults to the wall clock.
        snap.as_of = close_day.isoformat()
        snap.earnings = e
        m = snapshot_to_metrics(snap)
        sig: dict[str, float] = {}
        sue = scoring.sue_score(m, self.thresholds)
        if sue is not None:
            sig["sue"] = sue
        mom = scoring.momentum_score(m, self.thresholds)
        if mom is not None:
            sig["momentum"] = mom
        return Observation(as_of, ticker.upper(), sig) if "sue" in sig else None


class SnapshotSignalSource:
    """Re-scores stored point-in-time TickerSnapshots via the real scoring engine,
    emitting composite + every sub-score. Valid ONLY for organically-accumulated
    daily captures (never backfilled/restated data). Produces nothing until the
    store has history; the CLI guards activation.

    TRAP: early stored snapshots of some tickers have an empty `diluted_shares` that
    later captures fill. Before adding a `share_count` axis here, date-gate or exclude
    those tickers, deriving the break date from the store.
    """
    name = "composite"

    def __init__(self, store_root: str, config: dict):
        self.store_root = store_root
        self.config = config

    def observe(self, ticker: str, as_of: date) -> Optional[Observation]:
        try:
            raw = load(ticker, self.store_root, day=as_of.isoformat())
        except (FileNotFoundError, OSError):
            return None
        snap = TickerSnapshot.from_dict(raw)
        m = snapshot_to_metrics(snap)
        card = scoring.score(m, self.config)
        # `scored` alone is toothless here (always True for the unknown bucket, and thin
        # snapshots usually lack a SIC), so pair it with the validity floor. Known gap: a
        # Finnhub-only name can still clear `validity.min_scored_weight`.
        sig: dict[str, float] = {}
        floor = scoring._validity(self.config or {})["min_scored_weight"]
        if card.scored and (card.confidence or 0.0) >= floor:
            sig["composite"] = card.composite
        for axis in ("quality", "moat", "growth", "value", "momentum", "insider"):
            v = getattr(card, axis, None)
            if v is not None:
                sig[axis] = v
        # SUE needs earnings surprises, which price-only snapshots and companyfacts lack,
        # so it exists only on this snapshot-replay path.
        sue = scoring.sue_score(m, (self.config or {}).get("thresholds") or {})
        if sue is not None:
            sig["sue"] = sue
        if not sig:
            return None
        return Observation(as_of, ticker.upper(), sig)


class XbrlSignalSource:
    """Reconstructs the production FUNDAMENTAL sub-scores (quality/moat/growth/
    value) at a historical date from SEC companyfacts truncated point-in-time
    (filed <= as_of), reusing the real scoring functions — no reimplementation.
    Validates the fundamental axes the price-only momentum source can't reach.

    Sub-score level by design (like MomentumSignalSource): sector masking and
    weight-redistribution are scoring.score() concerns and not applied here, so
    IC stays comparable across sources. value emits 2 of 4 legs (fcf_yield,
    pe_vs_history); peg + upside_to_target need analyst data absent from XBRL.
    Also emits candidate axes (see `_AXES`) so their rank IC and collinearity can be
    measured before any production use: `piotroski`, `share_count`, `net_debt_to_ebitda`,
    `ebit_ev_yield`, the per-leg `value_fcf_yield` / `value_pe_vs_history`,
    `value_plus_evebit` (value average with the EV/EBIT leg), `asset_growth` and
    `accruals` (both negative predictors the score helpers invert) and
    `shareholder_yield` (a positive predictor scored straight).
    """
    name = "xbrl"
    _AXES = ("quality", "moat", "growth", "value", "piotroski", "share_count",
             "net_debt_to_ebitda", "ebit_ev_yield", "value_fcf_yield",
             "value_pe_vs_history", "value_plus_evebit", "asset_growth", "accruals",
             "shareholder_yield")

    def __init__(self, facts: Optional[dict[str, dict]] = None,
                 histories: Optional[dict[str, PriceHistory]] = None,
                 thresholds: Optional[dict] = None, *,
                 fact_loader=None, lru_size: int = 4):
        """Two construction modes:
        - EAGER (`facts` dict): all companyfacts held in memory (small universes / tests).
        - LAZY (`fact_loader`, a `TICKER -> Optional[dict]` callable): facts are loaded one
          at a time from the disk cache and held in a small LRU, so peak RAM is bounded —
          the full-universe path on memory-constrained boxes. Pair with the engine's
          ticker-major iteration so each ticker loads once. Identical Observations either way."""
        self.facts = {k.upper(): v for k, v in facts.items()} if facts is not None else None
        self.histories = {k.upper(): v for k, v in (histories or {}).items()}
        self.thresholds = thresholds or {}
        self._loader = fact_loader
        self._lru: "OrderedDict[str, Optional[dict]]" = OrderedDict()
        self._lru_size = max(1, lru_size)

    def _get_facts(self, tk: str) -> Optional[dict]:
        """companyfacts for an UPPER ticker — from the eager dict, or lazily from the
        loader with an LRU (negatives cached too, so a missing ticker isn't reloaded)."""
        if self.facts is not None:
            return self.facts.get(tk)
        if tk in self._lru:
            self._lru.move_to_end(tk)
            return self._lru[tk]
        cf = self._loader(tk) if self._loader else None
        self._lru[tk] = cf                     # inserted last (most-recent) by construction
        while len(self._lru) > self._lru_size:
            self._lru.popitem(last=False)
        return cf

    def observe(self, ticker: str, as_of: date) -> Optional[Observation]:
        cf = self._get_facts(ticker.upper())
        if cf is None:
            return None
        hist = self.histories.get(ticker.upper())
        price = hist.nominal_close_asof(as_of) if hist else None
        price_at = (lambda d: hist.nominal_price_on(d)) if hist else (lambda d: None)
        panel = extract_panel(cf, as_of)
        if not panel.revenue:                 # nothing knowable yet -> drop, never zero
            return None
        # companyfacts carries no SIC; sector masking is a score()-level concern.
        m = panel_to_metrics(panel, ticker=ticker.upper(), sic=None,
                             price=price, price_at=price_at,
                             split_ratio=hist.split_ratio if hist else None)
        sig = _score_axes(m, self.thresholds, self._AXES)
        if not sig:
            return None
        return Observation(as_of, ticker.upper(), sig)
