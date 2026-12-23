import threading

import pytest

from shortlist._util import (first, from_millions, pct, pick, retry_after_seconds,
                             run_with_deadline)


def test_pick_returns_first_present_key():
    assert pick({"a": 1, "b": 2}, "a", "b") == 1


def test_pick_falls_through_absent_key():
    assert pick({"b": 2}, "a", "b") == 2


def test_pick_falls_through_present_but_null_key():
    # The bug `row.get(a, row.get(b))` would return None here; pick falls through.
    assert pick({"a": None, "b": 2}, "a", "b") == 2


def test_pick_returns_zero_not_skipped():
    # 0.0 is a real value (e.g. break-even EPS), not "missing" -> must be returned.
    assert pick({"a": 0.0, "b": 2}, "a", "b") == 0.0


def test_pick_none_when_all_absent_or_null():
    assert pick({"a": None}, "a", "b") is None


def test_first_unwraps_single_element_list():
    assert first([{"a": 1}]) == {"a": 1}


def test_first_returns_first_of_many():
    assert first([{"a": 1}, {"a": 2}]) == {"a": 1}


def test_first_passes_through_bare_dict():
    assert first({"a": 1}) == {"a": 1}


def test_first_none_for_empty_list():
    assert first([]) is None


def test_first_none_for_non_collection():
    assert first(None) is None
    assert first("oops") is None
    assert first(42) is None


def test_pct_converts_percentage_to_fraction():
    assert pct(42.0) == 0.42
    assert pct(0) == 0.0


def test_pct_none_for_non_numeric():
    # The isinstance guard tolerates soft-failure payloads (strings/None) that
    # the old `x is not None` guard would have crashed on (TypeError).
    assert pct(None) is None
    assert pct("5.2") is None


def test_from_millions_scales_to_absolute_dollars():
    assert from_millions(2500.0) == 2.5e9
    assert from_millions(0) == 0.0


def test_from_millions_none_for_non_numeric():
    assert from_millions(None) is None
    assert from_millions("1000") is None


def test_retry_after_seconds_numeric_header():
    assert retry_after_seconds("5", 1.0) == 5.0


def test_retry_after_seconds_falls_back_when_absent():
    assert retry_after_seconds(None, 4.0) == 4.0
    assert retry_after_seconds("", 4.0) == 4.0


def test_retry_after_seconds_caps_huge_values():
    assert retry_after_seconds("9999", 1.0) == 30.0
    assert retry_after_seconds(None, 1000.0) == 30.0


def test_retry_after_seconds_http_date_does_not_raise():
    # RFC-7231 HTTP-date form must NOT crash (the old bare float() did). A far-future
    # date clamps to the cap; the key property is it returns a finite, non-raising value.
    out = retry_after_seconds("Wed, 21 Oct 2099 07:28:00 GMT", 2.0)
    assert isinstance(out, float) and 0.0 <= out <= 30.0


def test_retry_after_seconds_garbage_header_falls_back():
    assert retry_after_seconds("not-a-date-or-number", 3.0) == 3.0


def test_retry_after_seconds_non_finite_header_falls_back():
    assert retry_after_seconds("nan", 3.0) == 3.0
    assert retry_after_seconds("inf", 3.0) == 3.0


def test_run_with_deadline_returns_the_result_from_a_named_daemon_thread():
    t = run_with_deadline(lambda stop: threading.current_thread(), 5, name="x-fetch")
    assert (t.name, t.daemon) == ("x-fetch", True)


@pytest.mark.parametrize("error", [ValueError("boom"), TimeoutError("inner")])
def test_run_with_deadline_reraises_the_same_exception(error):
    stops = []
    def work(stop):
        stops.append(stop)
        raise error
    with pytest.raises(type(error)) as caught:
        run_with_deadline(work, 5, name="x-fetch")
    assert caught.value is error and not stops[0].is_set()


@pytest.mark.parametrize("deadline_s", [0.05, 0, -1])
def test_run_with_deadline_sets_stop_and_raises_past_the_deadline(deadline_s):
    stopped = threading.Event()
    with pytest.raises(TimeoutError, match="^the request is over the deadline$"):
        run_with_deadline(lambda stop: stop.wait(5) and stopped.set(), deadline_s, name="x-fetch")
    assert stopped.wait(2)
