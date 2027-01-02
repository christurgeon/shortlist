"""docs/audits/2027-01-02-statement-currency.md: statement amounts that are not in dollars never meet a dollar price."""
import dataclasses
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest
import yaml

from shortlist.coverage import build_coverage, coverage_note_line
from shortlist.data.bridge import snapshot_to_metrics
from shortlist.data.models import Fundamentals, GovContracts, Price, Profile, Statements, TickerSnapshot, _merge_statements
from shortlist.data.sources.edgar import EdgarSource, statement_currency
from shortlist.data.sources.fmp import _statements
from shortlist.bot.report.viewmodel import _implied_growth
from shortlist.models import StockMetrics
from shortlist.research import expectations, prompt, reverse_dcf, trade_plan
from shortlist.research.cachekey import context_digest
from shortlist.research.capital_allocation import _after_pay_growth_line, section
from shortlist.scoring import score
from shortlist.screen import _card_dict
from shortlist.research.coverage_caveat import coverage_caveats
from shortlist.research.inventory import context_line

_RDCF = {"enabled": True, "discount_rate": 0.1, "years": 10, "terminal_growth": 0.025}


def _snapshot(currency, **fundamentals):
    """Novo Nordisk, fiscal years 2025 and 2024: the statements are in DKK, the price and the market cap in USD."""
    return TickerSnapshot(
        ticker="NVO", profile=Profile(market_cap=176.6e9), price=Price(price=39.7),
        fundamentals=Fundamentals(**fundamentals) if fundamentals else None,
        gov_contracts=GovContracts(ttm_obligated=1e9),
        statements=Statements(
            statement_currency=currency, fiscal_years=[2025, 2024], fiscal_period_end=["2025-12-31", "2024-12-31"],
            revenue=[309.1e9, 290.4e9], net_income=[102.4e9, 101.0e9], diluted_eps=[23.03, 22.63],
            operating_cash_flow=[119.1e9, 121.0e9], free_cash_flow=[59.0e9, 73.6e9], stock_comp=[2.0e9, 2.1e9], operating_income=[127.7e9, 128.3e9],
            total_debt=[130.0e9, 102.8e9], cash_and_equivalents=[26.5e9, 15.7e9], total_assets=[542.9e9, 465.8e9],
            total_equity=[193.4e9, 143.5e9], inventory=[45.0e9, 40.8e9], dividends_paid=52.0e9, repurchases=1.4e9, balance_sheet_end="2025-12-31",
            current_assets=180e9, current_liabilities=220e9, total_liabilities=340e9, retained_earnings=190e9))


_MIXED = ("fcf_yield", "pe_ttm", "pe_median_5y", "pe_12m", "ebit_ev_yield", "shareholder_yield", "altman_z",
          "share_split", "gov_contract_to_revenue")


def test_no_ratio_mixes_two_currencies():
    m = snapshot_to_metrics(_snapshot("DKK"))
    assert {f: getattr(m, f) for f in _MIXED} == dict.fromkeys(_MIXED)
    assert m.foreign_currency == "DKK"
    assert m.market_cap == 176.6e9
    assert m.roic == snapshot_to_metrics(_snapshot("USD")).roic is not None


@pytest.mark.parametrize("currency", ["USD", None])
def test_dollar_and_unknown_statements_keep_their_ratios(currency):
    m = snapshot_to_metrics(_snapshot(currency))
    assert m.foreign_currency is None
    assert all(getattr(m, f) is not None for f in ("fcf_yield", "pe_ttm", "ebit_ev_yield", "shareholder_yield",
                                                   "altman_z", "gov_contract_to_revenue"))


def test_a_ratio_of_the_vendor_stays():
    m = snapshot_to_metrics(_snapshot("DKK", pe_ttm=11.0, fcf_yield=0.05))
    assert (m.pe_ttm, m.fcf_yield) == (11.0, 0.05)


def test_a_difference_of_currency_is_not_a_share_split():
    def split(currency):
        snap = _snapshot(currency, eps_last_year=23.03 / 8)
        snap.statements.diluted_shares = [176.6e9 / 39.7 / 8] * 2
        return snapshot_to_metrics(snap).share_split
    assert split("USD") == 8.0 and split("DKK") is None


# --- the source ---

def _fin(*periods, kind="simple"):
    """periods: {(end, currency): number of rows}"""
    units = {c: {"type": kind, "measure": f"iso4217:{c}"} for p in periods for _, c in p}
    def statement(rows):
        raw = [{"units": {f"duration_2025-01-01_{end}": c}} for (end, c), n in rows.items() for _ in range(n)]
        return SimpleNamespace(get_raw_data=lambda: raw)
    return SimpleNamespace(xb=SimpleNamespace(units=units), income_statement=lambda: statement(periods[0]),
                           balance_sheet=lambda: statement(periods[1] if len(periods) > 1 else {}))


