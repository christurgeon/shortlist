from __future__ import annotations

import dataclasses
import warnings
from dataclasses import dataclass, field, fields
from typing import TYPE_CHECKING, Any, Optional, Sequence, TypeVar

from .._util import utcnow_iso

if TYPE_CHECKING:
    from _typeshed import DataclassInstance


def _is_present(v: Any) -> bool:
    """Whether a source supplied a field value. The one definition of presence for
    merge and coverage: None, [] and "" read as absent."""
    return v not in (None, [], "")


# --- Sections -------------------------------------------------------------

@dataclass
class Profile:
    """Company identity + classification; market_cap in absolute dollars, beta unitless."""
    name: Optional[str] = None
    sector: Optional[str] = None
    industry: Optional[str] = None
    sic: Optional[str] = None
    exchange: Optional[str] = None
    currency: Optional[str] = None
    country: Optional[str] = None
    market_cap: Optional[float] = None
    beta: Optional[float] = None
    description: Optional[str] = None


@dataclass
class Fundamentals:
    """TTM ratios + the quality/moat inputs an assessment needs."""
    pe_ttm: Optional[float] = None
    pe_median_5y: Optional[float] = None   # 5y median PE, the pe_vs_history() anchor
    peg: Optional[float] = None
    roe: Optional[float] = None
    roic: Optional[float] = None
    roic_5y_avg: Optional[float] = None    # 5y mean ROIC, smooths a TTM spike for moat
    gross_margin: Optional[float] = None
    net_margin: Optional[float] = None
    operating_margin: Optional[float] = None
    debt_to_equity: Optional[float] = None
    interest_coverage: Optional[float] = None
    current_ratio: Optional[float] = None
    fcf_yield: Optional[float] = None
    # One vendor's EPS for the last 12 months and for its last fiscal year, in USD. The second
    # only checks the share basis of the first (bridge.py:_fill_pe_12m).
    eps_ttm: Optional[float] = None
    eps_last_year: Optional[float] = None


@dataclass
class Statements:
    """Up to 5 fiscal years, most-recent-first, for trend/stability signals.

    A merged instance (`_merge_statements`) may carry `None` holes in a backfilled
    series. Every consumer (`piotroski_f`, `bridge._financial_series`, `cagr`,
    `[0]`-as-latest) must tolerate `None`."""
    fiscal_years: Sequence[Optional[int]] = field(default_factory=list)
    revenue: Sequence[Optional[float]] = field(default_factory=list)
    gross_profit: Sequence[Optional[float]] = field(default_factory=list)
    net_income: Sequence[Optional[float]] = field(default_factory=list)
    operating_cash_flow: Sequence[Optional[float]] = field(default_factory=list)
    free_cash_flow: Sequence[Optional[float]] = field(default_factory=list)
    total_debt: Sequence[Optional[float]] = field(default_factory=list)
    total_equity: Sequence[Optional[float]] = field(default_factory=list)
    diluted_eps: Sequence[Optional[float]] = field(default_factory=list)
    diluted_shares: Sequence[Optional[float]] = field(default_factory=list)   # weighted-avg, newest-first
    fiscal_period_end: Sequence[str] = field(default_factory=list)  # ISO dates, newest-first
    # Leverage / coverage, absolute USD, newest-first.
    operating_income: Sequence[Optional[float]] = field(default_factory=list)
    dep_amort: Sequence[Optional[float]] = field(default_factory=list)
    interest_expense: Sequence[Optional[float]] = field(default_factory=list)
    ebitda: Sequence[Optional[float]] = field(default_factory=list)   # operating_income + D&A, date-aligned
    cash_and_equivalents: Sequence[Optional[float]] = field(default_factory=list)
    # Inventory balance, newest-first. /deep context only; never scored or flagged.
    inventory: Sequence[Optional[float]] = field(default_factory=list)
    # Stock-based compensation, USD. EDGAR only: FMP gives a missing value as 0, and the merge
    # would fill the gap with it. /deep context only; never scored or flagged.
    stock_comp: Sequence[Optional[float]] = field(default_factory=list)
    # asset_growth/accruals are pre-computed scalars: the source aligns NI/CFO/Assets
    # by their own statement dates, which the bridge cannot do, so the bridge copies them.
    total_assets: Sequence[Optional[float]] = field(default_factory=list)
    asset_growth: Optional[float] = None
    accruals: Optional[float] = None
    # Shareholder-yield financing legs: latest-FY dollars. The bridge divides by
    # market_cap, which is a price-merge product. None when the source has no financing rows.
    dividends_paid: Optional[float] = None
    repurchases: Optional[float] = None
    debt_repayments: Optional[float] = None
    debt_issuance: Optional[float] = None
    # Altman Z balance inputs at the `balance_sheet_end` instant, absolute USD; all set or
    # all None. The bridge uses them only when that instant is `fiscal_period_end[0]`.
    balance_sheet_end: Optional[str] = None
    current_assets: Optional[float] = None
    current_liabilities: Optional[float] = None
    total_liabilities: Optional[float] = None
    retained_earnings: Optional[float] = None
    # stats.beneish_indices for the latest fiscal year, or None (never {}: {} reads as
    # present). The bridge computes M from it.
    beneish_indices: Optional[dict] = None
    # ISO code of the amounts above, or None when it is not known.
    statement_currency: Optional[str] = None
    # Why EDGAR gives no free_cash_flow from some year on: the filing's capex rows are unclear.
    capex_gap: Optional[str] = None

    def gross_margins(self) -> list[float]:
        # FMP can carry revenue with a None gross profit, so guard both sides.
        return [g / r for g, r in zip(self.gross_profit, self.revenue, strict=False)
                if r and g is not None]


