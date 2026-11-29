"""The /deep Beneish line: M plus the terms that push it up, prompt-only."""
from __future__ import annotations

import dataclasses

import pytest

from shortlist.models import ScoreCard, StockMetrics
from shortlist.research import beneish, cachekey
from shortlist.stats import beneish_m

ON = {"enabled": True}
FLAT = {"DSRI": 1.0, "GMI": 1.0, "AQI": 1.0, "SGI": 1.0, "DEPI": 1.0, "SGAI": 1.0,
        "LVGI": 1.0, "TATA": 0.0}


def _m(idx):
    return StockMetrics(ticker="X", beneish_indices=idx, beneish_m=beneish_m(idx))


def test_names_the_largest_upward_terms_by_their_push_not_their_level():
    idx = {**FLAT, "SGI": 1.30, "DSRI": 1.50, "TATA": 0.08, "SGAI": 1.4}
    line = beneish.context_line(_m(idx), ON)
    assert line.startswith(f"Beneish M-score: {beneish_m(idx):.2f}")
    # pushes: TATA 4.679*0.08=0.37, DSRI 0.92*0.5=0.46, SGI 0.892*0.3=0.27; SGAI is negative.
    assert "receivables vs sales (DSRI 1.50) +0.46, accruals (TATA 0.08) +0.37, " \
           "sales growth (SGI 1.30) +0.27." in line
    assert "SGAI" not in line
    assert "NOT a filing quote" in line


def test_an_unchanged_year_names_no_term():
    line = beneish.context_line(_m(FLAT), ON)
    assert "No term pushes M up." in line
    assert "-2.48" in line


@pytest.mark.parametrize("cfg", [None, {}, {"enabled": False}])
def test_off_unless_enabled(cfg):
    assert beneish.context_line(_m(FLAT), cfg) is None


def test_abstains_without_m():
    assert beneish.context_line(StockMetrics(ticker="X"), ON) is None


def _card(m):
    return ScoreCard(ticker="X", composite=50.0, quality=50.0, moat=None, growth=None,
                     momentum=None, value=50.0, opportunity=50.0, insider=None,
                     metrics=m, sic_bucket="unknown")


def test_the_cache_key_moves_with_the_rendered_line():
    cfg = {"research": {"beneish": ON}}
    a = cachekey.context_digest(_card(_m(FLAT)), config=cfg)
    b = cachekey.context_digest(_card(_m({**FLAT, "DSRI": 1.5})), config=cfg)
    assert a != b
    off = {"research": {"beneish": {"enabled": False}}}
    assert (cachekey.context_digest(_card(_m(FLAT)), config=off)
            == cachekey.context_digest(_card(_m({**FLAT, "DSRI": 1.5})), config=off))


def test_the_line_reaches_the_quant_context_not_the_filing_text():
    from shortlist.research.assess import _quant_context
    card = _card(dataclasses.replace(_m({**FLAT, "DSRI": 1.5})))
    q = _quant_context(card, bmcfg=ON)
    assert "Beneish M-score:" in q and "QUANT CONTEXT" in q


def test_negative_coefficient_terms_are_named_for_their_fall():
    line = beneish.context_line(_m({**FLAT, "LVGI": 0.5, "SGAI": 0.5}), ON)
    assert "falling leverage (LVGI 0.50) +0.16" in line
    assert "falling SG&A vs sales (SGAI 0.50) +0.09" in line
