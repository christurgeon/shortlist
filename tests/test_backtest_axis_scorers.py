"""The backtest axis table must map each axis to its own scorer in `scoring`."""
from shortlist import scoring
from shortlist.backtest.signals import (
    _AXIS_SCORERS,
    MomentumSignalSource,
    XbrlSignalSource,
)


def test_each_axis_maps_to_the_scorer_with_its_name():
    axes = (*MomentumSignalSource._AXES, *XbrlSignalSource._AXES)
    assert set(_AXIS_SCORERS) == set(axes)
    for axis, scorer in _AXIS_SCORERS.items():
        assert scorer is getattr(scoring, f"{axis}_score"), axis
