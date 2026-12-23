"""shortlist-backtest — validate scores against forward returns (rank IC + spreads)."""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from collections import defaultdict
from datetime import date
from pathlib import Path
from typing import Optional

import httpx

from .._util import utc_today
from ..cache_paths import home_cache, repo_cache
from ..config import ConfigError, load_config
from ..data.store import capture_days
from ..data.yahoo_chart import CACHE_DIR, HEADERS, USER_AGENT
from ..env import load_env
from .engine import (
    _TRUST_MIN_BREADTH,
    _signal_report,
    collect_observations,
    fwd_return,
    observation_grid,
    run_backtest,
)
from .metrics import aggregate_ic, cross_signal_xs_corr, spearman_ic
from .prices import PriceHistory, _add_months, fetch_history
from .report import _ic_dict, render_table, report_to_dict
from .residual import residual_rows
from .signals import MomentumSignalSource, SnapshotSignalSource, SueSignalSource, XbrlSignalSource
from .universe import is_named_universe, load_universe, stale_tickers
from .xbrl import cik_for, fetch_cik_index, fetch_companyfacts, read_companyfacts_cache

_RESIDUALIZE_MIN_NAMES = 10   # deliberately fixed, not a CLI flag

# Minimum store-wide captured days before --source snapshot will run.
_SNAPSHOT_MIN_CAPTURE_DAYS = 24

# Collinearity diagnostic pairs (candidate axis, already-scored axis). A cross-sectional
# rank correlation above _COLLINEARITY_REDUNDANT means the candidate duplicates the
# scored axis. Add a pair when proposing a new standalone axis.
_COLLINEARITY_PAIRS = [
    ("ebit_ev_yield", "value_fcf_yield"),
    ("net_debt_to_ebitda", "growth"),
    ("net_debt_to_ebitda", "value"),
    ("net_debt_to_ebitda", "quality"),
    ("accruals", "piotroski"),              # overlaps Piotroski CFO>NI
    ("asset_growth", "growth"),
    ("shareholder_yield", "value_fcf_yield"),  # total payout vs cash generated
    ("shareholder_yield", "share_count"),      # buyback leg is the dollar-twin of dilution
    ("sue", "momentum"),
    ("residual_momentum", "momentum"),         # expected to correlate; the test is rank IC
    # Price-refinement axes: |corr| >= 0.5 rejects the candidate regardless of IC.
    ("pct_to_52w_high", "price_vs_200dma"),    # both are close / trailing reference
    ("pct_to_52w_high", "rel_strength_6m"),
    ("pct_to_52w_high", "momentum"),
    ("max_daily_return", "momentum"),          # lottery vs trend; expect low corr
    ("vol_scaled_momentum", "residual_momentum"),
    ("vol_scaled_momentum", "price_vs_200dma"),
    ("vol_scaled_momentum", "momentum"),
]
_COLLINEARITY_REDUNDANT = 0.5   # |corr| at/above this => the candidate is redundant


def _collinearity(diag_obs) -> dict[str, float]:
    """corr(a, b) for each diagnostic pair over co-present names, keyed 'a~b'. Pairs
    with no co-present data (cross_signal_xs_corr -> None) are skipped."""
    out: dict[str, float] = {}
    for a, b in _COLLINEARITY_PAIRS:
        c = cross_signal_xs_corr(diag_obs, a, b)
        if c is not None:
            out[f"{a}~{b}"] = c
    return out


def _int_at_least(floor: int):
    def parse(value: str) -> int:
        n = int(value)
        if n < floor:
            raise argparse.ArgumentTypeError(f"must be an integer >= {floor}")
        return n
    return parse


