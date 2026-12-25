"""Report sections: each renders itself to HTML and to text. New section = one class + registry line.

The PNG glance is deliberately NOT a section (raster layout does not compose); it reads
the view-model directly in png.py. HTML and text are the same sections at different Detail.
The _Research section owns ALL Claude content in both formats.
"""
from __future__ import annotations

import enum
from typing import Protocol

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


class Section(Protocol):
    id: str
    title: str
    def applies(self, vm: ReportVM) -> bool: ...
    def render_html(self, vm: ReportVM, h: HtmlBuilder) -> str: ...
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
    id, title = "leaderboard", "Shortlist"

    def applies(self, vm): return bool(vm.leaders)

    @staticmethod
    def _chip(v, extra=""):
        c = score_to_rgb(v)
        style = f"background:{rgb_hex(c)};color:{rgb_hex(text_on(c))}"
        txt = "·" if v is None else f"{v:.0f}"
        return f'<span class="chip{extra}" style="{style}">{txt}</span>'

    @staticmethod
    def _tags(h, items, cls):
        return "".join(f'<span class="tag {cls}">{h.esc(x)}</span>' for x in items)

    def render_html(self, vm, h):
        rows = []
        for i, ld in enumerate(vm.leaders, 1):
            tik = h.raw("td", h.raw("span", h.esc(ld.ticker), _class="t") +
                        (h.raw("span", h.esc(ld.name), _class="n") if ld.name else ""),
                        _class="tik")
            cells = [h.tag("td", str(i), _class="rk"), tik,
                     h.raw("td", self._chip(ld.composite, " comp"))]
            for s in SUBS:
                cells.append(h.raw("td", self._chip(ld.subscores.get(s))))
            rows.append(h.raw("tr", "".join(cells)))
        cols = (["#", "Ticker", "Comp"] + [SUB_LABELS[s] for s in SUBS])
        head = h.raw("tr", "".join(
            h.tag("th", x, _class=("tik" if c == 1 else "")) for c, x in enumerate(cols)))
        table = h.raw("table", h.raw("thead", head) + h.raw("tbody", "".join(rows)),
                      _class="board")
        # board-wrap hosts a static right-edge fade (no-JS scroll affordance on mobile)
        board = h.raw("div", h.raw("div", table, _class="scroll-x"), _class="board-wrap")
        # Gates+flags live OUTSIDE the scrolling heatmap so they wrap at viewport
        # width instead of trailing off the right edge (where they read as cut off).
        return board + self._flags_strip(vm, h)

    def _flags_strip(self, vm, h):
        """One wrapping chip row per leader that carries a gate or flag; nothing for
        clean names. Sits below the heatmap, free of its horizontal scroll."""
        rows = []
        for ld in vm.leaders:
            if not ld.gates and not ld.flags:
                continue
            chips = (self._tags(h, ld.gates, "tag-gate") +
                     self._tags(h, ld.flags, "tag-flag"))
            rows.append(h.raw("div",
                              h.raw("span", h.esc(ld.ticker), _class="fs-tik") + chips,
                              _class="flags-row"))
        g = _Glossary()
        gloss = _fold(h, g.title, g.render_html(vm, h)) if g.applies(vm) else ""
        strip = h.raw("div", "".join(rows), _class="flags-strip") if rows else ""
        return strip + gloss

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


