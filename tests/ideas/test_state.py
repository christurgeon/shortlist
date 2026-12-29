from datetime import date, datetime

from shortlist.ideas import state


DEFAULT = state.Schedule(True, 7)


def test_the_default_holds_until_the_user_changes_it(tmp_path):
    p = tmp_path / "s" / "ideas.json"
    assert state.read(p, DEFAULT) == DEFAULT
    state.change(p, DEFAULT, on=False)
    assert state.read(p, DEFAULT) == state.Schedule(False, 7, None)
    state.change(p, DEFAULT, on=True, every_days=3)
    assert state.read(p, DEFAULT) == state.Schedule(True, 3, None)


def test_a_damaged_file_turns_the_feed_off(tmp_path, capsys):
    p = tmp_path / "ideas.json"
    for text in ("{", "[]", '{"on": true}', '{"on": true, "every_days": 3, "last": "x"}'):
        p.write_text(text)
        assert not state.read(p, DEFAULT).on
    assert "damaged" in capsys.readouterr().err
    assert state.change(p, DEFAULT, on=True).on


def test_when_the_feed_is_due():
    s = state.Schedule(True, 3, "2026-12-25")
    assert not s.due(datetime(2026, 12, 27, 23), 13) and not s.due(datetime(2026, 12, 28, 12), 13)
    assert s.due(datetime(2026, 12, 28, 13), 13) and s.due(datetime(2027, 1, 5, 13), 13)
    assert state.Schedule(True, 3, None).due(datetime(2026, 12, 28, 13), 13)
    assert not state.Schedule(False, 3, None).due(datetime(2026, 12, 28, 13), 13)


def test_only_sent_ideas_start_the_cooldown(tmp_path):
    log = tmp_path / "s" / "ideas.jsonl"
    assert state.sent_since(log, date(2026, 1, 1)) == set()
    state.record(log, [{"day": "2026-10-01", "ticker": "OLD", "sent": True}, {"day": "2026-12-01", "ticker": "A", "sent": True}])
    with log.open("a") as f:
        f.write("broken\n")
    state.record(log, [{"day": "2026-12-01", "ticker": "B", "sent": False}])
    assert state.sent_since(log, date(2026, 11, 1)) == {"A"}