def build_arg_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="shortlist-backtest",
        description="Validate screener scores against forward returns.")
    ap.add_argument("--universe", default="largecap",
                    help="'largecap'/'smallmid' (bundled) or comma-separated tickers")
    ap.add_argument("--tickers", help="alias for an ad-hoc --universe CSV")
    ap.add_argument("--horizons", default="3",
                    help="comma-separated months, e.g. 1,3,6,12")
    ap.add_argument("--buckets", type=_int_at_least(2), default=5)
    ap.add_argument("--return-mode", dest="return_mode",
                    choices=["excess", "raw"], default="excess")
    ap.add_argument("--source", choices=["momentum", "snapshot", "xbrl", "sue"],
                    default="momentum")
    ap.add_argument("--xbrl-cache-dir", dest="xbrl_cache_dir",
                    default=repo_cache("sec_xbrl"),
                    help="disk cache for companyfacts + the SEC ticker map")
    ap.add_argument("--av-max-calls", dest="av_max_calls", type=_int_at_least(0), default=0,
                    help="--source sue: Alpha Vantage requests this run may spend on missing "
                         "earnings histories. The accumulate timer fills them; the 25/day key "
                         "is shared with /deep")
    ap.add_argument("--av-cache-dir", dest="av_cache_dir",
                    default=home_cache("av_earnings"))
    ap.add_argument("--store-root", dest="store_root", default="snapshots",
                    help="accumulated point-in-time snapshot store (--source snapshot); "
                         "same default as shortlist-accumulate --root")
    ap.add_argument("--step-months", dest="step_months", type=_int_at_least(0), default=0,
                    help="grid spacing in months; 0 = non-overlapping (step = each horizon)")
    ap.add_argument("--residualize", dest="residualize",
                    help="TARGET~CTRL1,CTRL2 -- measure TARGET's partial rank IC after "
                         "removing linear exposure to CTRL1,CTRL2 "
                         "(docs/BACKTEST.md). Incompatible with an "
                         "explicit --step-months override (the residual grid must track "
                         "each horizon's own non-overlapping step).")
    ap.add_argument("--start", help="grid start YYYY-MM-DD (default ~ earliest usable)")
    ap.add_argument("--end", help="grid end YYYY-MM-DD (default today)")
    ap.add_argument("--config", default=str(Path(__file__).parents[3] / "config.yaml"))
    ap.add_argument("--cache-dir", dest="cache_dir", default=CACHE_DIR)
    ap.add_argument("--allow-stale-universe", action="store_true",
                    help="proceed even if universe symbols are absent from SEC's "
                         "current ticker map (renamed/delisted names contribute nothing)")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--csv", help="write per-signal rows to this CSV path")
    ap.add_argument("--fit", action="store_true",
                    help="fit fundamental weights walk-forward and print a proposal "
                         "(requires --source xbrl); never writes config.yaml")
    ap.add_argument("--fit-horizon", dest="fit_horizon", type=int,
                    help="forward-return horizon (months) to fit at; required with --fit")
    ap.add_argument("--fit-axes", dest="fit_axes",
                    default=",".join(_FUNDAMENTAL_AXES),
                    help="comma-separated axes to fit (subset of the fundamentals)")
    ap.add_argument("--n-folds", dest="n_folds", type=_int_at_least(2), default=6,
                    help="walk-forward folds; >=6 needed to reach the 5-OOS-fold gate")
    ap.add_argument("--shrink", type=float, default=0.5,
                    help="shrinkage toward the prior (0..1)")
    return ap


def _known_symbols(cache_dir: str) -> dict[str, str]:
    """{TICKER -> CIK} from SEC's company_tickers.json, month-cached on disk by
    `fetch_company_tickers_raw` (the same file the XBRL source reads). Returns {} on ANY
    failure: the freshness check must abstain rather than block a backtest because SEC
    is unreachable (`stale_tickers` treats {} as "could not check").

    SEC fair access wants a contact email in the User-Agent, so SEC_IDENTITY is used when
    set; a refused request would otherwise make the check abstain silently."""
    from .xbrl import build_cik_index, fetch_company_tickers_raw

    ua = os.environ.get("SEC_IDENTITY") or USER_AGENT

    async def go():
        async with httpx.AsyncClient(headers={"User-Agent": ua}, timeout=30.0) as c:
            raw = await fetch_company_tickers_raw(
                c, cache_dir=cache_dir, month=utc_today().strftime("%Y-%m"))
        return build_cik_index(raw)
    try:
        return asyncio.run(go())
    except Exception:
        return {}


