"""Reading figures, fiscal periods and directions in filing text, for research/industry.py.

Every function expects `grounding._norm`alized text. The rule throughout: when the wording is not
plainly understood, answer "cannot tell". A wrong direction or period is worse than a gap.
"""
from __future__ import annotations

import calendar
import re
from datetime import date
from typing import Iterator, NamedTuple, Optional

# ---------------------------------------------------------------- figures


class Figure(NamedTuple):
    value: float                 # as printed, with an explicit sign or parentheses applied
    kind: str                    # "%" | "bps" | "$" | ""
    scale: float                 # 1.0 when the text states none
    start: int
    end: int
    linked: bool                 # the second end of a range that starts at the previous figure
    sign: str                    # "-" or "+" when a range gives this end its own sign word


_DOWN = (r"(?:down|lower|below|negative|declin(?:e|es|ed|ing)|decreas(?:e|es|ed|ing)|reduction"
         r"|fall|falls|contraction)")
_PER_SHARE = r"(?:per (?:diluted |common )?share)"
_FIGURE_RE = re.compile(
    r"(?<![\w.])(?P<open>\$?\()?(?P<usd>\$)?\s?(?P<n>\d+(?:,\d{3})*(?:\.\d+)?)"
    r"(?P<p1>\s?(?:%|percent))?(?P<close>\))?(?P<p2>\s?(?:%|percent))?"
    r"(?:\s?(?P<unit>trillion|billion|million|thousand|bps|basis points|bn|mm|[bmk](?!\w)))?"
    r"|\bflat\b")
_SCALES = {"trillion": 1e12, "billion": 1e9, "bn": 1e9, "b": 1e9, "million": 1e6, "mm": 1e6,
           "m": 1e6, "thousand": 1e3, "k": 1e3}
_GAP_RE = re.compile(
    rf"\s*(?:(?:growth|{_PER_SHARE})\s*)?(?P<word>to|-|through|and)"
    rf"(?:\s*(?P<down>-|(?:an? )?{_DOWN}(?: of| by)?)|\s*(?P<up>\+|up))?\s*")
# A dash after a figure separates a range; anywhere else it is a minus sign.
_RANGE_DASH_RE = re.compile(r"(?:[\d%)]|\d\s?[bmk]|illion|percent)\s*-$")


def figures(text: str) -> list[Figure]:
    """Every figure in `text`. The two ends of a range share a unit that is printed once."""
    out: list[Figure] = []
    for m in _FIGURE_RE.finditer(text):
        gap = _GAP_RE.fullmatch(text[out[-1].end:m.start()]) if out else None
        if gap and gap.group("word") == "and":
            before = text[out[-2].end if len(out) > 1 else 0:out[-1].start]
            gap = gap if "between" in before else None
        sign = "" if gap is None else "-" if gap.group("down") else "+" if gap.group("up") else ""
        if m.group("n") is None:
            out.append(Figure(0.0, "%", 1.0, m.start(), m.end(), gap is not None, sign))
            continue
        value = float(m.group("n").replace(",", ""))
        before = text[max(0, m.start() - 12):m.start()]
        if (before.endswith("-") and not _RANGE_DASH_RE.search(before)) or (
                m.group("open") and m.group("close")):
            value = -value
        unit = m.group("unit") or ""
        kind = ("%" if m.group("p1") or m.group("p2") else
                "bps" if unit in ("bps", "basis points") else
                "$" if m.group("usd") or (m.group("open") or "").startswith("$") or unit else "")
        fig = Figure(value, kind, _SCALES.get(unit, 1.0), m.start(), m.end(), gap is not None, sign)
        if fig.linked:
            prev = out[-1]
            if not prev.kind or not fig.kind:
                shared = prev.kind or fig.kind
                prev, fig = prev._replace(kind=shared), fig._replace(kind=shared)
            if prev.kind == fig.kind and prev.scale == 1.0:
                prev = prev._replace(scale=fig.scale)
            out[-1] = prev
        out.append(fig)
    return out


_DOWN_BEFORE_RE = re.compile(
    rf"\b{_DOWN}(?: (?:of|by|between|approximately|about|around|roughly|in|the|a|range))*\s*\(?$")
