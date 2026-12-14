"""The "Industry and expectations" section of a `/deep` brief: types, checks, rendering.

Pure, no I/O. The model only reads filings (research/industry_fetch.py); this module decides
what may be shown. Authority: docs/RESEARCH.md → The industry and expectations section.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field, fields
from typing import Any, NamedTuple, Optional

from .assess import _locate, _norm
from .models import ELISION, EightKText

SHOWN, NOT_SHOWN, UNAVAILABLE = "shown", "not_shown", "unavailable"
HEADING = "Industry and expectations — from filings and vendor data, not a forecast"
TOPICS = ("demand", "pricing", "costs", "share", "outlook")
NO_GUIDANCE_TEXT = "The recent 8-K text gives no guidance that could be checked."
NOTHING_TEXT = "Not shown: no statement in the recent 8-K filings passed the checks."

_QUOTE_MIN_WORDS = 5
_MIN_COMPANIES = 2
# All figures of one value must sit this close together in the filing. It stops a range from
# being assembled out of unrelated numbers.
_FIGURE_SPAN_CHARS = 600
_STALE_SPAN_CHARS = 200
# Two dollar means further apart than this do not have the same scale ("$23,081" in a table
# of millions against "$23.3 billion").
_MAX_SCALE_RATIO = 20.0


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
    change: str                  # raised | cut | reaffirmed | new | unknown
    basis: str
    quote: str
    consensus: str = ""
    filed: str = ""              # filing date of the document that holds `current`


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


# ---------------------------------------------------------------- figures

class Figure(NamedTuple):
    value: float                 # as printed, with an explicit sign or parentheses applied
    kind: str                    # "%" | "bps" | "$" | ""
    scale: float                 # 1.0 when the text states none
    start: int
    end: int
    linked: bool                 # the second end of a range that starts at the previous figure


_FIGURE_RE = re.compile(
    r"(?<![\w.])(?P<open>\$?\()?(?P<usd>\$)?\s?(?P<n>\d+(?:,\d{3})*(?:\.\d+)?)"
    r"(?P<p1>\s?(?:%|percent))?(?P<close>\))?(?P<p2>\s?(?:%|percent))?"
    r"(?:\s?(?P<unit>trillion|billion|million|thousand|bps|basis points|bn|mm|[bmk](?!\w)))?"
    r"|\bflat\b")
_SCALES = {"trillion": 1e12, "billion": 1e9, "bn": 1e9, "b": 1e9, "million": 1e6, "mm": 1e6,
           "m": 1e6, "thousand": 1e3, "k": 1e3}
_RANGE_GAP_RE = re.compile(r"\s*(?:to|-|and|through)\s*")
# A dash after a figure separates a range; anywhere else it is a minus sign.
_RANGE_DASH_RE = re.compile(r"(?:[\d%)]|\d\s?[bmk]|illion|percent)\s*-$")


def figures(text: str) -> list[Figure]:
    """Every figure in `text`, which must already be `_norm`alized. The two ends of a range
    share a unit that is printed only once."""
    out: list[Figure] = []
    for m in _FIGURE_RE.finditer(text):
        if m.group("n") is None:
            out.append(Figure(0.0, "%", 1.0, m.start(), m.end(), False))
            continue
        value = float(m.group("n").replace(",", ""))
        before = text[:m.start()]
        minus = before.endswith("-") and not _RANGE_DASH_RE.search(before[-12:])
        if minus or (m.group("open") and m.group("close")):
            value = -value
        unit = m.group("unit") or ""
        kind = ("%" if m.group("p1") or m.group("p2") else
                "bps" if unit in ("bps", "basis points") else
                "$" if m.group("usd") or (m.group("open") or "").startswith("$") or unit else "")
        linked = bool(out) and bool(_RANGE_GAP_RE.fullmatch(text[out[-1].end:m.start()]))
        fig = Figure(value, kind, _SCALES.get(unit, 1.0), m.start(), m.end(), linked)
        if linked:
            prev = out[-1]
            if not prev.kind or not fig.kind:
                shared = prev.kind or fig.kind
                prev, fig = prev._replace(kind=shared), fig._replace(kind=shared)
            if prev.kind == fig.kind and prev.scale == 1.0:
                prev = prev._replace(scale=fig.scale)
            out[-1] = prev
        out.append(fig)
    return out


def _holds(doc: list[Figure], wanted: list[Figure]) -> bool:
    """True when `doc` prints every wanted figure, close together. A percentage matches only
    a percentage."""
    def same(a: Figure, b: Figure) -> bool:
        return a.value == b.value and (a.kind == "%") == (b.kind == "%")

    if not wanted:
        return False
    return any(all(any(same(d, w) and abs(d.start - anchor.start) <= _FIGURE_SPAN_CHARS
                       for d in doc) for w in wanted)
               for anchor in doc if same(anchor, wanted[0]))


_NEGATIVE_RE = re.compile(
    r"\b(?:down|declin\w*|decreas\w*|negative|loss(?:es)?(?! ratio| adjustment| expense))\b")
_NEGATIVE_AFTER_RE = re.compile(r"\s*(?:year-over-year |yoy )?(?:declin|decreas)\w*")


def _first_ranges(text: str, metric: str) -> dict[str, tuple[float, bool]]:
    """Per unit: (mean of the first range, whether a scale is stated). A figure that the words
    call a decline or a loss is negative."""
    figs = figures(text)
    out: dict[str, tuple[float, bool]] = {}
    for i, f in enumerate(figs):
        if f.kind in out:
            continue
        ends = [f]
        if i + 1 < len(figs) and figs[i + 1].linked and figs[i + 1].kind == f.kind:
            ends.append(figs[i + 1])
        mean = sum(e.value * e.scale for e in ends) / len(ends)
        lead = text[figs[i - 1].end if i else 0:f.start]
        words = (_NEGATIVE_RE.search(lead) or _NEGATIVE_RE.search(metric)
                 or _NEGATIVE_AFTER_RE.match(text[ends[-1].end:]))
        if words and all(e.value >= 0 for e in ends):
            mean = -mean
        out[f.kind] = (mean, f.scale != 1.0)
    return out


def _direction(current: str, previous: str, metric: str) -> str:
    """raised | cut | reaffirmed, or "" when the two values cannot be compared."""
    metric = _norm(metric)
    now, before = _first_ranges(_norm(current), metric), _first_ranges(_norm(previous), metric)
    signs = set()
    for kind in now.keys() & before.keys():
        (a, a_scaled), (b, b_scaled) = now[kind], before[kind]
        if a_scaled != b_scaled and a and b:
            ratio = abs(a / b)
            if not 1 / _MAX_SCALE_RATIO < ratio < _MAX_SCALE_RATIO:
                return ""
        gap = a - b
        signs.add(0 if abs(gap) <= 1e-9 * max(abs(a), abs(b), 1.0) else 1 if gap > 0 else -1)
    if not signs or signs >= {1, -1}:
        return ""
    return "raised" if 1 in signs else "cut" if -1 in signs else "reaffirmed"


_OUTLOOK_RE = re.compile(r"guidance|outlook|forecast|expectation|target|range")
_SAYS = {"raised": re.compile(r"\brais(?:e|es|ed|ing)\b"),
         "reaffirmed": re.compile(r"\b(?:reaffirm|reiterat|maintain)")}
# These words are also used for the business itself ("revenue increased"), so they count only
# beside a word for guidance.
_SAYS_OF_OUTLOOK = {"raised": re.compile(r"\bincreas(?:e|es|ed|ing)\b"),
                    "cut": re.compile(r"\b(?:lower(?:s|ed|ing)|reduc(?:e|es|ed|ing)|cut(?:s|ting)?"
                                      r"|decreas(?:e|es|ed|ing))\b")}


def _stated(change: str, quote: str) -> str:
    """The model's `change` when the quote itself says it, else "unknown"."""
    if change == "new":
        return "new"
    q = _norm(quote)
    if change in _SAYS and _SAYS[change].search(q):
        return change
    if change in _SAYS_OF_OUTLOOK and _SAYS_OF_OUTLOOK[change].search(q) and _OUTLOOK_RE.search(q):
        return change
    return "unknown"


