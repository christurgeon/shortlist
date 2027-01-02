"""Build the user prompt of the research brief from the filing and the ScoreCard."""
from __future__ import annotations

from typing import Optional

from .._util import is_finite_number
from . import analyst_revision as analyst_revision_ctx
from . import beneish as beneish_ctx
from . import controls as controls_mod
from . import earnings as earnings_ctx
from . import expectations, reverse_dcf
from . import gov_contracts as gov_contracts_ctx
from . import inventory as inventory_ctx
from . import lobbying as lobbying_ctx
from . import options as options_ctx
from . import peers as peers_ctx
from . import proxy as proxy_ctx
from .coverage_caveat import coverage_caveats
from .models import FilingBundle

# (renderer module, `research` config key) for each auxiliary quant-context line, in prompt
# order. `cachekey` hashes the same lines, so a line added here is also in the brief key.
CONTEXT_LINES = ((gov_contracts_ctx, "gov_contracts"), (lobbying_ctx, "lobbying"),
                 (earnings_ctx, "earnings"), (inventory_ctx, "inventory"),
                 (analyst_revision_ctx, "analyst_revision"), (beneish_ctx, "beneish"))

# Per-list ceilings (research.max_*), shared by the prompt text and the parser.
_CAP_DEFAULTS = {"max_risks": 8, "max_red_flags": 8, "max_added_risks": 8,
                 "max_exposures": 5, "max_conflicts": 3, "max_moat_sources": 6,
                 "max_management_findings": 6, "max_falsifiers": 3}


def _caps(rcfg: dict) -> dict:
    return {k: rcfg.get(k, d) for k, d in _CAP_DEFAULTS.items()}


def _data_gaps_line(card) -> str:
    dw, na = coverage_caveats(card)
    parts = []
    if dw:
        parts.append("missing: " + "; ".join(dw))
    if na:
        parts.append("not applicable: " + "; ".join(na))
    if not parts:
        return ""
    return "DATA GAPS (factor into conviction): " + ". ".join(parts) + ".\n"


def _fmt_usd(val) -> str:
    """' $X.XM' / ' $XK' / ' $X' magnitude, or '' if not numeric. abs() so a
    direction-signed source value never renders as '$-0.5M' (direction is `kind`)."""
    if not isinstance(val, (int, float)):
        return ""
    a = abs(val)
    if a >= 1e6:
        return f" ${a / 1e6:.1f}M"
    if a >= 1e3:
        return f" ${a / 1e3:.0f}K"
    return f" ${a:.0f}"


def _insider_line(insider_recent: Optional[list], cfg: Optional[dict]) -> str:
    """One context line of recent Form-4 trades, or '' to omit (disabled / no trades).
    Prompt context only — never enters the grounding haystack."""
    if not cfg or not cfg.get("enabled", False) or not insider_recent:
        return ""
    items = []
    for t in insider_recent[:int(cfg.get("max_items", 6))]:
        verb = {"buy": "bought", "sell": "sold"}.get(t.get("kind"), t.get("kind") or "traded")
        who = " ".join(x for x in (t.get("role"), t.get("name")) if x) or "insider"
        dt = f" ({t['date']})" if t.get("date") else ""
        items.append(f"{who} {verb}{_fmt_usd(t.get('value'))}{dt}")
    if not items:
        return ""
    return ("\n\nRecent insider trades (context only — Form 4 derived, not 10-K text): "
            + "; ".join(items) + ".")


def _macro_line(macro, cfg: Optional[dict]) -> str:
    """One run-level macro context line, or '' to omit (disabled / no macro fetched).
    Prompt context only, never the grounding haystack. A fixed template of rate and
    credit levels, not free text: it must change how THIS company's numbers are read,
    not invite market-timing prose."""
    if not cfg or not cfg.get("enabled", False) or macro is None:
        return ""
    parts = [(lbl, getattr(macro, attr, None)) for lbl, attr in
             (("10y Treasury", "dgs10"), ("10y-2y", "t10y2y"),
              ("HY OAS", "hy_oas"), ("VIX", "vix"), ("fed funds", "fedfunds"))]
    body = ", ".join(f"{lbl} {v:.2f}" for lbl, v in parts if v is not None)
    if not body:
        return ""
    regime = getattr(macro, "regime", None) or "unknown"
    return ("\n\nMacro backdrop (context only — run-level, NOT company data; weigh it "
            "only where it changes how THIS company's numbers read — discount rate, "
            f"financing cost, cyclicality): {body}; regime {regime}.")


