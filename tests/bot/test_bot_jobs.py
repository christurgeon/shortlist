import contextlib
import json
import os
import signal
import sqlite3
import subprocess
import sys
import threading
import time
from datetime import date, timedelta
from importlib.util import find_spec
from pathlib import Path

import pytest
from shortlist.bot import job as child
from shortlist.bot.chat import ChatMessage
from shortlist.bot.jobs import JobStore
from shortlist.bot.telegram import TelegramBot, parse_reminder


class Notifier:
    chat_id, token = "42", "T"
    def __init__(self): self.log, self.answers, self.n = [], [], 0
    def configured(self): return True
    def send_message(self, text): self.log.append(("message", text)); return True
    def send_rich(self, html, buttons=None):
        self.n += 1; self.log.append(("rich", self.n, html, buttons)); return self.n
    def edit_rich(self, mid, html, buttons=None): self.log.append(("edit", mid, html)); return True
    def answer_callback(self, qid, text=""): self.answers.append(text); return True
    def text(self): return " | ".join(str(x) for x in self.log)


class Proc:
    """A child that ends with `code`, or never when it is None."""
    pid = None
    def __init__(self, code): self.code = code
    def poll(self): return self.code


@pytest.fixture
def store(tmp_path):
    return JobStore(tmp_path / "jobs.sqlite")


def _bot(store, spawn=None):
    return TelegramBot(Notifier(), {"bot": {}}, store=store, spawn_fn=spawn)


def _text(uid, text):
    return {"update_id": uid, "message": {"text": text, "chat": {"id": 42, "type": "private"}}}


def _tap(uid, data):
    return {"update_id": uid, "callback_query": {
        "id": "q", "data": data, "from": {"id": 42}, "message": {"chat": {"id": 42, "type": "private"}}}}


def _work(bot):
    """Run what the worker thread has to do now."""
    bot._queue.put(None)
    bot._worker()


def test_a_quick_command_answers_while_a_job_runs(store):
    bot = _bot(store)
    bot._dispatch(_text(1, "/deep nke"))
    _work(bot)
    store.take()                                     # the job runs now
    bot._dispatch(_text(2, "/explain 13d"))
    _work(bot)
    assert "13D" in bot.notifier.text()


def test_a_waiting_job_says_so_and_keeps_its_message(store):
    bot = _bot(store)
    bot._dispatch(_text(1, "/deep nke"))
    _work(bot)
    store.take()
    bot._dispatch(_text(2, "/screen lulu"))
    _work(bot)
    assert "Waiting: LULU. 1 request is before it" in bot.notifier.log[-1][2]
    assert store.take().status_id == bot.notifier.n


def test_a_command_without_a_ticker_gets_the_usage_and_no_job(store):
    bot = _bot(store)
    bot._dispatch(_text(1, "/deep"))
    _work(bot)
    assert "Usage: /deep" in bot.notifier.text() and not store.busy()


def test_the_same_update_twice_is_one_job(store):
    bot = _bot(store)
    bot._dispatch(_text(1, "/deep nke"))
    bot._dispatch(_text(1, "/deep nke"))
    _work(bot)
    assert store.take() is not None and store.take() is None


def test_a_save_error_is_reported(store, monkeypatch):
    bot = _bot(store)
    def locked(*a): raise sqlite3.OperationalError("database is locked")
    monkeypatch.setattr(store, "accept", locked)
    bot._dispatch(_text(1, "/deep nke"))
    _work(bot)
    assert "could not save" in bot.notifier.text()
    assert "could not save" in bot._tapped(2, "d:NKE")


def _run_all(bot, store):
    while (job := store.take()) is not None:
        with contextlib.suppress(OSError):
            bot._run_child(job)
        bot._settle(job)


def test_a_crashed_child_runs_again_once_then_reports_the_failure(store):
    ran = []
    bot = _bot(store, lambda job_id: ran.append(job_id) or Proc(1))
    bot._dispatch(_text(1, "/deep nke"))
    _work(bot)
    _run_all(bot, store)
    assert len(ran) == 2 and not store.busy()
    assert bot.notifier.log[-1][0] == "edit" and "NKE" in bot.notifier.log[-1][2]
    assert "could not finish" in bot.notifier.log[-1][2]


