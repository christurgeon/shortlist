"""Interactive Telegram bot (long-poll side).

The poll loop checks the allowlist and saves each request. A worker thread answers the quick
commands. A runner thread starts one child process (bot/job.py) for each /deep or /screen.
"""
from __future__ import annotations

import argparse
import contextlib
import json
import os
import queue
import re
import signal
import sqlite3
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import httpx

from .._util import utc_today
from ..config import ConfigError, load_config
from ..env import load_env, redact_secrets
from ..ideas import settings as idea_settings
from ..ideas import state as idea_state
from ..research import claude_cli
from ..validation import no_data, partition_format, valid_format
from . import chat, idea_chat, jobs, market_chat, saved_reports
from .jobs import Job, JobStore

# The command menu, in the order that Telegram shows it.
_COMMANDS = [
    ("deep", "Full research on 1 to 3 stocks: /deep NKE"),
    ("screen", "Quick score in seconds: /screen NKE, LULU"),
    ("ideas", "Stock ideas on a schedule: on, off, how often"),
    ("market", "Interest rates, prices, oil and more: what changed"),
    ("recent", "Open a saved report again"),
    ("status", "What the bot does now, and its limits"),
    ("explain", "What a term means: /explain 13d"),
    ("help", "How to use this bot"),
]
_GROUP_COMMANDS = [c for c in _COMMANDS if c[0] != "ideas"]       # ideas go only to the owner
_KNOWN = {name for name, _ in _COMMANDS} | {"start", "allow"}
_JOBS = ("deep", "screen")                              # saved, and run in a child process
_JOB_LIMIT_S = 3600                                     # above bot.research_phase_budget_s
_CHECK_S = 60                                           # for reminders and undelivered answers
_MAX_JOBS = 5                                           # running and waiting
_START_RETRY_S = 900
_ERROR_WAIT_S = 5
_UNSAVED = "The bot could not save this request, so it did not start. Try again."
DAMAGED = ("⚠️ The file with the saved requests was damaged. Requests that waited and reminders "
           "are lost.")
_TAPS = {"s": "screen", "d": "deep", "r": "recent", "i": "ideas"}     # callback data is "<letter>:<TICKER>", or "i:<ON|OFF|NOW>"
_SPLIT = re.compile(r"[,\s]+")


@dataclass(frozen=True)
class Command:
    name: str                  # one of _KNOWN, "choose" (a bare ticker) or "unknown"
    tickers: tuple[str, ...]
    raw: str
    chat: str = ""             # where the answer goes; "" is the chat of the owner


def _tickers(rest: str) -> tuple[str, ...]:
    seen: list[str] = []
    for tok in _SPLIT.split(rest.strip()):
        t = tok.strip().upper()
        if t and t not in seen:
            seen.append(t)
    return tuple(seen)


def parse_command(text: str) -> Command:
    parts = text.strip().split(maxsplit=1)
    if not parts:
        return Command("unknown", (), text)
    head = parts[0].lower().lstrip("/").split("@", 1)[0]   # strip leading / and @botname
    name = head if head in _KNOWN else "unknown"
    rest = parts[1] if len(parts) > 1 else ""
    if name == "unknown" and not rest and valid_format(parts[0].upper()):
        return Command("choose", (parts[0].upper(),), text)
    return Command(name, _tickers(rest), text)


def _strip_cmd(raw: str) -> str:
    """Everything after the leading /command token, case and spacing kept."""
    parts = raw.strip().split(maxsplit=1)
    return parts[1].strip() if len(parts) > 1 else ""


def explain_term(raw: str) -> str:
    """The /explain argument, verbatim: `Command.tickers` upper-cases and dedups, and a
    glossary term is case- and space-bearing."""
    return _strip_cmd(raw)


@dataclass(frozen=True)
class Caller:
    """Who asks, and where. Telegram sets both ids, so a sender cannot change them."""
    user: str
    chat: str
    group: bool


def caller_of(update: dict) -> Caller | None:
    """The sender of a text message or a button tap; None for all other updates."""
    query = update.get("callback_query")
    source = query if isinstance(query, dict) else update.get("message")
    if not isinstance(source, dict):
        return None
    where = ((source.get("message") if source is query else source) or {}).get("chat") or {}
    user, kind = (source.get("from") or {}).get("id"), where.get("type")
    if user is None or where.get("id") is None or kind not in ("private", "group", "supergroup"):
        return None
    return Caller(str(user), str(where["id"]), kind != "private")


def allowed(caller: Caller, owner: str | None, group: str | None) -> bool:
    """The owner in the private chat, and each person in the allowed group."""
    if caller.group:
        return caller.chat == group
    return bool(owner) and caller.user == caller.chat == str(owner)


def parse_tap(data: str) -> Command | None:
    """The command behind a button, or None. A client can send any data, so check it again."""
    kind, _, ticker = data.partition(":")
    name = _TAPS.get(kind)
    return Command(name, (ticker,), data) if name and valid_format(ticker) else None


def parse_reminder(data: str) -> tuple[str, date] | None:
    """(ticker, results day) of a "Remind me" button, "e:<TICKER>:<YYYY-MM-DD>", or None."""
    kind, _, rest = data.partition(":")
    ticker, _, text = rest.partition(":")
    try:
        day = date.fromisoformat(text)
    except ValueError:
        return None
    today = utc_today()
    good = kind == "e" and valid_format(ticker) and today <= day <= today + timedelta(days=400)
    return (ticker, day) if good else None


