"""Report sections. New section = one class + a line in HTML_SECTIONS, TEXT_SECTIONS or both.

The PNG glance is deliberately NOT a section (raster layout does not compose); it reads
the view-model directly in png.py. The HTML keeps each stock together (_Stock) and uses plain
words; the text lists the technical labels (_Fundamentals, _Research).
"""
from __future__ import annotations

import enum
from datetime import timedelta
from typing import Protocol

from ..._util import is_finite_number
from . import plain
from .html import HtmlBuilder
from .theme import (
    FLAG_DESCRIPTIONS,
    GATE_DESCRIPTIONS,
    SUB_LABELS,
    SUBS,
    describe_code,
    rgb_hex,
    score_to_rgb,
    stance_emoji,
    stance_to_rgb,
    text_on,
)
from .viewmodel import MetricsVM, ReportVM


class Detail(enum.Enum):
    GLANCE = "glance"   # terse, for the chunked Telegram text fallback
    FULL = "full"       # complete, for the on-disk .txt


class HtmlSection(Protocol):
    id: str
    title: str       # "" renders the section without a heading
    def applies(self, vm: ReportVM) -> bool: ...
    def render_html(self, vm: ReportVM, h: HtmlBuilder) -> str: ...


class TextSection(Protocol):
    def applies(self, vm: ReportVM) -> bool: ...
    def render_text(self, vm: ReportVM, detail: Detail) -> list[str]: ...


_SI_MIN_DISPLAY = 0.05   # only surface short interest once it's material (FINRA covers
                         # most names at ~1%, which is noise); crowded_short fires at 10%.


def _short_interest_text(mvm: MetricsVM) -> "str | None":
    """Compact FINRA short-interest string, or None when absent / immaterial. Pairs with
    the crowded_short flag: '22.4% / 8.1d ↑' (days-to-cover + rising arrow each optional).
    Note: unsigned, 1-decimal % (deliberately unlike _fmt's signed integer %) — short
    interest is a magnitude, not a +/- signal, and precision matters near the gate."""
    sp = getattr(mvm, "short_pct_outstanding", None)
    if sp is None or sp < _SI_MIN_DISPLAY:
        return None
    parts = [f"{sp * 100:.1f}%"]
    dtc = getattr(mvm, "days_to_cover", None)
    if dtc is not None:
        parts.append(f"{dtc:.1f}d")
    txt = " / ".join(parts)
    if getattr(mvm, "short_interest_rising", None):
        txt += " ↑"
    return txt


def _fmt(v, pct=False, money=False, **_):   # tolerate display-only opts (e.g. `neutral`)
    if v is None:
        return "·"
    if money:
        return f"${v/1e9:.1f}B" if abs(v) >= 1e9 else f"${v/1e6:.0f}M"
    return f"{v*100:+.0f}%" if pct else f"{v:.1f}"


# ---- leaderboard ----
class _Leaderboard:
    id, title = "leaderboard", "Scores side by side"

    def applies(self, vm): return bool(vm.leaders)

    def html_applies(self, vm):
        """One stock has nothing to stand beside; its card shows the same scores."""
        return len(vm.leaders) > 1

    @staticmethod
    def _chip(v, extra=""):
        c = score_to_rgb(v)
        style = f"background:{rgb_hex(c)};color:{rgb_hex(text_on(c))}"
        txt = "·" if v is None else f"{v:.0f}"
        return f'<span class="chip{extra}" style="{style}">{txt}</span>'

    def render_html(self, vm, h):
        rows = []
        for i, ld in enumerate(vm.leaders, 1):
            warned = any(f not in plain.NEUTRAL_FLAGS for f in ld.flags)
            mark = " ⛔" if ld.gates else " ⚠️" if warned else ""
            tik = h.raw("td", h.raw("span", h.esc(ld.ticker + mark), _class="t") +
                        (h.raw("span", h.esc(ld.name), _class="n") if ld.name else ""),
                        _class="tik")
            cells = [h.tag("td", str(i), _class="rk"), tik,
                     h.raw("td", self._chip(ld.composite, " comp"))]
            for s in SUBS:
                cells.append(h.raw("td", self._chip(ld.subscores.get(s))))
            rows.append(h.raw("tr", "".join(cells)))
        cols = (["#", "Ticker", "Total"] + [plain.SCORE_NAMES[s] for s in SUBS])
        head = h.raw("tr", "".join(
            h.tag("th", x, _class=("tik" if c == 1 else "")) for c, x in enumerate(cols)))
        table = h.raw("table", h.raw("thead", head) + h.raw("tbody", "".join(rows)),
                      _class="board")
        # board-wrap hosts a static right-edge fade (no-JS scroll affordance on mobile)
        board = h.raw("div", h.raw("div", table, _class="scroll-x"), _class="board-wrap")
        return board + h.tag("p", "0 to 100, and higher is better. The total ranks the stocks; it is "
                             "not the call. ⛔ breaks a hard rule, ⚠️ has a warning.", _class="muted")

    def render_text(self, vm, detail):
        # Full at both detail levels: the ranked table is the report's spine.
        out = []
        for i, ld in enumerate(vm.leaders, 1):
            gate = f"  ⚠️ {', '.join(ld.gates)}" if ld.gates else ""
            flag = f"  🏷️ {', '.join(ld.flags)}" if ld.flags else ""
            mark = "" if ld.scored else "  (not scored)"
            thin = "  (thin)" if ld.thin else ""
            out.append(f"{i}. {ld.ticker}  {ld.composite:.1f}{gate}{flag}{mark}{thin}")
            subs = " ".join(
                f"{SUB_LABELS[s]}{'·' if ld.subscores.get(s) is None else f'{ld.subscores[s]:.0f}'}"
                for s in SUBS)
            out.append(f"   {subs}")
            if ld.coverage_note:
                out.append(f"   ⊘ {ld.coverage_note}")
        return out


# ---- per-leader fundamentals: FULL text only; the HTML shows plain.GROUPS in _Stock ----
_FUND_ROWS = [("Price", "price", {}), ("Mkt cap", "market_cap", {"money": True}),
              ("PE (ttm)", "pe_ttm", {}), ("PE (last FY)", "pe_last_year", {}),
              ("PE 5y med", "pe_median_5y", {}),
              ("FCF yield", "fcf_yield", {"pct": True}), ("PEG", "peg", {}),
              ("ROE", "roe", {"pct": True}), ("ROIC", "roic", {"pct": True}),
              ("Gross mgn", "gross_margin", {"pct": True}), ("Net mgn", "net_margin", {"pct": True}),
              ("Debt/Eq", "debt_to_equity", {}), ("Rev CAGR", "revenue_cagr", {"pct": True}),
              ("EPS CAGR", "eps_cagr", {"pct": True}), ("vs 200dma", "price_vs_200dma", {"pct": True}),
              ("Rel str 6m", "rel_strength_6m", {"pct": True}),
              ("Volatility", "realized_vol", {"pct": True, "neutral": True}),
              ("Max DD", "max_drawdown", {"pct": True}), ("Target upside", "target_upside", {"pct": True}),
              ("Insider 6m", "insider_net_6m", {"money": True}),
              # Net-debt/EBITDA (the over_leveraged gate's measure; floored >=0 in the VM).
              # Uncolored like the sibling debt_to_equity row (a plain ratio, not a +/- signal).
              ("Net debt/EBITDA", "net_debt_to_ebitda", {})]


