from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Optional

from ..scoring import KNOWN_FLAGS, KNOWN_GATES
from .abstain import log_abstain

if TYPE_CHECKING:
    from .consensus import ConsensusSection
    from .news import NewsSection
    from .transcript import TranscriptSection

TRAJECTORIES = ("widening", "stable", "eroding")

VERDICTS = ("confirms", "contradicts", "silent")

EXPOSURE_KINDS = ("geography", "customer", "supplier", "government", "commodity",
                  "currency", "regulation")

STANCES = ("STRONG_BUY", "BUY", "HOLD", "AVOID", "STRONG_AVOID")  # most-bullish-first
CONVICTIONS = ("HIGH", "MEDIUM", "LOW")

_STANCE_LABELS = {
    "STRONG_BUY": "Strong Buy", "BUY": "Buy", "HOLD": "Hold",
    "AVOID": "Avoid", "STRONG_AVOID": "Strong Avoid",
}
CALL_DISCLAIMER = "screen only — not advice"


def stance_label(stance: str) -> str:
    return _STANCE_LABELS.get(stance, stance)


# Reconciliation `signal` tokens: card axes and derived topics, the auxiliary quant-context
# lines, and namespaced gate:/flag: tokens.
_AXIS_SIGNALS = ("quality", "moat", "growth", "momentum", "value", "insider",
                 "risk", "short_interest", "narrative_tone", "governance", "peers")
# The keys of `prompt.CONTEXT_LINES`, which this module cannot import: prompt imports it.
_CONTEXT_SIGNALS = ("gov_contracts", "lobbying", "earnings", "inventory",
                    "analyst_revision", "beneish")


def default_valid_signals() -> set[str]:
    """The set of reconciliation `signal` tokens accepted by the parser."""
    return ({*_AXIS_SIGNALS, *_CONTEXT_SIGNALS}
            | {f"gate:{g}" for g in KNOWN_GATES}
            | {f"flag:{f}" for f in KNOWN_FLAGS})


def _signal_token(raw) -> str:
    """`raw` as text. A context line is not a flag, but the model often labels it as one, so
    that prefix is removed."""
    signal = str(raw)
    prefix, _, name = signal.partition(":")
    return name if prefix in ("flag", "gate") and name in _CONTEXT_SIGNALS else signal


# The JSON shape the model is instructed to emit (meta fields are added by us).
SCHEMA_HINT = """{
  "business_model_summary": "string (how the company makes money, in words — do NOT state figures here)",
  "moat": {"summary": "string", "sources": [{"claim": "string", "evidence": "verbatim quote, or \\"\\" if this is your inference rather than something the filing states"}], "trajectory": "widening|stable|eroding"},
  "risks": [{"claim": "string", "evidence": "verbatim quote from the filing"}],
  "red_flags": [{"claim": "string", "evidence": "verbatim quote from the filing"}],
  "added_risks": [{"claim": "string (a risk newly disclosed vs the prior year)", "evidence": "verbatim quote from the NEWLY ADDED RISK FACTORS section"}],
  "exposures": [{"kind": "geography|customer|supplier|government|commodity|currency|regulation", "claim": "string (the dependency, with its share or magnitude when disclosed)", "evidence": "verbatim quote from the filing"}],
  "management_capital_allocation": "string (your JUDGMENT of capital-allocation quality — do NOT enumerate figures here, they belong in management_findings)",
  "management_findings": [{"claim": "one specific, checkable capital-allocation fact", "evidence": "verbatim quote, or \\"\\" if this is your inference rather than something the filing states"}],
  "reconciliation": [{"signal": "value|growth|moat|quality|momentum|insider|risk|short_interest|narrative_tone|gate:<name>|flag:<name>", "tension": "one sentence: the number vs the narrative", "filing_says": "verbatim quote, or \\"\\" if the filing is silent", "verdict": "confirms|contradicts|silent"}],
  "thesis": {"bull_case": "string (1-2 sentences)", "bear_case": "string (1-2 sentences)", "what_would_change_my_mind": ["string"], "takeaway": "string (1-2 sentences)"}
}"""

