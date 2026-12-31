"""Amortization of intangible assets that a filer prints beside its depreciation row.

The accepted labels and tags are frozen in docs/audits/2026-12-31-separate-amortization.md. A new one needs a new sample.
"""
from __future__ import annotations

import re
from typing import Optional

import pandas as pd

_INTANGIBLES = "us-gaap_AmortizationOfIntangibleAssets"
_GENERIC = ("us-gaap_AdjustmentForAmortization", "us-gaap_AmortizationOfDeferredCharges",
            "us-gaap_OtherAmortizationOfDeferredCharges")
_OTHER_INTANGIBLE = re.compile(r"below.market|lease|unfavorable|contract", re.I)
_PLAIN = re.compile(r"\s*amortization( expense)?\W*(\(?notes? \d+\)?)?\s*$", re.I)
_NAMED = re.compile(r"\s*(amorti[sz]ation( expense)?( and impairments?)? of ((?!lease|market|contract|and )[\w-]+ ){0,3}intangib"
                    r"|(acquired |purchased |other )?intangib\w*( assets?)? amorti)", re.I)
_OTHER_TAG = re.compile(r"market|regulat|liabilit", re.I)


def _is_intangible(tag: str, label: str) -> bool:
    if tag == _INTANGIBLES:
        return not _OTHER_INTANGIBLE.search(label)
    if tag not in _GENERIC and (tag.startswith("us-gaap_") or _OTHER_TAG.search(tag)):
        return False
    return bool(_PLAIN.match(label) or _NAMED.match(label))


def _number(value: object) -> Optional[float]:
    return float(value) if isinstance(value, (int, float)) and not pd.isna(value) else None


def separate_amortization(df: pd.DataFrame, chosen: Optional[pd.Series], cols: list[tuple[str, str]]) -> list[float]:
    """Per column, the intangible amortization in rows beside the `chosen` depreciation row. Zeros when there is none."""
    none = [0.0] * len(cols)
    if chosen is None or not cols or not {"concept", "parent_concept", "label"} <= set(df.columns):
        return none

    def section(row: dict) -> tuple:
        parent = row.get("parent_concept")
        return ("abstract", str(row.get("parent_abstract_concept"))) if not isinstance(parent, str) else ("sum", parent)

    newest = cols[0][1]
    ours = section(dict(chosen))
    lines: dict[str, dict] = {}         # the first row of each tag, because a filing can repeat one
    total = None
    for row in df.to_dict("records"):
        if row.get("dimension") is True or _number(row.get(newest)) is None:
            continue
        if ours == ("sum", row["concept"]) and total is None:
            total = _number(row[newest])
        elif section(row) == ours:
            lines.setdefault(str(row["concept"]), row)

    def adds_up(left_out: str = "") -> bool:
        kept = [r for tag, r in lines.items() if tag != left_out]
        plain = sum(r[newest] for r in kept)
        signed = sum(r[newest] * (_number(r.get("weight")) or 1.0) for r in kept)
        return total is not None and min(abs(plain - total), abs(signed - total)) <= 0.002 * abs(total)

    added = none
    for tag, row in lines.items():
        values = [_number(row.get(col)) or 0.0 for _, col in cols]
        if (tag == chosen["concept"] or not _is_intangible(tag, str(row["label"])) or min(values) < 0
                or (adds_up(tag) and not adds_up())):
            continue
        added = [a + v for a, v in zip(added, values, strict=True)]
    return added