def _piotroski_text(mvm: MetricsVM) -> "str | None":
    """'won/legs' Piotroski fraction (e.g. '5/6'), or None when absent."""
    pf = getattr(mvm, "piotroski_f", None)
    if pf is None:
        return None
    return f"{pf}/{getattr(mvm, 'piotroski_f_legs', None) or 6}"


def _revision_text(mvm: MetricsVM) -> "str | None":
    """Compact rating-revision string, or None when there is nothing to show —
    e.g. '-2B / +1H / +0S · 3mo'. Absent without a window, and absent when the
    consensus did not move: a card of zeroes costs a reader attention for no
    information. The /deep prompt line renders the flat case on purpose, because
    a model cannot tell an omitted line from an unchanged consensus."""
    months = getattr(mvm, "rating_months", None)
    if not months:
        return None
    b = getattr(mvm, "rating_buy_delta", None) or 0
    h = getattr(mvm, "rating_hold_delta", None) or 0
    s = getattr(mvm, "rating_sell_delta", None) or 0
    if b == h == s == 0:
        return None
    return f"{b:+d}B / {h:+d}H / {s:+d}S · {months}mo"


def _earnings_text(mvm: MetricsVM) -> "str | None":
    """Compact earnings-execution string, or None when absent: beat consistency,
    avg surprise, and days to the next report — e.g. '4/4 beats · +3.7% · next 18d'.
    avg-surprise and next-report are each included only when present."""
    q = getattr(mvm, "earnings_quarters", None)
    if not q:
        return None
    parts = [f"{getattr(mvm, 'earnings_beats', None) or 0}/{q} beats"]
    avg = getattr(mvm, "earnings_avg_surprise_pct", None)
    if avg is not None:
        parts.append(f"{avg:+.1f}%")
    d = getattr(mvm, "earnings_days_to_next", None)
    if d is not None:
        parts.append(f"next {d}d")
    return " · ".join(parts)


def _signed_pct(x: float) -> str:
    """Whole-percent with a sign, but a value that rounds to zero reads '0%'."""
    r = round(x * 100)
    return f"{r:+d}%" if r else "0%"


def _implied_growth_text(mvm: MetricsVM) -> "str | None":
    """The FCF growth that the price needs beside realized revenue CAGR, or None when
    reverse_dcf abstains — e.g. '+14%/yr FCF for 10 yrs, then 3%, vs +6% past rev CAGR · 10% disc'.
    The discount rate is a config prior, so it always travels with the number."""
    ig = getattr(mvm, "implied_growth", None)
    if ig is None:
        return None
    from ...research.reverse_dcf import pct, rate_text
    t = ig.terms
    txt = (f"{rate_text(ig.rate, decimals=0, sign=True)}/yr FCF for {t.years} yrs, "
           f"then {pct(t.terminal)}")
    cagr = getattr(mvm, "revenue_cagr", None)
    if cagr is not None:
        txt += f", vs {_signed_pct(cagr)} past rev CAGR"
    txt += f" · {pct(t.disc)} disc"
    if ig.latest_rate is not None:
        latest = rate_text(ig.latest_rate, decimals=0, sign=True)
        side = "above" if ig.base.above_base else "below"
        txt += f" · latest FCF {side} base: {latest}/yr on it"
    return txt


def _conditional_metrics(mvm: MetricsVM) -> list[tuple[str, str]]:
    """(label, text) for the metrics shown only when present, in display order."""
    rows = [("Short interest", _short_interest_text(mvm)), ("Piotroski", _piotroski_text(mvm)),
            ("Revision", _revision_text(mvm)), ("Earnings", _earnings_text(mvm)),
            ("Implied growth", _implied_growth_text(mvm))]
    return [(label, text) for label, text in rows if text]


class _Fundamentals:
    def applies(self, vm): return bool(vm.leaders)

    def render_text(self, vm, detail):
        if detail is Detail.GLANCE:
            return []
        out = []
        for ld in vm.leaders:
            out.append(f"-- {ld.ticker} metrics --")
            out += [f"   {label}: {_fmt(getattr(ld.metrics, attr), **opt)}"
                    for label, attr, opt in _FUND_ROWS]
            out += [f"   {label}: {text}" for label, text in _conditional_metrics(ld.metrics)]
        return out


# ---- evidence rendering (shared by the HTML card and the FULL text) ----
# The markdown brief (research/report.py) is the reference wording for these marks.
_MARKS = {"unverified": "unverified", "inference": "no filing quote"}


def _evidence_counts(a) -> str:
    """The brief's evidence caveats, collapsed to one line. Never merge the counts: an
    unverified claim means the model quoted something absent from the filing, or gave no
    necessary quote. Mixing that population with declared inferences destroys the signal."""
    from ...research.models import stub_sections_note
    from ...research.report import inference_note, unverified_note
    parts = []
    if a.stub_sections:
        parts.append(stub_sections_note(a.stub_sections))
    if a.unverified_count:
        parts.append(unverified_note(a.unverified_count))
    if a.inference_count:
        parts.append(inference_note(a.inference_count))
    return " ".join(parts)


def _evidence_html(h, status: str, quote: str, source: str) -> str:
    """A visible mark for the exception only, plus the quote behind a native
    <details>. Marking every item would double the visual weight for no information,
    and `unknown` is a brief that predates verification, not a failure."""
    out = ""
    mark = _MARKS.get(status)
    if mark:
        out += ' <span class="unver">' + h.esc(mark) + "</span>"
    if quote:
        body = h.raw("blockquote", h.esc(quote))
        if source:
            body += h.tag("span", source, _class="src")
        out += h.raw("details", h.tag("summary", "Evidence") + body, _class="ev")
    return out


def _evidence_text(status: str, quote: str, source: str) -> list[str]:
    mark = _MARKS.get(status)
    out = [f"      [{mark}]"] if mark else []
    if quote:
        out.append(f'      “{quote}”' + (f" ({source})" if source else ""))
    return out


def _pill(h, lead) -> str:
    col = stance_to_rgb(lead.stance)
    pill = (f'<span class="pill" style="background:{rgb_hex(col)};'
            f'color:{rgb_hex(text_on(col))}">{h.esc(lead.label)}</span>')
    if lead.conviction:
        pill += h.tag("span", f"{lead.conviction.title()} confidence", _class="conv")
    if lead.rule:
        # An override is not the model's own view; say so by the pill.
        pill += f'<span class="muted">· {"rule" if lead.decided else "gate"} override</span>'
    return pill


def _computed_html(h, heading: str, body: str) -> str:
    """A computed section, folded and word for word as its research module wrote it: plain
    lines, "- " bullets after the intro. Nothing here shortens the caveats."""
    lines = body.split("\n")
    intro = [ln for ln in lines if not ln.startswith("- ")]
    bullets = "".join(h.tag("li", ln[2:]) for ln in lines if ln.startswith("- "))
    return _fold(h, heading, "".join(h.tag("p", ln) for ln in intro)
                 + (h.raw("ul", bullets) if bullets else ""))


def _persistence_html(h, body: str) -> str:
    from ...research.durability import HEADING
    return _computed_html(h, HEADING, body)


