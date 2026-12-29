# shortlist.research — opt-in qualitative layer.
from __future__ import annotations

import concurrent.futures
from dataclasses import dataclass, replace
from typing import Any, Callable, Optional

from ..env import redact_secrets
from ..models import rank_key
from . import cachekey, claude_cli, report
from .abstain import log_abstain as _log_abstain
from .assess import assess as _assess
from .filings import cap_bundle
from .filings import fetch_bundle as _fetch_bundle
from .filings import no_10k_reason as _no_10k_reason

__all__ = ["enrich", "ResearchResult", "is_available"]

# Bounds concurrent `claude -p` and SEC-fetch calls, whatever `top_n` is.
_MAX_ENRICH_WORKERS = 5


@dataclass
class ResearchResult:
    ticker: str
    brief_path: Optional[str] = None
    cost_usd: float = 0.0
    synthesis: str = ""
    from_cache: bool = False
    skipped: Optional[str] = None   # human-readable reason if not produced


def is_available() -> bool:
    """True if both the `claude` CLI and edgartools are usable."""
    if not claude_cli.is_available():
        return False
    try:
        from edgar import Company, set_identity  # noqa: F401
    except ImportError:
        return False
    return True


def _enrich_card(card, config: dict, root: str, refresh: bool,
                 fetch: Callable, assess_fn: Callable,
                 reason_fn: Callable = _no_10k_reason, macro=None,
                 on_brief: Callable[[ResearchResult], Any] = lambda r: None,
                 deadline: Optional[float] = None) -> ResearchResult:
    """Research a single card. Never raises — failures become a skipped result. `on_brief`
    gets the result as soon as the brief is on disk, before the optional later stages."""
    try:
        bundle = fetch(card.ticker, config=config)
    except Exception as e:  # network/edgartools/identity errors
        # A ticker with no SEC CIK mapping raises before the no-10-K path can run.
        # Matched by type NAME: edgar is an optional extra and cannot be imported here.
        if type(e).__name__ == "CompanyNotFoundError":
            return ResearchResult(card.ticker, skipped=(
                f"no SEC registrant for '{card.ticker}' — likely a fund/ETF "
                "share class or non-SEC-listed security; no filings to research"))
        return ResearchResult(card.ticker, skipped=f"filing error: {redact_secrets(e)}")
    if bundle is None:
        return ResearchResult(card.ticker, skipped=reason_fn(card.ticker))
    # Compute the WIDE key BEFORE the is_cached check; see research/cachekey.py.
    # Degrade, never raise: both batch callers catch only at batch level, so an
    # exception here would drop every name in the run.
    try:
        key = cachekey.brief_key(bundle, card, macro=macro, config=config)
    except Exception as e:
        # Falling back to the narrow key must stay visible, not look like a cache hit.
        _log_abstain("brief_key failed, falling back to the narrow accession key",
                     card.ticker, e)
        key = bundle.cache_key
    if not refresh and report.is_cached(card.ticker, key, root):
        bp = report.brief_path(card.ticker, key, root)
        result = ResearchResult(card.ticker, brief_path=str(bp), from_cache=True)
        return _late_stages(result, card, bundle, config, on_brief, deadline,
                            estimates=lambda: _estimates(card, config))
    # cap_bundle, assess and report.write can raise; isolate them too.
    try:
        rcfg = config.get("research") or {}
        bundle = cap_bundle(bundle, rcfg.get("max_chars"))
        pcfg = rcfg.get("peers")
        peers_on = isinstance(pcfg, dict) and pcfg.get("enabled", False)
        peer_table = None
        if peers_on:
            from . import peers
        if peers_on and pcfg is not None and pcfg.get("in_prompt", False):
            fetched = peers.fetch_section(card, config)
            peer_table = replace(
                fetched, in_prompt=peers.context_line(fetched) != "")
            # Only this branch passes the keyword, so assess doubles without it keep working.
            assessment = assess_fn(card, bundle, config, macro=macro, peer_table=peer_table)
        else:
            assessment = assess_fn(card, bundle, config, macro=macro)
        if assessment is None:
            return ResearchResult(card.ticker, skipped=claude_cli.blocked() or "assessment failed")
        # assess() sets the narrow key; the brief is written under the wide key.
        assessment.cache_key = key
        # AFTER the model call: these sections are display-only and must not reach
        # the prompt. The peer table is the exception when `in_prompt` is on.
        dcfg = rcfg.get("durability")
        if isinstance(dcfg, dict) and dcfg.get("enabled", False):
            from . import durability
            assessment.durability_line, assessment.durability_status = durability.fetch_section(
                card, bundle, config)
        ncfg = rcfg.get("news")
        if isinstance(ncfg, dict) and ncfg.get("enabled", False):
            from . import news
            assessment.news = news.fetch_section(card, config)
        if peers_on:
            assessment.peer_table = peer_table or peers.fetch_section(card, config)
        estimate_rows = _alphavantage_sections(assessment, card, config, deadline)
        from . import capital_allocation
        bp = report.write(assessment, root,
                          capital_allocation=capital_allocation.section(
                              card, rcfg.get("reverse_dcf")))
    except Exception as e:  # assess/render/write errors
        return ResearchResult(card.ticker, skipped=f"research error: {redact_secrets(e)}")
    result = ResearchResult(
        card.ticker, brief_path=str(bp), cost_usd=assessment.cost_usd or 0.0,
        synthesis=assessment.synthesis)
    return _late_stages(result, card, bundle, config, on_brief, deadline, refresh=refresh,
                        estimates=lambda: estimate_rows)


