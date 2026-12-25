from __future__ import annotations

import dataclasses
import json
from pathlib import Path
from typing import Optional

from .._util import atomic_write_text
from .models import CALL_DISCLAIMER, Finding, QualitativeAssessment, stance_label, stub_sections_note


def _safe(accession: str) -> str:
    return (accession or "unknown").replace("/", "-")


def brief_path(ticker: str, accession: str, root) -> Path:
    return Path(root) / ticker.upper() / f"{_safe(accession)}.md"


def record_path(ticker: str, accession: str, root) -> Path:
    return Path(root) / ticker.upper() / f"{_safe(accession)}.json"


def is_cached(ticker: str, accession: str, root) -> bool:
    """A brief for this exact key exists. `accession` is the wide cache key from
    `research/cachekey.py:brief_key`, not a bare filing accession."""
    return brief_path(ticker, accession, root).exists()


# The Telegram report (bot/report) also uses `finding_status`, `clamp_reason`, `watch_line`
# and the two count notes.

def finding_status(verified, evidence, *, inference_ok: bool) -> str:
    """"verified", "inference" or "unverified". `inference_ok` is true only for the lists
    where research/grounding.py counts an empty quote as a declared inference."""
    if verified:
        return "verified"
    if inference_ok and not str(evidence or "").strip():
        return "inference"
    return "unverified"


def clamp_reason(clamp_note: str, model_label: str) -> str:
    """Why a gate replaced the stance. `model_label` is "" when the record does not have
    the model's stance."""
    if model_label:
        note = f"the {clamp_note}" if clamp_note else "a tripped gate"
        return f"{note} overrode the model's {model_label}"
    return (f"Auto-downgraded: {clamp_note}." if clamp_note
            else "Auto-downgraded by a tripped gate.")


def watch_line(falsifiers, bear_case):
    """The "but watch" text of a screening call."""
    return falsifiers[0] if falsifiers else bear_case or ""


def unverified_note(count: int) -> str:
    return f"{count} claim(s) could not be verified against the filing text."


def inference_note(count: int) -> str:
    return (f"{count} claim(s) stated without a filing quote "
            "(declared inference, or from a section not provided).")


def _findings_md(findings, empty_label: str, *, inference_ok: bool = False) -> list[str]:
    if not findings:
        return [f"- {empty_label}"]
    lines = []
    for f in findings:
        # Coerce a bare string, never raise: rendering must not drop a brief.
        if isinstance(f, str):
            f = Finding(claim=f, evidence="")
        status = finding_status(f.verified, f.evidence, inference_ok=inference_ok)
        # The label avoids "analyst inference": the claim may be a filing fact from a
        # section never sent to the model (see docs/RESEARCH.md).
        if status == "inference":
            lines.append(f"- **{f.claim}** _(unquoted — inference or from a section "
                         "not provided)_")
            continue
        mark = "" if status == "verified" else " _(unverified)_"
        # Name the source document only when it is not the 10-K.
        source = getattr(f, "source", "") or ""
        if f.verified and source and source != "10-K":
            mark = f" _— verified against {source}_"
        lines.append(f"- **{f.claim}**{mark}")
        if (f.evidence or "").strip():
            lines.append(f"  > {f.evidence}")
    return lines


def _exposures_md(exposures) -> list[str]:
    """`_findings_md` with the kind leading each claim."""
    return _findings_md(
        [Finding(claim=f"{(e.kind or 'other').capitalize()} — {e.claim}", evidence=e.evidence,
                 verified=e.verified, source=e.source) for e in exposures],
        "None identified.")


def _reconciliation_md(conflicts) -> list[str]:
    if not conflicts:
        return ["- None — numbers and filing not reconciled."]
    lines = []
    for c in conflicts:
        if c.verdict == "silent":
            mark = " _(filing silent)_"
        else:
            mark = "" if c.verified else " _(unverified)_"
        lines.append(f"- **{c.signal}** ({c.verdict}) — {c.tension}{mark}")
        if c.filing_says:
            lines.append(f"  > {c.filing_says}")
    return lines


def _call_md(a):
    """Return (badge_line, block_lines) for the screening call, or None if no call."""
    c = a.screening_call
    if c is None:
        return None
    label = stance_label(c.stance)
    watch = watch_line(a.thesis.what_would_change_my_mind, a.thesis.bear_case)
    badge = f"> **SCREENING CALL: {label}** · conviction {c.conviction.title()}"
    if watch:
        badge += f" · _but watch: {watch}_"
    badge += f" · {CALL_DISCLAIMER}"
    block = ["", "## Screening call _(triage — not investment advice)_",
             f"- **Call:** {label} · **conviction** {c.conviction.title()}"]
    if c.stance_clamped:
        # Name the stance the gate replaced: only "Avoid, but the model said Buy" means a
        # rule overrode a judgment. model_stance is None on older briefs.
        was = stance_label(c.model_stance) if c.model_stance else ""
        why = clamp_reason(c.clamp_note, was)
        block.append(f"- **Why:** {why}")
        if c.rationale:
            block.append(f"- _Model's pre-clamp view: {c.rationale}_")
    elif c.rationale:
        block.append(f"- **Why:** {c.rationale}")
    if c.confidence is not None:
        block.append(f"- **Data confidence:** {c.confidence:.2f}")
    if watch:
        block.append(f"- **But watch:** {watch}")
    if c.decided_without:
        block.append(f"- **Decided without:** {'; '.join(c.decided_without)}")
    if c.not_applicable:
        block.append(f"- **Not applicable:** {'; '.join(c.not_applicable)}")
    if c.conviction_capped and not c.stance_clamped:
        was = f" (the model said {c.model_conviction.title()})" if c.model_conviction else ""
        block.append(f"- _Conviction capped by data coverage / corroboration{was}._")
    from . import trade_plan
    plan = trade_plan.lines(c.plan, c.stance)
    if plan:
        block += ["", f"### {trade_plan.HEADING}", *(f"- {x}" for x in plan)]
    return badge, block