@dataclass
class Analyst:
    """Sell-side recommendation counts + price targets (targets in dollars)."""
    buy: Optional[int] = None
    hold: Optional[int] = None
    sell: Optional[int] = None
    target_median: Optional[float] = None
    target_high: Optional[float] = None
    target_low: Optional[float] = None
    consensus: Optional[str] = None
    # Rating revision over the window. Store deltas, never prior levels: fields merge
    # across vendors, so a stored level could be differenced against another vendor's panel.
    rating_months: Optional[int] = None   # span of the window; None => no drift known
    buy_delta: Optional[int] = None
    hold_delta: Optional[int] = None
    sell_delta: Optional[int] = None


@dataclass
class InsiderTxn:
    """One open-market insider trade; price/value in dollars, value = shares * price."""
    date: Optional[str] = None
    name: Optional[str] = None
    role: Optional[str] = None
    kind: Optional[str] = None  # "buy" | "sell"
    shares: Optional[float] = None
    price: Optional[float] = None
    value: Optional[float] = None


@dataclass
class Insider:
    """Aggregated Form 4 insider flow; dollar values signed (buys +, sells -), mspr in -1..1."""
    net_value_6m: Optional[float] = None       # buys positive, sells negative
    buy_count: Optional[int] = None
    sell_count: Optional[int] = None
    sentiment_mspr: Optional[float] = None      # -1..1 net signal
    recent: list[InsiderTxn] = field(default_factory=list)
    # Default None, not 0, so an empty Insider() does not trip the _merge_insider
    # wholesale branch. Derived from the same Form 4 set as the counts above.
    distinct_buyers: Optional[int] = None
    role_weighted_buy_value: Optional[float] = None
    planned_sell_value: Optional[float] = None


