"""The /market command: the changes, the message and what a group gets."""
from datetime import date

import pytest
from bot_fakes import Notifier, text_update, work
from shortlist.bot import market_chat
from shortlist.bot.jobs import JobStore
from shortlist.bot.telegram import TelegramBot
from shortlist.world import changes, readers, store

TODAY = date(2026, 12, 29)


def _save(root, key, *points):
    store.append_new(root, key, points, source="s", today=TODAY)


def _line(root, name, today=TODAY):
    return next(x for x in market_chat.market_message(str(root), today).text.splitlines() if x.startswith(f"{name}: Now"))


def test_a_change_uses_the_date_and_not_the_row_position():
    r = changes.latest({"2025-12-26": 4.14, "2026-11-27": 4.94, "2026-12-24": 5.0, "2026-12-28": 5.04})
    assert r == (date(2026, 12, 28), 5.04, 4.94, 4.14)


def test_a_missing_month_gives_no_comparison():
    r = changes.latest({"2025-09-01": 4.4, "2025-11-01": 4.5, "2026-10-01": 4.1})
    assert r == (date(2026, 10, 1), 4.1, None, None)
    assert changes.latest({}) is None


def test_the_last_day_of_a_long_month_has_a_month_before():
    assert changes.latest({"2028-02-29": 1.0, "2028-03-31": 2.0}).month_ago == 1.0


def test_the_page_has_each_collected_number_once():
    shown = [r.key for _, rows in market_chat._GROUPS for r in rows]
    assert sorted(shown) == sorted(s.key for source in readers.SOURCES for s in source.series)


def test_the_units_of_the_changes(tmp_path):
    _save(tmp_path, "oil", ("2025-12-22", 58.18), ("2026-11-20", 87.59), ("2026-12-22", 86.64))
    _save(tmp_path, "unemployment", ("2025-11-01", 4.5), ("2026-10-01", 4.1), ("2026-11-01", 4.0))
    _save(tmp_path, "equity_premium", ("2025-12-01", .0399), ("2026-11-01", .0379), ("2026-12-01", .0397))
    _save(tmp_path, "real_10y", ("2026-11-27", 2.87), ("2026-12-28", 2.87))
    assert _line(tmp_path, "Oil, a barrel") == "Oil, a barrel: Now $86.64, 1 month -1.1%, 1 year +48.9%, Date 22 Dec"
    assert _line(tmp_path, "Unemployment") == "Unemployment: Now 4.0%, 1 month -0.1, 1 year -0.5, Date Nov"
    assert "Now 3.97%, 1 month +0.18, 1 year -0.02, Date Dec" in _line(tmp_path, "Extra return from stocks")
    assert "1 month 0.00, 1 year no data" in _line(tmp_path, "10-year, after inflation")


def test_an_old_value_and_a_missing_value_are_shown_as_such(tmp_path):
    _save(tmp_path, "oil", ("2026-12-22", 86.64))
    assert "OLD" not in _line(tmp_path, "Oil, a barrel")
    assert _line(tmp_path, "Oil, a barrel", date(2027, 1, 20)).endswith("Date 22 Dec (OLD)")
    assert "Now no data" in _line(tmp_path, "US dollar index")


def test_a_price_below_zero_gives_no_percentage(tmp_path):
    _save(tmp_path, "oil", ("2020-04-20", -36.98), ("2020-05-20", 33.5))
    assert "1 month no data" in _line(tmp_path, "Oil, a barrel")


@pytest.fixture
def bot(tmp_path):
    config = {"world": {"output_root": str(tmp_path / "w")}, "ideas": {"state": str(tmp_path / "i.json")}}
    return TelegramBot(Notifier(), config, store=JobStore(tmp_path / "jobs.sqlite"))


def test_the_command_answers_at_once_and_starts_no_job(bot, tmp_path):
    _save(tmp_path / "w", "oil", ("2026-12-22", 86.64))
    bot._dispatch(text_update(1, "/market"))
    work(bot)
    assert "$86.64" in bot.notifier.log[-1][2]
    assert not bot.store.line()


def test_a_group_gets_the_page_without_the_number_that_we_cannot_share(bot, tmp_path):
    _save(tmp_path / "w", "oil", ("2026-12-22", 86.64))
    _save(tmp_path / "w", "equity_premium", ("2026-12-01", .0397))
    bot.store.set_fact("group", "-100")
    bot._owner_notifier.to = lambda chat: bot._owner_notifier
    update = text_update(1, "/market")
    update["message"]["chat"].update(id=-100, type="supergroup")
    bot._dispatch(update)
    work(bot)
    text = bot.notifier.text()
    assert "$86.64" in text and "3.97" not in text and "Extra return" not in text
    assert "3.97%" in _line(tmp_path / "w", "Extra return from stocks")
