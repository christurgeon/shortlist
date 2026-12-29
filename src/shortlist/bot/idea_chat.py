"""The chat messages of the idea feed. All text comes from numbers and fixed sentences."""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date

from .._util import is_finite_number
from ..ideas.find import Found, Idea
from ..ideas.state import Schedule
from ..research.news import safe_url
from .chat import ChatMessage, _Heading, _message, _Para, escape
from .report import plain

USAGE = ("/ideas on — send stock ideas on a schedule\n/ideas off — stop\n/ideas daily, /ideas weekly or "
         "/ideas 3 — how often (3 = every 3 days)\n/ideas now — look for ideas now")
MAX_DAYS = 30
_FOOTER = ("Ideas to look at, not buy signals. It is not yet known if these ideas do better than the market. "
           "The score goes from 0 to 100, and higher is better.")
_NONE = "No stock passed all checks this time."
# When no warning exists, a weak score says what to check first. Each score has several parts, so a
# sentence names all of them and says no more than the score does.
_WEAK_BELOW = 40
_WEAK = {"quality": "The numbers for profit and debt are weak.",
         "growth": "The growth of sales, profit or cash was weak in the past years.",
         "value": "The price is high for its cash, its growth or its own past.",
         "momentum": "The price or the profit forecasts were weak in the last months.",
         "moat": "Its profit margin or its return on money was low or not steady over the years."}
_NO_WEAK = "The numbers show no clear weak point. They do not show what is in the reports."
_SCORES = {"quality": "profit and debt", "growth": "growth", "value": "price", "momentum": "recent price change",
           "moat": "advantage over competitors"}
_CADENCE = {"DAILY": 1, "DAY": 1, "EVERY DAY": 1, "WEEKLY": 7, "WEEK": 7, "EVERY WEEK": 7}


@dataclass
class _News:
    headline: str
    day: str
    url: str

    def html(self) -> str:
        text = escape(self.headline)
        link = f'<a href="{escape(self.url).replace(chr(34), "&quot;")}">{text}</a>' if self.url else text
        return f"<p><b>In the news:</b> {link} ({escape(self.day)})</p>"

    def plain(self) -> str:
        return f"In the news: {self.headline} ({self.day}) {self.url}".strip()


def parse_cadence(text: str) -> int | None:
    """The days between two messages, from "DAILY", "3" or "EVERY 3 DAYS"; None for other text."""
    if text in _CADENCE:
        return _CADENCE[text]
    found = re.fullmatch(r"(?:EVERY )?([0-9]{1,2})(?: DAYS?)?", text)
    return int(found[1]) if found and 1 <= int(found[1]) <= MAX_DAYS else None


def _pct(x: float) -> str:
    return f"{x * 100:.0f}%" if abs(x) >= 0.0995 else f"{x * 100:.1f}%"


def _day(iso: str) -> str:
    d = date.fromisoformat(iso)
    return f"{d:%B} {d.day}"


def _size(cap: float) -> str:
    return (f"${cap / 1e12:.1f} trillion" if cap >= 1e12 else f"${cap / 1e9:.1f} billion" if cap >= 1e9
            else f"${cap / 1e6:.0f} million")


def _why_now(idea: Idea) -> str:
    out, x = [], idea.lead
    if x.beat:
        out.append(f"On {_day(x.beat.day)} it reported sales {_pct(x.beat.sales)} and profit per share "
                   f"{_pct(x.beat.eps)} above what analysts expected."
                   + (f" Since then the stock did {_pct(x.since)} better than the market." if x.since and x.since >= 0.005 else ""))
    if x.interest:
        out.append(f"In the last week its Wikipedia page had {x.interest.ratio:.1f} times the expected number of "
                   f"readers (about {x.interest.views:,} a day). Expected is its normal number, corrected for the "
                   "week that all companies had. The number does not say why.")
    return " ".join(out)


