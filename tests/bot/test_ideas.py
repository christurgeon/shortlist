"""The idea feed in the bot: messages, commands, buttons, the schedule and the child process."""
import sqlite3
from datetime import date, datetime, timezone
from types import SimpleNamespace as NS

import pytest
from bot_fakes import Notifier, tap_update, text_update, work
from shortlist._util import utc_today
from shortlist.bot import idea_chat
from shortlist.bot import job as child
from shortlist.bot.jobs import JobStore
from shortlist.bot.telegram import TelegramBot, caller_of, parse_tap
from shortlist.config import load_config
from shortlist.ideas import state
from shortlist.ideas.find import Found, Idea, Lead
from shortlist.ideas.leads import Beat, Interest
from shortlist.ideas.state import Schedule
from shortlist.models import ScoreCard, StockMetrics


DAY = date(2026, 12, 28)


def _idea(ticker="AAA", flags=(), news=None, growth=20, **metrics):
    card = ScoreCard(ticker=ticker, composite=61.4, quality=70, moat=50, growth=growth, momentum=50, value=50,
                     opportunity=50, insider=5, flags=list(flags),
                     metrics=StockMetrics(ticker=ticker, name="A & B", market_cap=2.81e9, price=50.0, **metrics))
    return Idea(Lead(ticker, Beat("2026-12-15", .255, .0598), .144, Interest(1.77, 1212), "Motion Pictures"), card, news)


def test_the_message_says_why_now_and_what_to_check():
    m = idea_chat.ideas_message(Found([_idea(revenue_cagr=.12, net_debt_to_ebitda=-1.0)]),
                                Schedule(True, 7, "2026-12-28"), DAY)
    assert "1. A & B (AAA) $2.8 billion · $50.00 a share · Motion Pictures" in m.text
    assert "On December 15 it reported sales 6.0% and profit per share 26% above" in m.text
    assert "14% better than the market" in m.text and "1.8 times the expected number of readers (about 1,212 a day)" in m.text
    assert "Sales grew about 12% a year" in m.text and "more cash than debt" in m.text and "61 of 100" in m.text
    assert "Check first: The growth of sales, profit or cash was weak" in m.text
    assert "not buy signals" in m.text and "Next ideas: January 4" in m.text
    assert "A &amp; B" in m.html and m.buttons == [[("Full research: AAA", "d:AAA")]]


def test_a_warning_comes_before_the_weakest_score():
    def check(*flags): return idea_chat._check_first(_idea(flags=flags).card)
    assert "bet that the price will fall" in check("crowded_short")
    assert "Social media" in check("social_hype")
    assert check("recent_8k", "passive_13g").startswith("The growth of sales, profit or cash was weak")


def test_a_good_score_is_never_called_weak():
    assert "no clear weak point" in idea_chat._check_first(_idea(growth=45).card)


def test_missing_scores_are_named():
    card = _idea(growth=None).card
    card.value, card.thin = None, True
    text = idea_chat._check_first(card)
    assert "data is missing: growth, price." in text and "little data" in text and "no clear weak point" not in text
    card.abstentions = [{"field": k, "reason": "inapplicable", "scope": "subscore"} for k in ("growth", "value")]
    assert "missing" not in idea_chat._check_first(card)


def test_a_bank_gets_no_praise_for_numbers_that_do_not_fit_it():
    card = _idea(roic=.14, fcf_yield=.15, net_debt_to_ebitda=-1.0).card
    assert "more cash than debt" in idea_chat._strengths(card)
    card.abstentions = [{"field": k, "reason": "inapplicable", "scope": "leg"}
                        for k in ("roic", "fcf_yield", "debt_to_equity")]
    assert "No single number" in idea_chat._strengths(card)


def test_strengths_come_from_the_number_itself():
    def text(**m): return idea_chat._strengths(_idea(**m).card).lower()
    assert "earns about 20% a year" in text(roic=.2) and "no single number" in text(roic=.08, roe=.4)
    assert "for $1 of profit is $10, and its middle value of 5 years is $20" in text(pe_ttm=10.0, pe_median_5y=20.0)
    assert "no single number" in text(pe_ttm=-5.0, pe_median_5y=20.0)
    assert "no single number" in text(pe_ttm=10.0, pe_is_last_year=True, pe_median_5y=20.0)