def _similarity_line(similarity: Optional[float]) -> str:
    """One prompt context line for the Lazy-Prices YoY text change, or "" to omit.
    PROMPT-ONLY: a computed cosine is not filing text and must not pass quote-verification."""
    if similarity is None:
        return ""
    rewritten = max(0.0, min(1.0, 1.0 - float(similarity)))
    return ("\n\nFiling-text change vs the prior-year 10-K (context only — computed, "
            f"NOT filing text): risk-factor + MD&A language is {rewritten * 100:.0f}% "
            f"rewritten (cosine {similarity:.2f}). Cohen-Malloy-Nguyen (2020) associate "
            "large year-over-year rewrites with weaker forward returns; treat it as a "
            "prompt to look for WHAT changed, not as a verdict.")


def _build_user_prompt(bundle: FilingBundle, config: dict, card=None,
                       filing_events: Optional[list] = None,
                       insider_recent: Optional[list] = None,
                       proxy_facts=None, macro=None, options_surface=None,
                       earnings_moves: Optional[list] = None, peer_table=None) -> str:
    rcfg = config.get("research", {})
    filing = bundle.tenk
    scfg = (config.get("research") or {}).get("screening_call") or {}
    gaps_line = _data_gaps_line(card) if (scfg.get("enabled", True) and card is not None) else ""
    quant = _quant_context(card, gaps_line, rcfg.get("reverse_dcf"),
                           *(rcfg.get(key) for _, key in CONTEXT_LINES))
    events_line = ""
    if filing_events:
        # Item codes come free from the filings index; Item 4.02 (non-reliance) matters most.
        parts = []
        for e in filing_events[:6]:
            codes = e.get("items")
            label = e["form"] + (f" (items {codes})" if codes else "")
            parts.append(f"{label} filed {e['filed']}")
        items = "; ".join(parts)
        events_line = (
            "\n\nRecent SEC filings (context only — do not treat as 10-K text): "
            f"{items}.")
    insider_line = _insider_line(insider_recent, rcfg.get("insider_detail"))
    # Proxy compensation & governance: PROMPT-ONLY, never the haystack.
    proxy_ctx_line = proxy_ctx.context_line(proxy_facts, rcfg.get("proxy"))
    proxy_section = f"\n\n{proxy_ctx_line}" if proxy_ctx_line else ""
    # Options surface: PROMPT-ONLY. A market price must not pass as a filing fact.
    options_line = options_ctx.context_line(
        options_surface, getattr(card, "metrics", None), rcfg.get("options"),
        earnings_moves=earnings_moves)
    options_section = f"\n\n{options_line}" if options_line else ""
    # Vendor peer table: PROMPT-ONLY, like the options line.
    peer_line = peers_ctx.context_line(peer_table)
    peer_section = f"\n\n{peer_line}" if peer_line else ""
    macro_section = _macro_line(macro, rcfg.get("macro"))
    similarity_section = _similarity_line(getattr(bundle, "text_similarity", None))
    tenq_section = ""
    if bundle.tenq_mda:
        tenq_section = (f"=== LATEST 10-Q — MD&A (current quarter) ===\n"
                        f"{bundle.tenq_mda}\n\n")
    elif getattr(bundle, "tenq_accession", ""):
        # A 10-Q exists but Item 2 would not parse. Say so, or the model reads "no
        # quarterly MD&A" as "nothing changed". PROMPT-ONLY, never a haystack segment.
        tenq_section = (
            "=== LATEST 10-Q — MD&A UNAVAILABLE ===\n"
            "A 10-Q was filed for the current quarter, but its Part I Item 2 (MD&A) could "
            "not be extracted, so NO quarterly MD&A appears in this brief. Treat that as a "
            "data gap in the evidence available to you, NOT as evidence that nothing "
            "changed this quarter, and do not infer quarterly trends from its absence.\n\n")
    # Risk-factor CHANGES already diffed against the 10-K Item 1A
    # (research/filings.py:_tenq_added_risks). Empty => byte-identical prompt.
    tenq_risk_section = ""
    if getattr(bundle, "tenq_added_risks", ""):
        tenq_risk_section = (
            f"=== LATEST 10-Q — PART II ITEM 1A (RISK FACTORS NEW SINCE THE 10-K) ===\n"
            f"{bundle.tenq_added_risks}\n\n")
    # Placed after the 10-Q MD&A: both are fresher than the 10-K. Empty => byte-identical prompt.
    eightk_section = "".join(
        f"=== RECENT 8-K — {e.filed}, Item(s) {e.items} ===\n{e.text}\n\n"
        for e in getattr(bundle, "eightks", None) or [])
    # Debt & liquidity notes: the maturity-ladder input for the refinancing-coverage ask.
    # Empty => byte-identical prompt. The "(TRUNCATED …)" suffix lives in the HEADER,
    # never in `n.text`, which is a grounding segment (see research/notes.py).
    # Exposure notes follow the debt notes, as in `FilingBundle.segments`.
    notes_section = "".join(
        f"=== {n.form} STATEMENT NOTE — {n.title}"
        f"{' (TRUNCATED — this note continues beyond what is shown)' if n.truncated else ''}"
        f" ===\n{n.text}\n\n"
        for n in [*(getattr(bundle, "debt_notes", None) or []),
                  *(getattr(bundle, "exposure_notes", None) or [])])
    added_section = ""
    if bundle.added_risks_text:
        added_section = (f"=== NEWLY ADDED RISK FACTORS (vs prior-year 10-K) ===\n"
                         f"{bundle.added_risks_text}\n\n")
    # The adverse-conclusion QUOTE is a grounding segment, so it must be rendered here:
    # a segment the model never saw could still verify a quote. The derived verdict
    # rides in `controls_line`, outside the haystack (research/controls.py:context_line).
    controls = getattr(bundle, "controls", None)
    controls_section = ""
    if controls is not None:
        controls_section = (f"=== {controls.form} — INTERNAL CONTROL CONCLUSION ===\n"
                            f"{controls.quote}\n\n")
    controls_line = controls_mod.context_line(controls)
    controls_ctx = f"\n\n{controls_line}" if controls_line else ""
    caps = _caps(rcfg)
    return (
        f"Ticker: {filing.ticker}\nAccession: {filing.accession}\n\n"
        f"{quant}"
        f"=== ITEM 1 — BUSINESS ===\n{filing.business}\n\n"
        f"=== ITEM 7 — MD&A ===\n{filing.mda}\n\n"
        f"=== ITEM 1A — RISK FACTORS ===\n{filing.risk_factors}\n\n"
        f"{tenq_section}"
        f"{tenq_risk_section}"
        f"{eightk_section}"
        f"{notes_section}"
        f"{controls_section}"
        f"{added_section}"
        f"Return at most {caps['max_risks']} risks, "
        f"{caps['max_red_flags']} red_flags, "
        f"{caps['max_added_risks']} added_risks, "
        f"{caps['max_exposures']} exposures, "
        f"{caps['max_conflicts']} reconciliation entries, "
        f"{caps['max_moat_sources']} moat.sources, "
        f"{caps['max_management_findings']} management_findings, and "
        f"{caps['max_falsifiers']} 'what would change my mind' items, "
        "most material first. Those are HARD CEILINGS, not targets: apply the "
        "materiality bar and stop when the material items run out. A short list is "
        "the correct answer whenever the filing supports a short list."
        f"{events_line}"
        f"{insider_line}"
        f"{proxy_section}"
        f"{options_section}"
        f"{peer_section}"
        f"{controls_ctx}"
        f"{macro_section}"
        f"{similarity_section}"
    )


