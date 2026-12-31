"""The bot in a Telegram group: who asks, where the answer goes, and the limit for each person."""
import sqlite3
from datetime import date

import pytest
from bot_fakes import Notifier, tap_update, text_update, work
from shortlist.bot import job as child
from shortlist.bot.jobs import JobStore
from shortlist.bot.telegram import Caller, TelegramBot, allowed, caller_of

OWNER, ANN, BOB, GROUP = 42, 7, 8, -100


class Chats(Notifier):
    """Keeps what each chat got."""
    def __init__(self, chat_id="42", all_chats=None):
        super().__init__()
        self.chat_id = chat_id
        self.all = {} if all_chats is None else all_chats
        self.all[chat_id] = self
    def to(self, chat_id): return self.all.get(chat_id) or Chats(chat_id, self.all)


@pytest.fixture
def bot(tmp_path):
    cfg = {"bot": {"user_day_limit": {"deep": 3, "screen": 4}, "group_day_limit": {"deep": 5}},
           "research": {"output_root": str(tmp_path / "research")}}
    return TelegramBot(Chats(), cfg, store=JobStore(tmp_path / "jobs.sqlite"),
                       names_fn=dict)


_uid = iter(range(1, 10_000))


def _say(bot, user, text, chat=GROUP):
    update = text_update(next(_uid), text)
    update["message"] |= {"from": {"id": user}, "chat": {"id": chat, "type": "supergroup"}}
    bot._dispatch(update)
    work(bot)


def _heard(bot, chat=GROUP):
    return bot.notifier.all[str(chat)].text() if str(chat) in bot.notifier.all else ""


def _drain(bot):
    while (job := bot.store.take()) is not None:
        bot.store.done(job.id)


# --- who asks ---
def test_the_caller_of_a_message_and_of_a_tap():
    message = {"message": {"text": "x", "from": {"id": ANN}, "chat": {"id": GROUP, "type": "group"}}}
    tap = {"callback_query": {"id": "q", "data": "d:NKE", "from": {"id": ANN},
                              "message": {"from": {"id": 999}, "chat": {"id": GROUP, "type": "supergroup"}}}}
    assert caller_of(message) == caller_of(tap) == Caller("7", "-100", True)
    assert caller_of(text_update(1, "x")) == Caller("42", "42", False)
    for other in ({"edited_message": message["message"]}, {"callback_query": {}}, {"callback_query": "x"},
                  {"channel_post": message["message"]}, {},
                  {"message": {"from": {"id": 1}, "chat": {"id": 1, "type": "channel"}}}):
        assert caller_of(other) is None


@pytest.mark.parametrize("caller, yes", [
    (Caller("42", "42", False), True), (Caller("7", "7", False), False), (Caller("7", "42", False), False),
    (Caller("7", "-100", True), True), (Caller("42", "-100", True), True), (Caller("7", "-200", True), False)])
def test_only_the_owner_and_the_allowed_group_can_ask(caller, yes):
    assert allowed(caller, "42", "-100") is yes


def test_no_group_is_allowed_without_the_word_of_the_owner():
    assert not allowed(Caller("42", "-100", True), "42", None)
    assert not allowed(Caller("42", "42", False), None, None)


# --- the group ---
def test_only_the_owner_can_allow_a_group(bot):
    _say(bot, ANN, "/allow")
    _say(bot, OWNER, "allow")
    _say(bot, ANN, "/deep NKE")
    assert _heard(bot) == "" and not bot.store.line()
    _say(bot, OWNER, "/allow@my_bot")
    assert "3 stocks" in _heard(bot)
    _say(bot, ANN, "/deep@my_bot NKE")
    job = bot.store.line()[0]
    assert (job.chat, job.user) == (str(GROUP), str(ANN))
    assert "Researching NKE" in _heard(bot) and "NKE" not in _heard(bot, OWNER)


def test_the_talk_of_a_group_is_ignored(bot):
    _say(bot, OWNER, "/allow")
    before = _heard(bot)
    for text in ("NKE", "hello all", "help", "/unknown"):
        _say(bot, ANN, text)
    assert _heard(bot) == before


def test_the_child_answers_in_the_group_and_alerts_the_owner(bot, monkeypatch):
    _say(bot, OWNER, "/allow")
    _say(bot, ANN, "/deep NKE")
    monkeypatch.setattr(bot, "_do_deep", lambda tickers: bot.notifier.send_message("the answer"))
    monkeypatch.setattr(bot, "_send_health_alerts", lambda: bot.notifier.send_message("an alert"))
    child.run_job(bot, bot.store, bot.store.take())
    assert "the answer" in _heard(bot) and "the answer" not in _heard(bot, OWNER)
    assert "an alert" in _heard(bot, OWNER) and "an alert" not in _heard(bot)