def test_a_child_that_ends_after_its_answer_does_not_run_again(store):
    def spawn(job_id):
        store.done(job_id)
        return Proc(1)
    bot = _bot(store, spawn)
    bot._dispatch(_text(1, "/deep nke"))
    _work(bot)
    _run_all(bot, store)
    assert store.take() is None and "could not finish" not in bot.notifier.text()


def test_a_stop_ends_the_real_child_and_the_job_waits_for_the_next_start(store):
    procs = []
    def spawn(job_id):
        procs.append(subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"],
                                      env={**os.environ, **bot._mark(job_id)}))
        return procs[0]
    bot = _bot(store, spawn)
    bot._dispatch(_text(1, "/deep nke"))
    _work(bot)
    bot._stop.set()
    start = time.monotonic()
    bot._run_child(store.take())
    assert procs[0].wait(5) == -signal.SIGKILL and time.monotonic() - start < 10
    assert store.recover() == [] and store.take().attempts == 2


def test_the_child_continues_the_status_message_and_marks_the_job(store, monkeypatch):
    bot = _bot(store)
    bot._dispatch(_text(1, "/deep nke"))
    _work(bot)
    store.take(); store.recover()
    monkeypatch.setattr(bot, "_do_deep", lambda tickers: bot._start("Researching NKE"))
    child.run_job(bot, store, store.take())
    assert bot.notifier.log[-1] == ("edit", 1, "<p>This takes longer than usual. Researching NKE</p>")
    assert not store.busy()


def test_a_child_that_finds_no_status_message_records_the_new_one(store, monkeypatch):
    bot = _bot(store)
    store.accept(1, "deep", ("NKE",)); store.recover()
    job = store.take()
    monkeypatch.setattr(bot, "_do_deep", lambda tickers: bot._start("Researching NKE"))
    child.run_job(bot, store, job)
    assert store.get(job.id).status_id == 1


def _soon(days=30):
    return date.today() + timedelta(days=days)


def test_a_reminder_tap_is_checked():
    day = _soon()
    assert parse_reminder(f"e:NKE:{day}") == ("NKE", day)
    for bad in ("e:NKE", "e:NKE:x", f"e:../x:{day}", f"d:NKE:{day}", f"e:NKE:{_soon(-5)}",
                f"e:NKE:{_soon(900)}", f"e:NKE:{day}:1"):
        assert parse_reminder(bad) is None


def test_a_reminder_offers_the_research_and_starts_nothing(store, monkeypatch):
    bot = _bot(store)
    assert str(_soon(31)) in bot._tapped(1, f"e:NKE:{_soon()}")
    bot._send_reminders(_soon(30))
    assert bot.notifier.log == []
    bot._send_reminders(_soon(31))
    bot._send_reminders(_soon(32))
    assert len(bot.notifier.log) == 1 and not store.busy()
    assert bot.notifier.log[0][3] == [[("Full research", "d:NKE")]]


def test_a_reminder_that_cannot_be_sent_stays(store):
    bot = _bot(store)
    bot._tapped(1, f"e:NKE:{_soon()}")
    bot.notifier.send_rich = lambda *a: None
    bot.notifier.send_message = lambda text: False
    bot._send_reminders(_soon(31))
    assert store.due(_soon(31)) == [("NKE", _soon())]


def test_a_spawn_that_fails_is_tried_again_then_reported(store):
    def spawn(job_id): raise OSError("Cannot allocate memory")
    bot = _bot(store, spawn)
    bot._dispatch(_text(1, "/deep nke"))
    _work(bot)
    _run_all(bot, store)
    assert not store.busy() and "could not finish" in bot.notifier.log[-1][2]


