import pytest

from shortlist.models import StockMetrics
from shortlist.data.models import (
    Analyst, Fundamentals, Insider, Price, Profile, Statements, TickerSnapshot,
)
from shortlist.data.bridge import snapshot_to_metrics


def test_new_risk_fields_default_none():
    assert StockMetrics(ticker="X").realized_vol is None
    assert StockMetrics(ticker="X").max_drawdown is None
    assert Price().realized_vol is None
    assert Price().max_drawdown is None


def _full_snapshot() -> TickerSnapshot:
    return TickerSnapshot(
        ticker="AAA",
        profile=Profile(name="Triple A", sector="Tech", market_cap=1.0e11),
        fundamentals=Fundamentals(
            pe_ttm=20.0, pe_median_5y=28.0, peg=1.5, fcf_yield=0.05,
            roe=0.30, roic=0.25, roic_5y_avg=0.21,
            gross_margin=0.45, net_margin=0.22, debt_to_equity=0.4,
            interest_coverage=12.0,
        ),
        statements=Statements(
            fiscal_years=[2025, 2024, 2023],
            revenue=[100.0, 90.0, 80.0],
            gross_profit=[45.0, 40.0, 36.0],   # margins ~0.45/0.444/0.45 -> stable
            net_income=[22.0, 20.0, 18.0],
            free_cash_flow=[10.0, 8.0, 7.0],   # most-recent positive
            total_debt=[40.0, 40.0, 40.0],
            total_equity=[100.0, 90.0, 80.0],
        ),
        analyst=Analyst(target_median=120.0, buy=15, hold=3, sell=1),
        insider=Insider(net_value_6m=-500_000.0, sentiment_mspr=0.1),
        price=Price(price=100.0, ma200=80.0, rel_strength_6m=0.06,
                    realized_vol=0.22, max_drawdown=-0.14),
    )


def test_bridge_maps_direct_fields():
    m = snapshot_to_metrics(_full_snapshot())
    assert m.ticker == "AAA"
    assert m.name == "Triple A" and m.sector == "Tech"
    assert m.market_cap == 1.0e11 and m.price == 100.0
    assert m.pe_ttm == 20.0 and m.peg == 1.5 and m.fcf_yield == 0.05
    assert m.pe_median_5y == 28.0
    assert m.roe == 0.30 and m.roic == 0.25 and m.roic_5y_avg == 0.21
    assert m.gross_margin == 0.45 and m.net_margin == 0.22
    assert m.debt_to_equity == 0.4 and m.interest_coverage == 12.0
    assert m.target_median == 120.0
    assert (m.rating_buy, m.rating_hold, m.rating_sell) == (15, 3, 1)
    assert m.insider_net_6m == -500_000.0 and m.insider_sentiment == 0.1
    assert m.realized_vol == 0.22 and m.max_drawdown == -0.14


def test_bridge_computes_price_vs_200dma():
    m = snapshot_to_metrics(_full_snapshot())
    assert abs(m.price_vs_200dma - (100.0 / 80.0 - 1.0)) < 1e-9
    assert m.rel_strength_6m == 0.06


def test_bridge_derives_stability_and_fcf_positive():
    m = snapshot_to_metrics(_full_snapshot())
    assert m.gross_margin_stability is not None and m.gross_margin_stability > 0.95
    assert m.fcf_positive is True


def test_bridge_fcf_positive_false_when_recent_negative():
    snap = _full_snapshot()
    snap.statements.free_cash_flow = [-5.0, 8.0, 7.0]
    assert snapshot_to_metrics(snap).fcf_positive is False


def test_bridge_derives_per_share_eps_cagr_and_share_count_trend():
    snap = _full_snapshot()
    # Diluted EPS rising, share count FALLING (a buyback compounder): newest-first.
    snap.statements.diluted_eps = [5.0, 4.0, 3.0]
    snap.statements.diluted_shares = [900.0, 950.0, 1000.0]
    m = snapshot_to_metrics(snap)
    # per-share EPS CAGR over 3->5 across 2 periods = (5/3)**0.5 - 1
    assert m.eps_cagr_ps == pytest.approx((5.0 / 3.0) ** 0.5 - 1.0)
    # buybacks => negative share-count CAGR: (900/1000)**0.5 - 1
    assert m.share_count_cagr == pytest.approx((900.0 / 1000.0) ** 0.5 - 1.0)
    assert m.share_count_cagr < 0