_HELP = (
    "Shortlist bot. Send a ticker, for example NKE, and tap a button.\n\n"
    "/deep NKE — full research: the call, the reasons and the full report (several minutes)\n"
    "/screen NKE, LULU — quick score in seconds\n"
    "/ideas — send me stocks worth a look, on a schedule\n"
    "/market — the economy in 12 numbers, and what they mean\n"
    "/recent — open a saved report again\n"
    "/status — what the bot does now, and its limits\n"
    "/explain 13d — what a term in these reports means\n"
    "/help — this message"
)
# A group has no ideas, and there the bot does not see a message without a slash.
_GROUP_HELP = "\n".join(["Shortlist bot. Start each message with a command.", "",
                         *(line for line in _HELP.splitlines()[2:] if not line.startswith("/ideas"))])


def _plain(msg: chat.ChatMessage) -> str:
    """The text for a refused rich message, with a typed command for each lost button."""
    lost = [f"/{_TAPS[data[0]]} {data[2:]}" for row in msg.buttons for _, data in row
            if data[0] in _TAPS]
    return "\n\n".join([msg.text, *(["\n".join(lost)] if lost else [])])


def _soft_cap(tickers: tuple[str, ...], cap: int) -> tuple[list[str], int]:
    kept = list(tickers[:cap])
    return kept, max(0, len(tickers) - cap)


def _no_data_note(missing) -> str:
    names = ", ".join(c.ticker for c in missing)
    return (f"⚠️ No data for: {names} — unknown symbol, or all sources "
            f"(FMP/Finnhub/EDGAR) failed. Check the symbol or retry.")


def _company_names() -> dict[str, str]:
    """{TICKER: company name} from the SEC list (day-cached), or {} when it is not available."""
    from ..edgar.cik_tickers import build_name_index, load_raw_company_tickers
    identity = os.environ.get("SEC_IDENTITY", "")
    return build_name_index(load_raw_company_tickers(identity)) if identity else {}