_REQUIRED = ("business_model_summary", "moat", "risks", "red_flags",
             "management_capital_allocation")


@dataclass
class FilingText:
    ticker: str
    accession: str
    filing_date: str
    business: str = ""
    mda: str = ""
    risk_factors: str = ""

    def combined(self) -> str:
        return "\n\n".join(s for s in (self.business, self.mda, self.risk_factors) if s)

    def has_content(self) -> bool:
        return bool(self.business or self.mda or self.risk_factors)

    def stub_sections(self) -> list[str]:
        """Labels of the sections too short to be the item's real text."""
        return [label for name, label in _SECTION_LABELS
                if len(getattr(self, name)) < STUB_SECTION_CHARS]


# A section under this length is a stub (an MD&A cross-reference, an empty Item 1, a
# "Not applicable" Item 1A), and has_content() still passes it. The brief flags stubs
# instead of abstaining, since the rest of the brief is usually sound. A length floor
# cannot catch a span of the WRONG text.
STUB_SECTION_CHARS = 2000

_SECTION_LABELS = (("business", "Item 1 (Business)"),
                   ("mda", "Item 7 (MD&A)"),
                   ("risk_factors", "Item 1A (Risk factors)"))


def stub_sections_note(sections: list[str]) -> str:
    """The reader-facing wording, shared by the markdown brief and the bot report."""
    if not sections:
        return ""
    return (f"Not extracted from the 10-K: {', '.join(sections)} — the filing points "
            "elsewhere or omits it, so the model never saw that text. A claim it "
            "marks as unaddressed there may be in the filing.")


# Marks text omitted from inside one 8-K (research/eightk.py). A grounding segment ends at it.
ELISION = " […] "


@dataclass
class EightKText:
    """One recent 8-K's extracted substance (research/eightk.py). Filing text, so it
    enters the grounding haystack as its OWN segment. `label` (e.g. "8-K 2026-07-30
    (Item 2.02, EX-99.1)") tells the reader which document a verified quote came from."""
    accession: str
    filed: str
    items: str
    label: str
    text: str


@dataclass
class StatementNote:
    """One targeted statement note (research/notes.py: debt or exposure family). Filing
    text, so it enters the grounding haystack as its OWN segment. `label` (e.g. "10-K
    note: LONG-TERM OBLIGATIONS") tells the reader which document a verified quote came
    from.

    `text` is PURE FILING TEXT: anything mixed in becomes quotable and could pass
    quote-verification as a filing fact. `truncated` is therefore only a FLAG;
    `prompt._build_user_prompt` renders it as a "(TRUNCATED …)" suffix on the prompt
    header, outside every segment, so the model can tell a severed maturity ladder from a
    complete one."""
    form: str                      # "10-K" | "10-Q"
    accession: str
    title: str                     # as filed, e.g. "Borrowings and Credit Agreements"
    label: str
    text: str
    truncated: bool = False


DebtNote = StatementNote


@dataclass
class ControlsFinding:
    """Management's own conclusion that internal controls were not effective as of
    the filing's period end (research/controls.py).

    `quote` is PURE FILING TEXT and a grounding segment, so, as for StatementNote, nothing
    computed may be mixed into it. `basis` and `as_of` are computed, so they travel in
    the prompt-only `controls.context_line`.
    """
    form: str                      # "10-K"
    accession: str
    basis: str                     # "icfr" | "dcp" — which conclusion was adverse
    as_of: str                     # YYYY-MM-DD the conclusion anchors to
    label: str                     # e.g. "10-K controls conclusion"
    quote: str