def test_bridge_share_count_cagr_none_without_series():
    # The default snapshot has no diluted_shares -> field stays None (redistributed).
    assert snapshot_to_metrics(_full_snapshot()).share_count_cagr is None


def test_bridge_maps_annual_history_fields():
    m = snapshot_to_metrics(_full_snapshot())
    assert m.pe_median_5y == 28.0      # harness now fetches annual ratios
    assert m.roic_5y_avg == 0.21       # harness now computes 5y roic average
    # pe_vs_history() = pe_median_5y / pe_ttm - 1 = 28/20 - 1 = 0.4
    assert abs(m.pe_vs_history() - 0.4) < 1e-9


def test_bridge_remaining_parity_gap_is_none():
    m = snapshot_to_metrics(_full_snapshot())
    assert m.eps_revision is None      # out of scope (Alpha Vantage)


def test_bridge_history_fields_none_when_fundamentals_lack_them():
    snap = _full_snapshot()
    snap.fundamentals.pe_median_5y = None
    snap.fundamentals.roic_5y_avg = None
    m = snapshot_to_metrics(snap)
    assert m.pe_median_5y is None and m.roic_5y_avg is None
    assert m.pe_vs_history() is None   # follows from pe_median_5y being None


def test_bridge_empty_snapshot_does_not_raise():
    m = snapshot_to_metrics(TickerSnapshot(ticker="ZZZ"))
    assert m.ticker == "ZZZ"
    assert m.price is None and m.roe is None
    assert m.gross_margin_stability is None and m.fcf_positive is None


def test_bridge_derives_fcf_yield_from_edgar_when_fmp_absent():
    # Absolute USD on BOTH sides (verified EDGAR units) -> quotient is a fraction.
    snap = TickerSnapshot(
        ticker="GEV",
        profile=Profile(market_cap=20_000_000_000.0),       # $20B
        fundamentals=Fundamentals(fcf_yield=None),           # FMP gated -> no fcf_yield
        statements=Statements(free_cash_flow=[1_000_000_000.0]),  # $1B FCF
    )
    m = snapshot_to_metrics(snap)
    assert m.fcf_yield == pytest.approx(0.05)                # 1e9 / 20e9


def test_bridge_keeps_fmp_fcf_yield_when_present():
    snap = TickerSnapshot(
        ticker="AAPL",
        profile=Profile(market_cap=20_000_000_000.0),
        fundamentals=Fundamentals(fcf_yield=0.03),
        statements=Statements(free_cash_flow=[1_000_000_000.0]),
    )
    assert snapshot_to_metrics(snap).fcf_yield == 0.03       # FMP wins, no override


from shortlist.data.bridge import _close_near


def test_close_near_exact_match():
    closes = [["2024-01-15", 100.0], ["2024-01-31", 105.0], ["2024-02-15", 102.0]]
    assert _close_near(closes, "2024-01-31") == 105.0


def test_close_near_picks_nearest_when_no_exact():
    closes = [["2024-01-15", 100.0], ["2024-02-15", 102.0]]
    # 2024-01-31 is 16d from Jan-15, 15d from Feb-15 -> Feb-15
    assert _close_near(closes, "2024-01-31") == 102.0


def test_close_near_empty_and_none_safe():
    assert _close_near([], "2024-01-31") is None
    assert _close_near([["2024-02-15", 102.0]], "garbage") is None
    assert _close_near([["2024-01-15", None], ["2024-02-15", 102.0]], "2024-01-31") == 102.0


def test_bridge_derives_pe_history_from_edgar_eps_and_yahoo_closes():
    from shortlist.data.bridge import snapshot_to_metrics
    snap = TickerSnapshot(
        ticker="GEV",
        fundamentals=Fundamentals(pe_ttm=None, pe_median_5y=None),
        statements=Statements(
            diluted_eps=[10.0, 8.0, 7.0],
            fiscal_period_end=["2024-12-31", "2023-12-31", "2022-12-31"],
        ),
        price=Price(
            price=200.0,
            monthly_closes=[["2022-12-29", 105.0], ["2023-12-29", 120.0], ["2024-12-31", 180.0]],
        ),
    )
    m = snapshot_to_metrics(snap)
    assert m.pe_ttm == pytest.approx(20.0)               # 200 / 10 (latest annual EPS)
    # annual PEs: 180/10=18, 120/8=15, 105/7=15 -> median = 15
    assert m.pe_median_5y == pytest.approx(15.0)
    assert m.pe_vs_history() == pytest.approx(15.0 / 20.0 - 1)


