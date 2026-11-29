"""Beneish (1999) 8-variable M-score: indices from two fiscal years, then M."""
from __future__ import annotations

import math

import pytest

from shortlist.stats import BENEISH_COEFFICIENTS, beneish_indices, beneish_m


def _year(**kw):
    base = dict(sales=1000.0, gross_profit=400.0, receivables=100.0, current_assets=300.0,
                ppe=200.0, total_assets=1000.0, depreciation=20.0, sga=150.0,
                current_liabilities=150.0, long_term_debt=250.0,
                net_income=80.0, cfo=80.0)
    base.update(kw)
    return base


def test_an_unchanged_year_gives_every_index_one_and_the_neutral_m():
    idx = beneish_indices(_year(), _year())
    assert set(idx) == set(BENEISH_COEFFICIENTS)
    for k, v in idx.items():
        assert v == pytest.approx(0.0 if k == "TATA" else 1.0), k
    # -4.84 + (0.920 + 0.528 + 0.404 + 0.892 + 0.115 - 0.172 - 0.327)
    assert beneish_m(idx) == pytest.approx(-2.48)


def test_each_index_follows_its_definition():
    cur = _year(sales=1200.0, gross_profit=420.0, receivables=180.0, current_assets=330.0,
                ppe=210.0, total_assets=1100.0, depreciation=18.0, sga=170.0,
                current_liabilities=200.0, long_term_debt=300.0, net_income=90.0, cfo=40.0)
    idx = beneish_indices(cur, _year())
    assert idx["DSRI"] == pytest.approx((180 / 1200) / (100 / 1000))
    assert idx["GMI"] == pytest.approx((400 / 1000) / (420 / 1200))
    assert idx["AQI"] == pytest.approx((1 - 540 / 1100) / (1 - 500 / 1000))
    assert idx["SGI"] == pytest.approx(1.2)
    assert idx["DEPI"] == pytest.approx((20 / 220) / (18 / 228))
    assert idx["SGAI"] == pytest.approx((170 / 1200) / (150 / 1000))
    assert idx["LVGI"] == pytest.approx((500 / 1100) / (400 / 1000))
    assert idx["TATA"] == pytest.approx(50 / 1100)
    expected = -4.84 + sum(BENEISH_COEFFICIENTS[k] * v for k, v in idx.items())
    assert beneish_m(idx) == pytest.approx(expected)


@pytest.mark.parametrize("field", ["sales", "gross_profit", "receivables", "ppe",
                                   "total_assets", "depreciation", "sga"])
@pytest.mark.parametrize("bad", [0.0, -5.0, None, math.nan])
@pytest.mark.parametrize("which", ["cur", "prior"])
def test_abstains_when_a_positive_input_is_not_positive(field, bad, which):
    cur, prior = _year(), _year()
    (cur if which == "cur" else prior)[field] = bad
    assert beneish_indices(cur, prior) is None


@pytest.mark.parametrize("field", ["current_assets", "current_liabilities",
                                   "long_term_debt", "net_income", "cfo"])
def test_abstains_when_any_other_input_is_missing(field):
    cur = _year()
    cur[field] = None
    assert beneish_indices(cur, _year()) is None


def test_zero_long_term_debt_is_valid_but_negative_is_not():
    assert beneish_indices(_year(long_term_debt=0.0), _year(long_term_debt=0.0)) is not None
    assert beneish_indices(_year(long_term_debt=-1.0), _year()) is None


def test_abstains_when_current_assets_and_ppe_fill_total_assets():
    # AQI's denominator, 1 - (CA + PPE)/TA, is zero.
    assert beneish_indices(_year(), _year(current_assets=800.0)) is None


def test_abstains_when_prior_leverage_is_zero():
    prior = _year(current_liabilities=0.0, long_term_debt=0.0)
    assert beneish_indices(_year(), prior) is None


def test_beneish_m_abstains_on_missing_indices():
    assert beneish_m(None) is None
    idx = beneish_indices(_year(), _year())
    del idx["SGI"]
    assert beneish_m(idx) is None
    assert beneish_m({**beneish_indices(_year(), _year()), "SGI": math.nan}) is None