@dataclass
class FilingBundle:
    """The documents fed to one research brief. `tenk` is the current, displayed 10-K.
    `tenq_mda` and `added_risks_text` are additive context (may be ""). `cache_key` is
    only the FILING half of the on-disk key (the accessions); the rest is in
    `research/cachekey.py:brief_key`. The prior-year 10-K (diff baseline) is never
    exposed here whole."""
    tenk: FilingText
    primary_accession: str
    cache_key: str
    filing_date: str
    tenq_mda: str = ""
    added_risks_text: str = ""
    text_similarity: Optional[float] = None
    # ^ YoY cosine vs the prior-year 10-K, computed in fetch_bundle. PROMPT-ONLY: a
    # computed number must never enter haystack().
    eightks: list = field(default_factory=list)
    # ^ list[EightKText] (research/eightk.py). Empty keeps the prompt and report
    # byte-identical.
    tenq_accession: str = ""
    # ^ set whenever a 10-Q was LOCATED, whether or not its MD&A parsed.
    # `tenq_accession and not tenq_mda` means the filing was found but Item 2 could not
    # be read; report that as a data gap. See docs/audits/2026-08-14-tenq-mda-recovery-kill.md.
    tenq_added_risks: str = ""
    # ^ Part II Item 1A blocks absent from the 10-K's Item 1A
    # (research/filings.py:_tenq_added_risks). Filing text, so unlike `text_similarity`
    # it enters the haystack, as its own segment.
    debt_notes: list = field(default_factory=list)
    # ^ list[StatementNote] (research/notes.py). Empty keeps the prompt byte-identical.
    # 10-K notes first; a 10-Q may legitimately carry none.
    exposure_notes: list = field(default_factory=list)
    # ^ list[StatementNote], 10-K only (research/notes.py). Empty keeps the prompt
    # byte-identical.
    controls: Optional["ControlsFinding"] = None
    # ^ an ADVERSE internal-control conclusion, or None (the common case). None keeps
    # the prompt byte-identical.
    tenk_period: str = ""
    # ^ the 10-K's period of report (YYYY-MM-DD), so a fiscal year end; "" when unknown.
    # Not filing text: it never enters segments().

    def segments(self) -> list[tuple[str, str]]:
        """The grounding corpus as (provenance label, text) pairs, in the order they
        reach the model. One pair per contiguous span the model sees: each 10-K item is
        its own pair, and an 8-K splits at its `ELISION`, so no quote can verify across a
        section header or an omission. Empty texts are dropped so a label can never
        match the empty string."""
        tenk = self.tenk
        parts = [("10-K", text) for text in (tenk.business, tenk.mda, tenk.risk_factors)]
        parts += [("10-Q MD&A", self.tenq_mda),
                  ("10-Q Part II Item 1A", self.tenq_added_risks),
                  ("newly disclosed risks", self.added_risks_text)]
        parts += [(e.label, piece) for e in self.eightks for piece in e.text.split(ELISION)]
        parts += [(n.label, n.text) for n in self.debt_notes]
        parts += [(n.label, n.text) for n in self.exposure_notes]
        if self.controls is not None:
            parts.append((self.controls.label, self.controls.quote))
        return [(label, text) for label, text in parts if text]

    def haystack(self) -> str:
        """All text shown to the model — the grounding corpus. Excludes the
        prior-year 10-K (never shown), includes the current 10-K + 10-Q MD&A +
        added-risk blocks + any recent 8-K substance."""
        return "\n\n".join(text for _, text in self.segments())


@dataclass
class NewsItem:
    """One event cluster from the company-news feed, already sanitized (research/news.py)."""
    date: str                  # first report in the cluster, UTC YYYY-MM-DD
    source: str
    headline: str
    summary: str = ""
    url: str = ""              # http(s) only, else ""
    reports: int = 1           # articles in the cluster


@dataclass
class PeerRow:
    """One measure of the peer table, already formatted (research/peers.py)."""
    label: str
    company: str               # "—" when missing, "n/m" when not meaningful
    median: str                # median of the peers that report it; "—" when none do
    n: int = 0                 # peers in the median
    rank: str = ""             # e.g. "2nd lowest of 7"; "" when the company is not ranked


@dataclass
class PeerTable:
    """The "Peer comparison" section as recorded with the brief. Status "" means off."""
    status: str = ""
    text: str = ""             # the "Not shown: …" sentence unless status is "shown"
    as_of: str = ""
    ticker: str = ""
    basis: str = ""            # where the peers came from and how they were kept
    peers: list[str] = field(default_factory=list)
    rows: list[PeerRow] = field(default_factory=list)
    masked: list[str] = field(default_factory=list)    # labels hidden for the sector
    relative: str = ""
    growth: str = ""
    # Raw vendor values per ticker (company first), kept for audit; renderers do not read it.
    values: dict = field(default_factory=dict)
    in_prompt: bool = False    # the model saw this table as a context line