def test_a_failure_and_a_late_answer_go_to_the_group(bot):
    _say(bot, OWNER, "/allow")
    _say(bot, ANN, "/deep NKE")
    bot._tell_failed(bot.store.take())
    assert "could not finish" in _heard(bot)
    _say(bot, ANN, "/deep LULU")
    job = bot.store.take()
    bot.store.answered(job.id, '["<p>late</p>", "late", []]')
    bot._send_unsent()
    assert "late" in _heard(bot) and "late" not in _heard(bot, OWNER)


def test_each_chat_has_its_own_reminder(bot):
    bot.store.remind("NKE", date(2026, 1, 1))
    bot.store.remind("NKE", date(2026, 1, 2), str(GROUP))
    bot._send_reminders(date(2026, 2, 1))
    assert "2026-01-01" in _heard(bot, OWNER) and "2026-01-02" in _heard(bot)
    assert bot.store.due(date(2027, 1, 1)) == []


def test_the_reminders_of_an_older_file_stay(tmp_path):
    path = tmp_path / "old.sqlite"
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE reminders (ticker TEXT PRIMARY KEY, day TEXT NOT NULL)")
        db.execute("INSERT INTO reminders VALUES ('NKE', '2026-01-01')")
    JobStore(path)
    assert JobStore(path).due(date(2026, 2, 1)) == [("NKE", date(2026, 1, 1), "")]


# --- the limits ---
def test_one_person_cannot_use_all_the_research(bot):
    _say(bot, OWNER, "/allow")
    _say(bot, ANN, "/deep NKE LULU")
    _drain(bot)
    _say(bot, ANN, "/deep A B")
    assert "You used 2 of 3 stocks" in _heard(bot) and not bot.store.line()
    _say(bot, ANN, "/deep A")
    _say(bot, BOB, "/deep B")
    _drain(bot)
    _say(bot, BOB, "/deep C D")                         # 4 of 5 used by the group
    assert "This group used 4 of 5" in _heard(bot)
    _say(bot, OWNER, "/deep E F G")
    assert bot.store.line()[0].tickers == ("E", "F", "G")


def test_the_research_of_the_owner_uses_no_limit_of_the_group(bot):
    _say(bot, OWNER, "/allow")
    for ticker in "ABCDEF":
        _say(bot, OWNER, f"/deep {ticker}")
        _drain(bot)
    _say(bot, ANN, "/deep NKE")
    assert bot.store.line()


def test_a_tap_counts_for_the_person_who_taps(bot):
    _say(bot, OWNER, "/allow")
    ann = Caller(str(ANN), str(GROUP), True)
    for ticker in "ABC":
        assert not bot._tapped(next(_uid), f"d:{ticker}", ann)[1]
        _drain(bot)
    text, alert = bot._tapped(next(_uid), "d:D", ann)
    assert alert and "3 of 3" in text and len(text) <= 200
    assert not bot._tapped(next(_uid), "d:D", Caller(str(BOB), str(GROUP), True))[1]


def test_a_refused_or_failed_request_does_not_count(bot):
    _say(bot, OWNER, "/allow")
    _say(bot, ANN, "/deep A B C")
    job = bot.store.take()
    with sqlite3.connect(bot.store.path) as db:
        db.execute("UPDATE jobs SET state = 'failed' WHERE id = ?", (job.id,))
    _say(bot, ANN, "/deep A B C")
    assert bot.store.line()


def test_yesterday_does_not_count(bot):
    _say(bot, OWNER, "/allow")
    _say(bot, ANN, "/deep A B C")
    _drain(bot)
    with sqlite3.connect(bot.store.path) as db:
        db.execute("UPDATE jobs SET day = date('now', '-1 day')")
    _say(bot, ANN, "/deep D")
    assert bot.store.line()


def test_a_tap_in_an_unknown_group_does_nothing(bot):
    update = tap_update(next(_uid), "d:NKE")
    update["callback_query"]["message"]["chat"] = {"id": -5, "type": "group"}
    bot._dispatch(update)
    assert not bot.store.line() and bot.notifier.answers == []


def test_allow_in_the_private_chat_says_what_to_do(bot):
    bot._dispatch(text_update(next(_uid), "/allow"))
    work(bot)
    assert "works only in a group" in _heard(bot, OWNER) and bot.store.fact("group") is None