@dataclass
class Price:
    """OHLCV-derived price/momentum/risk; returns as fractions, max_drawdown is negative."""
    price: Optional[float] = None
    ma50: Optional[float] = None
    ma200: Optional[float] = None
    year_high: Optional[float] = None
    year_low: Optional[float] = None
    # The ret_* horizons feed no scoring leg and are not populated by every source;
    # only `rel_strength_6m` is load-bearing. Do not wire a leg to them.
    # They are absent from _NON_SIGNAL_FIELDS, so coverage()/missing() count them.
    # Deleting them shifts every snapshot's coverage ratio and the accumulate.py
    # GATED / THIN / CAPTURED classification. To remove them, move them to
    # _NON_SIGNAL_FIELDS deliberately and re-baseline coverage.
    ret_1m: Optional[float] = None
    ret_3m: Optional[float] = None
    ret_6m: Optional[float] = None
    ret_12m: Optional[float] = None
    rel_strength_6m: Optional[float] = None     # 6m return minus benchmark 6m return
    realized_vol: Optional[float] = None        # annualized stdev of daily returns
    max_drawdown: Optional[float] = None        # trailing ~1y peak-to-trough, negative
    # 12-1 momentum of CAPM (vs SPY) residuals, standardized by residual vol.
    # Needs date-aligned stock + SPY series: set only by snapshot_from_closes_dated,
    # None on the scalar live-merge path.
    residual_momentum: Optional[float] = None
    # Backtest-only measurement axes; no production leg reads them. They populate on
    # every path, so _NON_SIGNAL_FIELDS excludes them from coverage.
    pct_to_52w_high: Optional[float] = None       # closes[-1]/max(last 252) in (0,1] (George-Hwang)
    max_daily_return: Optional[float] = None      # largest daily return, last ~21d (Bali MAX; negative pred.)
    vol_scaled_momentum: Optional[float] = None   # mom_12_1 / 6m realized vol (Barroso-Santa-Clara)
    # ~Monthly (date, close) pairs, oldest->newest, split-adjusted but NOT dividend-adjusted;
    # the bridge pairs them with annual EPS for the historical P/E. Older stored snapshots
    # carry dividend-adjusted values under this key and replay as captured.
    monthly_closes: list[list] = field(default_factory=list)

    def price_vs_200dma(self) -> Optional[float]:
        if self.price and self.ma200:
            return self.price / self.ma200 - 1.0
        return None


@dataclass
class ShortInterest:
    """FINRA consolidated short interest for one symbol, as-of a settlement cycle.
    Raw facts only; short_pct_outstanding is DERIVED in the bridge (needs market cap)."""
    settlement_date: Optional[str] = None        # ISO; the cycle this data is AS-OF (point-in-time)
    short_shares: Optional[float] = None          # currentShortPositionQuantity
    prev_short_shares: Optional[float] = None     # previousShortPositionQuantity (prior cycle)
    avg_daily_volume: Optional[float] = None      # averageDailyVolumeQuantity
    days_to_cover: Optional[float] = None          # daysToCoverQuantity — FINRA-supplied, NOT recomputed
    split_flag: Optional[bool] = None    # stockSplitFlag — counts not comparable across a split
    revised: Optional[bool] = None       # revisionFlag — figure revised after publication


@dataclass
class SocialSentiment:
    """WSB social-media mention data for one symbol, as-of a fetch date (ApeWisdom).
    Raw facts only; rising/delta/staleness are DERIVED in the bridge."""
    as_of: Optional[str] = None              # ISO date the mention data was fetched
    mentions: Optional[int] = None
    mentions_24h_ago: Optional[int] = None
    upvotes: Optional[int] = None
    rank: Optional[int] = None
    rank_24h_ago: Optional[int] = None