def _capital_allocation_text(a) -> str:
    """One line for the chat message; the numbers and their basis are in the report."""
    if a.capital_allocation_computed_shown:
        return "   💵 Capital allocation (computed, not LLM-generated): details are in the report"
    reason = a.capital_allocation_computed
    return "   💵 Capital allocation: " + reason[0].lower() + reason[1:]


def _persistence_text(a) -> str:
    """One line for the chat message. The full section, with its caveats, is in the report: a
    shortened reading here would be the measured claim without what qualifies it."""
    if a.roic_persistence_shown:
        return ("   📏 ROIC persistence (a historical pattern in a ratio, not a forecast): this "
                "company's ROIC is in the top fifth on the study's basis — the history and its "
                "limits are in the report")
    from ...research.durability import _DATA_LIMIT, _SCOPE
    reason = a.roic_persistence.removesuffix(" " + _SCOPE).removesuffix(" " + _DATA_LIMIT)
    return "   📏 ROIC persistence: " + reason[0].lower() + reason[1:]


def _news_html(h, s) -> str:
    """The "Recent news" section. Every value is escaped; the link is only ever an http(s) URL
    (news.from_record drops anything else)."""
    from ...research import news
    parts = [h.tag("b", news.HEADING),
             h.tag("p", news.note(s.as_of, s.covers_from, s.truncated), _class="muted")]
    if s.status == news.UNAVAILABLE:
        parts.append(h.tag("p", news.UNAVAILABLE_TEXT))
    elif not s.items:
        parts.append(h.tag("p", news.NONE_TEXT))
    else:
        lis = ""
        for it in s.items:
            head = h.tag("a", it.headline, href=it.url) if it.url else h.esc(it.headline)
            meta = h.esc(f"{it.date} · {it.source} · {news.reports_label(it.reports)} — ")
            summary = (h.raw("details", h.tag("summary", "summary") +
                             h.tag("div", it.summary, _class="muted"), _class="more")
                       if it.summary else "")
            lis += h.raw("li", meta + head + summary)
        parts.append(h.raw("ul", lis))
    return h.raw("div", "".join(parts), _class="block news")


def _news_text(s) -> list[str]:
    from ...research import news
    if s.status == news.UNAVAILABLE:
        return ["   📰 News: the feed was unavailable for this brief."]
    if not s.items:
        return []
    return [f"   📰 {news.HEADING}:"] + [
        f"      {it.date} · {it.headline} ({news.reports_label(it.reports)})" for it in s.items]


def _vendor_sections(a) -> list[tuple]:
    """(section, HTML renderer, text renderer) for each vendor-data section of the brief, in
    report order. The model did not write these sections."""
    from ...research import consensus, industry, peers, transcript
    rows = ((a.industry, _industry_html, industry.text_lines),
            (a.news, _news_html, _news_text),
            (a.consensus, _consensus_html, consensus.text_lines),
            (a.transcript, _transcript_html, transcript.text_lines),
            (a.peers, _peers_html, peers.text_lines))
    return [row for row in rows if row[0] is not None]


def _industry_html(h, s) -> str:
    """The "Industry and expectations" section: the read and the guidance table open, the
    evidence folded. Every value is escaped."""
    from ...research import industry
    parts = [h.tag("b", industry.HEADING)]
    if s.status != industry.SHOWN:
        return h.raw("div", "".join(parts) + h.tag("p", s.text), _class="block")
    parts.append(h.tag("p", s.read if s.points else industry.no_read_text(s)))
    if s.guidance:
        head = "".join(h.tag("th", x) for x in industry.TABLE_HEAD)
        rows = "".join(h.raw("tr", "".join(h.tag("td", c) for c in industry.table_row(g)))
                       for g in s.guidance)
        table = h.raw("table", h.raw("thead", h.raw("tr", head)) + h.raw("tbody", rows),
                      _class="peers")
        parts.append(h.raw("div", table, _class="scroll-x"))
    if s.company_vs_industry:
        parts.append(h.raw("p", "<b>Shared with the industry?</b> " + h.esc(s.company_vs_industry)))
    if s.context:
        parts.append(h.raw("ul", "".join(h.tag("li", c) for c in s.context)))
    evidence = [(f"{p.ticker} ({p.topic}): {p.point}", p.quote) for p in s.points]
    evidence += [(f"{g.metric}, {g.period}. {industry.row_note(g)}", g.quote)
                 for g in s.guidance]
    fold = h.tag("p", f"As of {s.as_of or '?'}. {industry.READ_NOTE}", _class="muted")
    fold += h.raw("ul", "".join(h.raw("li", h.esc(claim) + h.tag("div", f'"{quote}"', _class="muted"))
                                for claim, quote in evidence))
    fold += "".join(h.tag("p", n, _class="muted") for n in industry.closing_notes(s))
    return h.raw("div", "".join(parts) + _fold(h, "Quotes and basis", fold), _class="block")


def _consensus_html(h, s) -> str:
    """The "Consensus estimates" section, folded. Every value is escaped."""
    from ...research import consensus
    body = h.tag("p", consensus.NOTE.format(as_of=s.as_of or "?"), _class="muted")
    if s.status != consensus.SHOWN:
        body += h.tag("p", s.text)
    else:
        body += h.raw("ul", "".join(h.raw("li", h.tag("b", r.label + ": ") + h.esc(r.text))
                                    for r in s.rows))
    return _fold(h, consensus.HEADING, body)


def _transcript_html(h, s) -> str:
    """The "Earnings call" section, folded. Every value is escaped."""
    from ...research import transcript
    body = h.tag("p", transcript.note(s), _class="muted")
    if s.status != transcript.SHOWN:
        body += h.tag("p", s.text)
    else:
        body += h.raw("ul", "".join(
            h.raw("li", h.tag("b", p.topic.capitalize() + ": ") + h.esc(p.point) +
                  h.tag("div", f'{p.speaker}: "{p.quote}"', _class="muted"))
            for p in s.points))
    return _fold(h, transcript.HEADING, body)


def _peers_html(h, t) -> str:
    """The "Peer comparison" section, folded. Every value is escaped."""
    from ...research import peers
    parts = [h.tag("p", peers.note(t), _class="muted")]
    if t.status != peers.SHOWN:
        return _fold(h, peers.heading(t), "".join(parts) + h.tag("p", t.text))
    head = "".join(h.tag("th", x) for x in
                   ("Measure", t.ticker, "Peer median (n)", f"{t.ticker} rank"))
    body = "".join(h.raw("tr", h.tag("td", r.label) + h.tag("td", r.company) +
                         h.tag("td", f"{r.median} ({r.n})") + h.tag("td", r.rank or "—"))
                   for r in t.rows)
    table = h.raw("table", h.raw("thead", h.raw("tr", head)) + h.raw("tbody", body),
                  _class="peers")
    lines = (h.raw("li", "<b>Relative performance:</b> " + h.esc(t.relative)) +
             h.raw("li", "<b>Growth vs the peer set:</b> " + h.esc(t.growth)))
    parts += [h.tag("p", t.basis), h.raw("div", table, _class="scroll-x"),
              h.tag("p", f"Peers: {', '.join(t.peers)}.")]
    if t.masked:
        parts.append(h.tag("p", peers.masked_note(t)))
    parts += [h.tag("p", peers.RANK_NOTE.format(ticker=t.ticker), _class="muted"),
              h.raw("ul", lines)]
    return _fold(h, peers.heading(t), "".join(parts))