# ---------------------------------------------------------------- the checks

class _Doc(NamedTuple):
    filed: str
    text: str
    figures: list[Figure]


def _clean(v: Any) -> str:
    return " ".join(str(v).split()) if isinstance(v, (str, int, float)) else ""


def _quote(v: Any) -> str:
    return _clean(v).strip('"“”')


def _in(quote: str, doc: _Doc) -> bool:
    return (len(quote.split()) >= _QUOTE_MIN_WORDS
            and _locate(_norm(quote), [("", doc.text)]) is not None)


def _docs(texts: list[EightKText]) -> list[_Doc]:
    """Newest first. Text was omitted at each ELISION, so no quote may cross one."""
    docs = [_Doc(t.filed, n, figures(n))
            for t in texts for piece in t.text.split(ELISION) for n in [_norm(piece)]]
    return sorted(docs, key=lambda d: d.filed, reverse=True)


_TOTAL_REVENUE_RE = re.compile(
    r"(?:(?:total|net|consolidated|company|gaap) )*(?:revenues?|net sales|sales)(?: growth)?")
_EPS_RE = re.compile(r"\beps\b|per (?:diluted |common )?share|earnings per")


def _kind(metric: str, claimed: str) -> str:
    """The model's `kind`, corrected where the metric's own name settles it. A segment's
    revenue must never be compared with consensus for the company."""
    name = re.sub(r"\s*\([^)]*\)", "", _norm(metric)).strip()
    if _TOTAL_REVENUE_RE.fullmatch(name):
        return "revenue"
    if not _EPS_RE.search(name) or claimed not in ("eps_gaap", "eps_adjusted"):
        return "other"
    if re.search(r"non-gaap|adjusted|core", name):
        return "eps_adjusted"
    return "eps_gaap" if "gaap" in name else claimed