async def _load_companyfacts(tickers, cache_dir, month) -> tuple[list[str], dict[str, str]]:
    """WARM the companyfacts disk cache for the universe (one fetch per ticker,
    written to `CIK{cik}-{month}.json`) WITHOUT retaining the payloads in memory —
    the source reads them back lazily one at a time (memory-bounded). Returns
    `(resolved_tickers, cik_index)`. Keyless; SEC fair-access requires a descriptive
    User-Agent carrying a contact email. IFRS 20-F foreign issuers have no us-gaap
    facts and degrade to a skip."""
    identity = os.environ.get("SEC_IDENTITY")
    if not identity:
        raise RuntimeError(
            "SEC_IDENTITY (a contact email) is required by the SEC for the XBRL "
            "source — set it in .env, e.g. SEC_IDENTITY='you@example.com'.")
    resolved: list[str] = []
    async with httpx.AsyncClient(headers={"User-Agent": identity},
                                 timeout=30.0) as client:
        try:
            index = await fetch_cik_index(client, cache_dir=cache_dir, month=month)
        except Exception as e:
            print(f"warn: SEC ticker map fetch failed: {type(e).__name__}",
                  file=sys.stderr)
            return [], {}
        for tk in tickers:
            cik = cik_for(tk, index)
            if cik is None:
                print(f"warn: {tk} not in SEC ticker map", file=sys.stderr)
                continue
            try:
                cf = await fetch_companyfacts(cik, client, cache_dir=cache_dir,
                                              month=month)
                if cf is not None:
                    resolved.append(tk)        # disk cache now warm; cf is NOT retained
                else:
                    print(f"warn: {tk} has no us-gaap companyfacts "
                          f"(IFRS/20-F foreign issuer or recent spin-off)",
                          file=sys.stderr)
            except Exception as e:
                print(f"warn: {tk} companyfacts fetch failed: {type(e).__name__}",
                      file=sys.stderr)
    return resolved, index


async def _load_histories(tickers, cache_dir, today) -> tuple[dict[str, PriceHistory], PriceHistory]:
    # Serial: the conservative default for an unofficial endpoint. If wall-clock matters,
    # bound a gather with a small asyncio.Semaphore rather than going unbounded.
    async with httpx.AsyncClient(headers=HEADERS) as client:
        try:
            spy = await fetch_history("SPY", client, cache_dir=cache_dir, today=today)
        except Exception as e:               # empty spy => main()'s `not spy.dates` clean exit
            print(f"warn: SPY benchmark fetch failed: {type(e).__name__}",
                  file=sys.stderr)
            spy = PriceHistory("SPY", [], [])
        hists = {}
        for tk in tickers:
            try:
                hists[tk] = await fetch_history(tk, client, cache_dir=cache_dir,
                                                today=today)
            except Exception as e:               # keep going; report coverage
                print(f"warn: {tk} price fetch failed: {type(e).__name__}",
                      file=sys.stderr)
    return hists, spy


def _grid_start(earliest: date) -> date:
    # need >= 200 trading days before the first signal; ~14 calendar months
    # comfortably clears 200 trading days (11 months ~= 160, too few).
    return _add_months(earliest, 14)


def _write_csv(report, path) -> None:
    import csv

    d = report_to_dict(report)
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["signal", "horizon", "ts_ic_mean", "ts_t", "xs_ic_mean",
                    "xs_t", "hit_rate", "spread", "n_obs", "breadth"])
        for s in d["signals"]:
            ts, xs = s["ts_ic"], s["xs_ic"]
            w.writerow([s["signal"], s["horizon"],
                        ts["mean"] if ts else "", ts["t_stat"] if ts else "",
                        xs["mean"] if xs else "", xs["t_stat"] if xs else "",
                        ts["hit_rate"] if ts else "",
                        s["spread"]["spread"] if s["spread"] else "",
                        s["n_obs"], s["breadth"]])


_FUNDAMENTAL_AXES = ("quality", "moat", "growth", "value")