def test_bridge_pe_history_degrades_to_none_without_prices():
    from shortlist.data.bridge import snapshot_to_metrics
    snap = TickerSnapshot(
        ticker="GEV",
        fundamentals=Fundamentals(pe_ttm=None, pe_median_5y=None),
        statements=Statements(diluted_eps=[10.0], fiscal_period_end=["2024-12-31"]),
        price=Price(price=None, monthly_closes=[]),
    )
    m = snapshot_to_metrics(snap)
    assert m.pe_median_5y is None
    assert m.pe_ttm is None


def test_bridge_keeps_fmp_pe_when_present():
    from shortlist.data.bridge import snapshot_to_metrics
    snap = TickerSnapshot(
        ticker="AAPL",
        fundamentals=Fundamentals(pe_ttm=30.0, pe_median_5y=25.0),
        statements=Statements(diluted_eps=[10.0], fiscal_period_end=["2024-12-31"]),
        price=Price(price=200.0, monthly_closes=[["2024-12-31", 180.0]]),
    )
    m = snapshot_to_metrics(snap)
    assert (m.pe_ttm, m.pe_median_5y) == (30.0, 25.0)    # FMP untouched


# A 10-for-1 split after the last 10-K: EDGAR EPS is still pre-split (10.0 = 1.0 post-split)
# while the closes and FMP are post-split. EDGAR pairs agree with each other; mixed pairs do not.
_SPLIT_STMTS = dict(diluted_eps=[10.0, 8.0], fiscal_period_end=["2024-12-31", "2023-12-31"])
_SPLIT_PRICE = dict(price=20.0, monthly_closes=[["2023-12-29", 16.0], ["2024-12-31", 18.0]])


def test_bridge_skips_the_edgar_pe_median_when_pe_ttm_is_from_fmp():
    m = snapshot_to_metrics(TickerSnapshot(
        ticker="X",
        fundamentals=Fundamentals(pe_ttm=20.0, pe_median_5y=None),
        statements=Statements(**_SPLIT_STMTS), price=Price(**_SPLIT_PRICE)))
    assert m.pe_ttm == 20.0
    assert m.pe_median_5y is None
    assert m.pe_vs_history() is None


def test_bridge_uses_the_edgar_pe_median_when_pe_ttm_is_from_edgar():
    m = snapshot_to_metrics(TickerSnapshot(
        ticker="X",
        fundamentals=Fundamentals(pe_ttm=None, pe_median_5y=20.0),
        statements=Statements(**_SPLIT_STMTS), price=Price(**_SPLIT_PRICE)))
    assert m.pe_ttm == pytest.approx(2.0)                 # 20 / 10
    assert m.pe_median_5y == pytest.approx(1.9)           # median([18/10, 16/8])
    assert m.pe_vs_history() == pytest.approx(1.9 / 2.0 - 1)


def test_bridge_keeps_the_fmp_pe_median_for_display_without_any_pe_ttm():
    m = snapshot_to_metrics(TickerSnapshot(
        ticker="X", fundamentals=Fundamentals(pe_ttm=None, pe_median_5y=20.0)))
    assert m.pe_ttm is None and m.pe_median_5y == 20.0


from shortlist.data.models import ShortInterest


def _snap_with_si(**si_kwargs):
    from shortlist.data.models import Profile, Price
    return TickerSnapshot(
        ticker="AAA", as_of="2026-06-01T00:00:00+00:00",
        profile=Profile(market_cap=1.0e10), price=Price(price=100.0),
        short_interest=ShortInterest(settlement_date="2026-05-15", **si_kwargs),
    )


def test_bridge_short_pct_outstanding_and_dtc():
    # shares_out = 1e10/100 = 1e8; short 1e7 => 10% of outstanding
    m = snapshot_to_metrics(_snap_with_si(short_shares=1.0e7, prev_short_shares=9.0e6, days_to_cover=4.2))
    assert abs(m.short_pct_outstanding - 0.10) < 1e-9
    assert m.days_to_cover == 4.2
    assert m.short_interest_rising is True
    assert m.short_data_age_days == 17        # 2026-06-01 minus 2026-05-15


