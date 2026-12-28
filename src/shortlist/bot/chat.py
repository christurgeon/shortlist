"""Chat messages of the bot. Each message is one list of blocks that renders twice: as
Telegram rich HTML and as the plain text that replaces it when the rich send fails."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from html import escape as _escape

from .._util import is_finite_number, utc_today
from .report import plain
from .report.sections import _VALUE_TEXT
from .report.viewmodel import AssessmentVM, LeaderVM, ReportVM

_HTML_CAP = 32000        # Telegram allows 32768 characters
DISCLAIMER = "Screening only, not advice"
_SCREEN_SCORES = ("quality", "growth", "value", "momentum")

def escape(text: str) -> str:
    return _escape(text, quote=False)       # text nodes only; no value goes into an attribute


Buttons = list[list[tuple[str, str]]]       # rows of (label, callback data)


@dataclass(frozen=True)
class ChatMessage:
    html: str
    text: str
    buttons: Buttons = field(default_factory=list)


@dataclass
class _Heading:
    text: str

    def html(self) -> str:
        return f"<h2>{escape(self.text)}</h2>"

    def plain(self) -> str:
        return self.text


@dataclass
class _Para:
    text: str
    label: str = ""
    muted: bool = False

    def html(self) -> str:
        body = (f"<b>{escape(self.label)}</b> " if self.label else "") + escape(self.text)
        return f"<p><i>{body}</i></p>" if self.muted else f"<p>{body}</p>"

    def plain(self) -> str:
        return f"{self.label} {self.text}".strip()


@dataclass
class _Table:
    rows: list[tuple[str, ...]]
    head: tuple[str, ...] = ()

    def html(self) -> str:
        def row(cells, tag):
            return "<tr>" + "".join(f"<{tag}>{escape(c)}</{tag}>" for c in cells) + "</tr>"
        head = row(self.head, "th") if self.head else ""
        return ("<table bordered striped>" + head + "".join(row(r, "td") for r in self.rows)
                + "</table>")

    def plain(self) -> str:
        if not self.head:
            return "\n".join(": ".join(r) for r in self.rows)
        return "\n".join(f"{r[0]}: " + ", ".join(f"{h} {c}" for h, c in zip(self.head[1:], r[1:], strict=True))
                         for r in self.rows)


@dataclass
class _Fold:
    title: str
    items: list[str] = field(default_factory=list)
    table: _Table | None = None

    def html(self) -> str:
        body = self.table.html() if self.table else (
            "<ul>" + "".join(f"<li>{escape(x)}</li>" for x in self.items) + "</ul>")
        return f"<details><summary>{escape(self.title)}</summary>{body}</details>"

    def plain(self) -> str:
        body = self.table.plain() if self.table else "\n".join(f"• {x}" for x in self.items)
        return f"{self.title}\n{body}"


_Block = _Heading | _Para | _Table | _Fold


_CUT = "More in the report."
_THIN = "This score uses little data"
_MODEL_WRONG = "The model's own call was wrong if"


def _message(blocks: list[_Block], buttons: Buttons | None = None) -> ChatMessage:
    text = "\n\n".join(b.plain() for b in blocks)
    while len(html := "".join(b.html() for b in blocks)) > _HTML_CAP:
        longest = max((b for b in blocks if isinstance(b, _Fold) and b.items and b.items != [_CUT]),
                      key=lambda b: len(b.html()), default=None)
        if longest is None:
            break
        if longest.items[-1] == _CUT:
            longest.items.pop()
        longest.items[-1:] = [_CUT]
    return ChatMessage(html, text, buttons or [])


def _warnings(ld: LeaderVM) -> list[str]:
    """Gates, warning flags and the red flags of the filing, as the report's Warnings card."""
    found = ld.assessment.red_flags if ld.assessment else []
    return ([f"⛔ {plain.code_label(c)}" for c in ld.gates]
            + [plain.code_label(c) for c in ld.flags if c not in plain.NEUTRAL_FLAGS]
            + [_THIN] * ld.thin
            + [f"From the filing: {f.claim}{' (unverified)' if f.status == 'unverified' else ''}"
               for f in found])