@dataclass
class GovContracts:
    """USAspending federal procurement-contract obligations for one recipient,
    window-scoped. Raw facts only — rates/ratios are DERIVED in the bridge.
    Auxiliary (NOT a KEY_OBJECT): sparse, never moves coverage."""
    as_of: Optional[str] = None             # query date "YYYY-MM-DD"
    latest_action: Optional[str] = None         # newest captured Action Date
    ttm_obligated: Optional[float] = None       # NET USD obligated, 0-12m (incl. de-obligations)
    prior_ttm_obligated: Optional[float] = None # NET USD obligated, 12-24m
    award_count_ttm: Optional[int] = None       # captured txn count, 0-12m
    matched_recipient: Optional[str] = None     # audit: PRIMARY recipient (largest single action)
    match_confidence: Optional[float] = None    # audit: primary recipient's match 0-1
    recipient_count: Optional[int] = None       # distinct matched recipients in the sum
    truncated: bool = False                     # paging hit the cap -> sum is a partial/approx
    total_txns: Optional[int] = None            # from _count endpoint (pre-match search breadth)


@dataclass
class Lobbying:
    """Senate LDA federal lobbying-disclosure spend for one client, window-scoped.
    Raw facts only — YoY is DERIVED in the bridge. Auxiliary (NOT a
    KEY_OBJECT): sparse, never moves coverage."""
    as_of: Optional[str] = None             # query date "YYYY-MM-DD"
    latest_filing: Optional[str] = None         # newest dt_posted date
    ttm_spend: Optional[float] = None           # USD, 0-12m (income-or-expenses summed)
    prior_ttm_spend: Optional[float] = None     # USD, 12-24m
    filing_count_ttm: Optional[int] = None      # captured filings, 0-12m
    matched_client: Optional[str] = None        # audit: best-matched client name
    match_confidence: Optional[float] = None    # audit: 0-1
    registrant_count: Optional[int] = None      # distinct registrants in the TTM sum
    truncated: bool = False                     # paging hit the cap -> sum is partial
    total_filings: Optional[int] = None         # pre-match count across queried years


@dataclass
class NewsFlow:
    """Finnhub company-news volume for one symbol, window-scoped. Raw counts only —
    rising/staleness are DERIVED in the bridge. Auxiliary (NOT a KEY_OBJECT):
    sparse attention signal, never moves coverage."""
    as_of: Optional[str] = None         # query date "YYYY-MM-DD"
    count_recent: Optional[int] = None     # articles in the last 7d (lower bound if truncated)
    count_prior: Optional[int] = None      # articles in days 7-14 (None when truncated -> unreliable)
    count_window: Optional[int] = None     # articles in the 30d lookback (lower bound if truncated)
    latest_dt: Optional[str] = None        # newest article date (staleness)
    truncated: bool = False                # free-tier ~250-article cap hit -> prior/rising unreliable


@dataclass
class Earnings:
    """Finnhub earnings-surprise history + next-report date for one symbol. Raw facts
    only — avg/days-to-next are DERIVED in the bridge. Auxiliary (NOT a
    KEY_OBJECT): sparse, never moves coverage."""
    as_of: Optional[str] = None
    recent_surprise_pcts: list = field(default_factory=list)  # newest-first surprisePercent (None skipped)
    quarters: Optional[int] = None        # # quarters with a usable surprise
    beats: Optional[int] = None           # # of those with surprise > 0
    last_surprise_pct: Optional[float] = None  # newest quarter's surprise %
    next_date: Optional[str] = None       # next earnings date (ISO) or None
    last_report_date: Optional[str] = None  # APPROX last-announcement date (ISO); see _earnings
    # True when last_report_date is the quarter-end proxy, not a real print date. The bridge
    # then refines the SUE decay anchor with the EDGAR 10-Q/10-K filed date. Defaults True
    # so a persisted snapshot without the field gets the refinement on replay.
    last_report_date_estimated: bool = True


@dataclass
class FilingEvent:
    form: str                          # "8-K", "SC 13D", "SC 13G", "144", ...
    filed: str                         # ISO date (filing date)
    accession: Optional[str] = None
    url: Optional[str] = None          # public SEC index URL — carries no key
    # Comma-separated 8-K item codes ("2.02,9.01"); None for forms without items.
    items: Optional[str] = None


