import numpy as np
import pandas as pd

from shortlist.providers._edgar_facts import EdgarFinancials
from shortlist.providers._edgar_gaps import statement_gaps

_FY = "2025-12-31 (FY)"
_AT = "2025-12-31"


def _row(concept, label, value, col, *, abstract=False, dimension=False):
    return {"concept": concept, "label": label, "standard_concept": None, "level": 3,
            "abstract": abstract, "dimension": dimension, col: value}


def _income(*rows):
    return pd.DataFrame([_row("us-gaap_Revenues", "Revenue", 100e6, _FY),
                         *(_row(c, label, v, _FY) for c, label, v in rows)])


def _cash(*rows):
    """Rows of the operating section, then rows given with a section name."""
    out = [_row("us-gaap_NetCashProvidedByUsedInOperatingActivitiesAbstract", "Operating activities", None,
                _FY, abstract=True),
           _row("us-gaap_ProfitLoss", "Net income", 9e6, _FY)]
    out += [_row(c, label, v, _FY, abstract=v is None) for c, label, v in rows]
    return pd.DataFrame(out)


def _balance(*rows):
    return pd.DataFrame([_row(c, label, v, _AT) for c, label, v in rows]
                        or [_row("us-gaap_Assets", "Total assets", 900e6, _AT)])


def _full(**changes):
    """An extraction with every checked value present."""
    one = [1e6]
    base = dict.fromkeys(("revenue", "net_income", "operating_cash_flow", "free_cash_flow", "diluted_eps", "dep_amort", "total_debt", "total_equity", "cash_and_equivalents", "total_assets", "inventory", "stock_comp"), one)
    return EdgarFinancials(**{**base, "dividends_paid": 0.0, "repurchases": 0.0, **changes})


def _run(ef, income=None, cash=None, balance=None):
    gaps, checked = statement_gaps(ef, _income() if income is None else income,
                                   _cash() if cash is None else cash,
                                   _balance() if balance is None else balance)
    return {g.item: g for g in gaps}, checked


def test_an_unusual_inventory_tag_is_found_without_its_segment_rows():
    tag = "us-gaap_InventoryFinishedGoodsNetOfReserves"
    balance = pd.DataFrame([_row(tag, "Inventories", 7501e6, _AT),
                            _row(tag, "NIKE Brand - NORTH AMERICA", 3320e6, _AT, dimension=True)])
    gaps, checked = _run(_full(inventory=[]), balance=balance)
    assert gaps["inventory"].rows == (("Inventories", tag, 7501e6),)
    assert set(gaps) == {"inventory"}
    assert "inventory" in checked


def test_cash_and_depreciation_are_found_by_label():
    gaps, _ = _run(
        _full(cash_and_equivalents=[], dep_amort=[]),
        cash=_cash(("msft_DepreciationAmortizationAndOther", "Depreciation, amortization, and other", 38534e6)),
        balance=_balance(("us-gaap_CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents",
                          "Cash and cash equivalents", 9942e6)))
    assert set(gaps) == {"cash", "dep_amort"}


def test_a_missing_value_without_a_row_is_silent_but_checked():
    gaps, checked = _run(_full(inventory=[], stock_comp=[], dividends_paid=None, repurchases=None))
    assert gaps == {}
    assert {"inventory", "stock_comp", "dividends_paid", "repurchases"} <= checked


def test_zero_is_a_value():
    cash = _cash(("us-gaap_NetCashProvidedByUsedInFinancingActivitiesAbstract", "Financing activities", None),
                 ("us-gaap_PaymentsOfDividends", "Dividends paid", -5e6))
    assert _run(_full(dividends_paid=0.0), cash=cash)[0] == {}
    assert set(_run(_full(dividends_paid=None), cash=cash)[0]) == {"dividends_paid"}


def test_a_core_value_needs_no_row():
    gaps, _ = _run(_full(total_equity=[]))
    assert set(gaps) == {"total_equity"}
    assert gaps["total_equity"].rows == ()


def test_capital_spending_uses_the_reason_and_only_when_the_newest_year_is_missing():
    gaps, _ = _run(_full(free_cash_flow=[], capex_gap="2025-12-31: cannot tell"))
    assert gaps["free_cash_flow"].reason == "2025-12-31: cannot tell"
    assert _run(_full(capex_gap="2023-12-31: cannot tell"))[0] == {}