def _plain_codes(text: str) -> str:
    """`text` with each gate or flag name as its plain label."""
    return re.sub(r"\b[a-z0-9]+(?:_[a-z0-9]+)+\b",
                  lambda m: f"“{plain.CODE_LABELS[m[0]]}”" if m[0] in plain.CODE_LABELS else m[0], text)


def _notices(ld: LeaderVM, a: AssessmentVM) -> list[str]:
    """What limits the call. Open text: the reader must not need a tap to see it."""
    from ..research.models import stub_sections_note
    lead, out = a.lead, []
    if lead.change.startswith("Changed"):
        out.append(lead.change)
    if lead.plan is not None and lead.stance in ("BUY", "STRONG_BUY"):
        price = ld.metrics.price if is_finite_number(ld.metrics.price) else lead.plan.price
        value = lead.plan.base.value
        if price is not None and value is not None and price > value:
            out.append(plain.PLAN_AGAINST_BUY)
    if lead.decided and a.call_stance and a.call_stance != lead.stance:
        out.append(f"The call from the filings only is {a.call_label}. The two calls differ.")
    if not lead.decided and a.decision is not None:
        out.append(f"{a.decision.text} This is the filings-only call.")
    out += [x for label, xs in lead.more if label == "Gaps" for x in xs]
    if not lead.decided and a.call_decided_without:
        out.append(f"Decided without: {'; '.join(a.call_decided_without)}.")
    if a.stub_sections:
        out.append(stub_sections_note(a.stub_sections))
    return out


def _limit_note(ld: LeaderVM) -> list[str]:
    names = ", ".join(plain.SCORE_NAMES[s] for s in ld.limited)
    return [f"A data service reached its request limit. Missing: {names}."] if names else []


def _numbers(ld: LeaderVM) -> _Fold:
    m = ld.metrics
    rows = [("Total score", f"{ld.composite:.0f} of 100" if ld.scored else "not scored")]

    def add(label: str, value: float | None, fmt: str) -> None:
        if value is None or not is_finite_number(value):
            rows.append((label, "no data"))
            return
        lost = fmt in ("price", "num") and value < 0        # a loss is not a low price for profit
        rows.append((label, plain.NOT_USEFUL if lost else _VALUE_TEXT[fmt](value)))

    add("Price for $1 of yearly profit", m.pe_ttm, "price")
    if m.implied_growth is not None:
        from ..research.reverse_dcf import rate_text
        rate = rate_text(m.implied_growth.rate, decimals=0).replace("-", "−")
        rows.append(("Cash growth that the price needs", f"{rate} a year"))
    cash = "Cash made, as a share of the price"
    if "fcf_yield" in ld.masked:
        rows.append((cash, "does not fit this type of company"))
    else:
        add(cash, m.fcf_yield, "pct")
    add("Years of earnings to repay debt", m.net_debt_to_ebitda, "num")
    return _Fold("The numbers", table=_Table(rows))


