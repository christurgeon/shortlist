import pandas as pd
import pytest

from shortlist.providers._edgar_capex import _kind
from shortlist.providers._edgar_facts import extract_financials

_INV = "us-gaap_NetCashProvidedByUsedInInvestingActivities"
_PPE = "us-gaap_PaymentsToAcquirePropertyPlantAndEquipment"
_DEALS = "us-gaap_PaymentsToAcquireBusinessesNetOfCashAcquired"
_COLS = ("2025-12-31 (FY)", "2024-12-31 (FY)")


def _row(concept, label, values, *, parent=_INV, weight=-1.0, bucket=None, level=3):
    return {"concept": concept, "label": label, "standard_concept": bucket, "level": level,
            "abstract": False, "dimension": False, "weight": weight, "parent_concept": parent,
            "parent_abstract_concept": f"{_INV}Abstract", **dict(zip(_COLS, values, strict=True))}


def _extract(rows, totals, *, total_tag=_INV, ocf=(1000e6, 900e6)):
    cash = pd.DataFrame([
        _row("us-gaap_NetCashProvidedByUsedInOperatingActivities", "Operating cash", ocf, parent=None,
             weight=1.0, bucket="NetCashFromOperatingActivities", level=2),
        *rows, _row(total_tag, "Investing cash", totals, parent=None, weight=1.0, level=2)])
    return extract_financials(pd.DataFrame(), cash, pd.DataFrame(), shares_diluted=None)


def test_split_capex_rows_are_added():
    fin = _extract([
        _row("us-gaap_PaymentsForCapitalImprovements", "Capital maintenance expenditures", (-70e6, -60e6)),
        _row("us-gaap_PaymentsToAcquireOtherPropertyPlantAndEquipment", "Capital project expenditures",
             (-205e6, -400e6), bucket="CapitalExpenses"),
        _row(_DEALS, "Acquisition of businesses", (-185e6, 0.0))], (-460e6, -460e6))
    assert fin.free_cash_flow == [725e6, 440e6]
    assert fin.capex_gap is None


def test_a_repeated_row_counts_once():
    fin = _extract([
        _row("xyz_CapitalExpendituresOfSubsidiary", "Capital expenditures of Sub", (-300e6, -200e6)),
        _row("xyz_CapitalExpendituresOfPublicUtility", "Capital expenditures", (-300e6, -200e6)),
        _row(_DEALS, "Deals", (-50e6, -10e6))], (-350e6, -210e6))
    assert fin.free_cash_flow == [700e6, 700e6]


def test_a_wrong_sign_is_corrected_only_when_the_total_proves_it():
    rows = [_row(_PPE, "Purchase of property and equipment", (30e6, 20e6), bucket="CapitalExpenses")]
    assert _extract(rows, (-30e6, -20e6)).free_cash_flow == [970e6, 880e6]
    unproven = _extract(rows, (-500e6, -500e6))
    assert unproven.free_cash_flow == []
    assert "positive" in unproven.capex_gap


def test_a_large_unclear_row_gives_a_reason_and_no_number():
    fin = _extract([
        _row(_PPE, "Capital expenditures", (-300e6, -200e6), bucket="CapitalExpenses"),
        _row("xyz_IndependentPowerInvestments", "Independent power investments", (-400e6, -300e6))],
        (-700e6, -500e6))
    assert fin.free_cash_flow == []
    assert "xyz_IndependentPowerInvestments" in fin.capex_gap


def test_a_small_unclear_row_does_not_block_the_number():
    fin = _extract([
        _row(_PPE, "Capital expenditures", (-300e6, -200e6), bucket="CapitalExpenses"),
        _row("xyz_PlantRemoval", "Cost of removal", (-20e6, -20e6))], (-320e6, -220e6))
    assert fin.free_cash_flow == [700e6, 700e6]


def test_an_unclear_older_year_keeps_the_newer_years():
    fin = _extract([
        _row(_PPE, "Capital expenditures", (-300e6, -200e6), bucket="CapitalExpenses"),
        _row("us-gaap_PaymentsToAcquireRealEstate", "Purchase of real estate", (0.0, -500e6))],
        (-300e6, -700e6))
    assert fin.free_cash_flow == [700e6]
    assert fin.capex_gap.startswith("2024-12-31")


def test_split_rows_without_a_matching_total_give_no_number():
    fin = _extract([
        _row(_PPE, "Capital expenditures", (-300e6, -200e6), bucket="CapitalExpenses"),
        _row("us-gaap_PaymentsToAcquireMachineryAndEquipment", "Machinery", (-100e6, -90e6))],
        (-999e6, -999e6))
    assert fin.free_cash_flow == []
    assert "do not add up" in fin.capex_gap


def test_a_blank_capex_year_is_not_zero_spending():
    fin = _extract([_row(_PPE, "Capital expenditures", (None, -200e6), bucket="CapitalExpenses"),
                    _row(_DEALS, "Deals", (-50e6, -10e6))], (-50e6, -210e6))
    assert fin.free_cash_flow == []


def test_ifrs_statement():
    total = "ifrs-full_CashFlowsFromUsedInInvestingActivities"
    fin = _extract([_row("ifrs-full_PurchaseOfPropertyPlantAndEquipmentIntangibleAssetsOtherThanGoodwill",
                         "Purchases of property, plant and equipment and intangible assets",
                         (-120e6, -100e6), parent=total)], (-120e6, -100e6), total_tag=total)
    assert fin.free_cash_flow == [880e6, 800e6]


@pytest.mark.parametrize("concept,label,kind", [
    ("us-gaap_PaymentsToExploreAndDevelopOilAndGasProperties", "Capital expenditures", "property"),
    ("us-gaap_PaymentsToAcquireOtherProductiveAssets", "Capital expenditures (including capitalized software)",
     "property"),
    ("us-gaap_PaymentsToAcquireEquipmentOnLease", "Purchase of rental equipment", "property"),
    ("hni_PaymentsToAcquireProductiveAssetsExcludingSoftware", "Capital expenditures", "property"),
    ("skt_AcquisitionOfPropertyAndEquipment", "Acquisition of property and equipment", "property"),
    ("us-gaap_PaymentsToAcquireOtherPropertyPlantAndEquipment", "Utility construction and acquisition expenditures",
     "property"),
    ("us-gaap_PaymentsForSoftware", "Capital expenditures on software", "other"),
    ("us-gaap_PaymentsToAcquireProductiveAssets", "Payment for acquisitions", "other"),
    ("us-gaap_ProceedsFromSaleOfPropertyPlantAndEquipment", "Proceeds from sale of property", "other"),
    ("us-gaap_PaymentsToAcquireOtherInvestments", "Purchases of strategic investments", "other"),
    ("us-gaap_PaymentsToAcquireOilAndGasProperty", "Property acquisitions", "unclear"),
    ("us-gaap_PaymentsToAcquireOtherProductiveAssets", "Investments in other assets", "unclear"),
    ("zbh_AdditionsToInstruments", "Additions to instruments", "unclear"),
])
def test_row_kinds(concept, label, kind):
    assert _kind(concept, label) == kind


def test_the_plan_names_the_unclear_filing_only_without_free_cash_flow():
    from shortlist.data.bridge import _add_deep_series
    from shortlist.data.models import Statements
    from shortlist.models import StockMetrics

    for fcf, expected in (([], "2025: unclear"), ([5.0], None)):
        m = StockMetrics(ticker="X")
        _add_deep_series(m, Statements(fiscal_years=[2025], operating_cash_flow=[9.0],
                                       free_cash_flow=fcf, capex_gap="2025: unclear"))
        assert m.capex_gap == expected
