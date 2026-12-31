"""Beneish inputs on the harness path: raw us-gaap concepts, two consecutive fiscal
years, one concept per family across both years, expense signs normalized."""
from __future__ import annotations

import pandas as pd
import pytest

from shortlist.providers._edgar_facts import extract_financials
from shortlist.stats import beneish_indices

FY = ["2025-12-31 (FY)", "2024-12-31 (FY)", "2023-12-31 (FY)"]
INSTANT = ["2025-12-31", "2024-12-31"]


def _row(concept, vals, cols, standard_concept=None, dimension=False, level=2):
    d = {"label": concept, "concept": f"us-gaap_{concept}",
         "standard_concept": standard_concept, "dimension": dimension, "level": level}
    d.update(dict(zip(cols, vals, strict=False)))
    return d


def _df(defaults, overrides):
    rows = {**defaults, **overrides}
    return pd.DataFrame([r for r in rows.values() if r is not None])


def _income(**o):
    return _df({
        "Revenues": _row("Revenues", [1200.0, 1000.0, 900.0], FY, "Revenue", level=1),
        "CostOfRevenue": _row("CostOfRevenue", [780.0, 600.0, 540.0], FY),
        "SGA": _row("SellingGeneralAndAdministrativeExpense", [170.0, 150.0, 140.0], FY),
        "NetIncomeLoss": _row("NetIncomeLoss", [90.0, 80.0, 70.0], FY, "NetIncome"),
    }, o)


def _cashflow(**o):
    return _df({
        "OCF": _row("NetCashProvidedByUsedInOperatingActivities", [40.0, 80.0, 75.0], FY,
                    "NetCashFromOperatingActivities", level=1),
        "DA": _row("DepreciationDepletionAndAmortization", [18.0, 20.0, 19.0], FY,
                   "DepreciationExpense"),
    }, o)


def _balance(**o):
    return _df({
        "Assets": _row("Assets", [1100.0, 1000.0], INSTANT, "Assets", level=1),
        "AssetsCurrent": _row("AssetsCurrent", [330.0, 300.0], INSTANT),
        "LiabilitiesCurrent": _row("LiabilitiesCurrent", [200.0, 150.0], INSTANT),
        "AR": _row("AccountsReceivableNetCurrent", [180.0, 100.0], INSTANT),
        "PPE": _row("PropertyPlantAndEquipmentNet", [210.0, 200.0], INSTANT),
        "LTD": _row("LongTermDebtNoncurrent", [300.0, 250.0], INSTANT),
    }, o)


def _indices(inc=None, cf=None, bal=None):
    return extract_financials(inc if inc is not None else _income(),
                              cf if cf is not None else _cashflow(),
                              bal if bal is not None else _balance(),
                              shares_diluted=None).beneish_indices


EXPECTED_CUR = dict(sales=1200.0, gross_profit=420.0, receivables=180.0, current_assets=330.0,
                    ppe=210.0, total_assets=1100.0, depreciation=18.0, sga=170.0,
                    current_liabilities=200.0, long_term_debt=300.0, net_income=90.0, cfo=40.0)
EXPECTED_PRIOR = dict(sales=1000.0, gross_profit=400.0, receivables=100.0, current_assets=300.0,
                      ppe=200.0, total_assets=1000.0, depreciation=20.0, sga=150.0,
                      current_liabilities=150.0, long_term_debt=250.0)


def _expected():
    return beneish_indices(EXPECTED_CUR, {**EXPECTED_PRIOR, "net_income": 0.0, "cfo": 0.0})


def _approx(idx):
    return {k: pytest.approx(v) for k, v in idx.items()}


def test_extracts_the_indices_from_the_two_newest_years():
    assert _indices() == _approx(_expected())


def test_negated_expense_rows_give_the_same_indices():
    inc = _income(CostOfRevenue=_row("CostOfRevenue", [-780.0, -600.0, -540.0], FY),
                  SGA=_row("SellingGeneralAndAdministrativeExpense",
                           [-170.0, -150.0, -140.0], FY))
    cf = _cashflow(DA=_row("DepreciationDepletionAndAmortization", [-18.0, -20.0, -19.0], FY))
    assert _indices(inc=inc, cf=cf) == _approx(_expected())


def test_gross_profit_tag_wins_over_revenue_minus_cost():
    inc = _income(GP=_row("GrossProfit", [500.0, 400.0, 360.0], FY))
    idx = _indices(inc=inc)
    assert idx["GMI"] == pytest.approx((400 / 1000) / (500 / 1200))


def test_sga_falls_back_to_selling_plus_general():
    inc = _income(SGA=None,
                  SM=_row("SellingAndMarketingExpense", [-100.0, -90.0, -80.0], FY),
                  GA=_row("GeneralAndAdministrativeExpense", [70.0, 60.0, 60.0], FY))
    assert _indices(inc=inc)["SGAI"] == pytest.approx((170 / 1200) / (150 / 1000))


