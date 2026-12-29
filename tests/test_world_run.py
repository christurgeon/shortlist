from datetime import date, timedelta

import httpx
import pytest

from shortlist import source_health as sh
from shortlist.world import cli, readers, store

TODAY = date(2026, 12, 29)
S = readers.Series("a", "Number A", "%", 0, 10, 8)


def _run(tmp_path, *fetches, today=TODAY):
    sources = tuple(readers.Source(f"src{i}", (S._replace(key=f"k{i}"),), f)
                    for i, f in enumerate(fetches))
    return cli.run(str(tmp_path / "w"), health_path=str(tmp_path / "h.json"), today=today,
                   client=httpx.Client(), sources=sources)


def _gives(key, *points):
    return lambda client, today, first: {key: list(points)}


def _raises(error):
    def fetch(client, today, first):
        raise error
    return fetch


def _alerts(tmp_path):
    return sh.pending_alerts(path=str(tmp_path / "h.json"))


def test_a_correction_is_a_new_row_and_the_same_value_is_not(tmp_path):
    def save(value, day):
        return store.append_new(tmp_path, "a", [("2026-11-01", value)], source="s", today=day)

    assert [save(4.0, TODAY), save(4.0, TODAY + timedelta(1)), save(4.1, TODAY + timedelta(2))] == [1, 0, 1]
    assert [(r["value"], r["first_seen"]) for r in store.rows(tmp_path, "a")] == [
        (4.0, "2026-12-29"), (4.1, "2026-12-31")]
    assert store.load(tmp_path, "a") == {"2026-11-01": 4.1}


def test_a_source_that_recalculates_its_history_does_not_fill_the_disk(tmp_path):
    old, recent = ("2001-01-01", 1.0), ("2026-12-01", 1.0)
    store.append_new(tmp_path, "a", [old, recent], source="s", today=TODAY)
    assert store.append_new(tmp_path, "a", [(old[0], 2.0), (recent[0], 2.0)], source="s", today=TODAY) == 1
    assert store.load(tmp_path, "a") == {"2001-01-01": 1.0, "2026-12-01": 2.0}


def test_a_line_cut_by_a_crash_does_not_spoil_the_next_row(tmp_path):
    store.append_new(tmp_path, "a", [("2026-12-01", 1.0)], source="s", today=TODAY)
    with open(tmp_path / "a.jsonl", "a") as fh:
        fh.write('{"period": "2026-12-0')
    store.append_new(tmp_path, "a", [("2026-12-02", 2.0)], source="s", today=TODAY)
    assert store.load(tmp_path, "a") == {"2026-12-01": 1.0, "2026-12-02": 2.0}


def test_one_failed_source_does_not_stop_the_others_and_keeps_its_old_value(tmp_path):
    good = _gives("k1", ("2026-12-28", 5.0))
    assert _run(tmp_path, _gives("k0", ("2026-12-28", 4.0)), good) == 0
    assert _run(tmp_path, _raises(readers.FormatChanged("no column")), good) == 0
    assert store.load(tmp_path / "w", "k0") == {"2026-12-28": 4.0}
    (alert,) = _alerts(tmp_path)
    assert "src0" in alert and "no column" in alert and "code update" in alert


def test_the_job_fails_only_when_all_sources_fail(tmp_path):
    down = _raises(httpx.ConnectError("no route"))
    assert _run(tmp_path, down, down) == 1
    assert _alerts(tmp_path) == []          # one bad day of the network is not a changed format


@pytest.mark.parametrize("points, words", [
    ([("2026-12-28", 504.0)], "outside"), ([("2027-03-01", 5.0)], "in the future"), ([], "no values")])
def test_an_impossible_value_is_not_saved(tmp_path, points, words):
    assert _run(tmp_path, _gives("k0", *points)) == 1
    assert store.load(tmp_path / "w", "k0") == {}
    assert words in _alerts(tmp_path)[0]


def test_a_source_that_stops_is_reported_with_its_last_date(tmp_path):
    fetch = _gives("k0", ("2026-12-28", 5.0))
    assert _run(tmp_path, fetch) == 0 and _alerts(tmp_path) == []
    assert _run(tmp_path, fetch, today=TODAY + timedelta(8)) == 0
    (alert,) = _alerts(tmp_path)
    assert "too old" in alert and "2026-12-28" in alert


@pytest.mark.parametrize("code, status", [(403, sh.DENIED), (404, sh.SCHEMA), (500, sh.ERROR)])
def test_the_http_status_decides_the_alert(tmp_path, code, status):
    request = httpx.Request("GET", "https://example.com/?api_key=SECRET")
    error = httpx.HTTPStatusError("SECRET", request=request, response=httpx.Response(code))
    src = readers.Source("s", (S,), _raises(error))
    assert cli._one(src, httpx.Client(), str(tmp_path), TODAY) == (status, f"HTTP {code}")


def test_a_missing_key_is_skipped_without_an_alert(tmp_path, monkeypatch):
    monkeypatch.delenv("EIA_API_KEY", raising=False)
    oil = next(s for s in readers.SOURCES if s.name == "EIA oil price")
    assert _run(tmp_path, oil.fetch, _gives("k1", ("2026-12-28", 5.0))) == 0
    assert _alerts(tmp_path) == []


def test_each_series_key_is_used_once():
    keys = [s.key for source in readers.SOURCES for s in source.series]
    assert len(keys) == len(set(keys)) == 12
