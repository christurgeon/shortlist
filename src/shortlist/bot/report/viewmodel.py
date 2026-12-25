"""Renderer-agnostic snapshot of one report. Pure data; no I/O, no optional deps."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import TYPE_CHECKING

from shortlist.models import ScoreCard, rank_key

from .theme import SUBS

if TYPE_CHECKING:
    from shortlist.research.consensus import ConsensusSection
    from shortlist.research.decision import DecisionSection
    from shortlist.research.industry import IndustrySection
    from shortlist.research.models import PeerTable, TradePlan
    from shortlist.research.news import NewsSection
    from shortlist.research.reverse_dcf import ImpliedGrowth
    from shortlist.research.transcript import TranscriptSection


@dataclass
class MetricsVM:
    price: float | None = None
    market_cap: float | None = None
    pe_ttm: float | None = None            # StockMetrics.trailing_pe()
    pe_last_year: float | None = None      # set only when the value score uses this one
    pe_median_5y: float | None = None
    fcf_yield: float | None = None
    peg: float | None = None
    roe: float | None = None
    roic: float | None = None
    gross_margin: float | None = None
    net_margin: float | None = None
    debt_to_equity: float | None = None
    revenue_cagr: float | None = None
    eps_cagr: float | None = None
    price_vs_200dma: float | None = None
    rel_strength_6m: float | None = None
    realized_vol: float | None = None
    max_drawdown: float | None = None
    rating_buy: int | None = None
    rating_hold: int | None = None
    rating_sell: int | None = None
    # Rating REVISION over `rating_months` (deltas only — see data/models.py:Analyst).
    rating_months: int | None = None
    rating_buy_delta: int | None = None
    rating_hold_delta: int | None = None
    rating_sell_delta: int | None = None
    target_upside: float | None = None   # from StockMetrics.upside_to_target()
    insider_net_6m: float | None = None
    piotroski_f: int | None = None        # Core-6 quality, 0..6
    piotroski_f_legs: int | None = None   # legs evaluated (the "/N" denominator)
    net_debt_to_ebitda: float | None = None   # display-floored to >=0 (net cash -> 0.0x)
    short_pct_outstanding: float | None = None
    days_to_cover: float | None = None
    short_interest_rising: bool | None = None
    earnings_beats: int | None = None
    earnings_quarters: int | None = None
    earnings_avg_surprise_pct: float | None = None
    earnings_days_to_next: int | None = None
    implied_growth: "ImpliedGrowth | None" = None


@dataclass
class FindingVM:
    """One grounded claim. `status` is the reader-facing verification state, and the
    four values are NOT interchangeable:

    - `verified`   — the quote was located in one document shown to the model;
    - `unverified` — a quote was offered and could NOT be located, or a list that
      needs a quote has none (the fabrication signal);
    - `inference`  — the model declared the claim as its own, quoting nothing. Legal
      in `moat.sources` and `management_findings` ONLY;
    - `unknown`    — the brief predates verification, so nothing was ever checked.
      Rendering this as `unverified` would assert a failure that never happened.
    """
    claim: str = ""
    evidence: str = ""
    source: str = ""       # provenance label of the document that verified it
    status: str = "unknown"


@dataclass
class ReconciliationVM:
    signal: str = ""
    tension: str = ""
    filing_says: str = ""
    source: str = ""
    status: str = "unknown"   # FindingVM statuses, plus "silent" (filing did not address it)


@dataclass
class LeadVM:
    """The call that leads the report: the decision when one is shown, else the screening call.
    Its reason, its plan and its events always come from the same call."""
    stance: str = ""
    label: str = ""
    conviction: str = ""
    decided: bool = False                 # from research/decision.py
    reason: str = ""                      # the model's own reason
    rule: str = ""                        # why a rule replaced the model's stance; "" if none did
    change: str = ""                      # against the previous report's call of the same kind
    changes: list[tuple[str, str]] = field(default_factory=list)   # (supports | weakens, text)
    events: list[str] = field(default_factory=list)
    exits: list[str] = field(default_factory=list)
    plan_lines: list[str] = field(default_factory=list)
    plan: "TradePlan | None" = None       # only when it has values to show
    more: list[tuple[str, list[str]]] = field(default_factory=list)   # rows no open card shows


@dataclass
class AssessmentVM:
    business_model: str = ""
    takeaway: str = ""                    # one-line TL;DR (synthesis / thesis.takeaway)
    moat: str = ""                        # moat.summary prose
    reconciliation: list[ReconciliationVM] = field(default_factory=list)
    bull_case: str = ""
    bear_case: str = ""
    change_my_mind: list[str] = field(default_factory=list)
    risks: list[FindingVM] = field(default_factory=list)
    red_flags: list[FindingVM] = field(default_factory=list)
    added_risks: list[FindingVM] = field(default_factory=list)
    # The kind leads the claim ("Customer — …"). A record without the key loads as [].
    exposures: list[FindingVM] = field(default_factory=list)
    moat_sources: list[FindingVM] = field(default_factory=list)
    management_findings: list[FindingVM] = field(default_factory=list)
    capital_allocation: str = ""
    # Straight from the record, never recomputed here: research/grounding.py owns the
    # classification and the two populations must not be mixed (see FindingVM).
    unverified_count: int = 0
    inference_count: int = 0
    stub_sections: list[str] = field(default_factory=list)
    # The deterministic "ROIC persistence" section, as research/durability.py wrote it.
    # "" on a brief written with the section off, and on every brief from before it existed.
    roic_persistence: str = ""
    roic_persistence_shown: bool = False
    # The computed "Capital allocation" section, as research/capital_allocation.py wrote it;
    # "" on every brief from before it existed. Not the model's `capital_allocation` prose.
    capital_allocation_computed: str = ""
    capital_allocation_computed_shown: bool = False
    # The "Recent news" section as research/news.py recorded it; None on a brief written
    # with the section off and on every brief from before it existed.
    news: "NewsSection | None" = None
    # The "Peer comparison" section as research/peers.py recorded it; None on a brief written
    # with the section off and on every brief from before it existed.
    peers: "PeerTable | None" = None
    # The Alpha Vantage sections as research/consensus.py and research/transcript.py
    # recorded them; None on a brief written with them off or before they existed.
    consensus: "ConsensusSection | None" = None
    transcript: "TranscriptSection | None" = None
    # From research/industry_fetch.py's own file, which research/phase.py adds to the record.
    industry: "IndustrySection | None" = None
    # From research/decision.py's own file, added the same way. Leads the call when it is shown.
    decision: "DecisionSection | None" = None
    call_stance: str = ""
    call_label: str = ""
    call_conviction: str = ""
    call_rationale: str = ""
    call_watch: str = ""
    call_decided_without: list[str] = field(default_factory=list)
    # The stance the gate replaced; empty when nothing was clamped.
    call_model_stance: str = ""
    # research/trade_plan.py lines; [] unless the call is a buy with a plan in its record.
    call_plan: list[str] = field(default_factory=list)
    # The same plan as numbers, only when `call_plan` shows its values.
    call_plan_values: "TradePlan | None" = None
    # One sentence that compares the call with the previous brief; "" without one.
    call_change: str = ""
    # The same sentence for the decision, against the previous decision.
    decision_change: str = ""

    @property
    def lead_stance(self) -> str:
        """The decision's stance when one is shown, else the screening call's."""
        call = self.decision.call if self.decision else None
        return call.stance if call else self.call_stance

    @property
    def lead_label(self) -> str:
        from ...research.models import stance_label
        call = self.decision.call if self.decision else None
        return stance_label(call.stance) if call else self.call_label

    @property
    def filings_only(self) -> LeadVM:
        clamped = bool(self.call_model_stance)
        return LeadVM(
            self.call_stance, self.call_label, self.call_conviction,
            reason="" if clamped else self.call_rationale, rule=self.call_rationale if clamped else "",
            change=self.call_change, exits=self.change_my_mind, plan_lines=self.call_plan,
            plan=self.call_plan_values)

    @property
    def lead(self) -> LeadVM:
        s = self.decision
        if s is None or s.call is None:
            return self.filings_only
        from ...research import decision, trade_plan
        call, rows = s.call, dict(decision.details(s))
        # The values bound every stance of a decision, so they show for a Hold or an Avoid too.
        full = trade_plan.lines(call.plan, "BUY")
        valued = len(full) > 1
        lines = trade_plan.lines(call.plan, call.stance) or (rows.get("Values", []) if valued else [])
        shown = {"What the newer evidence changes", "Next events", "Wrong if", "Values"}
        if not call.stance_clamped:
            shown.add("Why")
        return LeadVM(
            call.stance, self.lead_label, call.conviction, decided=True, reason=call.rationale,
            rule=rows["Why"][0] if call.stance_clamped else "", change=self.decision_change,
            changes=[(p.direction, f"{p.text} (Source: {', '.join(p.sources)})") for p in s.changes],
            events=[f"{p.date}: {p.text}" if p.date else p.text for p in s.catalysts],
            exits=s.exit_if, plan_lines=lines, plan=call.plan if valued else None,
            more=[(label, x) for label, x in rows.items() if label not in shown])


@dataclass
class LeaderVM:
    ticker: str
    name: str | None
    composite: float
    subscores: dict[str, float | None]
    masked: set[str]
    gates: list[str]
    flags: list[str]
    confidence: float | None
    thin: bool
    scored: bool
    coverage_note: str | None
    metrics: MetricsVM
    assessment: AssessmentVM | None


@dataclass
class ReportVM:
    session: date
    leaders: list[LeaderVM]
    notes: list[str] = field(default_factory=list)
    macro: "object | None" = None   # data.macro.MacroContext | None
    portfolio: "object | None" = None   # shortlist.portfolio.PortfolioSummary | None
    deep_block: list[str] = field(default_factory=list)   # non-gated tickers for the /deep handoff


def _status(item: dict, *, inference_ok: bool) -> str:
    """A record written before `verified` existed carries no verification at all, so
    it is `unknown` rather than a failure."""
    from ...research.report import finding_status
    if "verified" not in item:
        return "unknown"
    return finding_status(item.get("verified"), item.get("evidence"), inference_ok=inference_ok)


def _finding(x, *, inference_ok: bool) -> FindingVM:
    """Tolerates the bare-string form for the same reason research/models.py does:
    an advisory list must never sink an otherwise-valid brief."""
    if not isinstance(x, dict):
        return FindingVM(claim=str(x))
    return FindingVM(claim=str(x.get("claim", "")), evidence=str(x.get("evidence", "")),
                     source=str(x.get("source", "")),
                     status=_status(x, inference_ok=inference_ok))


def _findings(raw, *, inference_ok: bool = False) -> list[FindingVM]:
    return [_finding(x, inference_ok=inference_ok) for x in (raw or [])]


def _exposures(raw) -> list[FindingVM]:
    out = []
    for x in (raw or []):
        if not isinstance(x, dict):
            continue
        f = _finding(x, inference_ok=False)
        kind = str(x.get("kind") or "").strip()
        if kind:
            f.claim = f"{kind.capitalize()} — {f.claim}"
        out.append(f)
    return out


def _reconciliation(raw) -> list[ReconciliationVM]:
    out = []
    for e in (raw or []):
        if not isinstance(e, dict):
            continue
        silent = str(e.get("verdict") or "") == "silent"
        out.append(ReconciliationVM(
            signal=str(e.get("signal", "")), tension=str(e.get("tension", "")),
            filing_says=str(e.get("filing_says", "")), source=str(e.get("source", "")),
            status="silent" if silent else _status(e, inference_ok=False)))
    return out


def _call_change(prev, label: str, conviction: str) -> str:
    """The sentence for `previous_call` or `previous_decision`, which research/phase.py adds to
    the record."""
    from ...research.models import stance_label
    if not isinstance(prev, dict) or not label:
        return ""
    was, was_conviction = stance_label(str(prev.get("stance"))), str(prev.get("conviction") or "")
    day = prev.get("as_of")
    if was != label:
        text = f"Changed: the report of {day} said {was}."
    elif was_conviction and was_conviction != conviction:
        text = (f"Same call as the report of {day}, but the confidence was "
                f"{was_conviction.lower()} then.")
    else:
        return f"Same call as the report of {day}."
    if prev.get("same_method") is False:
        text += " The method also changed after that report, so the reason may not be the company."
    return text


def _assessment_vm(rec: dict) -> AssessmentVM:
    from ...research.consensus import from_record as consensus_from_record
    from ...research.decision import from_record as decision_from_record
    from ...research.industry import from_record as industry_from_record
    from ...research.models import stance_label
    from ...research.news import from_record as news_from_record
    from ...research.peers import from_record as peers_from_record
    from ...research.report import clamp_reason, watch_line
    from ...research.trade_plan import from_record as plan_from_record
    from ...research.trade_plan import lines as plan_lines
    from ...research.transcript import from_record as transcript_from_record
    th = rec.get("thesis") or {}
    sc = rec.get("screening_call") if isinstance(rec.get("screening_call"), dict) else None
    cmm = [str(x) for x in (th.get("what_would_change_my_mind") or [])]
    watch = watch_line(cmm, th.get("bear_case")) if sc else ""
    stance = sc.get("stance", "") if sc else ""
    model_stance = (sc.get("model_stance") or "") if sc else ""
    if sc and sc.get("stance_clamped"):
        was = stance_label(model_stance) if model_stance else ""
        call_rationale = clamp_reason(sc.get("clamp_note") or "", was)
        if was:
            call_rationale += "."
    else:
        call_rationale = (sc.get("rationale") or "") if sc else ""
    plan = plan_from_record(sc.get("plan")) if sc else None
    shown_plan = plan_lines(plan, stance)
    label = stance_label(stance) if stance else ""
    conviction = (sc.get("conviction") or "") if sc else ""
    mo = rec.get("moat")
    moat = (mo if isinstance(mo, dict) else {}).get("summary", "") or ""
    decided = decision_from_record(rec.get("decision"))
    decided_call = decided.call if decided else None
    return AssessmentVM(
        business_model=rec.get("business_model_summary", "") or "",
        takeaway=(rec.get("synthesis") or th.get("takeaway", "") or ""),
        moat=moat,
        reconciliation=_reconciliation(rec.get("reconciliation")),
        bull_case=th.get("bull_case", "") or "",
        bear_case=th.get("bear_case", "") or "",
        change_my_mind=cmm,
        risks=_findings(rec.get("risks")),
        red_flags=_findings(rec.get("red_flags")),
        added_risks=_findings(rec.get("added_risks")),
        exposures=_exposures(rec.get("exposures")),
        moat_sources=_findings((mo if isinstance(mo, dict) else {}).get("sources"),
                               inference_ok=True),
        management_findings=_findings(rec.get("management_findings"), inference_ok=True),
        unverified_count=int(rec.get("unverified_count") or 0),
        inference_count=int(rec.get("inference_count") or 0),
        stub_sections=[str(x) for x in (rec.get("stub_sections") or [])],
        roic_persistence=str(rec.get("durability_line") or ""),
        roic_persistence_shown=rec.get("durability_status") == "shown",
        capital_allocation_computed=str(rec.get("capital_allocation_line") or ""),
        capital_allocation_computed_shown=rec.get("capital_allocation_status") == "shown",
        news=news_from_record(rec),
        peers=peers_from_record(rec.get("peer_table")),
        consensus=consensus_from_record(rec.get("consensus")),
        transcript=transcript_from_record(rec.get("transcript")),
        industry=industry_from_record(rec.get("industry")),
        decision=decided,
        decision_change=_call_change(rec.get("previous_decision"), stance_label(decided_call.stance),
                                     decided_call.conviction) if decided_call else "",
        capital_allocation=rec.get("management_capital_allocation", "") or "",
        call_stance=stance,
        call_label=label,
        call_conviction=conviction,
        call_rationale=call_rationale,
        call_watch=watch,
        call_decided_without=[str(x) for x in ((sc.get("decided_without") if sc else None) or [])],
        call_model_stance=model_stance,
        call_plan=shown_plan,
        # A plan without values gives one line: the reason.
        call_plan_values=plan if len(shown_plan) > 1 else None,
        call_change=_call_change(rec.get("previous_call"), label, conviction),
    )


def call_one_liner(rec: dict) -> str | None:
    """Plain-text one-liner for the bot reply, or None if no call. Reuses _assessment_vm."""
    from ...research.models import stance_label
    vm = _assessment_vm(rec)
    if not vm.call_stance:
        return None
    if vm.decision is not None and vm.decision.call is not None:
        from ...research.decision import headline
        return " — wrong if: ".join([headline(vm.decision), *vm.decision.exit_if[:1]])
    line = vm.call_label
    if vm.call_model_stance:
        # A clamped call reads as a rule overriding a judgment, not as the model's view.
        line += f" (gate override — model said {stance_label(vm.call_model_stance)})"
    if vm.call_conviction:
        line += f" · conviction {vm.call_conviction.title()}"
    if vm.call_watch:
        line += f" — but watch: {vm.call_watch}"
    return line


def _implied_growth(m, reverse_dcf_cfg) -> "ImpliedGrowth | None":
    """The /deep prompt's reverse-DCF result, from the same FCF column and config; None
    also when the latest finite FCF is not positive."""
    if not reverse_dcf_cfg:
        return None
    from ...research import reverse_dcf
    ig = reverse_dcf.implied_growth(
        reverse_dcf.fcf_column(getattr(m, "financial_series", None)),
        getattr(m, "market_cap", None), reverse_dcf_cfg)
    # A positive base from an older year must not read as healthy while the name burns cash.
    if ig is None or ig.base.latest <= 0:
        return None
    return ig


def _metrics_vm(m, reverse_dcf_cfg: dict | None = None) -> MetricsVM:
    if m is None:
        return MetricsVM()
    return MetricsVM(
        price=m.price, market_cap=m.market_cap, pe_ttm=m.trailing_pe(),
        pe_last_year=m.pe_ttm if m.pe_is_last_year else None,
        pe_median_5y=m.pe_median_5y, fcf_yield=m.fcf_yield, peg=m.peg, roe=m.roe,
        roic=m.roic, gross_margin=m.gross_margin, net_margin=m.net_margin,
        debt_to_equity=m.debt_to_equity, revenue_cagr=m.revenue_cagr, eps_cagr=m.eps_cagr,
        price_vs_200dma=m.price_vs_200dma, rel_strength_6m=m.rel_strength_6m,
        realized_vol=m.realized_vol, max_drawdown=m.max_drawdown,
        rating_buy=m.rating_buy, rating_hold=m.rating_hold, rating_sell=m.rating_sell,
        rating_months=m.rating_months, rating_buy_delta=m.rating_buy_delta,
        rating_hold_delta=m.rating_hold_delta, rating_sell_delta=m.rating_sell_delta,
        target_upside=m.upside_to_target(), insider_net_6m=m.insider_net_6m,
        piotroski_f=m.piotroski_f, piotroski_f_legs=m.piotroski_f_legs,
        # net cash (negative) floors to 0.0x for display, matching the --json output.
        net_debt_to_ebitda=(max(0.0, m.net_debt_to_ebitda)
                            if m.net_debt_to_ebitda is not None else None),
        short_pct_outstanding=m.short_pct_outstanding, days_to_cover=m.days_to_cover,
        short_interest_rising=m.short_interest_rising,
        earnings_beats=m.earnings_beats, earnings_quarters=m.earnings_quarters,
        earnings_avg_surprise_pct=m.earnings_avg_surprise_pct,
        earnings_days_to_next=m.earnings_days_to_next,
        implied_growth=_implied_growth(m, reverse_dcf_cfg))


def _leader_vm(c: ScoreCard, assessments: dict[str, dict],
               reverse_dcf_cfg: dict | None = None) -> LeaderVM:
    subs = {s: getattr(c, s, None) for s in SUBS}
    masked = {a["field"] for a in getattr(c, "abstentions", [])
              if isinstance(a, dict) and a.get("scope") == "subscore"
              and a.get("reason") == "inapplicable"}
    if any(isinstance(a, dict) and a.get("field") == "fcf_yield" and a.get("scope") == "leg"
           and a.get("reason") == "inapplicable" for a in getattr(c, "abstentions", [])):
        reverse_dcf_cfg = None   # the sector mask rules FCF structurally undefined
    note = c.coverage.note if (c.coverage is not None and c.coverage.note) else None
    rec = assessments.get(c.ticker)
    return LeaderVM(
        ticker=c.ticker,
        name=getattr(c.metrics, "name", None) if c.metrics else None,
        composite=c.composite, subscores=subs, masked=masked,
        gates=list(c.gates), flags=list(getattr(c, "flags", [])),
        confidence=getattr(c, "confidence", None), thin=getattr(c, "thin", False),
        scored=getattr(c, "scored", True), coverage_note=note,
        metrics=_metrics_vm(c.metrics, reverse_dcf_cfg),
        assessment=_assessment_vm(rec) if rec else None)


def build_view_model(cards, session: date, *, assessments: dict[str, dict],
                     macro=None, portfolio=None, notes=None,
                     reverse_dcf_cfg: dict | None = None) -> ReportVM:
    ordered = sorted(cards, key=rank_key, reverse=True)
    leaders = [_leader_vm(c, assessments, reverse_dcf_cfg) for c in ordered]
    # /deep handoff: non-gated, scored leaders only (a gated/not-scored name can't pass),
    # in conviction (rank_key) order. Suppressed for /portfolio reports (held names).
    # Names that already have an assessment in this report are excluded too, so a brief
    # never suggests the `/deep` run that produced it.
    deep_block = ([ld.ticker for ld in leaders
                   if not ld.gates and ld.scored and ld.ticker not in (assessments or {})]
                  if portfolio is None else [])
    return ReportVM(
        session=session,
        leaders=leaders,
        notes=list(notes or []),
        macro=macro,
        portfolio=portfolio,
        deep_block=deep_block)