def _findings_list(h, items) -> str:
    return h.raw("ul", "".join(h.raw("li", h.esc(f.claim) +
                                     _evidence_html(h, f.status, f.evidence, f.source))
                               for f in items))


def _findings_block(h, label: str, items, cls: str = "", open_n: "int | None" = None) -> str:
    """A labelled claim list. With `open_n`, items past the first `open_n` sit in a fold."""
    shown, rest = (items, []) if open_n is None else (items[:open_n], items[open_n:])
    body = _findings_list(h, shown)
    if rest:
        body += _fold(h, f"{len(rest)} more", _findings_list(h, rest),
                      [f.status for f in rest])
    return h.raw("div", h.tag("b", label) + body, _class=f"block {cls}".strip())


def _fold(h, summary: str, body: str, statuses=()) -> str:
    """Supporting detail behind a native <details>: one tap away, never removed."""
    return h.raw("details", h.tag("summary", _with_marks(summary, statuses)) + body,
                 _class="block fold")


def _with_marks(summary: str, statuses) -> str:
    """An evidence mark must not hide behind a fold, so its summary counts each kind."""
    marks = [f"{n} {_MARKS[k]}" for k in _MARKS if (n := list(statuses).count(k))]
    return " · ".join([summary, *marks])


# Risks the card shows before folding the rest; briefs list them roughly worst-first.
_OPEN_RISKS = 3


# ---- calls strip: every screening call on the first screen ----
def _anchor(ticker: str) -> str:
    return "stock-" + "".join(c if c.isalnum() else "-" for c in ticker)


class _Calls:
    """HTML only, and only for two or more stocks: one stock opens with its own answer card."""
    id, title = "calls", "The calls"

    def applies(self, vm):
        return len(vm.leaders) > 1 and any(
            ld.assessment and ld.assessment.call_stance for ld in vm.leaders)

    def render_html(self, vm, h):
        rows = []
        for ld in vm.leaders:
            a = ld.assessment
            if not (a and a.call_stance):
                continue
            head = h.tag("a", ld.ticker, _class="tk", href="#" + _anchor(ld.ticker)) + _pill(h, a.lead)
            # An override must show its reason; the takeaway is the model's own view.
            lead = a.lead
            text = lead.rule or (lead.reason if lead.decided else a.takeaway or lead.reason)
            why = h.tag("div", text, _class="why") if text else ""
            if lead.decided:
                why += h.tag("div", _versus(a), _class="muted")
            rows.append(h.raw("div", h.raw("div", head, _class="call") + why, _class="call-row"))
        return h.raw("div", "".join(rows) + h.tag("p", plain.TRUST_NOTE, _class="muted"),
                     _class="calls")


# ---- one stock, top to bottom: the answer, the warnings, the price, the numbers, the depth ----
def _money(v: float) -> str:
    sign, v = ("−" if v < 0 else ""), abs(v)
    for size, unit in ((1e12, "T"), (1e9, "B"), (1e6, "M")):
        if v >= size:
            return f"{sign}${v / size:.1f}{unit}"
    return f"{sign}${v:,.0f}"


def _signed(v: float) -> str:
    return _signed_pct(v).replace("-", "−")


_VALUE_TEXT = {
    "change": _signed, "neutral": lambda v: f"{abs(v):.0%}", "signed_money": _money,
    "pct": lambda v: f"{v:.0%}".replace("-", "−"),
    "cents": lambda v: f"{v * 100:.0f}¢".replace("-", "−"),
    "price": lambda v: f"${v:,.2f}" if abs(v) < 10 else f"${v:,.0f}",
    "num": lambda v: f"{v:.1f}",
}


def _tone(fmt: str, v: float, text: str) -> str:
    """The value's color class. A value that rounds to zero has no direction."""
    if fmt in ("price", "num", "neutral") or not any(c in "123456789" for c in text):
        return "v"
    if v < 0:
        return "v neg"
    return "v pos" if fmt in ("change", "signed_money") else "v"


def _row(h, label: str, value: str, explain: str, tone: str = "v") -> str:
    summary = h.raw("summary", h.tag("span", label, _class="k") + h.tag("span", value, _class=tone))
    return h.raw("details", summary + h.tag("p", explain), _class="num")


def _extra_rows(h, mvm: MetricsVM) -> dict[str, list[str]]:
    """The rows that need more than one field, by group question. The explanation repeats the
    exact chat text."""
    good, cheap, _, market = (g.question for g in plain.GROUPS)
    rows: dict = {good: [], cheap: [], market: []}
    if text := _piotroski_text(mvm):
        rows[good].append(_row(h, "Financial health checks passed", text,
                               "Piotroski F-score: simple yes/no checks of profit, cash and debt. "
                               "More is better."))
    ig = mvm.implied_growth
    if ig is not None and (text := _implied_growth_text(mvm)):
        from ...research.reverse_dcf import rate_text
        rows[cheap].append(_row(
            h, "Cash growth that the price needs",
            f"{rate_text(ig.rate, decimals=0)} a year".replace("-", "−"),
            f"Implied growth: how fast free cash flow must grow each year for {ig.terms.years} years "
            f"to earn the assumed return at this price. Lower is easier to reach. Detail: {text}"))
    counts = (mvm.rating_buy or 0, mvm.rating_hold or 0, mvm.rating_sell or 0)
    if any(counts):
        rows[market].append(_row(
            h, "Analysts", "{} buy · {} hold · {} sell".format(*counts),
            "How many analysts give each rating. Analysts rarely say sell."))
    if text := _revision_text(mvm):
        rows[market].append(_row(h, "Change in analyst ratings", text,
                                 "The change in the number of buy (B), hold (H) and sell (S) "
                                 "ratings over the period."))
    if text := _earnings_text(mvm):
        rows[market].append(_row(
            h, "Earnings better than forecast",
            f"{mvm.earnings_beats or 0} of {mvm.earnings_quarters} quarters",
            f"How often profit was better than analysts expected. Detail: {text}"))
    if text := _short_interest_text(mvm):
        rows[market].append(_row(
            h, "Shares bet on a price fall", f"{mvm.short_pct_outstanding:.1%}",
            "Short interest: the share of the stock that investors borrowed and sold, to gain from "
            f"a fall. Detail: {text}"))
    return rows


