from types import SimpleNamespace

import pytest
from factories import leader_vm, report_vm
from shortlist.bot.telegram import Command, TelegramBot


class FakeNotifier:
    def __init__(self):
        self.messages = []
        self.actions = []
        self.chat_id = "42"
        self.rich = []          # each rich text the user saw, in order: sends and edits
        self.buttons = []       # the buttons of the newest rich message
        self.sent = self.edited = 0
        self.edits_work = True
        self.documents = []
    def configured(self): return True
    def send_message(self, text): self.messages.append(text); return True
    def send_chat_action(self, action="typing"): self.actions.append(action); return True
    def send_rich(self, html, buttons=None):
        self.sent += 1; self.rich.append(html); self.buttons = buttons; return self.sent
    def edit_rich(self, message_id, html, buttons=None):
        if not self.edits_work:
            return False
        self.edited += 1; self.rich.append(html); self.buttons = buttons; return True
    def send_document(self, data, filename, caption=""):
        self.documents.append((filename, data)); return True


def _art(cards, *, png=b"P", html="", text=""):
    vm = report_vm([leader_vm(ticker=c.ticker, composite=c.composite) for c in cards])
    return SimpleNamespace(png=png, html=html, text=text, vm=vm)


class FakeCard:
    # Faithful to the fields rank_key reads AND the sub-score/metrics
    # fields no_data() reads. Defaults make a "present" (has-data) card; pass
    # empty=True for an unknown-symbol card (all sub-scores None, no market_cap).
    def __init__(self, ticker, composite=50.0, *, empty=False, flags=None):
        self.ticker = ticker
        self.composite = composite
        self.scored = True
        self.confidence = 1.0
        self.gates = []
        self.flags = flags or []
        if empty:
            self.quality = self.moat = self.growth = self.momentum = None
            self.value = self.insider = self.risk = None
            self.metrics = None
        else:
            self.quality = 50.0
            self.moat = self.growth = self.momentum = None
            self.value = self.insider = self.risk = None
            self.metrics = type("M", (), {"market_cap": 1e9})()


def _bot(**kw):
    cfg = {"bot": {"max_screen": 2, "max_deep": 1, "deep_screen_sources": ["mock"]}}
    return TelegramBot(FakeNotifier(), cfg, **kw)




def test_screen_runs_harness_and_delivers_full_artifacts():
    calls = {}
    def screen_fn(tickers, sources, config, macro=None):
        calls["tickers"] = tickers; calls["sources"] = sources
        return [FakeCard("NVDA", 78.0), FakeCard("LMT", 61.0)]
    def report_fn(cards, session, *, assessments, macro=None, notes=None):
        calls["assessments"] = assessments
        return _art(cards, png=b"PNG", html="<h>", text="txt")
    def deliver_fn(notifier, *, png, html, text, caption, name):
        calls.update(png=png, html=html, text=text, caption=caption, name=name)
        return None

    bot = _bot(screen_fn=screen_fn, report_fn=report_fn, deliver_fn=deliver_fn)
    bot._handle(Command("screen", ("NVDA", "LMT"), "/screen nvda lmt"))

    assert calls["tickers"] == ["NVDA", "LMT"]
    assert calls["sources"] == ["mock"]
    assert calls["assessments"] == {}
    assert calls["png"] == b"PNG" and calls["html"] == "<h>" and calls["text"] == "txt"
    assert "NVDA" in calls["caption"]
    assert calls["name"]
    assert bot.notifier.sent == 1 and "<td>NVDA</td>" in bot.notifier.rich[-1]


def test_screen_soft_cap_truncates_and_warns():
    def screen_fn(tickers, sources, config, macro=None): return [FakeCard(t) for t in tickers]
    def report_fn(cards, session, *, assessments, macro=None, notes=None):
        return _art(cards, png=None, html="", text="")
    def deliver_fn(notifier, **kw): return None

    bot = _bot(screen_fn=screen_fn, report_fn=report_fn, deliver_fn=deliver_fn)
    bot._handle(Command("screen", ("A", "B", "C"), "/screen a b c"))   # max_screen=2
    assert any("first 2" in m and "1" in m for m in bot.notifier.messages)


