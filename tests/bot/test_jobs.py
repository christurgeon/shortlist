import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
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
    assert store.take() is None and store.line()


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
    assert store.retry(job_id) is False and store.take() is None and not store.line()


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


def test_a_reminder_is_due_the_day_after_and_only_once(store):
    store.remind("NKE", date(2027, 3, 18))
    store.remind("NKE", date(2027, 3, 20))       # a newer date replaces the old one
    assert store.due(date(2027, 3, 20)) == []
    assert store.due(date(2027, 3, 21)) == [("NKE", date(2027, 3, 20), "")]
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


def _age(store, days):
    with sqlite3.connect(store.path) as db:
        db.execute("UPDATE jobs SET created = datetime('now', ?)", (f"-{days} days",))


def test_an_answer_is_too_old_one_day_after_it_was_made(store):
    _queued(store)
    _age(store, 2)
    store.answered(1, "[]")
    assert [a for _, a in store.unsent()] == ["[]"]
    _age(store, 2)
    assert store.unsent() == []


def test_old_ended_jobs_are_deleted_at_a_start(store):
    _queued(store)
    store.done(store.take().id)
    waiting = _queued(store, 2)
    _age(store, 40)
    store.recover()
    assert store.get(1) is None and store.get(waiting) is not None


def test_a_locked_file_is_not_damage(store):
    with closing(sqlite3.connect(store.path, isolation_level=None)) as other:
        other.execute("BEGIN EXCLUSIVE")
        with pytest.raises(sqlite3.OperationalError):
            JobStore(store.path, timeout=0.05)
    assert not JobStore(store.path).was_damaged


def test_two_threads_never_take_the_same_job(store):
    for i in range(1, 21):
        _queued(store, i)
    with ThreadPoolExecutor(4) as pool:
        ids = [j.id for j in pool.map(lambda _: store.take(), range(20)) if j]
    assert sorted(ids) == list(range(1, 21))
