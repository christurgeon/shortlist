from __future__ import annotations

import dataclasses
from datetime import date, datetime
from typing import Optional

from ..models import StockMetrics
from ..stats import (
    altman_z,
    beneish_m,
    cagr,
    compute_ebit_ev_yield,
    gross_margin_stability,
    growth_persistence,
    median_pe,
    net_debt_from,
    piotroski_f,
    shareholder_yield,
    surprise_dispersion,
)
from .models import (
    Analyst,
    Earnings,
    Events,
    Fundamentals,
    GovContracts,
    Insider,
    Lobbying,
    NewsFlow,
    Price,
    Profile,
    ShortInterest,
    SocialSentiment,
    Statements,
    TickerSnapshot,
)

# `monthly_closes` has one point per month, so a target inside the history is within
# ~31 days of a point. A wider gap means the target is outside the sampled span. Without
# this bound a short history pairs an old fiscal end with the oldest close, which
# invents a P/E for the scored `pe_vs_history` leg.
_MAX_CLOSE_GAP_DAYS = 45


def _close_near(monthly_closes: list, iso_date: str) -> Optional[float]:
    """Close from the sampled history nearest (by absolute day distance) to iso_date.
    None if no usable point, the target date is unparseable, or the nearest point is
    more than `_MAX_CLOSE_GAP_DAYS` away."""
    if not monthly_closes:
        return None
    try:
        target = date.fromisoformat(iso_date)
    except (TypeError, ValueError):
        return None
    best = None
    for d_iso, close in monthly_closes:
        if close is None:
            continue
        try:
            gap = abs((date.fromisoformat(d_iso) - target).days)
        except (TypeError, ValueError):
            continue
        if best is None or gap < best[0]:
            best = (gap, float(close))
    if best is None or best[0] > _MAX_CLOSE_GAP_DAYS:
        return None
    return best[1]


_MAX_PLAUSIBLE_SHORT_PCT = 0.60   # > this of shares-outstanding => broken denominator (ADR/dual-class)
_DTC_SENTINEL = 999.99            # FINRA's zero-volume days-to-cover cap


def _age_days(as_of: Optional[str], settlement: Optional[str]) -> Optional[int]:
    """Whole days between a snapshot's capture time and the SI settlement date.
    Pure (no clock read) and None-safe (unparseable -> None)."""
    if not as_of or not settlement:
        return None
    try:
        a = datetime.fromisoformat(as_of).date()
        s = date.fromisoformat(settlement)
    except (TypeError, ValueError):
        return None
    return (a - s).days


def _at(seq, i):
    """Positional access tolerating a short or absent series. Statements series have
    different lengths, so an index valid for one can be out of range for another."""
    return seq[i] if seq and i < len(seq) else None


def _financial_series(st) -> list[dict]:
    """Newest-first list of dicts from the parallel Statements series, for /deep.
    A cell is None where its series is shorter. Returns [] for empty Statements."""
    cols = ("fiscal_years", "fiscal_period_end", "revenue", "gross_profit",
            "net_income", "operating_cash_flow", "free_cash_flow", "diluted_eps",
            "total_debt", "cash_and_equivalents", "diluted_shares", "inventory")
    n = max((len(getattr(st, c)) for c in cols), default=0)
    at = _at
    return [{
        "fiscal_year": at(st.fiscal_years, i),
        "period_end": at(st.fiscal_period_end, i),
        "revenue": at(st.revenue, i),
        "cash_and_equivalents": at(st.cash_and_equivalents, i),
        "inventory": at(st.inventory, i),
        # Not in `cols`: a longer series must not add a row, because rows are in the cache key.
        "stock_comp": at(st.stock_comp, i),
        "gross_profit": at(st.gross_profit, i),
        "net_income": at(st.net_income, i),
        "operating_cash_flow": at(st.operating_cash_flow, i),
        "free_cash_flow": at(st.free_cash_flow, i),
        "diluted_eps": at(st.diluted_eps, i),
        "total_debt": at(st.total_debt, i),
        "diluted_shares": at(st.diluted_shares, i),
    } for i in range(n)]