@dataclass
class Events:
    """Recent SEC filing-stream events (enrichment, not a scored section)."""
    recent: list[FilingEvent] = field(default_factory=list)  # in-window, newest-first
    recent_8k: bool = False
    activist_13d: bool = False         # SC 13D / SCHEDULE 13D (and /A) in window
    passive_13g: bool = False          # SC 13G / SCHEDULE 13G (and /A) in window
    planned_insider_sale_144: bool = False  # Form 144 (and /A) in window
    # Distress / dilution / accounting-integrity forms. They read the same submissions
    # index as the flags above, so they cost no extra request.
    late_filing: bool = False          # NT 10-K / NT 10-Q (and /A) in window
    shelf_offering: bool = False       # S-3 / S-3ASR / 424B5 — dilution capacity
    sec_comment_letter: bool = False   # UPLOAD (staff letter) / CORRESP (reply)
    restatement_8k: bool = False       # 8-K Item 4.02 — non-reliance on prior financials
    auditor_change: bool = False       # 8-K Item 4.01
    listing_deficiency: bool = False   # 8-K Item 3.01 — exchange listing-standard notice
    # Latest exact-form 10-Q/10-K filed date (ISO), the bridge's SUE decay anchor.
    # Not an advisory: kept out of `recent` and the presence flags.
    last_report_filed: Optional[str] = None


# --- Snapshot -------------------------------------------------------------

# Which top-level objects must be present for a snapshot to be "assessment-ready".
KEY_OBJECTS = ("profile", "fundamentals", "statements", "analyst", "insider", "price")

# Plumbing and illustrative fields, excluded from coverage()/missing(). Do not
# add or remove a field on a KEY_OBJECT without re-baselining coverage: it moves
# every snapshot's ratio and the accumulate.py CAPTURED/THIN split.
_NON_SIGNAL_FIELDS = ("recent", "statement_currency", "eps_ttm", "eps_last_year",
                      "diluted_eps", "diluted_shares", "fiscal_period_end", "monthly_closes",
                      "distinct_buyers", "role_weighted_buy_value", "planned_sell_value",
                      # Leverage derivation inputs.
                      "operating_income", "dep_amort", "interest_expense", "ebitda",
                      "cash_and_equivalents",
                      # Asset-growth / accruals inputs and scalars.
                      "total_assets", "asset_growth", "accruals",
                      # Rating-revision deltas: only Finnhub with >=2 periods supplies them.
                      "rating_months", "buy_delta", "hold_delta", "sell_delta",
                      # /deep context only.
                      "inventory", "stock_comp", "capex_gap",
                      # Shareholder-yield financing legs.
                      "dividends_paid", "repurchases", "debt_repayments", "debt_issuance",
                      # Altman Z balance inputs.
                      "balance_sheet_end", "current_assets", "current_liabilities",
                      "total_liabilities", "retained_earnings",
                      # Beneish M inputs.
                      "beneish_indices",
                      # Backtest measurement axes.
                      "pct_to_52w_high", "max_daily_return", "vol_scaled_momentum")