def _numbers_html(h, ld) -> str:
    extra, missing, groups = _extra_rows(h, ld.metrics), [], []
    for g in plain.GROUPS:
        rows = []
        for m in g.metrics:
            v = getattr(ld.metrics, m.attr)
            if not is_finite_number(v):
                if not m.optional:
                    missing.append(m.label)
                continue
            if m.fmt in ("price", "num") and v < 0:     # a loss is not a low price for profit
                rows.append(_row(h, m.label, plain.NOT_USEFUL, m.help + plain.NOT_USEFUL_HELP))
                continue
            text = _VALUE_TEXT[m.fmt](v)
            rows.append(_row(h, m.label, text, m.help, _tone(m.fmt, v, text)))
        rows += extra.get(g.question, [])
        chips = "".join(
            h.raw("span", h.tag("span", plain.SCORE_NAMES[s]) + _Leaderboard._chip(ld.subscores.get(s)),
                  _class="score") for s in g.subs)
        answer = plain.answer(g.subs, ld.subscores, ld.masked)
        if g.subs == ("risk",):
            answer += " " + plain.debt_answer(ld.metrics.net_debt_to_ebitda)
        if g.subs == ("value",):
            m = ld.metrics
            answer = f"{answer} {plain.pe_answer(m.pe_ttm, m.pe_last_year, m.pe_median_5y)}".rstrip()
        head = (h.tag("span", g.question, _class="q") + h.tag("span", answer, _class="ans") +
                h.raw("span", chips, _class="scores"))
        groups.append(h.raw("details", h.raw("summary", head) + "".join(rows), _class="group")
                      if rows else h.raw("div", head, _class="group"))
    total = f"Total score: {ld.composite:.0f} of 100. " if ld.scored else ""
    notes = h.tag("p", total + plain.SCORE_NOTE, _class="muted")
    if missing:
        notes += h.tag("p", "No data: " + ", ".join(missing), _class="muted")
    intro = (h.tag("p", plain.CALL_AND_SCORES, _class="muted")
             if ld.assessment and ld.assessment.call_stance else "")
    return h.raw("div", h.tag("h2", "The numbers") + intro + "".join(groups) + notes, _class="card")


def _code_rows(h, codes, cls: str) -> str:
    out = []
    for code in codes:
        more = f"{describe_code(code)} Send /explain {code} for more.".strip()
        out.append(h.raw("details", h.tag("summary", plain.code_label(code)) + h.tag("p", more),
                         _class=f"code {cls}"))
    return "".join(out)


def _warnings_html(h, ld) -> str:
    """Everything that argues against the stock, before the numbers that argue for it."""
    a = ld.assessment
    warnings = [f for f in ld.flags if f not in plain.NEUTRAL_FLAGS]
    neutral = [f for f in ld.flags if f in plain.NEUTRAL_FLAGS]
    red_flags = a.red_flags if a else []
    body = _code_rows(h, ld.gates, "gate") + _code_rows(h, warnings, "warn")
    if red_flags:
        body += _findings_block(h, "Red flags in the company's reports", red_flags, "flag")
    if not body and not ld.scored:
        body = h.tag("p", "There was too little data to check for warnings.", _class="muted")
    elif not body:
        body = h.tag("p", "Our automatic checks found no warning. This does not mean that there is "
                          "no risk.", _class="muted")
    elif a and a.lead.stance in ("BUY", "STRONG_BUY"):
        body = h.tag("p", "The call is positive, but read these first.") + body
    if neutral:
        body += h.raw("div", h.tag("b", "Also good to know") + _code_rows(h, neutral, "info"),
                      _class="block")
    return h.raw("div", h.tag("h2", "Warnings") + body, _class="card")


_CASE_LABELS = (("bear", "If it goes badly", "lo"), ("base", "As expected", "mid"),
                ("bull", "If it goes very well", "hi"))


def _plan_html(h, ld) -> str:
    """The trade plan as one price line. The exact lines of research/trade_plan.py stay one tap
    away. A plan without values shows its reason."""
    lead = ld.assessment.lead
    if not lead.plan_lines:
        return ""
    from ...research.reverse_dcf import pct
    from ...research.trade_plan import HEADING
    title = h.tag("h2", "What could the stock be worth?")
    lines = h.raw("ul", "".join(h.tag("li", x) for x in lead.plan_lines))
    plan = lead.plan
    if plan is None:
        return h.raw("div", title + h.raw("div", lines, _class="block"), _class="card")
    price = ld.metrics.price if is_finite_number(ld.metrics.price) else plan.price
    buy = lead.stance in ("BUY", "STRONG_BUY")
    cases = [(getattr(plan, name), label + " (buy below)" * (buy and name == "base"), cls)
             for name, label, cls in _CASE_LABELS]
    values = [price, *(c.value for c, _, _ in cases)]
    lo, hi = min(values), max(values)

    def at(v: float) -> float:
        return 50.0 if hi == lo else 4 + 92 * (v - lo) / (hi - lo)

    price_at = at(price)
    side = "left" if price_at < 25 else "right" if price_at > 75 else "center"
    marks = "".join(h.raw("i", "", _class=f"dot {cls}", style=f"left:{at(c.value):.1f}%")
                    for c, _, cls in cases)
    bar = h.raw("div",
                h.tag("span", f"Price ${price:,.2f}", _class=f"now {side}",
                      style=f"left:{price_at:.1f}%") +
                h.raw("i", "", _class="pin", style=f"left:{price_at:.1f}%") +
                h.raw("div", "", _class="track") + marks, _class="bar", aria_hidden="true")
    cells = "".join(
        h.raw("div", h.raw("span", h.raw("i", "", _class=f"key {cls}") + h.esc(label), _class="k") +
              h.tag("b", f"${c.value:,.0f}" if c.value >= 1000 else f"${c.value:,.2f}") +
              h.tag("span", f"if cash {'shrinks' if c.growth < 0 else 'grows'} {pct(abs(c.growth))} a year") +
              h.tag("span", f"{_signed(c.value / price - 1)} from the price", _class="diff"),
              _class="case")
        for c, label, cls in cases)
    over = price > plan.base.value
    if buy:
        verdict = ("The price is above the “buy below” value, so the plan itself does not support a "
                   "buy now." if over else "The price is not above the “buy below” value.")
    else:
        verdict = ("The price is above the “as expected” value." if over else
                   "The price is not above the “as expected” value, but the call is not to buy.")
    moved = (h.tag("p", f"The price was ${plan.price:,.2f} at the call.", _class="muted")
             if abs(price / plan.price - 1) > 0.02 else "")
    fall = ld.metrics.max_drawdown
    past = (f" In the past year, the stock fell {abs(fall):.0%} from a high to a low."
            if fall is not None and fall < 0 else "")
    floor = f"“If it goes badly” is not the lowest possible price. You can lose more.{past}"
    basis = (f"These values say what the stock could be worth today, not where the price will go. The "
             f"model chose the cash growth rates, for {plan.years} years. Code did the arithmetic.")
    return h.raw("div", title + bar + moved + h.raw("div", cells, _class="cases") +
                 h.tag("p", verdict, _class="flagline" if over else "") +
                 h.tag("p", floor, _class="floor") + h.tag("p", basis, _class="muted") +
                 _fold(h, "How these values are made", (h.tag("p", HEADING, _class="muted") if buy else "")
                       + lines),
                 _class="card")


def _watch_html(h, vm, ld) -> str:
    """The next dates: the next results, the decision's events, and the review date of a shown plan."""
    lead, items = ld.assessment.lead, []
    days, plan = ld.metrics.earnings_days_to_next, lead.plan
    if days is not None and days >= 0:
        day = (vm.session + timedelta(days=days)).isoformat()
        if not any(e.startswith(day) for e in lead.events):
            items.append(f"Next results: about {day}.")
    items += lead.events
    if plan is not None:
        items.append(f"Look at this call again by {plan.review_by}.")
        if plan.review_event and not lead.events:
            items.append(f"Event: {plan.review_event}")
    if not items:
        return ""
    return h.raw("div", h.tag("b", "What to watch") +
                 h.raw("ul", "".join(h.tag("li", x) for x in items)), _class="block")