class TelegramBot:
    def __init__(self, notifier, config, *, screen_fn=None, report_fn=None,
                 research_fn=None, deliver_fn=None, names_fn=None, ideas_fn=None, client=None,
                 store: JobStore | None = None, spawn_fn=None,
                 config_path: "str | Path | None" = None):
        self._owner_notifier = notifier
        self._here = threading.local()          # the chat that this thread answers
        self.config = config
        self.bot_cfg = config.get("bot", {})
        self.poll_timeout = int(self.bot_cfg.get("poll_timeout_s", 25))
        self.max_screen = int(self.bot_cfg.get("max_screen", 10))
        self.max_deep = int(self.bot_cfg.get("max_deep", 3))
        self.user_limits = self.bot_cfg.get("user_day_limit") or {}
        self.group_limits = self.bot_cfg.get("group_day_limit") or {}
        self.sources = self.bot_cfg.get(
            "deep_screen_sources", ["yahoo", "fmp", "finnhub", "edgar", "finra"])
        from ..screen import research_chain
        self.deep_sources = research_chain(config.get("harness_sources") or self.sources, config)
        self._screen = screen_fn
        self._report = report_fn
        self._research = research_fn
        self._deliver = deliver_fn
        self._names = names_fn or _company_names
        self._ideas = ideas_fn
        self.idea_cfg = idea_settings(config)
        self._idea_default = idea_state.Schedule(bool(self.idea_cfg["enabled"]), int(self.idea_cfg["every_days"]))
        self.reports_root = (config.get("research") or {}).get("output_root", "research")
        self._status_id: int | None = None      # the message that becomes the answer (child process only)
        self._job: Job | None = None            # set only in the child process
        self._delivered: set[int] = set()
        self._announced: list[tuple[int, int | None]] = []
        self.store = store or JobStore(self.bot_cfg.get("jobs_db", jobs.DEFAULT_PATH))
        self._spawn = spawn_fn or self._spawn_child
        self.config_path = config_path or _DEFAULT_CONFIG
        self._wake = threading.Event()
        self._client = client
        self._queue: "queue.Queue" = queue.Queue()
        self._stop = threading.Event()
        self._offset = 0
        self._conflict_alerted = False

    @property
    def notifier(self):
        return getattr(self._here, "notifier", self._owner_notifier)

    @contextlib.contextmanager
    def _in_chat(self, chat_id: str):
        """In this thread, send to `chat_id` ("" is the owner)."""
        before = self.notifier
        self._here.notifier = self._owner_notifier.to(chat_id) if chat_id else self._owner_notifier
        try:
            yield
        finally:
            self._here.notifier = before

    # --- lazy real-implementation resolvers (overridden by injected fakes) ---
    def _screen_fn(self):
        if self._screen:
            return self._screen
        from ..screen import run_harness
        return run_harness

    def _report_fn(self):
        if self._report:
            return self._report
        from functools import partial

        from .report import build_report
        rdcfg = (self.config.get("research") or {}).get("reverse_dcf")
        return partial(build_report, reverse_dcf_cfg=rdcfg)

    def _deliver_fn(self):
        if self._deliver:
            return self._deliver
        from .notify import deliver
        return deliver

    def _research_fn(self):
        if self._research:
            return self._research
        from ..research.phase import research_phase
        return research_phase

    def _ideas_fn(self):
        if self._ideas:
            return self._ideas
        from ..ideas.find import find
        return find

    # --- shared handler scaffolding ---
    @staticmethod
    def _fetch_macro(config):
        from ..data.macro import fetch_macro
        return fetch_macro(config)

    @staticmethod
    def _partition_present(cards):
        """Split screened cards into (present, missing) by the no_data() predicate."""
        return [c for c in cards if not no_data(c)], [c for c in cards if no_data(c)]

    def _start(self, text: str) -> None:
        job = self._job
        if job is not None and job.attempts > 1:
            text = f"This takes longer than usual. {text}"
        msg = chat.status_message(text)
        if self._status_id is not None and self.notifier.edit_rich(self._status_id, msg.html):
            return
        self._status_id = self.notifier.send_rich(msg.html)
        if self._status_id is None:
            self.notifier.send_message(msg.text)
        elif job is not None:
            self.store.set_status(job.id, self._status_id)

    def resume(self, job: Job) -> None:
        """Continue the status message of a saved job (the child process)."""
        self._job, self._status_id = job, job.status_id

    def _progress(self, text: str) -> None:
        if self._status_id is not None:
            self.notifier.edit_rich(self._status_id, chat.status_message(text).html)

    def _finish(self, msg: chat.ChatMessage) -> None:
        """Turn the status message into `msg`."""
        status, self._status_id = self._status_id, None
        if self._job is None:
            self._send_answer(status, msg)
        else:
            self._deliver_answer(self._job, status, msg)

    def _deliver_answer(self, job: Job, status: int | None, msg: chat.ChatMessage) -> None:
        """Save first: _send_unsent sends the message again when this send fails."""
        self._save(self.store.answered, job.id, json.dumps([msg.html, msg.text, msg.buttons]))
        if self._send_answer(status, msg, held=job.held):
            self._save(self.store.sent, job.id)

    def _send_answer(self, status: int | None, msg: chat.ChatMessage, *, held: bool = False) -> bool:
        """An edit of the status message makes no sound, so a held job answers in a new message."""
        if held and self._reply(msg):
            if status is not None:
                self.notifier.edit_rich(status, chat.status_message("The answer is below.").html)
            return True
        if status is None:
            return self._reply(msg)
        return (self.notifier.edit_rich(status, msg.html, msg.buttons)
                or self.notifier.send_message(_plain(msg)))

    @staticmethod
    def _save(write, *args) -> None:
        """A store error must not stop the answer."""
        try:
            write(*args)
        except sqlite3.Error as e:
            print(f"shortlist-bot: answer state not saved ({e})", file=sys.stderr)

    def _reply(self, msg: chat.ChatMessage) -> bool:
        return (self.notifier.send_rich(msg.html, msg.buttons) is not None
                or self.notifier.send_message(_plain(msg)))

    def _send_report(self, art, tickers: list[str]) -> None:
        self._deliver_fn()(self.notifier, png=art.png if len(tickers) > 1 else None, html=art.html,
                           text=art.text, caption=f"{', '.join(tickers)} · {utc_today()}",
                           name="-".join([*tickers[:3], utc_today().isoformat()]))

    def _save_report(self, html: str, tickers: list[str]) -> None:
        try:
            saved_reports.save(html, tickers, utc_today(), self.reports_root)
        except (OSError, ValueError) as e:
            print(f"shortlist-bot: report not saved ({redact_secrets(e)})", file=sys.stderr)

    # --- handlers ---
    def _handle(self, cmd: Command) -> None:
        if cmd.name == "screen":
            self._do_screen(cmd.tickers)
        elif cmd.name == "deep":
            self._do_deep(cmd.tickers)
        elif cmd.name == "choose":
            self._do_choose(cmd.tickers[0])
        elif cmd.name == "ideas" and self._job is not None:
            self._find_ideas()
        elif cmd.name == "ideas":
            self._do_ideas(cmd.tickers)
        elif cmd.name == "market":
            self._do_market()
        elif cmd.name == "recent":
            self._do_recent(cmd.tickers)
        elif cmd.name == "status":
            self._do_status()
        elif cmd.name == "explain":
            self._do_explain(explain_term(cmd.raw))
        elif cmd.name == "allow":
            self.notifier.send_message("Add this bot to a group, and send /allow there.")
        elif cmd.name == "say":
            self.notifier.send_message(cmd.raw)
        elif cmd.name in ("help", "start"):
            self.notifier.send_message(_GROUP_HELP if cmd.chat else _HELP)
        else:
            self.notifier.send_message("Unknown command. " + _HELP)

    def _format_filter(self, tickers: tuple[str, ...], usage: str):
        """Drop malformed tokens before any API spend. Returns (good_list, note):
        - good is the well-formed list (order preserved);
        - note is a trailing 'ignored' string when some tokens were malformed.
        If NO well-formed tokens remain, replies (invalid-format if any malformed,
        else the usage text) and returns (None, None) so the caller returns early.
        """
        good, bad = partition_format(tickers)
        if not good:
            self.notifier.send_message(
                f"Invalid ticker format: {', '.join(bad)}. "
                "Use US symbols like NVDA, BRK.B." if bad else usage)
            return None, None
        note = f"Invalid ticker format: {', '.join(bad)} (ignored)." if bad else None
        return good, note

    def _do_screen(self, tickers: tuple[str, ...]) -> None:
        good, fmt_note = self._format_filter(tickers, "Usage: /screen NVDA, LMT, MSFT")
        if good is None:
            return
        kept, dropped = _soft_cap(tuple(good), self.max_screen)
        self._start(f"Scoring {', '.join(kept)}…")
        day = utc_today()               # of the data, also when midnight passes
        macro = self._fetch_macro(self.config)
        cards = self._screen_fn()(kept, self.sources, self.config, macro=macro)
        present, missing = self._partition_present(cards)
        if present:
            art = self._report_fn()(present, day, assessments={}, macro=macro)
            self._finish(chat.screen_message(art.vm))
            self._send_report(art, [c.ticker for c in present])
        self._send_notes("screened", kept, dropped, missing, not present, fmt_note)

    def _do_deep(self, tickers: tuple[str, ...]) -> None:
        good, fmt_note = self._format_filter(tickers, "Usage: /deep TSLA")
        if good is None:
            return
        kept, dropped = _soft_cap(tuple(good), self.max_deep)
        names = ", ".join(kept)
        self._start(f"Researching {names}: getting the data…")
        day, start = utc_today(), datetime.now(timezone.utc).replace(microsecond=0)
        macro = self._fetch_macro(self.config)
        cards = self._screen_fn()(kept, self.deep_sources, self.config, macro=macro)
        present, missing = self._partition_present(cards)
        if present:
            self._progress(f"Researching {names}: reading the filings. This can take several minutes…")
            _briefs, assessments, _researched, note, skipped = self._research_fn()(
                present, self.config, self.bot_cfg,
                require_passed=False, top_n=len(present), macro=macro)
            if self._held(bool(assessments)):
                return
            art = self._report_fn()(present, day, assessments=assessments, macro=macro,
                                    notes=[note] if note else None)
            self._save_report(art.html, list(assessments))
            try:
                blocked = claude_cli.blocked()      # then an old result does not mean "nothing new"
                if blocked == claude_cli.LIMIT and assessments:
                    note = " ".join(filter(None, [note, chat.limit_note(claude_cli.retry_at())]))
                self._finish(chat.deep_message(art.vm, skipped, note,
                                               {} if blocked else self._unchanged(assessments, start)))
            finally:                        # the paid research reaches the user in each case
                self._send_report(art, [c.ticker for c in present])
        self._send_notes("researched", kept, dropped, missing, not present, fmt_note)

    def _send_notes(self, verb: str, kept: list[str], dropped: int, missing, alone: bool,
                    fmt_note: str | None) -> None:
        """What the answer does not cover. Without data for any stock, this is the answer."""
        if missing and alone:
            self._finish(chat.status_message(_no_data_note(missing)))
        elif missing:
            self.notifier.send_message(_no_data_note(missing))
        if dropped:
            self.notifier.send_message(
                f"({verb} first {len(kept)}; {dropped} more not run — re-send them)")
        if fmt_note:
            self.notifier.send_message(fmt_note)

    def _held(self, researched: bool) -> bool:
        """At the limit of the AI service: pause the research, and let this job wait when it has
        no result. True when the job has nothing to deliver now."""
        if self._job is None or claude_cli.blocked() != claude_cli.LIMIT:
            return False
        self.store.pause(claude_cli.retry_at())
        if researched:
            return False
        if self.store.hold(self._job.id):
            self._show_line()
        else:
            self._finish(chat.failed_message(self._job.name, self._kept(self._job.name, self._job.tickers)))
        return True

    @staticmethod
    def _unchanged(assessments: dict[str, dict], start: datetime) -> dict[str, str]:
        """{ticker: time of the research} for each stock whose brief and decision are older than `start`."""
        out = {}
        for ticker, rec in assessments.items():
            stamps = [r.get("as_of") for r in (rec, rec.get("decision") or {})]
            with contextlib.suppress(ValueError):       # a record without a valid time
                times = [datetime.fromisoformat(s) for s in stamps if s]
                if times and max(times) < start:
                    out[ticker] = chat.clock(max(times))
        return out

    def _do_choose(self, ticker: str) -> None:
        names = self._names()
        name = names.get(ticker.replace(".", "-"))      # the SEC writes BRK-B
        saved = saved_reports.latest(ticker, self.reports_root)
        self._reply(chat.choice_message(ticker, name, (name is not None) if names else None,
                                        saved.name[:10] if saved else None))

    def _do_status(self) -> None:
        from .. import alphavantage
        cfg = alphavantage.config_block(self.config)
        line = [(j.name, self._kept(j.name, j.tickers), j.state == "running") for j in self.store.line()]
        self._reply(chat.bot_status_message(line, self.store.paused_until(), len(self.store.today("deep")),
                                            bool(cfg["enabled"]) and alphavantage.at_limit(cfg)))

    def _do_market(self) -> None:
        from ..world.cli import config_block
        self._reply(market_chat.market_message(config_block(self.config)["output_root"], utc_today()))

    def _do_recent(self, tickers: tuple[str, ...]) -> None:
        if not tickers:
            items = saved_reports.recent(self.reports_root)
            if items:
                self._reply(chat.recent_message(items))
            else:
                self.notifier.send_message("No saved reports yet. Run /deep first.")
        for ticker in tickers[:self.max_screen]:
            path = saved_reports.latest(ticker, self.reports_root)
            if path is None:
                self.notifier.send_message(f"No saved report for {ticker}. Run /deep {ticker} first.")
            else:
                self.notifier.send_document(path.read_bytes(), f"shortlist-{ticker}-{path.name[:10]}.html",
                                            f"{ticker} · {path.name[:10]}")

    # --- the idea feed ---
    def _change_ideas(self, **changes) -> idea_state.Schedule:
        return idea_state.change(self.idea_cfg["state"], self._idea_default, **changes)

    def _do_ideas(self, words: tuple[str, ...]) -> None:
        """/ideas and its settings. It answers at once; NOW saves a job."""
        cfg, note, text = self.idea_cfg, "", " ".join(words)
        days = idea_chat.parse_cadence(text)
        if text == "NOW":
            self._ideas_now()
            return
        if text in ("ON", "OFF"):
            self._change_ideas(on=text == "ON")
        elif days is not None:
            self._change_ideas(on=True, every_days=days)
        elif text:
            note = f"I do not know “/ideas {text.lower()}”."
        schedule = idea_state.read(cfg["state"], self._idea_default)
        self._reply(idea_chat.status_message(schedule, cfg["hour_utc"], utc_today(), note))

    def _ideas_now(self) -> None:
        job_id = self.store.add("ideas")
        if job_id is None:
            self.notifier.send_message("I am already looking for stock ideas. They will come in this chat.")
            return
        status = self.notifier.send_rich(chat.status_message(
            "Looking for stock ideas. This takes about 5 minutes, after the work that already runs.").html)
        self._announced.append((job_id, status))
        with contextlib.suppress(sqlite3.Error):        # the runner tries again
            self._open_waiting()
        self._wake.set()

    def _start_due_ideas(self, now: datetime) -> None:
        cfg = self.idea_cfg
        if not idea_state.read(cfg["state"], self._idea_default).due(now, cfg["hour_utc"]):
            return
        self._change_ideas(last=now.date().isoformat())     # first, so that an error cannot repeat it
        self.store.add("ideas", queued=True)

    def _find_ideas(self) -> None:
        """The job behind the feed (child process)."""
        cfg, today = self.idea_cfg, utc_today()
        first = today - timedelta(days=cfg["cooldown_days"])
        known = idea_state.sent_since(cfg["log"], first) | {
            t for t, day in saved_reports.recent(self.reports_root, 10_000) if day >= first.isoformat()}
        found = self._ideas_fn()(self.config, today, known, self._progress)
        try:
            idea_state.record(cfg["log"], found.rows)
        except OSError as e:            # the worst case is an idea that comes twice
            print(f"shortlist-bot: ideas not recorded ({e})", file=sys.stderr)
        self._finish(idea_chat.ideas_message(found, idea_state.read(cfg["state"], self._idea_default), today))

    def _failed(self, name: str, tickers: tuple[str, ...]) -> chat.ChatMessage:
        return idea_chat.failed_message() if name == "ideas" else chat.failed_message(name, self._kept(name, tickers))

    def _do_explain(self, term: str) -> None:
        from .glossary import entry_text, index_text, lookup, suggest
        if not term:
            self.notifier.send_message(index_text())
            return
        entry = lookup(term)
        if entry is not None:
            self.notifier.send_message(entry_text(entry))
            return
        hints = suggest(term)
        hint = f" Did you mean: {', '.join(hints)}?" if hints else ""
        self.notifier.send_message(
            f"No entry for “{term}”.{hint} Send /explain for the full list.")

    # --- loop machinery ---
    def _handle_safely(self, cmd: Command) -> None:
        try:
            self._handle(cmd)
        except Exception as e:  # noqa: BLE001 — one bad command must not kill the worker
            print(f"shortlist-bot: /{cmd.name} failed ({type(e).__name__}: {redact_secrets(e)})",
                  file=sys.stderr)
            if cmd.name in _JOBS or (cmd.name == "ideas" and self._job is not None):
                self._finish(self._failed(cmd.name, cmd.tickers))
            else:
                self.notifier.send_message(f"I could not finish /{cmd.name}. Try again.")

    def _worker(self) -> None:
        """Answers quick commands, and opens the status message of each saved job (an int)."""
        while (item := self._queue.get()) is not None:
            if isinstance(item, int):
                self._open_job(item)
            else:
                with self._in_chat(item.chat):
                    self._handle_safely(item)

    def _open_job(self, job_id: int) -> None:
        status = None
        try:
            job = self.store.get(job_id)
            if job is None:
                return
            kept = self._kept(job.name, job.tickers)
            if not kept:
                with self._in_chat(job.chat):
                    self._handle_safely(Command(job.name, job.tickers, ""))      # replies with the usage
                self.store.done(job_id)
                return
            before = [j.id for j in self.store.line()].index(job_id)
            verb = "Researching" if job.name == "deep" else "Scoring"
            msg = self._waiting(job, before) or chat.status_message(f"{verb} {', '.join(kept)}…")
            with self._in_chat(job.chat):
                status = self.notifier.send_rich(msg.html)
        except Exception as e:  # noqa: BLE001 — the job still runs, without this message
            print(f"shortlist-bot: job {job_id} not announced ({redact_secrets(e)})", file=sys.stderr)
        self._announced.append((job_id, status))
        with contextlib.suppress(sqlite3.Error):        # the runner tries again
            self._open_waiting()
        self._wake.set()

    def _open_waiting(self) -> None:
        """Let the announced jobs run."""
        for item in list(self._announced):
            self.store.ready(*item)
            with contextlib.suppress(ValueError):       # the other thread removed it
                self._announced.remove(item)

    # --- the job runner: one child process at a time ---
    @staticmethod
    def _mark(job_id: int) -> dict[str, str]:
        """An environment variable that each process of a job inherits, so _kill_job can find it."""
        return {"SHORTLIST_BOT_JOB": f"{os.getpid()}-{job_id}"}

    def _spawn_child(self, job_id: int) -> "subprocess.Popen":
        return subprocess.Popen([sys.executable, "-m", "shortlist.bot.job", str(job_id),
                                 "--config", str(self.config_path)],
                                env={**os.environ, **self._mark(job_id)}, start_new_session=True)

    def _runner(self) -> None:
        job, checked = None, float("-inf")
        while not self._stop.is_set():
            try:
                if job is not None:             # it ended, or its process did not start
                    self._settle(job)
                    job = None
                self._open_waiting()
                if time.monotonic() - checked > _CHECK_S:
                    checked = time.monotonic()
                    self._send_unsent()
                    self._send_reminders(utc_today())
                    self._send_health_alerts()
                    self._start_due_ideas(datetime.now(timezone.utc))
                job = self.store.take()
                if job is not None:
                    self._run_child(job)
                    continue
            except Exception as e:  # noqa: BLE001 — the runner must not die
                print(f"shortlist-bot: job runner ({redact_secrets(e)})", file=sys.stderr)
                self._stop.wait(_ERROR_WAIT_S)
            self._wake.wait(1.0)
            self._wake.clear()

    def _run_child(self, job: Job) -> None:
        proc, end = self._spawn(job.id), time.monotonic() + _JOB_LIMIT_S
        with contextlib.suppress(sqlite3.Error):        # only display: the child must go on
            self._show_line()
        while proc.poll() is None:
            if self._stop.wait(0.2) or time.monotonic() > end:
                proc.kill()
                self._kill_job(job.id)
                proc.wait(5)

    def _kill_job(self, job_id: int) -> None:
        """Kill all processes of a job. A process group is not enough: claude has its own session."""
        mark = "=".join(*self._mark(job_id).items()).encode()
        for environ in Path("/proc").glob("[0-9]*/environ"):
            with contextlib.suppress(OSError):          # it ended, or it is not ours
                if mark in environ.read_bytes().split(b"\0"):
                    os.kill(int(environ.parent.name), signal.SIGKILL)

    def _settle(self, job: Job) -> None:
        """After the end of the child: run the job again when it did not finish."""
        self._kill_job(job.id)
        if self.store.retry(job.id) is False:
            with contextlib.suppress(sqlite3.Error):    # the child can have a newer status message
                job = self.store.get(job.id) or job
            self._tell_failed(job)

    def _tell_failed(self, job: Job) -> None:
        with self._in_chat(job.chat):
            self._deliver_answer(job, job.status_id,
                                 self._failed(job.name, job.tickers))

    def _waiting(self, job: Job, before: int) -> chat.ChatMessage | None:
        """What a job waits for. None when it can run now, and for a search for ideas."""
        if job.name not in _JOBS:
            return None
        kept = self._kept(job.name, job.tickers)
        until = self.store.paused_until() if job.name == "deep" else None
        if until is not None:
            return chat.paused_message(kept, until)
        return chat.waiting_message(kept, before) if before else None

    def _show_line(self) -> None:
        """Correct the message of each waiting job."""
        for before, job in enumerate(self.store.line()):
            if job.state == "queued" and job.status_id is not None and (msg := self._waiting(job, before)):
                with self._in_chat(job.chat):
                    self.notifier.edit_rich(job.status_id, msg.html)

    def _send_unsent(self) -> None:
        for job, answer in self.store.unsent():
            msg = chat.ChatMessage(*json.loads(answer))
            with self._in_chat(job.chat):
                sent = job.id in self._delivered or self._send_answer(job.status_id, msg, held=job.held)
            if sent:
                self._delivered.add(job.id)     # when the store fails, do not send it again
                self._save(self.store.sent, job.id)

    def _send_reminders(self, today: date) -> None:
        for ticker, day, where in self.store.due(today):
            self.store.reminded(ticker, where)  # first, so that a store error cannot repeat it
            with self._in_chat(where):
                sent = self._reply(chat.reminder_message(ticker, day))
            if not sent:
                self.store.remind(ticker, day, where)

    def _send_health_alerts(self) -> None:
        """Source failures that a command or a daily job recorded (source_health). Never raises."""
        try:
            from .. import alphavantage, source_health
            path = alphavantage.config_block(self.config)["health_path"]
            for msg in source_health.pending_alerts(path=path):
                self.notifier.send_message(msg)
        except Exception as e:  # noqa: BLE001 — an alert must not kill the worker
            print(f"shortlist-bot: health alert failed ({redact_secrets(e)})", file=sys.stderr)

    def _dispatch(self, update: dict) -> None:
        # Poll thread only: validate and save. No blocking send here, or a slow Telegram
        # stalls getUpdates.
        uid, caller = int(update["update_id"]), caller_of(update)
        if caller is None:
            return self._skip(uid)
        where, query = caller.chat if caller.group else "", update.get("callback_query")
        text = str((query or {}).get("data") or "") if query else update["message"].get("text")
        if not isinstance(text, str):
            return self._skip(uid)
        cmd = parse_command(text)
        if caller.group and not query:
            if not text.startswith("/") or cmd.name == "unknown":
                return self._skip(uid)          # people talk to each other here
            if cmd.name == "allow":
                return self._allow(uid, caller) if self._is_owner(caller) else self._skip(uid)
        if not allowed(caller, self._owner_notifier.chat_id, self.store.fact("group") if caller.group else None):
            return self._skip(uid)
        if query:
            threading.Thread(target=self._owner_notifier.answer_callback,
                             args=(str(query.get("id")), *self._tapped(uid, text, caller)), daemon=True).start()
            return None
        ok, notice = self._accept(uid, replace(cmd, chat=where), caller)
        if not ok:
            self._queue.put(Command("say", (), notice, where))
        return None

    def _is_owner(self, caller: Caller) -> bool:
        return caller.user == str(self._owner_notifier.chat_id)

    def _allow(self, uid: int, caller: Caller) -> None:
        """The owner wrote /allow in a group. It replaces the group that was allowed before."""
        self.store.set_fact("group", caller.chat)
        self._skip(uid)
        self._queue.put(Command("say", (), chat.allowed_text(self.user_limits, self.group_limits), caller.chat))

    def _over_limit(self, name: str, new: int, caller: Caller | None) -> str | None:
        """Why this person cannot start `new` more stocks today, or None. The owner has no limit."""
        if caller is None or self._is_owner(caller):
            return None
        used = [(j.user, len(self._kept(j.name, j.tickers))) for j in self.store.today(name)
                if j.user != str(self._owner_notifier.chat_id)]
        mine = sum(n for user, n in used if user == caller.user)
        for who, count, limits in (("You", mine, self.user_limits), ("This group", sum(n for _, n in used), self.group_limits)):
            cap = limits.get(name)
            if cap is not None and count + new > cap:
                return chat.over_limit_text(name, who, count, cap)
        return None

    def _skip(self, uid: int) -> None:
        try:
            self.store.skip(uid)
        except sqlite3.Error as e:      # the worst case is one more look at this update
            print(f"shortlist-bot: offset not saved ({e})", file=sys.stderr)

    def _kept(self, name: str, tickers: tuple[str, ...]) -> list[str]:
        """The tickers of a job that really run: well formed, and within the limit."""
        cap = self.max_deep if name == "deep" else self.max_screen
        return _soft_cap(tuple(partition_format(tickers)[0]), cap)[0]

    def _accept(self, uid: int, cmd: Command, caller: Caller | None = None) -> tuple[bool, str]:
        """Save a job, or pass a quick command to the worker. (accepted, a short notice)."""
        if cmd.name == "ideas" and cmd.chat:
            self._skip(uid)
            return False, "Stock ideas work only in the private chat of the owner."
        if cmd.name not in _JOBS:
            self._skip(uid)
            self._queue.put(cmd)
            return True, "Started"
        kept = self._kept(cmd.name, cmd.tickers)
        names = ", ".join(kept)
        try:
            refusal = None
            line, until = self.store.line(), self.store.paused_until() if cmd.name == "deep" else None
            if kept and any(j.name == cmd.name and set(kept) <= set(self._kept(j.name, j.tickers))
                            for j in line):
                refusal = f"{names}: already in progress. The answer will come in this chat."
            elif sum(cmd.name == "deep" or not j.held or j.state == "running" for j in line) >= _MAX_JOBS:
                refusal = f"Too many requests are waiting. Send /{cmd.name} {names} again later."
            else:
                refusal = self._over_limit(cmd.name, len(kept), caller)
            if refusal is not None:
                self.store.skip(uid)
                return False, refusal
            job_id = self.store.accept(uid, cmd.name, cmd.tickers, cmd.chat, caller.user if caller else "")
        except sqlite3.Error as e:
            print(f"shortlist-bot: job not saved ({e})", file=sys.stderr)
            return False, _UNSAVED
        if job_id is not None:
            self._queue.put(job_id)
        if until is not None:
            return True, f"Saved. Full research is paused until {chat.clock(until)}."
        return True, f"{names} is waiting" if line else "Started"

    def _tapped(self, uid: int, data: str, caller: Caller | None = None) -> tuple[str, bool]:
        """Do what a button asks. Returns a short notice, and True when it must be a pop-up."""
        cmd, reminder = parse_tap(data), parse_reminder(data)
        where = caller.chat if caller and caller.group else ""
        if cmd is not None:
            ok, notice = self._accept(uid, replace(cmd, chat=where), caller)
            return notice, not ok
        if reminder is None:
            self._skip(uid)
            return "This button does not work any more", True
        try:
            self.store.remind(*reminder, where)
        except sqlite3.Error as e:
            print(f"shortlist-bot: reminder not saved ({e})", file=sys.stderr)
            return "The bot could not save this reminder. Try again.", True
        self._skip(uid)
        return f"I will remind you on {reminder[1] + timedelta(days=1)}", False

    def run(self) -> int:
        if not self.notifier.configured():
            print("telegram bot: TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID not set",
                  file=sys.stderr)
            return 1
        if self._client is None:
            # Read timeout MUST exceed the long-poll hold or every poll races to a
            # spurious ReadTimeout. Shutdown latency ≈ one poll cycle (≈ read timeout),
            # so the unit's TimeoutStopSec must exceed poll_timeout + this slack + join.
            self._client = httpx.Client(
                timeout=httpx.Timeout(10.0, read=self.poll_timeout + 10))
        # Messages sent while the bot was off are kept. Only the first start, without a saved
        # offset, drops the backlog.
        try:
            saved = self.store.offset()
            self.notifier.delete_webhook(drop_pending_updates=saved is None)
            self.notifier.set_commands(_COMMANDS)      # a failure is logged; the commands still work
            self.notifier.set_commands(_GROUP_COMMANDS, scope="all_group_chats")
            if saved is None:
                probe = self.notifier.get_updates(offset=-1, timeout=0, client=self._client)
                saved = max((u.get("update_id", -1) for u in probe.updates), default=-1) + 1
                if saved:
                    self.store.skip(saved - 1)
            self._offset = saved
            if self.store.was_damaged:
                self.notifier.send_message(DAMAGED)
            for job in self.store.recover():
                self._tell_failed(job)
        except sqlite3.Error as e:
            return _start_failed(self.notifier, e, self._stop)

        worker = threading.Thread(target=self._worker, daemon=True)
        runner = threading.Thread(target=self._runner, daemon=True)
        worker.start()
        runner.start()
        backoff, polled = 1.0, False
        try:
            while not self._stop.is_set():
                res = self.notifier.get_updates(
                    offset=self._offset, timeout=self.poll_timeout if polled else 0, client=self._client)
                if res.status == 200:
                    backoff = 1.0
                    if not polled:                  # the updater waits for this
                        self._save(self.store.set_fact, "polling", str(os.getpid()))
                        polled = True
                    for u in res.updates:
                        uid = u.get("update_id")
                        if uid is None:           # malformed element: skip, never die
                            continue
                        self._offset = uid + 1    # ACK before dispatch (poison-safe)
                        try:
                            self._dispatch(u)
                        except Exception as e:    # noqa: BLE001 — loop must never die
                            print(f"bot dispatch error: {redact_secrets(str(e))}",
                                  file=sys.stderr)
                elif res.status == 409:
                    if not self._conflict_alerted:   # alert ONCE per process (no flap-spam)
                        self.notifier.send_message(
                            "⚠️ another poller is active on this bot token — "
                            "commands may be dropped.")
                        self._conflict_alerted = True
                    self._stop.wait(min(backoff, 30.0))
                    backoff = min(backoff * 2, 30.0)
                else:  # transport error (status 0) or other non-200
                    self._stop.wait(min(backoff, 30.0))
                    backoff = min(backoff * 2, 30.0)
        finally:
            self._stop.set()
            self._wake.set()
            self._queue.put(None)
            worker.join(timeout=5.0)
            runner.join(timeout=8.0)   # it kills the child; the job runs again at the next start
            self._client.close()
        return 0