_DOWN_AFTER_RE = re.compile(rf"\s*(?:organic |year-over-year |yoy )?{_DOWN}\b")


def _pair_of(figs: list[Figure], i: int) -> bool:
    """True when figure `i` is the second end of a range in one unit."""
    return i > 0 and i < len(figs) and figs[i].linked and figs[i].kind == figs[i - 1].kind


def is_negative(text: str, figs: list[Figure], i: int) -> bool:
    """True when a printed sign, or for a rate the words beside it, make figure `i` negative."""
    f = figs[i]
    if f.value < 0 or f.sign == "-":
        return True
    if f.sign == "+" or f.kind not in ("%", "bps"):
        return False
    last = i + 1 if _pair_of(figs, i + 1) and not figs[i + 1].sign else i
    if _DOWN_AFTER_RE.match(text[figs[last].end:figs[last].end + 40]):
        return True
    if _pair_of(figs, i):
        return figs[i - 1].value != 0 and is_negative(text, figs, i - 1)
    start = max(figs[i - 1].end if i else 0, f.start - 60)
    return bool(_DOWN_BEFORE_RE.search(text[start:f.start]))


# ---------------------------------------------------------------- finding a value in a filing

_PAIR_SPAN = 80                  # a table can print other columns between the ends of a range
_VALUE_SPAN = 600                # all figures of one value
_RANGE_WORD_RE = re.compile(rf"\s*(?:{_PER_SHARE}\s*)?(?:to\b|-|through\b|and\b)")


def _same(text: str, figs: list[Figure], i: int, want_text: str, want: list[Figure], k: int) -> bool:
    d, w = figs[i], want[k]
    if abs(d.value) != abs(w.value) or (d.kind == "%") != (w.kind == "%"):
        return False
    if d.scale not in (1.0, w.scale):
        return False
    return (not d.value or d.value == w.value != abs(w.value)
            or is_negative(text, figs, i) == is_negative(want_text, want, k))


def _is_pair(text: str, figs: list[Figure], i: int, j: int) -> bool:
    """True when the filing prints figures `i` and `j` as the two ends of one range."""
    if j <= i or figs[j].start - figs[i].end > _PAIR_SPAN:
        return False
    if not _RANGE_WORD_RE.match(text[figs[i].end:]):
        return False
    # Two ranges in table columns print as "$20.12 to $22.88 to ... $20.36 ... $23.12".
    if i + 1 != j and _pair_of(figs, i + 1) and not _RANGE_WORD_RE.match(text[figs[i + 1].end:]):
        return False
    return not (_pair_of(figs, j) and j - 1 != i)


def find_value(text: str, figs: list[Figure], want_text: str, want: list[Figure]
               ) -> Iterator[tuple[int, int]]:
    """The places (start, end) where `text` prints every wanted figure close together, with the
    same sign, a compatible scale, and range ends that belong together."""
    def rest(at: list[int]) -> Optional[list[int]]:
        k = len(at)
        if k == len(want):
            return at
        for j in range(len(figs)):
            if (abs(figs[j].start - figs[at[0]].start) <= _VALUE_SPAN
                    and _same(text, figs, j, want_text, want, k)
                    and (not _pair_of(want, k) or _is_pair(text, figs, at[-1], j))):
                found = rest([*at, j])
                if found:
                    return found
        return None

    for i in range(len(figs)):
        at = rest([i]) if want and _same(text, figs, i, want_text, want, 0) else None
        if at:
            yield min(figs[j].start for j in at), max(figs[j].end for j in at)


# ---------------------------------------------------------------- fiscal periods

class Period(NamedTuple):
    kind: str                    # "quarter" | "year"
    quarter: int                 # 0 when not stated
    year: int                    # 0 when not stated