@dataclass
class TickerSnapshot:
    ticker: str
    as_of: str = field(default_factory=utcnow_iso)
    profile: Optional[Profile] = None
    fundamentals: Optional[Fundamentals] = None
    statements: Optional[Statements] = None
    analyst: Optional[Analyst] = None
    insider: Optional[Insider] = None
    price: Optional[Price] = None
    # Auxiliary sections: merged, but not KEY_OBJECTS, so they never move coverage.
    short_interest: Optional[ShortInterest] = None
    events: Optional[Events] = None
    social: Optional[SocialSentiment] = None
    gov_contracts: Optional[GovContracts] = None
    lobbying: Optional[Lobbying] = None
    news: Optional[NewsFlow] = None
    earnings: Optional[Earnings] = None

    raw: dict[str, dict[str, Any]] = field(default_factory=dict)        # source -> section -> payload
    provenance: dict[str, list[str]] = field(default_factory=dict)     # object -> [sources]
    errors: list[str] = field(default_factory=list)

    def coverage(self) -> float:
        """Fraction of populated signal fields across the key objects (0..1)."""
        total = filled = 0
        for name in KEY_OBJECTS:
            obj = getattr(self, name)
            if obj is None:
                total += len(_signal_fields(_DEFAULTS[name]))
                continue
            for f in _signal_fields(obj):
                total += 1
                filled += _is_present(getattr(obj, f.name))
        return round(filled / total, 3) if total else 0.0

    def missing(self) -> list[str]:
        out = []
        for name in KEY_OBJECTS:
            obj = getattr(self, name)
            if obj is None:
                out.append(name)
                continue
            for f in _signal_fields(obj):
                if not _is_present(getattr(obj, f.name)):
                    out.append(f"{name}.{f.name}")
        return out

    def to_dict(self) -> dict:
        return dataclasses.asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "TickerSnapshot":
        """Inverse of to_dict. Ignores unknown keys."""
        def _build(klass, payload):
            # A corrupt store file can carry a non-dict payload. Treat it as absent,
            # but warn: silence would thin every snapshot the replay backtest reads.
            if not isinstance(payload, dict):
                if payload is not None:
                    warnings.warn(
                        f"snapshot {d.get('ticker', '?')}: section "
                        f"{klass.__name__} has non-dict payload "
                        f"({type(payload).__name__}); treating as absent",
                        stacklevel=2,
                    )
                return None
            names = {f.name for f in fields(klass)}
            return klass(**{k: v for k, v in payload.items() if k in names})

        def _build_list(klass, payloads):
            if not isinstance(payloads, list):
                return []
            return [x for x in (_build(klass, p) for p in payloads) if x is not None]

        snap = cls(ticker=d.get("ticker", "?"))
        snap.as_of = d.get("as_of", snap.as_of)
        for name, klass in _DEFAULTS.items():
            setattr(snap, name, _build(klass, d.get(name)))
        for name, klass in _AUX_DEFAULTS.items():
            setattr(snap, name, _build(klass, d.get(name)))
        ins = d.get("insider")
        if snap.insider is not None and ins is not None and ins.get("recent"):
            snap.insider.recent = _build_list(InsiderTxn, ins["recent"])
        ev = d.get("events")
        if snap.events is not None and ev is not None and ev.get("recent"):
            snap.events.recent = _build_list(FilingEvent, ev["recent"])
        snap.raw = d.get("raw", {}) or {}
        snap.provenance = d.get("provenance", {}) or {}
        snap.errors = d.get("errors", []) or []
        return snap


_DEFAULTS: dict[str, type] = {
    "profile": Profile, "fundamentals": Fundamentals, "statements": Statements,
    "analyst": Analyst, "insider": Insider, "price": Price,
}


_AUX_DEFAULTS: dict[str, type] = {
    "short_interest": ShortInterest, "events": Events,
    "social": SocialSentiment, "gov_contracts": GovContracts,
    "lobbying": Lobbying, "news": NewsFlow, "earnings": Earnings,
}


def _signal_fields(obj_or_cls: Any) -> list[dataclasses.Field]:
    """Declared dataclass fields minus the non-signal plumbing ones."""
    return [f for f in fields(obj_or_cls) if f.name not in _NON_SIGNAL_FIELDS]


# --- Source output + merge ------------------------------------------------

@dataclass
class SourceResult:
    source: str
    raw: dict[str, Any] = field(default_factory=dict)        # section -> raw payload
    partial: Optional[TickerSnapshot] = None
    errors: list[str] = field(default_factory=list)


T = TypeVar("T", bound="DataclassInstance")