_DEFAULT_CONFIG = Path(__file__).parent.parent.parent.parent / "config.yaml"


def load_bot_config(path: "str | Path") -> dict | None:
    """The setup that the bot and its child process share. None after a config error."""
    load_env()
    try:
        config = load_config(path)
    except ConfigError as e:
        print(f"shortlist-bot: {e}", file=sys.stderr)
        return None
    from ..cache import configure_from_config
    configure_from_config(config)
    return config


def _start_failed(notifier, error: Exception, stop: threading.Event) -> int:
    """Tell the user, then wait: systemd starts the bot again at once, and each start sends this."""
    print(f"shortlist-bot: start failed ({error})", file=sys.stderr)
    notifier.send_message(f"⚠️ The bot cannot read or write its saved requests ({error}). "
                          "It tries again in 15 minutes.")
    stop.wait(_START_RETRY_S)
    return 1


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="shortlist-bot",
        description="Interactive Telegram bot — /screen and /deep on demand.")
    ap.add_argument("--config", default=str(_DEFAULT_CONFIG))
    args = ap.parse_args(argv)

    config = load_bot_config(args.config)
    if config is None:
        return 2

    from .notify import TelegramNotifier
    notifier = TelegramNotifier()
    try:
        bot = TelegramBot(notifier, config, config_path=args.config)
    except sqlite3.Error as e:
        return _start_failed(notifier, e, threading.Event())

    # SIGTERM (systemd stop/restart) -> set the stop Event so the loop + worker
    # wind down; the running job starts again at the next start.
    signal.signal(signal.SIGTERM, lambda *_a: bot._stop.set())
    try:
        return bot.run()
    except KeyboardInterrupt:        # SIGINT (Ctrl-C in foreground)
        bot._stop.set()
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