@dataclass
class Finding:
    claim: str
    evidence: str
    verified: bool = False
    source: str = ""               # provenance label of the segment that verified it ("" if none)


@dataclass
class Exposure(Finding):
    """One material dependency outside management's control. Verified like a risk."""
    kind: str = ""                 # one of EXPOSURE_KINDS


@dataclass
class Moat:
    summary: str = ""
    # {claim, evidence} pairs, NOT bare strings, so claims can be grounded.
    # An empty `evidence` is valid here (declared inference); see _evidence_pairs.
    sources: list["Finding"] = field(default_factory=list)
    trajectory: Optional[str] = None  # one of TRAJECTORIES, or None


@dataclass
class Conflict:
    signal: str
    tension: str
    filing_says: str = ""          # verbatim quote; "" iff verdict == "silent"
    verdict: str = "silent"        # one of VERDICTS
    verified: bool = False         # set by _verify_grounding (non-silent only)
    source: str = ""               # provenance label of the segment that verified it ("" if none)


@dataclass
class Thesis:
    bull_case: str = ""
    bear_case: str = ""
    what_would_change_my_mind: list[str] = field(default_factory=list)
    takeaway: str = ""             # the one-line TL;DR; `synthesis` aliases it


@dataclass
class PlanCase:
    growth: Optional[float] = None        # yearly FCF growth as a fraction, from the model
    reason: str = ""                      # from the model
    value: Optional[float] = None         # computed value per share


@dataclass
class TradePlan:
    """The model's growth assumptions and what code computed (research/trade_plan.py). Stored
    for every stance; shown only for a final buy."""
    bear: PlanCase = field(default_factory=PlanCase)
    base: PlanCase = field(default_factory=PlanCase)
    bull: PlanCase = field(default_factory=PlanCase)
    review_event: str = ""                # from the model
    review_event_date: str = ""           # from the model, YYYY-MM-DD or ""
    # Python-owned, never from the model:
    review_by: str = ""                   # YYYY-MM-DD
    price: Optional[float] = None
    market_cap: Optional[float] = None
    fcf_base: Optional[float] = None
    fcf_is_latest: bool = False           # else a median of positive years, or `fcf_is_mean`
    fcf_is_mean: bool = False             # the mean of the last years, with a loss year in it
    discount_rate: Optional[float] = None
    years: int = 0
    terminal_growth: Optional[float] = None
    not_shown: str = ""                   # why there are no values; "" when there are
    buy_below: Optional[float] = None     # base value less the safety gap; only in a decision

    @property
    def buy_limit(self) -> Optional[float]:
        """The highest price at which the plan supports a buy; None without values."""
        return self.base.value if self.buy_below is None else self.buy_below


@dataclass
class ScreeningCall:
    stance: str = "HOLD"                  # one of STANCES (post-clamp)
    conviction: str = "LOW"               # one of CONVICTIONS (post-cap)
    rationale: str = ""                   # one sentence: the why
    # Python-owned, authoritative — never from the model:
    decided_without: list[str] = field(default_factory=list)
    not_applicable: list[str] = field(default_factory=list)
    conviction_capped: bool = False
    stance_clamped: bool = False
    clamp_note: str = ""                  # e.g. "tripped negative_fcf gate"
    as_of_price: Optional[float] = None   # price at decision time, for a later hit-rate
    # ScoreCard.confidence at decision time; it drives two conviction guards, so a
    # retrospective can attribute a conviction (docs/audits/2026-08-04-deep-brief-assessment.md D4).
    confidence: Optional[float] = None
    # ScoreCard.composite at decision time: the baseline the stance must beat in
    # `shortlist-calls`. None on older briefs and on unscored cards.
    composite: Optional[float] = None
    # What the MODEL said before apply_guards overwrote `stance`/`conviction`. Python-owned,
    # never parsed from the payload. `clamp_note` names only the gates, so these tell
    # "the gate agreed" from "the gate overruled a Buy". None means the guard did not fire
    # or the brief is older; readers must treat both the same (omit the line).
    model_stance: Optional[str] = None       # pre-clamp stance, set iff stance_clamped
    model_conviction: Optional[str] = None   # pre-cap conviction, set iff conviction_capped
    # None when `research.reverse_dcf` is off and on briefs from before it existed.
    plan: Optional[TradePlan] = None


