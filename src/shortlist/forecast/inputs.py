"""The forecast input: the last periodic filing's MD&A and the latest earnings release, with
every line or sentence that could reveal the share price removed.

A dollar figure inside `band` (half the trailing-year low to twice the high) may be a price, so
its sentence goes, unless the figure is scaled (million, billion), sits in a table stated "in
millions", or is labelled as EPS by a label right before it or "per diluted share" after it. A line that
states repurchased shares with a dollar total goes at any price, because the total divided by
the count is the price. Market-value wording goes with its sentence."""
from __future__ import annotations

import re
from typing import Callable, Optional

from . import rules
from .target import Filing, Target

_SENTENCE = re.compile(r"(?<=[.!?])\s+(?=[A-Z$(\"'])|\s*[•◦▪●]\s*")
_DOLLAR = re.compile(r"\$\s?(\d[\d,]*(?:\.\d+)?)(?!\d)")
_SCALE = re.compile(r"\s*(?:thousand|million|billion|trillion|[kmb]n?)\b", re.IGNORECASE)
_EPS_BEFORE = re.compile(r"\bEPS\b|earnings per (?:diluted )?share|per diluted share",
                         re.IGNORECASE)
_EPS_AFTER = re.compile(r"\s*(?:(?:to|-|–)\s*\$\s?[\d.,]+\s*)?per diluted share", re.IGNORECASE)
_RANGE_GAP = re.compile(r"[^$]*?\$\s?[\d.,]+\s*(?:to|-|–|and)\s*", re.IGNORECASE)
_REPURCHASE = re.compile(r"repurchas|buy ?back|bought back", re.IGNORECASE)
_COUNT = r"(?<![$\d.,])\d[\d.,]*\s*(?:thousand|million|billion)?"
_SHARE_COUNT = re.compile(rf"{_COUNT}\s+(?:of\s+)?(?:our\s+)?(?:common\s+)?shares|"
                          rf"\bshares\b(?:\W+\w+){{0,6}}?\W+{_COUNT}", re.IGNORECASE)
_MARKET_VALUE = re.compile(r"market (?:value|capitali[sz]ation)|closing (?:sale )?price|"
                           r"stock price|share price|price per share|average price|price paid|"
                           r"exercise price|our (?:stock|shares) (?:closed|ended|traded)",
                           re.IGNORECASE)
_IN_UNITS = re.compile(r"\(\s*(?:\$\s*)?in (?:thous|mill|bill)(?:ands|ions)?(?:\b|…)|"
                       r"\b(?:thousands|millions|billions) of (?:u\.s\. )?dollars\b", re.IGNORECASE)
_TABLE_FIGURES = 6
_BUYBACK_WINDOW = 150
_EPS_WINDOW = 60


def _is_table(unit: str) -> bool:
    return (unit.lstrip().startswith("|") or "─" in unit
            or len(_DOLLAR.findall(unit)) >= _TABLE_FIGURES)


def _labelled_eps(unit: str, m: re.Match) -> bool:
    """True when an EPS label comes right before the figure (only a range's first end may sit
    between them) or "per diluted share" follows it."""
    if _EPS_AFTER.match(unit, m.end()):
        return True
    before = unit[max(0, m.start() - _EPS_WINDOW):m.start()]
    labels = list(_EPS_BEFORE.finditer(before))
    if not labels:
        return False
    gap = before[labels[-1].end():]
    return "$" not in gap or bool(_RANGE_GAP.fullmatch(gap))


def _price_like(unit: str, band: tuple[float, float]) -> bool:
    if _IN_UNITS.search(unit) and _is_table(unit):
        return False
    for m in _DOLLAR.finditer(unit):
        if _SCALE.match(unit, m.end()):
            continue
        try:
            value = float(m.group(1).replace(",", ""))
        except ValueError:
            continue
        if band[0] <= value <= band[1] and not _labelled_eps(unit, m):
            return True
    return False


def _leaks(unit: str, band: tuple[float, float]) -> bool:
    if _MARKET_VALUE.search(unit):
        return True
    for r in _REPURCHASE.finditer(unit):
        near = unit[max(0, r.start() - _BUYBACK_WINDOW):r.end() + _BUYBACK_WINDOW]
        if _SHARE_COUNT.search(near) and _DOLLAR.search(near):
            return True
    return _price_like(unit, band)


def redact(text: str, band: tuple[float, float]) -> tuple[str, list[str]]:
    """(text without the leaking units, the removed units). A unit is a sentence or a bullet,
    and each line of a table is judged on its own. In a table that mentions repurchases, every
    row with a dollar figure goes, because a row can pair a share count with a total."""
    lines = text.split("\n")
    buyback_rows: set[int] = set()
    i = 0
    while i < len(lines):
        if lines[i].lstrip().startswith("|"):
            j = i
            while j < len(lines) and lines[j].lstrip().startswith("|"):
                j += 1
            if _REPURCHASE.search("\n".join(lines[i:j])):
                buyback_rows |= {k for k in range(i, j) if _DOLLAR.search(lines[k])}
            i = j
        else:
            i += 1
    kept_lines, removed = [], []
    for n, line in enumerate(lines):
        units = _SENTENCE.split(line) if not line.lstrip().startswith("|") else [line]
        keep = []
        for u in units:
            leak = u.strip() and (n in buyback_rows or _leaks(u, band))
            (removed if leak else keep).append(u)
        if keep or not line.strip():
            kept_lines.append(" ".join(keep))
    return "\n".join(kept_lines).strip(), removed


def edgar_text(filing: Filing) -> str:
    """The MD&A of a 10-Q or 10-K, or the earnings exhibit of an 8-K; "" on any failure."""
    from ..research import eightk
    from ..research.filings import _section, _tenq_mda

    if filing.form == "8-K":
        return eightk.extract_raw(filing.obj, list(rules.RELEASE_ITEMS))[0] or ""
    doc = filing.obj.obj()
    if filing.form == "10-Q":
        return _tenq_mda(doc)
    return _section(doc, "management_discussion")


def build_input(target: Target, band: tuple[float, float], *,
                fetch: Callable[[Filing], str] = edgar_text
                ) -> tuple[Optional[str], list[str], list[str]]:
    """(input text, removed units, accession numbers). Text is None without an MD&A."""
    mda = (fetch(target.periodic) or "")[:rules.MDA_CHARS]
    if not mda.strip():
        return None, [], []
    release = (fetch(target.release) or "")[:rules.RELEASE_CHARS]
    mda, gone_a = redact(mda, band)
    release, gone_b = redact(release, band)
    text = (f"=== {target.periodic.form} MD&A, period ending {target.periodic.period} ===\n{mda}"
            f"\n\n=== Earnings release filed {target.release.filed} ===\n{release}")
    return text, gone_a + gone_b, [target.periodic.accession, target.release.accession]