def _row(raw: Any, docs: list[_Doc]) -> Optional[GuidanceRow]:
    """The row when its quote and its current value are in one of the company's documents."""
    if not isinstance(raw, dict):
        return None
    g = {k: _clean(raw.get(k)) for k in ("metric", "kind", "period", "period_end",
                                         "period_type", "current", "previous", "change", "basis")}
    quote = _quote(raw.get("quote"))
    if not g["metric"] or not g["period"] or not g["current"]:
        return None
    wanted = figures(_norm(g["current"]))
    for doc in docs:
        if _in(quote, doc) and (_holds(doc.figures, wanted) if wanted
                                else _norm(g["current"]) in doc.text):
            break
    else:
        return None
    end = g["period_end"] if re.fullmatch(r"\d{4}-\d{2}-\d{2}", g["period_end"]) else ""
    return GuidanceRow(
        metric=g["metric"], kind=_kind(g["metric"], g["kind"].lower()), period=g["period"],
        period_end=end, period_type=g["period_type"] if g["period_type"] in ("quarter", "year")
        else "", current=g["current"], previous=g["previous"], change=g["change"].lower(),
        basis=g["basis"], quote=quote, filed=_newest_filed(docs, wanted) or doc.filed)


def _newest_filed(docs: list[_Doc], wanted: list[Figure]) -> str:
    """The date of the newest document that repeats the value, or "" when its figures are too
    common to identify it."""
    if len(wanted) < 3 and not any(len(f"{abs(f.value):g}".replace(".", "")) >= 3 for f in wanted):
        return ""
    return next((d.filed for d in docs if _holds(d.figures, wanted)), "")


_WEAK_WORDS = {"gaap", "non", "growth", "total", "full", "year", "the", "of", "in"}


def _is_stale(row: GuidanceRow, docs: list[_Doc]) -> bool:
    """True when a later document guides the same metric and period without this value."""
    words = set(re.findall(r"[a-z]+", _norm(row.metric))) - _WEAK_WORDS
    years = re.findall(r"20\d\d", row.period)
    if not words or not years:
        return False
    wanted = figures(_norm(row.current))
    for doc in docs:
        if doc.filed <= row.filed or _holds(doc.figures, wanted):
            continue
        for m in re.finditer("|".join(f"{y}|fy ?{y[2:]}" for y in years), doc.text):
            lo, hi = max(0, m.start() - _STALE_SPAN_CHARS), m.end() + _STALE_SPAN_CHARS
            near = doc.text[lo:hi]
            if (all(w in near for w in words) and re.search(r"expect|guidance|outlook", near)
                    and any(lo <= f.start < hi and f.kind for f in doc.figures)):
                return True
    return False