ROIC_TAX_RATE = 0.25
"""Flat tax rate for the computed-ROIC NOPAT (~21% US federal + state).

`Statements` has no tax-expense field, and a derived effective rate is noisy.

A module constant, not a config knob: `--source xbrl` computes its own ROIC with a
per-year effective rate (`_xbrl_facts._roic_series`), so one config value cannot govern
both. The two differ by ~(1-0.25)/(1-0.21) = 0.949, about 5%. This gap is known, not a bug.
"""


def _nopat_and_invested_capital(st, tax_rate: float) -> dict[int, tuple[float, float]]:
    """`{fiscal_year -> (NOPAT, invested capital)}` for years where operating income, total
    debt and total equity ALL resolve and invested capital is positive.

    `NOPAT = operating_income * (1 - tax_rate)`; `invested capital = total_debt + total_equity`.

    **This indexes all three series by the position of `fiscal_years[i]`, with a skip for
    missing values. It is not true fiscal-year pairing.** `Statements` has one year spine:
    the balance-sheet series have no year labels (`edgar.py` derives `fiscal_years` from
    the income statement's period ends). Positional is correct while the series are
    newest-first prefixes of one spine, and the None-skip degrades safely.

    `invested_capital <= 0` abstains: buyback compounders carry negative total equity."""
    out: dict[int, tuple[float, float]] = {}
    for i, fy in enumerate(st.fiscal_years or []):
        if fy is None:
            continue
        oi, td, te = (_at(st.operating_income, i), _at(st.total_debt, i),
                      _at(st.total_equity, i))
        if oi is None or td is None or te is None:
            continue
        invested = td + te
        if invested <= 0:
            continue
        out[int(fy)] = (oi * (1.0 - tax_rate), invested)
    return out


def _roic_by_fiscal_year(st, tax_rate: float) -> dict[int, float]:
    """`{fiscal_year -> ROIC}`, `ROIC = NOPAT / invested capital` on the basis and abstentions
    of `_nopat_and_invested_capital`."""
    return {fy: nopat / ic for fy, (nopat, ic) in _nopat_and_invested_capital(st, tax_rate).items()}


def _add_profile(m: StockMetrics, p: Profile) -> None:
    m.name = p.name
    m.sector = p.sector
    m.sic = p.sic
    m.market_cap = p.market_cap


def _add_fundamentals(m: StockMetrics, f: Fundamentals) -> None:
    m.pe_ttm = f.pe_ttm
    m.pe_median_5y = f.pe_median_5y
    m.peg = f.peg
    m.fcf_yield = f.fcf_yield
    m.roe = f.roe
    m.roic = f.roic
    m.roic_5y_avg = f.roic_5y_avg
    m.gross_margin = f.gross_margin
    m.net_margin = f.net_margin
    m.debt_to_equity = f.debt_to_equity
    m.interest_coverage = f.interest_coverage


def _add_price(m: StockMetrics, pr: Price) -> None:
    m.price = pr.price
    m.price_vs_200dma = pr.price_vs_200dma()
    m.rel_strength_6m = pr.rel_strength_6m
    m.residual_momentum = pr.residual_momentum
    m.realized_vol = pr.realized_vol
    m.max_drawdown = pr.max_drawdown
    m.pct_to_52w_high = pr.pct_to_52w_high
    m.max_daily_return = pr.max_daily_return
    m.vol_scaled_momentum = pr.vol_scaled_momentum


def _add_analyst(m: StockMetrics, a: Analyst) -> None:
    m.target_median = a.target_median
    m.rating_buy = a.buy
    m.rating_hold = a.hold
    m.rating_sell = a.sell
    m.rating_months = a.rating_months
    m.rating_buy_delta = a.buy_delta
    m.rating_hold_delta = a.hold_delta
    m.rating_sell_delta = a.sell_delta


def _add_insider(m: StockMetrics, ins: Insider) -> None:
    m.insider_net_6m = ins.net_value_6m
    m.insider_sentiment = ins.sentiment_mspr
    m.insider_distinct_buyers = ins.distinct_buyers
    m.insider_role_weighted_buy_value = ins.role_weighted_buy_value
    m.insider_planned_sell_value = ins.planned_sell_value
    if ins.recent:   # compact, for /deep
        m.insider_recent = [
            {"date": t.date, "name": t.name, "role": t.role,
             "kind": t.kind, "value": t.value} for t in ins.recent]