def test_a_headline_cannot_break_the_message():
    news = NS(headline='<b>"X"</b>', date="2026-12-20", url='https://x.test/?a=1&b="onclick=')
    m = idea_chat.ideas_message(Found([_idea(news=news)]), Schedule(), DAY)
    assert '<a href="https://x.test/?a=1&amp;b=&quot;onclick=">&lt;b&gt;"X"&lt;/b&gt;</a>' in m.html
    news.url = "javascript:alert(1)"
    assert "<a " not in idea_chat.ideas_message(Found([_idea(news=news)]), Schedule(), DAY).html


def test_no_ideas_and_a_gap_are_told():
    m = idea_chat.ideas_message(Found(gaps=["new company results"]), Schedule(), DAY)
    assert "No stock passed" in m.text and "could not check: new company results" in m.text and not m.buttons


@pytest.fixture
def bot(tmp_path):
    cfg = {"bot": {}, "research": {"output_root": str(tmp_path / "research")},
           "ideas": {"state": str(tmp_path / "ideas.json"), "log": str(tmp_path / "ideas.jsonl")}}
    return TelegramBot(Notifier(), cfg, store=JobStore(tmp_path / "jobs.sqlite"))


def _say(bot, text, uid=1):
    bot._dispatch(text_update(uid, text))
    work(bot)
    return bot.notifier.log[-1]


def _schedule(bot):
    return state.read(bot.idea_cfg["state"], Schedule())


def test_the_commands_change_the_schedule(bot):
    assert "are off" in _say(bot, "/ideas")[2] and not _schedule(bot).on
    assert "every week" in _say(bot, "/ideas on")[2] and _schedule(bot).on
    _say(bot, "/ideas off")
    assert not _schedule(bot).on
    for text, days in (("/ideas 3", 3), ("/ideas daily", 1), ("/ideas every 5 days", 5), ("/ideas every day", 1),
                       ("/ideas weekly", 7)):
        _say(bot, text)
        assert _schedule(bot) == Schedule(True, days)
    for bad in ("/ideas 0", "/ideas 31", "/ideas maybe", "/ideas ²", "/ideas 2 weeks", "/ideas on 3"):
        assert "I do not know" in _say(bot, bad)[2] and _schedule(bot) == Schedule(True, 7)
    assert not bot.store.line()


def test_the_buttons_do_what_the_commands_do(bot):
    html = _say(bot, "/ideas")
    assert html[3] == [[("Turn on", "i:ON"), ("Look for ideas now", "i:NOW")]]
    bot._tapped(2, "i:ON")
    work(bot)
    assert _schedule(bot).on and parse_tap("i:on") is None


def _group(update, user):
    source = update.get("callback_query") or update["message"]
    source["from"]["id"] = user
    (source.get("message") or source)["chat"].update(id=-100, type="supergroup")
    return update


def test_only_the_private_chat_of_the_owner_can_use_the_feed(bot):
    bot.store.set_fact("group", "-100")
    bot._owner_notifier.to = lambda chat: bot._owner_notifier
    for uid, user in ((1, 7), (2, 42)):
        bot._dispatch(_group(text_update(uid, "/ideas on"), user))
    work(bot)
    assert bot.notifier.text().count("only in the private chat") == 2
    bot._tapped(3, "i:ON", caller_of(_group(tap_update(3, "i:ON"), 7)))
    bot._tapped(4, "i:NOW", caller_of(_group(tap_update(4, "i:NOW"), 7)))
    work(bot)
    assert not _schedule(bot).on and not bot.store.line()


def test_the_status_command_names_a_search(bot):
    bot.store.add("ideas", queued=True)
    assert "Search for stock ideas" in _say(bot, "/status")[2]


def test_a_store_error_does_not_block_the_next_search(bot, monkeypatch):
    real = bot.store.ready
    def locked(*a): raise sqlite3.OperationalError("locked")
    monkeypatch.setattr(bot.store, "ready", locked)
    _say(bot, "/ideas now")
    monkeypatch.setattr(bot.store, "ready", real)
    bot._open_waiting()
    assert bot.store.take().name == "ideas"