def _takeaway_open(a) -> bool:
    """The takeaway is the brief's own view. The first card shows it only when nothing else there
    gives a model's reason, else it moves to the research card."""
    return bool(a.takeaway and not a.lead.decided and (a.lead.rule or not a.lead.reason))


def _versus(a) -> str:
    """The filings-only call beside a shown decision, and if the two differ."""
    end = "Both calls agree." if a.lead.stance == a.call_stance else "The two calls differ."
    return f"The call from the filings only is {a.call_label}. {end}"


def _filings_only_html(h, a) -> str:
    """The whole screening call behind one tap, when a decision leads."""
    parts = [h.raw("p", _pill(h, a.filings_only), _class="call")]
    parts += [h.tag("p", x) for x in (a.call_rationale, a.call_change) if x]
    if a.call_decided_without:
        parts.append(h.tag("p", "Decided without: " + "; ".join(a.call_decided_without), _class="muted"))
    for label, items in (("What would change this call", a.change_my_mind), ("Its trade plan", a.call_plan)):
        if items:
            parts.append(h.raw("div", h.tag("b", label) +
                               h.raw("ul", "".join(h.tag("li", x) for x in items)), _class="block"))
    return _fold(h, "The filings-only call in full", "".join(parts))


def _more_html(h, lead) -> str:
    """The parts of the decision that the open cards do not show."""
    rows = "".join(h.raw("li", h.tag("b", f"{label}: ") + h.esc(" ".join(lines)))
                   for label, lines in lead.more)
    return _fold(h, "The view against the analysts, and what is missing", h.raw("ul", rows)) if rows else ""


def _terms_html(h, a) -> str:
    """The finance terms in the open text of this stock, named in the summary of one fold."""
    lead = a.lead
    text = " ".join([lead.rule or lead.reason, a.takeaway if _takeaway_open(a) else "",
                     *(x for _, x in lead.changes), *lead.events, a.bull_case, a.bear_case,
                     plain.first_sentences(a.business_model), *(f.claim for f in a.red_flags)])
    terms = plain.terms_in(text)
    if not terms:
        return ""
    body = "".join(h.raw("li", h.tag("b", term) + h.esc(f": {meaning}")) for term, meaning in terms)
    names = ", ".join(term for term, _ in terms[:4]) + (" and more" if len(terms) > 4 else "")
    return _fold(h, "Words used here: " + names, h.raw("ul", body))


def _call_html(h, a) -> list[str]:
    """The call that leads, what it means, and its reason. A clamped call is a rule's result, so
    there the rule replaces the usual sentence and the model's reason."""
    from ...research.decision import HEADING
    lead, parts = a.lead, []
    if lead.decided:
        parts.append(h.tag("p", HEADING, _class="muted kicker"))
    elif a.decision is not None:
        parts.append(h.tag("p", f"Decision: {a.decision.text} This is the filings-only call.",
                           _class="muted kicker"))
    parts.append(h.raw("div", _pill(h, lead), _class="call big"))
    meaning = lead.rule or plain.STANCE_MEANING.get(lead.stance)
    if meaning:
        parts.append(h.tag("p", meaning, _class="meaning"))
    if lead.change:
        parts.append(h.tag("p", lead.change, _class="change"))
    if lead.decided and a.call_stance:
        parts.append(h.tag("p", _versus(a), _class="change"))
    if lead.reason and not lead.rule:
        parts.append(h.raw("div", h.tag("b", "The reason for the call") + h.tag("p", lead.reason),
                           _class="block"))
    if lead.changes:
        lis = "".join(h.raw("li", h.tag("b", "For: " if way == "supports" else "Against: ",
                                        _class="for" if way == "supports" else "against") + h.esc(text))
                      for way, text in lead.changes)
        parts.append(h.raw("div", h.tag("b", "What the newer evidence adds") + h.raw("ul", lis),
                           _class="block newer"))
    return parts


def _answer_html(h, vm, ld) -> str:
    """The first card: a reader who stops here knows the call, the business and both sides."""
    from ...research.decision import NOTE
    a = ld.assessment
    lead = a.lead
    parts = _call_html(h, a) if lead.stance else []
    if a.business_model:
        parts.append(h.raw("div", h.tag("b", "What the company does") +
                           h.tag("p", plain.first_sentences(a.business_model)), _class="block"))
    if _takeaway_open(a):
        parts.append(h.raw("div", h.tag("b", "In short") + h.tag("p", a.takeaway), _class="block"))
    for text, label, cls in ((a.bull_case, "Why it could go up", "bull"),
                             (a.bear_case, "Why it could go down", "bear")):
        if text:
            parts.append(h.raw("div", h.tag("b", label) + h.tag("p", text), _class=f"callout {cls}"))
    parts.append(_watch_html(h, vm, ld))
    if lead.exits:
        parts.append(_fold(h, "What would prove this call wrong" if lead.decided
                           else "What would change the call",
                           h.raw("ul", "".join(h.tag("li", x) for x in lead.exits))))
    parts.append(_more_html(h, lead))
    if lead.decided and a.call_stance:
        parts.append(_filings_only_html(h, a))
    parts.append(_terms_html(h, a))
    if a.call_decided_without and not lead.decided:
        parts.append(h.raw("p", "<b>Decided without:</b> " + h.esc("; ".join(a.call_decided_without)),
                           _class="muted"))
    if a.stub_sections:
        from ...research.models import stub_sections_note
        parts.append(h.tag("p", stub_sections_note(a.stub_sections), _class="flagline"))
    if lead.stance:
        parts.append(h.tag("p", NOTE if lead.decided else plain.TRUST_NOTE, _class="muted"))
    return h.raw("div", "".join(parts), _class="card answer")


def _depth_html(h, ld) -> str:
    """The rest of the brief behind one tap, never dropped. The reasons against the stock are
    also open above it: the answer card's downside, the warnings and the red flags."""
    a = ld.assessment
    parts = []
    if a.takeaway and not _takeaway_open(a):
        parts.append(h.raw("div", h.tag("b", "In short") + h.tag("p", a.takeaway), _class="block"))
    if a.risks:
        parts.append(_findings_block(h, "Risks", a.risks, "", _OPEN_RISKS))
    parts += [html(h, s) for s, html, _ in _vendor_sections(a)]
    for label, items in (("Exposures", a.exposures), ("Newly disclosed risks", a.added_risks)):
        if items:
            parts.append(_fold(h, label, _findings_list(h, items), [f.status for f in items]))
    if a.reconciliation:
        lis = "".join(h.raw("li", h.esc(f"{c.signal}: {c.tension}") +
                            _evidence_html(h, c.status, c.filing_says, c.source))
                      for c in a.reconciliation)
        parts.append(_fold(h, "Where the reports and the scores disagree", h.raw("ul", lis),
                           [c.status for c in a.reconciliation]))
    if a.moat or a.moat_sources:
        parts.append(_fold(h, "Protection from rivals (moat)",
                           (h.tag("p", a.moat) if a.moat else "") +
                           (_findings_list(h, a.moat_sources) if a.moat_sources else ""),
                           [f.status for f in a.moat_sources]))
    if a.business_model and plain.first_sentences(a.business_model) != a.business_model.strip():
        parts.append(_fold(h, "Business model", h.tag("p", a.business_model)))
    if a.capital_allocation or a.management_findings:
        body = h.tag("p", a.capital_allocation) if a.capital_allocation else ""
        if a.management_findings:
            body += _findings_block(h, "Management findings", a.management_findings)
        parts.append(_fold(h, "How management uses the money", body,
                           [f.status for f in a.management_findings]))
    if a.capital_allocation_computed:
        from ...research.capital_allocation import HEADING as CA_HEADING
        parts.append(_computed_html(h, CA_HEADING, a.capital_allocation_computed))
    if a.roic_persistence:
        parts.append(_persistence_html(h, a.roic_persistence))
    if footer := _evidence_counts(a):
        parts.append(h.tag("p", footer, _class="muted"))
    if not parts:
        return ""
    statuses = [f.status for items in (a.risks, a.exposures, a.added_risks, a.reconciliation,
                                       a.moat_sources, a.management_findings) for f in items]
    head = (h.tag("h2", "The full research") +
            h.tag("p", _with_marks("Risks, news, comparisons and sources", statuses), _class="muted"))
    return h.raw("details", h.raw("summary", head) + "".join(parts), _class="card depth")


