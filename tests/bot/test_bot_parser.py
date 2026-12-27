import pytest

from shortlist.bot.telegram import allowed_message, allowed_tap, parse_command, parse_tap


def test_parse_screen_splits_comma_and_space_uppercases_dedupes():
    c = parse_command("/screen nvda, lmt msft NVDA")
    assert c.name == "screen"
    assert c.tickers == ("NVDA", "LMT", "MSFT")   # order preserved, deduped


def test_parse_strips_botname_suffix_and_is_case_insensitive():
    assert parse_command("/Screen@MyScoutBot AAPL").name == "screen"
    assert parse_command("/DEEP tsla").name == "deep"


def test_parse_help_start_and_unknown():
    assert parse_command("/help").name == "help"
    assert parse_command("/start").name == "start"
    assert parse_command("/wat foo").name == "unknown"
    assert parse_command("not a command").name == "unknown"


def test_parse_no_args_yields_empty_tickers():
    c = parse_command("/screen")
    assert c.name == "screen" and c.tickers == ()


def test_allowed_message_accepts_private_text_from_operator():
    upd = {"update_id": 5, "message": {"text": "/screen aapl",
           "chat": {"id": 42, "type": "private"}}}
    assert allowed_message(upd, "42") == "/screen aapl"


def test_allowed_message_rejects_foreign_chat():
    upd = {"message": {"text": "/screen aapl", "chat": {"id": 99, "type": "private"}}}
    assert allowed_message(upd, "42") is None


def test_allowed_message_rejects_group_and_nontext_and_edited():
    assert allowed_message({"message": {"text": "/x", "chat": {"id": 42, "type": "group"}}}, "42") is None
    assert allowed_message({"message": {"chat": {"id": 42, "type": "private"}}}, "42") is None  # no text
    assert allowed_message({"edited_message": {"text": "/x", "chat": {"id": 42, "type": "private"}}}, "42") is None
    assert allowed_message({"message": {"text": "/x", "chat": {"id": 42, "type": "private"}}}, None) is None


def test_parse_explain_recognized():
    assert parse_command("/explain 13d").name == "explain"
    assert parse_command("/explain").name == "explain"


def test_parse_explain_strips_botname():
    assert parse_command("/explain@MyBot 13d").name == "explain"


def test_explain_term_preserves_multiword_and_case():
    from shortlist.bot.telegram import explain_term
    assert explain_term("/explain days to cover") == "days to cover"
    assert explain_term("/explain@MyBot SC 13-D") == "SC 13-D"
    assert explain_term("/explain") == ""
    assert explain_term("/explain   ") == ""


@pytest.mark.parametrize("name", ["add", "thesis", "hold", "remove", "sold", "portfolio"])
def test_the_holdings_commands_are_gone(name):
    assert parse_command(f"/{name} NVDA").name == "unknown"


def test_a_single_ticker_without_a_command_asks_what_to_do():
    c = parse_command(" nke ")
    assert (c.name, c.tickers) == ("choose", ("NKE",))
    assert parse_command("help").name == "help"
    assert parse_command("/wat").name == "unknown"
    assert parse_command("HELLOWORLD").name == "unknown"


def _tap(data="d:NKE", *, user=42, chat=42, kind="private"):
    return {"callback_query": {"id": "q1", "data": data, "from": {"id": user},
                               "message": {"chat": {"id": chat, "type": kind}}}}


def test_a_tap_passes_the_same_allowlist_as_a_message():
    assert allowed_tap(_tap(), "42") == ("q1", "d:NKE")
    for bad in (_tap(user=99), _tap(chat=99), _tap(kind="group"), {"callback_query": {}},
                {"callback_query": "x"}, {"message": {}}):
        assert allowed_tap(bad, "42") is None
    assert allowed_tap(_tap(), None) is None


@pytest.mark.parametrize("data, name", [("s:NKE", "screen"), ("d:BRK.B", "deep"), ("r:NKE", "recent")])
def test_a_tap_becomes_a_command(data, name):
    c = parse_tap(data)
    assert (c.name, c.tickers) == (name, (data[2:],))


@pytest.mark.parametrize("data", ["d:../../x", "x:NKE", "d:", "", "NKE", "d:nke", "d:NKE,AXON", "d:NKE\n"])
def test_bad_button_data_is_no_command(data):
    assert parse_tap(data) is None