def test_the_end_of_a_job_also_ends_a_process_in_another_session(store, tmp_path):
    """The claude process has its own session, so the process group of the child is not enough."""
    pid_file, bot = tmp_path / "pid", _bot(store)
    code = ("import subprocess\n"
            "p = subprocess.Popen(['sleep', '60'], start_new_session=True)\n"
            f"open({str(pid_file)!r}, 'w').write(str(p.pid))\n")     # the child ends, sleep stays
    subprocess.run([sys.executable, "-c", code], env={**os.environ, **bot._mark(3)}, check=True)
    stat = Path(f"/proc/{pid_file.read_text()}/stat")
    bot._kill_job(33)
    assert stat.exists() and " S " in stat.read_text()
    bot._kill_job(3)
    end = time.monotonic() + 5
    while stat.exists() and " Z " not in stat.read_text() and time.monotonic() < end:
        time.sleep(0.02)
    assert not stat.exists() or " Z " in stat.read_text()


def test_a_status_that_could_not_be_saved_does_not_block_the_job(store, monkeypatch):
    bot = _bot(store)
    real, calls = store.ready, []
    def ready(*a):
        calls.append(a)
        if len(calls) == 1:
            raise sqlite3.OperationalError("database is locked")
        real(*a)
    monkeypatch.setattr(store, "ready", ready)
    bot._dispatch(_text(1, "/deep nke"))
    _work(bot)
    bot._open_waiting()
    assert store.take().status_id == 1


def test_an_answer_that_did_not_arrive_is_sent_again_without_new_research(store, monkeypatch):
    bot, ran = _bot(store), []
    bot._dispatch(_text(1, "/deep nke"))
    _work(bot)
    def deep(tickers):
        ran.append(tickers)
        bot._start("Researching NKE")
        bot._finish(ChatMessage("<p>the answer</p>", "the answer", [[("Run again", "d:NKE")]]))
    monkeypatch.setattr(bot, "_do_deep", deep)
    edit, send = bot.notifier.edit_rich, bot.notifier.send_message
    monkeypatch.setattr(bot.notifier, "edit_rich", lambda mid, html, b=None: "answer" not in html)
    monkeypatch.setattr(bot.notifier, "send_message", lambda text: False)
    child.run_job(bot, store, store.take())
    assert not store.busy()
    monkeypatch.setattr(bot.notifier, "edit_rich", edit)
    monkeypatch.setattr(bot.notifier, "send_message", send)
    bot._send_unsent()
    bot._send_unsent()
    assert len(ran) == 1
    assert [x for x in bot.notifier.log if "the answer" in x[2]] == [("edit", 1, "<p>the answer</p>")]


def test_a_crash_after_the_answer_does_not_run_the_job_again(store, monkeypatch):
    bot = _bot(store, lambda job_id: Proc(1))
    bot._dispatch(_text(1, "/deep nke"))
    _work(bot)
    job = store.take()
    bot.resume(job)
    bot._start("Researching NKE")
    bot._finish(ChatMessage("<p>the answer</p>", "the answer", []))      # then the process dies
    assert store.recover() == [] and store.take() is None


def test_the_sixth_waiting_job_is_refused_and_not_saved(store):
    bot = _bot(store)
    for i, t in enumerate(("NKE", "LULU", "AXON", "MSFT", "NVDA", "LMT", "AAPL"), 1):
        bot._dispatch(_text(i, f"/deep {t}"))
    _work(bot)
    jobs = []
    while (job := store.take()) is not None:
        jobs.append(job.tickers[0])
    assert jobs == ["NKE", "LULU", "AXON", "MSFT", "NVDA"]
    assert bot.notifier.text().count("Too many requests") == 2


def test_a_full_queue_also_refuses_a_tap(store):
    bot = _bot(store)
    for i, t in enumerate(("NKE", "LULU", "AXON", "MSFT", "NVDA"), 1):
        assert "Too many" not in bot._tapped(i, f"d:{t}")
    assert "Too many requests" in bot._tapped(9, "d:LMT")


def test_a_typed_command_for_a_stock_that_runs_starts_nothing(store):
    bot = _bot(store)
    bot._dispatch(_text(1, "/deep nke, lulu"))
    _work(bot)
    store.take()
    bot._dispatch(_text(2, "/deep lulu"))
    _work(bot)
    assert store.take() is None and "already" in bot.notifier.text()