def _merge_flat(instances: Sequence[tuple[str, Optional[T]]]) -> tuple[Optional[T], list[str]]:
    """Field-level merge of flat dataclasses in priority order: each field takes
    the first source with a present value (`_is_present`). Returns (merged,
    contributing_sources)."""
    present = [(s, o) for s, o in instances if o is not None]
    if not present:
        return None, []
    merged = dataclasses.replace(present[0][1])
    contributors: list[str] = []
    for f in fields(merged):
        for src, obj in present:
            v = getattr(obj, f.name)
            if _is_present(v):
                setattr(merged, f.name, v)
                if src not in contributors:
                    contributors.append(src)
                break
    return merged, contributors


def _pick_first(instances: Sequence[tuple[str, Optional[T]]]) -> tuple[Optional[T], list[str]]:
    for src, obj in instances:
        if obj is not None and _has_data(obj):
            return obj, [src]
    return None, []


def _has_data(obj: Any) -> bool:
    return any(_is_present(getattr(obj, f.name)) for f in fields(obj))


# --- statements merge helpers --------------------------------------------
# Every consumer aligns `statements` series by list position, so a backfill must
# join on the fiscal-year key. A positional join pairs one source's 2022 revenue
# with another's 2023 share count.

def _newest_year(years: Sequence[Optional[int]]) -> Optional[int]:
    """Newest fiscal year in a spine, ignoring None holes. None if there is none.
    Does not assume ordering."""
    real = [y for y in years if y is not None]
    return max(real) if real else None


def _usable_years(st: "Statements") -> Optional[Sequence[Optional[int]]]:
    """A Statements' fiscal-year spine, or None when it cannot be a join key:
    empty, or containing duplicates.

    An all-`None` spine is not rejected: `_reindex_by_year` lands nothing from it
    and returns [], which reads as absent."""
    years = st.fiscal_years
    if not years:
        return None
    real = [y for y in years if y is not None]
    if len(set(real)) != len(real):
        return None
    return years


def _reindex_by_year(donor_years: Sequence[Optional[int]],
                     donor_values: Sequence, spine_years: Sequence[Optional[int]]) -> list:
    """Re-index a donor series onto the spine's fiscal years. The result is
    spine-length and spine-ordered, with None where the donor has no row. A None
    year is not a key. Returns [] when nothing lands. Tolerates ragged inputs."""
    by_year: dict[int, object] = {}
    for y, v in zip(donor_years, donor_values, strict=False):
        if y is not None:
            by_year[y] = v
    out = [by_year.get(y) if y is not None else None for y in spine_years]
    return out if any(v is not None for v in out) else []


# Latest-fiscal-year scalars. A scalar attached to a newer spine would read as
# current with nothing marking its vintage, so copy only on a newest-year match.
_STATEMENTS_LATEST_FY_SCALARS = (
    "asset_growth", "accruals", "dividends_paid", "repurchases",
    "debt_repayments", "debt_issuance",
    "balance_sheet_end", "current_assets", "current_liabilities",
    "total_liabilities", "retained_earnings", "beneish_indices", "capex_gap",
)


