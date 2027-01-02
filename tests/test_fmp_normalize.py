"""FMP `/stable/` payload -> TickerSnapshot field mapping. All numbers are invented."""
from shortlist.data.models import Analyst, Fundamentals, Price, Profile, Statements
from shortlist.data.sources.fmp import _normalize_fmp


def _income(year, revenue, gross, operating, net, interest, da, ebitda):
    return {
        "date": f"{year}-09-30", "symbol": "TEST", "reportedCurrency": "USD",
        "filingDate": f"{year}-11-01", "fiscalYear": str(year), "period": "FY",
        "revenue": revenue, "costOfRevenue": revenue - gross, "grossProfit": gross,
        "operatingIncome": operating, "interestExpense": interest,
        "depreciationAndAmortization": da, "ebitda": ebitda, "ebit": ebitda - da,
        "netIncome": net, "bottomLineNetIncome": net - 1,
    }


def _balance(year, debt, equity, cash):
    return {
        "date": f"{year}-09-30", "symbol": "TEST", "fiscalYear": str(year), "period": "FY",
        "cashAndCashEquivalents": cash, "cashAndShortTermInvestments": cash + 7,
        "totalDebt": debt, "netDebt": debt - cash,
        "totalStockholdersEquity": equity, "totalEquity": equity + 3,
    }


def _cashflow(year, cfo, capex):
    return {
        "date": f"{year}-09-30", "symbol": "TEST", "fiscalYear": str(year), "period": "FY",
        "operatingCashFlow": cfo, "capitalExpenditure": -capex, "freeCashFlow": cfo - capex,
    }


INCOME = [
    _income(2025, 1000, 600, 300, 210, 11, 50, 355),
    _income(2024, 900, 520, 260, 180, 12, 45, 308),
    _income(2023, 800, 450, 220, 150, 13, 40, 263),
    _income(2022, 700, 380, 180, 120, 14, 35, 218),
]
# Row order differs from the income rows, so a join by position gives wrong values.
BALANCE = [
    _balance(2022, 420, 510, 62),
    _balance(2025, 390, 840, 95),
    _balance(2023, 410, 610, 73),
    _balance(2024, 400, 720, 84),
]
CASHFLOW_WITHOUT_2023 = [
    _cashflow(2025, 280, 40),
    _cashflow(2024, 240, 35),
    _cashflow(2022, 170, 25),
]


def test_statements_join_on_period_end_and_keep_a_hole_for_the_missing_year():
    st = _normalize_fmp("TEST", {
        "income": INCOME, "balance": BALANCE, "cashflow": CASHFLOW_WITHOUT_2023}).statements

    assert st == Statements(
        fiscal_years=[2025, 2024, 2023, 2022],
        revenue=[1000, 900, 800, 700],
        gross_profit=[600, 520, 450, 380],
        net_income=[210, 180, 150, 120],
        operating_cash_flow=[280, 240, None, 170],
        free_cash_flow=[240, 205, None, 145],
        total_debt=[390, 400, 410, 420],
        total_equity=[840, 720, 610, 510],
        operating_income=[300, 260, 220, 180],
        dep_amort=[50, 45, 40, 35],
        interest_expense=[11, 12, 13, 14],
        ebitda=[355, 308, 263, 218],
        cash_and_equivalents=[95, 84, 73, 62],
        statement_currency="USD",
    )


def test_statements_keep_income_rows_when_the_other_sections_failed():
    st = _normalize_fmp("TEST", {"income": INCOME}).statements
    assert st.revenue == [1000, 900, 800, 700]
    assert st.free_cash_flow == [None] * 4
    assert st.total_debt == [None] * 4


def test_cash_flow_and_balance_without_income_give_no_statements():
    snap = _normalize_fmp("TEST", {"balance": BALANCE, "cashflow": CASHFLOW_WITHOUT_2023})
    assert snap.statements is None


def test_profile_mapping():
    snap = _normalize_fmp("TEST", {"profile": [{
        "symbol": "TEST", "price": 50.0, "marketCap": 5_000_000_000, "beta": 1.1,
        "companyName": "Test Corp", "currency": "USD", "exchange": "NASDAQ",
        "exchangeFullName": "NASDAQ Global Select", "industry": "Software - Application",
        "sector": "Technology", "country": "US", "description": "Makes tests.",
    }]})
    assert snap.ticker == "TEST"
    assert snap.profile == Profile(
        name="Test Corp", sector="Technology", industry="Software - Application",
        exchange="NASDAQ", currency="USD", country="US", market_cap=5_000_000_000,
        beta=1.1, description="Makes tests.")


def test_price_mapping_converts_percent_changes_to_fractions():
    snap = _normalize_fmp("TEST", {
        "quote": [{"symbol": "TEST", "price": 50.0, "priceAvg50": 48.0, "priceAvg200": 40.0,
                   "yearHigh": 60.0, "yearLow": 30.0, "dayHigh": 51.0, "dayLow": 49.0}],
        "price_change": [{"symbol": "TEST", "1D": 1.0, "5D": 2.0, "1M": 5.0, "3M": -10.0,
                          "6M": 25.0, "ytd": 30.0, "1Y": 50.0, "3Y": 80.0}],
    })
    assert snap.price == Price(
        price=50.0, ma50=48.0, ma200=40.0, year_high=60.0, year_low=30.0,
        ret_1m=0.05, ret_3m=-0.10, ret_6m=0.25, ret_12m=0.50)


def test_fundamentals_mapping_takes_ratios_and_key_metrics():
    snap = _normalize_fmp("TEST", {
        "ratios_ttm": [{
            "priceToEarningsRatioTTM": 24.0, "priceToEarningsGrowthRatioTTM": 1.5,
            "grossProfitMarginTTM": 0.60, "netProfitMarginTTM": 0.21,
            "operatingProfitMarginTTM": 0.30, "debtToEquityRatioTTM": 0.46,
            "interestCoverageRatioTTM": 27.0, "currentRatioTTM": 1.8}],
        "key_metrics_ttm": [{
            "returnOnEquityTTM": 0.25, "returnOnInvestedCapitalTTM": 0.19,
            "freeCashFlowYieldTTM": 0.048, "currentRatioTTM": 9.9}],
        "ratios_annual": [{"priceToEarningsRatio": v} for v in (22.0, 30.0, 26.0)],
        "key_metrics_annual": [{"returnOnInvestedCapital": v} for v in (0.25, 0.75)],
    })
    assert snap.fundamentals == Fundamentals(
        pe_ttm=24.0, pe_median_5y=26.0, peg=1.5, roe=0.25, roic=0.19, roic_5y_avg=0.5,
        gross_margin=0.60, net_margin=0.21, operating_margin=0.30, debt_to_equity=0.46,
        interest_coverage=27.0, current_ratio=1.8, fcf_yield=0.048)


def test_analyst_mapping():
    snap = _normalize_fmp("TEST", {
        "price_target": [{"symbol": "TEST", "targetHigh": 80.0, "targetLow": 45.0,
                          "targetConsensus": 61.0, "targetMedian": 60.0}],
        "grades": [{"symbol": "TEST", "strongBuy": 2, "buy": 10, "hold": 5, "sell": 1,
                    "strongSell": 3, "consensus": "Buy"}],
    })
    assert snap.analyst == Analyst(
        target_median=60.0, target_high=80.0, target_low=45.0,
        buy=12, hold=5, sell=4, consensus="Buy")


def test_empty_payload_leaves_every_section_empty():
    snap = _normalize_fmp("TEST", {})
    assert (snap.profile, snap.fundamentals, snap.statements, snap.analyst, snap.price,
            snap.insider) == (None,) * 6