@pytest.mark.parametrize("periods, expected", [
    pytest.param([{("2025-12-31", "DKK"): 60, ("2024-12-31", "DKK"): 60}], ("DKK", None), id="NVO"),
    pytest.param([{("2025-12-31", "CAD"): 60, ("2025-12-31", "USD"): 4}], ("CAD", None), id="TSAT: a few dollar rows"),
    pytest.param([{("2026-03-31", "INR"): 51, ("2026-03-31", "USD"): 18, ("2025-03-31", "INR"): 72}], (None, "INR and USD"), id="RDY"),
    pytest.param([{("2026-03-31", "INR"): 51, ("2026-03-31", "USD"): 18, ("2025-03-31", "INR"): 72, ("2024-03-31", "INR"): 68}],
                 (None, "INR and USD"), id="RDY: under 10% of all years"),
    pytest.param([{("2025-12-31", "IDR"): 91, ("2025-12-31", "USD"): 11}], (None, "IDR and USD"), id="just above the limit"),
    pytest.param([{("2025-12-31", "USD"): 60, ("2024-12-31", "CNY"): 60, ("2023-12-31", "CNY"): 60}], (None, "CNY and USD"), id="a change of currency"),
    pytest.param([{}, {("2025-12-31", "EUR"): 40}], ("EUR", None), id="only the balance sheet has units"),
    pytest.param([{}], (None, None), id="no units"),
])
def test_statement_currency(periods, expected):
    assert statement_currency("T", _fin(*periods)) == expected


@pytest.mark.parametrize("measure", ["iso4217:dkk", " ISO4217:DKK "])
def test_the_case_of_a_unit_does_not_matter(measure):
    fin = _fin({("2025-12-31", "DKK"): 60})
    fin.xb.units["DKK"]["measure"] = measure
    assert statement_currency("T", fin) == ("DKK", None)


def test_the_currency_of_the_filing_reaches_the_statements():
    def frame(**rows):
        return pd.DataFrame([{"concept": c, "label": c, "standard_concept": c, "2025-12-31 (FY)": v, "2024-12-31 (FY)": v}
                             for c, v in rows.items()])
    source = _fin({("2025-12-31", "DKK"): 60})
    def statement(df):
        return SimpleNamespace(get_raw_data=source.income_statement().get_raw_data, to_dataframe=lambda: df)
    fin = SimpleNamespace(xb=source.xb, get_shares_outstanding_diluted=lambda: 4e9,
                          income_statement=lambda: statement(frame(Revenue=309e9, NetIncome=102e9)),
                          cash_flow_statement=lambda: statement(pd.DataFrame()), balance_sheet=lambda: statement(pd.DataFrame()))
    snap = EdgarSource(identity="t@example.com")._build_financials_snapshot("NVO", fin, [])
    assert snap.statements is not None and snap.statements.statement_currency == "DKK"


def test_per_share_units_do_not_count():
    assert statement_currency("T", _fin({("2025-12-31", "USD"): 9}, kind="divide")) == (None, None)


def test_a_failure_to_read_the_units_is_not_silent(capsys):
    assert statement_currency("T", SimpleNamespace()) == (None, None)
    assert "no statement currency for T" in capsys.readouterr().err


def test_mixed_statements_give_no_statements_and_an_error():
    errors: list[str] = []
    snap = EdgarSource(identity="t@example.com")._build_financials_snapshot(
        "RDY", SimpleNamespace(**vars(_fin({("2026-03-31", "INR"): 51, ("2026-03-31", "USD"): 18})),
                                         get_shares_outstanding_diluted=lambda: None), errors)
    assert snap.statements is None and errors == ["edgar-financials: the years mix INR and USD"]


def test_fmp_gives_its_reported_currency():
    st = _statements({"income": [{"date": "2025-12-31", "revenue": 1.0, "reportedCurrency": "DKK"}]})
    assert st is not None and st.statement_currency == "DKK"


def test_fmp_years_in_two_currencies_give_no_statements():
    rows = [{"date": "2025-12-31", "revenue": 1.0, "reportedCurrency": "USD"},
            {"date": "2024-12-31", "revenue": 7.0, "reportedCurrency": "DKK"}]
    assert _statements({"income": rows}) is None


