"""Beneish M-score context line for the /deep brief. Prompt-only, never in the quote
haystack: M is computed from the statements, not a filing fact. Pure; no I/O."""
from __future__ import annotations

from typing import Optional

from .._util import is_finite_number
from ..stats import BENEISH_COEFFICIENTS

# SGAI and LVGI have negative coefficients, so they push M up only when they fall.
_TERMS = {"DSRI": "receivables vs sales", "GMI": "gross-margin decline",
          "AQI": "soft assets", "SGI": "sales growth", "DEPI": "slower depreciation",
          "SGAI": "falling SG&A vs sales", "LVGI": "falling leverage",
          "TATA": "accruals"}


def _push(name: str, value: float) -> float:
    """The term's push on M against an unchanged year, where every index is 1 and TATA 0."""
    c = BENEISH_COEFFICIENTS[name]
    return c * value if name == "TATA" else c * (value - 1.0)


def context_line(m, cfg: Optional[dict]) -> Optional[str]:
    """One line with M and the terms that push it up most, or None when disabled or M
    is absent."""
    if not cfg or not cfg.get("enabled", False):
        return None
    bm, idx = getattr(m, "beneish_m", None), getattr(m, "beneish_indices", None)
    if not is_finite_number(bm) or not idx:
        return None
    pushes = sorted(((k, _push(k, idx[k])) for k in BENEISH_COEFFICIENTS),
                    key=lambda t: -t[1])
    up = [f"{_TERMS[k]} ({k} {idx[k]:.2f}) {p:+.2f}" for k, p in pushes[:3] if p >= 0.005]
    terms = ("Largest upward terms: " + ", ".join(up) + ".") if up else "No term pushes M up."
    return (f"Beneish M-score: {bm:.2f} (higher = more like Beneish's manipulators; "
            f"an unchanged year scores about -2.5). {terms} Computed from the last two "
            f"fiscal years' statements, NOT a filing quote. Fast growth and acquisitions "
            f"also raise M; reconcile the named terms against the MD&A.")
