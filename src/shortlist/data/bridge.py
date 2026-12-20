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
from .models import TickerSnapshot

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


def snapshot_to_metrics(snap: TickerSnapshot) -> StockMetrics:  # noqa: C901 — order-dependent pipeline; a split was measured and rejected (docs/audits/README.md)
    """Map a harness TickerSnapshot onto the flat StockMetrics that scoring.score()
    consumes. Pure (no I/O). Absent inputs stay None so the scorer redistributes
    their weight. Derives the growth, stability and yield fields from the
    snapshot's raw sections via `shortlist.stats`. `eps_revision` stays None."""
    m = StockMetrics(ticker=snap.ticker)

    p = snap.profile
    if p:
        m.name = p.name
        m.sector = p.sector
        m.sic = p.sic
        m.market_cap = p.market_cap

    f = snap.fundamentals
    if f:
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

    pr = snap.price
    if pr:
        m.price = pr.price
        m.price_vs_200dma = pr.price_vs_200dma()
        m.rel_strength_6m = pr.rel_strength_6m
        m.residual_momentum = pr.residual_momentum
        m.realized_vol = pr.realized_vol
        m.max_drawdown = pr.max_drawdown
        m.pct_to_52w_high = pr.pct_to_52w_high
        m.max_daily_return = pr.max_daily_return
        m.vol_scaled_momentum = pr.vol_scaled_momentum

    a = snap.analyst
    if a:
        m.target_median = a.target_median
        m.rating_buy = a.buy
        m.rating_hold = a.hold
        m.rating_sell = a.sell
        m.rating_months = a.rating_months
        m.rating_buy_delta = a.buy_delta
        m.rating_hold_delta = a.hold_delta
        m.rating_sell_delta = a.sell_delta

    ins = snap.insider
    if ins:
        m.insider_net_6m = ins.net_value_6m
        m.insider_sentiment = ins.sentiment_mspr
        m.insider_distinct_buyers = ins.distinct_buyers
        m.insider_role_weighted_buy_value = ins.role_weighted_buy_value
        m.insider_planned_sell_value = ins.planned_sell_value
        if ins.recent:   # compact, for /deep
            m.insider_recent = [
                {"date": t.date, "name": t.name, "role": t.role,
                 "kind": t.kind, "value": t.value} for t in ins.recent]

    st = snap.statements
    if st:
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
        m.piotroski_f, m.piotroski_f_legs = piotroski_f(
            net_income=st.net_income, ocf=st.operating_cash_flow,
            total_debt=st.total_debt, gross_profit=st.gross_profit,
            revenue=st.revenue,
        )
        # For /deep only; the scorer ignores it.
        series = _financial_series(st)
        if series:
            m.financial_series = series
        nopat_ic = _nopat_and_invested_capital(st, ROIC_TAX_RATE)
        if nopat_ic:
            ends = dict(zip(st.fiscal_years or [], st.fiscal_period_end or [], strict=False))
            m.invested_capital_series = [
                {"fiscal_year": fy, "period_end": ends.get(fy), "nopat": nopat,
                 "invested_capital": ic}
                for fy, (nopat, ic) in sorted(nopat_ic.items(), reverse=True)]
        m.dividends_paid, m.repurchases = st.dividends_paid, st.repurchases
        fcf0 = st.free_cash_flow[0] if st.free_cash_flow else None
        if st.free_cash_flow:
            m.fcf_positive = (fcf0 > 0) if fcf0 is not None else None
        # Leverage / coverage, absolute USD. FMP keeps priority where it set these.
        rev0 = st.revenue[0] if st.revenue else None
        if m.revenue is None and rev0 is not None:
            m.revenue = rev0
        oi0 = st.operating_income[0] if st.operating_income else None
        ie0 = st.interest_expense[0] if st.interest_expense else None
        ebitda0 = st.ebitda[0] if st.ebitda else None
        cash0 = st.cash_and_equivalents[0] if st.cash_and_equivalents else None
        debt0 = st.total_debt[0] if st.total_debt else None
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
        # EV/EBIT yield: EBIT = operating income; EV = market_cap + net_debt. USD.
        if m.ebit_ev_yield is None:
            m.ebit_ev_yield = compute_ebit_ev_yield(
                oi0, m.market_cap, net_debt_from(debt0, m.cash_and_equivalents))
        # Derived here because it needs market_cap, a price-merge product.
        # shareholder_yield() abstains when all legs or market_cap are absent.
        if m.shareholder_yield is None:
            m.shareholder_yield = shareholder_yield(
                st.dividends_paid, st.repurchases,
                st.debt_repayments, st.debt_issuance, m.market_cap)
        ends0 = st.fiscal_period_end[0] if st.fiscal_period_end else None
        if st.balance_sheet_end is not None and st.balance_sheet_end == ends0:
            m.altman_z = altman_z(
                current_assets=st.current_assets, current_liabilities=st.current_liabilities,
                retained_earnings=st.retained_earnings, ebit=oi0, market_cap=m.market_cap,
                revenue=rev0, total_assets=st.total_assets[0] if st.total_assets else None,
                total_liabilities=st.total_liabilities)
        # FMP-gating fallback. Both operands are absolute USD, so no scaling.
        if m.fcf_yield is None and fcf0 is not None and m.market_cap:
            m.fcf_yield = fcf0 / m.market_cap
        # FMP-gating fallback. pe_ttm uses the latest annual EPS as a TTM proxy.
        # pe_vs_history divides the two, so the median takes pe_ttm's source. After a split,
        # EDGAR EPS stays on the old share basis until the next 10-K; FMP restates at once.
        eps, ends = st.diluted_eps, st.fiscal_period_end
        ttm_from_edgar = m.pe_ttm is None and bool(pr and pr.price and eps and eps[0])
        if ttm_from_edgar:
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

    si = snap.short_interest
    if si:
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
        m.short_data_age_days = _age_days(snap.as_of, si.settlement_date)

    soc = snap.social
    if soc:
        # The apewisdom leaf computes the parallel WsbMention fields. Keep both
        # derivations in lockstep.
        m.social_mentions = soc.mentions
        m.social_rank = soc.rank
        if soc.mentions is not None and soc.mentions_24h_ago is not None:
            m.social_mentions_rising = soc.mentions > soc.mentions_24h_ago
        if soc.mentions is not None and soc.mentions_24h_ago:
            m.social_mention_delta_pct = (soc.mentions - soc.mentions_24h_ago) / soc.mentions_24h_ago
        m.social_data_age_days = _age_days(snap.as_of, soc.as_of)

    # Must run after the statements block: the materiality ratio needs m.revenue.
    gc = snap.gov_contracts
    if gc:
        m.gov_contract_ttm_usd = gc.ttm_obligated
        m.gov_contract_prior_ttm_usd = gc.prior_ttm_obligated
        m.gov_contract_award_count = gc.award_count_ttm
        m.gov_contract_match_confidence = gc.match_confidence
        m.gov_contract_recipient_count = gc.recipient_count
        m.gov_contract_truncated = gc.truncated
        m.gov_contract_total_txns = gc.total_txns
        if gc.ttm_obligated is not None and (gc.prior_ttm_obligated or 0) > 0:
            # > 0 excludes a zero or negative prior, which would flip the sign or blow up the ratio.
            m.gov_contract_yoy_growth = (
                (gc.ttm_obligated - gc.prior_ttm_obligated) / gc.prior_ttm_obligated)
        if gc.ttm_obligated is not None and m.revenue:  # truthy excludes 0/None
            m.gov_contract_to_revenue = gc.ttm_obligated / m.revenue
        # Age from the newest captured action date; falls back to the query date.
        m.gov_contract_data_age_days = _age_days(snap.as_of, gc.latest_action or gc.as_of)
    lb = snap.lobbying
    if lb:
        m.lobbying_ttm_usd = lb.ttm_spend
        m.lobbying_prior_ttm_usd = lb.prior_ttm_spend
        m.lobbying_filing_count = lb.filing_count_ttm
        m.lobbying_registrant_count = lb.registrant_count
        m.lobbying_match_confidence = lb.match_confidence
        m.lobbying_truncated = lb.truncated
        m.lobbying_total_filings = lb.total_filings
        if lb.ttm_spend is not None and lb.prior_ttm_spend:  # truthy excludes 0
            m.lobbying_yoy_growth = (
                (lb.ttm_spend - lb.prior_ttm_spend) / lb.prior_ttm_spend)
        m.lobbying_data_age_days = _age_days(snap.as_of, lb.latest_filing or lb.as_of)
    nf = snap.news
    if nf:
        m.news_count_7d = nf.count_recent
        m.news_count_prior_7d = nf.count_prior
        m.news_count_30d = nf.count_window
        m.news_truncated = nf.truncated
        # rising only when prior is reliable (None when the free-tier cap truncated it)
        if nf.count_recent is not None and nf.count_prior is not None:
            m.news_flow_rising = nf.count_recent > nf.count_prior
        m.news_data_age_days = _age_days(snap.as_of, nf.latest_dt)
    e = snap.earnings
    if e:
        if e.quarters:
            m.earnings_quarters = e.quarters
            if e.beats is not None:
                m.earnings_beats = e.beats
                m.earnings_beat_rate = e.beats / e.quarters
        if e.recent_surprise_pcts:
            m.earnings_avg_surprise_pct = sum(e.recent_surprise_pcts) / len(e.recent_surprise_pcts)
        m.earnings_last_surprise_pct = e.last_surprise_pct
        # _age_days returns as_of - other, so negate to get days until next_date.
        days = _age_days(snap.as_of, e.next_date)
        if days is not None:
            m.earnings_days_to_next = -days
        # SUE denominator. None below the min-quarters floor, which also guards the scoring SUE leg.
        m.earnings_surprise_dispersion = surprise_dispersion(e.recent_surprise_pcts)
        # Anchor on the past report so SUE decay never leaks the next one. When Finnhub's
        # date is the quarter-end proxy, refine with the EDGAR 10-Q/10-K filed date:
        # quarter_end <= announcement <= filed, so max() is never worse than either proxy.
        # Exact forms only: a 10-Q/A or an unrelated 8-K would wrongly freshen the anchor.
        anchor = e.last_report_date
        if e.last_report_date_estimated and snap.events is not None:
            filed = snap.events.last_report_filed
            if filed and (anchor is None or filed > anchor):
                anchor = filed
        m.earnings_days_since_last_report = _age_days(snap.as_of, anchor)

    ev = snap.events
    if ev is not None:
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

    return m