_ORDINALS = {"first": 1, "second": 2, "third": 3, "fourth": 4}
_PERIOD_RE = re.compile(
    r"\b(?P<ord>first|second|third|fourth)[- ](?:fiscal )?quarter"
    r"(?:,? (?:of )?(?:the )?(?:full |fiscal |calendar )*(?:year )?(?P<y1>20\d\d))?"
    r"|\b(?:q(?P<q1>[1-4])|(?P<q2>[1-4])q)(?:\s?(?:of )?(?:fiscal |fy\s?)?(?P<y2>20\d\d)"
    r"|\s?(?:fy\s?|')(?P<y3>\d\d)(?![\d.%]))?"
    r"|\b(?P<q>quarter)\b"
    r"|\b(?:full|fiscal|calendar)[- ](?:fiscal )?year(?:,? (?:fiscal )?(?P<y4>20\d\d))?"
    r"|\bfy\s?'?(?P<y5>20\d\d|\d\d)(?![\d.%])"
    r"|\bfiscal (?P<y6>20\d\d)"
    r"|\b(?:in|for|during|through) (?:calendar )?(?P<y7>20\d\d)\b"
    r"|\b(?P<y8>20\d\d) (?:full[- ]year |annual )?(?:guidance|outlook)"
    r"|\bannual\b")


def _period(m: re.Match) -> Period:
    g = m.groupdict()
    year = next((int(v) for k, v in g.items() if k.startswith("y") and v), 0)
    quarter = _ORDINALS.get(g["ord"] or "", 0) or int(g["q1"] or g["q2"] or 0)
    return Period("quarter" if quarter or g["q"] else "year", quarter,
                  year + 2000 if 0 < year < 100 else year)


def period_of(label: str, period_type: str = "") -> Optional[Period]:
    """The period that a guidance row's own label names, whatever the order of its parts."""
    found = [_period(m) for m in _PERIOD_RE.finditer(label)]
    bare = re.search(r"\b20\d\d\b", label)
    year = next((p.year for p in found if p.year), int(bare.group()) if bare else 0)
    quarters = [p for p in found if p.kind == "quarter"]
    if quarters or (not found and period_type == "quarter"):
        return Period("quarter", next((p.quarter for p in quarters if p.quarter), 0), year)
    return Period("year", 0, year) if found or year or period_type == "year" else None


def fiscal_period_end(label: str, period_type: str, fy_end: Optional[date]) -> Optional[date]:
    """The last day of the month that ends the fiscal period `label` names, given the day a
    fiscal year ends. A fiscal year is named by the year it ends in. None when the label has
    no year, names two periods, disagrees with `period_type`, or `fy_end` is None."""
    if fy_end is None:
        return None
    # A 52/53-week year that ends in a month's first week closes the month before.
    month = (fy_end.month - 2) % 12 + 1 if fy_end.day <= 7 else fy_end.month
    # Issuers name a year that ends in January by its start year or by its end year.
    if month == 1 or ("calendar" in label and month != 12):
        return None
    found = [_period(m) for m in _PERIOD_RE.finditer(label)]
    years = {p.year for p in found if p.year} | {int(y) for y in re.findall(r"\b20\d\d\b", label)}
    if len(years) != 1 or len({p.quarter for p in found if p.quarter}) > 1:
        return None
    p = period_of(label, period_type)
    if p is None or (p.kind == "quarter" and not p.quarter) or period_type not in ("", p.kind):
        return None
    y, m = divmod((p.year - 1) * 12 + month - 1 + 3 * (p.quarter or 4), 12)
    return date(y, m + 1, calendar.monthrange(y, m + 1)[1])


_SENTENCE_RE = re.compile(r"[.;]\s|•")
_PERIOD_NEXT_RE = re.compile(r"[^.;•\d]{0,20}?\b(?:for|in|during) (?:the |our |its )?")


def _period_at(text: str, start: int, end: int) -> Optional[Period]:
    """The fiscal period that the words around a value give it, or None."""
    after = _PERIOD_NEXT_RE.match(text, end)
    if after:
        for at in (after.end(), text.rfind(" ", end, after.end() - 1) + 1):
            m = _PERIOD_RE.match(text, at)
            if m:
                return _period(m)
    cuts = [m.end() for m in _SENTENCE_RE.finditer(text, 0, start)]
    left = cuts[-1] if cuts else 0
    stop = _SENTENCE_RE.search(text, end)
    for lo, hi, pick in ((left, start, -1), (end, stop.start() if stop else len(text), 0),
                         (max(0, start - _VALUE_SPAN), start, -1)):
        found = list(_PERIOD_RE.finditer(text, lo, hi))
        if found:
            return _period(found[pick])
    return None