def _fit_prior_from_config(config: dict, fit_axes: list[str]) -> tuple[dict, float]:
    """Prior = config weights filtered to EXACTLY fit_axes (never the full 7-axis block,
    which would let momentum/insider/risk contaminate the fundamental fit). Returns
    (prior, S_f) where S_f is the fundamental block's current ratio weight."""
    weights = config["weights"]
    prior = {a: weights[a] for a in fit_axes}
    return prior, sum(prior.values())


def _run_fit(args, src, hists, spy, start, end, config) -> int:
    from .fit import FitGuardError, fit_weights
    from .fit_data import build_fit_rows
    from .report import evaluate_gate, fit_report_to_dict, render_fit_report

    fit_axes = [a.strip() for a in args.fit_axes.split(",") if a.strip()]
    bad = [a for a in fit_axes if a not in _FUNDAMENTAL_AXES]
    if bad:
        print(f"--fit-axes must be a subset of {_FUNDAMENTAL_AXES}; got {bad}",
              file=sys.stderr)
        return 2
    try:
        prior, s_f = _fit_prior_from_config(config, fit_axes)
    except (KeyError, TypeError) as e:
        print(f"config {args.config}: 'weights' block is missing/invalid for fit "
              f"axes {fit_axes}: {type(e).__name__}: {e}", file=sys.stderr)
        return 2
    rows = build_fit_rows(src, sorted(hists), hists, spy, start=start, end=end,
                          horizon=args.fit_horizon, axes=fit_axes,
                          return_mode=args.return_mode)
    try:
        result = fit_weights(rows, prior, min_periods=36, shrink=args.shrink,
                             n_folds=args.n_folds,
                             min_period_gap_days=args.fit_horizon * 28)
    except FitGuardError as e:
        print(str(e), file=sys.stderr)
        print("evidence insufficient — do not change config", file=sys.stderr)
        return 0
    axis_ic = {a: spearman_ic([r[1][a] for r in rows], [r[2] for r in rows])
               for a in fit_axes}
    verdict = evaluate_gate(result)
    if args.json:
        print(json.dumps(fit_report_to_dict(result, prior=prior, s_f=s_f,
                                             horizon=args.fit_horizon, axes=fit_axes,
                                             axis_ic=axis_ic, verdict=verdict), indent=2))
    else:
        print(render_fit_report(result, prior=prior, s_f=s_f, horizon=args.fit_horizon,
                                axes=fit_axes, axis_ic=axis_ic, verdict=verdict),
              file=sys.stderr)
    return 0


def _parse_residualize(spec: str) -> tuple[str, list[str]]:
    """Parse `TARGET~CTRL1,CTRL2`. Raises ValueError on a malformed spec; main()
    turns that into an argparse `ap.error` (exit code 2), never a raw traceback."""
    parts = spec.split("~")
    if len(parts) != 2:
        raise ValueError(
            f"--residualize must have exactly one '~' (TARGET~CTRL1,CTRL2); got {spec!r}")
    target, ctrl_str = parts
    target = target.strip()
    controls = [c.strip() for c in ctrl_str.split(",") if c.strip()]
    if not target:
        raise ValueError(f"--residualize target is empty in {spec!r}")
    if not controls:
        raise ValueError(f"--residualize needs at least one control in {spec!r}")
    return target, controls


def _raw_target_intersection(observations, target, controls) -> dict[date, dict[str, float]]:
    """Raw `target` values restricted to the SAME co-presence set `residual_rows`
    uses (target AND every control present) — the paired `_rawx` baseline.
    Independent of `residual_rows`' regression floor/singular skips, which only
    gate the residual computation, not this raw baseline."""
    out: dict = defaultdict(dict)
    for obs in observations:
        sigs = obs.signals
        if sigs.get(target) is None:
            continue
        if any(sigs.get(c) is None for c in controls):
            continue
        out[obs.as_of][obs.ticker] = sigs[target]
    return dict(out)


