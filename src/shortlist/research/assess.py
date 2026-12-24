from __future__ import annotations

import json
import sys
import time
from typing import Callable, Optional

from .._util import utcnow_iso
from ..env import redact_secrets
from . import claude_cli, reverse_dcf, trade_plan
from . import earnings_moves as earnings_moves_mod
from . import options as options_ctx
from . import peers as peers_ctx
from . import proxy as proxy_ctx
from .claude_cli import CliResult
from .grounding import _verify_grounding
from .guards import apply_guards
from .models import (
    FilingBundle,
    QualitativeAssessment,
    _screening_call,
    assessment_from_payload,
    default_valid_signals,
)
from .payload import _parse_payload
from .prompt import _build_user_prompt, _caps
from .prompt_text import (
    CALL_SYSTEM_ADDENDUM,
    EIGHTK_SYSTEM_ADDENDUM,
    OPTIONS_SYSTEM_ADDENDUM,
    PEERS_SYSTEM_ADDENDUM,
    PLAN_SYSTEM_ADDENDUM,
    PROXY_SYSTEM_ADDENDUM,
    SYSTEM_PROMPT,
)


def _log_attempt(ticker: str, attempt: int, total: int, dur: float,
                 outcome: str, detail: str = "") -> None:
    """One observability line per `claude` call to stderr. Redacts the detail, which may
    carry a request URL."""
    msg = (f"research: {ticker} attempt {attempt}/{total} "
           f"outcome={outcome} dur={dur:.1f}s")
    if detail:
        msg += " " + redact_secrets(detail)
    print(msg, file=sys.stderr)