def _render_series(series) -> str:
    """Compact newest-first table of the financial series for the quant block. USD
    columns in $M (value/1e6), diluted_eps raw 2dp, diluted_shares in M. None-safe
    per cell; a row with no numeric value is skipped. '' when nothing renderable."""
    usd_m = (("rev", "revenue"), ("GP", "gross_profit"), ("NI", "net_income"),
             ("OCF", "operating_cash_flow"), ("FCF", "free_cash_flow"),
             ("cash", "cash_and_equivalents"), ("debt", "total_debt"))
    rows: list[str] = []
    for e in series or []:
        parts = [f"{lbl} {e[k] / 1e6:,.0f}" for lbl, k in usd_m
                 if e.get(k) is not None]
        if e.get("diluted_eps") is not None:
            parts.append(f"dEPS {e['diluted_eps']:.2f}")
        if e.get("diluted_shares") is not None:
            parts.append(f"shrs {e['diluted_shares'] / 1e6:,.0f}")
        if not parts:
            continue
        fy = e.get("fiscal_year")
        label = f"FY{fy}" if fy is not None else "FY?"
        if e.get("period_end"):
            label += f" ({e['period_end']})"
        rows.append(f"  {label}: " + "  ".join(parts))
    if not rows:
        return ""
    return ("Annual financials (newest-first; $M except dEPS=$/sh, shrs=M):\n"
            + "\n".join(rows))