def to_markdown(a: QualitativeAssessment,
                capital_allocation: Optional[tuple[str, str]] = None) -> str:
    """`capital_allocation` is research/capital_allocation.py's (body, status); None omits it."""
    t = a.thesis
    rendered = _call_md(a)
    call_badge, call_block = rendered if rendered is not None else ("", [])
    cmm = [f"- {x}" for x in t.what_would_change_my_mind] or ["- (none stated)"]
    lines = [
        f"# {a.ticker} — qualitative read",
        "",
        f"> **LLM-generated** from {a.filing_accession} ({a.filing_date}) by "
        f"`{a.model}`. Verify against the source filing. Not investment advice.",
        "",
        *([f"> **{stub_sections_note(a.stub_sections)}**", ""] if a.stub_sections else []),
        *([call_badge, ""] if call_badge else []),
        "## Thesis _(analyst judgment — not filing facts)_",
        f"- **Bull:** {t.bull_case or 'n/a'}",
        f"- **Bear:** {t.bear_case or 'n/a'}",
        "- **What would change my mind:**", *[f"  {x}" for x in cmm],
        f"- **Takeaway:** {t.takeaway or 'n/a'}",
        "",
        "## Reconciliation (numbers vs the filing)",
        *_reconciliation_md(a.reconciliation),
    ]
    if a.silent_count:
        lines += [f"_{a.silent_count} reconciliation(s) unaddressed by the filing._"]
    # Deterministic sections the model did not write (research/durability.py,
    # research/news.py, research/peers.py). Their headings say so, against the banner above.
    if a.durability_line:
        from .durability import HEADING
        lines += ["", f"## {HEADING}", a.durability_line]
    from . import consensus, news, peers, transcript
    for module, section in ((news, a.news), (consensus, a.consensus),
                            (transcript, a.transcript), (peers, a.peer_table)):
        lines += module.markdown_lines(section)
    # No Lazy-Prices section on purpose: `text_similarity` is stored in the brief JSON,
    # but the metric keeps stopwords, so every real YoY pair rounds to "0% rewritten".
    # See docs/design/PLAN_INVENTORY_DECOMPOSITION.md §0.4.
    lines += ["", "## Moat",
              f"- **Trajectory:** {a.moat.trajectory or 'n/a'}",
              f"- {a.moat.summary}"]
    if a.moat.sources:
        lines += ["", "## Sources of advantage", *_findings_md(a.moat.sources, "None identified.",
                                                               inference_ok=True)]
    lines += ["", "## Business model", a.business_model_summary,
              "", "## Management & capital allocation", a.management_capital_allocation]
    if a.management_findings:
        lines += ["", *_findings_md(a.management_findings, "None identified.",
                                   inference_ok=True)]
    if capital_allocation and capital_allocation[0]:
        from .capital_allocation import HEADING as CA_HEADING
        lines += ["", f"## {CA_HEADING}", capital_allocation[0]]
    lines += [
              "", "## Material risks", *_findings_md(a.risks, "None identified."),
              "", "## Exposures (filing-grounded)", *_exposures_md(a.exposures),
              "", "## Red flags", *_findings_md(a.red_flags, "None identified."),
              "", "## Newly disclosed risks (vs prior year)",
              *_findings_md(a.added_risks, "No newly disclosed risks identified.")]
    if a.unverified_count:
        lines += ["", f"_{unverified_note(a.unverified_count)}_"]
    # Separate from the count above, which is the reader's fabrication signal.
    if a.inference_count:
        lines += ["", f"_{inference_note(a.inference_count)}_"]
    lines += call_block
    return "\n".join(lines) + "\n"


def write(a: QualitativeAssessment, root,
          capital_allocation: Optional[tuple[str, str]] = None) -> Path:
    """Write both the markdown brief and the JSON record; return the brief path.
    Keyed on a.cache_key (see research/cachekey.py:brief_key), else filing_accession."""
    key = a.cache_key or a.filing_accession
    bp = brief_path(a.ticker, key, root)
    bp.parent.mkdir(parents=True, exist_ok=True)
    # The .md is the commit marker (is_cached keys on it): write it LAST, so a crash
    # never strands a "cached" brief with no JSON record.
    from .news import to_record
    record = {}
    for name, value in dataclasses.asdict(a).items():
        # The record keeps the news section as flat keys, at the position of the field.
        record.update(to_record(a.news) if name == "news" else {name: value})
    record["synthesis"] = a.thesis.takeaway   # asdict drops the property; preserve the key
    record["capital_allocation_line"], record["capital_allocation_status"] = (
        capital_allocation or ("", ""))
    # Atomic, both: a truncated .md would read as "cached" forever, and a timed-out worker
    # can still be writing the record while the caller reads it.
    atomic_write_text(record_path(a.ticker, key, root),
                      json.dumps(record, indent=2, default=str))
    atomic_write_text(bp, to_markdown(a, capital_allocation))
    return bp