class _Stock:
    """HTML only. Everything about one stock stays together."""
    id, title = "stock", ""

    def applies(self, vm): return bool(vm.leaders)

    def render_html(self, vm, h):
        out = []
        for ld in vm.leaders:
            facts = ([f"${ld.metrics.price:,.2f} a share"] if is_finite_number(ld.metrics.price)
                     else [])
            if is_finite_number(ld.metrics.market_cap):
                facts.append(f"company value {_money(ld.metrics.market_cap)}")
            if not ld.scored:
                facts.append("not scored: too little data")
            head = h.tag("span", ld.ticker, _class="tk")
            if ld.name:
                head += h.tag("span", ld.name, _class="nm")
            parts = [h.raw("h1", head), h.tag("p", " · ".join(facts), _class="facts") if facts else ""]
            if ld.assessment:
                parts.append(_answer_html(h, vm, ld))
            parts.append(_warnings_html(h, ld))
            if ld.assessment:
                parts.append(_plan_html(h, ld))
            parts.append(_numbers_html(h, ld))
            if ld.assessment:
                parts.append(_depth_html(h, ld))
            out.append(h.raw("article", "".join(parts), _class="stock", id=_anchor(ld.ticker)))
        return "".join(out)


# ---- Claude research, chat text ----
class _Research:
    def applies(self, vm): return any(ld.assessment for ld in vm.leaders)

    def render_text(self, vm, detail):
        out = []
        for ld in vm.leaders:
            a = ld.assessment
            if not a:
                continue
            line = None
            if a.call_stance:
                head = (f"{stance_emoji(a.call_stance)} {ld.ticker}: {a.call_label} · "
                        f"{a.call_conviction.title()} — screen only, not advice")
                if a.call_model_stance:
                    head += " · gate override"
                if a.call_watch:
                    head += f" · but watch: {a.call_watch}"
                out.append(head)
            else:
                line = a.takeaway or a.bull_case
                out.append(f"📝 {ld.ticker}: {line[:160]}" if line else f"📝 {ld.ticker}")
            if detail is Detail.FULL:
                if a.decision is not None:
                    from ...research.decision import text_lines as decision_lines
                    out += decision_lines(a.decision)
                if a.call_plan:
                    from ...research.trade_plan import HEADING
                    out += [f"   🧭 {HEADING}:", *(f"      {x}" for x in a.call_plan)]
                if a.takeaway and a.takeaway != line:
                    out.append(f"   {a.takeaway}")
                for c in a.reconciliation:
                    out.append(f"   ⚖️ {c.signal}: {c.tension}")
                    out += _evidence_text(c.status, c.filing_says, c.source)
                if a.roic_persistence:
                    out.append(_persistence_text(a))
                if a.capital_allocation_computed:
                    out.append(_capital_allocation_text(a))
                for s, _, text in _vendor_sections(a):
                    out += text(s)
                for f in a.red_flags:
                    out.append(f"   🚩 {f.claim}")
                    out += _evidence_text(f.status, f.evidence, f.source)
                for f in a.exposures:
                    out.append(f"   🌐 {f.claim}")
                    out += _evidence_text(f.status, f.evidence, f.source)
                counts = _evidence_counts(a)
                if counts:
                    out.append(f"   {counts}")
        return out


# ---- footer: signals + funnel + notes ----
class _Footer:
    id, title = "footer", "Notes"

    def applies(self, vm): return bool(vm.notes)

    def render_html(self, vm, h):
        return h.raw("div", "".join(h.tag("div", n, _class="note") for n in vm.notes),
                     _class="cov")

    def render_text(self, vm, detail):
        return [""] + [f"Note: {n}" for n in vm.notes]


# ---- macro / regime header ----
class _MacroHeader:
    id, title = "macro", "The market today"

    def applies(self, vm): return vm.macro is not None

    def _line(self, mc):
        bits = [f"Regime: {mc.regime}"]
        if mc.hy_oas is not None:
            bits.append(f"HY OAS {mc.hy_oas:.1f}%")
        if mc.t10y2y is not None:
            bits.append(f"2s10s {mc.t10y2y:+.2f}")
        if mc.vix is not None:
            bits.append(f"VIX {mc.vix:.0f}")
        if mc.dgs10 is not None:
            bits.append(f"10y {mc.dgs10:.1f}%")
        if mc.fedfunds is not None:
            bits.append(f"FFR {mc.fedfunds:.1f}%")
        return " · ".join(bits)

    def render_html(self, vm, h):
        mc = vm.macro
        # Without any series the regime is "neutral", which is not a reading of the market.
        known = any(v is not None for v in (mc.hy_oas, mc.t10y2y, mc.vix))
        meaning = plain.REGIME_MEANING.get(mc.regime) if known else None
        return (h.tag("p", meaning or plain.REGIME_UNKNOWN) +
                h.tag("div", self._line(vm.macro), _class="macro"))

    def render_text(self, vm, detail):
        return ["", self._line(vm.macro)]


