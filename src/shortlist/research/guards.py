"""The deterministic guards on the screening call."""
from __future__ import annotations

from .coverage_caveat import coverage_caveats
from .models import STANCES

# Conviction-cap confidence thresholds (research.screening_call.conviction_cap overrides),
# shared by apply_guards and _high_corroborated.
_LOW_BELOW_DEFAULT = 0.45

_MEDIUM_BELOW_DEFAULT = 0.70

_CONV_ORDER = {"HIGH": 0, "MEDIUM": 1, "LOW": 2}

_CONV_INV = {0: "HIGH", 1: "MEDIUM", 2: "LOW"}


def _stance_idx(stance: str) -> int:
    return STANCES.index(stance) if stance in STANCES else STANCES.index("HOLD")


def _cap_conv(conv: str, ceiling: str) -> str:
    """Weaken `conv` to be no stronger than `ceiling` (higher index = weaker)."""
    return _CONV_INV[max(_CONV_ORDER.get(conv, 2), _CONV_ORDER.get(ceiling, 2))]


def _high_corroborated(assessment, card, scfg: dict) -> bool:
    cap = scfg.get("conviction_cap") or {}
    conf = getattr(card, "confidence", None)
    if conf is None or conf < cap.get("medium_below", _MEDIUM_BELOW_DEFAULT):
        return False
    stance = assessment.screening_call.stance
    bullish = stance in ("STRONG_BUY", "BUY")
    bearish = stance in ("AVOID", "STRONG_AVOID")
    contra = set((scfg.get("high_conviction") or {}).get("contra_flags") or [])
    if bullish and (set(getattr(card, "flags", None) or []) & contra):
        return False
    recon = getattr(assessment, "reconciliation", None) or []
    confirms = any(c.verified and c.verdict == "confirms" for c in recon)
    contradicts = any(c.verified and c.verdict == "contradicts" for c in recon)
    red = any(getattr(f, "verified", False)
              for f in (getattr(assessment, "red_flags", None) or []))
    if bullish:
        return confirms
    if bearish:
        return contradicts or red
    return confirms or contradicts          # HOLD: any non-silent corroboration


def apply_guards(assessment, card, config: dict) -> None:
    """Mutate assessment.screening_call in place: fill the authoritative gap lists,
    snapshot price and confidence, then clamp stance / cap conviction. No-op if no
    call."""
    call = getattr(assessment, "screening_call", None)
    if call is None:
        return
    scfg = (config.get("research") or {}).get("screening_call") or {}
    call.decided_without, call.not_applicable = coverage_caveats(card)
    m = getattr(card, "metrics", None)
    call.as_of_price = getattr(m, "price", None) if m is not None else None
    # Snapshot the guard INPUT too, so a conviction can be attributed to a rule.
    call.confidence = getattr(card, "confidence", None)
    call.composite = getattr(card, "composite", None)

    orig_conv = call.conviction
    orig_stance = call.stance

    # 1. gate clamp (only ever moves bearish; also caps conviction <= MEDIUM)
    gc = scfg.get("gate_clamp") or {}
    default_ceiling = gc.get("_default", "HOLD")
    ceil_idx = -1
    ceil_gates: list[str] = []
    for g in (getattr(card, "gates", None) or []):
        gi = _stance_idx(gc.get(g, default_ceiling))
        if gi > ceil_idx:
            ceil_idx, ceil_gates = gi, [g]
        elif gi == ceil_idx:
            ceil_gates.append(g)
    if ceil_idx > _stance_idx(call.stance):
        # Keep the model's own stance; clamp_note names only the gates.
        call.model_stance = orig_stance
        call.stance = STANCES[ceil_idx]
        call.stance_clamped = True
        noun = "gate" if len(ceil_gates) == 1 else "gates"
        call.clamp_note = "tripped " + ", ".join(ceil_gates) + f" {noun}"
        call.conviction = _cap_conv(call.conviction, "MEDIUM")

    # 2. conviction cap (thin data)
    cap = scfg.get("conviction_cap") or {}
    conf = getattr(card, "confidence", None)
    if conf is None or conf < cap.get("low_below", _LOW_BELOW_DEFAULT):
        call.conviction = _cap_conv(call.conviction, "LOW")
    elif conf < cap.get("medium_below", _MEDIUM_BELOW_DEFAULT):
        call.conviction = _cap_conv(call.conviction, "MEDIUM")
    if call.decided_without:
        call.conviction = _cap_conv(call.conviction, "MEDIUM")

    # 3. HIGH-conviction corroboration
    if call.conviction == "HIGH" and not _high_corroborated(assessment, card, scfg):
        call.conviction = "MEDIUM"

    call.conviction_capped = call.conviction != orig_conv
    # As with model_stance, keep the pre-cap value.
    if call.conviction_capped:
        call.model_conviction = orig_conv