def test_bridge_dtc_sentinel_dropped():
    m = snapshot_to_metrics(_snap_with_si(short_shares=1.0e7, days_to_cover=999.99))
    assert m.days_to_cover is None


def test_bridge_short_pct_sanity_clamp():
    # short > 60% of outstanding => denominator suspect (ADR/dual-class) => dropped
    m = snapshot_to_metrics(_snap_with_si(short_shares=9.0e7))   # 90% of 1e8
    assert m.short_pct_outstanding is None


def test_bridge_rising_none_across_split():
    m = snapshot_to_metrics(_snap_with_si(short_shares=1.0e7, prev_short_shares=9.0e6, split_flag=True))
    assert m.short_interest_rising is None


def test_bridge_no_short_interest_leaves_fields_none():
    m = snapshot_to_metrics(_full_snapshot())   # defined earlier in tests/test_bridge.py; has no short_interest
    assert m.short_pct_outstanding is None and m.days_to_cover is None


def test_bridge_populates_piotroski_from_statements():
    from shortlist.data.bridge import snapshot_to_metrics
    from shortlist.data.models import TickerSnapshot, Statements
    st = Statements(
        fiscal_years=[2022, 2021],
        revenue=[1300, 1100], gross_profit=[700, 560],
        net_income=[160, 120], operating_cash_flow=[240, 200],
        total_debt=[300, 350],   # equity not used by the asset-free Core-6
        fiscal_period_end=["2022-12-31", "2021-12-31"],
    )
    snap = TickerSnapshot(ticker="T", statements=st)
    m = snapshot_to_metrics(snap)
    assert (m.piotroski_f, m.piotroski_f_legs) == (6, 6)


def test_financial_series_defaults_none():
    assert StockMetrics(ticker="X").financial_series is None


def test_financial_series_helper_newest_first_and_shaped():
    from shortlist.data.bridge import _financial_series
    st = Statements(
        fiscal_years=[2025, 2024],
        fiscal_period_end=["2025-09-28", "2024-09-30"],
        revenue=[100.0, 90.0], gross_profit=[45.0, 40.0],
        net_income=[22.0, 20.0], operating_cash_flow=[30.0, 28.0],
        free_cash_flow=[10.0, 8.0], diluted_eps=[6.08, 6.11],
        total_debt=[40.0, 41.0], diluted_shares=[15.0, 15.4],
    )
    out = _financial_series(st)
    assert len(out) == 2
    assert out[0]["fiscal_year"] == 2025          # newest-first preserved
    assert out[0]["revenue"] == 100.0 and out[0]["gross_profit"] == 45.0
    assert out[0]["diluted_eps"] == 6.08 and out[0]["total_debt"] == 40.0
    assert out[1]["fiscal_year"] == 2024


def test_financial_series_helper_ragged_is_none_safe():
    from shortlist.data.bridge import _financial_series
    st = Statements(fiscal_years=[2025, 2024], revenue=[100.0])  # shorter revenue
    out = _financial_series(st)
    assert len(out) == 2
    assert out[0]["revenue"] == 100.0
    assert out[1]["revenue"] is None              # ragged -> None, no IndexError
    assert out[1]["gross_profit"] is None


def test_financial_series_helper_empty_statements_is_empty_list():
    from shortlist.data.bridge import _financial_series
    assert _financial_series(Statements()) == []   # all-empty lists -> []


def test_bridge_populates_financial_series():
    snap = _full_snapshot()
    snap.statements.fiscal_period_end = ["2025-09-28", "2024-09-30", "2023-09-30"]
    m = snapshot_to_metrics(snap)
    assert m.financial_series is not None
    assert m.financial_series[0]["fiscal_year"] == 2025      # newest-first
    assert m.financial_series[0]["revenue"] == 100.0
    assert m.financial_series[0]["gross_profit"] == 45.0


def test_bridge_financial_series_none_when_statements_empty():
    # if st: is TRUTHY for an empty Statements() instance, so the assignment guard
    # (if series:) is what keeps the field None -- exercise it distinctly.
    snap = _full_snapshot()
    snap.statements = Statements()
    assert snapshot_to_metrics(snap).financial_series is None