def _stock(vm: ReportVM, ld: LeaderVM, skipped: dict[str, str], note: str | None) -> list[_Block]:
    a = ld.assessment
    lead = a.lead if a else None
    price = ld.metrics.price
    facts = [f"${price:,.2f}"] if price is not None and is_finite_number(price) else ["no price"]
    facts.append(vm.session.isoformat())
    warnings = _warnings(ld)
    tail = [_Fold(f"Warnings ({len(warnings)})", warnings)] if warnings else []
    if a is None or lead is None or not lead.stance:
        why = skipped.get(ld.ticker) or note
        text = (f"Research not available: {why}" if why else
                "The research gave no call." + " Read the report." * (a is not None))
        return [_Heading(f"{ld.ticker}: no call"), _Para(" · ".join(facts)), _Para(text),
                *[_Para(x) for x in (_notices(ld, a) if a else []) + _limit_note(ld)], *tail, _numbers(ld)]
    if lead.conviction:
        facts.insert(0, f"{lead.conviction.title()} confidence")
    out: list[_Block] = [_Heading(f"{ld.ticker}: {lead.label}"), _Para(" · ".join(facts)),
                         _Para(_plain_codes(lead.rule) or plain.STANCE_MEANING.get(lead.stance, ""))]
    if lead.exits:
        # After a rule replaced the call, the exits still belong to the model's own call.
        out.append(_Para(lead.exits[0], label=f"{_MODEL_WRONG}:" if lead.rule else "Wrong if:"))
    out += [_Para(x) for x in _notices(ld, a) + _limit_note(ld)]
    own = "The model's own reason: " if lead.rule and lead.reason else ""
    why = [own + lead.reason] if lead.reason else []
    why += [f"{'For' if d == 'supports' else 'Against'}: {text}" for d, text in lead.changes]
    if why:
        out.append(_Fold("Why", why))
    out += tail
    out.append(_numbers(ld))
    watch = list(lead.events) + [f"{_MODEL_WRONG if lead.rule else 'Also wrong if'}: {x}"
                                 for x in lead.exits[1:]]
    if watch:
        out.append(_Fold("What to watch next", watch))
    return out


def deep_message(vm: ReportVM, skipped: dict[str, str], note: str | None,
                 unchanged: dict[str, str] | None = None) -> ChatMessage:
    """The /deep answer. `skipped` and `note` come from `research_phase`; `unchanged` gives the
    time of the research for each stock that needed no new work."""
    called = any(ld.assessment and ld.assessment.lead.stance for ld in vm.leaders)
    blocks: list[_Block] = []
    for ld in vm.leaders:
        blocks += _stock(vm, ld, skipped, None if called else note)
        if when := (unchanged or {}).get(ld.ticker):
            blocks.append(_Para(f"Nothing new since {when}. This is the same research."))
    if called and note:
        blocks.append(_Para(note))
    blocks.append(_Para(DISCLAIMER, muted=True))
    one = len(vm.leaders) == 1
    return _message(blocks, [_deep_buttons(vm, ld, "" if one else f": {ld.ticker}")
                             for ld in vm.leaders])


def _deep_buttons(vm: ReportVM, ld: LeaderVM, suffix: str) -> list[tuple[str, str]]:
    row, days = [(f"Run again{suffix}", f"d:{ld.ticker}")], ld.metrics.earnings_days_to_next
    if days is not None and days >= 0:
        day = vm.session + timedelta(days=days)
        row.append((f"Remind me after earnings{suffix}", f"e:{ld.ticker}:{day}"))
    return row


def screen_message(vm: ReportVM) -> ChatMessage:
    def cell(v: float | None) -> str:
        return "–" if v is None else f"{v:.0f}"
    table = _Table(
        [(ld.ticker, cell(ld.composite if ld.scored else None),
          *(cell(ld.subscores.get(s)) for s in _SCREEN_SCORES)) for ld in vm.leaders],
        head=("Stock", "Score", *(plain.SCORE_NAMES[s] for s in _SCREEN_SCORES)))
    blocks: list[_Block] = [_Heading("Quick score"), table]
    for ld in vm.leaders:
        if warnings := _warnings(ld):
            blocks.append(_Para("; ".join(warnings) + ".", label=f"{ld.ticker}:"))
        blocks += [_Para(x, label=f"{ld.ticker}:") for x in _limit_note(ld)]
    blocks.append(_Para(f"0 to 100, higher is better. {DISCLAIMER}", muted=True))
    return _message(blocks, [[(f"Full research: {ld.ticker}", f"d:{ld.ticker}")]
                             for ld in vm.leaders])