def test_deep_researches_with_require_passed_false(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)            # the default report folder is relative
    seen = {}
    def screen_fn(tickers, sources, config, macro=None): return [FakeCard(t) for t in tickers]
    def research_fn(cards, config, scout_cfg, *, require_passed, top_n, macro=None):
        seen["require_passed"] = require_passed; seen["top_n"] = top_n
        return ({}, {"TSLA": {"synthesis": "ok"}}, ["TSLA"], None, {})
    def report_fn(cards, session, *, assessments, macro=None, notes=None):
        seen["assessments"] = assessments
        return _art(cards, png=b"P", html="", text="")
    def deliver_fn(notifier, **kw): return None

    bot = _bot(screen_fn=screen_fn, research_fn=research_fn,
               report_fn=report_fn, deliver_fn=deliver_fn)
    bot._handle(Command("deep", ("TSLA",), "/deep tsla"))
    assert seen["require_passed"] is False
    assert seen["assessments"] == {"TSLA": {"synthesis": "ok"}}
    assert "Researching TSLA" in bot.notifier.rich[0]   # acked the slow path


def test_help_and_unknown_reply_text():
    bot = _bot()
    bot._handle(Command("help", (), "/help"))
    bot._handle(Command("unknown", (), "/wat"))
    assert len(bot.notifier.messages) == 2


def test_screen_rejects_all_malformed_without_screening():
    called = {"screen": False}
    def screen_fn(tickers, sources, config, macro=None):
        called["screen"] = True; return []
    bot = _bot(screen_fn=screen_fn)
    bot._handle(Command("screen", ("HELLOWORLD", "123"), "/screen helloworld 123"))
    assert called["screen"] is False                 # quota provably saved
    assert not bot.notifier.rich                     # no "scoring" tease
    assert any("Invalid ticker format" in m and "HELLOWORLD" in m and "123" in m
               for m in bot.notifier.messages)       # names the offenders


def test_screen_empty_input_shows_usage_not_invalid():
    called = {"screen": False}
    def screen_fn(tickers, sources, config, macro=None):
        called["screen"] = True; return []
    bot = _bot(screen_fn=screen_fn)
    bot._handle(Command("screen", (), "/screen"))
    assert called["screen"] is False
    # No tokens at all → usage text, NOT the invalid-format reply.
    assert any("Usage: /screen" in m for m in bot.notifier.messages)
    assert not any("Invalid ticker format" in m for m in bot.notifier.messages)


def test_screen_filters_malformed_and_notes_them():
    seen = {}
    def screen_fn(tickers, sources, config, macro=None):
        seen["tickers"] = tickers
        return [FakeCard(t) for t in tickers]
    def report_fn(cards, session, *, assessments, macro=None, notes=None):
        return _art(cards, png=b"P", html="", text="")
    def deliver_fn(notifier, **kw): seen["delivered"] = True
    bot = _bot(screen_fn=screen_fn, report_fn=report_fn, deliver_fn=deliver_fn)
    bot._handle(Command("screen", ("NVDA", "HELLOWORLD"), "/screen nvda helloworld"))
    assert seen["tickers"] == ["NVDA"]              # only the well-formed one screened
    assert seen.get("delivered") is True
    assert any("Invalid ticker format" in m and "HELLOWORLD" in m
               for m in bot.notifier.messages)


def test_screen_some_no_data_delivers_present_and_notes_missing():
    seen = {}
    def screen_fn(tickers, sources, config, macro=None):
        return [FakeCard("NVDA"), FakeCard("ZZZZ", empty=True)]
    def report_fn(cards, session, *, assessments, macro=None, notes=None):
        seen["report_cards"] = [c.ticker for c in cards]
        return _art(cards, png=b"P", html="", text="")
    def deliver_fn(notifier, *, png, html, text, caption, name):
        seen["delivered"] = True; seen["caption"] = caption
    bot = _bot(screen_fn=screen_fn, report_fn=report_fn, deliver_fn=deliver_fn)
    bot._handle(Command("screen", ("NVDA", "ZZZZ"), "/screen nvda zzzz"))
    assert seen["report_cards"] == ["NVDA"]          # junk row excluded from report
    assert "NVDA" in seen["caption"] and "ZZZZ" not in seen["caption"]  # present-only
    assert any("No data for" in m and "ZZZZ" in m for m in bot.notifier.messages)