@pytest.mark.parametrize("first, second, filled, currency", [
    ("DKK", "USD", False, "DKK"), ("DKK", "DKK", True, "DKK"), (None, "DKK", True, "DKK"), ("DKK", None, True, "DKK")])
def test_the_merge_does_not_mix_currencies(first, second, filled, currency):
    a = Statements(fiscal_years=[2025], revenue=[309.0], statement_currency=first)
    b = Statements(fiscal_years=[2025], revenue=[309.0], gross_profit=[250.0], statement_currency=second)
    merged, _ = _merge_statements([("edgar", a), ("fmp", b)])
    assert merged is not None and bool(merged.gross_profit) is filled and merged.statement_currency == currency


def test_an_unknown_currency_comes_from_the_other_source():
    winner, donor = Statements(revenue=[309.0]), Statements(fiscal_years=[2025], revenue=[309.0], statement_currency="DKK")
    merged, used = _merge_statements([("fmp", winner), ("edgar", donor)])
    assert merged is not None and merged.statement_currency == "DKK" and used == ["fmp"]


# --- what the user reads ---

def _card(currency="DKK", value=None):
    return SimpleNamespace(ticker="NVO", metrics=snapshot_to_metrics(_snapshot(currency)), sic_bucket=None, abstentions=[],
                           quality=1, moat=1, growth=1, momentum=1, value=value, insider=1, coverage=None)


def test_no_value_of_the_cash_flow_is_compared_with_the_dollar_price():
    m = _card().metrics
    assert reverse_dcf.usd_market_cap(m) is None
    assert reverse_dcf.usd_market_cap(_card("USD").metrics) == 176.6e9
    assert trade_plan._compute(trade_plan.TradePlan(), _card(), _RDCF, None) == trade_plan.FOREIGN
    assert expectations._last_growth(_card()) == (None, None)
    assert expectations._last_growth(_card("USD"))[0] == 309.1e9


def test_amounts_show_their_currency():
    card = _card()
    text = section(card, _RDCF)[0] + (context_line(card.metrics, {"enabled": True}) or "")
    assert "DKK 240.1B" in text and "DKK 45.0B" in text
    assert "$" not in text.replace("revenue of $1B or more", "")
    assert "$240.1B" in section(_card("USD"), _RDCF)[0]


def test_the_report_and_the_prompt_read_the_currency():
    dkk, usd = _card(), _card("USD")
    assert _implied_growth(dkk.metrics, _RDCF) is None and _implied_growth(usd.metrics, _RDCF) is not None
    assert prompt._price_implied_line(dkk, dkk.metrics, _RDCF) == ""
    assert prompt._price_implied_line(usd, usd.metrics, _RDCF)
    assert _after_pay_growth_line(dkk.metrics, dkk.metrics.financial_series, _RDCF) is None
    assert _after_pay_growth_line(usd.metrics, usd.metrics.financial_series, _RDCF) is not None


def test_the_series_in_the_prompt_names_the_currency():
    assert "DKK millions except dEPS=DKK/sh" in prompt._series_block(_card().metrics)
    assert "$M except dEPS=$/sh" in prompt._series_block(_card("USD").metrics)


def test_a_brief_from_before_the_currency_was_known_is_not_used_again():
    metrics = StockMetrics(ticker="NVO")
    digest = lambda m: context_digest(SimpleNamespace(metrics=m, value=66.7), None, {})    # noqa: E731
    assert digest(metrics) != digest(dataclasses.replace(metrics, foreign_currency="DKK"))


def test_the_json_names_the_currency():
    config = yaml.safe_load((Path(__file__).parents[1] / "config.yaml").read_text())
    dkk, usd = (_card_dict(score(_card(c).metrics, config)) for c in ("DKK", "USD"))
    assert dkk["statement_currency"] == "DKK" and "statement_currency" not in usd


def test_the_note_gives_the_true_reason():
    def cov(currency, value=None, **status):
        return build_coverage({"edgar": "ok", "fmp": "ok", **status}, {"edgar", "fmp"}, _card(currency, value))
    for status in ("ok", "gated_402", "rate_limited_429"):
        c = cov("DKK", fmp=status)
        assert "in DKK, not dollars" in c.note and "recovered" not in c.note
        assert "statements in DKK, no exchange rate -> value" in coverage_note_line("NVO", c)
    assert "re-run" in cov("DKK", fmp="rate_limited_429").note
    assert "recovered" in cov("USD", value=50, fmp="gated_402").note
    assert "recovered" not in cov("USD", fmp="gated_402", edgar="error").note      # RDY: no statements
    assert cov("USD") is None
    assert coverage_caveats(_card())[0] == ["value axis — the statements are in DKK, and there is no exchange rate"]
