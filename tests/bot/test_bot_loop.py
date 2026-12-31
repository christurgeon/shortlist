import itertools
import sqlite3
import time

from shortlist.bot.telegram import TelegramBot
from shortlist.bot.notify import PollResult


class FakeNotifier:
    def __init__(self, chat_id="42"):
        self.chat_id = chat_id
        self.messages = []
        self.answers = []
        self.commands = {}
        self.deleted_webhook = False
        self.token = "T"
    def configured(self): return True
    def send_message(self, text): self.messages.append(text); return True
    def delete_webhook(self, drop_pending_updates):
        self.deleted_webhook = True; self.dropped = drop_pending_updates; return True
    def set_commands(self, commands, scope="default"): self.commands[scope] = [c for c, _ in commands]; return False
    def answer_callback(self, query_id, text="", alert=False): self.answers.append((query_id, text)); return True


def _upd(uid, text, chat_id=42):
    return {"update_id": uid, "message": {"text": text, "from": {"id": chat_id},
            "chat": {"id": chat_id, "type": "private"}}}


def test_loop_discards_backlog_then_dispatches_and_stops():
    notifier = FakeNotifier()
    bot = TelegramBot(notifier, {"bot": {"poll_timeout_s": 0}})

    calls = {"n": 0}
    def fake_get_updates(offset, timeout, client):
        calls["n"] += 1
        if calls["n"] == 1:
            return PollResult(200, [_upd(100, "/old")])     # backlog probe
        if calls["n"] == 2:
            return PollResult(200, [_upd(101, "/help")])    # live
        bot._stop.set()
        return PollResult(200, [])
    notifier.get_updates = fake_get_updates

    bot.run()

    assert notifier.deleted_webhook is True
    assert bot._offset == 102
    assert any(m.startswith("Shortlist bot") for m in notifier.messages)
    assert not any("Unknown command" in m for m in notifier.messages)
    everyone = ["deep", "screen", "market", "recent", "status", "explain", "help"]
    assert notifier.commands == {"default": [*everyone[:2], "ideas", *everyone[2:]], "all_group_chats": everyone}


def test_loop_ignores_foreign_chat_no_send():
    notifier = FakeNotifier()
    bot = TelegramBot(notifier, {"bot": {"poll_timeout_s": 0}})
    calls = {"n": 0}
    def fake_get_updates(offset, timeout, client):
        calls["n"] += 1
        if calls["n"] == 1:
            return PollResult(200, [])
        if calls["n"] == 2:
            return PollResult(200, [_upd(50, "/screen x", chat_id=99)])  # NOT 42
        bot._stop.set()
        return PollResult(200, [])
    notifier.get_updates = fake_get_updates
    bot.run()
    assert notifier.messages == []
    assert bot._queue.empty() and bot._offset == 51


def test_loop_survives_malformed_update():
    notifier = FakeNotifier()
    bot = TelegramBot(notifier, {"bot": {"poll_timeout_s": 0}})
    calls = {"n": 0}
    def fake_get_updates(offset, timeout, client):
        calls["n"] += 1
        if calls["n"] == 1:
            return PollResult(200, [])
        if calls["n"] == 2:
            return PollResult(200, [{"garbage": True}, _upd(10, "/help")])  # malformed + good
        bot._stop.set()
        return PollResult(200, [])
    notifier.get_updates = fake_get_updates
    bot.run()   # must not raise; the good /help still gets handled
    assert any(m.startswith("Shortlist bot") for m in notifier.messages)


def test_loop_409_alerts_once_and_backs_off():
    notifier = FakeNotifier()
    bot = TelegramBot(notifier, {"bot": {"poll_timeout_s": 0}})
    calls = {"n": 0}
    def fake_get_updates(offset, timeout, client):
        calls["n"] += 1
        if calls["n"] == 1:
            return PollResult(200, [])          # backlog probe
        if calls["n"] <= 3:
            return PollResult(409, [])
        bot._stop.set()
        return PollResult(200, [])
    notifier.get_updates = fake_get_updates
    bot._stop.wait = lambda *_a, **_k: None     # backoff sleeps -> instant
    bot.run()
    conflict_msgs = [m for m in notifier.messages if "another poller" in m]
    assert len(conflict_msgs) == 1


