import json
from types import SimpleNamespace

import pytest

from shortlist import source_health as sh
from shortlist.data import source_check as sc
from shortlist.data import source_probes as sp

DAYS = [f"2026-11-{d:02d}" for d in range(1, 21)]
TODAY = "2026-11-21"


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    monkeypatch.setattr(sp, "PROBES", ())


def _save(root, day, *, names=40, **changes):
    body = {"ticker": "X", "price": {"price": 10.0, "ret_1m": 0.0}, "social": None,
            "statements": {"revenue": [1, 2]}, "raw": {"yahoo": {"close_count": 1250}}, **changes}
    for i in range(names):
        folder = root / f"T{i}"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{day}.json").write_text(json.dumps(body))


@pytest.fixture
def root(tmp_path):
    for day in DAYS:
        _save(tmp_path / "s", day)
    return tmp_path / "s"


def test_a_normal_capture_is_healthy_and_a_zero_is_data(root):
    _save(root, TODAY)
    assert sc.check_capture(root, TODAY)[0] == sh.OK


def test_a_changed_price_format_is_found_although_nothing_raised(root):
    _save(root, TODAY, price={"price": None, "ret_1m": None}, raw={"yahoo": {"close_count": 0}})
    status, detail = sc.check_capture(root, TODAY)
    assert status == sh.SCHEMA
    assert all(f in detail for f in ("price.price", "price.ret_1m", "yahoo close_count"))
    assert "statements" not in detail


def test_a_list_of_empty_values_is_empty(root):
    _save(root, TODAY, statements={"revenue": [None, None]})
    assert "statements.revenue" in sc.check_capture(root, TODAY)[1]


def test_a_section_that_disappears_is_found(root):
    _save(root, TODAY, price=None)
    assert "price.price" in sc.check_capture(root, TODAY)[1]


def test_a_field_that_few_stocks_have_is_not_watched():
    past = [{"rare": 0.4, "often": 0.9}] * 10
    assert sc.lost({"often": 0.5}, past) == []
    assert sc.lost({"often": 0.4}, past) == ["often"]


def test_a_field_of_a_source_that_the_capture_does_not_read_is_not_watched():
    assert sc.lost({}, [{"profile.sector": 0.9, "often": 0.9}] * 10) == ["often"]


def test_a_new_store_has_nothing_to_compare():
    assert sc.lost({}, [{"a": 1.0}] * (sc.MIN_HISTORY - 1)) == []


def test_a_small_capture_is_an_error_and_not_a_changed_format(root):
    _save(root, TODAY, names=5)
    assert sc.check_capture(root, TODAY)[0] == sh.ERROR


def _snap(errors=(), **data):
    return [SimpleNamespace(errors=list(errors), **{"social": None, **data})]


@pytest.mark.parametrize("answer, status", [
    (_snap(social={"mentions": 5}), sh.OK), (_snap(), sh.SCHEMA),
    (_snap(["wsb: HTTP 500"]), sh.ERROR), ([], sh.ERROR)])
def test_a_probe_tells_no_data_from_an_error(answer, status):
    assert sc.check_probe("wsb", "SPY", "social", lambda t, s: answer)[0] == status


def test_one_broken_probe_does_not_stop_the_others_and_the_alert_names_the_source(root, tmp_path):
    _save(root, TODAY)
    asked = []

    def collect(tickers, sources):
        asked.append(sources[0])
        if sources == ["finra"]:
            raise RuntimeError("bug")
        return [SimpleNamespace(errors=[], short_interest=1, gov_contracts=1, lobbying=None, social=1)]

    path = str(tmp_path / "h.json")
    assert sc.run(root, TODAY, health_path=path, collect=collect) == 2
    assert asked == [p[0] for p in sc.PROBES]
    (alert,) = sh.pending_alerts(path=path)         # the finra error needs three in a row
    assert "lobbying" in alert and "code update" in alert


def test_each_probe_names_a_real_source_and_field():
    from shortlist.data.models import TickerSnapshot
    from shortlist.data.sources import _REGISTRY
    for source, _, field in sc.PROBES:
        assert source in _REGISTRY and hasattr(TickerSnapshot(ticker="X"), field)
