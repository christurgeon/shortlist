"""Deterministic gov-contracts context line for the research brief (research-only).

Reframes the USAspending gov-contract obligations as a caveated context line for
Claude to reconcile against the business — NOT a scored or flagged signal. Lives
in the prompt, never in the grounding haystack (a computed number must not pass
quote-verification as a filing fact — the reverse_dcf discipline). Pure; no I/O.
"""
from __future__ import annotations

import math
from typing import Optional, TypeGuard


def _money_b(x: float) -> str:
    return f"${x / 1e9:,.1f}B" if abs(x) >= 1e9 else f"${x / 1e6:,.0f}M"


def _material(x: Optional[float]) -> TypeGuard[float]:
    """True when `x` is finite and does not render as "$0M" in magnitude."""
    return x is not None and math.isfinite(x) and _money_b(abs(x)) != "$0M"


def context_line(m, cfg: Optional[dict]) -> Optional[str]:
    """One self-disclosing brief line, or None to abstain (disabled / low
    confidence / a total that rounds to $0M)."""
    if not cfg or not cfg.get("enabled", False):
        return None
    ttm = getattr(m, "gov_contract_ttm_usd", None)
    conf = getattr(m, "gov_contract_match_confidence", None)
    if not _material(ttm):
        return None
    if conf is None or conf < float(cfg.get("min_confidence", 0.8)):
        return None
    n_recip = getattr(m, "gov_contract_recipient_count", None) or 1
    who = (f"primary recipient matched at {conf:.2f}" if n_recip == 1
           else f"summed across {n_recip} recipients (primary matched at {conf:.2f})")
    prior = getattr(m, "gov_contract_prior_ttm_usd", None)
    if ttm < 0:
        # A share of revenue or a growth rate on a negative total reads as nonsense;
        # state the de-obligation and the prior level instead.
        parts = [f"~{_money_b(-ttm)} net de-obligation (trailing 12m, {who})"]
        if _material(prior) and prior > 0:
            parts.append(f"vs ~{_money_b(prior)} obligated in the prior 12m")
    else:
        parts = [f"~{_money_b(ttm)} federal contract obligations (trailing 12m, {who})"]
        tr = getattr(m, "gov_contract_to_revenue", None)
        if tr is not None and math.isfinite(tr):
            parts.append(f"~{round(tr * 100)}% of revenue")
        yoy = getattr(m, "gov_contract_yoy_growth", None)
        # A prior that rounds to $0M makes the growth rate a division blowup.
        if (yoy is not None and math.isfinite(yoy)
                and (prior is None or _material(prior))):
            parts.append(f"{round(yoy * 100):+d}% vs prior 12m")
    body = "; ".join(parts)
    caveat = ""
    if getattr(m, "gov_contract_truncated", None):
        total = getattr(m, "gov_contract_total_txns", None)
        of = f" of ~{total:,}" if total else ""
        # Actions arrive largest first, so the dropped tail is the most negative.
        tail = (", and the dropped actions are the most negative, so the de-obligation is "
                "at least this large" if ttm < 0
                else " and omits smaller/negative (de-obligation) actions")
        caveat = f" [PARTIAL: top actions{of} by size only — figure is approximate{tail}]"
    return (f"Government contracts: {body}.{caveat} Attribution is fuzzy and may exclude "
            f"subsidiaries booked under other names — reconcile against the "
            f"business (a new award is a tailwind; a recompete loss a risk).")