def _fmt_num(v: float) -> str:
    """Fixed-point, never scientific. `%g` renders a BRK.A-class share price as
    7.12e+05 and a thin FCF yield as 3.1e-05, leaving the model to decode them."""
    a = abs(v)
    if a >= 1000:
        return f"{v:,.0f}"
    decimals = 2 if a >= 1 else 6
    return f"{v:.{decimals}f}".rstrip("0").rstrip(".") or "0"


def _fmt_mcap(v: float) -> str:
    """Market cap at magnitude-appropriate scale. A fixed $B scale would print a $490M
    company as '$0B', and sub-$1B names do get briefs (/deep researches gated names)."""
    a = abs(v)
    if a >= 1e12:
        return f"${v / 1e12:,.2f}T"
    if a >= 1e9:
        return f"${v / 1e9:,.1f}B"
    return f"${v / 1e6:,.0f}M"


def _series_block(m) -> str:
    block, currency = _render_series(getattr(m, "financial_series", None)), getattr(m, "foreign_currency", None)
    return block.replace("$M except dEPS=$/sh", f"{currency} millions except dEPS={currency}/sh", 1) if currency else block


def _price_implied_line(card, m, cfg: Optional[dict]) -> str:
    """The price-implied growth line with its base rate, or "" to omit. FCF does not measure
    what an owner can take out of a bank, an insurer or a REIT, so those get none."""
    if getattr(card, "sic_bucket", None) in expectations.MASKED_BUCKETS:
        return ""
    series = getattr(m, "financial_series", None)
    fcf, years = reverse_dcf.fcf_column(series), reverse_dcf.year_column(series)
    ig = reverse_dcf.implied_growth(fcf, reverse_dcf.usd_market_cap(m), cfg, years)
    if ig is None:
        base = reverse_dcf.fcf_base(fcf, cfg, years) if reverse_dcf.terms(cfg) else None
        if base is not None and base.losses and base.amount <= 0:
            return (f"Price-implied FCF growth: not given. The FCF of the last {base.n_years} years is not "
                    "positive in total, so there is no base for a value.")
        return ""
    return reverse_dcf.format_line(ig, expectations.card_base_rate(card))


def _price_trend_line(m) -> str:
    """The price against its 200-day average and the benchmark, in signed whole percent, or
    "" when neither is present. The falling_knife flag fires on these two inputs."""
    parts = []
    p200 = getattr(m, "price_vs_200dma", None)
    if is_finite_number(p200):
        parts.append(f"price vs 200-day average {p200 * 100:+.0f}%")
    rs = getattr(m, "rel_strength_6m", None)
    if is_finite_number(rs):
        parts.append(f"6-month return vs SPY {rs * 100:+.0f} points")
    return "Price trend: " + ", ".join(parts) + "." if parts else ""