def _merge(rows: list[GuidanceRow]) -> list[GuidanceRow]:
    """One row per metric and period: the newest filing's value, with the older one as
    `previous`."""
    out: dict[tuple, GuidanceRow] = {}
    for i, row in enumerate(rows):
        key = (_norm(row.metric), _norm(row.period))
        other = out.get(key)
        if other is None:
            out[key] = row
        elif other.filed == row.filed:
            out[(*key, i)] = row
        else:
            new, old = (row, other) if row.filed > other.filed else (other, row)
            new.previous = old.current
            out[key] = new
    return list(out.values())


def _check_previous(row: GuidanceRow, docs: list[_Doc]) -> None:
    """Blank `previous` unless a document supports it, then set `change`."""
    wanted = figures(_norm(row.previous))
    # The current value repeated as `previous` is in the current document by definition, so
    # only an older document can support it.
    same = [(f.value, f.kind) for f in wanted] == [
        (f.value, f.kind) for f in figures(_norm(row.current))]
    usable = [d for d in docs if d.filed < row.filed or (d.filed == row.filed and not same)]
    if not any(_holds(d.figures, wanted) for d in usable):
        row.previous = ""
    computed = _direction(row.current, row.previous, row.metric) if row.previous else ""
    row.change = computed or _stated(row.change, row.quote)


def _rank(row: GuidanceRow) -> int:
    if row.kind == "revenue":
        return 0
    if row.kind.startswith("eps"):
        return 1
    return 2 if row.change in ("raised", "cut") else 3


def build(payload: Any, own: list[EightKText], others: dict[str, list[EightKText]],
          cfg: dict) -> IndustrySection:
    """The section that the filings support. Raises ValueError on an answer without the two
    lists, so that the caller can ask again."""
    industry = payload.get("industry") if isinstance(payload, dict) else None
    raw_points = industry.get("points") if isinstance(industry, dict) else None
    raw_rows = payload.get("guidance") if isinstance(payload, dict) else None
    if not isinstance(raw_points, list) or not isinstance(raw_rows, list):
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
    checked = [r for raw in raw_rows if (r := _row(raw, docs)) is not None]
    merged = _merge(checked)
    current = [r for r in merged if not _is_stale(r, docs)]
    s.dropped_rows = len(raw_rows) - len(checked) + len(merged) - len(current)
    for r in current:
        _check_previous(r, docs)
    limit = max(1, int(cfg["max_guidance_rows"]))
    current.sort(key=_rank)
    s.guidance, s.hidden_rows = current[:limit], max(0, len(current) - limit)
    if not s.guidance:
        s.context.append(NO_GUIDANCE_TEXT)
    if not s.points and not s.guidance:
        s.status, s.text = NOT_SHOWN, NOTHING_TEXT
    return s


# ---------------------------------------------------------------- rendering

READ_NOTE = ("The model wrote these sentences from the quotes below. Code checked the quotes and "
             "the guidance figures, not the sentences.")
NO_READ_TEXT = "No industry read: fewer than two other companies had a statement that passed the checks."
TABLE_HEAD = ("Metric", "Period", "Now", "Before", "Change", "Consensus")
NOT_FOUND = "not found"


def table_row(g: GuidanceRow) -> tuple[str, ...]:
    """The cells under `TABLE_HEAD`."""
    change = g.change.upper() if g.change in ("raised", "cut") else g.change
    return (g.metric, g.period, g.current, g.previous or NOT_FOUND, change, g.consensus or "—")


def row_note(g: GuidanceRow, s: IndustrySection) -> str:
    """The basis, and the filing date when a newer filing exists in the section."""
    newest = max((r.filed for r in s.guidance), default="")
    older = f" From the older 8-K filed {g.filed}." if g.filed and g.filed < newest else ""
    return f"Basis: {(g.basis or 'not stated').rstrip('.')}.{older}"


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
        lines.append(f"_{NO_READ_TEXT}_")
    if s.guidance:
        lines += ["", f"| {' | '.join(TABLE_HEAD)} |", "|---" * len(TABLE_HEAD) + "|"]
        lines += [f"| {' | '.join(_cell(c) for c in table_row(g))} |" for g in s.guidance]
        lines.append("")
        for g in s.guidance:
            lines += [f"- {g.metric}, {g.period}. {row_note(g, s)}", f"  > {g.quote}"]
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
        **texts, **counts, cost_usd=_num(rec.get("cost_usd"), float),
        points=_load(IndustryPoint, rec.get("points")),
        guidance=_load(GuidanceRow, rec.get("guidance")),
        companies=_strings(rec.get("companies")), context=_strings(rec.get("context")))
