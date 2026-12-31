"""D&A must include intangible amortization that a filer prints in its own row. Rows are from real 10-K filings ($M)."""
import pandas as pd
import pytest

from shortlist.providers._edgar_facts import extract_financials

_YEARS = ("2025-12-31 (FY)", "2024-12-31 (FY)")
_OCF = "us-gaap_NetCashProvidedByUsedInOperatingActivities"


def _row(tag, label, values, *, bucket=None, parent=_OCF, dimension=False, level=2):
    return {"concept": tag if "_" in tag else f"us-gaap_{tag}", "label": label, "standard_concept": bucket, "level": level,
            "abstract": False, "dimension": dimension, "parent_concept": parent, "weight": 1.0,
            "parent_abstract_concept": "x_OperatingActivitiesAbstract", **dict(zip(_YEARS, values, strict=True))}


def _dep(values, label="Depreciation", tag="Depreciation", **kw):
    return _row(tag, label, values, bucket="DepreciationExpense", **kw)


def _read(*rows):
    income = pd.DataFrame([{"concept": "us-gaap_OperatingIncomeLoss", "label": "Operating income", "level": 1, "abstract": False,
                            "standard_concept": "OperatingIncomeLoss", "dimension": False, "parent_concept": None,
                            **dict(zip(_YEARS, (100.0, 90.0), strict=True))}])
    return extract_financials(income, pd.DataFrame(rows), pd.DataFrame(), shares_diluted=None)


_INTANGIBLES = "AmortizationOfIntangibleAssets"


@pytest.mark.parametrize("rows, expected", [
    pytest.param([_dep([762.0, 764.0]), _row(_INTANGIBLES, "Amortization of intangible assets", [7377.0, 7622.0])],
                 [8139.0, 8386.0], id="ABBV"),
    pytest.param([_dep([39.8, 37.0], "Depreciation and amortization of property, plant and equipment",
                       "DepreciationDepletionAndAmortization"),
                  _row(_INTANGIBLES, "Amortization of intangible assets", [858.4, 760.0])], [898.2, 797.0], id="ROP"),
    pytest.param([_dep([370.0, 380.0]), _row("AdjustmentForAmortization", "Amortization expense", [2390.0, 2386.0])],
                 [2760.0, 2766.0], id="GILD"),
    pytest.param([_dep([669.0, 593.0]),
                  _row("avgo_Amortizationofintangibleandrightofuseassets", "Amortization of intangible and right-of-use assets",
                       [8089.0, 9417.0])], [8758.0, 10010.0], id="AVGO"),
    pytest.param([_dep([31.0, 29.0]), _row("syna_AcquiredIntangiblesAmortization", "Acquired intangibles amortization", [119.0, None])],
                 [150.0, 29.0], id="blank older year"),
])
def test_separate_amortization_is_added(rows, expected):
    got = _read(*rows)
    assert got.dep_amort == pytest.approx(expected)
    assert got.ebitda == pytest.approx([100.0 + expected[0], 90.0 + expected[1]])


@pytest.mark.parametrize("tag, label", [
    ("AmortizationOfFinancingCosts", "Amortization of debt issuance costs"),
    ("CapitalizedContractCostAmortization", "Amortization of deferred contract costs"),
    ("OperatingLeaseRightOfUseAssetAmortizationExpense", "Non-cash lease expense"),
    ("nflx_CostofServicesAmortizationofStreamingContentAssets", "Amortization of content assets"),
    ("AmortizationOfAboveAndBelowMarketLeases", "Amortization from above (below) market lease intangibles, net"),
    (_INTANGIBLES, "Revenue reduction associated with amortization of customer contracts"),
    ("cwen_AmortizationOfIntangiblesAndOutOfMarketContracts", "Amortization of intangibles"),
    ("es_AmortizationIncludingAmortizationOfRegulatoryAssetLi", "Amortization"),
    ("wab_AmortizationOfIntangibleLiability", "Below market intangible amortization"),
    ("AccretionAmortizationOfDiscountsAndPremiumsInvestments", "Amortization"),
])
def test_other_amortization_is_not_added(tag, label):
    assert _read(_dep([50.0, 40.0]), _row(tag, label, [20.0, 10.0])).dep_amort == [50.0, 40.0]


def test_a_part_of_the_chosen_row_is_not_added():
    # Another parent, a breakdown, and a section that adds up only without the row.
    part = [20.0, 10.0]
    assert _read(_dep([50.0, 40.0]), _row(_INTANGIBLES, "Amortization of intangible assets", part, parent="us-gaap_Depreciation",
                                          level=3)).dep_amort == [50.0, 40.0]
    assert _read(_dep([50.0, 40.0]), _row(_INTANGIBLES, "Amortization of intangible assets", part, dimension=True)
                 ).dep_amort == [50.0, 40.0]
    total = _row(_OCF, "Net cash from operations", [150.0, 130.0], parent=None, bucket="NetCashFromOperatingActivities", level=1)
    income = _row("ProfitLoss", "Net income", [100.0, 90.0])
    assert _read(total, income, _dep([50.0, 40.0]), _row(_INTANGIBLES, "Amortization of intangible assets", part)
                 ).dep_amort == [50.0, 40.0]


def test_the_section_can_add_up_with_calculation_weights():
    total = _row(_OCF, "Net cash from operations", [120.0, 100.0], parent=None, bucket="NetCashFromOperatingActivities", level=1)
    gain = {**_row("GainLossOnSaleOfBusiness", "Gain on sale", [30.0, 30.0]), "weight": -1.0}
    assert _read(total, _row("ProfitLoss", "Net income", [100.0, 90.0]), gain, _dep([50.0, 40.0]),
                 _row(_INTANGIBLES, "Amortization of intangible assets", [20.0, 10.0])).dep_amort == [50.0, 40.0]


def test_a_small_row_is_added_when_the_section_adds_up_either_way():
    total = _row(_OCF, "Net cash from operations", [10055.0, 9000.0], parent=None, bucket="NetCashFromOperatingActivities", level=1)
    assert _read(total, _row("ProfitLoss", "Net income", [10000.0, 8950.0]), _dep([50.0, 45.0]),
                 _row(_INTANGIBLES, "Amortization of intangible assets", [5.0, 5.0])).dep_amort == [55.0, 50.0]


def test_a_repeated_or_negative_row_is_not_added_twice():
    row = _row(_INTANGIBLES, "Amortization of intangible assets", [20.0, 10.0])
    assert _read(_dep([50.0, 40.0]), row, row).dep_amort == [70.0, 50.0]
    assert _read(_dep([50.0, 40.0]), _row(_INTANGIBLES, "Amortization of intangible assets", [-20.0, 10.0])).dep_amort == [50.0, 40.0]