def test_client_read_timeout_exceeds_poll_timeout():
    notifier = FakeNotifier()
    bot = TelegramBot(notifier, {"bot": {"poll_timeout_s": 25}})
    def fake_get_updates(offset, timeout, client):
        bot._stop.set()
        return PollResult(200, [])
    notifier.get_updates = fake_get_updates
    bot.run()
    assert bot._client.timeout.read > bot.poll_timeout


def test_worker_survives_handler_exception_and_replies_redacted(capsys):
    notifier = FakeNotifier()
    def boom_screen(tickers, sources, config, macro=None):
        raise RuntimeError("https://api.telegram.org/botSECRET123/getUpdates failed")
    bot = TelegramBot(notifier, {"bot": {}}, screen_fn=boom_screen,
                      report_fn=lambda *a, **k: None, deliver_fn=lambda *a, **k: None)
    from shortlist.bot.telegram import Command
    notifier.send_rich = lambda html, buttons=None: None          # rich messages refused
    bot._handle_safely(Command("screen", ("X",), "/screen x"))
    assert any("I could not finish /screen for X." in m for m in notifier.messages)
    assert not any("SECRET123" in m for m in notifier.messages)
    assert "SECRET123" not in capsys.readouterr().err


def test_main_returns_1_when_unconfigured(monkeypatch, tmp_path):
    from shortlist.bot import telegram as bot
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.delenv("TELEGRAM_CHAT_ID", raising=False)
    # CRITICAL on the real VPS: oracle-prod's .env has live TELEGRAM_* creds, and
    # main() calls load_env() which would repopulate them process-wide AFTER the
    # delenv — making the bot "configured" and the test hang/poll. Stub load_env so
    # main() cannot reload creds from a real .env.
    monkeypatch.setattr(bot, "load_env", lambda: None)
    cfg = tmp_path / "config.yaml"
    cfg.write_text("scout: {bot: {}}\n")
    # Unconfigured notifier -> run() returns 1 without polling.
    assert bot.main(["--config", str(cfg)]) == 1


def test_worker_sends_pending_source_health_alerts_once(tmp_path):
    from shortlist import alphavantage, source_health
    path = alphavantage.config_block({})["health_path"]
    source_health.record("alphavantage", source_health.DENIED, "premium endpoint", path=path)
    notifier = FakeNotifier()
    bot = TelegramBot(notifier, {"bot": {"poll_timeout_s": 0}})
    bot._send_health_alerts()
    bot._send_health_alerts()
    alerts = [m for m in notifier.messages if "alphavantage" in m]
    assert len(alerts) == 1 and "premium endpoint" in alerts[0]


def test_a_broken_ledger_never_breaks_the_worker(tmp_path, monkeypatch):
    from shortlist import alphavantage
    monkeypatch.setattr(alphavantage, "config_block", lambda c: {"health_path": str(tmp_path)})
    notifier = FakeNotifier()
    bot = TelegramBot(notifier, {"bot": {"poll_timeout_s": 0}})
    bot._send_health_alerts()
    assert notifier.messages == []


_ids = itertools.count(1000)


def _tap(data, qid="q1"):
    return {"update_id": next(_ids), "callback_query": {
        "id": qid, "data": data, "from": {"id": 42},
        "message": {"chat": {"id": 42, "type": "private"}}}}


def _answers(notifier, n):
    for _ in range(200):                     # the reply leaves on its own thread
        if len(notifier.answers) >= n:
            break
        time.sleep(0.01)
    return notifier.answers