def _add_statements(m: StockMetrics, st: Statements, pr: Optional[Price]) -> None:
    """Needs `market_cap` from the profile and the vendor ratios from the fundamentals,
    because the `_fill_*` steps only compute what the vendor did not supply."""
    m.gross_margin_stability = gross_margin_stability(st.gross_margins())
    m.revenue_cagr = cagr(st.revenue)
    m.fcf_cagr = cagr(st.free_cash_flow)
    m.eps_cagr = cagr(st.net_income)
    m.eps_cagr_ps = cagr(st.diluted_eps)             # genuine per-share (dilution-aware)
    m.share_count_cagr = cagr(st.diluted_shares)     # + = net issuance, - = buybacks
    m.revenue_growth_persistence = growth_persistence(st.revenue)
    # Pre-computed at extraction; copied through. None when the source did not supply them.
    m.asset_growth = st.asset_growth
    m.accruals = st.accruals
    m.beneish_indices = st.beneish_indices
    m.beneish_m = beneish_m(st.beneish_indices)
    m.piotroski_f, m.piotroski_f_legs = piotroski_f(
        net_income=st.net_income, ocf=st.operating_cash_flow,
        total_debt=st.total_debt, gross_profit=st.gross_profit,
        revenue=st.revenue,
    )
    m.dividends_paid, m.repurchases = st.dividends_paid, st.repurchases
    fcf0 = _at(st.free_cash_flow, 0)
    m.fcf_positive = (fcf0 > 0) if fcf0 is not None else None
    _fill_roic(m, st)
    _add_deep_series(m, st)
    _fill_leverage(m, st)
    if m.foreign_currency:
        return      # the rest divides statement amounts by a dollar price or market cap
    _fill_yields(m, st)
    if st.balance_sheet_end is not None and st.balance_sheet_end == _at(st.fiscal_period_end, 0):
        m.altman_z = altman_z(
            current_assets=st.current_assets, current_liabilities=st.current_liabilities,
            retained_earnings=st.retained_earnings, ebit=_at(st.operating_income, 0),
            market_cap=m.market_cap, revenue=_at(st.revenue, 0), total_assets=_at(st.total_assets, 0),
            total_liabilities=st.total_liabilities)
    _fill_pe(m, st, pr)


def _fill_roic(m: StockMetrics, st: Statements) -> None:
    # Gap-filling only: a supplied roic always wins. Computed here, not in a source,
    # so it works whichever source chain was gated.
    # docs/audits/2026-08-10-roic-proxy-and-edgar-equity-design.md
    if m.roic is None:
        by_year = _roic_by_fiscal_year(st, ROIC_TAX_RATE)
        if by_year:
            m.roic = by_year[max(by_year)]           # newest resolvable fiscal year
            # Never clobber an FMP 5-year average with a shorter EDGAR one.
            if len(by_year) >= 2 and m.roic_5y_avg is None:
                # A 2-3 year average: EDGAR balance sheets carry 2-3 instants. The
                # thresholds.roic band was calibrated on FMP's 5y figure (see the audit above).
                m.roic_5y_avg = sum(by_year.values()) / len(by_year)


def _add_deep_series(m: StockMetrics, st: Statements) -> None:
    # For /deep only; the scorer ignores it.
    series = _financial_series(st)
    if series:
        m.financial_series = series
    m.capex_gap = st.capex_gap if _at(st.free_cash_flow, 0) is None else None
    nopat_ic = _nopat_and_invested_capital(st, ROIC_TAX_RATE)
    if nopat_ic:
        ends = dict(zip(st.fiscal_years or [], st.fiscal_period_end or [], strict=False))
        m.invested_capital_series = [
            {"fiscal_year": fy, "period_end": ends.get(fy), "nopat": nopat,
             "invested_capital": ic}
            for fy, (nopat, ic) in sorted(nopat_ic.items(), reverse=True)]