def test_a_waiting_job_shows_how_many_are_before_it(store):
    bot = _bot(store)
    for i, t in enumerate(("NKE", "LULU", "AXON"), 1):
        bot._dispatch(_text(i, f"/deep {t}"))
    _work(bot)
    assert "Waiting: LULU. 1 request is before it." in bot.notifier.log[1][2]
    assert "Waiting: AXON. 2 requests are before it." in bot.notifier.log[2][2]
    bot.store.done(store.take().id)
    store.take()
    bot._show_line()
    assert "Waiting: AXON. 1 request is before it." in bot.notifier.log[-1][2]


def test_a_reminder_is_not_sent_twice_when_the_store_fails(store, monkeypatch):
    bot = _bot(store)
    bot._tapped(1, f"e:NKE:{_soon()}")
    def locked(*a): raise sqlite3.OperationalError("database is locked")
    monkeypatch.setattr(store, "reminded", locked)
    for _ in range(2):
        with pytest.raises(sqlite3.OperationalError):
            bot._send_reminders(_soon(31))
    assert bot.notifier.log == []


def test_a_stock_that_the_limit_dropped_is_not_in_progress(store):
    bot = _bot(store)
    bot._dispatch(_text(1, "/deep nke lulu axon lmt"))      # only the first 3 run
    _work(bot)
    assert "LMT" not in bot.notifier.log[-1][2]
    assert "already" not in bot._tapped(2, "d:LMT") and "already" in bot._tapped(3, "d:AXON")


def _run_loop(bot, until):
    """Run the real runner thread until `until()` is true."""
    t = threading.Thread(target=bot._runner, daemon=True)
    t.start()
    end = time.monotonic() + 10
    while not until() and time.monotonic() < end:
        time.sleep(0.01)
    bot._stop.set()
    bot._wake.set()
    t.join(5)
    assert until() and not t.is_alive()


def test_the_runner_retries_a_crash_and_then_runs_the_next_job(store):
    ran = []
    def spawn(job_id):
        ran.append(job_id)
        if len(ran) > 1:
            store.done(job_id)
        return Proc(1 if len(ran) == 1 else 0)
    bot = _bot(store, spawn)
    bot._dispatch(_text(1, "/deep nke"))
    bot._dispatch(_text(2, "/deep lulu"))
    _work(bot)
    _run_loop(bot, lambda: not store.busy())
    assert ran == [1, 1, 2]


def test_the_runner_continues_after_a_store_error_when_a_job_ends(store, monkeypatch):
    bot = _bot(store, lambda job_id: Proc(1))
    real, calls = store.retry, []
    def retry(job_id):
        calls.append(job_id)
        if len(calls) == 1:
            raise sqlite3.OperationalError("database is locked")
        return real(job_id)
    monkeypatch.setattr(store, "retry", retry)
    monkeypatch.setattr("shortlist.bot.telegram._ERROR_WAIT_S", 0.01)
    bot._dispatch(_text(1, "/deep nke"))
    _work(bot)
    _run_loop(bot, lambda: not store.busy())
    assert "could not finish" in bot.notifier.text()


def test_the_runner_sends_what_waits_and_opens_announced_jobs(store):
    store.accept(1, "deep", ("NKE",))
    store.answered(1, json.dumps(["<p>late</p>", "late", []]))
    store.remind("LMT", date.today() - timedelta(days=3))
    job_id = store.accept(2, "deep", ("LULU",))
    bot = _bot(store, lambda job_id: store.done(job_id) or Proc(0))
    bot._announced.append((job_id, None))
    _run_loop(bot, lambda: not store.busy() and "LMT" in bot.notifier.text())
    assert "late" in bot.notifier.text() and store.unsent() == []


def test_a_job_over_the_time_limit_is_killed(store, monkeypatch):
    monkeypatch.setattr("shortlist.bot.telegram._JOB_LIMIT_S", 0)
    procs = []
    def spawn(job_id):
        procs.append(subprocess.Popen(["sleep", "60"]))
        return procs[0]
    bot = _bot(store, spawn)
    bot._dispatch(_text(1, "/deep nke"))
    _work(bot)
    bot._run_child(store.take())
    assert procs[0].poll() == -signal.SIGKILL


def test_a_store_error_while_the_line_is_shown_does_not_end_the_child(store, monkeypatch):
    bot = _bot(store, lambda job_id: Proc(0))
    bot._dispatch(_text(1, "/deep nke"))
    _work(bot)
    job = store.take()
    def locked(): raise sqlite3.OperationalError("database is locked")
    monkeypatch.setattr(store, "line", locked)
    bot._run_child(job)