def test_bridge_financial_series_none_when_no_statements():
    snap = _full_snapshot()
    snap.statements = None
    assert snapshot_to_metrics(snap).financial_series is None


# --- FIX M5: bridge round-trip for the three §2 price-refinement axes --------

def test_bridge_copies_price_refinement_axes():
    from shortlist.data.sources import _normalize_yahoo
    from shortlist.data.bridge import snapshot_to_metrics
    closes = [100.0 * (1.0 + 0.0008 * i) + (1.5 if i % 2 else -1.5) for i in range(300)]
    snap = _normalize_yahoo("AAA", closes, closes)
    m = snapshot_to_metrics(snap)
    assert m.pct_to_52w_high == snap.price.pct_to_52w_high
    assert m.max_daily_return == snap.price.max_daily_return
    assert m.vol_scaled_momentum == snap.price.vol_scaled_momentum
    assert m.pct_to_52w_high is not None        # the trending series populates it


# --- computed ROIC on the FMP-gated path (2026-08-10) -----------------------------------
# docs/audits/2026-08-10-roic-proxy-and-edgar-equity-design.md §5

def _stmt_snap(**kw) -> TickerSnapshot:
    """A snapshot carrying ONLY statements -- i.e. the FMP-gated shape, where no fundamentals
    source supplied a roic."""
    return TickerSnapshot(ticker="AAA", statements=Statements(**kw))


def test_roic_computed_when_no_source_supplied_one():
    m = snapshot_to_metrics(_stmt_snap(
        fiscal_years=[2025, 2024], fiscal_period_end=["2025-12-31", "2024-12-31"],
        operating_income=[1000.0, 900.0], total_debt=[2000.0, 2000.0],
        total_equity=[2000.0, 2000.0]))
    assert m.roic == pytest.approx(1000.0 * 0.75 / 4000.0)      # 0.1875


def test_roic_never_overrides_a_real_supplied_value():
    """Gap-filling only: an FMP-supplied roic always wins, so this cannot degrade a card."""
    snap = _stmt_snap(fiscal_years=[2025], fiscal_period_end=["2025-12-31"],
                      operating_income=[1000.0], total_debt=[2000.0], total_equity=[2000.0])
    snap.fundamentals = Fundamentals(roic=0.42, roic_5y_avg=0.40)
    m = snapshot_to_metrics(snap)
    assert m.roic == 0.42
    assert m.roic_5y_avg == 0.40          # the average must not be clobbered either


def test_roic_none_when_invested_capital_not_positive():
    """Thin-equity buyback compounders: debt+equity can reach or cross zero (MCD's equity is
    negative on real filings). Abstain rather than emit an explosive ratio."""
    assert snapshot_to_metrics(_stmt_snap(
        fiscal_years=[2025], fiscal_period_end=["2025-12-31"],
        operating_income=[1000.0], total_debt=[500.0], total_equity=[-500.0])).roic is None


def test_roic_multi_year_average_needs_two_resolvable_years():
    m2 = snapshot_to_metrics(_stmt_snap(
        fiscal_years=[2025, 2024], fiscal_period_end=["2025-12-31", "2024-12-31"],
        operating_income=[1000.0, 800.0], total_debt=[2000.0, 2000.0],
        total_equity=[2000.0, 2000.0]))
    assert m2.roic_5y_avg == pytest.approx((0.1875 + 0.15) / 2)

    m1 = snapshot_to_metrics(_stmt_snap(
        fiscal_years=[2025], fiscal_period_end=["2025-12-31"],
        operating_income=[1000.0], total_debt=[2000.0], total_equity=[2000.0]))
    assert m1.roic_5y_avg is None          # one year is not durability


def test_roic_skips_years_where_any_input_is_missing():
    """The series have DIFFERENT lengths (real UNH: 3 years of operating income, 2 of debt),
    so a year missing any input must be skipped, not paired with a neighbour's value."""
    m = snapshot_to_metrics(_stmt_snap(
        fiscal_years=[2025, 2024, 2023],
        fiscal_period_end=["2025-12-31", "2024-12-31", "2023-12-31"],
        operating_income=[1000.0, None, 600.0], total_debt=[2000.0, 2000.0, 2000.0],
        total_equity=[2000.0, 2000.0, 2000.0]))
    assert m.roic == pytest.approx(0.1875)                        # 2025 only
    assert m.roic_5y_avg == pytest.approx((0.1875 + 0.1125) / 2)  # 2025 + 2023, NOT 2024