def _fill_leverage(m: StockMetrics, st: Statements) -> None:
    # Absolute, in the currency of the statements. FMP keeps priority where it set these.
    rev0, oi0, ie0 = _at(st.revenue, 0), _at(st.operating_income, 0), _at(st.interest_expense, 0)
    ebitda0, cash0, debt0 = _at(st.ebitda, 0), _at(st.cash_and_equivalents, 0), _at(st.total_debt, 0)
    if m.revenue is None and rev0 is not None:
        m.revenue = rev0
    if m.cash_and_equivalents is None and cash0 is not None:
        m.cash_and_equivalents = cash0
    # st.ebitda is date-aligned at extraction; do not recombine positionally here.
    if m.ebitda is None and ebitda0 is not None:
        m.ebitda = ebitda0
    if m.interest_coverage is None and oi0 is not None and ie0:
        # edgartools reports InterestExpense as a negative deduction. abs() keeps
        # coverage positive; an operating loss still gives negative coverage.
        m.interest_coverage = oi0 / abs(ie0)
    # EBITDA must be positive: a negative denominator flips the sign, so a leveraged
    # money-loser would read as net cash. The over_leveraged gate's D/E fallback covers it.
    if (m.net_debt_to_ebitda is None and m.ebitda is not None and m.ebitda > 0
            and debt0 is not None and m.cash_and_equivalents is not None):
        m.net_debt_to_ebitda = (debt0 - m.cash_and_equivalents) / m.ebitda


def _fill_yields(m: StockMetrics, st: Statements) -> None:
    """Runs after `_fill_leverage`: enterprise value needs `m.cash_and_equivalents`."""
    # EV/EBIT yield: EBIT = operating income; EV = market_cap + net_debt. USD.
    if m.ebit_ev_yield is None:
        m.ebit_ev_yield = compute_ebit_ev_yield(
            _at(st.operating_income, 0), m.market_cap,
            net_debt_from(_at(st.total_debt, 0), m.cash_and_equivalents))
    # Derived here because it needs market_cap, a price-merge product.
    # shareholder_yield() abstains when all legs or market_cap are absent.
    if m.shareholder_yield is None:
        m.shareholder_yield = shareholder_yield(
            st.dividends_paid, st.repurchases,
            st.debt_repayments, st.debt_issuance, m.market_cap)
    fcf0 = _at(st.free_cash_flow, 0)
    # FMP-gating fallback. Both operands are absolute USD, so no scaling.
    if m.fcf_yield is None and fcf0 is not None and m.market_cap:
        m.fcf_yield = fcf0 / m.market_cap


def _fill_pe(m: StockMetrics, st: Statements, pr: Optional[Price]) -> None:
    # FMP-gating fallback. pe_ttm uses the latest annual EPS as a TTM proxy.
    # pe_vs_history divides the two, so the median takes pe_ttm's source.
    eps, ends = st.diluted_eps, st.fiscal_period_end
    ttm_from_edgar = False
    if m.pe_ttm is None and pr and pr.price and eps and eps[0]:
        ttm_from_edgar = True
        m.pe_ttm = pr.price / eps[0]
        m.pe_median_5y = None
    if (m.pe_median_5y is None and (ttm_from_edgar or m.pe_ttm is None)
            and pr and eps and ends and len(eps) == len(ends)):
        annual_pe = []
        for e, end in zip(eps, ends, strict=True):
            px = _close_near(pr.monthly_closes, end)
            if px and e:
                annual_pe.append(px / e)
        m.pe_median_5y = median_pe(annual_pe)   # None if < 2 points (min_points=2)
    m.pe_is_last_year = ttm_from_edgar


def _split_since_annual(m: StockMetrics, snap: TickerSnapshot) -> Optional[float]:
    """New shares per old share, when a split came after the last annual report: 8.0 for 8-for-1,
    0.5 for a 1-for-2 reverse split. None unless the vendor's EPS for the same year and the current
    share count both show the same split."""
    f, st = snap.fundamentals, snap.statements
    eps, shares = (_at(st.diluted_eps, 0), _at(st.diluted_shares, 0)) if st else (None, None)
    if f is None or not f.eps_last_year or not eps or not shares or not m.price or not m.market_cap:
        return None
    ratio, count = eps / f.eps_last_year, m.market_cap / m.price / shares
    if ratio <= 0 or count <= 0:
        return None
    big = max(ratio, 1 / ratio)
    split = 1.5 if abs(big / 1.5 - 1) <= _SPLIT_EPS_TOL else float(round(big))
    if split < 1.5 or abs(big / split - 1) > _SPLIT_EPS_TOL:
        return None
    split = split if ratio > 1 else 1 / split
    return split if 1 / _EPS_BASIS_RATIO <= count / split <= _EPS_BASIS_RATIO else None


