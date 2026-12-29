"""The /market message: the saved economic numbers, their dates and how they changed. Fixed text
only. The sources of each research sentence are in docs/audits/2026-12-29-market-page-sources.md."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import NamedTuple, Optional

from ..world import changes, readers, store
from .chat import ChatMessage, _Heading, _message, _Para, _Table, escape

_MISSING = "no data"


class _Row(NamedTuple):
    key: str                # of readers.Series
    name: str
    form: str               # of the value now
    percent: bool           # a change in percent of the old value, or a plain difference
    what: str
    up: str
    down: str
    scale: float = 1.0
    monthly: bool = False   # the period is a whole month


_GROUPS: tuple[tuple[str, tuple[_Row, ...]], ...] = (
    ("Interest rates", (
        _Row("treasury_10y", "10-year government bond", "{:.2f}%", False,
             "The yearly interest that the US government pays to borrow for 10 years. Home loans and company loans follow it.",
             "Loans cost more, and safe bonds compete with stocks. This is usually hardest on home builders, companies "
             "with much debt, and stocks whose profits are far in the future.",
             "Loans cost less, which usually helps the same companies. But it can also fall because people expect a weak economy."),
        _Row("treasury_3m", "3-month government bond", "{:.2f}%", False,
             "The interest on very short government loans. It stays close to the rate that the central bank sets.",
             "Debt with a variable rate costs more. Research: stocks usually fall on the day of a surprise increase. "
             "An increase that people expected does little.",
             "Research: a surprise cut of 0.25 by the central bank came with a rise of about 1% in stocks."),
        _Row("real_10y", "10-year, after inflation", "{:.2f}%", False,
             "What a safe 10-year bond pays above the expected price increases.",
             "Safe money earns more, so expensive stocks are harder to justify.",
             "Safe money earns less, so investors often pay more for stocks."),
    )),
    ("Jobs and prices", (
        _Row("unemployment", "Unemployment", "{:.1f}%", False,
             "The part of the people who want work and have none.",
             "People spend less, and lenders lose more. Research: in a growing economy, stocks often rose on this news, "
             "because people expected lower interest rates. In a shrinking economy, stocks fell.",
             "People have money to spend. But in a growing economy, it can also keep interest rates high.", monthly=True),
        _Row("hourly_pay", "Hourly pay", "${:.2f}", True,
             "The average pay for one hour of work at US companies.",
             "Customers have more to spend, but companies with many workers, such as restaurants and shops, have higher costs.",
             "Costs grow less for those companies, but customers have less to spend.", monthly=True),
        _Row("core_prices", "Consumer prices", "{:.1f}", True,
             "What people pay for goods and services, without food and energy. The prices of 1982 to 1984 are 100, so "
             "look at the change. The central bank wants prices to rise about 2% a year.",
             "Research: stocks usually lose when these prices rise more than expected, because costs and interest rates go up.",
             "A slower rise gives the central bank room to cut interest rates, which usually helps stocks.", monthly=True),
        _Row("input_prices", "Factory input prices", "{:.1f}", True,
             "What companies pay for processed materials, such as metal parts and chemicals. The prices of 1982 are 100, "
             "so look at the change.",
             "Manufacturers earn less, unless they can raise their own prices.",
             "Manufacturers can earn more. But it can also mean that demand is weak.", monthly=True),
    )),
    ("Markets", (
        _Row("oil", "Oil, a barrel", "${:.2f}", True,
             "The price of US crude oil.",
             "It helps oil producers and hurts airlines and trucking. Research: the reason matters. Stocks often rise too when "
             "a strong world economy lifts the price, and fall when people fear a shortage.",
             "It helps airlines, trucking and drivers, and hurts oil producers. It can also mean a weak world economy."),
        _Row("dollar", "US dollar index", "{:.1f}", True,
             "The value of the dollar against the money of other countries. The value of 2006 is 100.",
             "Sales in other countries are worth less in dollars, and imports cost less. Research: stocks of companies with "
             "many foreign sales did worse at first in one strong rise, but later recovered.",
             "Foreign sales are worth more in dollars, and imports cost more."),
        _Row("credit_stress", "Credit stress", "{:.2f}", False,
             "How hard it is for companies to borrow. 0 is normal, and below 0 is calm.",
             "Weak companies with debt due soon have the most risk. Research: in similar measures, an unexpected rise came "
             "before a weaker economy and lower prices of investments.",
             "Lenders are calm, and weak companies can borrow more easily."),
        _Row("equity_premium", "Extra return from stocks", "{:.2f}%", False,
             "An estimate of how much more per year investors expect from stocks than from safe government bonds.",
             "Stocks are cheaper compared with bonds, often because investors are afraid.",
             "Stocks are more expensive compared with bonds, so there is less reward for the risk.",
             scale=100, monthly=True),
        _Row("news_tone", "Tone of economic news", "{:.2f}", False,
             "How positive the economic articles in US newspapers are. Above 0 is positive.",
             "Research: people then usually spend more, and the economy grows more.",
             "Research: people then usually spend less, and the economy grows less."),
    )),
)
_READ = ("Each change compares with the value one month or one year earlier. A change without % is a plain difference: "
         "from 4.0% to 4.5% is +0.5.")
_LIMIT = ("For context only. These numbers do not change any score or call. Research also shows that most numbers of this "
          "kind did not predict the stock market well.")
_SOURCES = ("Sources: US Treasury, Bureau of Labor Statistics, Energy Information Administration, Federal Reserve, Office "
            "of Financial Research, San Francisco Fed, Aswath Damodaran.")


@dataclass
class _Guide:
    title: str
    rows: tuple[_Row, ...]

    def html(self) -> str:
        return f"<details><summary>{escape(self.title)}</summary>" + "".join(
            f"<p><b>{escape(r.name)}:</b> {escape(r.what)}</p><ul><li><b>Up:</b> {escape(r.up)}</li>"
            f"<li><b>Down:</b> {escape(r.down)}</li></ul>" for r in self.rows) + "</details>"

    def plain(self) -> str:
        return "\n".join([self.title, *(f"• {r.name}: {r.what}\n  Up: {r.up}\n  Down: {r.down}" for r in self.rows)])


def _change(row: _Row, now: float, old: Optional[float]) -> str:
    if old is None or (row.percent and old <= 0):       # oil was below zero in April 2020
        return _MISSING
    if row.percent:
        text = f"{(now / old - 1) * 100:+.1f}%"
    else:
        text = f"{(now - old) * row.scale:+.{1 if row.form == '{:.1f}%' else 2}f}"
    return text if any(c in "123456789" for c in text) else text[1:]        # 0.00, not +0.00 or -0.00


def _cells(row: _Row, root: str, today: date, max_age_days: int) -> tuple[str, ...]:
    r = changes.latest(store.load(root, row.key))
    if r is None:
        return row.name, _MISSING, "–", "–", "–"
    day = f"{r.period:%b}" if row.monthly else f"{r.period.day} {r.period:%b}"
    old = " (OLD)" if (today - r.period).days > max_age_days else ""
    return (row.name, row.form.format(r.now * row.scale), _change(row, r.now, r.month_ago),
            _change(row, r.now, r.year_ago), day + old)


def market_message(root: str, today: date) -> ChatMessage:
    """The /market answer from the files in `root`. It reads no network."""
    ages = {s.key: s.max_age_days for source in readers.SOURCES for s in source.series}
    blocks: list = [_Heading("Market page")]
    for title, rows in _GROUPS:
        blocks += [_Para("", label=title),
                   _Table([_cells(r, root, today, ages[r.key]) for r in rows],
                          head=("", "Now", "1 month", "1 year", "Date")),
                   _Guide(f"What it means: {title.lower()}", rows)]
    return _message([*blocks, _Para(_READ), _Para(_LIMIT, muted=True), _Para(_SOURCES, muted=True)])
