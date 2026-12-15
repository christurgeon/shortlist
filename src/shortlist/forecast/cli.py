"""`shortlist-forecast`: run (forecast, then settle), settle, score and a dry-run `inputs`."""
from __future__ import annotations

import argparse
import subprocess
import sys
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

from .._util import utc_today
from ..env import load_env, redact_secrets

_CONFIG = str(Path(__file__).parents[3] / "config.yaml")


def _code_sha() -> str:
    try:
        out = subprocess.run(["git", "-C", str(Path(__file__).parent), "rev-parse", "HEAD"],
                             capture_output=True, text=True, timeout=10)
        return out.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def _client(config: dict):
    from .. import alphavantage
    from ..cache import NoOpCache
    acfg = alphavantage.config_block(config)
    return alphavantage.Client(acfg, cache=NoOpCache(),
                               reserve=alphavantage.background_reserve(acfg))


def _run(config: dict, cfg: dict) -> int:
    from ..research import claude_cli
    from ..research.filings import require_identity
    from . import model, panel, prices, run, store, target
    from .inputs import build_input

    require_identity()
    from .. import alphavantage
    if not alphavantage.config_block(config)["enabled"]:
        print("alphavantage.enabled is false: no consensus, so no forecasts")
        return 0
    code_sha = _code_sha()
    if not code_sha:
        print("forecast: WARNING: the code commit is unknown; records will not name it",
              file=sys.stderr)
    now = datetime.now(timezone.utc)
    rep = run.run_once(
        config, today=now.date(), now=now, panel=panel.PANEL, client=_client(config),
        index=target.edgar_index, target_fn=lambda t, today, index: target.target_for(
            t, today, index=index),
        prices=prices.fetch, text=lambda tg, band: build_input(tg, band),
        model_fn=model.forecast, clock=time.monotonic, code_sha=code_sha,
        run=claude_cli.run)
    print(rep.summary())
    for t, why in sorted(rep.errors.items()):
        print(f"  {t:<6} error   {redact_secrets(why)}")
    for t, why in sorted(rep.skipped.items()):
        print(f"  {t:<6} skipped {why}")
    root = cfg["output_root"]
    state, alarm = run.update_health(store.read_state(root, run.STATE_FILE), rep, now)
    state["last_run"] = {"at": now.isoformat(), "forecasts": rep.forecasts, "ready": rep.ready,
                         "errors": rep.errors, "skipped": rep.skipped, "stop": rep.stop,
                         "av_calls": rep.av_calls, "cost_usd": round(rep.cost_usd, 4)}
    store.write_state(root, run.STATE_FILE, state)
    srep = _settle(config, now)
    print(srep.summary())
    if alarm:
        print("forecast: ALARM: a ready target has waited too long, or errors repeat",
              file=sys.stderr)
    return 1 if alarm else 0


def _release_text(ticker: str, key: str, reported: Optional[date]) -> str:
    """The item 2.02 exhibit filed after the quarter ended and by the report date + 5 days."""
    from . import target
    from .inputs import edgar_text
    from .quarter import month_end
    if reported is None:
        return ""
    hits = [r for r in target.edgar_index(ticker) if r.form == "8-K" and "2.02" in r.items
            and month_end(key) < r.filed <= reported + timedelta(days=5)]
    return edgar_text(min(hits, key=lambda r: r.filed)) if hits else ""


def _settle(config: dict, now: datetime):
    from . import prices
    from .settle import settle_once
    return settle_once(config, today=now.date(), now=now, client=_client(config),
                       prices=prices.fetch, exhibit=_release_text)


def _inputs(ticker: str) -> int:
    from ..research.filings import require_identity
    from . import prices, rules, target
    from .inputs import build_input

    require_identity()
    today = utc_today()
    tg, why = target.target_for(ticker.upper(), today, index=target.edgar_index)
    if tg is None:
        print(f"{ticker}: no target: {why}")
        return 0
    quotes = prices.fetch(ticker.upper(),
                          today - timedelta(days=rules.SPLIT_LOOKBACK_DAYS + 35), today)
    band, why = prices.band_for(quotes, today)
    print(f"{ticker}: target {tg.key} (last {tg.last_key}); periodic {tg.periodic.form} "
          f"{tg.periodic.accession}; release {tg.release.accession} filed {tg.release.filed}")
    if band is None:
        print(f"{ticker}: no forecast: {why}")
        return 0
    text, removed, _ = build_input(tg, band)
    print(f"band: {band[0]:.2f} to {band[1]:.2f}; removed {len(removed)} units; "
          f"input {len(text or '')} chars")
    for r in removed:
        print(f"  REMOVED: {r[:200]}")
    print(text or "(no MD&A)")
    return 0


def _score(cfg: dict, *, final: bool, as_json: bool) -> int:
    import hashlib
    import json
    from dataclasses import asdict

    from . import store
    from .score import NotFinal, score
    root = Path(cfg["output_root"])
    if final and (root / "final.json").exists():
        print(f"the final evaluation already ran: {root / 'final.json'}", file=sys.stderr)
        return 1
    pairs = list(store.records(root))
    today = utc_today()
    try:
        rep = score(pairs, final=final, today=today, unreadable=store.unreadable(root))
    except NotFinal as e:
        print(f"not final: {e}", file=sys.stderr)
        return 1
    out = asdict(rep)
    if final:
        out["evaluated_on"] = today.isoformat()
        out["record_sha256"] = sorted(
            hashlib.sha256(json.dumps([r, st], sort_keys=True).encode()).hexdigest()
            for r, st in pairs)
        store.write_new(root / "final.json", out)
    if as_json:
        print(json.dumps(out, indent=1, sort_keys=True, default=str))
        return 0
    label = "FINAL" if final else "INTERIM (not evidence; do not tune on it)"
    print(f"{label}: verdict {rep.verdict}; {len(rep.groups)} groups; mean b {rep.mean_b}; "
          f"t {rep.t} (critical {rep.t_crit}); positive {rep.positive}/{rep.positive_needed} "
          f"needed; firm-demeaned mean b {rep.firm_mean_b}")
    for g in rep.groups:
        print(f"  {g.group}: n {g.n}, b {g.b:+.3f}, model {g.model}, guided {g.guided}")
    print(f"  dropped groups: {rep.dropped_groups or 'none'}; excluded: {rep.excluded or 'none'}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="shortlist-forecast", description=__doc__)
    ap.add_argument("--config", default=_CONFIG)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("run", help="make due forecasts, then settle due ones")
    sub.add_parser("settle", help="settle due forecasts only")
    sc = sub.add_parser("score", help="the registered statistic; interim unless --final")
    sc.add_argument("--final", action="store_true", help="the one registered evaluation")
    sc.add_argument("--json", action="store_true")
    ins = sub.add_parser("inputs", help="dry run: show one name's target and redacted input")
    ins.add_argument("ticker")
    return ap


def main(argv: Optional[list[str]] = None) -> int:
    load_env()
    args = build_parser().parse_args(argv)
    from ..config import load_config
    from .run import config_block
    config = load_config(args.config)
    cfg = config_block(config)
    if args.cmd == "inputs":
        return _inputs(args.ticker)
    if args.cmd == "score":
        return _score(cfg, final=args.final, as_json=args.json)
    if not cfg["enabled"]:
        print("forecast.enabled is false: nothing done")
        return 0
    if args.cmd == "settle":
        from ..research.filings import require_identity
        require_identity()
        print(_settle(config, datetime.now(timezone.utc)).summary())
        return 0
    return _run(config, cfg)


if __name__ == "__main__":
    sys.exit(main())