def _on_current_shares(st: Statements, split: float) -> Statements:
    """EDGAR per-share rows stay on the old share basis until the next 10-K; prices do not."""
    return dataclasses.replace(st, diluted_eps=[e if e is None else e / split for e in st.diluted_eps],
                   diluted_shares=[n if n is None else n * split for n in st.diluted_shares])


_SPLIT_EPS_TOL = 0.02       # vendor EPS rounding
# A larger gap between two sources for the same year's EPS means a different share basis
# or a different year.
_EPS_BASIS_RATIO = 1.25


def _fill_pe_12m(m: StockMetrics, snap: TickerSnapshot) -> None:
    """The display P/E beside a last-year `pe_ttm`. The scored field does not change."""
    f, st = snap.fundamentals, snap.statements
    if not m.pe_is_last_year:
        return
    ours = _at(st.diluted_eps, 0) if st else None
    if f is None or not m.price or not f.eps_ttm or not f.eps_last_year or not ours:
        return
    ratio = f.eps_last_year / ours
    if 1 / _EPS_BASIS_RATIO <= ratio <= _EPS_BASIS_RATIO:
        m.pe_12m = m.price / f.eps_ttm


def _add_short_interest(m: StockMetrics, si: ShortInterest, as_of: str) -> None:
    dtc = si.days_to_cover
    m.days_to_cover = dtc if (dtc is not None and dtc < _DTC_SENTINEL) else None
    if si.short_shares is not None and m.market_cap and m.price:
        shares_out = m.market_cap / m.price
        pct = si.short_shares / shares_out if shares_out else None
        if pct is not None and 0.0 <= pct <= _MAX_PLAUSIBLE_SHORT_PCT:
            m.short_pct_outstanding = pct
    if (si.short_shares is not None and si.prev_short_shares is not None
            and not si.split_flag):
        m.short_interest_rising = si.short_shares > si.prev_short_shares
    m.short_data_age_days = _age_days(as_of, si.settlement_date)


def _add_social(m: StockMetrics, soc: SocialSentiment, as_of: str) -> None:
    m.social_mentions = soc.mentions
    if soc.mentions is not None and soc.mentions_24h_ago is not None:
        m.social_mentions_rising = soc.mentions > soc.mentions_24h_ago
    if soc.mentions is not None and soc.mentions_24h_ago:
        m.social_mention_delta_pct = (soc.mentions - soc.mentions_24h_ago) / soc.mentions_24h_ago
    m.social_data_age_days = _age_days(as_of, soc.as_of)


def _add_gov_contracts(m: StockMetrics, gc: GovContracts) -> None:
    m.gov_contract_ttm_usd = gc.ttm_obligated
    m.gov_contract_prior_ttm_usd = gc.prior_ttm_obligated
    m.gov_contract_match_confidence = gc.match_confidence
    m.gov_contract_recipient_count = gc.recipient_count
    m.gov_contract_truncated = gc.truncated
    m.gov_contract_total_txns = gc.total_txns
    prior = gc.prior_ttm_obligated
    if gc.ttm_obligated is not None and prior is not None and prior > 0:
        # > 0 excludes a zero or negative prior, which would flip the sign or blow up the ratio.
        m.gov_contract_yoy_growth = (gc.ttm_obligated - prior) / prior
    if gc.ttm_obligated is not None and m.revenue and not m.foreign_currency:  # truthy excludes 0/None
        m.gov_contract_to_revenue = gc.ttm_obligated / m.revenue


def _add_lobbying(m: StockMetrics, lb: Lobbying) -> None:
    m.lobbying_ttm_usd = lb.ttm_spend
    m.lobbying_registrant_count = lb.registrant_count
    m.lobbying_match_confidence = lb.match_confidence
    m.lobbying_truncated = lb.truncated
    m.lobbying_total_filings = lb.total_filings
    if lb.ttm_spend is not None and lb.prior_ttm_spend:  # truthy excludes 0
        m.lobbying_yoy_growth = (
            (lb.ttm_spend - lb.prior_ttm_spend) / lb.prior_ttm_spend)