def _overlap_fraction(observations, target, raw_intersection) -> Optional[float]:
    """Co-present names / names-with-target-present, averaged over dates where the
    target is present at all."""
    target_present: dict = defaultdict(int)
    for obs in observations:
        if obs.signals.get(target) is not None:
            target_present[obs.as_of] += 1
    fracs = []
    for d, n_present in target_present.items():
        if n_present <= 0:
            continue
        fracs.append(len(raw_intersection.get(d, {})) / n_present)
    return (sum(fracs) / len(fracs)) if fracs else None


def _grid_join(grid, rows_by_date, hists, spy, horizon, return_mode) -> list[tuple[date, str, float, float]]:
    """Join a `{date: {ticker: value}}` map to a horizon's OWN step=h grid dates +
    forward returns, via the same `fwd_return` the engine uses — the per-horizon
    join that keeps each horizon's aggregation confined to its own non-overlapping
    grid, never the finer union grid."""
    out = []
    for t in grid:
        vals = rows_by_date.get(t)
        if not vals:
            continue
        for tk, sv in vals.items():
            hist = hists.get(tk)
            if hist is None:
                continue
            fr = fwd_return(hist, spy, t, horizon, return_mode)
            if fr is None:
                continue
            out.append((t, tk, sv, fr))
    return out


def _per_date_ic(rows) -> dict[date, float]:
    """Per-date Spearman IC with NO breadth floor (unlike `_signal_report`'s xs_ic,
    which suppresses below `xs_min_breadth`) — used only for the paired per-date
    IC-difference diagnostic, which pairs on whatever dates both series share."""
    by_date: dict = defaultdict(list)
    for t, _tk, sv, fr in rows:
        by_date[t].append((sv, fr))
    out = {}
    for t, pairs in by_date.items():
        ic = spearman_ic([p[0] for p in pairs], [p[1] for p in pairs])
        if ic is not None:
            out[t] = ic
    return out


def run_residualize(src, hists, spy, *, start: date, end: date, horizons: list[int],
                    target: str, controls: list[str], return_mode: str = "excess",
                    n_buckets: int = 5) -> tuple[list, dict]:
    """Compute residuals once on a union-grid pass, then join them per horizon to that
    horizon's own step=h grid. Emits three extra SignalReports: `<target>_resid` (rank,
    primary), `<target>_resid_level` (secondary) and `<target>_rawx` (paired raw baseline).
    Returns `(extra_reports, residualized_json)`. Pure given its inputs."""
    union_dates = sorted(set().union(*(observation_grid(start, end, h) for h in horizons)))
    union_obs = collect_observations(src, sorted(hists.keys()), union_dates)

    rows_rank, diag_rank = residual_rows(
        union_obs, target, controls, min_names=_RESIDUALIZE_MIN_NAMES, method="rank")
    rows_level, diag_level = residual_rows(
        union_obs, target, controls, min_names=_RESIDUALIZE_MIN_NAMES, method="level")
    raw_intersection = _raw_target_intersection(union_obs, target, controls)
    overlap_fraction = _overlap_fraction(union_obs, target, raw_intersection)

    extra_reports = []
    paired_ic_diff: dict = {}
    for h in horizons:
        grid_h = observation_grid(start, end, h)
        resid_rows_h = _grid_join(grid_h, rows_rank, hists, spy, h, return_mode)
        level_rows_h = _grid_join(grid_h, rows_level, hists, spy, h, return_mode)
        rawx_rows_h = _grid_join(grid_h, raw_intersection, hists, spy, h, return_mode)

        extra_reports.append(_signal_report(
            f"{target}_resid", h, resid_rows_h,
            xs_min_breadth=_TRUST_MIN_BREADTH, n_buckets=n_buckets))
        extra_reports.append(_signal_report(
            f"{target}_resid_level", h, level_rows_h,
            xs_min_breadth=_TRUST_MIN_BREADTH, n_buckets=n_buckets))
        extra_reports.append(_signal_report(
            f"{target}_rawx", h, rawx_rows_h,
            xs_min_breadth=_TRUST_MIN_BREADTH, n_buckets=n_buckets))

        # Paired over dates where both the rawx and residual IC exist on this horizon's
        # grid, never two independently sampled numbers.
        resid_ic_by_date = _per_date_ic(resid_rows_h)
        rawx_ic_by_date = _per_date_ic(rawx_rows_h)
        common = sorted(set(resid_ic_by_date) & set(rawx_ic_by_date))
        diffs = [rawx_ic_by_date[t] - resid_ic_by_date[t] for t in common]
        paired_ic_diff[str(h)] = _ic_dict(aggregate_ic(diffs)) if diffs else None

    residualized_json = {
        "target": target,
        "controls": controls,
        "overlap_fraction": overlap_fraction,
        "diagnostics": {"rank": diag_rank, "level": diag_level},
        "paired_ic_diff": paired_ic_diff,
    }
    return extra_reports, residualized_json


