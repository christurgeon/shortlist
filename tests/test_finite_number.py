import math

import pytest

from shortlist._util import finite_number, is_finite_number

COERCERS = [finite_number]
PREDICATES = [is_finite_number]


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
