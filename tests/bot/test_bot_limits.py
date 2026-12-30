"""The pause at the AI service limit, /status and the limit texts."""
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest
from bot_fakes import answering_bot, job_bot, text_update, work
from factories import leader_vm, report_vm
from shortlist.bot import chat
from shortlist.bot.jobs import JobStore
from shortlist.bot.telegram import Command
from shortlist.research import claude_cli

NOW = datetime.now(timezone.utc)
SOON = NOW + timedelta(hours=2)
AT = f"{SOON:%H:%M} UTC" if SOON.date() == NOW.date() else f"{SOON:%Y-%m-%d %H:%M} UTC"     # the bot adds a day that is not today


@pytest.fixture
def store(tmp_path):
    return JobStore(tmp_path / "jobs.sqlite")


@pytest.fixture
def limited(monkeypatch):
    monkeypatch.setattr(claude_cli, "_blocked", claude_cli.LIMIT)
    monkeypatch.setattr(claude_cli, "_retry_at", SOON)


def _ready(store, uid, name="deep", tickers=("NKE",), status=7):
    job_id = store.accept(uid, name, tickers)
    store.ready(job_id, status)
    return job_id


def _end_pause(store):
    with sqlite3.connect(store.path) as db:
        db.execute("UPDATE facts SET value = datetime('now', '-1 second')")


# --- the store ---
def test_a_pause_stops_research_but_not_quick_scores(store):
    deep, screen = _ready(store, 1), _ready(store, 2, "screen")
    store.pause(SOON)
    assert store.paused_until() == SOON.replace(microsecond=0)
    assert store.take().id == screen and store.take() is None
    _end_pause(store)
    assert store.paused_until() is None and store.take().id == deep


def test_a_held_job_waits_again_and_uses_no_attempt(store):
    job_id = _ready(store, 1)
    store.take()
    store.pause(SOON)
    assert store.hold(job_id) is True
    store.done(job_id)                      # the child ends; the job must stay
    assert store.retry(job_id) is None
    _end_pause(store)
    job = store.take()
    assert (job.id, job.attempts, job.held) == (job_id, 1, True)


def test_a_job_is_not_held_for_more_than_a_day(store):
    job_id = _ready(store, 1)
    store.take()
    with sqlite3.connect(store.path) as db:
        db.execute("UPDATE jobs SET created = datetime('now', '-25 hours')")
    assert store.hold(job_id) is False


def test_all_research_that_waits_in_a_pause_gets_a_new_message(store):
    before = _ready(store, 1)
    store.pause(SOON)
    after = _ready(store, 2, tickers=("LULU",))
    assert store.get(before).held and store.get(after).held


def test_an_older_job_file_gets_the_new_columns(tmp_path):
    path = tmp_path / "old.sqlite"
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE jobs (id INTEGER PRIMARY KEY, update_id INTEGER UNIQUE, name TEXT NOT NULL, "
                   "tickers TEXT NOT NULL, status_id INTEGER, answer TEXT, state TEXT NOT NULL DEFAULT 'new', "
                   "attempts INTEGER NOT NULL DEFAULT 0, created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)")
        db.execute("INSERT INTO jobs (update_id, name, tickers, state) VALUES (1, 'deep', '[\"NKE\"]', 'queued')")
    assert JobStore(path).take().held is False
    assert JobStore(path).was_damaged is False


# --- the child process ---
def _research_bot(tmp_path, store, done=()):
    bot, _ = answering_bot(tmp_path, store=store)
    def research(cards, *a, **k):
        names = [c.ticker for c in cards]
        return ({}, {t: {"synthesis": "ok"} for t in names if t in done}, list(done), None,
                {t: claude_cli.LIMIT for t in names if t not in done})
    bot._research = research
    return bot


def test_research_at_the_limit_is_saved_and_answers_in_a_new_message(tmp_path, store, limited):
    job_id = _ready(store, 1)
    bot = _research_bot(tmp_path, store)
    bot.resume(store.take())
    bot._handle(Command("deep", ("NKE",), ""))
    store.done(job_id)
    n = bot.notifier
    assert AT in n.rich[-1] and "NKE" in n.rich[-1] and "saved" in n.rich[-1]
    assert n.documents == [] and n.sent == 0 and store.line()
    _end_pause(store)
    claude_cli._blocked = None
    bot = _research_bot(tmp_path, store, done=("NKE",))
    bot.resume(store.take())
    bot._handle(Command("deep", ("NKE",), ""))
    assert bot.notifier.sent == 1 and "NKE" in bot.notifier.rich[-2]    # an edit makes no sound
    assert not store.line()


def test_a_finished_stock_is_delivered_and_the_other_one_is_named(tmp_path, store, limited):
    _ready(store, 1, tickers=("NKE", "LULU"))
    bot = _research_bot(tmp_path, store, done=("NKE",))
    bot.resume(store.take())
    bot._handle(Command("deep", ("NKE", "LULU"), ""))
    assert f"Run it again after {AT}" in bot.notifier.rich[-1]
    assert claude_cli.LIMIT in bot.notifier.rich[-1] and len(bot.notifier.documents) == 1
    assert store.paused_until() is not None and not store.line()


