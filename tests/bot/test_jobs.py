from datetime import date

import pytest
from shortlist.bot.jobs import JobStore


@pytest.fixture
def store(tmp_path):
    return JobStore(tmp_path / "state" / "jobs.sqlite")


def _queued(store, uid=1, name="deep", tickers=("NKE",), status=7):
    job_id = store.accept(uid, name, tickers)
    store.ready(job_id, status)
    return job_id


def test_jobs_run_in_order_once(store):
    a, b = _queued(store, 1), _queued(store, 2, "deep", ("NKE", "LULU"), None)
    first = store.take()
    assert (first.id, first.name, first.tickers, first.status_id, first.attempts) == (a, "deep", ("NKE",), 7, 1)
    store.done(a)
    assert store.take().id == b and store.take() is None


def test_an_update_that_arrives_twice_is_one_job(store):
    assert store.accept(5, "deep", ("NKE",)) is not None
    assert store.accept(5, "deep", ("NKE",)) is None


def test_the_offset_survives_a_restart(store, tmp_path):
    assert store.offset() is None
    store.accept(5, "deep", ("NKE",))
    store.skip(9)
    assert JobStore(tmp_path / "state" / "jobs.sqlite").offset() == 10


def test_a_lower_id_after_a_long_silence_is_a_restart_of_the_numbers(store):
    store.skip(900_000)
    store.accept(500, "deep", ("NKE",))
    assert store.offset() == 501


def test_a_job_without_its_status_message_is_not_taken(store):
    store.accept(1, "deep", ("NKE",))
    assert store.take() is None and store.busy()


def test_a_restart_runs_waiting_and_interrupted_jobs_again_once(store):
    new = store.accept(1, "deep", ("NKE",))
    running = _queued(store, 2, tickers=("AXON",))
    store.take()
    assert store.recover() == []
    assert [store.take().id, store.take().id] == [new, running]
    failed = store.recover()                    # AXON was interrupted for the second time
    assert [j.id for j in failed] == [running]
    assert store.take().id == new


def test_a_crashed_job_gets_one_more_try(store):
    job_id = _queued(store)
    store.take()
    assert store.retry(job_id) is True
    assert store.take().attempts == 2
    assert store.retry(job_id) is False and store.take() is None and not store.busy()


def test_a_finished_job_never_runs_again(store):
    job_id = _queued(store)
    store.take()
    store.done(job_id)
    assert store.retry(job_id) is None and store.recover() == [] and store.take() is None


def test_a_quick_score_goes_before_waiting_research(store):
    a = _queued(store, 1)
    store.take()
    b, c = _queued(store, 2, tickers=("LMT",)), _queued(store, 3, "screen")
    assert [j.id for j in store.line()] == [a, c, b]
    assert store.take().id == c


def test_active_finds_a_stock_inside_a_longer_job(store):
    job_id = _queued(store, tickers=("NKE", "LULU"))
    assert store.active("deep", ("LULU",)) and not store.active("screen", ("LULU",))
    store.take()
    assert store.active("deep", ("NKE",))
    store.done(job_id)
    assert not store.active("deep", ("NKE",))


def test_a_reminder_is_due_the_day_after_and_only_once(store):
    store.remind("NKE", date(2027, 3, 18))
    store.remind("NKE", date(2027, 3, 20))       # a newer date replaces the old one
    assert store.due(date(2027, 3, 20)) == []
    assert store.due(date(2027, 3, 21)) == [("NKE", date(2027, 3, 20))]
    store.reminded("NKE")
    assert store.due(date(2027, 3, 22)) == []


def test_a_damaged_file_is_moved_away(tmp_path):
    path = tmp_path / "jobs.sqlite"
    path.write_bytes(b"not a database" * 100)
    store = JobStore(path)
    assert store.was_damaged and store.take() is None
    assert (tmp_path / "jobs.sqlite.damaged").exists()


def test_damage_behind_a_good_first_page_is_found(tmp_path):
    path = tmp_path / "jobs.sqlite"
    good = JobStore(path)
    for i in range(200):
        good.accept(i, "deep", ("NKE",))
    data = bytearray(path.read_bytes())
    data[4096:] = b"x" * (len(data) - 4096)
    path.write_bytes(data)
    store = JobStore(path)
    assert store.was_damaged and store.offset() is None and store.take() is None