def test_the_end_of_a_job_kills_what_it_left_and_the_line_is_shown(store, monkeypatch):
    bot, killed = _bot(store, lambda job_id: Proc(1)), []
    monkeypatch.setattr(bot, "_kill_job", killed.append)
    for i, t in enumerate(("NKE", "LULU", "AXON"), 1):
        bot._dispatch(_text(i, f"/deep {t}"))
    _work(bot)
    store.done(store.take().id)
    job = store.take()
    bot._run_child(job)
    assert "Waiting: AXON. 1 request is before it." in bot.notifier.log[-1][2]
    bot._settle(job)
    assert killed == [job.id]


def test_the_child_command_names_the_job_and_carries_the_mark(store, monkeypatch):
    seen = {}
    monkeypatch.setattr(subprocess, "Popen", lambda args, **k: seen.update(args=args, **k))
    bot = _bot(store)
    bot._spawn_child(7)
    assert seen["args"] == [sys.executable, "-m", "shortlist.bot.job", "7", "--config", str(bot.config_path)]
    assert bot._mark(7).items() <= seen["env"].items() and "PATH" in seen["env"]
    assert find_spec("shortlist.bot.job") is not None


@pytest.fixture
def child_main(store, monkeypatch):
    """job.main with a fake Telegram and the store of the test. Returns (run, notifier, handled)."""
    notifier, handled = Notifier(), []
    monkeypatch.setattr("shortlist.bot.notify.TelegramNotifier", lambda: notifier)
    monkeypatch.setattr(child, "load_bot_config", lambda path: {"bot": {"jobs_db": str(store.path)}})
    monkeypatch.setattr(TelegramBot, "_handle", lambda self, cmd: handled.append(cmd.tickers))
    monkeypatch.setattr(TelegramBot, "_send_health_alerts", lambda self: None)
    return lambda job_id: child.main([str(job_id), "--config", "x"]), notifier, handled


def test_the_child_runs_only_a_running_job(store, child_main):
    run, _, handled = child_main
    job_id = store.accept(1, "deep", ("NKE",))
    store.ready(job_id, 5)
    assert run(job_id) == 0 and handled == []
    store.take()
    assert run(job_id) == 0 and handled == [("NKE",)] and not store.busy()
    assert run(job_id) == 0 and len(handled) == 1


def test_a_child_that_finds_a_damaged_file_says_so(store, child_main):
    run, notifier, _ = child_main
    store.path.write_bytes(b"not a database" * 100)
    run(1)
    assert "damaged" in notifier.text()


def test_the_answer_is_saved_before_it_is_sent(store):
    bot = _bot(store)
    bot._dispatch(_text(1, "/deep nke"))
    _work(bot)
    bot.resume(store.take())
    seen = []
    bot.notifier.edit_rich = lambda *a: seen.append(len(store.unsent())) or True
    bot._finish(ChatMessage("<p>x</p>", "x", []))
    assert seen == [1] and store.unsent() == []


def test_a_failure_message_that_did_not_arrive_is_sent_later(store):
    bot = _bot(store, lambda job_id: Proc(1))
    bot._dispatch(_text(1, "/deep nke"))
    _work(bot)
    edit = bot.notifier.edit_rich
    bot.notifier.edit_rich = lambda *a: False
    bot.notifier.send_message = lambda text: False
    _run_all(bot, store)
    bot.notifier.edit_rich = edit
    bot._send_unsent()
    assert "could not finish" in bot.notifier.log[-1][2] and store.unsent() == []


def test_a_late_answer_is_not_repeated_when_the_store_fails(store, monkeypatch):
    bot = _bot(store)
    store.accept(1, "deep", ("NKE",))
    store.answered(1, json.dumps(["<p>late</p>", "late", []]))
    def locked(*a): raise sqlite3.OperationalError("database is locked")
    monkeypatch.setattr(store, "sent", locked)
    for _ in range(3):
        bot._send_unsent()
    assert bot.notifier.text().count("late") == 1