def _screening_call(payload: dict) -> Optional[ScreeningCall]:
    """Lenient, OPTIONAL parse of payload['call']. Missing/malformed -> None (never
    raises, unlike _thesis) so a brief is never dropped over its capstone. Stance/
    conviction are normalized (upper-cased, spaces->underscores) then validated;
    unknown values coerce to HOLD/LOW."""
    raw = payload.get("call")
    if not isinstance(raw, dict):
        return None
    stance = str(raw.get("stance") or "").strip().upper().replace(" ", "_")
    conviction = str(raw.get("conviction") or "").strip().upper()
    return ScreeningCall(
        stance=stance if stance in STANCES else "HOLD",
        conviction=conviction if conviction in CONVICTIONS else "LOW",
        rationale=str(raw.get("rationale") or ""),
    )


@dataclass
class QualitativeAssessment:
    ticker: str
    as_of: str
    filing_accession: str
    filing_date: str
    model: str
    cost_usd: Optional[float] = None
    stop_reason: Optional[str] = None
    business_model_summary: str = ""
    moat: Moat = field(default_factory=Moat)
    risks: list[Finding] = field(default_factory=list)
    red_flags: list[Finding] = field(default_factory=list)
    management_capital_allocation: str = ""
    management_findings: list[Finding] = field(default_factory=list)
    reconciliation: list[Conflict] = field(default_factory=list)
    thesis: Thesis = field(default_factory=Thesis)
    unverified_count: int = 0
    silent_count: int = 0
    # Declared-inference claims (empty evidence). NOT folded into unverified_count, which
    # is the fabrication signal.
    inference_count: int = 0
    notes: list[str] = field(default_factory=list)
    added_risks: list[Finding] = field(default_factory=list)
    exposures: list[Exposure] = field(default_factory=list)
    cache_key: str = ""        # narrow filing key from assess(); _enrich_card overwrites it
                               # with the wide on-disk key before report.write
    text_similarity: Optional[float] = None   # Lazy-Prices YoY cosine; None == not computed
    stub_sections: list[str] = field(default_factory=list)  # FilingText.stub_sections() of the 10-K
    # The "ROIC persistence" section (research/durability.py) and its status code.
    # Computed AFTER assess() returns; never in the prompt or a grounding segment.
    durability_line: str = ""
    durability_status: str = ""
    # The "Recent news" section (research/news.py), fetched AFTER assess() returns.
    # None means the section was off.
    news: Optional[NewsSection] = None
    # The "Peer comparison" section (research/peers.py), fetched AFTER assess() returns.
    peer_table: Optional[PeerTable] = None
    # Alpha Vantage sections (research/consensus.py, research/transcript.py), fetched AFTER
    # assess() returns. None means the section was off.
    consensus: Optional[ConsensusSection] = None
    transcript: Optional[TranscriptSection] = None
    screening_call: Optional[ScreeningCall] = None

    @property
    def synthesis(self) -> str:
        """The thesis takeaway. Not a dataclass field, so asdict() omits it; see report.write."""
        return self.thesis.takeaway


def _text(v) -> str:
    """A payload string; a missing key or JSON null is "", never the text "None"."""
    return "" if v is None else str(v)


def _list(raw, name: str) -> list:
    """`raw`, or [] when it is missing, null or another empty value. Any other type raises
    ValueError, the only shape error that `assess` retries."""
    if not raw:
        return []
    if not isinstance(raw, list):
        raise ValueError(f"{name} must be a list")
    return raw