def assess(card, bundle: FilingBundle, config: dict,
           runner: Callable[..., CliResult] = claude_cli.run,
           macro=None, peer_table=None) -> Optional[QualitativeAssessment]:
    """Produce a grounded QualitativeAssessment for one FilingBundle, or None if the
    model call fails, truncates, or returns unparseable JSON after one retry.
    `card` is the ScoreCard; its metrics supply the quant context and context lines.
    `peer_table` (a PeerTable) becomes a prompt line when shown; None adds nothing."""
    rcfg = config.get("research", {})
    scfg = rcfg.get("screening_call") or {}
    model = rcfg.get("model", "claude-sonnet-5-5")
    # Passed to the runner only when set, so injected test doubles keep working.
    fallback = rcfg.get("fallback_model")
    timeout = rcfg.get("timeout_s", 180)
    vs = default_valid_signals()
    caps = _caps(rcfg)
    filing = bundle.tenk
    m = getattr(card, "metrics", None)
    fe = getattr(m, "filing_events", None)
    ir = getattr(m, "insider_recent", None)
    # Per-deep-dive fetch, failure-isolated: any error abstains.
    pcfg = rcfg.get("proxy") or {}
    proxy_facts = None
    if pcfg.get("enabled", False):
        try:
            proxy_facts = proxy_ctx.fetch_proxy(filing.ticker)
        except Exception:
            proxy_facts = None
    # Options surface and realized post-earnings moves: per-deep-dive, failure-isolated.
    # Kept off `harness_sources` so /screen does not spend the per-IP budget (§4.1 of
    # docs/audits/2026-08-24-options-surface-design.md) on data no screen renders.
    ocfg = rcfg.get("options") or {}
    options_surface, earnings_moves = None, None
    if ocfg.get("enabled", False):
        options_surface = options_ctx.fetch_surface(filing.ticker, ocfg)
        if options_surface is not None:
            earnings_moves = earnings_moves_mod.fetch_moves(filing.ticker, ocfg)
    # Passed only when set, as with `fallback`.
    extra = {}
    if options_surface is not None:
        extra["options_surface"] = options_surface
    if earnings_moves:
        extra["earnings_moves"] = earnings_moves
    peer_line = peers_ctx.context_line(peer_table)
    if peer_line:
        extra["peer_table"] = peer_table
        caps["max_conflicts"] += 1    # the 'peers' entry is outside the ceiling
    user_prompt = _build_user_prompt(bundle, config, card, filing_events=fe,
                                     insider_recent=ir, proxy_facts=proxy_facts,
                                     macro=macro, **extra)
    call_on = scfg.get("enabled", True)
    rdcfg = rcfg.get("reverse_dcf")
    system = (SYSTEM_PROMPT
              + (CALL_SYSTEM_ADDENDUM if call_on else "")
              + (PLAN_SYSTEM_ADDENDUM
                 if call_on and reverse_dcf.terms(rdcfg) is not None else "")
              + (PROXY_SYSTEM_ADDENDUM if pcfg.get("enabled", False) else "")
              # Keyed on the BUNDLE, not the config: no 8-K block, no instructions about one.
              + (EIGHTK_SYSTEM_ADDENDUM if getattr(bundle, "eightks", None) else "")
              # Keyed on the SURFACE, not the config, for the same reason.
              + (OPTIONS_SYSTEM_ADDENDUM
                 if (options_surface is not None
                     and ocfg.get("require_in_thesis", False)) else "")
              + (PEERS_SYSTEM_ADDENDUM if peer_line else ""))

    # A slow `claude` call can exceed the CLI timeout transiently; retry instead of
    # dropping the brief. max_attempts caps total tries, including reparse retries.
    max_attempts = max(1, int(rcfg.get("max_attempts", 3)))
    prompt = user_prompt
    total_cost = 0.0
    for attempt in range(1, max_attempts + 1):
        t0 = time.monotonic()
        kwargs = {"fallback_model": fallback} if fallback else {}
        res = runner(prompt=prompt, system=system, model=model, timeout_s=timeout,
                     **kwargs)
        dur = time.monotonic() - t0
        total_cost += res.cost_usd or 0.0     # accumulate so a reparse retry's cost isn't lost
        if res.error:
            transient = bool(res.transient)
            _log_attempt(filing.ticker, attempt, max_attempts, dur,
                         "transient_error" if transient else "permanent_error",
                         f"err={res.error}")
            if transient:                     # timeout / API hiccup — a fresh retry can win
                prompt = user_prompt          # discard any reparse addendum; start clean
                continue
            return None                       # permanent CLI failure (e.g. missing binary)
        if res.stop_reason == "max_tokens":
            _log_attempt(filing.ticker, attempt, max_attempts, dur, "max_tokens")
            return None                       # truncated → unreliable, skip
        parse_error = "invalid JSON"
        try:
            payload = _parse_payload(res.text)
        except json.JSONDecodeError as e:
            payload, parse_error = None, str(e)
        if payload is not None:
            try:
                assessment = assessment_from_payload(
                    payload, ticker=filing.ticker, as_of=utcnow_iso(),
                    accession=bundle.primary_accession, filing_date=bundle.filing_date,
                    model=res.model or model, cost_usd=total_cost,
                    stop_reason=res.stop_reason,
                    valid_signals=vs, **caps)
                assessment.cache_key = bundle.cache_key
                assessment.text_similarity = getattr(bundle, "text_similarity", None)
                assessment.stub_sections = bundle.tenk.stub_sections()
                _verify_grounding(assessment, bundle)
                if call_on:
                    assessment.screening_call = _screening_call(payload)
                    apply_guards(assessment, card, config)
                    trade_plan.attach(assessment.screening_call, payload, card, rdcfg,
                                      assessment.as_of)
                _log_attempt(filing.ticker, attempt, max_attempts, dur, "ok",
                             f"stop={res.stop_reason} cost=${total_cost:.4f}")
                return assessment
            except ValueError as e:
                parse_error = str(e)
        _log_attempt(filing.ticker, attempt, max_attempts, dur, "parse_fail",
                     f"detail={parse_error}")
        prompt = (user_prompt + "\n\nYour previous response could not be parsed "
                  f"({parse_error}). Return ONLY the JSON object, "
                  "with no prose and no code fences.")
    return None