def test_roic_absent_when_equity_series_missing_entirely():
    """EDGAR supplied no equity, so nothing is computable."""
    assert snapshot_to_metrics(_stmt_snap(
        fiscal_years=[2025], fiscal_period_end=["2025-12-31"],
        operating_income=[1000.0], total_debt=[2000.0], total_equity=[])).roic is None


def test_roic_absent_when_no_statements_at_all():
    assert snapshot_to_metrics(TickerSnapshot(ticker="ZZZ")).roic is None


def _pe_snap(monthly_closes, eps, ends, price=100.0):
    return TickerSnapshot(
        ticker="X",
        price=Price(price=price, monthly_closes=monthly_closes),
        statements=Statements(fiscal_years=list(range(2025, 2025 - len(eps), -1)),
                              diluted_eps=eps, fiscal_period_end=ends),
    )


def test_pe_median_5y_ignores_fiscal_ends_outside_the_price_history():
    """`monthly_closes` is ONE point per calendar month, so the nearest legitimate close
    is always within ~a month of the target. A fiscal end far outside the history has no
    close to pair with, and pairing it with the oldest available one invents a P/E from a
    price years away -- `pe_vs_history` is a SCORED value leg (scoring.py:107), so that
    reaches the composite.

    History here starts 2025-06; the 2024 and 2023 fiscal ends sit 6 and 18 months before
    it and must be dropped rather than matched to the 2025-06 close. Before the bound this
    returned 25.0 -- a historical P/E anchor inflated by prices up to two years late."""
    m = snapshot_to_metrics(_pe_snap(
        monthly_closes=[["2025-06-30", 110.0], ["2025-12-31", 120.0]],
        eps=[6.0, 4.0, 2.0],
        ends=["2025-12-31", "2024-12-31", "2023-12-31"]))
    # Only FY2025 pairs (120/6 = 20); one point is below median_pe's min_points=2.
    assert m.pe_median_5y is None


def test_pe_median_5y_keeps_a_close_just_after_fiscal_year_end():
    """The bound must not reject the normal case. Monthly sampling means a fiscal end
    routinely lands weeks from the nearest point -- here FY2024 ends 2024-12-31 and the
    nearest close is 2025-01-31, 31 days later, which is a legitimate year-end proxy."""
    m = snapshot_to_metrics(_pe_snap(
        monthly_closes=[["2025-01-31", 100.0], ["2025-12-31", 120.0]],
        eps=[6.0, 4.0],
        ends=["2025-12-31", "2024-12-31"]))
    assert m.pe_median_5y == pytest.approx(22.5)   # median([120/6, 100/4])


def test_pe_median_5y_still_pairs_ends_inside_the_history():
    m = snapshot_to_metrics(_pe_snap(
        monthly_closes=[["2023-12-29", 60.0], ["2024-12-31", 84.0], ["2025-12-31", 120.0]],
        eps=[6.0, 4.0, 2.0],
        ends=["2025-12-31", "2024-12-31", "2023-12-31"]))
    assert m.pe_median_5y == pytest.approx(21.0)   # median([20, 21, 30])


def _annual_pe_snapshot(**fundamentals):
    """Gartner, 2026-12-25: FMP gives no P/E, so the bridge uses the EPS of fiscal 2025."""
    return TickerSnapshot(
        ticker="IT", fundamentals=Fundamentals(**fundamentals),
        statements=Statements(diluted_eps=[9.65, 16.0], fiscal_period_end=["2025-12-31", "2024-12-31"]),
        price=Price(price=175.25, monthly_closes=[["2024-12-31", 480.0], ["2025-12-31", 250.0]]))


def test_the_display_pe_uses_the_last_12_months_and_the_score_input_does_not_move():
    m = snapshot_to_metrics(_annual_pe_snapshot(eps_ttm=14.0251, eps_last_year=9.6453))
    bare = snapshot_to_metrics(_annual_pe_snapshot())
    assert m.pe_is_last_year and m.trailing_pe() == pytest.approx(12.5, abs=0.01)
    assert m.pe_ttm == bare.pe_ttm == pytest.approx(175.25 / 9.65)
    assert m.pe_vs_history() == bare.pe_vs_history()
    assert bare.trailing_pe() is None