# The pre-registered SUE evaluation needs this share of the universe's earnings histories.
_SUE_MIN_COVERAGE = 0.9


def _sue_source(args, tickers, hists, spy, thresholds, config
                ) -> tuple[Optional[SueSignalSource], dict]:
    """Fetch missing earnings histories within `--av-max-calls` (none when the
    `alphavantage` block is disabled), then build the source over the tickers that have one.
    Coverage is over the universe minus the tickers the vendor has no history for. Returns
    (source or None when no ticker has history, coverage dict)."""
    from .. import alphavantage
    from ..cache import NoOpCache
    from .earnings_history import cached_rows, fetch_missing, vendor_empty
    acfg = alphavantage.config_block(config)
    max_calls = args.av_max_calls if acfg["enabled"] else 0
    client = alphavantage.Client(acfg, cache=NoOpCache())
    rep = fetch_missing(tickers, args.av_cache_dir, client, max_calls)
    print(rep.summary(len(tickers)), file=sys.stderr)
    rows = {t: r for t in tickers if (r := cached_rows(t, args.av_cache_dir))}
    servable = [t for t in tickers if not vendor_empty(t, args.av_cache_dir)]
    share = len(rows) / len(servable) if servable else 0.0
    coverage = {"with_history": len(rows), "universe": len(tickers),
                "vendor_empty": len(tickers) - len(servable), "share": round(share, 3),
                "evaluable": share >= _SUE_MIN_COVERAGE}
    if not rows:
        print("no earnings history yet: run `shortlist-accumulate av-earnings` or pass "
              "--av-max-calls", file=sys.stderr)
        return None, coverage
    if not coverage["evaluable"]:
        print(f"EXPLORATORY: earnings history covers {len(rows)}/{len(servable)} servable "
              f"tickers; the pre-registered SUE evaluation needs {_SUE_MIN_COVERAGE:.0%} "
              "(docs/audits/2026-12-14-sue-alphavantage-prereg.md)", file=sys.stderr)
    return SueSignalSource(hists, spy, thresholds, rows, min_history=200), coverage


class UsageError(Exception):
    """A bad argument or configuration: `main` prints the message and returns 2."""


def _residualize_spec(ap, args) -> Optional[tuple[str, list[str]]]:
    """`(target, controls)` of `--residualize`, or None without the flag. A bad value exits
    through `ap.error`."""
    if not args.residualize:
        return None
    # An explicit --step-months puts the residuals on a different grid than the
    # per-horizon non-overlapping step. The default 0 is falsy.
    if args.step_months:
        ap.error("--residualize cannot be combined with an explicit --step-months "
                 "override (the residual grid must track each horizon's own "
                 "non-overlapping step)")
    try:
        target, controls = _parse_residualize(args.residualize)
    except ValueError as e:
        ap.error(str(e))
    else:
        if args.source == "xbrl":
            known = set(XbrlSignalSource._AXES)
            bad = [a for a in (target, *controls) if a not in known]
            if bad:
                ap.error(f"--residualize names must be known --source xbrl axes "
                         f"(unknown: {bad}; known: {sorted(known)})")
    return target, controls