def _merge_statements(
    instances: list[tuple[str, Optional["Statements"]]],
) -> tuple[Optional["Statements"], list[str]]:
    """Priority-ordered, fiscal-year-joined merge of `statements`. The
    highest-priority source with data wins the object and its `fiscal_years`
    becomes the join key. Fields the spine left empty are backfilled from
    lower-priority sources, re-indexed by year, never by list position.

    Abstains rather than guesses: a spine with no or duplicate fiscal years
    disables backfill. A donor with the same problem is skipped without
    vetoing later donors."""
    present = [(s, o) for s, o in instances if o is not None and _has_data(o)]
    if not present:
        return None, []
    spine_src, spine = present[0]
    # Shallow copy: series still alias the source's SourceResult.partial. Safe only
    # because Statements series are rebound wholesale, never mutated in place.
    merged = dataclasses.replace(spine)
    contributors = [spine_src]
    merged.statement_currency = next((o.statement_currency for _, o in present if o.statement_currency), None)

    spine_years = _usable_years(spine)
    if spine_years is None:
        return merged, contributors          # no join key

    spine_newest = _newest_year(spine_years)
    list_fields = [f.name for f in fields(merged)
                   if f.name != "fiscal_years"
                   and isinstance(getattr(merged, f.name), list)]

    for src, donor in present[1:]:
        donor_years = _usable_years(donor)
        if donor_years is None or (
                merged.statement_currency and donor.statement_currency
                and donor.statement_currency != merged.statement_currency):
            continue
        used = False
        for name in list_fields:
            if _is_present(getattr(merged, name)):
                continue                     # the spine already supplied it
            donor_vals = getattr(donor, name)
            if not _is_present(donor_vals):
                continue
            filled = _reindex_by_year(donor_years, donor_vals, spine_years)
            if filled:
                setattr(merged, name, filled)
                used = True
        if spine_newest is not None and _newest_year(donor_years) == spine_newest:
            for name in _STATEMENTS_LATEST_FY_SCALARS:
                if getattr(merged, name) is None and getattr(donor, name) is not None:
                    setattr(merged, name, getattr(donor, name))
                    used = True
        if used and src not in contributors:
            contributors.append(src)
    return merged, contributors


# These fields derive from one set of Form 4 trades and must come from one source.
# `sentiment_mspr` is independent (Finnhub's MSPR).
_INSIDER_TXN_FIELDS = ("net_value_6m", "buy_count", "sell_count", "recent",
                       "distinct_buyers", "role_weighted_buy_value", "planned_sell_value")


def _merge_insider(instances: list[tuple[str, Optional["Insider"]]]) -> tuple[Optional["Insider"], list[str]]:
    """Take the transaction group wholesale from the highest-priority source with
    trades. Fill `sentiment_mspr` separately from the highest-priority source that
    has it. Never mixes two sources' transaction sets."""
    present = [(s, o) for s, o in instances if o is not None]
    if not present:
        return None, []
    merged = Insider()
    contributors: list[str] = []
    for src, obj in present:
        if any(_is_present(getattr(obj, f)) for f in _INSIDER_TXN_FIELDS):
            for f in _INSIDER_TXN_FIELDS:
                setattr(merged, f, getattr(obj, f))
            contributors.append(src)
            break
    for src, obj in present:
        if obj.sentiment_mspr is not None:
            merged.sentiment_mspr = obj.sentiment_mspr
            if src not in contributors:
                contributors.append(src)
            break
    if not contributors:
        return None, []
    return merged, contributors


# Flat objects merge field-by-field; `insider` and `statements` have bespoke
# mergers (above); the aux sections take the best whole source.
_FLAT = {"profile", "fundamentals", "analyst", "price"}


def merge_snapshots(ticker: str, results: list[SourceResult], priority: list[str]) -> TickerSnapshot:
    rank = {s: i for i, s in enumerate(priority)}
    ordered = sorted(results, key=lambda r: rank.get(r.source, len(priority)))

    snap = TickerSnapshot(ticker=ticker)
    for name in KEY_OBJECTS:
        instances = [(r.source, getattr(r.partial, name)) for r in ordered if r.partial]
        if name == "insider":
            merger = _merge_insider
        elif name == "statements":
            merger = _merge_statements
        elif name in _FLAT:
            merger = _merge_flat
        else:
            merger = _pick_first
        merged, contributors = merger(instances)
        if merged is not None:
            setattr(snap, name, merged)
            snap.provenance[name] = contributors

    # Auxiliary (non-coverage) sections: pick-first from the highest-priority source with data.
    for name in _AUX_DEFAULTS:
        instances = [(r.source, getattr(r.partial, name, None)) for r in ordered if r.partial]
        merged, contributors = _pick_first(instances)
        if merged is not None:
            setattr(snap, name, merged)
            snap.provenance[name] = contributors

    for r in ordered:
        if r.raw:
            snap.raw[r.source] = r.raw
        snap.errors.extend(r.errors)
    return snap
