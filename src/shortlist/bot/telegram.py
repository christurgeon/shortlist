"""Interactive Telegram bot (long-poll side).

The poll loop validates the allowlist, advances the offset, and enqueues commands;
a single worker thread runs the existing run_harness -> build_report -> deliver chain.
"""
from __future__ import annotations

import argparse
import os
import queue
import re
import signal
import sys
import threading
from dataclasses import dataclass
from pathlib import Path

import httpx

from .._util import utc_today
from ..config import ConfigError, load_config
from ..env import load_env, redact_secrets
from ..validation import no_data, partition_format, valid_format
from . import chat, saved_reports

# The command menu, in the order that Telegram shows it.
_COMMANDS = [
    ("deep", "Full research on 1 to 3 stocks: /deep NKE"),
    ("screen", "Quick score in seconds: /screen NKE, LULU"),
    ("recent", "Open a saved report again"),
    ("explain", "What a term means: /explain 13d"),
    ("help", "How to use this bot"),
]
_KNOWN = {name for name, _ in _COMMANDS} | {"start"}
_TAPS = {"s": "screen", "d": "deep", "r": "recent"}     # callback data is "<letter>:<TICKER>"
_SPLIT = re.compile(r"[,\s]+")


@dataclass(frozen=True)
class Command:
    name: str                  # one of _KNOWN, "choose" (a bare ticker) or "unknown"
    tickers: tuple[str, ...]
    raw: str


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


def allowed_message(update: dict, chat_id: str | None) -> str | None:
    """Return the message text iff this update is a private text message from the
    allowlisted chat_id; otherwise None (caller silently ignores). Defends against
    edited_message / channel posts / non-text / group chats."""
    if not chat_id:
        return None
    msg = update.get("message")
    if not isinstance(msg, dict):
        return None
    text = msg.get("text")
    chat = msg.get("chat") or {}
    if not isinstance(text, str):
        return None
    if chat.get("type") != "private":
        return None
    if str(chat.get("id")) != str(chat_id):
        return None
    return text


def allowed_tap(update: dict, chat_id: str | None) -> tuple[str, str] | None:
    """(query id, callback data) of a button tap that passes the allowlist of
    `allowed_message`; otherwise None."""
    query = update.get("callback_query")
    if not chat_id or not isinstance(query, dict):
        return None
    where = (query.get("message") or {}).get("chat") or {}
    who = (query.get("from") or {}).get("id")
    if where.get("type") != "private" or {str(where.get("id")), str(who)} != {str(chat_id)}:
        return None
    return str(query.get("id")), str(query.get("data") or "")


def parse_tap(data: str) -> Command | None:
    """The command behind a button, or None. A client can send any data, so check it again."""
    kind, _, ticker = data.partition(":")
    name = _TAPS.get(kind)
    return Command(name, (ticker,), data) if name and valid_format(ticker) else None


_HELP = (
    "Shortlist bot. Send a ticker, for example NKE, and tap a button.\n\n"
    "/deep NKE — full research: the call, the reasons and the full report (several minutes)\n"
    "/screen NKE, LULU — quick score in seconds\n"
    "/recent — open a saved report again\n"
    "/explain 13d — what a term in these reports means\n"
    "/help — this message"
)