def test_capital_spending_is_not_checked_without_operating_cash_flow():
    gaps, checked = _run(_full(operating_cash_flow=[], free_cash_flow=[]))
    assert set(gaps) == {"operating_cash_flow"}
    assert "free_cash_flow" not in checked


def test_debt_is_read_below_total_assets_only():
    rows = (("us-gaap_LoansReceivable", "Loans and notes payable to us", 9000e6),
            ("us-gaap_Assets", "Total assets", 60000e6),
            ("us-gaap_UnamortizedDebtIssuanceExpense", "Debt issuance costs", 700e6),
            ("vly_LongTermBorrowings", "Long-term borrowings", 2909e6))
    gaps, _ = _run(_full(total_debt=[]), balance=_balance(*rows))
    assert gaps["total_debt"].rows == (("Long-term borrowings", "vly_LongTermBorrowings", 2909e6),)


def test_ifrs_gives_one_entry():
    income = pd.DataFrame([_row("ifrs-full_Revenue", "Revenue", 5e6, _FY)])
    cash = pd.DataFrame([_row("ifrs-full_CashFlowsFromUsedInOperatingActivities", "Operating", 5e6, _FY)])
    gaps, checked = _run(EdgarFinancials(), income=income, cash=cash,
                         balance=_balance(("ifrs-full_Equity", "Equity", 5e6)))
    assert set(gaps) == {"taxonomy"}
    assert checked == {"taxonomy"}


def test_a_statement_without_year_columns_checks_nothing_on_it():
    gaps, checked = _run(_full(inventory=[], total_equity=[]), balance=pd.DataFrame())
    assert gaps == {}
    assert not {"inventory", "total_equity", "cash", "total_debt"} & checked
    assert "revenue" in checked


def test_missing_columns_and_empty_labels_do_not_raise():
    balance = pd.DataFrame([{"concept": "us-gaap_InventoryGross", "label": np.nan, _AT: 4e6}])
    gaps, _ = _run(_full(inventory=[]), balance=balance)
    assert set(gaps) == {"inventory"}
    assert "inventory" in _run(_full(inventory=[]), balance=balance.drop(columns="label"))[0]


def test_parts_of_the_inventory_are_not_the_inventory():
    parts = (("us-gaap_InventoryGross", "Inventory", 6e6), ("us-gaap_InventoryNoncurrent", "Long-term inventory", 30e6))
    assert _run(_full(inventory=[]), balance=_balance(*parts))[0] == {}
    fuel = ("us-gaap_EnergyRelatedInventoryNaturalGasInStorage", "Natural gas in storage", 47e6)
    assert _run(_full(inventory=[]), balance=_balance(fuel))[0] == {}


def test_rows_that_mix_two_items_are_silent():
    cash = _cash(("tsla_DepreciationAmortizationAndImpairment", "Depreciation, amortization and impairment", 6148e6),
                 ("us-gaap_NetCashProvidedByUsedInFinancingActivitiesAbstract", "Financing activities", None),
                 ("us-gaap_PaymentsOfDividendsMinorityInterest", "ACM Shanghai dividends", -8e6))
    balance = _balance(("us-gaap_CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents",
                        "Cash, cash equivalents and restricted cash", 789e6))
    ef = _full(dep_amort=[], dividends_paid=None, cash_and_equivalents=[])
    assert _run(ef, cash=cash, balance=balance)[0] == {}


def test_a_total_with_equity_is_not_debt():
    rows = (("us-gaap_CapitalizationLongtermDebtAndEquity", "Total capitalization", 3164e6),
            ("us-gaap_LiabilitiesOtherThanLongtermDebtNoncurrent", "Total deferred credits and other liabilities", 1259e6))
    assert _run(_full(total_debt=[]), balance=_balance(*rows))[0] == {}


def test_at_most_five_rows():
    rows = [(f"xyz_Borrowings{i}", f"Borrowings {i}", 1e6 + i) for i in range(9)]
    assert len(_run(_full(total_debt=[]), balance=_balance(*rows))[0]["total_debt"].rows) == 5
