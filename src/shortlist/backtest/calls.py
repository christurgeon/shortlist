"""Score past `/deep` screening calls against forward returns (CLI `shortlist-calls`).

Reads the JSON records under `research.output_root`. A call enters at the first close
strictly after its `as_of` date and exits at the last close on or before entry + h
months. Returns use adjusted closes (dividends included) for the stock and for SPY over
the same dates. One call per ticker per non-overlapping h-month window counts.
Pass rules: `docs/audits/2026-12-13-deep-call-scorecard-prereg.md`. With `--decisions` it scores
the decision section instead: `docs/audits/2026-12-25-deep-decision-prereg.md`.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import re
import sys
from bisect import bisect_right
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from datetime import date, timedelta
from pathlib import Path
from statistics import mean, median
from typing import Callable, Iterable, Optional

from .._util import is_finite_number, utc_today
from ..data.yahoo_chart import CACHE_DIR
from ..research.models import STANCES
from .metrics import aggregate_ic, spearman_ic
from .prices import PriceHistory, _add_months

BULLISH = ("STRONG_BUY", "BUY")
BEARISH = ("AVOID", "STRONG_AVOID")
_STANCE_ORDINAL = {"STRONG_BUY": 2, "BUY": 1, "HOLD": 0, "AVOID": -1, "STRONG_AVOID": -2}
# Same floor as prereg rule 1; keep the two equal.
MIN_TRUSTED_N = 30
# A stock series that stops this long before SPY's is treated as delisted.
DELIST_GAP = timedelta(days=10)
_PROMPT_RE = re.compile(r"-p([0-9a-f]{8})-")

MATURED, DELISTED, PENDING, NO_HISTORY = "matured", "delisted", "pending", "no_history"


@dataclass(frozen=True)
class Call:
    ticker: str
    as_of: date
    stance: str
    conviction: str
    model_stance: Optional[str] = None   # pre-clamp stance; set only when a gate clamped it
    composite: Optional[float] = None
    prompt: str = ""                     # prompt fingerprint from the record's cache key
    brief_stance: str = ""               # decisions only: the screening call of the same brief


@dataclass(frozen=True)
class Outcome:
    call: Call
    entry: date
    exit: date                           # the trading day actually used
    ret: float
    bench: float
    delisted: bool = False

    @property
    def excess(self) -> float:
        return self.ret - self.bench


@dataclass
class Bucket:
    label: str
    n: int
    months: int                          # distinct entry months
    mean_excess: Optional[float]
    median_excess: Optional[float]
    hit_rate: Optional[float]            # share of calls with excess > 0
    t_clustered: Optional[float]         # t over per-entry-month means: the pass statistic
    t_naive: Optional[float]             # iid t; optimistic, diagnostic only
    mean_raw: Optional[float]
    exploratory: bool


def load_calls(root: str | Path) -> list[Call]:
    """Every record under `root/<TICKER>/*.json` with a valid screening call. Records
    without one, or with an unreadable `as_of`, are skipped."""
    calls: list[Call] = []
    for path in sorted(Path(root).glob("*/*.json")):
        try:
            rec = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        call = rec.get("screening_call") if isinstance(rec, dict) else None
        if not isinstance(call, dict) or call.get("stance") not in STANCES:
            continue
        try:
            as_of = date.fromisoformat(str(rec.get("as_of", ""))[:10])
        except ValueError:
            continue
        m = _PROMPT_RE.search(str(rec.get("cache_key") or path.stem))
        comp = call.get("composite")
        calls.append(Call(
            ticker=str(rec.get("ticker") or path.parent.name).upper(),
            as_of=as_of,
            stance=call["stance"],
            conviction=str(call.get("conviction") or ""),
            model_stance=call.get("model_stance") if call.get("stance_clamped") else None,
            composite=float(comp) if is_finite_number(comp) else None,
            prompt=m.group(1) if m else "",
        ))
    return calls


def load_decisions(root: str | Path) -> list[Call]:
    """Every shown decision under `root/<TICKER>/*.decision.json`; `prompt` is its version."""
    calls: list[Call] = []
    for path in sorted(Path(root).glob("*/*.decision.json")):
        try:
            rec = json.loads(path.read_text(encoding="utf-8"))
            call = rec["call"]
            if rec["status"] != "shown" or call["stance"] not in STANCES:
                continue
            as_of = date.fromisoformat(str(rec["as_of"])[:10])
        except (OSError, ValueError, KeyError, TypeError):
            continue
        comp = call.get("composite")
        calls.append(Call(
            ticker=str(rec.get("ticker") or path.parent.name).upper(), as_of=as_of,
            stance=call["stance"], conviction=str(call.get("conviction") or ""),
            model_stance=call.get("model_stance") if call.get("stance_clamped") else None,
            composite=float(comp) if is_finite_number(comp) else None,
            prompt=str(rec.get("version") or ""), brief_stance=str(rec.get("brief_stance") or "")))
    return calls


def dedupe(calls: Iterable[Call], horizon_months: int) -> list[Call]:
    """Keep a ticker's call only if no earlier kept call for it lies within
    `horizon_months` before it. The earliest call in each window wins."""
    kept: list[Call] = []
    last: dict[str, date] = {}
    for c in sorted(calls, key=lambda c: (c.ticker, c.as_of)):
        prev = last.get(c.ticker)
        if prev is None or c.as_of >= _add_months(prev, horizon_months):
            kept.append(c)
            last[c.ticker] = c.as_of
    return kept


def latest(calls: Iterable[Call]) -> list[Call]:
    by: dict[str, Call] = {}
    for c in sorted(calls, key=lambda c: c.as_of):
        by[c.ticker] = c
    return list(by.values())


def outcome(call: Call, hist: Optional[PriceHistory], spy: PriceHistory,
            horizon_months: Optional[int]) -> tuple[str, Optional[Outcome]]:
    """(status, outcome) for one call. `horizon_months=None` marks to the latest close.

    A stock series that ends while SPY continues exits at its last close, flagged
    `delisted`, so an acquired or failed name is never dropped silently. Yahoo serves
    no history at all for many dead symbols; those come back `no_history`."""
    if hist is None or not hist.dates or not spy.dates:
        return NO_HISTORY, None
    i = bisect_right(hist.dates, call.as_of)        # first trading day strictly after as_of
    if i >= len(hist.dates):
        if hist.dates[-1] < spy.dates[-1] - DELIST_GAP:
            return NO_HISTORY, None
        return PENDING, None
    entry = hist.dates[i]
    start, bstart = hist.closes[i], spy.close_asof(entry)
    if start <= 0 or not bstart:
        return NO_HISTORY, None
    stock_end, spy_end = hist.dates[-1], spy.dates[-1]
    stopped = stock_end < spy_end - DELIST_GAP
    target = spy_end if horizon_months is None else _add_months(entry, horizon_months)
    if target > spy_end:
        return PENDING, None
    if target > stock_end and not stopped:
        return PENDING, None
    j = bisect_right(hist.dates, target) - 1
    exit_d = hist.dates[j]
    if exit_d <= entry:
        return PENDING, None
    bend = spy.close_asof(exit_d)
    if bend is None:
        return NO_HISTORY, None
    delisted = stopped and target > stock_end
    o = Outcome(call, entry, exit_d, hist.closes[j] / start - 1.0, bend / bstart - 1.0,
                delisted=delisted)
    return (DELISTED if delisted else MATURED), o


def _monthly(outs: list[Outcome]) -> dict[str, list[float]]:
    by: dict[str, list[float]] = defaultdict(list)
    for o in outs:
        by[o.entry.strftime("%Y-%m")].append(o.excess)
    return by


def bucket(label: str, outs: list[Outcome]) -> Bucket:
    ex = [o.excess for o in outs]
    naive = aggregate_ic(ex)
    months = _monthly(outs)
    clustered = aggregate_ic([mean(v) for v in months.values()]) if len(months) > 1 else None
    return Bucket(
        label=label, n=len(outs), months=len(months),
        mean_excess=naive.mean if naive else None,
        median_excess=median(ex) if ex else None,
        hit_rate=naive.hit_rate if naive else None,
        t_clustered=clustered.t_stat if clustered else None,
        t_naive=naive.t_stat if naive else None,
        mean_raw=mean(o.ret for o in outs) if outs else None,
        exploratory=len(outs) < MIN_TRUSTED_N,
    )


def summarize(outs: list[Outcome]) -> list[Bucket]:
    """`all` is the selection baseline: every name the user chose to run. Then each
    stance, the stance groups, bullish by conviction, and calls a gate clamped from Buy."""
    bull = [o for o in outs if o.call.stance in BULLISH]
    groups: list[tuple[str, list[Outcome]]] = [("all", outs)]
    groups += [(s, [o for o in outs if o.call.stance == s]) for s in STANCES]
    groups += [("bullish", bull),
               ("non-bullish", [o for o in outs if o.call.stance not in BULLISH]),
               ("bearish", [o for o in outs if o.call.stance in BEARISH])]
    groups += [(f"bullish/{c}", [o for o in bull if o.call.conviction == c])
               for c in ("HIGH", "MEDIUM", "LOW")]
    groups.append(("clamped-from-bullish",
                   [o for o in outs if o.call.model_stance in BULLISH]))
    return [bucket(label, g) for label, g in groups if g]


def monthly_diff(outs: list[Outcome], is_a: Callable[[Call], bool]) -> Optional[dict]:
    """Mean excess of group A minus the rest, per entry month where both are present;
    t over those monthly differences. The primary pass statistic at h = 6."""
    a, b = defaultdict(list), defaultdict(list)
    for o in outs:
        (a if is_a(o.call) else b)[o.entry.strftime("%Y-%m")].append(o.excess)
    diffs = [mean(a[m]) - mean(b[m]) for m in a if m in b]
    st = aggregate_ic(diffs) if len(diffs) > 1 else None
    if not diffs:
        return None
    return {"mean": mean(diffs), "months": len(diffs), "t": st.t_stat if st else None}


def disagreement(outs: list[Outcome]) -> Optional[dict]:
    """The paired test: calls where exactly one of the decision and the screening call was
    bullish. The excess counts as is when the decision was the bullish one, and with the
    opposite sign when it was not. t runs over the entry-month means."""
    by: dict[str, list[float]] = defaultdict(list)
    for o in outs:
        bull = o.call.stance in BULLISH
        if o.call.brief_stance and bull != (o.call.brief_stance in BULLISH):
            by[o.entry.strftime("%Y-%m")].append(o.excess if bull else -o.excess)
    if not by:
        return None
    means = [mean(v) for v in by.values()]
    st = aggregate_ic(means) if len(means) > 1 else None
    return {"mean": mean(means), "n": sum(map(len, by.values())), "months": len(by),
            "t": st.t_stat if st else None}


def rank_ic(outs: list[Outcome], key: Callable[[Call], Optional[float]]) -> Optional[dict]:
    pairs = [(key(o.call), o.excess) for o in outs if key(o.call) is not None]
    if len(pairs) < 3:
        return None
    ic = spearman_ic([p[0] for p in pairs], [p[1] for p in pairs])
    return None if ic is None else {"ic": ic, "n": len(pairs)}


def score(calls: list[Call], hists: dict[str, PriceHistory], spy: PriceHistory,
          horizons: list[int]) -> dict:
    """The full report as a JSON-ready dict."""
    out: dict = {"data_end": spy.dates[-1].isoformat() if spy.dates else None,
                 "calls": len(calls), "tickers": len({c.ticker for c in calls}),
                 "prompts": dict(Counter(c.prompt or "unknown" for c in calls)),
                 "horizons": {}}
    for h in horizons:
        kept = dedupe(calls, h)
        status: Counter = Counter()
        outs: list[Outcome] = []
        for c in kept:
            st, o = outcome(c, hists.get(c.ticker), spy, h)
            status[st] += 1
            if o is not None:
                outs.append(o)
        resolved = len(outs) + status[NO_HISTORY]
        out["horizons"][str(h)] = {
            "counted": len(kept), **{k: status[k] for k in
                                     (MATURED, DELISTED, PENDING, NO_HISTORY)},
            "lost_share": status[NO_HISTORY] / resolved if resolved else None,
            "bull_vs_rest": monthly_diff(outs, lambda c: c.stance in BULLISH),
            "stance_ic": rank_ic(outs, lambda c: _STANCE_ORDINAL.get(c.stance)),
            "composite_ic": rank_ic(outs, lambda c: c.composite),
            "buckets": [asdict(b) for b in summarize(outs)],
        }
        if any(c.brief_stance for c in kept):
            out["horizons"][str(h)]["vs_brief"] = disagreement(outs)
    open_outs = [o for c in latest(calls)
                 if (o := outcome(c, hists.get(c.ticker), spy, None)[1]) is not None]
    out["to_date"] = {"note": "latest call per ticker, marked to the latest close; "
                              "holding periods differ, so this is not a horizon result",
                      "buckets": [asdict(b) for b in summarize(open_outs)]}
    return out


def _pct(x: Optional[float]) -> str:
    return "-" if x is None else f"{x * 100:+.1f}%"


def _num(x: Optional[float], fmt: str = "{:.2f}") -> str:
    return "-" if x is None else fmt.format(x)


def render(report: dict) -> str:
    prompts = ", ".join(f"{k}:{v}" for k, v in sorted(report["prompts"].items()))
    lines = [f"/deep call scorecard, prices through {report['data_end']}: "
             f"{report['calls']} calls on {report['tickers']} tickers.",
             f"Prompt versions (fingerprint:calls): {prompts}.",
             "Excess = return minus SPY. t = clustered by entry month. "
             f"Rows with n < {MIN_TRUSTED_N} are EXPLORATORY.", ""]
    sections = []
    for h, v in report["horizons"].items():
        bvr = v["bull_vs_rest"] or {}
        sic, cic = v["stance_ic"] or {}, v["composite_ic"] or {}
        paired = ""
        if "vs_brief" in v:
            d = v["vs_brief"] or {}
            paired = (f"\n  decision against screening call, where they differ: "
                      f"{_pct(d.get('mean'))} over {d.get('n', 0)} calls, "
                      f"{d.get('months', 0)} months, t {_num(d.get('t'))}")
        sections.append((
            f"{h}m: counted {v['counted']}, matured {v[MATURED]}, delisted {v[DELISTED]}, "
            f"pending {v[PENDING]}, no history {v[NO_HISTORY]} "
            f"(lost {_pct(v['lost_share'])})\n"
            f"  bullish minus rest {_pct(bvr.get('mean'))} over {bvr.get('months', 0)} "
            f"months, t {_num(bvr.get('t'))}; rank IC stance {_num(sic.get('ic'), '{:+.3f}')}"
            f", composite {_num(cic.get('ic'), '{:+.3f}')} (n {cic.get('n', 0)}){paired}",
            v["buckets"]))
    sections.append(("To date (" + report["to_date"]["note"] + ")",
                     report["to_date"]["buckets"]))
    for title, rows in sections:
        lines.append(title)
        if not rows:
            lines += ["  no matured calls", ""]
            continue
        lines.append(f"  {'bucket':<22}{'n':>4}{'mo':>4}{'mean xs':>9}{'median':>9}"
                     f"{'hit':>6}{'t':>7}{'t iid':>7}{'raw':>9}")
        for b in rows:
            hit = "-" if b["hit_rate"] is None else f"{b['hit_rate'] * 100:.0f}%"
            flag = "  EXPLORATORY" if b["exploratory"] else ""
            lines.append(f"  {b['label']:<22}{b['n']:>4}{b['months']:>4}"
                         f"{_pct(b['mean_excess']):>9}{_pct(b['median_excess']):>9}"
                         f"{hit:>6}{_num(b['t_clustered']):>7}{_num(b['t_naive']):>7}"
                         f"{_pct(b['mean_raw']):>9}{flag}")
        lines.append("")
    return "\n".join(lines)


def build_arg_parser() -> argparse.ArgumentParser:
    assert __doc__ is not None  # the module has a docstring
    ap = argparse.ArgumentParser(prog="shortlist-calls", description=__doc__.splitlines()[0])
    ap.add_argument("--root", help="research record root (default: config "
                    "research.output_root)")
    ap.add_argument("--config", default="config.yaml")
    ap.add_argument("--horizons", default="1,3,6,12", help="months, comma separated")
    ap.add_argument("--since", help="only calls on or after YYYY-MM-DD")
    ap.add_argument("--prompt", help="only calls with this prompt fingerprint")
    ap.add_argument("--decisions", action="store_true",
                    help="score the decision section, not the screening call")
    ap.add_argument("--cache-dir", dest="cache_dir", default=CACHE_DIR)
    ap.add_argument("--json", action="store_true")
    return ap


def _root_from_config(path: str) -> str:
    from ..config import ConfigError, load_config
    try:
        cfg = load_config(path)
    except (ConfigError, OSError):
        return "research"
    return ((cfg.get("research") or {}).get("output_root")) or "research"


def main(argv=None) -> int:
    from .cli import _load_histories

    args = build_arg_parser().parse_args(argv)
    try:
        horizons = sorted({int(h) for h in args.horizons.split(",") if h.strip()})
        since = date.fromisoformat(args.since) if args.since else None
    except ValueError:
        print("--horizons takes integer months (e.g. 1,3,6); --since takes YYYY-MM-DD",
              file=sys.stderr)
        return 2
    if not horizons or horizons[0] < 1:
        print("--horizons takes positive integer months, e.g. 1,3,6", file=sys.stderr)
        return 2
    root = args.root or _root_from_config(args.config)
    calls = [c for c in (load_decisions if args.decisions else load_calls)(root)
             if (since is None or c.as_of >= since)
             and (args.prompt is None or c.prompt == args.prompt)]
    if not calls:
        print(f"no screening calls found under {root!r}", file=sys.stderr)
        return 1
    hists, spy = asyncio.run(_load_histories(sorted({c.ticker for c in calls}),
                                             args.cache_dir, utc_today().isoformat()))
    if not spy.dates:
        print("SPY history unavailable; cannot compute excess returns", file=sys.stderr)
        return 1
    report = score(calls, hists, spy, horizons)
    print(json.dumps(report, indent=2) if args.json else render(report))
    return 0


if __name__ == "__main__":
    sys.exit(main())
