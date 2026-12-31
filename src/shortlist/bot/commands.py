"""The commands of the Telegram bot. An entry in `COMMANDS` is the only place that says what a command does,
where it works and who can use it. The help, the menu, the permission check and the start of a command read it."""
from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

from ..validation import valid_format

if TYPE_CHECKING:
    from .telegram import TelegramBot

PRIVATE, GROUP = "private", "group"
EVERYWHERE = (PRIVATE, GROUP)
_SPLIT = re.compile(r"[,\s]+")


@dataclass(frozen=True)
class Context:
    """Where a command comes from, and if the owner sent it."""
    place: str
    owner: bool


@dataclass(frozen=True)
class Command:
    """One request."""
    name: str                  # of a Spec, "choose" (a bare ticker), "say" (a text to send) or "unknown"
    tickers: tuple[str, ...]
    raw: str
    chat: str = ""             # where the answer goes; "" is the private chat of the owner
    from_owner: bool = False   # only read for a group: the private chat has no other person

    @property
    def context(self) -> Context:
        return Context(GROUP, self.from_owner) if self.chat else Context(PRIVATE, True)


@dataclass(frozen=True)
class Spec:
    name: str
    places: tuple[str, ...]    # no default: the author of a command must decide if a group can use it
    menu: str                  # the short text in the command menu of Telegram
    help: str                  # the text in /help
    run: Callable[["TelegramBot", Command], None]
    example: str = ""          # the words after the command in /help
    owner_only: bool = False
    aliases: tuple[str, ...] = ()
    tap: str = ""              # the letter in the data of a button: "<letter>:<TICKER>"
    job: bool = False          # saved, and run in a child process

    @property
    def usage(self) -> str:
        return f"/{self.name} {self.example}".rstrip()

    def refusal(self, ctx: Context) -> str | None:
        """Why this command does not work in `ctx`, or None when it works."""
        if ctx.place not in self.places:
            where = "the private chat of the owner" if self.places == (PRIVATE,) else "a group"
            return f"/{self.name} works only in {where}."
        if self.owner_only and not ctx.owner:
            return f"Only the owner of this bot can use /{self.name}."
        return None


def _ideas(bot: "TelegramBot", cmd: Command) -> None:
    if bot._job is not None:            # the search itself, in the child process
        bot._find_ideas()
    else:
        bot._do_ideas(cmd.tickers)


# In the order of /help and of the menu.
COMMANDS = (
    Spec("deep", EVERYWHERE, "Full research on 1 to 3 stocks: /deep NKE",
         "full research: the call, the reasons and the full report (several minutes)",
         lambda bot, cmd: bot._do_deep(cmd.tickers), example="NKE", tap="d", job=True),
    Spec("screen", EVERYWHERE, "Quick score in seconds: /screen NKE, LULU", "quick score in seconds",
         lambda bot, cmd: bot._do_screen(cmd.tickers), example="NKE, LULU", tap="s", job=True),
    Spec("ideas", (PRIVATE,), "Stock ideas on a schedule: on, off, how often", "send me stocks worth a look, on a schedule",
         _ideas, owner_only=True, tap="i"),
    Spec("market", EVERYWHERE, "Interest rates, prices, oil and more: what changed", "the economy in 12 numbers, and what they mean",
         lambda bot, cmd: bot._do_market()),
    Spec("recent", EVERYWHERE, "Open a saved report again", "open a saved report again",
         lambda bot, cmd: bot._do_recent(cmd.tickers), tap="r"),
    Spec("status", EVERYWHERE, "What the bot does now, and its limits", "what the bot does now, and its limits",
         lambda bot, cmd: bot._do_status()),
    Spec("explain", EVERYWHERE, "What a term means: /explain 13d", "what a term in these reports means",
         lambda bot, cmd: bot._do_explain(explain_term(cmd.raw)), example="13d"),
    Spec("allow", (GROUP,), "Let this group use the bot", "let this group use the bot",
         lambda bot, cmd: bot._do_allow(cmd.chat), owner_only=True),
    Spec("help", EVERYWHERE, "How to use this bot", "this message",
         lambda bot, cmd: bot._do_help(cmd.context), aliases=("start",)),
)
BY_NAME = {s.name: s for s in COMMANDS}
JOBS = tuple(s.name for s in COMMANDS if s.job)
TAPS = {s.tap: s.name for s in COMMANDS if s.tap}
_WORDS = {word: s.name for s in COMMANDS for word in (s.name, *s.aliases)}
# {Telegram BotCommandScope: who sees that menu}. All members of a group see the same one.
MENUS = {"default": Context(PRIVATE, True), "all_group_chats": Context(GROUP, False)}
_INTRO = {PRIVATE: "Shortlist bot. Send a ticker, for example NKE, and tap a button.",
          GROUP: "Shortlist bot. Start each message with a command."}      # there the bot sees nothing else


def available(ctx: Context) -> list[Spec]:
    return [s for s in COMMANDS if s.refusal(ctx) is None]


def help_text(ctx: Context) -> str:
    return "\n".join([_INTRO[ctx.place], "", *(f"{s.usage} — {s.help}" for s in available(ctx))])


def menu(ctx: Context) -> list[tuple[str, str]]:
    return [(s.name, s.menu) for s in available(ctx)]


def refusal(cmd: Command) -> str | None:
    """Why this request is not permitted, or None."""
    spec = BY_NAME.get(cmd.name)
    return spec.refusal(cmd.context) if spec else None


def _tickers(rest: str) -> tuple[str, ...]:
    return tuple(dict.fromkeys(t.upper() for t in _SPLIT.split(rest) if t))


def parse_command(text: str) -> Command:
    parts = text.strip().split(maxsplit=1)
    if not parts:
        return Command("unknown", (), text)
    head = parts[0].lower().lstrip("/").split("@", 1)[0]   # strip leading / and @botname
    name = _WORDS.get(head, "unknown")
    rest = parts[1] if len(parts) > 1 else ""
    if name == "unknown" and not rest and valid_format(parts[0].upper()):
        return Command("choose", (parts[0].upper(),), text)
    return Command(name, _tickers(rest), text)


def explain_term(raw: str) -> str:
    """The /explain argument, verbatim: `Command.tickers` upper-cases and dedups, and a
    glossary term is case- and space-bearing."""
    parts = raw.strip().split(maxsplit=1)
    return parts[1].strip() if len(parts) > 1 else ""


def parse_tap(data: str) -> Command | None:
    """The command behind a button, or None. A client can send any data, so check it again."""
    kind, _, ticker = data.partition(":")
    name = TAPS.get(kind)
    return Command(name, (ticker,), data) if name and valid_format(ticker) else None