def _late_stages(result: ResearchResult, card, bundle, config: dict, on_brief: Callable,
                 deadline: Optional[float], *, estimates: Callable[[], list],
                 refresh: bool = False) -> ResearchResult:
    """Report the brief, then add the industry section (research/industry_fetch.py) and the
    decision (research/decision.py), which reads it. Never raises; the result differs only in
    its cost."""
    on_brief(result)
    from . import decision, industry_fetch
    cost = industry_fetch.ensure(card, bundle, config, result.brief_path, deadline=deadline,
                                 refresh=refresh, estimates=estimates)
    cost += decision.ensure(card, config, result.brief_path, deadline=deadline, refresh=refresh)
    return replace(result, cost_usd=result.cost_usd + cost)


def _estimates(card, config: dict) -> list:
    """The vendor's estimate rows for a brief that did not fetch them in this run, or []."""
    from .. import alphavantage
    acfg = alphavantage.config_block(config)
    if not (acfg["enabled"]
            and ((config.get("research") or {}).get("consensus") or {}).get("enabled", False)):
        return []
    from . import consensus
    return consensus.fetch(card, alphavantage.Client(acfg))[1]


def _alphavantage_sections(assessment, card, config: dict,
                           deadline: Optional[float] = None) -> list:
    """The consensus and earnings-call sections. Display-only, so they run after assess().
    Returns the vendor's estimate rows, [] without any. Never raises: a section must not drop
    the brief. The earnings-call summary is skipped when it cannot finish before
    `deadline`, so the brief is written in time."""
    rows: list = []
    try:
        rcfg = config.get("research") or {}
        want_c = bool((rcfg.get("consensus") or {}).get("enabled", False))
        want_t = bool((rcfg.get("transcript") or {}).get("enabled", False))
        from .. import alphavantage
        acfg = alphavantage.config_block(config)
        if not (acfg["enabled"] and (want_c or want_t)):
            return rows
        from . import consensus, transcript
        client = alphavantage.Client(acfg)
        section, rows = consensus.fetch(card, client)
        if want_c:
            assessment.consensus = section
        if want_t:
            t = transcript.fetch_section(card, config, client, rows,
                                         calendar_reason="" if rows else section.text,
                                         deadline=deadline)
            assessment.transcript = t
            # The summary is a second model call; the run's reported cost includes it.
            assessment.cost_usd = (assessment.cost_usd or 0.0) + (t.cost_usd or 0.0)
    except Exception as e:  # noqa: BLE001
        _log_abstain("alphavantage sections failed", card.ticker, e)
    return rows


def _filtered_reason(card) -> str:
    """Why a card was filtered out of the research selection: gated, not scored, or both.
    The fallback must not be "", which callers read as "not skipped"."""
    parts = []
    if getattr(card, "gates", None):
        parts.append("gated (" + ", ".join(card.gates) + ")")
    if not getattr(card, "scored", True):
        parts.append("not scored (below the validity floor)")
    return "; ".join(parts) or "filtered out of the research selection"


def enrich(cards, config: dict, *, top_n: int, refresh: bool = False,
           require_passed: bool = True,
           fetch: Callable = _fetch_bundle, assess_fn: Callable = _assess,
           reason_fn: Callable = _no_10k_reason, macro=None,
           on_result: Optional[Callable[[ResearchResult], None]] = None,
           deadline: Optional[float] = None) -> list[ResearchResult]:
    """Enrich the top-N cards, sorted by `rank_key`. Only `passed` cards are eligible
    unless `require_passed=False` (the interactive `/deep` command). `fetch` and
    `assess_fn` are injectable for tests. One failure never aborts the batch: each name
    yields a ResearchResult, with `skipped` set on failure.

    Gate-filtered names inside the top-N come back as skipped results, so a fully gated
    selection is not empty. Results are in rank order and may exceed `top_n` in length.

    `on_result` gets each result when it is ready, from any thread; the last call for a
    ticker wins. `deadline` is a `time.monotonic()` value that optional work must respect."""
    root = config.get("research", {}).get("output_root", "research")
    ranked = sorted(cards, key=rank_key, reverse=True)
    eligible = ranked if not require_passed else [c for c in ranked if c.passed]
    selected = eligible[:top_n]
    picked = {c.ticker for c in selected}
    # Report gate-filtered names in the top-N as skipped. `selected` is unchanged and
    # the report is bounded by top_n.
    reported = picked | {c.ticker for c in ranked[:top_n]}
    ordered = [card for card in ranked if card.ticker in reported]

    def report_result(r: ResearchResult) -> ResearchResult:
        try:
            if on_result is not None:
                on_result(r)
        except Exception as e:  # noqa: BLE001 — a listener must not drop a brief
            _log_abstain("on_result failed", r.ticker, e)
        return r

    results = {c.ticker: report_result(ResearchResult(c.ticker, skipped=_filtered_reason(c)))
               for c in ordered if c.ticker not in picked}
    if not picked:
        return [results[card.ticker] for card in ordered]

    # Concurrent: each _enrich_card call is independent and never raises, so
    # future.result() cannot propagate an exception.
    with concurrent.futures.ThreadPoolExecutor(
            max_workers=min(len(picked), _MAX_ENRICH_WORKERS)) as pool:
        futures = {
            pool.submit(_enrich_card, card, config, root, refresh, fetch, assess_fn,
                       reason_fn, macro=macro, on_brief=report_result,
                       deadline=deadline): card.ticker
            for card in ordered if card.ticker in picked}
        for future in concurrent.futures.as_completed(futures):
            results[futures[future]] = report_result(future.result())

    return [results[card.ticker] for card in ordered]