def _plain(msg: chat.ChatMessage) -> str:
    """The text for a refused rich message, with a typed command for each lost button."""
    lost = [f"/{_TAPS[data[0]]} {data[2:]}" for row in msg.buttons for _, data in row]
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
                 research_fn=None, deliver_fn=None, names_fn=None, client=None):
        self.notifier = notifier
        self.config = config
        self.bot_cfg = config.get("bot", {})
        self.poll_timeout = int(self.bot_cfg.get("poll_timeout_s", 25))
        self.max_screen = int(self.bot_cfg.get("max_screen", 10))
        self.max_deep = int(self.bot_cfg.get("max_deep", 3))
        self.sources = self.bot_cfg.get(
            "deep_screen_sources", ["yahoo", "fmp", "finnhub", "edgar", "finra"])
        from ..screen import research_chain
        self.deep_sources = research_chain(config.get("harness_sources") or self.sources, config)
        self._screen = screen_fn
        self._report = report_fn
        self._research = research_fn
        self._deliver = deliver_fn
        self._names = names_fn or _company_names
        self.reports_root = (config.get("research") or {}).get("output_root", "research")
        self._status_id: int | None = None      # the message that becomes the answer (worker only)
        self._jobs: list[tuple] = []            # waiting and running, under _jobs_lock
        self._jobs_lock = threading.Lock()
        self._client = client
        self._queue: "queue.Queue" = queue.Queue()
        self._stop = threading.Event()
        self._offset = 0
        self._conflict_alerted = False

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

    # --- shared handler scaffolding ---
    @staticmethod
    def _fetch_macro(config):
        from ..data.macro import fetch_macro
        return fetch_macro(config)

    @staticmethod
    def _partition_present(cards):
        """Split screened cards into (present, missing) by the no_data() predicate."""
        return [c for c in cards if not no_data(c)], [c for c in cards if no_data(c)]

    def _send_dropped_note(self, verb: str, kept: list[str], dropped: int) -> None:
        if dropped:
            self.notifier.send_message(
                f"({verb} first {len(kept)}; {dropped} more not run — re-send them)")

    def _start(self, text: str) -> None:
        msg = chat.status_message(text)
        self._status_id = self.notifier.send_rich(msg.html)
        if self._status_id is None:
            self.notifier.send_message(msg.text)

    def _progress(self, text: str) -> None:
        if self._status_id is not None:
            self.notifier.edit_rich(self._status_id, chat.status_message(text).html)

    def _finish(self, msg: chat.ChatMessage) -> None:
        """Turn the status message into `msg`; send the plain text when that fails."""
        status, self._status_id = self._status_id, None
        if status is None or not self.notifier.edit_rich(status, msg.html, msg.buttons):
            self.notifier.send_message(_plain(msg))

    def _reply(self, msg: chat.ChatMessage) -> None:
        if self.notifier.send_rich(msg.html, msg.buttons) is None:
            self.notifier.send_message(_plain(msg))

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
        elif cmd.name == "recent":
            self._do_recent(cmd.tickers)
        elif cmd.name == "explain":
            self._do_explain(explain_term(cmd.raw))
        elif cmd.name in ("help", "start"):
            self.notifier.send_message(_HELP)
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
        macro = self._fetch_macro(self.config)
        cards = self._screen_fn()(kept, self.sources, self.config, macro=macro)
        present, missing = self._partition_present(cards)
        if present:
            art = self._report_fn()(present, utc_today(), assessments={}, macro=macro)
            self._finish(chat.screen_message(art.vm))
            self._send_report(art, [c.ticker for c in present])
        if missing:
            self._send_missing(missing, alone=not present)
        self._send_dropped_note("screened", kept, dropped)
        if fmt_note:
            self.notifier.send_message(fmt_note)

    def _do_deep(self, tickers: tuple[str, ...]) -> None:
        good, fmt_note = self._format_filter(tickers, "Usage: /deep TSLA")
        if good is None:
            return
        kept, dropped = _soft_cap(tuple(good), self.max_deep)
        names = ", ".join(kept)
        self._start(f"Researching {names}: getting the data…")
        macro = self._fetch_macro(self.config)
        cards = self._screen_fn()(kept, self.deep_sources, self.config, macro=macro)
        present, missing = self._partition_present(cards)
        if present:
            self._progress(f"Researching {names}: reading the filings. This can take several minutes…")
            _briefs, assessments, _researched, note, skipped = self._research_fn()(
                present, self.config, self.bot_cfg,
                require_passed=False, top_n=len(present), macro=macro)
            art = self._report_fn()(present, utc_today(), assessments=assessments, macro=macro,
                                    notes=[note] if note else None)
            self._save_report(art.html, list(assessments))
            try:
                self._finish(chat.deep_message(art.vm, skipped, note))
            finally:                        # the paid research reaches the user in each case
                self._send_report(art, [c.ticker for c in present])
        if missing:
            self._send_missing(missing, alone=not present)
        self._send_dropped_note("researched", kept, dropped)
        if fmt_note:
            self.notifier.send_message(fmt_note)

    def _send_missing(self, missing, *, alone: bool) -> None:
        note = _no_data_note(missing)
        if alone:
            self._finish(chat.status_message(note))
        else:
            self.notifier.send_message(note)

    def _do_choose(self, ticker: str) -> None:
        names = self._names()
        name = names.get(ticker.replace(".", "-"))      # the SEC writes BRK-B
        self._reply(chat.choice_message(ticker, name, (name is not None) if names else None))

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
            self._finish_error(f"⚠️ command failed: {redact_secrets(str(e))}")

    def _finish_error(self, text: str) -> None:
        if self._status_id is None:
            self.notifier.send_message(text)
        else:
            self._finish(chat.status_message(text))

    def _enqueue(self, cmd: Command) -> None:
        with self._jobs_lock:
            self._jobs.append((cmd.name, cmd.tickers))
        self._queue.put(cmd)

    def _worker(self) -> None:
        # Drains to the None sentinel ONLY, never short-circuiting on _stop, so commands
        # already queued at shutdown still run (run() enqueues None last, FIFO).
        while True:
            try:
                cmd = self._queue.get(timeout=0.5)
            except queue.Empty:
                continue
            if cmd is None:
                self._queue.task_done()
                break
            try:
                self._handle_safely(cmd)
                self._send_health_alerts()
            finally:
                with self._jobs_lock:
                    self._jobs.remove((cmd.name, cmd.tickers))
                self._queue.task_done()

    def _send_health_alerts(self) -> None:
        """Vendor-source failures recorded during the command (source_health). Never raises."""
        try:
            from .. import alphavantage, source_health
            path = alphavantage.config_block(self.config)["health_path"]
            for msg in source_health.pending_alerts(path=path):
                self.notifier.send_message(msg)
        except Exception as e:  # noqa: BLE001 — an alert must not kill the worker
            print(f"shortlist-bot: health alert failed ({redact_secrets(e)})", file=sys.stderr)

    def _dispatch(self, update: dict) -> None:
        # Poll thread only: validate and enqueue. No blocking send here, or a slow Telegram
        # stalls getUpdates.
        tap = allowed_tap(update, self.notifier.chat_id)
        if tap is not None:
            threading.Thread(target=self.notifier.answer_callback,
                             args=(tap[0], self._tapped(tap[1])), daemon=True).start()
            return
        text = allowed_message(update, self.notifier.chat_id)
        if text is not None:
            self._enqueue(parse_command(text))

    def _tapped(self, data: str) -> str:
        """Enqueue the job behind a button. Returns the short notice for the user."""
        cmd = parse_tap(data)
        if cmd is None:
            return "This button does not work any more"
        with self._jobs_lock:
            if any(name == cmd.name and set(cmd.tickers) <= set(tickers) for name, tickers in self._jobs):
                return "Already running"
            busy = bool(self._jobs)
        self._enqueue(cmd)
        return "Waiting for the current job" if busy else "Started"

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
        # drop_pending_updates=True clears the server-side backlog in one call; the probe
        # below then just initializes the offset cursor (belt-and-suspenders).
        self.notifier.delete_webhook(drop_pending_updates=True)
        self.notifier.set_commands(_COMMANDS)      # a failure is logged; the commands still work
        probe = self.notifier.get_updates(offset=-1, timeout=0, client=self._client)
        self._offset = max((u.get("update_id", -1) for u in probe.updates), default=-1) + 1

        worker = threading.Thread(target=self._worker, daemon=True)
        worker.start()
        backoff = 1.0
        try:
            while not self._stop.is_set():
                res = self.notifier.get_updates(
                    offset=self._offset, timeout=self.poll_timeout, client=self._client)
                if res.status == 200:
                    backoff = 1.0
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
            self._queue.put(None)
            worker.join(timeout=5.0)   # mid-handler work is abandoned (idempotent; re-type)
            self._client.close()
        return 0


_DEFAULT_CONFIG = Path(__file__).parent.parent.parent.parent / "config.yaml"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="shortlist-bot",
        description="Interactive Telegram bot — /screen and /deep on demand.")
    ap.add_argument("--config", default=str(_DEFAULT_CONFIG))
    args = ap.parse_args(argv)

    load_env()
    try:
        config = load_config(args.config)
    except ConfigError as e:
        print(f"shortlist-bot: {e}", file=sys.stderr)
        return 2

    from ..cache import configure_from_config
    configure_from_config(config)

    from .notify import TelegramNotifier
    bot = TelegramBot(TelegramNotifier(), config)

    # SIGTERM (systemd stop/restart) -> set the stop Event so the loop + worker
    # wind down; an in-flight handler is abandoned (idempotent — re-type it).
    signal.signal(signal.SIGTERM, lambda *_a: bot._stop.set())
    try:
        return bot.run()
    except KeyboardInterrupt:        # SIGINT (Ctrl-C in foreground)
        bot._stop.set()
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