def test_screen_composed_notes_order():
    # All three trailing notes at once: malformed token (HELLOWORLD) + no-data card
    # (ZZZZ) + soft-cap overflow (AMD dropped at cap=3) + present (NVDA, LMT).
    # Expected message order: no-data note, then soft-cap note, then format note.
    def screen_fn(tickers, sources, config, macro=None):
        return [FakeCard(t, empty=(t == "ZZZZ")) for t in tickers]
    def report_fn(cards, session, *, assessments, macro=None, notes=None):
        return _art(cards, png=b"P", html="", text="")
    def deliver_fn(notifier, **kw): pass
    cfg = {"bot": {"max_screen": 3, "max_deep": 1, "deep_screen_sources": ["mock"]}}
    bot = TelegramBot(FakeNotifier(), cfg, screen_fn=screen_fn,
                      report_fn=report_fn, deliver_fn=deliver_fn)
    # Format filter drops HELLOWORLD -> good=[NVDA,LMT,ZZZZ,AMD]; cap=3 -> kept drops
    # AMD; screen returns NVDA(present), LMT(present), ZZZZ(no-data).
    bot._handle(Command("screen", ("NVDA", "LMT", "ZZZZ", "AMD", "HELLOWORLD"),
                        "/screen ..."))
    msgs = bot.notifier.messages
    nodata_i = next((i for i, m in enumerate(msgs) if "No data for" in m), -1)
    softcap_i = next((i for i, m in enumerate(msgs) if "more not run" in m), -1)
    fmt_i = next((i for i, m in enumerate(msgs) if "Invalid ticker format" in m), -1)
    assert 0 <= nodata_i < softcap_i < fmt_i


def test_screen_all_no_data_skips_report_entirely():
    seen = {"report": False, "deliver": False}
    def screen_fn(tickers, sources, config, macro=None):
        return [FakeCard("ZZZZ", empty=True)]
    def report_fn(cards, session, *, assessments, macro=None, notes=None):
        seen["report"] = True
        return _art(cards, png=b"P", html="", text="")
    def deliver_fn(notifier, **kw): seen["deliver"] = True
    bot = _bot(screen_fn=screen_fn, report_fn=report_fn, deliver_fn=deliver_fn)
    bot._handle(Command("screen", ("ZZZZ",), "/screen zzzz"))
    assert seen["report"] is False and seen["deliver"] is False
    assert "No data for" in bot.notifier.rich[-1]       # the status message becomes the answer


def _deep_bot(max_deep, **fns):
    # Local fixture so each test can pick a cap; max_screen unused here.
    cfg = {"bot": {"max_screen": 10, "max_deep": max_deep, "deep_screen_sources": ["mock"]}}
    return TelegramBot(FakeNotifier(), cfg, **fns)


def test_deep_filters_malformed_and_researches_present_only():
    seen = {}
    def screen_fn(tickers, sources, config, macro=None):
        seen["tickers"] = tickers
        return [FakeCard(t) for t in tickers]
    def research_fn(cards, config, scout_cfg, *, require_passed, top_n, macro=None):
        seen["research_cards"] = [c.ticker for c in cards]; seen["top_n"] = top_n
        return ({}, {}, [c.ticker for c in cards], None, {})
    def report_fn(cards, session, *, assessments, macro=None, notes=None):
        return _art(cards, png=b"P", html="", text="")
    def deliver_fn(notifier, **kw): pass
    # max_deep=2 so HELLOWORLD would survive the soft-cap if it weren't filtered —
    # this is what makes the test FAIL against current code (which screens it).
    bot = _deep_bot(2, screen_fn=screen_fn, research_fn=research_fn,
                    report_fn=report_fn, deliver_fn=deliver_fn)
    bot._handle(Command("deep", ("TSLA", "HELLOWORLD"), "/deep tsla helloworld"))
    assert seen["tickers"] == ["TSLA"]              # malformed dropped before screen
    assert seen["research_cards"] == ["TSLA"]
    assert seen["top_n"] == 1                       # len(present), not len(kept)
    assert "Researching TSLA" in bot.notifier.rich[0] and "HELLOWORLD" not in bot.notifier.rich[0]