# ---- per-leader fundamentals (HTML carries the full table; FULL text mirrors it) ----
_FUND_ROWS = [("Price", "price", {}), ("Mkt cap", "market_cap", {"money": True}),
              ("PE (ttm)", "pe_ttm", {}), ("PE 5y med", "pe_median_5y", {}),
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
    id, title = "fundamentals", "Fundamentals"

    def applies(self, vm): return bool(vm.leaders)

    @staticmethod
    def _metric(h, label, value, signed, raw=None, wide=False):
        cls = "v"
        if value == "·":
            cls = "v na"
        elif signed and any(ch in "123456789" for ch in value):
            # Decide good/bad from the raw numeric sign — money metrics (e.g.
            # insider_net_6m) format as "$..M" with no leading +/-, so the sign isn't
            # in the string. The any-nonzero-digit guard skips a value that rounds to
            # zero ("+0%"/"-0%"/"$-0M") so a tiny negative doesn't read as bearish.
            s = raw if raw is not None else (-1.0 if value[:1] == "-" else 1.0)
            cls = "v neg" if s < 0 else "v pos"
        return h.raw("div", h.tag("span", label, _class="k") +
                     h.raw("span", h.esc(value), _class=cls),
                     _class="metric wide" if wide else "metric")

    def render_html(self, vm, h):
        cards = []
        for ld in vm.leaders:
            # Sign-color only metrics where +/- genuinely means better/worse. `neutral`
            # opt-out keeps always-positive magnitudes (e.g. volatility) from reading
            # as "good" just because they carry a + sign.
            # A blank cell still says "no data", so its label moves to one line below the
            # grid instead of disappearing.
            cells, missing = [], []
            for label, attr, opt in _FUND_ROWS:
                value = _fmt(getattr(ld.metrics, attr), **opt)
                if value == "·":
                    missing.append(label)
                    continue
                cells.append(self._metric(h, label, value,
                                          bool(opt.get("pct") or opt.get("money"))
                                          and not opt.get("neutral"),
                                          raw=getattr(ld.metrics, attr)))
            analysts = (f"{ld.metrics.rating_buy or 0}B / {ld.metrics.rating_hold or 0}H / "
                        f"{ld.metrics.rating_sell or 0}S")
            cells.append(self._metric(h, "Analysts", analysts, False))
            cells += [self._metric(h, label, text, False, wide=label == "Implied growth")
                      for label, text in _conditional_metrics(ld.metrics)]
            heading = (h.raw("span", h.esc(ld.ticker), _class="tk") +
                       (h.raw("span", h.esc(ld.name), _class="nm") if ld.name else "") +
                       h.raw("span", h.esc(f"{ld.composite:.0f}"), _class="sc"))
            gaps = h.tag("p", "No data: " + ", ".join(missing), _class="muted") if missing else ""
            cards.append(h.raw("div",
                               h.raw("h2", heading) +
                               h.raw("div", "".join(cells), _class="metrics") + gaps,
                               _class="card"))
        return "".join(cards)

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


def _stance_pill(h, stance: str, label: str, conviction: str) -> str:
    col = stance_to_rgb(stance)
    return (f'<span class="pill" style="background:{rgb_hex(col)};'
            f'color:{rgb_hex(text_on(col))}">'
            f'{h.esc(label)} · {h.esc(conviction.title())}</span>')


def _pill(h, a) -> str:
    pill = _stance_pill(h, a.call_stance, a.call_label, a.call_conviction)
    if a.call_model_stance:
        # A gate override is not the model's own view; say so by the pill.
        pill += ' <span class="muted">· gate override</span>'
    return pill


def _decision_html(h, a) -> list[str]:
    """The decision block that leads the call (research/decision.py). Every value is escaped."""
    from ...research import decision
    s = a.decision
    if s is None:
        return []
    if s.status != decision.SHOWN or s.call is None:
        return [h.tag("p", f"Decision: {s.text}", _class="muted")]
    pill = _stance_pill(h, s.call.stance, a.lead_label, s.call.conviction)
    rows = "".join(h.raw("li", h.tag("b", f"{label}: ") + (
        h.esc(lines[0]) if len(lines) == 1
        else h.raw("ul", "".join(h.tag("li", x) for x in lines))))
        for label, lines in decision.details(s))
    return [h.raw("div", h.tag("b", decision.HEADING) + h.raw("p", pill, _class="call") +
                  h.raw("ul", rows) + h.tag("p", decision.NOTE, _class="muted"), _class="block")]


def _call_html(h, a, composite: "float | None" = None) -> list[str]:
    """The screening-call pill and its footnotes. Empty when the brief carried no call — a
    pre-screening-call brief renders exactly as it did before. The HTML drops the chat's
    "but watch" clause: it is the first "What would change my mind" item, shown open below."""
    if not a.call_stance:
        return []
    decided = _decision_html(h, a)
    line = ("<b>Filings-only call:</b> " if decided else "") + _pill(h, a) + ' <span class="muted">screen only — not advice</span>'
    out = [*decided, h.raw("p", line, _class="call")]
    if composite is not None:
        out.append(h.tag("p", f"Composite {composite:.0f} ranks names for a deep dive; the call "
                         "above is the brief's own view.", _class="muted"))
    if a.call_rationale:
        out.append(h.raw("p", "<b>Why:</b> " + h.esc(a.call_rationale)))
    if a.call_decided_without:
        out.append(h.raw("p", "<b>Decided without:</b> " + h.esc("; ".join(a.call_decided_without)),
                         _class="muted"))
    if a.call_plan:
        from ...research.trade_plan import HEADING
        out.append(h.raw("div", h.tag("b", HEADING) +
                         h.raw("ul", "".join(h.tag("li", x) for x in a.call_plan)),
                         _class="block"))
    return out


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
    """Supporting detail behind a native <details>: one tap away, never removed. An evidence
    mark inside must not hide behind the fold, so the summary counts each kind."""
    marks = [f"{n} {_MARKS[k]}" for k in _MARKS if (n := list(statuses).count(k))]
    text = " · ".join([summary, *marks])
    return h.raw("details", h.tag("summary", text) + body, _class="block fold")


# Risks the card shows before folding the rest; briefs list them roughly worst-first.
_OPEN_RISKS = 4


# ---- calls strip: every screening call on the first screen ----
class _Calls:
    """HTML only: the chat message already leads with the calls (bot `_call_summary`)."""
    id, title = "calls", "Calls"

    def applies(self, vm):
        return any(ld.assessment and ld.assessment.call_stance for ld in vm.leaders)

    def render_html(self, vm, h):
        rows = []
        for ld in vm.leaders:
            a = ld.assessment
            if not (a and a.call_stance):
                continue
            pill, note, reason = _pill(h, a), "", a.call_rationale
            call = a.decision.call if a.decision else None
            if call is not None:
                pill = _stance_pill(h, call.stance, a.lead_label, call.conviction)
                note, reason = f"filings-only call: {a.call_label} · ", call.rationale
            head = (h.raw("span", h.esc(ld.ticker), _class="tk") + pill +
                    h.tag("span", f"{note}comp {ld.composite:.0f}", _class="muted"))
            why = h.tag("div", reason, _class="why") if reason else ""
            rows.append(h.raw("div", h.raw("div", head, _class="call") + why, _class="call-row"))
        note = h.tag("p", "Comp ranks names for a deep dive; each call is the brief's own view. "
                     "Screen only — not advice.", _class="muted")
        return h.raw("div", "".join(rows) + note, _class="calls")

    def render_text(self, vm, detail):
        return []


# ---- Claude research (owns ALL qualitative content) ----
class _Research:
    id, title = "research", "Research"

    def applies(self, vm): return any(ld.assessment for ld in vm.leaders)

    def render_html(self, vm, h):
        cards = []
        for ld in vm.leaders:
            a = ld.assessment
            if not a:
                continue
            heading = h.raw("span", h.esc(ld.ticker), _class="tk") + " analysis"
            parts = [h.raw("h2", heading)]
            parts += _call_html(h, a, ld.composite)
            if a.takeaway:
                parts.append(h.tag("p", a.takeaway, _class="takeaway"))
            if a.bull_case:
                parts.append(h.raw("div", "<b>Bull:</b> " + h.esc(a.bull_case),
                                   _class="callout bull"))
            if a.bear_case:
                parts.append(h.raw("div", "<b>Bear:</b> " + h.esc(a.bear_case),
                                   _class="callout bear"))
            for label, items, cls, open_n in [("Red flags", a.red_flags, "flag", None),
                                              ("Risks", a.risks, "", _OPEN_RISKS),
                                              ("Exposures", a.exposures, "", None),
                                              ("Newly disclosed risks", a.added_risks, "", None)]:
                if items:
                    parts.append(_findings_block(h, label, items, cls, open_n))
            if a.change_my_mind:
                lis = "".join(h.tag("li", x) for x in a.change_my_mind)
                parts.append(h.raw("div", h.tag("b", "What would change my mind") +
                                   h.raw("ul", lis), _class="block"))
            parts += [html(h, s) for s, html, _ in _vendor_sections(a)]
            if a.reconciliation:
                lis = "".join(h.raw("li", h.esc(f"{c.signal}: {c.tension}") +
                                    _evidence_html(h, c.status, c.filing_says, c.source))
                              for c in a.reconciliation)
                parts.append(_fold(h, "Reconciliation vs. score", h.raw("ul", lis),
                                   [c.status for c in a.reconciliation]))
            if a.moat or a.moat_sources:
                parts.append(_fold(h, "Moat", (h.tag("p", a.moat) if a.moat else "") +
                                   (_findings_list(h, a.moat_sources) if a.moat_sources else ""),
                                   [f.status for f in a.moat_sources]))
            if a.business_model:
                parts.append(_fold(h, "Business model", h.tag("p", a.business_model)))
            if a.capital_allocation or a.management_findings:
                body = h.tag("p", a.capital_allocation) if a.capital_allocation else ""
                if a.management_findings:
                    body += _findings_block(h, "Management findings", a.management_findings)
                parts.append(_fold(h, "Capital allocation", body,
                                   [f.status for f in a.management_findings]))
            if a.capital_allocation_computed:
                from ...research.capital_allocation import HEADING as CA_HEADING
                parts.append(_computed_html(h, CA_HEADING, a.capital_allocation_computed))
            if a.roic_persistence:
                parts.append(_persistence_html(h, a.roic_persistence))
            footer = _evidence_counts(a)
            if footer:
                parts.append(h.tag("p", footer, _class="muted"))
            cards.append(h.raw("div", "".join(parts), _class="card"))
        return "".join(cards)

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
    id, title = "macro", "Regime"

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
        return h.tag("div", self._line(vm.macro), _class="macro")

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
        """In HTML the glossary folds under the leaderboard's flag chips; it stands alone only
        on a report without a leaderboard (a holdings-only report)."""
        return self.applies(vm) and not vm.leaders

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


SECTIONS: list[Section] = [_MacroHeader(), _Calls(), _Leaderboard(), _Fundamentals(), _Research(),
                           _DeepBlock(), _Portfolio(), _Glossary(), _Footer()]


def render_html_body(vm: ReportVM) -> str:
    h = HtmlBuilder()
    out = []
    for s in SECTIONS:
        if getattr(s, "html_applies", s.applies)(vm):
            label = h.raw("div", h.esc(s.title), _class="sec-label")
            out.append(h.raw("section", label + s.render_html(vm, h), _class="sec"))
    return "".join(out)


def render_text(vm: ReportVM, detail: Detail) -> str:
    lines = [f"📊 Shortlist — session {vm.session.isoformat()}", ""]
    for s in SECTIONS:
        if s.applies(vm):
            lines += s.render_text(vm, detail)
    return "\n".join(lines)