def _list_or_text(raw, name: str) -> list:
    """`_list` for a field whose items can be plain text: a bare string is one item, so a
    repeated shape error does not lose the brief."""
    return [raw] if isinstance(raw, str) and raw else _list(raw, name)


def _finding_from(item: dict) -> Finding:
    return Finding(claim=_text(item.get("claim")), evidence=_text(item.get("evidence")))


def _evidence_pairs(raw, limit: Optional[int] = None) -> list[Finding]:
    """Tolerant parse of the two lists where an empty quote is legal (`moat.sources`,
    `management_findings`). Accepts BOTH shapes on purpose:

    - a bare string is the legacy form: claim only, no quote;
    - a dict is the {claim, evidence} form.

    Anything else is skipped. Tolerance is not a style choice here: `_finding_from`
    raises AttributeError on a str, and `assess.py`'s parse-retry catches only
    ValueError/JSONDecodeError — so a model that drifts back to the legacy shape
    would escape the retry and drop the entire brief.
    """
    out: list[Finding] = []
    for item in (raw or []):
        if limit is not None and len(out) >= limit:
            break
        if isinstance(item, str):
            out.append(Finding(claim=item, evidence=""))
        elif isinstance(item, dict):
            out.append(_finding_from(item))
    return out


def _findings(payload: dict, key: str, limit: Optional[int] = None) -> list[Finding]:
    out: list[Finding] = []
    for item in _list(payload.get(key), key):
        if limit is not None and len(out) >= limit:
            break
        if not isinstance(item, dict):
            raise ValueError(f"{key} items must be objects")
        out.append(_finding_from(item))
    return out


def _added_risks(payload: dict, limit: int) -> list[Finding]:
    """Tolerant parse of the optional `added_risks` list (YoY new risks). Missing
    key -> []; malformed (non-dict) items are skipped, never raised — this advisory
    section must not sink an otherwise-valid brief. Truncated to `limit`."""
    raw = payload.get("added_risks")
    items = [i for i in (raw if isinstance(raw, list) else []) if isinstance(i, dict)]
    return [_finding_from(i) for i in items[:max(limit, 0)]]


# `regulator` folds to `regulation`, matching the prompt: the government as customer or
# payer is `government`, as regulator it is `regulation`.
_KIND_ALIASES = {"geographic": "geography", "geographies": "geography", "region": "geography",
                 "country": "geography", "customers": "customer",
                 "customer concentration": "customer", "suppliers": "supplier",
                 "supply chain": "supplier", "commodities": "commodity",
                 "raw materials": "commodity", "currencies": "currency", "fx": "currency",
                 "foreign currency": "currency", "regulatory": "regulation",
                 "regulator": "regulation"}


def _exposures(payload: dict, limit: int, ticker: str = "") -> list[Exposure]:
    """Tolerant parse of the optional `exposures` list. Missing key -> []; a non-dict
    item, or a `kind` outside EXPOSURE_KINDS after case and alias folding, is dropped
    with a stderr line, never raised. Truncated to `limit`, the hard ceiling."""
    out: list[Exposure] = []
    raw = payload.get("exposures")
    for item in (raw if isinstance(raw, list) else []):
        if len(out) >= limit:
            break
        if not isinstance(item, dict):
            log_abstain("exposure dropped", ticker, ValueError("item is not an object"))
            continue
        kind = " ".join(str(item.get("kind") or "").lower().split())
        kind = _KIND_ALIASES.get(kind, kind)
        if kind not in EXPOSURE_KINDS:
            log_abstain("exposure dropped", ticker,
                        ValueError(f"kind {kind[:40]!r} is not one of EXPOSURE_KINDS"))
            continue
        out.append(Exposure(claim=_text(item.get("claim")),
                            evidence=_text(item.get("evidence")), kind=kind))
    return out