def choice_message(ticker: str, name: str | None, listed: bool | None,
                   saved: str | None = None) -> ChatMessage:
    """The reply to a bare ticker. `listed` is None when the SEC company list is not available;
    `saved` is the day of the newest saved report."""
    if listed is False:
        return _message([_Para(f"I do not find {ticker} in the SEC company list.")],
                        [[("Try a quick score", f"s:{ticker}")]])
    rows = [[("Quick score", f"s:{ticker}"), ("Full research", f"d:{ticker}")]]
    if saved:
        rows.append([(f"Open report of {saved}", f"r:{ticker}")])
    return _message([_Para(f"{name} ({ticker})" if name else ticker)], rows)


def recent_message(items: list[tuple[str, str]]) -> ChatMessage:
    return _message([_Para("Tap a report to open it again.")],
                    [[(f"{ticker} · {day}", f"r:{ticker}")] for ticker, day in items])


def waiting_message(tickers: list[str], before: int) -> ChatMessage:
    count = "1 request is" if before == 1 else f"{before} requests are"
    return status_message(f"Waiting: {', '.join(tickers)}. {count} before it.")


def clock(at: datetime) -> str:
    """`at` as "14:05 UTC", with the day when it is not today."""
    today = at.date() == utc_today()
    return f"{at:%H:%M} UTC" if today else f"{at:%Y-%m-%d %H:%M} UTC"


def allowed_text(user: dict[str, int], group: dict[str, int]) -> str:
    """The reply to /allow in a group."""
    def caps(limits: dict[str, int]) -> str:
        return " and ".join(f"{_WORK[name]} of {n} stocks" for name, n in limits.items() if name in _WORK)
    out = "This group can now use the bot. Send /help for the commands."
    if user:
        out += f" Each person can ask for {caps(user)} each day."
    if group:
        out += f" The group together: {caps(group)}."
    return out


def over_limit_text(name: str, who: str, used: int, cap: int) -> str:
    """At most 200 characters, for a pop-up."""
    return (f"{who} used {used} of {cap} stocks for the {_WORK[name]} today. The count starts again at 00:00 UTC. "
            "/recent shows the saved reports.")


def limit_note(until: datetime) -> str:
    return ("The AI service reached its limit, so a part of this research can be missing. "
            f"Run it again after {clock(until)}.")


def paused_message(tickers: list[str], until: datetime) -> ChatMessage:
    return status_message(f"Waiting: {', '.join(tickers)}. The AI service has reached its limit. Your "
                          f"request is saved. The bot tries again at {clock(until)}.")


_WORK = {"deep": "full research", "screen": "quick score"}


def bot_status_message(line: list[tuple[str, list[str], bool]], until: datetime | None, today: int,
                       no_analyst_data: bool) -> ChatMessage:
    """The /status answer. `line` has (job name, tickers, it runs now) in the order of the work."""
    state = ("Full research is ready." if until is None else
             f"Full research is paused: the AI service has reached its limit. The bot tries again at {clock(until)}.")
    rows = [("Now" if runs else "Waiting", f"{_WORK[name]} of {', '.join(tickers)}" if name in _WORK else "Search for stock ideas")
            for name, tickers, runs in line]
    blocks: list[_Block] = [_Para(state), _Table(rows) if rows else _Para("No request runs or waits.")]
    if no_analyst_data:
        blocks.append(_Para("The data service for analyst estimates and earnings calls has reached its "
                            "limit. New reports do not have these parts until it resets."))
    blocks.append(_Para(f"Full research today: {today}", muted=True))
    return _message(blocks)


def failed_message(name: str, tickers: list[str]) -> ChatMessage:
    return _message([_Para(f"I could not finish /{name} for {', '.join(tickers)}.")],
                    [[(f"Try again: {t}", f"{name[0]}:{t}")] for t in tickers])


def reminder_message(ticker: str, day: date) -> ChatMessage:
    return _message([_Para(f"{ticker}: results were expected about {day}. Check that they are "
                           "out before you start the research again.")], [[("Full research", f"d:{ticker}")]])


def status_message(text: str) -> ChatMessage:
    return _message([_Para(text)])