def test_deep_researching_message_names_capped_tickers():
    # Two well-formed names, cap=1: the "Researching…" pre-ack must name the
    # post-cap `kept` (AAPL), NOT the pre-cap `good` (AAPL, MSFT).
    def screen_fn(tickers, sources, config, macro=None): return [FakeCard(t) for t in tickers]
    def research_fn(cards, config, scout_cfg, *, require_passed, top_n, macro=None):
        return ({}, {}, [c.ticker for c in cards], None, {})
    def report_fn(cards, session, *, assessments, macro=None, notes=None):
        return _art(cards, png=b"P", html="", text="")
    def deliver_fn(notifier, **kw): pass
    bot = _deep_bot(1, screen_fn=screen_fn, research_fn=research_fn,
                    report_fn=report_fn, deliver_fn=deliver_fn)
    bot._handle(Command("deep", ("AAPL", "MSFT"), "/deep aapl msft"))
    assert "Researching AAPL" in bot.notifier.rich[0] and "MSFT" not in bot.notifier.rich[0]


def test_deep_sends_skip_reason_when_assessment_missing():
    # Present, data-rich card but research yields no assessment + a skip reason.
    # /deep must surface the reason LOUDLY rather than silently omitting analysis.
    def screen_fn(tickers, sources, config, macro=None):
        return [FakeCard("NVDA")]
    def research_fn(cards, config, scout_cfg, *, require_passed, top_n, macro=None):
        return ({}, {}, [], None, {"NVDA": "assessment failed"})
    def report_fn(cards, session, *, assessments, macro=None, notes=None):
        return _art(cards, png=b"P", html="", text="")
    def deliver_fn(notifier, **kw): pass
    bot = _deep_bot(1, screen_fn=screen_fn, research_fn=research_fn,
                    report_fn=report_fn, deliver_fn=deliver_fn)
    bot._handle(Command("deep", ("NVDA",), "/deep nvda"))
    assert "Research not available: assessment failed" in bot.notifier.rich[-1]


def test_deep_all_no_data_skips_research_and_report():
    seen = {"research": False, "report": False, "deliver": False}
    def screen_fn(tickers, sources, config, macro=None):
        return [FakeCard("ZZZZ", empty=True)]
    def research_fn(cards, config, scout_cfg, *, require_passed, top_n, macro=None):
        seen["research"] = True; return ({}, {}, [], None, {})
    def report_fn(cards, session, *, assessments, macro=None, notes=None):
        seen["report"] = True
        return _art(cards, png=b"P", html="", text="")
    def deliver_fn(notifier, **kw): seen["deliver"] = True
    bot = _deep_bot(1, screen_fn=screen_fn, research_fn=research_fn,
                    report_fn=report_fn, deliver_fn=deliver_fn)
    bot._handle(Command("deep", ("ZZZZ",), "/deep zzzz"))
    assert seen["research"] is False and seen["report"] is False
    assert seen["deliver"] is False                 # spec: never deliver on all-no-data
    assert "No data for" in bot.notifier.rich[-1]       # the status message becomes the answer


def test_explain_no_arg_sends_index():
    bot = _bot()
    bot._handle(Command("explain", (), "/explain"))
    assert len(bot.notifier.messages) == 1
    assert "Known terms" in bot.notifier.messages[0]


def test_explain_known_term_sends_entry():
    bot = _bot()
    bot._handle(Command("explain", ("13D",), "/explain 13d"))
    assert bot.notifier.messages[0].startswith("13D")


def test_explain_unknown_term_suggests():
    bot = _bot()
    bot._handle(Command("explain", ("13X",), "/explain 13x"))
    msg = bot.notifier.messages[0]
    assert "No entry" in msg and "/explain" in msg


def test_help_mentions_explain():
    from shortlist.bot.telegram import _HELP
    assert "/explain" in _HELP


def _capturing_bot(cfg, calls):
    def screen_fn(tickers, sources, config, macro=None):
        calls.append(list(sources))
        return [FakeCard(t) for t in tickers]
    def research_fn(cards, config, scout_cfg, *, require_passed, top_n, macro=None):
        return ({}, {}, [], None, {})
    def report_fn(cards, session, *, assessments, macro=None, notes=None):
        return _art(cards, png=None, html="", text="")
    return TelegramBot(FakeNotifier(), cfg, screen_fn=screen_fn, research_fn=research_fn,
                       report_fn=report_fn, deliver_fn=lambda notifier, **kw: None)