def _quant_context(card, gaps_line="", rdcfg=None, gcfg=None,  # noqa: C901 — one optional prompt line per branch; splitting only moves the branches
                   lbcfg=None, ecfg=None, invcfg=None, arcfg=None, bmcfg=None) -> str:
    """The screener's quant verdict, for reconciliation. Card-resident only; omits
    None scalars (which also keeps the screener engine's null legs out)."""
    if card is None:
        return ""
    m = getattr(card, "metrics", None)
    lines: list[str] = []
    scores = [(k, getattr(card, k, None)) for k in
              ("quality", "moat", "growth", "momentum", "value", "insider", "risk")]
    sc = ", ".join(f"{k} {v:.0f}" for k, v in scores if v is not None)
    if sc:
        lines.append(f"Sub-scores (0-100): {sc}.")
    extra = []
    if card.composite is not None:
        extra.append(f"composite {card.composite:.0f}")
    if getattr(card, "confidence", None) is not None:
        extra.append(f"confidence {card.confidence:.2f}")
    if getattr(card, "sic_bucket", None):
        extra.append(f"sector {card.sic_bucket}")
    if extra:
        s = ", ".join(extra)   # upper-case only the first char (capitalize() lowercases the rest)
        lines.append(s[:1].upper() + s[1:] + ".")
    if m is not None:
        scalars = [("revenue_cagr", m.revenue_cagr), ("fcf_cagr", m.fcf_cagr),
                   ("eps_cagr", m.eps_cagr),
                   ("revenue_growth_persistence", m.revenue_growth_persistence),
                   ("gross_margin", m.gross_margin), ("net_margin", m.net_margin),
                   ("roic", m.roic), ("debt_to_equity", m.debt_to_equity),
                   ("interest_coverage", m.interest_coverage)]
        present = ", ".join(f"{k}={v:.3g}" for k, v in scalars if v is not None)
        if present:
            lines.append(f"Fundamentals: {present}.")
        # Valuation multiples, so the model can state what the company costs rather
        # than reconcile an opaque 0-100 `value` sub-score.
        last_year_pe = getattr(m, "pe_is_last_year", False)
        val = [("price", getattr(m, "price", None)),
               ("pe_ttm", getattr(m, "pe_12m" if last_year_pe else "pe_ttm", None)),
               ("pe_last_fiscal_year (the value sub-score uses this one)",
                m.pe_ttm if last_year_pe else None),
               ("pe_median_5y", getattr(m, "pe_median_5y", None)),
               ("fcf_yield", getattr(m, "fcf_yield", None)),
               ("peg", getattr(m, "peg", None))]
        val_parts = [f"{k}={_fmt_num(v)}" for k, v in val if v is not None]
        mcap = getattr(m, "market_cap", None)
        if mcap is not None:
            val_parts.insert(1, f"market_cap={_fmt_mcap(mcap)}")
        if val_parts:
            lines.append("Valuation: " + ", ".join(val_parts) + ".")
        trend_line = _price_trend_line(m)
        if trend_line:
            lines.append(trend_line)
        if m.short_pct_outstanding is not None and m.days_to_cover is not None:
            trend = "rising" if m.short_interest_rising else "not rising"
            lines.append(f"Short interest: {m.short_pct_outstanding * 100:.1f}% of "
                         f"shares, {m.days_to_cover:.1f} days to cover, {trend}.")
        series_block = _series_block(m)
        split = getattr(m, "share_split", None)
        if series_block and split:
            series_block += (f"\n  dEPS and shrs are restated for a share split after the last annual report "
                             f"({_fmt_num(split)} new shares for each old share). The filings can show the old basis.")
        if series_block:
            lines.append(series_block)
        if rdcfg:
            implied_line = _price_implied_line(card, m, rdcfg)
            if implied_line:
                lines.append(implied_line)
        for (mod, _), cfg in zip(CONTEXT_LINES, (gcfg, lbcfg, ecfg, invcfg, arcfg, bmcfg),
                                 strict=True):
            line = mod.context_line(m, cfg)
            if line:
                lines.append(line)
    if card.gates:
        lines.append("Tripped gates: " + ", ".join(card.gates) + ".")
    if card.flags:
        lines.append("Flags: " + ", ".join(card.flags) + ".")
    if not lines and not gaps_line:
        return ""
    return ("=== QUANT CONTEXT (screener facts; NOT from the filing) ===\n"
            + gaps_line + "\n".join(lines) + "\n\n")
