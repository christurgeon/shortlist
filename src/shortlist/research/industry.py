"""The "Industry and expectations" section of a `/deep` brief: types, checks, rendering.

Pure, no I/O. The model only reads filings (research/industry_fetch.py); this module decides
what may be shown. Authority: docs/RESEARCH.md → The industry and expectations section.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field, fields
from datetime import date
from typing import Any, NamedTuple, Optional

from . import guidance_text as gt
from .grounding import _locate, _norm
from .models import ELISION, EightKText

SHOWN, NOT_SHOWN, UNAVAILABLE = "shown", "not_shown", "unavailable"
HEADING = "Industry and expectations — from filings and vendor data, not a forecast"
TOPICS = ("demand", "pricing", "costs", "share", "outlook")
NO_OWN_TEXT = "No recent 8-K text of this company was found, so its guidance is not known."
NO_GUIDANCE_TEXT = "The recent 8-K text gives no guidance that could be checked."
NOTHING_TEXT = "Not shown: no statement in the recent 8-K filings passed the checks."

_QUOTE_MIN_WORDS = 5
_MIN_COMPANIES = 2
_QUOTE_SPAN_CHARS = 600          # how far from its quote a value can be printed
_RESULTS_ITEM = "2.02"           # the 8-K item of an earnings release


@dataclass
class IndustryPoint:
    ticker: str
    topic: str
    point: str
    quote: str


@dataclass
class GuidanceRow:
    metric: str
    kind: str                    # revenue | eps_gaap | eps_adjusted | other
    period: str
    period_end: str              # ISO date or ""
    period_type: str             # quarter | year | ""
    current: str
    previous: str
    change: str                  # raised | cut | reaffirmed | midpoint unchanged | new | unknown
    basis: str
    quote: str
    consensus: str = ""
    filed: str = ""              # filing date of the newest document that gives `current`
    stale_since: str = ""        # `filed`, when a newer earnings release does not repeat it


@dataclass
class IndustrySection:
    status: str = UNAVAILABLE
    text: str = ""
    as_of: str = ""
    read: str = ""
    points: list[IndustryPoint] = field(default_factory=list)
    guidance: list[GuidanceRow] = field(default_factory=list)
    company_vs_industry: str = ""
    companies: list[str] = field(default_factory=list)
    dropped_points: int = 0
    dropped_rows: int = 0
    hidden_rows: int = 0         # valid rows over the display limit
    context: list[str] = field(default_factory=list)
    model: str = ""
    cost_usd: float = 0.0
    fingerprint: str = ""
    retry: bool = False          # something could not be read; the next /deep tries again


# ---------------------------------------------------------------- the checks

class _Doc(NamedTuple):
    filed: str
    items: str
    text: str
    figures: list[gt.Figure]


class _Value(NamedTuple):
    text: str
    figures: list[gt.Figure]


def _value(text: str) -> _Value:
    return _Value(_norm(text), gt.figures(_norm(text)))


def _clean(v: Any) -> str:
    return " ".join(str(v).split()) if isinstance(v, (str, int, float)) else ""


def _quote(v: Any) -> str:
    return _clean(v).strip('"“”')


def _in(quote: str, doc: _Doc) -> bool:
    return (len(quote.split()) >= _QUOTE_MIN_WORDS
            and _locate(_norm(quote), [("", doc.text)]) is not None)


def _docs(texts: list[EightKText]) -> list[_Doc]:
    """Newest first. Text was omitted at each ELISION, so no quote may cross one."""
    docs = [_Doc(t.filed, t.items, n, gt.figures(n))
            for t in texts for piece in t.text.split(ELISION) for n in [_norm(piece)]]
    return sorted(docs, key=lambda d: d.filed, reverse=True)


_TOTAL_REVENUE_RE = re.compile(
    r"(?:(?:total|net|consolidated|company|gaap) )*(?:revenues?|net sales|sales)(?: growth)?")
_QUALIFIER = (r"(?:year[- ](?:over|on)[- ]year|yoy|gaap|reported|total|company|consolidated"
              r"|(?:in )?(?:\$ ?)?(?:millions|billions|thousands))")
_QUALIFIER_RE = re.compile(rf"\s*\({_QUALIFIER}(?:,\s*{_QUALIFIER})*\)")


def _kind(metric: str, claimed: str) -> str:
    """The model's `kind`, corrected where the metric's own name settles it. A segment's
    revenue must never be compared with consensus for the company."""
    name = _QUALIFIER_RE.sub("", _norm(metric)).strip()
    if _TOTAL_REVENUE_RE.fullmatch(name):
        return "revenue"
    if not gt.EPS_RE.search(name) or claimed not in ("eps_gaap", "eps_adjusted"):
        return "other"
    if re.search(r"non-gaap|adjusted|core", name):
        return "eps_adjusted"
    return "eps_gaap" if "gaap" in name else claimed


def _around(doc: _Doc, span: tuple[int, int]) -> str:
    """The text that names the metric of a value: a label is before it, or just after."""
    return doc.text[max(0, span[0] - 250):span[1] + 80]


def _places(doc: _Doc, value: _Value, metric: str, period: Optional[gt.Period], *,
            strict: bool) -> list[tuple[int, int]]:
    """Where `doc` prints the value for this metric and this fiscal period."""
    return [span for span in gt.find_value(doc.text, doc.figures, value.text, value.figures)
            if gt.period_fits(doc.text, span, period, strict=strict)
            and gt.names_metric(metric, _around(doc, span))]


def _quoted_value(doc: _Doc, quote: str, value: _Value, metric: str,
                  period: Optional[gt.Period]) -> bool:
    """True when the value is printed at the quote. A quote that has figures of its own must
    contain the value, or it supports another number."""
    q = _norm(quote)
    at = [m.start() for m in re.finditer(re.escape(q), doc.text)]
    if not value.figures:
        return value.text in doc.text
    own = [f for f in gt.figures(q) if f.kind]
    printed = {(abs(f.value), f.kind == "%") for f in own}
    units = {f.kind == "%" for f in value.figures}
    if own and not any(all((abs(f.value), u) in printed for f in value.figures
                           if (f.kind == "%") == u) for u in units):
        return False
    return any(s <= i + len(q) + _QUOTE_SPAN_CHARS and e >= i - _QUOTE_SPAN_CHARS
               for s, e in _places(doc, value, metric, period, strict=False) for i in at)


def _row_period(row: GuidanceRow) -> Optional[gt.Period]:
    return gt.period_of(_norm(row.period), row.period_type)


def _row(raw: Any, docs: list[_Doc], fy_end: Optional[date]) -> Optional[GuidanceRow]:
    """The row when its quote and its current value are in one of the company's documents.
    An empty `period_end` is computed from the label and `fy_end` when both are clear."""
    if not isinstance(raw, dict):
        return None
    g = {k: _clean(raw.get(k)) for k in ("metric", "kind", "period", "period_end",
                                         "period_type", "current", "previous", "change", "basis")}
    quote = _quote(raw.get("quote"))
    if not g["metric"] or not g["period"] or not g["current"]:
        return None
    end = g["period_end"] if re.fullmatch(r"\d{4}-\d{2}-\d{2}", g["period_end"]) else ""
    row = GuidanceRow(
        metric=g["metric"], kind=_kind(g["metric"], g["kind"].lower()), period=g["period"],
        period_end=end, period_type=g["period_type"] if g["period_type"] in ("quarter", "year")
        else "", current=g["current"], previous=g["previous"], change=g["change"].lower(),
        basis=g["basis"], quote=quote)
    computed = None if end else gt.fiscal_period_end(_norm(row.period), row.period_type, fy_end)
    # A computed end means that the label names a period.
    if computed is not None and (named := _row_period(row)) is not None:
        row.period_end = computed.isoformat()
        row.period_type = row.period_type or named.kind
    metric, period, value = _norm(row.metric), _row_period(row), _value(row.current)
    source = next((d for d in docs if _in(quote, d)
                   and _quoted_value(d, quote, value, metric, period)), None)
    if source is None:
        return None
    # A newer document that repeats the value as current guidance makes it current.
    row.filed = next((d.filed for d in docs if d.filed > source.filed and any(
        not gt.is_earlier_guidance(d.text, span)
        for span in _places(d, value, metric, period, strict=True))), source.filed)
    return row


def _is_replaced(row: GuidanceRow, docs: list[_Doc]) -> bool:
    """True when a later document withdraws guidance, or gives another value for the same
    metric and fiscal period."""
    metric, period = _norm(row.metric), _row_period(row)
    rates = {f.kind == "%" for f in gt.figures(_norm(row.current)) if f.kind}
    for doc in (d for d in docs if d.filed > row.filed):
        if gt.WITHDRAWN_RE.search(doc.text):
            return True
        for f in doc.figures:
            span = (f.start, f.end)
            if (f.kind and (f.kind == "%") in rates
                    and gt.names_metric(metric, _around(doc, span), every=True)
                    and gt.period_fits(doc.text, span, period, strict=True)
                    and not gt.is_earlier_guidance(doc.text, span)):
                return True
    return False


def _merge(rows: list[GuidanceRow]) -> list[GuidanceRow]:
    """One row per metric and period: the newest filing's value, with the one before it as
    `previous`."""
    out: dict[tuple, GuidanceRow] = {}
    for i, row in enumerate(sorted(rows, key=lambda r: r.filed)):
        key = (_norm(row.metric), _row_period(row) or _norm(row.period))
        other = out.get(key)
        if other is not None and other.filed == row.filed:
            key = (*key, i)
        elif other is not None:
            row.previous = other.current
        out[key] = row
    return list(out.values())


def _check_previous(row: GuidanceRow, docs: list[_Doc]) -> None:
    """Blank `previous` unless an own document gives it as guidance for the same metric and
    period, then set `change`."""
    metric, period, value = _norm(row.metric), _row_period(row), _value(row.previous)
    supported = any(
        doc.filed < row.filed or gt.is_earlier_guidance(doc.text, span)
        for doc in docs if doc.filed <= row.filed
        for span in _places(doc, value, metric, period, strict=True))
    if not supported:
        row.previous = ""
    computed = gt.direction(_norm(row.current), value.text, metric) if row.previous else ""
    stated = gt.stated_change(_norm(row.quote), metric)
    row.change = computed or (stated if stated == row.change else
                              "new" if row.change == "new" else "unknown")


def _rank(row: GuidanceRow) -> int:
    if row.kind == "revenue":
        return 0
    if row.kind.startswith("eps"):
        return 1
    return 2 if row.change in ("raised", "cut") else 3


def build(payload: Any, own: list[EightKText], others: dict[str, list[EightKText]],
          cfg: dict, *, fy_end: Optional[date] = None) -> IndustrySection:
    """The section that the filings support. `fy_end` is the last day of a fiscal year of the
    company, or None. Raises ValueError on an answer without the two lists, so that the caller
    can ask again."""
    industry = payload.get("industry") if isinstance(payload, dict) else None
    raw_points = industry.get("points") if isinstance(industry, dict) else None
    raw_rows = payload.get("guidance") if isinstance(payload, dict) else None
    if (not isinstance(industry, dict) or not isinstance(raw_points, list)
            or not isinstance(raw_rows, list)):
        raise ValueError("no 'points' or 'guidance' list")
    s = IndustrySection(status=SHOWN, companies=list(others))

    other_docs = {t.upper(): _docs(texts) for t, texts in others.items()}
    for p in raw_points:
        p = p if isinstance(p, dict) else {}
        ticker, quote, text = (_clean(p.get("ticker")).upper(), _quote(p.get("quote")),
                               _clean(p.get("point")))
        if not text or not any(_in(quote, d) for d in other_docs.get(ticker, [])):
            s.dropped_points += 1
            continue
        topic = _clean(p.get("topic")).lower()
        s.points.append(IndustryPoint(ticker, topic if topic in TOPICS else "other", text, quote))
    if len({p.ticker for p in s.points}) >= _MIN_COMPANIES:
        s.read = _clean(industry.get("read"))
        s.company_vs_industry = _clean(payload.get("company_vs_industry"))
    else:
        s.points = []

    docs = _docs(own)
    checked = [r for raw in raw_rows if (r := _row(raw, docs, fy_end)) is not None]
    merged = _merge(checked)
    current = [r for r in merged if not _is_replaced(r, docs)]
    s.dropped_rows = len(raw_rows) - len(checked) + len(merged) - len(current)
    results = max((d.filed for d in docs if _RESULTS_ITEM in d.items), default="")
    for r in current:
        _check_previous(r, docs)
        r.stale_since = r.filed if r.filed < results else ""
    limit = max(1, int(cfg["max_guidance_rows"]))
    current.sort(key=_rank)
    s.guidance, s.hidden_rows = current[:limit], max(0, len(current) - limit)
    if not s.guidance:
        s.context.append(NO_GUIDANCE_TEXT if own else NO_OWN_TEXT)
    if not s.points and not s.guidance:
        s.status, s.text = NOT_SHOWN, NOTHING_TEXT
    return s


# ---------------------------------------------------------------- rendering

READ_NOTE = ("The model wrote these sentences from the quotes below. Code checked the quotes and "
             "the guidance figures, not the sentences.")
NO_READ_TEXT = "No industry read: fewer than two other companies had a statement that passed the checks."
NOT_READ_TEXT = "No industry read: the 8-K filings of the chosen companies could not be read."
TABLE_HEAD = ("Metric", "Period", "Now", "Before", "Change", "Consensus")
NOT_FOUND = "not found"


def table_row(g: GuidanceRow) -> tuple[str, ...]:
    """The cells under `TABLE_HEAD`."""
    change = g.change.upper() if g.change in ("raised", "cut") else g.change
    current = f"{g.current} (as of {g.stale_since})" if g.stale_since else g.current
    return (g.metric, g.period, current, g.previous or NOT_FOUND, change, g.consensus or "—")


def row_note(g: GuidanceRow) -> str:
    return f"Basis: {(g.basis or 'not stated').rstrip('.')}."


def no_read_text(s: IndustrySection) -> str:
    return NOT_READ_TEXT if s.retry else NO_READ_TEXT


def closing_notes(s: IndustrySection) -> list[str]:
    """What the reader does not see, and the companies read."""
    out = [f"Companies read: {', '.join(s.companies)}."] if s.companies else []
    if s.hidden_rows:
        out.append(f"{s.hidden_rows} more guidance row(s) are not shown.")
    if s.dropped_points or s.dropped_rows:
        out.append(f"Dropped because the filing text did not support them: {s.dropped_points} "
                   f"industry point(s), {s.dropped_rows} guidance row(s).")
    return out


def _cell(text: str) -> str:
    return text.replace("|", "\\|")


def markdown_lines(s: Optional[IndustrySection]) -> list[str]:
    if s is None:
        return []
    lines = ["", f"## {HEADING}"]
    if s.status != SHOWN:
        return lines + [f"_{s.text}_"]
    lines.append(f"_As of {s.as_of or '?'}. {READ_NOTE}_")
    if s.points:
        lines += ["", s.read] if s.read else []
        for p in s.points:
            lines += [f"- **{p.ticker}** ({p.topic}): {p.point}", f"  > {p.quote}"]
    else:
        lines.append(f"_{no_read_text(s)}_")
    if s.guidance:
        lines += ["", f"| {' | '.join(TABLE_HEAD)} |", "|---" * len(TABLE_HEAD) + "|"]
        lines += [f"| {' | '.join(_cell(c) for c in table_row(g))} |" for g in s.guidance]
        lines.append("")
        for g in s.guidance:
            lines += [f"- {g.metric}, {g.period}. {row_note(g)}", f"  > {g.quote}"]
    if s.company_vs_industry:
        lines += ["", f"**Shared with the industry?** {s.company_vs_industry}"]
    if s.context:
        lines += ["", *(f"- {c}" for c in s.context)]
    return lines + ["", *(f"_{n}_" for n in closing_notes(s))]


def text_lines(s: Optional[IndustrySection]) -> list[str]:
    if s is None:
        return []
    if s.status != SHOWN:
        return [f"   🏭 Industry and expectations: {s.text}"]
    out = ["   🏭 Industry and expectations (not a forecast):"]
    if s.read:
        out.append(f"      {s.read}")
    for g in s.guidance:
        metric, period, now, before, change, consensus = table_row(g)
        out.append(f"      {metric}, {period}: {now}; before: {before}; {change}"
                   + (f"; consensus {consensus}" if g.consensus else ""))
    return out


# ---------------------------------------------------------------- the record

def _load(cls: type, raw: Any) -> list:
    names = [f.name for f in fields(cls)]
    return [cls(**{n: _clean(r.get(n)) for n in names})
            for r in (raw if isinstance(raw, list) else []) if isinstance(r, dict)]


def _num(v: Any, kind: type) -> Any:
    return kind(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else kind(0)


def _strings(v: Any) -> list[str]:
    return [_clean(x) for x in v] if isinstance(v, list) else []


def from_record(rec: Any) -> Optional[IndustrySection]:
    """The section from its stored record; None without one. Never raises."""
    if not isinstance(rec, dict) or not rec.get("status"):
        return None
    texts = {k: _clean(rec.get(k)) for k in ("status", "text", "as_of", "read",
                                             "company_vs_industry", "model", "fingerprint")}
    counts = {k: _num(rec.get(k), int) for k in ("dropped_points", "dropped_rows", "hidden_rows")}
    return IndustrySection(
        **texts, **counts, retry=rec.get("retry") is True, cost_usd=_num(rec.get("cost_usd"), float),
        points=_load(IndustryPoint, rec.get("points")),
        guidance=_load(GuidanceRow, rec.get("guidance")),
        companies=_strings(rec.get("companies")), context=_strings(rec.get("context")))