def test_deep_screens_with_harness_sources_and_screen_keeps_the_bot_list():
    calls = []
    cfg = {"harness_sources": ["mock", "finra"], "research": {"lobbying": {"enabled": True}},
           "bot": {"max_screen": 2, "max_deep": 1, "deep_screen_sources": ["mock"]}}
    bot = _capturing_bot(cfg, calls)
    bot._handle(Command("deep", ("TSLA",), "/deep tsla"))
    bot._handle(Command("screen", ("TSLA",), "/screen tsla"))
    assert calls == [["mock", "finra", "lobbying"], ["mock"]]


def test_deep_falls_back_to_the_screen_list_without_harness_sources():
    calls = []
    bot = _capturing_bot({"bot": {"max_deep": 1, "deep_screen_sources": ["mock"]}}, calls)
    bot._handle(Command("deep", ("TSLA",), "/deep tsla"))
    assert calls == [["mock"]]


def test_real_config_deep_reads_harness_sources_screen_does_not(
        monkeypatch, shipped_config):
    """/deep must fetch every source its brief's context lines read, which is the
    chain `shortlist --research` uses; /screen renders none of the extra lines
    and keeps the bot list."""
    from shortlist.screen import research_chain
    cfg = shipped_config
    monkeypatch.setattr(TelegramBot, "_fetch_macro", staticmethod(lambda config: None))
    calls = []
    bot = _capturing_bot(cfg, calls)
    bot._handle(Command("deep", ("LMT",), "/deep lmt"))
    bot._handle(Command("screen", ("LMT",), "/screen lmt"))
    assert calls[0] == research_chain(cfg["harness_sources"], cfg)
    assert {"gov_contracts", "lobbying"} <= set(calls[0])
    assert calls[1] == cfg["bot"]["deep_screen_sources"]
    assert set(calls[0]) > set(calls[1])


def _answering_bot(tmp_path, tickers=("NKE",), *, html="<REPORT>", researched=True, **kw):
    """A bot whose screen and research return one card and one record for each ticker."""
    cfg = {"bot": {"max_screen": 5, "max_deep": 3, "deep_screen_sources": ["mock"]},
           "research": {"output_root": str(tmp_path)}}
    seen = {"photos": 0, "screened": []}

    def screen_fn(names, sources, config, macro=None):
        seen["screened"].append(list(names))
        return [FakeCard(t) for t in names]
    def research_fn(cards, config, bot_cfg, *, require_passed, top_n, macro=None):
        done = {c.ticker: {"synthesis": "ok"} for c in cards} if researched else {}
        return ({}, done, list(done), None, {})
    def report_fn(cards, session, *, assessments, macro=None, notes=None):
        return _art(cards, html=html, text="full text")
    def deliver_fn(notifier, *, png, html, text, caption, name):
        seen["photos"] += png is not None
        notifier.send_document(html.encode(), name, caption)
    bot = TelegramBot(FakeNotifier(), cfg, screen_fn=screen_fn, research_fn=research_fn,
                      report_fn=report_fn, deliver_fn=deliver_fn,
                      names_fn=lambda: {"NKE": "NIKE, Inc.", "BRK-B": "BERKSHIRE HATHAWAY INC"}, **kw)
    return bot, seen


@pytest.mark.parametrize("name", ["deep", "screen"])
def test_one_message_becomes_the_answer_and_the_report_follows(tmp_path, name):
    bot, seen = _answering_bot(tmp_path)
    bot._handle(Command(name, ("NKE",), f"/{name} nke"))
    n = bot.notifier
    assert n.sent == 1 and n.edited >= 1 and n.messages == []
    assert "NKE" in n.rich[-1] and n.buttons[0][0][1] == "d:NKE"
    assert [d for _, d in n.documents] == [b"<REPORT>"]
    assert seen["photos"] == 0                       # one stock: no score image


@pytest.mark.parametrize("name", ["deep", "screen"])
def test_two_stocks_also_get_the_score_image(tmp_path, name):
    bot, seen = _answering_bot(tmp_path)
    bot._handle(Command(name, ("NKE", "AXON"), ""))
    assert seen["photos"] == 1 and len(bot.notifier.documents) == 1


def test_a_failed_edit_still_delivers_the_answer_and_the_report(tmp_path):
    bot, _ = _answering_bot(tmp_path)
    bot.notifier.edits_work = False
    bot._handle(Command("deep", ("NKE",), ""))
    assert any("NKE" in m and "Screening only" in m and "/deep NKE" in m and "<" not in m
               for m in bot.notifier.messages)
    assert len(bot.notifier.documents) == 1