def _strengths(card) -> str:
    m, out = card.metrics, []
    no_fit = {a["field"] for a in card.abstentions if a["reason"] == "inapplicable"}   # for example, for a bank

    def has(x, least: float) -> bool:
        return is_finite_number(x) and x >= least
    if has(m.revenue_cagr, 0.08):
        out.append(f"sales grew about {_pct(m.revenue_cagr)} a year in the past years")
    if "roic" not in no_fit and has(m.roic, 0.12):
        out.append(f"it earns about {_pct(m.roic)} a year on the money in the business")
    if "fcf_yield" not in no_fit and has(m.fcf_yield, 0.05):
        out.append(f"each year it makes cash worth {_pct(m.fcf_yield)} of its price")
    if ("debt_to_equity" not in no_fit and is_finite_number(m.net_debt_to_ebitda)
            and m.net_debt_to_ebitda < 0):
        out.append("it has more cash than debt")
    pe = m.trailing_pe()
    if has(pe, 0.01) and has(m.pe_median_5y, 0.01) and pe <= 0.8 * m.pe_median_5y:
        out.append(f"the price for $1 of profit is ${pe:.0f}, and its middle value of 5 years is ${m.pe_median_5y:.0f}")
    text = "; ".join(out[:3]) or "no single number stands out, but no hard filter stopped it"
    return f"{text[0].upper()}{text[1:]}. Score: {card.composite:.0f} of 100."


def _check_first(card) -> str:
    no_fit = {a["field"] for a in card.abstentions if a["reason"] == "inapplicable"}
    missing = [text for k, text in _SCORES.items() if getattr(card, k) is None and k not in no_fit]
    out = [_warning(card, complete=not missing)]
    if missing:
        out.append(f"No score, because data is missing: {', '.join(missing)}.")
    if card.thin:
        out.append("The total score uses little data.")
    return " ".join(x for x in out if x)


def _warning(card, complete: bool) -> str:
    flags = [plain.code_label(f) for f in card.flags
             if f == "social_hype" or f not in plain.NEUTRAL_FLAGS | {"recent_8k"}]
    if flags:
        return "; ".join(flags[:2]) + "."
    weak = {k: v for k in _WEAK if (v := getattr(card, k)) is not None and v < _WEAK_BELOW}
    return _WEAK[min(weak, key=weak.__getitem__)] if weak else _NO_WEAK if complete else ""


def ideas_message(found: Found, schedule: Schedule, today: date) -> ChatMessage:
    n = len(found.ideas)
    blocks: list = [_Heading(f"{n} stock {'idea' if n == 1 else 'ideas'}" if n else "Stock ideas")]
    if not n:
        blocks.append(_Para(_NONE))
    for i, idea in enumerate(found.ideas, 1):
        m = idea.card.metrics
        facts = [_size(m.market_cap)] + ([f"${m.price:,.2f} a share"] if is_finite_number(m.price) else [])
        blocks += [_Para(" · ".join([*facts, idea.lead.industry] if idea.lead.industry else facts),
                         label=f"{i}. {m.name or idea.card.ticker} ({idea.card.ticker})"),
                   _Para(_why_now(idea), label="Why now:"),
                   _Para(_strengths(idea.card), label="For it:"),
                   _Para(_check_first(idea.card), label="Check first:")]
        if idea.news is not None:
            blocks.append(_News(idea.news.headline, _day(idea.news.date), safe_url(idea.news.url)))
    if found.gaps:
        blocks.append(_Para(f"I could not check: {'; '.join(found.gaps)}."))
    if schedule.on:
        blocks.append(_Para(f"Next ideas: {_day(schedule.next_day(today).isoformat())}. /ideas off stops them.",
                            muted=True))
    blocks.append(_Para(_FOOTER, muted=True))
    return _message(blocks, [[(f"Full research: {x.card.ticker}", f"d:{x.card.ticker}")] for x in found.ideas])


def cadence(days: int) -> str:
    return "every day" if days == 1 else "every week" if days == 7 else f"every {days} days"


def status_message(schedule: Schedule, hour_utc: int, today: date, note: str = "") -> ChatMessage:
    on = f"Stock ideas are on: {cadence(schedule.every_days)}, soon after {hour_utc:02d}:00 UTC."
    text = (f"{on} Next: {_day(schedule.next_day(today).isoformat())}." if schedule.on else "Stock ideas are off.")
    first = ("Turn off", "i:OFF") if schedule.on else ("Turn on", "i:ON")
    return _message([_Para(f"{note} {text}".strip()), _Para(USAGE)], [[first, ("Look for ideas now", "i:NOW")]])


def failed_message() -> ChatMessage:
    return _message([_Para("I could not look for stock ideas. This is often a data service that does not answer.")],
                    [[("Try again", "i:NOW")]])