def test_now_starts_one_job(bot):
    _say(bot, "/ideas now")
    assert "already looking" in _say(bot, "/ideas now", 2)[1]
    line = bot.store.line()
    assert [(j.name, j.status_id, j.state) for j in line] == [("ideas", 1, "queued")]


def test_research_goes_before_ideas(bot):
    bot.store.ready(bot.store.add("ideas"), None)
    job = bot.store.accept(5, "deep", ("NKE",))
    bot.store.ready(job, None)
    assert bot.store.take().name == "deep" and bot.store.take().name == "ideas"


def test_the_feed_is_on_by_default_and_a_setting_changes_that(tmp_path):
    now = datetime(2026, 12, 20, 14, tzinfo=timezone.utc)
    for enabled in (True, False):
        cfg = {"ideas": {"enabled": enabled, "state": str(tmp_path / f"{enabled}.json")}}
        b = TelegramBot(Notifier(), cfg, store=JobStore(tmp_path / f"{enabled}.sqlite"))
        b._start_due_ideas(now)
        assert len(b.store.line()) == enabled
    assert load_config("config.yaml")["ideas"]["enabled"] is True


def test_the_schedule_starts_one_job_a_period(bot):
    at = lambda day, hour: datetime(2026, 12, day, hour, tzinfo=timezone.utc)  # noqa: E731
    bot._start_due_ideas(at(20, 14))
    assert not bot.store.line()                     # off
    bot._change_ideas(on=True, every_days=3)
    for day, hour in ((20, 12), (20, 13), (20, 14), (22, 14)):
        bot._start_due_ideas(at(day, hour))
    assert len(bot.store.line()) == 1 and _schedule(bot).last == "2026-12-20" and bot.notifier.log == []
    bot.store.done(bot.store.take().id)
    bot._start_due_ideas(at(23, 13))
    assert len(bot.store.line()) == 1


def _run(bot, ideas_fn):
    bot._ideas = ideas_fn
    child.run_job(bot, bot.store, bot.store.take())


def test_a_scheduled_run_sends_one_new_message_and_records_it(bot):
    seen = []
    def fake(config, today, known, progress):
        seen.append(known)
        progress("busy")
        return Found([_idea()], rows=[{"day": today.isoformat(), "ticker": "AAA", "sent": True}])
    for _ in range(2):
        bot.store.ready(bot.store.add("ideas"), None)
        _run(bot, fake)
    assert [x[0] for x in bot.notifier.log] == ["rich", "rich"] and "Why now" in bot.notifier.log[0][2]
    assert bot.notifier.log[0][3] == [[("Full research: AAA", "d:AAA")]]
    assert seen == [set(), {"AAA"}] and not bot.store.line()


def test_a_stock_with_a_recent_report_is_known(bot, tmp_path):
    folder = tmp_path / "research" / "NKE"
    folder.mkdir(parents=True)
    (folder / f"{utc_today()}.report.html").write_text("x")
    bot.store.ready(bot.store.add("ideas"), None)
    seen = []
    _run(bot, lambda config, today, known, progress: seen.append(known) or Found())
    assert seen == [{"NKE"}]


def test_a_requested_run_edits_its_status_message(bot):
    _say(bot, "/ideas now")
    _run(bot, lambda config, today, known, progress: progress("reading") or Found([_idea()]))
    assert [x[0] for x in bot.notifier.log] == ["rich", "edit", "edit"] and "Why now" in bot.notifier.log[-1][2]


def test_a_failure_is_told_with_a_retry_button(bot):
    bot.store.ready(bot.store.add("ideas"), None)
    def broken(*a): raise RuntimeError("down")
    _run(bot, broken)
    assert "could not look for stock ideas" in bot.notifier.log[-1][2]
    assert bot.notifier.log[-1][3] == [[("Try again", "i:NOW")]] and not bot.store.line()


def test_a_crash_is_told_without_tickers(bot):
    job_id = bot.store.add("ideas")
    bot.store.ready(job_id, None)
    for _ in range(2):
        bot._settle(bot.store.take())
    assert "could not look for stock ideas" in bot.notifier.log[-1][2]