@pytest.mark.parametrize("last_year", [14.7138, 4.8, -9.65, 0.0, None])
def test_the_display_pe_abstains_when_the_two_sources_use_a_different_share_basis(last_year):
    m = snapshot_to_metrics(_annual_pe_snapshot(eps_ttm=14.0, eps_last_year=last_year))
    assert m.pe_is_last_year and m.trailing_pe() is None


def test_a_loss_in_the_last_12_months_gives_a_negative_display_pe():
    m = snapshot_to_metrics(_annual_pe_snapshot(eps_ttm=-2.0, eps_last_year=9.65))
    assert m.trailing_pe() < 0 < m.pe_ttm


def test_an_fmp_pe_is_the_display_pe():
    m = snapshot_to_metrics(_annual_pe_snapshot(pe_ttm=12.0, eps_ttm=14.0, eps_last_year=9.65))
    assert (m.pe_is_last_year, m.pe_12m, m.trailing_pe()) == (False, None, 12.0)


def _split_snapshot(eps, shares, last_year, ttm, price, cap, closes=(284.216, 5.6687)):
    ends = ["2026-07-03", "2025-06-27"]
    return TickerSnapshot(
        ticker="X", profile=Profile(market_cap=cap), fundamentals=Fundamentals(eps_ttm=ttm, eps_last_year=last_year),
        statements=Statements(diluted_eps=eps, diluted_shares=shares, fiscal_period_end=ends, revenue=[2e10, 7e9]),
        price=Price(price=price, monthly_closes=[[ends[1], closes[1]], [ends[0], closes[0]]]))


@pytest.mark.parametrize("args, split, last_pe, pe", [
    (([73.76, -11.32], [155e6, 145e6], 9.2202, 15.5583, 87.46, 99.39e9), 8.0, 9.486, 5.621),     # SNDK, 8-for-1
    (([7.36, 8.71], [642.8e6, 655.3e6], 14.7138, 22.1267, 234.48, 73.57e9), 0.5, 15.929, 10.597),  # HON, 1-for-2
    (([-0.65, -0.06], [250.6e6, 244.7e6], -0.1621, 0.1144, 259.64, 262.95e9), 4.0, -1597.8, 2269.6),  # CRWD
])
def test_a_split_after_the_annual_report_restates_every_per_share_number(args, split, last_pe, pe):
    m = snapshot_to_metrics(_split_snapshot(*args))
    assert m.share_split == split
    assert m.pe_ttm == pytest.approx(last_pe, rel=0.001) and m.trailing_pe() == pytest.approx(pe, rel=0.001)
    assert m.financial_series[0]["diluted_eps"] == pytest.approx(args[0][0] / split)
    assert m.financial_series[0]["diluted_shares"] == pytest.approx(args[1][0] * split)


def test_a_split_does_not_move_the_score_input():
    args = ([73.76, 11.32], [155e6, 145e6], 9.2202, 15.5583, 87.46, 99.39e9)
    m = snapshot_to_metrics(_split_snapshot(*args))
    old = snapshot_to_metrics(_split_snapshot(args[0], args[1], None, *args[3:]))
    assert m.share_split == 8.0 and old.share_split is None
    assert m.pe_vs_history() == pytest.approx(old.pe_vs_history())
    assert (m.eps_cagr_ps, m.share_count_cagr) == pytest.approx((old.eps_cagr_ps, old.share_count_cagr))


@pytest.mark.parametrize("last_year, cap", [
    (9.2202, 13.6e9),      # the share count shows no split
    (12.0, 99.39e9),       # the EPS ratio is not a split ratio
    (73.76, 99.39e9), (-9.2202, 99.39e9), (0.0, 99.39e9), (None, 99.39e9), (9.2202, None),
])
def test_a_split_needs_the_eps_and_the_share_count(last_year, cap):
    m = snapshot_to_metrics(_split_snapshot([73.76, 11.32], [155e6, 145e6], last_year, 15.6, 87.46, cap))
    assert m.share_split is None and m.pe_ttm == pytest.approx(87.46 / 73.76)