def test_a_command_that_fails_replaces_its_status_message(tmp_path):
    bot, _ = _answering_bot(tmp_path)
    bot._research = lambda *a, **k: 1 / 0
    bot._handle_safely(Command("deep", ("NKE",), ""))
    assert "I could not finish /deep for NKE." in bot.notifier.rich[-1] and bot.notifier.messages == []
    bot._handle_safely(Command("help", (), "/help"))
    assert bot.notifier.messages                     # the next command starts clean


def test_deep_saves_the_report_and_recent_sends_it_again(tmp_path):
    bot, seen = _answering_bot(tmp_path)
    bot._handle(Command("deep", ("NKE",), ""))
    bot._handle(Command("recent", (), "/recent"))
    assert bot.notifier.buttons[0][0][1] == "r:NKE"
    bot._handle(Command("recent", ("NKE",), "/recent nke"))
    assert [d for _, d in bot.notifier.documents] == [b"<REPORT>", b"<REPORT>"]
    assert len(seen["screened"]) == 1                # no new work


def test_a_run_without_research_is_not_saved(tmp_path):
    bot, _ = _answering_bot(tmp_path, researched=False)
    bot._handle(Command("deep", ("NKE",), ""))
    bot._handle(Command("recent", (), "/recent"))
    bot._handle(Command("recent", ("NKE",), "/recent nke"))
    assert bot.notifier.messages == ["No saved reports yet. Run /deep first.",
                                     "No saved report for NKE. Run /deep NKE first."]


def test_a_failed_save_does_not_stop_the_answer(tmp_path, capsys):
    (tmp_path / "file").write_text("")
    bot, _ = _answering_bot(tmp_path / "file")
    bot._handle(Command("deep", ("NKE",), ""))
    assert len(bot.notifier.documents) == 1 and "not saved" in capsys.readouterr().err


@pytest.mark.parametrize("ticker, name", [("NKE", "NIKE, Inc."), ("BRK.B", "BERKSHIRE")])
def test_a_bare_ticker_shows_the_company_and_starts_nothing(tmp_path, ticker, name):
    bot, seen = _answering_bot(tmp_path)
    bot._handle(Command("choose", (ticker,), ticker))
    assert name in bot.notifier.rich[0] and seen["screened"] == []
    assert [d for _, d in bot.notifier.buttons[0]] == [f"s:{ticker}", f"d:{ticker}"]


def test_a_word_that_is_not_a_ticker_says_so(tmp_path):
    bot, _ = _answering_bot(tmp_path)
    bot._handle(Command("choose", ("HELLO",), "hello"))
    assert "do not find HELLO" in bot.notifier.rich[0]


def test_a_bare_ticker_works_without_the_company_list(tmp_path):
    bot, _ = _answering_bot(tmp_path)
    bot._names = dict
    bot._handle(Command("choose", ("NKE",), "nke"))
    assert len(bot.notifier.buttons[0]) == 2


def test_a_chat_message_that_cannot_be_built_does_not_lose_the_report(tmp_path, monkeypatch):
    from shortlist.bot import chat
    bot, _ = _answering_bot(tmp_path)
    monkeypatch.setattr(chat, "deep_message", lambda *a: 1 / 0)
    bot._handle_safely(Command("deep", ("NKE",), ""))
    assert [d for _, d in bot.notifier.documents] == [b"<REPORT>"]
    assert list(tmp_path.glob("NKE/*.report.html"))
    assert "I could not finish /deep for NKE." in bot.notifier.rich[-1]


def test_the_report_has_the_day_of_the_data_when_midnight_passes(tmp_path, monkeypatch):
    from datetime import date
    bot, _ = _answering_bot(tmp_path)
    now, made = [date(2027, 1, 1)], []
    monkeypatch.setattr("shortlist.bot.telegram.utc_today", lambda: now[0])
    research, report = bot._research_fn(), bot._report_fn()
    def past_midnight(*a, **k):
        now[0] = date(2027, 1, 2)
        return research(*a, **k)
    bot._research = past_midnight
    bot._report = lambda cards, day, **k: made.append(day) or report(cards, day, **k)
    bot._handle(Command("deep", ("NKE",), ""))
    assert made == [date(2027, 1, 1)]