def period_fits(text: str, span: tuple[int, int], want: Optional[Period], *, strict: bool) -> bool:
    """False when the filing gives the value another fiscal period. With `strict`, also when
    it gives none."""
    found = _period_at(text, *span)
    if found is None or want is None:
        return not strict
    return (found.kind == want.kind
            and not (found.quarter and want.quarter and found.quarter != want.quarter)
            and not (found.year and want.year and found.year != want.year))


# ---------------------------------------------------------------- metrics

EPS_RE = re.compile(rf"\beps\b|{_PER_SHARE}|earnings per")
_REVENUE_RE = re.compile(r"\brevenues?\b|\bsales\b")
_WEAK_WORDS = {"gaap", "non", "adjusted", "diluted", "basic", "growth", "total", "full", "year",
               "over", "the", "of", "in", "and", "per", "core", "organic"}


_ALIASES = {"capex": r"\bcapex\b|\bcapital\b", "capital": r"\bcapex\b|\bcapital\b",
            "fcf": r"\bfcf\b|\bfree cash flow"}


def _metric_tests(metric: str) -> list[re.Pattern]:
    if EPS_RE.search(metric):
        return [EPS_RE]
    words = [w for w in re.findall(r"[a-z]{2,}", metric) if w not in _WEAK_WORDS]
    return [_REVENUE_RE if _REVENUE_RE.fullmatch(w) else re.compile(_ALIASES.get(w, rf"\b{w}"))
            for w in words]


def names_metric(metric: str, text: str, *, every: bool = False) -> bool:
    """True when `text` has a word (`every`: all the words) of the metric's name. A name with
    only generic words matches anything, except with `every`."""
    tests = _metric_tests(metric)
    if not tests:
        return not every
    return (all if every else any)(t.search(text) for t in tests)


# ---------------------------------------------------------------- earlier guidance and changes

_EARLIER_RE = re.compile(r"\b(?:from|previous|previously|prior|earlier)\b")
_ACTUAL_RE = re.compile(r"\b(?:prior|last|previous|earlier|same)[- ](?:fiscal[- ])?"
                        r"(?:year|quarter|period)|year[- ]ago|year earlier")
_OUTLOOK = r"(?:guidance|outlook|forecasts?|expectations?|targets?)"
_OUTLOOK_NEAR_RE = re.compile(rf"{_OUTLOOK}|expect|anticipat|range|rais|lower|\bcut")


def is_earlier_guidance(text: str, span: tuple[int, int]) -> bool:
    """True when the filing presents this value as the guidance before a change."""
    lead = text[max(0, span[0] - 60):span[0]]
    around = text[max(0, span[0] - 40):span[1] + 40]
    return bool(_EARLIER_RE.search(lead) and not _ACTUAL_RE.search(around)
                and _OUTLOOK_NEAR_RE.search(text[max(0, span[0] - 250):span[0]]))


WITHDRAWN_RE = re.compile(
    rf"\b(?:withdr\w+|suspend\w*)\b[^.;•]{{0,80}}\b{_OUTLOOK}|\b{_OUTLOOK}\b[^.;•]{{0,80}}"
    r"\b(?:withdr\w+|suspended)\b")

_VERBS = {"raised": r"(?:rais(?:e|es|ed|ing)|increas(?:e|es|ed|ing))",
          "cut": r"(?:lower(?:s|ed|ing)|reduc(?:e|es|ed|ing)|cut(?:s|ting)?|decreas(?:e|es|ed|ing))",
          "reaffirmed": r"(?:reaffirm\w*|reiterat\w*|maintain\w*)"}
# At most six words between, none of which starts another statement.
_BETWEEN = r"(?:(?!(?:and|but|while|as)\b)[\w$%.'-]+ ){0,6}?"
_SAYS = {k: re.compile(rf"\b{v} {_BETWEEN}{_OUTLOOK}\b|\b{_OUTLOOK} {_BETWEEN}{v}\b")
         for k, v in _VERBS.items()}


def stated_change(quote: str, metric: str) -> str:
    """The one guidance change that the quote states for this metric, or ""."""
    said = [k for k, v in _VERBS.items() if re.search(rf"\b{v}\b", quote)]
    if len(said) != 1 or not names_metric(metric, quote) or not _SAYS[said[0]].search(quote):
        return ""
    return said[0]


# ---------------------------------------------------------------- direction

