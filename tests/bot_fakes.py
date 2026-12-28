"""Fakes and builders that the bot tests share."""
from types import SimpleNamespace

from factories import leader_vm, report_vm
from shortlist.bot.telegram import TelegramBot


class FakeNotifier:
    def __init__(self):
        self.messages = []
        self.chat_id = "42"
        self.rich = []          # each rich text the user saw, in order: sends and edits
        self.buttons = []       # the buttons of the newest rich message
        self.sent = self.edited = 0
        self.edits_work = True
        self.documents = []
    def configured(self): return True
    def send_message(self, text): self.messages.append(text); return True
    def send_rich(self, html, buttons=None):
        self.sent += 1; self.rich.append(html); self.buttons = buttons; return self.sent
    def edit_rich(self, message_id, html, buttons=None):
        if not self.edits_work:
            return False
        self.edited += 1; self.rich.append(html); self.buttons = buttons; return True
    def send_document(self, data, filename, caption=""):
        self.documents.append((filename, data)); return True


def art(cards, *, png=b"P", html="", text=""):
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


def answering_bot(tmp_path, tickers=("NKE",), *, html="<REPORT>", researched=True, **kw):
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
        return art(cards, html=html, text="full text")
    def deliver_fn(notifier, *, png, html, text, caption, name):
        seen["photos"] += png is not None
        notifier.send_document(html.encode(), name, caption)
    bot = TelegramBot(FakeNotifier(), cfg, screen_fn=screen_fn, research_fn=research_fn,
                      report_fn=report_fn, deliver_fn=deliver_fn,
                      names_fn=lambda: {"NKE": "NIKE, Inc.", "BRK-B": "BERKSHIRE HATHAWAY INC"}, **kw)
    return bot, seen


class Notifier:
    chat_id, token = "42", "T"
    def __init__(self): self.log, self.answers, self.n = [], [], 0
    def configured(self): return True
    def send_message(self, text): self.log.append(("message", text)); return True
    def send_rich(self, html, buttons=None):
        self.n += 1; self.log.append(("rich", self.n, html, buttons)); return self.n
    def edit_rich(self, mid, html, buttons=None): self.log.append(("edit", mid, html)); return True
    def answer_callback(self, qid, text="", alert=False): self.answers.append(text); return True
    def text(self): return " | ".join(str(x) for x in self.log)


def job_bot(store, spawn=None):
    return TelegramBot(Notifier(), {"bot": {}}, store=store, spawn_fn=spawn)


def text_update(uid, text):
    return {"update_id": uid, "message": {"text": text, "from": {"id": 42}, "chat": {"id": 42, "type": "private"}}}


def tap_update(uid, data):
    return {"update_id": uid, "callback_query": {
        "id": "q", "data": data, "from": {"id": 42}, "message": {"chat": {"id": 42, "type": "private"}}}}


def work(bot):
    """Run what the worker thread has to do now."""
    bot._queue.put(None)
    bot._worker()
