"""Stock-based compensation per fiscal year, from the EDGAR cash-flow statement."""
from __future__ import annotations

import pandas as pd

from shortlist.data.sources.fmp import _normalize_fmp
from shortlist.providers._edgar_facts import extract_financials
from shortlist.providers._gaap_tags import STOCK_COMP_TAG

FY = ["2025-12-31 (FY)", "2024-12-31 (FY)"]


def _row(vals, concept=f"us-gaap_{STOCK_COMP_TAG}", dimension=False):
    return {"label": "x", "concept": concept, "standard_concept": "Wrong", "dimension": dimension,
            "level": 1, **dict(zip(FY, vals, strict=True))}


def _stock_comp(*rows):
    income = pd.DataFrame([_row([100.0, 90.0], "us-gaap_Revenues")])
    ocf = _row([50.0, 40.0], "us-gaap_NetCashProvidedByUsedInOperatingActivities")
    return extract_financials(income, pd.DataFrame([ocf, *rows]), pd.DataFrame(),
                              shares_diluted=None).stock_comp


def test_stock_comp_is_read_by_raw_concept():
    assert _stock_comp(_row([30.0, 20.0])) == [30.0, 20.0]


def test_no_row_gives_no_series():
    assert _stock_comp() == []


def test_a_gap_year_gives_no_series():
    assert _stock_comp(_row([30.0, float("nan")])) == []


def test_a_negative_row_gives_no_series():
    assert _stock_comp(_row([-30.0, 20.0])) == []


def test_a_dimensional_row_is_not_used():
    assert _stock_comp(_row([30.0, 20.0], dimension=True)) == []


def test_fmp_never_supplies_stock_comp():
    # FMP reports a missing value as 0, and the merge would fill an EDGAR gap with it.
    st = _normalize_fmp("X", {
        "income": [{"date": "2025-12-31", "revenue": 100}], "balance": [],
        "cashflow": [{"date": "2025-12-31", "operatingCashFlow": 50, "stockBasedCompensation": 0}],
    }).statements
    assert st.stock_comp == []