_PLAIN_WORDS = {
    "to", "and", "through", "between", "of", "by", "in", "the", "a", "an", "at", "least",
    "most", "approximately", "about", "around", "roughly", "over", "more", "than", "up",
    "growth", "grow", "increase", "increases", "increased", "rise", "per", "share", "common",
    "diluted", "year", "prior", "last", "full", "full-year", "yoy", "year-over-year",
    "year-on-year", "expected", "now", "range", "is", "will", "be", "net", "operating",
    "pre-tax", "loss", "losses"}
_BASIS_WORDS = {"organic", "constant", "currency", "comparable", "adjusted", "gaap", "non-gaap",
                "reported", "core", "underlying"}
_DOWN_WORD_RE = re.compile(rf"\b{_DOWN}\b")
_EARNINGS_LOSS_RE = re.compile(
    r"\b(?:net|operating|ebitda|pre-?tax|gaap|adjusted) loss(?:es)?\b(?! ratio)|\bloss(?:es)? per\b"
    r"|\bloss(?:es)? from operations")
_LOSS_RE = re.compile(r"\bloss(?:es)?\b")
# Two dollar values further apart than this do not have the same scale ("$23,081" in a table
# of millions against "$23.3 billion").
_MAX_SCALE_RATIO = 20.0


def _read(text: str, metric: str) -> Optional[tuple[dict[str, list[float]], set[str]]]:
    """({unit: the ends of its only value}, basis words), or None when the text has a word or a
    second value that could change its meaning."""
    figs = figures(text)
    rest = text
    for f in figs:
        rest = rest[:f.start] + " " * (f.end - f.start) + rest[f.end:]
    words = {w.strip("-") for w in re.findall(r"[a-z][a-z-]*", rest)}
    extra = {w for w in words if w and w not in _PLAIN_WORDS and not _DOWN_WORD_RE.fullmatch(w)}
    if not figs or extra - _BASIS_WORDS:
        return None
    loss_metric = bool(_EARNINGS_LOSS_RE.search(metric))
    loss = loss_metric or (bool(_LOSS_RE.search(text)) and not _LOSS_RE.search(metric))
    values: dict[str, list[float]] = {}
    explained = False
    for i, f in enumerate(figs):
        if f.kind in values and not _pair_of(figs, i):
            return None
        negative = is_negative(text, figs, i)
        if f.kind in ("%", "bps"):
            explained = explained or (negative and f.value >= 0)
        else:
            lead = text[figs[i - 1].end if i else 0:f.start]
            explained = explained or bool(re.search(rf"\b{_DOWN} to\s*$", lead))
            negative = negative or loss
        values.setdefault(f.kind, []).append((-1 if negative else 1) * abs(f.value) * f.scale)
    if _DOWN_WORD_RE.search(rest) and not explained:
        return None
    return values, extra


def direction(current: str, previous: str, metric: str) -> str:
    """raised | cut | reaffirmed | midpoint unchanged, or "" when the values do not plainly
    compare. Dollars decide over a growth rate, which can stay equal through rounding."""
    now, before = _read(current, metric), _read(previous, metric)
    if now is None or before is None or now[1] != before[1]:
        return ""
    signs: dict[str, int] = {}
    moved = False
    for kind in now[0].keys() & before[0].keys():
        a, b = now[0][kind], before[0][kind]
        mean_a, mean_b = sum(a) / len(a), sum(b) / len(b)
        if kind == "$" and mean_a and mean_b and not (
                1 / _MAX_SCALE_RATIO < abs(mean_a / mean_b) < _MAX_SCALE_RATIO):
            return ""
        gap = mean_a - mean_b
        tiny = 1e-9 * max(abs(mean_a), abs(mean_b), 1.0)
        signs[kind] = 0 if abs(gap) <= tiny else 1 if gap > 0 else -1
        moved = moved or (not signs[kind] and abs((max(a) - min(a)) - (max(b) - min(b))) > tiny)
    if not signs or {1, -1} <= set(signs.values()):
        return ""
    sign = signs.get("$", next(iter(signs.values())))
    if not sign:
        return "" if any(signs.values()) else "midpoint unchanged" if moved else "reaffirmed"
    return "raised" if sign > 0 else "cut"
