"""The command table: what /help and the menu show is what the bot does, in each chat and for each person."""
from pathlib import Path

import pytest
from bot_fakes import Notifier, text_update, work
from shortlist.bot import commands
from shortlist.bot.commands import COMMANDS, GROUP, PRIVATE, Context
from shortlist.bot.jobs import JobStore
from shortlist.bot.telegram import TelegramBot

PLACES = {"private": (Context(PRIVATE, True), 42, 42), "group, owner": (Context(GROUP, True), 42, -100),
          "group, friend": (Context(GROUP, False), 7, -100)}


@pytest.fixture
def bot(tmp_path):
    bot = TelegramBot(Notifier(), {"bot": {}}, store=JobStore(tmp_path / "jobs.sqlite"))
    bot._owner_notifier.to = lambda chat: bot._owner_notifier
    bot.store.set_fact("group", "-100")
    return bot


def _send(bot, text, user, chat):
    update = text_update(1, text)
    update["message"] |= {"from": {"id": user}, "chat": {"id": chat, "type": "private" if chat > 0 else "supergroup"}}
    bot._dispatch(update)
    work(bot)
    return bot.notifier.text()


@pytest.mark.parametrize("place", PLACES)
@pytest.mark.parametrize("spec", COMMANDS, ids=lambda s: s.name)
def test_the_help_shows_a_command_exactly_where_it_runs(bot, monkeypatch, spec, place):
    ctx, user, chat = PLACES[place]
    ran = []
    fake = commands.Spec(**{**vars(spec), "run": lambda b, cmd: ran.append(cmd.name), "job": False})
    monkeypatch.setitem(commands.BY_NAME, spec.name, fake)
    monkeypatch.setattr("shortlist.bot.telegram.JOBS", ())
    answer = _send(bot, spec.usage, user, chat)
    shown = any(line.split()[0] == f"/{spec.name}" for line in commands.help_text(ctx).splitlines() if line)
    assert shown == (ran == [spec.name])
    assert shown or f"/{spec.name}" in answer           # a refusal names the command


def test_what_each_person_sees():
    def names(place): return [s.name for s in commands.available(PLACES[place][0])]
    everyone = ["deep", "screen", "market", "recent", "status", "explain", "help"]
    assert names("group, friend") == everyone
    assert names("group, owner") == [*everyone[:-1], "allow", "help"]
    assert names("private") == [*everyone[:2], "ideas", *everyone[2:]]


def test_the_help_command_knows_who_asks(bot):
    assert "/allow" not in _send(bot, "/help", 7, -100)
    assert "/allow" in _send(bot, "/help", 42, -100)
    assert "Send a ticker" in _send(bot, "/start", 42, 42)


def test_the_words_and_the_buttons_are_unique():
    words = [w for s in COMMANDS for w in (s.name, *s.aliases)]
    taps = [s.tap for s in COMMANDS if s.tap]
    assert len(set(words)) == len(words) and len(set(taps)) == len(taps) and "e" not in taps    # e is a reminder


def test_telegram_accepts_the_menu_and_the_document_names_each_command():
    doc = (Path(__file__).parents[2] / "docs" / "TELEGRAM.md").read_text()
    for s in COMMANDS:
        assert s.name.isalnum() and s.name.islower() and 1 <= len(s.menu) <= 256 and s.places
        assert f"`/{s.name}" in doc