# ---- owned-holdings exposure + monitoring (bot /portfolio) ----
class _Portfolio:
    id, title = "portfolio", "Portfolio"

    def applies(self, vm):
        p = vm.portfolio
        return p is not None and hasattr(p, "alerts")

    @staticmethod
    def _chips(pos):
        if pos.no_data or pos.card is None:
            return ["no data"]
        c = list(pos.card.gates) + list(pos.card.flags)
        if not pos.card.scored:
            c.append("not scored")
        return c

    @staticmethod
    def _pos_weight(pos):
        return "·" if pos.weight is None else f"{pos.weight*100:.0f}%"

    @staticmethod
    def _pos_comp(pos):
        return "·" if pos.card is None else f"{pos.card.composite:.0f}"

    @staticmethod
    def _sector_line(sector_weights):
        return " · ".join(f"{b} {w*100:.0f}%" for b, w in sector_weights)

    @staticmethod
    def _book_line(p):
        wc = f" · wtd comp {p.weighted_composite:.0f}" if p.weighted_composite is not None else ""
        return f"Book ${p.total_value/1e3:.0f}k{wc}"

    def render_html(self, vm, h):
        p = vm.portfolio
        parts = []
        if p.alerts:
            items = "".join(
                h.tag("li", f"{pos.ticker} — {', '.join(self._chips(pos)) or 'flagged'}")
                for pos in p.alerts)
            parts.append(h.raw("div", h.raw("b", "Alerts") + h.raw("ul", items), _class="pf-alerts"))
        rows = []
        for pos in p.positions:
            w = self._pos_weight(pos)
            comp = self._pos_comp(pos)
            chips = self._chips(pos)
            tags = ", ".join(chips) if chips else "·"
            cells = (h.tag("td", pos.ticker) + h.tag("td", w) + h.tag("td", comp) + h.tag("td", tags))
            rows.append(h.raw("tr", cells))
        head = h.raw("tr", "".join(h.tag("th", c) for c in ("Ticker", "Weight", "Comp", "Gates/Flags")))
        parts.append(h.raw("table", h.raw("thead", head) + h.raw("tbody", "".join(rows)), _class="pf"))
        if p.sector_weights:
            parts.append(h.tag("div", "Sectors: " + self._sector_line(p.sector_weights), _class="pf-sectors"))
        if p.total_value is not None:
            parts.append(h.tag("div", self._book_line(p), _class="pf-tot"))
        return "".join(parts)

    def render_text(self, vm, detail):
        p = vm.portfolio
        out = [""]
        if p.alerts:
            out.append("⚠️ Alerts:")
            out += [f"  {pos.ticker} — {', '.join(self._chips(pos)) or 'flagged'}" for pos in p.alerts]
        for pos in p.positions:
            w = self._pos_weight(pos)
            comp = self._pos_comp(pos)
            out.append(f"  {pos.ticker}  {w}  comp {comp}")
        if p.sector_weights:
            out.append("  Sectors: " + self._sector_line(p.sector_weights))
        if p.total_value is not None:
            out.append("  " + self._book_line(p))
        return out


# ---- flag/gate glossary (conditional: only what appears in this report) ----
def _order_codes(encountered: list[str], reference: dict) -> list[str]:
    """Dedupe order-preservingly; known ids first in `reference`'s defined order,
    then any unknown/future ids in stable first-encounter order."""
    seen = list(dict.fromkeys(encountered))
    known = [c for c in reference if c in seen]
    unknown = [c for c in seen if c not in reference]
    return known + unknown


def _present_codes(vm) -> tuple[list[str], list[str]]:
    """(gate ids, flag ids) actually present across the leaderboard and any
    portfolio holdings. Reads `card.gates`/`card.flags` directly — NOT
    `_Portfolio._chips`, which injects synthetic non-codes ('not scored'/'no data')."""
    gates: list[str] = []
    flags: list[str] = []
    for ld in vm.leaders:
        gates += ld.gates
        flags += ld.flags
    p = vm.portfolio
    if p is not None:
        for pos in getattr(p, "positions", []):
            card = getattr(pos, "card", None)
            if card is not None:
                gates += list(card.gates)
                flags += list(getattr(card, "flags", []))
    return _order_codes(gates, GATE_DESCRIPTIONS), _order_codes(flags, FLAG_DESCRIPTIONS)


def _gloss_line(code: str) -> str:
    d = describe_code(code)
    return f"  {code} — {d}" if d else f"  {code}"


class _Glossary:
    id, title = "glossary", "Flags & gates in this report"

    def applies(self, vm):
        gates, flags = _present_codes(vm)
        return bool(gates or flags)

    def html_applies(self, vm):
        """Each stock explains its own codes in _Stock; a holdings table shows bare codes."""
        return vm.portfolio is not None and self.applies(vm)

    @staticmethod
    def _items_html(h, codes, cls):
        out = []
        for c in codes:
            chip = h.raw("span", h.esc(c), _class=f"tag {cls}")
            out.append(h.raw("div", chip + h.tag("span", describe_code(c), _class="gloss-desc"),
                             _class="gloss-item"))
        return "".join(out)

    def _group_html(self, h, head, codes, cls):
        return h.raw("div", h.tag("div", head, _class="gloss-head") + self._items_html(h, codes, cls),
                     _class="gloss-group")

    def render_html(self, vm, h):
        gates, flags = _present_codes(vm)
        parts = []
        if gates:
            parts.append(self._group_html(h, "Gates (hard filters)", gates, "tag-gate"))
        if flags:
            parts.append(self._group_html(h, "Flags (advisory)", flags, "tag-flag"))
        return h.raw("div", "".join(parts), _class="glossary")

    def render_text(self, vm, detail):
        gates, flags = _present_codes(vm)
        out = []
        if gates:
            out.append("Gates (hard filters):")
            out += [_gloss_line(c) for c in gates]
        if flags:
            out.append("Flags (advisory):")
            out += [_gloss_line(c) for c in flags]
        return out


# tickers per /deep command line — matches the bot's bot.max_deep default (3)
_DEEP_PER_LINE = 3


# ---- /deep handoff block ----
class _DeepBlock:
    """Copy-paste /deep commands for the non-gated, scored leaders — the 'stocks worth
    passing into /deep' handoff. Conviction-ordered (the leader order), ≤3 per line."""
    id, title = "deep", "Pass to /deep"

    def applies(self, vm) -> bool:
        return bool(vm.deep_block)

    def _lines(self, vm) -> list[str]:
        t = list(vm.deep_block or [])
        return [", ".join(t[i:i + _DEEP_PER_LINE]) for i in range(0, len(t), _DEEP_PER_LINE)]

    def render_html(self, vm, h) -> str:
        cmds = "".join(h.tag("div", f"/deep {ln}", _class="deepcmd") for ln in self._lines(vm))
        note = h.tag("div", "screening triage, not investment advice", _class="muted")
        return h.raw("div", cmds + note, _class="deep")

    def render_text(self, vm, detail) -> list[str]:
        lines = self._lines(vm)
        if not lines:
            return []
        out = ["", "Pass to /deep (screening triage, not investment advice):"]
        out += [f"/deep {ln}" for ln in lines]
        return out


HTML_SECTIONS: list[HtmlSection] = [_Calls(), _Portfolio(), _Leaderboard(), _Stock(), _DeepBlock(),
                                    _Glossary(), _MacroHeader(), _Footer()]
TEXT_SECTIONS: list[TextSection] = [_MacroHeader(), _Leaderboard(), _Fundamentals(), _Research(),
                                    _DeepBlock(), _Portfolio(), _Glossary(), _Footer()]


def render_html_body(vm: ReportVM) -> str:
    h = HtmlBuilder()
    out = []
    for s in HTML_SECTIONS:
        if getattr(s, "html_applies", s.applies)(vm):
            label = h.raw("div", h.esc(s.title), _class="sec-label") if s.title else ""
            out.append(h.raw("section", label + s.render_html(vm, h), _class="sec"))
    return "".join(out)


def render_text(vm: ReportVM, detail: Detail) -> str:
    lines = [f"📊 Shortlist — session {vm.session.isoformat()}", ""]
    for s in TEXT_SECTIONS:
        if s.applies(vm):
            lines += s.render_text(vm, detail)
    return "\n".join(lines)
