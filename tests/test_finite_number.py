import math

import pytest

from shortlist.backtest.prices import _is_finite_number
from shortlist.research.capital_allocation import _num as ca_num
from shortlist.research.options import _num as opt_num
from shortlist.research.peers import _num as peers_num
from shortlist.research.reverse_dcf import _finite

COERCERS = [ca_num, opt_num, peers_num]
PREDICATES = [_is_finite_number, _finite]


@pytest.mark.parametrize("fn", COERCERS)
@pytest.mark.parametrize("value, expected", [
    (3, 3.0), (-2.5, -2.5), (0, 0.0),
    (True, None), (False, None), (None, None), ("3", None),
    (math.nan, None), (math.inf, None), (-math.inf, None),
])
def test_finite_number_coercion(fn, value, expected):
    out = fn(value)
    assert out == expected
    if expected is not None:
        assert type(out) is float


@pytest.mark.parametrize("fn", PREDICATES)
@pytest.mark.parametrize("value, expected", [
    (3, True), (-2.5, True), (0, True),
    (True, False), (None, False), ("3", False),
    (math.nan, False), (math.inf, False), (-math.inf, False),
])
def test_is_finite_number(fn, value, expected):
    assert fn(value) is expected
