"""An absent value must read as None, never as 0 or False, or a data gap becomes a fact."""
from dataclasses import fields

import pytest

from shortlist.data.models import _AUX_DEFAULTS, _DEFAULTS, TickerSnapshot
from shortlist.models import ScoreCard, StockMetrics


def _set_fields(obj) -> dict:
    return {f.name: getattr(obj, f.name) for f in fields(obj)
            if getattr(obj, f.name) is not None}


def test_stock_metrics_default_to_none():
    assert _set_fields(StockMetrics(ticker="X")) == {"ticker": "X", "sources": {}}


def test_score_card_defaults():
    card = ScoreCard(ticker="X", composite=0.0, quality=None, moat=None, growth=None,
                     momentum=None, value=None, opportunity=None, insider=None)
    assert _set_fields(card) == {"ticker": "X", "composite": 0.0, "gates": [], "flags": [],
                                 "confidence": 1.0, "scored": True, "abstentions": [],
                                 "thin": False}


def test_an_empty_snapshot_has_no_section():
    assert _set_fields(TickerSnapshot(ticker="X", as_of="2026-06-01")) == {
        "ticker": "X", "as_of": "2026-06-01", "raw": {}, "provenance": {}, "errors": []}


@pytest.mark.parametrize("section", [*_DEFAULTS.values(), *_AUX_DEFAULTS.values()],
                         ids=lambda c: c.__name__)
def test_every_optional_section_field_defaults_to_none(section):
    empty = section()
    for f in fields(section):
        value = getattr(empty, f.name)
        if str(f.type).startswith("Optional["):
            assert value is None, f.name
        elif f.name == "last_report_date_estimated":
            assert value is True
        else:
            assert value == [] or value is False, f.name