def _thesis(payload: dict, max_falsifiers: int = 3) -> "Thesis":
    """Build a Thesis from payload['thesis']. Presence is enforced HERE (must be a
    dict) — NOT via _REQUIRED — mirroring the moat dict-check. Sub-fields default."""
    raw = payload.get("thesis")
    if not isinstance(raw, dict):
        raise ValueError("thesis must be an object")
    key = "what_would_change_my_mind"
    cmm = [str(x) for x in _list_or_text(raw.get(key), key) if x is not None][:max_falsifiers]
    return Thesis(
        bull_case=_text(raw.get("bull_case")),
        bear_case=_text(raw.get("bear_case")),
        what_would_change_my_mind=cmm,
        takeaway=_text(raw.get("takeaway")),
    )


def _reconciliation(payload: dict, *, valid_signals: set[str],
                    max_conflicts: int = 3, ticker: str = "") -> list[Conflict]:
    """Build the reconciliation list, best-effort. Fully optional: a missing key →
    []. A malformed/unresolved-signal conflict is DROPPED with a stderr line (never
    raises, unlike _findings). Bad verdict is coerced to 'silent'. Truncated to max_conflicts."""
    out: list[Conflict] = []
    raw = payload.get("reconciliation")
    if raw is not None and not isinstance(raw, list):
        log_abstain("reconciliation entry dropped", ticker, ValueError("not a list"))
        raw = None
    for item in raw or []:
        if len(out) >= max_conflicts:
            break
        if not isinstance(item, dict):
            log_abstain("reconciliation entry dropped", ticker,
                        ValueError("item is not an object"))
            continue
        signal = _signal_token(item.get("signal", ""))
        if signal not in valid_signals:
            log_abstain("reconciliation entry dropped", ticker,
                        ValueError(f"signal {signal[:40]!r} is not a valid signal"))
            continue
        verdict = item.get("verdict")
        if verdict not in VERDICTS:
            verdict = "silent"
        out.append(Conflict(signal=signal, tension=_text(item.get("tension")),
                            filing_says=_text(item.get("filing_says")), verdict=verdict))
    return out


def assessment_from_payload(payload: dict, *, ticker: str, as_of: str, accession: str,
                            filing_date: str, model: str, cost_usd: Optional[float],
                            stop_reason: Optional[str],
                            valid_signals: Optional[set[str]] = None,
                            max_conflicts: int = 3,
                            max_falsifiers: int = 3,
                            max_risks: int = 8,
                            max_red_flags: int = 8,
                            max_added_risks: int = 8,
                            max_moat_sources: int = 6,
                            max_management_findings: int = 6,
                            max_exposures: int = 5) -> QualitativeAssessment:
    """Build a QualitativeAssessment from the model's parsed JSON.
    Raises ValueError if required keys are missing/mistyped or thesis is not a dict."""
    missing = [k for k in _REQUIRED if k not in payload]
    if missing:
        raise ValueError(f"missing keys: {missing}")
    moat_raw = payload["moat"]
    if not isinstance(moat_raw, dict):
        raise ValueError("moat must be an object")
    trajectory = moat_raw.get("trajectory")
    moat = Moat(
        summary=_text(moat_raw.get("summary")),
        sources=_evidence_pairs(_list_or_text(moat_raw.get("sources"), "moat.sources"),
                                max_moat_sources),
        trajectory=trajectory if trajectory in TRAJECTORIES else None,
    )
    vs = valid_signals if valid_signals is not None else default_valid_signals()
    return QualitativeAssessment(
        ticker=ticker, as_of=as_of, filing_accession=accession, filing_date=filing_date,
        model=model, cost_usd=cost_usd, stop_reason=stop_reason,
        business_model_summary=_text(payload["business_model_summary"]),
        moat=moat,
        risks=_findings(payload, "risks", max_risks),
        red_flags=_findings(payload, "red_flags", max_red_flags),
        management_capital_allocation=_text(payload["management_capital_allocation"]),
        management_findings=_evidence_pairs(
            _list_or_text(payload.get("management_findings"), "management_findings"),
            max_management_findings),
        reconciliation=_reconciliation(payload, valid_signals=vs, max_conflicts=max_conflicts,
                                       ticker=ticker),
        thesis=_thesis(payload, max_falsifiers=max_falsifiers),
        added_risks=_added_risks(payload, max_added_risks),
        exposures=_exposures(payload, max_exposures, ticker),
    )
