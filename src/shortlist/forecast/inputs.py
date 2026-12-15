"""The forecast input: the last periodic filing's MD&A and the latest earnings release, with
every line or sentence that could reveal the share price removed.

A dollar figure inside `band` (half the trailing-year low to twice the high) may be a price, so
its sentence goes, unless the figure is scaled (million, billion), sits in a unit stated "in
millions" (a flattened financial table), or is labelled as EPS. A line that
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
_EPS = re.compile(r"\bEPS\b|earnings per (?:diluted )?share|per diluted share|\bdiluted\b",
                  re.IGNORECASE)
_REPURCHASE = re.compile(r"repurchas|buy ?back|bought back", re.IGNORECASE)
_SHARE_COUNT = re.compile(r"(?<![$\d.,])\d[\d.,]*\s*(?:thousand|million|billion)?\s+(?:of\s+)?"
                          r"(?:our\s+)?(?:common\s+)?shares", re.IGNORECASE)
_MARKET_VALUE = re.compile(r"market (?:value|capitali[sz]ation)|closing (?:sale )?price|"
                           r"stock price|share price|price per share|average price|price paid",
                           re.IGNORECASE)
_IN_UNITS = re.compile(r"\(\s*(?:\$\s*)?in (?:thous|mill|bill)(?:ands|ions)?(?:\b|…)|"
                       r"\b(?:thousands|millions|billions) of (?:u\.s\. )?dollars\b", re.IGNORECASE)
_EPS_WINDOW = 60


def _price_like(unit: str, band: tuple[float, float]) -> bool:
    if _IN_UNITS.search(unit):
        return False
    for m in _DOLLAR.finditer(unit):
        if _SCALE.match(unit, m.end()):
            continue
        try:
            value = float(m.group(1).replace(",", ""))
        except ValueError:
            continue
        if not band[0] <= value <= band[1]:
            continue
        near = unit[max(0, m.start() - _EPS_WINDOW):m.end() + _EPS_WINDOW]
        if not _EPS.search(near):
            return True
    return False


def _leaks(unit: str, band: tuple[float, float]) -> bool:
    if _MARKET_VALUE.search(unit):
        return True
    if _REPURCHASE.search(unit) and _SHARE_COUNT.search(unit) and _DOLLAR.search(unit):
        return True
    return _price_like(unit, band)


def redact(text: str, band: tuple[float, float]) -> tuple[str, list[str]]:
    """(text without the leaking units, the removed units). A unit is a sentence or a bullet,
    and each line of a table is judged on its own."""
    kept_lines, removed = [], []
    for line in text.split("\n"):
        units = _SENTENCE.split(line) if not line.lstrip().startswith("|") else [line]
        keep = []
        for u in units:
            (removed if u.strip() and _leaks(u, band) else keep).append(u)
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
