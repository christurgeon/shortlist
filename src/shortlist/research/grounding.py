"""Verify each evidence quote against the documents that the model saw."""
from __future__ import annotations

import re
from typing import Optional

from .models import Exposure, FilingBundle, QualitativeAssessment

# Evidence quotes shorter than this are too trivial to count as grounding.
_MIN_EVIDENCE_CHARS = 12

# Typographic characters SEC filings use where a model transcribing "verbatim" emits
# ASCII. Applied to BOTH the quote and the haystack, so folding can only recover a real
# match — it can never manufacture one (a stitched or fabricated quote still fails).
# Does NOT fix filing-extraction artifacts (page numbers or bullets bled inline); see
# docs/audits/2026-08-04-deep-brief-assessment.md D1.
_FOLD = str.maketrans({
    "’": "'", "‘": "'",            # curly single quotes
    "“": '"', "”": '"',            # curly double quotes
    "–": "-", "—": "-", "−": "-",   # en/em dash, minus sign
    " ": " ", " ": " ", " ": " ",   # non-breaking / figure spaces
    "­": "",                            # soft hyphen
})

_LIGATURES = (("ﬁ", "fi"), ("ﬂ", "fl"), ("ﬀ", "ff"))


def _norm(s: str) -> str:
    s = s.translate(_FOLD)
    for lig, plain in _LIGATURES:
        s = s.replace(lig, plain)
    return re.sub(r"\s+", " ", s).strip().lower()


def _segments(bundle: FilingBundle) -> list[tuple[str, str]]:
    """(provenance label, normalized text) per document shown to the model. Falls back
    to one unlabelled haystack for duck-typed bundles that lack `segments`."""
    getter = getattr(bundle, "segments", None)
    if getter is None:
        return [("", _norm(bundle.haystack()))]
    return [(label, _norm(text)) for label, text in getter()]


def _locate(evidence: str, segments: list[tuple[str, str]]) -> Optional[str]:
    """The label of the FIRST segment containing `evidence`, or None if no single
    segment does. Per-segment, so a quote can be attributed and a quote stitched across
    two documents cannot verify."""
    if len(evidence) < _MIN_EVIDENCE_CHARS:
        return None
    for label, hay in segments:
        if evidence in hay:
            return label
    return None


# Exposure evidence with no word in it ("| 10,117 | 7,247 |", or a plain-text run of
# figures) matches any table row sharing those figures, so it cannot tie a figure to the
# region or customer the claim names. Such a quote is unverified.
_LABEL_RE = re.compile(r"[^\W\d_]{2,}")


def _verify_grounding(assessment: QualitativeAssessment, bundle: FilingBundle) -> None:
    """Mark each risk/red_flag/added_risk/exposure finding verified iff its evidence quote is
    a substring of ONE document shown to the model (bundle.segments()), compared under
    `_norm` (whitespace-normalized and punctuation-folded). The prior-year 10-K (diff
    baseline) is excluded, so a quote only present there counts as unverified. Records
    WHICH document verified it (`source`), so "verified" does not silently widen from
    "the 10-K" to "a furnished press release". An exposure quote must also contain a
    word (`_LABEL_RE`).

    `moat.sources` and `management_findings` verify the same way with ONE exception:
    an empty quote there is a DECLARED INFERENCE — a legal answer, not a failed
    check — so it lands in `inference_count` and never in `unverified_count`."""
    segments = _segments(bundle)

    def check(item, quote: str) -> bool:
        source = _locate(quote, segments)
        item.verified = source is not None
        item.source = source or ""
        return item.verified

    unverified = 0
    for finding in (*assessment.risks, *assessment.red_flags, *assessment.added_risks,
                    *assessment.exposures):
        if isinstance(finding, Exposure) and not _LABEL_RE.search(finding.evidence):
            quote = ""
        else:
            quote = _norm(finding.evidence)
        unverified += not check(finding, quote)
    # Here an empty quote is a legal answer. Branch on it BEFORE _locate: do not rely
    # on _MIN_EVIDENCE_CHARS, since `"" in hay` is True for every segment. Branch on the
    # NORMALIZED string so a whitespace-only quote is an inference, not a fabrication.
    inferences = 0
    for finding in (*assessment.moat.sources, *assessment.management_findings):
        quote = _norm(finding.evidence)
        if quote:
            unverified += not check(finding, quote)
        else:
            finding.verified, finding.source = False, ""
            inferences += 1
    silent = 0
    for c in assessment.reconciliation:
        if c.verdict == "silent":
            c.filing_says, c.verified, c.source = "", False, ""
            silent += 1
        else:
            unverified += not check(c, _norm(c.filing_says))
    assessment.unverified_count = unverified
    assessment.silent_count = silent
    assessment.inference_count = inferences