def test_sga_abstains_with_only_one_part():
    inc = _income(SGA=None, GA=_row("GeneralAndAdministrativeExpense", [70.0, 60.0], FY))
    assert _indices(inc=inc) is None


def test_one_concept_must_cover_both_years():
    # The first receivables tag lacks the prior year; the second has both and wins.
    bal = _balance(AR=_row("AccountsReceivableNetCurrent", [180.0, None], INSTANT),
                   AR2=_row("ReceivablesNetCurrent", [190.0, 110.0], INSTANT))
    assert _indices(bal=bal)["DSRI"] == pytest.approx((190 / 1200) / (110 / 1000))


def test_no_receivables_abstains():
    assert _indices(bal=_balance(AR=None)) is None


def test_long_term_debt_falls_back_to_the_debt_bucket_row_and_never_imputes_zero():
    bucket = _row("LongTermDebtExcludingCurrentMaturities", [300.0, 250.0], INSTANT,
                  "LongTermDebt")
    assert _indices(bal=_balance(LTD=None, B=bucket)) == _approx(_expected())
    assert _indices(bal=_balance(LTD=None)) is None


def test_continuing_operations_pair_is_preferred_for_tata():
    inc = _income(Cont=_row("IncomeLossFromContinuingOperations", [60.0, 80.0, 70.0], FY))
    cf = _cashflow(Cont=_row("NetCashProvidedByUsedInOperatingActivitiesContinuingOperations",
                             [45.0, 80.0, 75.0], FY))
    assert _indices(inc=inc, cf=cf)["TATA"] == pytest.approx((60 - 45) / 1100)


def test_dimensional_rows_are_ignored():
    seg = _row("AccountsReceivableNetCurrent", [5.0, 1.0], INSTANT, dimension=True)
    assert _indices(bal=_balance(Seg=seg)) == _approx(_expected())


def test_abstains_when_the_balance_sheet_ends_differ_from_the_income_years():
    shifted = {INSTANT[0]: "2025-09-30", INSTANT[1]: "2024-09-30"}
    assert _indices(bal=_balance().rename(columns=shifted)) is None


def test_abstains_on_a_stub_prior_year():
    fy = ["2025-12-31 (FY)", "2025-06-30 (FY)"]
    inst = ["2025-12-31", "2025-06-30"]
    inc = _income().drop(columns=[FY[2]]).rename(columns=dict(zip(FY, fy, strict=False)))
    cf = _cashflow().drop(columns=[FY[2]]).rename(columns=dict(zip(FY, fy, strict=False)))
    bal = _balance().rename(columns=dict(zip(INSTANT, inst, strict=True)))
    assert _indices(inc=inc, cf=cf, bal=bal) is None


def test_none_when_statements_are_empty():
    fin = extract_financials(pd.DataFrame(), pd.DataFrame(), pd.DataFrame(), None)
    assert fin.beneish_indices is None


def test_a_gap_in_an_older_year_does_not_abstain():
    inc = _income(Revenues=_row("Revenues", [1200.0, 1000.0, None], FY, "Revenue", level=1))
    cf = _cashflow(OCF=_row("NetCashProvidedByUsedInOperatingActivities", [40.0, 80.0, None],
                            FY, "NetCashFromOperatingActivities", level=1))
    assert _indices(inc=inc, cf=cf) == _approx(_expected())


def test_abstains_when_the_cash_flow_ends_differ_from_the_income_years():
    shifted = {FY[0]: "2025-09-30 (FY)", FY[1]: "2024-09-30 (FY)"}
    assert _indices(cf=_cashflow().rename(columns=shifted)) is None


def test_one_sided_continuing_operations_falls_back_to_both_totals():
    inc = _income(Cont=_row("IncomeLossFromContinuingOperations", [60.0, 80.0, 70.0], FY))
    assert _indices(inc=inc)["TATA"] == pytest.approx((90 - 40) / 1100)


def test_gross_profit_for_one_year_only_uses_revenue_minus_cost_for_both():
    inc = _income(GP=_row("GrossProfit", [500.0, None, None], FY))
    assert _indices(inc=inc)["GMI"] == pytest.approx(_expected()["GMI"])


def test_depreciation_falls_back_to_the_bucket_row():
    cf = _cashflow(DA=_row("DepreciationAndAmortizationCustom", [18.0, 20.0, 19.0], FY,
                           "DepreciationExpense"))
    assert _indices(cf=cf) == _approx(_expected())


def test_a_subtotal_in_the_assets_bucket_does_not_change_the_indices():
    total = {"Assets": None, "Securities": _row("HeldToMaturitySecurities", [50.0, 90.0], INSTANT, "Assets", level=1),
             "Total": _row("Assets", [1100.0, 1000.0], INSTANT, "Assets", level=1)}
    assert _indices() is not None
    assert _indices(bal=_balance(**total)) == _indices()