def _add_news(m: StockMetrics, nf: NewsFlow, as_of: str) -> None:
    m.news_count_7d = nf.count_recent
    m.news_truncated = nf.truncated
    # rising only when prior is reliable (None when the free-tier cap truncated it)
    if nf.count_recent is not None and nf.count_prior is not None:
        m.news_flow_rising = nf.count_recent > nf.count_prior
    m.news_data_age_days = _age_days(as_of, nf.latest_dt)


def _add_earnings(m: StockMetrics, e: Earnings, events: Optional[Events],
                  as_of: str) -> None:
    if e.quarters:
        m.earnings_quarters = e.quarters
        if e.beats is not None:
            m.earnings_beats = e.beats
    if e.recent_surprise_pcts:
        m.earnings_avg_surprise_pct = sum(e.recent_surprise_pcts) / len(e.recent_surprise_pcts)
    m.earnings_last_surprise_pct = e.last_surprise_pct
    # _age_days returns as_of - other, so negate to get days until next_date.
    days = _age_days(as_of, e.next_date)
    if days is not None:
        m.earnings_days_to_next = -days
    # SUE denominator. None below the min-quarters floor, which also guards the scoring SUE leg.
    m.earnings_surprise_dispersion = surprise_dispersion(e.recent_surprise_pcts)
    # Anchor on the past report so SUE decay never leaks the next one. When Finnhub's
    # date is the quarter-end proxy, refine with the EDGAR 10-Q/10-K filed date:
    # quarter_end <= announcement <= filed, so max() is never worse than either proxy.
    # Exact forms only: a 10-Q/A or an unrelated 8-K would wrongly freshen the anchor.
    anchor = e.last_report_date
    if e.last_report_date_estimated and events is not None:
        filed = events.last_report_filed
        if filed and (anchor is None or filed > anchor):
            anchor = filed
    m.earnings_days_since_last_report = _age_days(as_of, anchor)


def _add_events(m: StockMetrics, ev: Events) -> None:
    m.recent_8k = ev.recent_8k
    m.activist_13d = ev.activist_13d
    m.passive_13g = ev.passive_13g
    m.planned_insider_sale_144 = ev.planned_insider_sale_144
    m.late_filing = ev.late_filing
    m.shelf_offering = ev.shelf_offering
    m.sec_comment_letter = ev.sec_comment_letter
    m.restatement_8k = ev.restatement_8k
    m.auditor_change = ev.auditor_change
    m.listing_deficiency = ev.listing_deficiency
    m.filing_events = [dataclasses.asdict(e) for e in ev.recent]


def snapshot_to_metrics(snap: TickerSnapshot) -> StockMetrics:
    """Map a harness TickerSnapshot onto the flat StockMetrics that scoring.score()
    consumes. Pure (no I/O). Absent inputs stay None so the scorer redistributes
    their weight. Derives the growth, stability and yield fields from the
    snapshot's raw sections via `shortlist.stats`. `eps_revision` stays None.

    The order matters: a later section reads fields that an earlier one set."""
    m = StockMetrics(ticker=snap.ticker)
    if snap.profile:
        _add_profile(m, snap.profile)
    if snap.fundamentals:
        _add_fundamentals(m, snap.fundamentals)
    if snap.price:
        _add_price(m, snap.price)
    if snap.analyst:
        _add_analyst(m, snap.analyst)
    if snap.insider:
        _add_insider(m, snap.insider)
    if snap.statements:
        st = snap.statements
        m.foreign_currency = st.statement_currency if st.statement_currency not in (None, "USD") else None
        m.share_split = None if m.foreign_currency else _split_since_annual(m, snap)
        if m.share_split:
            st = _on_current_shares(st, m.share_split)
        _add_statements(m, st, snap.price)
        _fill_pe_12m(m, dataclasses.replace(snap, statements=st))
    if snap.short_interest:
        _add_short_interest(m, snap.short_interest, snap.as_of)
    if snap.social:
        _add_social(m, snap.social, snap.as_of)
    if snap.gov_contracts:
        _add_gov_contracts(m, snap.gov_contracts)
    if snap.lobbying:
        _add_lobbying(m, snap.lobbying)
    if snap.news:
        _add_news(m, snap.news, snap.as_of)
    if snap.earnings:
        _add_earnings(m, snap.earnings, snap.events, snap.as_of)
    if snap.events is not None:
        _add_events(m, snap.events)
    return m
