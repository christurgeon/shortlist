"""Beneish indices travel EdgarSource -> Statements -> merge -> bridge, and stay out of
the coverage denominator."""
from __future__ import annotations

import dataclasses

import pytest

from shortlist.data.bridge import snapshot_to_metrics
from shortlist.data.models import _NON_SIGNAL_FIELDS, Statements, TickerSnapshot
from shortlist.data.sources import EdgarSource
from shortlist.stats import beneish_m

from test_edgar_facts_beneish import _balance, _cashflow, _expected, _income
from test_edgar_source_financials import _FakeFinancials

IDX = {"DSRI": 1.2, "GMI": 1.1, "AQI": 1.0, "SGI": 1.3, "DEPI": 1.0, "SGAI": 0.9,
       "LVGI": 1.0, "TATA": 0.05}


def test_edgar_source_carries_the_indices_into_statements():
    src = EdgarSource.__new__(EdgarSource)
    src.name = "edgar"
    st = src._build_financials_snapshot(
        "X", _FakeFinancials(_income(), _cashflow(), _balance())).statements
    assert st.beneish_indices == {k: pytest.approx(v) for k, v in _expected().items()}


def test_bridge_computes_m_from_the_indices():
    snap = TickerSnapshot(ticker="X", statements=Statements(
        fiscal_years=[2025], revenue=[1.0], beneish_indices=IDX))
    m = snapshot_to_metrics(snap)
    assert m.beneish_indices == IDX
    assert m.beneish_m == pytest.approx(beneish_m(IDX))


def test_bridge_leaves_m_none_without_indices():
    m = snapshot_to_metrics(TickerSnapshot(ticker="X", statements=Statements(
        fiscal_years=[2025], revenue=[1.0])))
    assert m.beneish_m is None and m.beneish_indices is None


def test_indices_are_not_a_coverage_signal():
    assert "beneish_indices" in _NON_SIGNAL_FIELDS
    with_idx = TickerSnapshot(ticker="X", statements=Statements(
        fiscal_years=[2025], revenue=[1.0], beneish_indices=IDX))
    without = dataclasses.replace(with_idx, statements=dataclasses.replace(
        with_idx.statements, beneish_indices=None))
    assert with_idx.coverage() == without.coverage()


def test_old_snapshots_without_the_field_still_load():
    d = TickerSnapshot(ticker="X", statements=Statements(
        fiscal_years=[2025], revenue=[1.0])).to_dict()
    d["statements"].pop("beneish_indices", None)
    assert TickerSnapshot.from_dict(d).statements.beneish_indices is None