def test_after_a_day_of_waiting_the_user_gets_a_try_again_button(tmp_path, store, limited):
    _ready(store, 1)
    with sqlite3.connect(store.path) as db:
        db.execute("UPDATE jobs SET created = datetime('now', '-25 hours')")
    bot = _research_bot(tmp_path, store)
    bot.resume(store.take())
    bot._handle(Command("deep", ("NKE",), ""))
    assert "could not finish" in bot.notifier.rich[-1] and not store.line()


# --- the bot process ---
def test_a_request_in_a_pause_is_saved_and_says_when_it_runs(store):
    bot = job_bot(store)
    store.pause(SOON)
    bot._dispatch(text_update(1, "/deep nke"))
    work(bot)
    assert AT in bot.notifier.log[-1][2] and store.take() is None
    assert "paused" in bot._tapped(2, "d:LULU")[0]


def test_paused_research_does_not_fill_the_queue_for_quick_scores(store):
    bot = job_bot(store)
    store.pause(SOON)
    for i, t in enumerate(("A", "B", "C", "D", "E")):
        assert bot._accept(i, Command("deep", (t,), ""))[0]
    assert not bot._accept(8, Command("deep", ("F",), ""))[0]
    assert bot._accept(9, Command("screen", ("F",), ""))[0]


def test_a_refused_tap_is_a_pop_up(store):
    bot = job_bot(store)
    assert bot._tapped(1, "d:NKE") == ("Started", False)
    text, alert = bot._tapped(2, "d:NKE")
    assert "in progress" in text and alert


def test_status_shows_the_queue_and_the_pause(store):
    bot = job_bot(store)
    bot._handle(Command("status", (), "/status"))
    assert "ready" in bot.notifier.log[-1][2] and "No request" in bot.notifier.log[-1][2]
    _ready(store, 1, "screen", ("AXON",))
    store.take()
    _ready(store, 2)
    store.pause(SOON)
    bot._handle(Command("status", (), "/status"))
    text = bot.notifier.log[-1][2]
    assert AT in text and "quick score of AXON" in text and "full research of NKE" in text
    assert "today: 1" in text


def test_status_names_the_analyst_data_limit(store, monkeypatch):
    bot = job_bot(store)
    bot.config = {"alphavantage": {"enabled": True}}
    monkeypatch.setattr("shortlist.alphavantage.at_limit", lambda cfg: True)
    bot._handle(Command("status", (), "/status"))
    assert "analyst" in bot.notifier.log[-1][2]


# --- the texts ---
def test_a_data_limit_names_the_missing_scores_in_both_answers():
    ld = leader_vm(ticker="NKE", limited=["quality", "value"])
    for m in (chat.deep_message(report_vm([ld]), {}, None), chat.screen_message(report_vm([ld]))):
        assert "A data service reached its request limit. Missing: Quality, Value." in m.text


def test_the_view_model_takes_the_limit_from_fmp_only():
    from shortlist.bot.report.viewmodel import build_view_model
    from shortlist.models import Coverage, ScoreCard
    def limited(status, name="fmp"):
        card = ScoreCard(ticker="NKE", composite=50, quality=None, moat=1, growth=1, momentum=1, value=1,
                         opportunity=1, insider=1,
                         coverage=Coverage(providers={name: status}, unavailable=["quality", "upside_to_target"], note=None))
        return build_view_model([card], SOON.date(), assessments={}).leaders[0].limited
    assert limited("rate_limited_429") == ["quality"]
    assert limited("gated_402") == [] and limited("rate_limited_429", "yahoo") == []


def test_a_bare_ticker_offers_its_saved_report(tmp_path):
    from shortlist.bot import saved_reports
    bot, _ = answering_bot(tmp_path)
    bot._handle(Command("choose", ("NKE",), "NKE"))
    assert len(bot.notifier.buttons) == 1
    saved_reports.save("<x>", ["NKE"], SOON.date(), tmp_path)
    bot._handle(Command("choose", ("NKE",), "NKE"))
    assert bot.notifier.buttons[1] == [(f"Open report of {SOON.date()}", "r:NKE")]


def test_an_old_result_at_the_limit_is_not_called_unchanged(tmp_path, store, limited):
    _ready(store, 1)
    bot = _research_bot(tmp_path, store)
    bot._research = lambda *a, **k: ({}, {"NKE": {"as_of": "2020-01-01T09:00:00Z"}}, ["NKE"], None, {})
    bot.resume(store.take())
    bot._handle(Command("deep", ("NKE",), ""))
    assert "Nothing new" not in bot.notifier.rich[-1] and "reached its limit" in bot.notifier.rich[-1]


@pytest.mark.parametrize("decided, same", [("2020-01-01T10:00:00Z", True), ("2999-01-01T10:00:00Z", False)])
def test_run_again_says_when_nothing_is_new(tmp_path, decided, same):
    bot, _ = answering_bot(tmp_path)
    rec = {"as_of": "2020-01-01T09:00:00Z", "decision": {"as_of": decided}}
    bot._research = lambda *a, **k: ({}, {"NKE": rec}, ["NKE"], None, {})
    bot._handle(Command("deep", ("NKE",), ""))
    assert ("Nothing new" in bot.notifier.rich[-1]) is same