def _validate(ap, args) -> tuple[list[str], list[int], Optional[tuple[str, list[str]]], dict]:
    """Return `(tickers, horizons, residualize, config)`. The checks run in a fixed order,
    so the first error decides the message. A bad `--residualize` exits through `ap.error`;
    every other refusal raises UsageError."""
    # Flag-combination checks run before the SEC_IDENTITY check, so each refusal names
    # its own cause.
    if args.fit and args.source != "xbrl":
        raise UsageError("--fit requires --source xbrl (fundamental axes come from XBRL)")
    if args.fit and args.fit_horizon is None:
        raise UsageError(
            "--fit requires --fit-horizon (months); fitted ratios are horizon-conditional")
    if args.source == "snapshot":
        # Gate on the store's real history and report the count found, so a refusal is
        # falsifiable.
        n_days = len(capture_days(args.store_root))
        if n_days < _SNAPSHOT_MIN_CAPTURE_DAYS:
            raise UsageError(
                f"--source snapshot needs >= {_SNAPSHOT_MIN_CAPTURE_DAYS} captured days "
                f"in the store; {args.store_root!r} has {n_days}. Run "
                f"shortlist-accumulate, point --store-root at the real store, or use "
                f"--source momentum.")
    if args.fit and args.fit_horizon < 1:
        # A 0-month horizon would loop observation_grid forever.
        raise UsageError("--fit-horizon must be a positive integer month (>= 1)")

    residualize = _residualize_spec(ap, args)

    if args.source == "xbrl" and not os.environ.get("SEC_IDENTITY"):
        raise UsageError("SEC_IDENTITY (a contact email) is required for --source xbrl — "
                         "set it in .env, e.g. SEC_IDENTITY='you@example.com'.")

    tickers = load_universe(args.tickers or args.universe)
    _spec = args.tickers or args.universe
    if is_named_universe(_spec) and not args.allow_stale_universe:
        dead = stale_tickers(tickers, _known_symbols(args.xbrl_cache_dir))
        if dead:
            raise UsageError(
                f"universe contains {len(dead)} symbol(s) absent from SEC's current "
                f"ticker map: {', '.join(dead)}\n"
                "Each is renamed or delisted, so it yields no data and silently shrinks "
                "the cross-section — which is why this aborts at measurement time rather "
                "than producing a quietly narrower result.\n"
                "Fix the universe file (a rename keeps the same CIK), or re-run with "
                "--allow-stale-universe to proceed anyway.")
    try:
        horizons = [int(h) for h in args.horizons.split(",") if h.strip()]
    except ValueError:
        raise UsageError("--horizons must be comma-separated integer months, e.g. 1,3,6,12") from None
    if not horizons:
        raise UsageError("--horizons must contain at least one integer month")
    if any(h < 1 for h in horizons):
        raise UsageError("--horizons must be positive integer months (>= 1)")
    for flag, value in (("--start", args.start), ("--end", args.end)):
        if value:
            try:
                date.fromisoformat(value)
            except ValueError:
                raise UsageError(f"{flag} must be an ISO date (YYYY-MM-DD); got {value!r}") from None
    # 'weights' is read only by the --fit path, which guards its own missing key.
    try:
        config = load_config(args.config, required_keys=("thresholds",))
    except ConfigError as e:
        raise UsageError(f"shortlist-backtest: {e}") from e
    return tickers, horizons, residualize, config


def _load_inputs(args, tickers, today: str
                 ) -> Optional[tuple[dict[str, PriceHistory], PriceHistory, date, date]]:
    """Return `(hists, spy, start, end)`, or None (after a message) without price history."""
    hists, spy = asyncio.run(_load_histories(tickers, args.cache_dir, today))
    hists = {k: v for k, v in hists.items() if v.dates}
    if not hists or not spy.dates:
        print("no price history available", file=sys.stderr)
        return None

    earliest = min(min(h.dates) for h in hists.values())
    start = date.fromisoformat(args.start) if args.start else _grid_start(earliest)
    end = date.fromisoformat(args.end) if args.end else date.fromisoformat(today)
    if start > end:
        raise UsageError("--start must be <= --end")
    return hists, spy, start, end