def test_a_second_tap_for_the_same_job_starts_nothing():
    notifier = FakeNotifier()
    bot = TelegramBot(notifier, {"bot": {}})
    bot._dispatch(_tap("d:NKE", "q1"))
    _answers(notifier, 1)
    bot._dispatch(_tap("d:NKE", "q2"))
    assert _answers(notifier, 2)[1] == ("q2", "NKE: already in progress. The answer will come in this chat.")
    bot._dispatch(_upd(3, "/deep axon"))
    bot._dispatch(_tap("d:AXON", "q4"))
    assert _answers(notifier, 3)[2] == ("q4", "AXON: already in progress. The answer will come in this chat.")
    assert bot._queue.qsize() == 2


def test_a_job_can_run_again_after_it_ends():
    bot = TelegramBot(FakeNotifier(), {"bot": {}})
    for _ in range(2):
        assert bot._tapped(next(_ids), "d:NKE") == ("Started", False)
        job_id = bot._queue.get()
        bot.store.done(job_id)


def test_the_first_start_saves_its_offset():
    notifier = FakeNotifier()
    bot = TelegramBot(notifier, {"bot": {"poll_timeout_s": 0}})
    def fake_get_updates(offset, timeout, client):
        if offset != -1:
            bot._stop.set()
        return PollResult(200, [_upd(70, "/help")] if offset == -1 else [])
    notifier.get_updates = fake_get_updates
    bot.run()
    assert bot.store.offset() == 71


def test_a_start_error_is_told_before_the_exit():
    notifier = FakeNotifier()
    bot = TelegramBot(notifier, {"bot": {"poll_timeout_s": 0}})
    def full(): raise sqlite3.OperationalError("database or disk is full")
    bot.store.offset = full
    bot._stop.set()                 # do not wait for the next try
    assert bot.run() == 1
    assert "disk is full" in notifier.messages[-1]


def test_messages_sent_while_the_bot_was_off_are_kept():
    notifier = FakeNotifier()
    bot = TelegramBot(notifier, {"bot": {"poll_timeout_s": 0}})
    bot.store.skip(100)
    offsets = []
    def fake_get_updates(offset, timeout, client):
        offsets.append(offset)
        bot._stop.set()
        return PollResult(200, [_upd(101, "/help")])
    notifier.get_updates = fake_get_updates
    bot.run()
    assert offsets == [101] and notifier.dropped is False
    assert any(m.startswith("Shortlist bot") for m in notifier.messages)


def test_a_foreign_or_bad_tap_starts_nothing():
    notifier = FakeNotifier()
    bot = TelegramBot(notifier, {"bot": {}})
    foreign = _tap("d:NKE")
    foreign["callback_query"]["from"]["id"] = 99
    bot._dispatch(foreign)
    bot._dispatch(_tap("d:../../x"))
    assert _answers(notifier, 1) == [("q1", "This button does not work any more")]
    assert bot._queue.empty()


def test_a_tap_for_a_stock_in_a_longer_job_starts_nothing():
    notifier = FakeNotifier()
    bot = TelegramBot(notifier, {"bot": {}})
    bot._dispatch(_upd(3, "/deep nke, lulu"))
    bot._dispatch(_tap("d:LULU"))
    assert _answers(notifier, 1) == [("q1", "LULU: already in progress. The answer will come in this chat.")]
    bot._dispatch(_tap("s:LULU", "q2"))
    assert _answers(notifier, 2)[1] == ("q2", "LULU is waiting")


def test_a_start_recovers_the_jobs_and_reports_the_failed_ones():
    notifier = FakeNotifier()
    bot = TelegramBot(notifier, {"bot": {"poll_timeout_s": 0}}, spawn_fn=lambda job_id: 1 / 0)
    for uid, ticker in ((1, "NKE"), (2, "LULU")):
        bot.store.ready(bot.store.accept(uid, "deep", (ticker,)), None)
    for _ in range(2):
        nke = bot.store.take()
        bot.store.retry(nke.id) if nke.attempts == 1 else None
    bot.store.was_damaged = True
    bot._stop.set()
    notifier.send_rich = lambda html, buttons=None: None          # rich messages refused
    bot.run()
    assert any("I could not finish /deep for NKE." in m for m in notifier.messages)
    assert any("damaged" in m for m in notifier.messages)
    assert bot.store.take().tickers == ("LULU",)