def _build_source(args, tickers, hists, spy, config, today: str) -> Optional[tuple]:
    """Return `(source, sue_coverage)`, or None (after a message) when the source has no
    data. `sue_coverage` is None unless `--source sue`."""
    thresholds = config["thresholds"]
    sue_coverage = None
    if args.source == "xbrl":
        month = today[:7]   # YYYY-MM — companyfacts is month-cached
        resolved, cik_index = asyncio.run(
            _load_companyfacts(tickers, args.xbrl_cache_dir, month))
        if not resolved:
            print("no companyfacts available for the universe", file=sys.stderr)
            return None
        # Lazy loader over the warmed disk cache: with the engine's ticker-major
        # iteration each ticker loads once, so RAM is bounded by the source's LRU.
        _cdir, _month = args.xbrl_cache_dir, month

        def _fact_loader(tk, _idx=cik_index) -> Optional[dict]:
            return read_companyfacts_cache(
                cik_for(tk, _idx), cache_dir=_cdir, month=_month)

        src = XbrlSignalSource(None, hists, thresholds, fact_loader=_fact_loader)
    elif args.source == "sue":
        src, sue_coverage = _sue_source(args, tickers, hists, spy, thresholds, config)
        if src is None:
            return None
    elif args.source == "snapshot":
        # Forward returns still come from `hists`; the store only supplies the signals.
        src = SnapshotSignalSource(args.store_root, config)
    else:
        src = MomentumSignalSource(hists, spy, thresholds, min_history=200)
    return src, sue_coverage


def _diagnose_collinearity(args, src, hists, start, end, horizons) -> dict[str, float]:
    """Collinearity of the candidate axes, printed to stderr so --json stays clean.
    Empty for `--source snapshot`."""
    collinearity: dict[str, float] = {}
    if args.source in ("xbrl", "momentum", "sue"):
        diag_grid = observation_grid(start, end, args.step_months or horizons[0])
        diag_obs = collect_observations(src, sorted(hists.keys()), diag_grid)
        collinearity = _collinearity(diag_obs)
        for pair, c in collinearity.items():
            warn = "  <-- >~0.5: largely duplicates, would dilute not add" if abs(c) >= _COLLINEARITY_REDUNDANT else ""
            print(f"Leg collinearity  corr({pair}) = {c:+.3f}{warn}", file=sys.stderr)
    return collinearity


def _emit(args, report, collinearity, residualized_json, sue_coverage) -> None:
    if args.csv:
        _write_csv(report, args.csv)
    if args.json:
        d = report_to_dict(report)
        if collinearity:
            d["collinearity"] = collinearity
        if residualized_json is not None:
            d["residualized"] = residualized_json
        if args.source == "sue":
            d["sue_coverage"] = sue_coverage
        print(json.dumps(d, indent=2))
    else:
        print(render_table(report))


def main(argv=None) -> int:
    load_env()  # pick up SEC_IDENTITY / API keys from a .env file if present
    ap = build_arg_parser()
    args = ap.parse_args(argv)
    try:
        tickers, horizons, residualize, config = _validate(ap, args)
        today = utc_today().isoformat()
        inputs = _load_inputs(args, tickers, today)
    except UsageError as e:
        print(e, file=sys.stderr)
        return 2
    if inputs is None:
        return 1
    hists, spy, start, end = inputs
    built = _build_source(args, tickers, hists, spy, config, today)
    if built is None:
        return 1
    src, sue_coverage = built
    if args.fit:
        return _run_fit(args, src, hists, spy, start, end, config)
    report = run_backtest([src], hists, spy, start=start, end=end,
                          horizons=horizons, step_months=(args.step_months or None),
                          n_buckets=args.buckets, return_mode=args.return_mode,
                          price_asof=date.fromisoformat(today))

    residualized_json = None
    if residualize:
        res_target, res_controls = residualize
        extra_reports, residualized_json = run_residualize(
            src, hists, spy, start=start, end=end, horizons=horizons,
            target=res_target, controls=res_controls,
            return_mode=args.return_mode, n_buckets=args.buckets)
        report.reports.extend(extra_reports)

    collinearity = _diagnose_collinearity(args, src, hists, start, end, horizons)
    _emit(args, report, collinearity, residualized_json, sue_coverage)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
