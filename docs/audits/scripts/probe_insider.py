"""The pre-registered test of the `insider` leg and the `heavy_insider_selling` gate.

Rules: docs/audits/2026-12-24-insider-prereg.md. Run from the repo root, with SEC_IDENTITY
and FINNHUB_API_KEY in .env, in this order. DIR holds about 900 MB of SEC files.

    uv run python docs/audits/scripts/probe_insider.py fetch DIR      # inputs only
    uv run python docs/audits/scripts/probe_insider.py fidelity DIR   # no returns
    uv run python docs/audits/scripts/probe_insider.py run DIR > out.json   # once
"""
from __future__ import annotations

import asyncio
import csv
import io
import json
import os
import sys
import time
import zipfile
from bisect import bisect_left
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from datetime import date, timedelta
from multiprocessing import get_context
from pathlib import Path
from statistics import mean, median

sys.path.insert(0, str(Path(__file__).parent))
import httpx
from probe_composite_weights import VARIANTS, CompositeSource, _blend, _floored_ic, _stats

from shortlist import scoring
from shortlist._util import utc_today
from shortlist.backtest.cli import _load_companyfacts, _load_histories
from shortlist.backtest.engine import _TRUST_MIN_BREADTH, _TRUST_MIN_PERIODS, fwd_return, observation_grid
from shortlist.backtest.metrics import cross_signal_xs_corr
from shortlist.backtest.signals import Observation, XbrlSignalSource, _score_axes
from shortlist.backtest.universe import load_universe
from shortlist.backtest.xbrl import cik_for, read_companyfacts_cache
from shortlist.config import load_config
from shortlist.data.store import captured_days, load
from shortlist.edgar.dera import ensure_quarters, parse_dera_date
from shortlist.env import load_env, redact_secrets
from shortlist.models import StockMetrics
from shortlist.providers._form4 import _already_reported, summarize
from shortlist.providers._xbrl_facts import extract_panel, panel_to_metrics

UNIVERSES = ("largecap", "smallmid")
START = date(2010, 7, 15)
HORIZONS = (1, 3, 6, 12)
WINDOW_DAYS = 183
MAX_FILINGS = 200
MIN_TRIPPED, MIN_OTHERS = 3, 30
STORE = "/opt/shortlist/state/snapshots"
FIDELITY_DAY = "2026-09-30"
FUNDAMENTAL = ("quality", "moat", "growth", "value")


def _tickers() -> list[str]:
    return sorted({t for u in UNIVERSES for t in load_universe(u)})


# ---- inputs ----

def _float(raw):
    try:
        return float(raw) if (raw or "").strip() else None
    except ValueError:
        return None


def _filings_from_zip(job) -> dict[str, list]:
    """CIK -> [[filed, accession, is_amendment, owner CIKs, [row, ...]], ...] for one quarter.
    A row is (shares, price, code, trade date, key); only codes P and S are kept."""
    path, ciks = job
    out: dict[str, list] = defaultdict(list)
    with zipfile.ZipFile(path) as z:
        def read(name):
            return csv.DictReader(io.TextIOWrapper(z.open(name), "utf-8", errors="replace"),
                                  delimiter="\t")
        kept = {}
        for r in read("SUBMISSION.tsv"):
            cik = (r["ISSUERCIK"] or "").strip().zfill(10)
            filed = parse_dera_date(r["FILING_DATE"])
            if cik in ciks and filed and r["DOCUMENT_TYPE"] in ("4", "4/A"):
                kept[r["ACCESSION_NUMBER"]] = f = [filed.isoformat(), r["ACCESSION_NUMBER"],
                                                   r["DOCUMENT_TYPE"] == "4/A", [], []]
                out[cik].append(f)
        for r in read("REPORTINGOWNER.tsv"):
            f = kept.get(r["ACCESSION_NUMBER"])
            if f and (r["RPTOWNERCIK"] or "").strip().isdigit():
                f[3].append(int(r["RPTOWNERCIK"]))
        for r in read("NONDERIV_TRANS.tsv"):
            f = kept.get(r["ACCESSION_NUMBER"])
            code = (r["TRANS_CODE"] or "").strip().upper()
            if f is None or code not in ("P", "S"):
                continue
            shares, price = _float(r["TRANS_SHARES"]), _float(r["TRANS_PRICEPERSHARE"])
            left = _float(r["SHRS_OWND_FOLWNG_TRANS"])
            # Same field order as _form4._TRADE_KEY_FIELDS.
            key = None if left is None else (
                r["SECURITY_TITLE"], r["TRANS_DATE"], code, shares, price,
                r["DIRECT_INDIRECT_OWNERSHIP"], r["NATURE_OF_OWNERSHIP"], left)
            f[4].append((shares, price, code, r["TRANS_DATE"], key))
    return out


def fetch(root: Path) -> None:
    root.mkdir(parents=True, exist_ok=True)
    tickers, today = _tickers(), utc_today()
    asyncio.run(_load_histories(tickers, ".cache/yahoo", today.isoformat()))
    _, idx = asyncio.run(_load_companyfacts(tickers, ".cache/sec_xbrl", today.isoformat()[:7]))
    ciks = {t: cik_for(t, idx) for t in tickers}
    (root / "ciks.json").write_text(json.dumps(ciks))

    p = root / "mspr.json"
    mspr = json.loads(p.read_text()) if p.exists() else {}
    with httpx.Client(timeout=30) as client:
        for t in tickers:
            if t in mspr:
                continue
            try:
                mspr[t] = _finnhub(client, t, "2009-01-01", today.isoformat())
            except httpx.HTTPError as e:
                print(f"mspr {t}: {redact_secrets(str(e))}", file=sys.stderr)
            time.sleep(1.1)
    p.write_text(json.dumps(mspr))

    quarters = [f"{y}q{q}" for y in range(2010, today.year + 1) for q in range(1, 5)]
    paths = ensure_quarters(quarters, str(root / "zip"), os.environ["SEC_IDENTITY"])
    wanted = {c for c in ciks.values() if c}
    flows: dict[str, list] = defaultdict(list)
    with ProcessPoolExecutor(2) as pool:
        for part in pool.map(_filings_from_zip, [(x, wanted) for x in paths]):
            for cik, filings in part.items():
                flows[cik].extend(filings)
    (root / "form4.json").write_text(json.dumps(flows))
    print(f"{len(tickers)} tickers, {sum(map(bool, mspr.values()))} with MSPR, "
          f"{len(flows)} with Form 4 filings, {len(paths)} quarters")


def _finnhub(client, ticker: str, start: str, end: str) -> list[dict]:
    r = client.get("https://finnhub.io/api/v1/stock/insider-sentiment",
                   params={"symbol": ticker, "from": start, "to": end,
                           "token": os.environ["FINNHUB_API_KEY"]})
    r.raise_for_status()
    return r.json().get("data") or []


# ---- the two legs ----

class Insider:
    def __init__(self, root: Path) -> None:
        self.ciks = json.loads((root / "ciks.json").read_text())
        self.mspr = {t: {(r["year"], r["month"]): r["mspr"] for r in rows if r["mspr"] is not None}
                     for t, rows in json.loads((root / "mspr.json").read_text()).items()}
        self.form4 = {c: sorted(f, key=lambda x: (x[0], x[1]))
                      for c, f in json.loads((root / "form4.json").read_text()).items()}
        self._filed = {c: [f[0] for f in fs] for c, fs in self.form4.items()}

    def sentiment(self, ticker: str, months) -> float | None:
        have = self.mspr.get(ticker, {})
        vals = [have[m] for m in months if m in have]
        return max(-1.0, min(1.0, mean(vals) / 100.0)) if vals else None

    def flow(self, ticker: str, first: date, end: date) -> float | None:
        """Net P minus S dollars of the filings dated `first` <= filed < `end`, or None."""
        cik = self.ciks.get(ticker)
        filings, filed = self.form4.get(cik, []), self._filed.get(cik, [])
        window = filings[bisect_left(filed, first.isoformat()):bisect_left(filed, end.isoformat())]
        seen: dict[tuple, set[int]] = {}
        rows = []
        for _, _, amended, owners, trades in reversed(window[-MAX_FILINGS:]):
            if amended:
                continue
            owners = set(owners)
            keys = []
            for shares, price, code, day, key in trades:
                key = tuple(key) if key is not None else None
                keys.append(key)
                if not _already_reported(key, owners, seen):
                    rows.append((shares, price, code, day, None, None, False))
            for key in keys:
                if key is not None:
                    seen.setdefault(key, set()).update(owners)
        s = summarize(rows)
        return s.net_value if s.found else None


def _month_range(first: date, last: date) -> list[tuple[int, int]]:
    a, b = first.year * 12 + first.month - 1, last.year * 12 + last.month - 1
    return [(m // 12, m % 12 + 1) for m in range(a, b + 1)]


def _six_months_before(t: date) -> list[tuple[int, int]]:
    this = t.year * 12 + t.month - 1
    return [(m // 12, m % 12 + 1) for m in range(this - 6, this)]


# ---- fidelity ----

def fidelity(root: Path) -> None:
    ins, rows = Insider(root), []
    for d in sorted(p for p in Path(STORE).iterdir() if p.is_dir()):
        t = d.name
        days = [x for x in captured_days(t, STORE) if x <= FIDELITY_DAY]
        if t not in ins.ciks or not days:
            continue
        got = load(t, STORE, days[-1]).get("insider") or {}
        day = date.fromisoformat(days[-1])
        first = day - timedelta(days=WINDOW_DAYS)
        rows.append((t, days[-1], got.get("sentiment_mspr"),
                     ins.sentiment(t, _month_range(first, day)),
                     got.get("net_value_6m"), ins.flow(t, first, day + timedelta(days=1))))
    s_ok = f_ok = 0
    for t, day, s0, s1, f0, f1 in rows:
        a = s0 is None and s1 is None or None not in (s0, s1) and abs(s0 - s1) <= 0.05
        b = f0 is None and f1 is None or None not in (f0, f1) and abs(f1 - f0) <= 0.1 * abs(f0)
        s_ok, f_ok = s_ok + a, f_ok + b
        if not (a and b):
            print(t, day, "sentiment", s0, s1, "ok" if a else "DIFF",
                  "| flow", f0, f1, "ok" if b else "DIFF")
    n = len(rows)
    print(f"sentiment {s_ok}/{n} = {s_ok / n:.0%}   flow {f_ok}/{n} = {f_ok / n:.0%}")


# ---- the test ----

class _Fundamentals:
    """The four fundamental axes of XbrlSignalSource, and the market cap of the same date."""

    def __init__(self, src: XbrlSignalSource) -> None:
        self.src, self.cap = src, None

    def observe(self, ticker: str, as_of: date):
        self.cap = None
        cf, hist = self.src._get_facts(ticker), self.src.histories.get(ticker)
        if cf is None or hist is None:
            return None
        panel = extract_panel(cf, as_of)
        if not panel.revenue:
            return None
        m = panel_to_metrics(panel, ticker=ticker, sic=None, price=hist.nominal_close_asof(as_of),
                             price_at=hist.nominal_price_on, split_ratio=hist.split_ratio)
        self.cap = m.market_cap
        sig = _score_axes(m, self.src.thresholds, FUNDAMENTAL)
        return Observation(as_of, ticker, sig) if sig else None


_CTX: dict = {}


def _build_context(root: Path) -> None:
    """Fill `_CTX` with the inputs that both worker processes read (inherited by fork)."""
    ins, today = Insider(root), utc_today()
    cfg = load_config("config.yaml")
    hists, spy = asyncio.run(_load_histories(_tickers(), ".cache/yahoo", today.isoformat()))
    hists = {k: v for k, v in hists.items() if v.dates}
    month = today.isoformat()[:7]
    xsrc = _Fundamentals(XbrlSignalSource(
        None, hists, cfg["thresholds"], fact_loader=lambda t: read_companyfacts_cache(
            ins.ciks.get(t), cache_dir=".cache/sec_xbrl", month=month), lru_size=1))
    _CTX.update(ins=ins, today=today, cfg=cfg, hists=hists, spy=spy, xsrc=xsrc,
                comp=CompositeSource(xsrc, hists, spy, cfg["thresholds"]))


def _signals(t: str) -> dict[tuple[str, date], dict]:
    """(ticker, grid date) -> signals on the monthly grid. Every horizon's grid is a subset."""
    ins, cfg, xsrc, hist = _CTX["ins"], _CTX["cfg"], _CTX["xsrc"], _CTX["hists"][t]
    floor = cfg["gates"]["min_insider_sentiment"]
    with_insider = {**VARIANTS["no_risk"], "insider": cfg["weights"]["insider"]}
    out = {}
    for d in observation_grid(START, _CTX["today"], 1):
        i = hist._idx_asof(d)
        if i is None or (d - hist.dates[i]).days > 7:
            continue
        c = hist.dates[i]
        o = _CTX["comp"].observe(t, d)
        sig = {k: v for k, v in (o.signals if o else {}).items()
               if k in (*FUNDAMENTAL, "momentum", "comp_no_risk")}
        sentiment = ins.sentiment(t, _six_months_before(d))
        flow = ins.flow(t, c - timedelta(days=WINDOW_DAYS), c)
        score = scoring.insider_score(
            StockMetrics(ticker=t, market_cap=xsrc.cap, insider_net_6m=flow,
                         insider_sentiment=sentiment), cfg["thresholds"])
        if score is not None:
            sig["insider"] = score
        if sentiment is not None:
            sig["leg_sentiment"] = sentiment
        if flow is not None and xsrc.cap:
            sig["leg_flow"] = flow / xsrc.cap
        if "comp_no_risk" in sig:
            sig["comp_with_insider"] = _blend(sig, with_insider)
        sig["tripped"] = float(sentiment is not None and sentiment < floor)
        out[t, d] = sig
    return out


def run(root: Path) -> None:
    _build_context(root)
    hists, spy, today = _CTX["hists"], _CTX["spy"], _CTX["today"]
    signals: dict[tuple[str, date], dict] = {}
    with ProcessPoolExecutor(2, mp_context=get_context("fork")) as pool:
        for part in pool.map(_signals, sorted(hists)):
            signals.update(part)

    out: dict = {"price_asof": today.isoformat(), "universes": {}}
    for u in UNIVERSES:
        names = [t for t in load_universe(u) if t in hists]
        res = out["universes"][u] = {"n": len(names), "xs_ic": {}, "paired": {}, "gate": {}}
        for h in HORIZONS:
            rows, gate = defaultdict(list), defaultdict(lambda: ([], []))
            for t in names:
                for d in observation_grid(START, today, h):
                    sig = signals.get((t, d))
                    r = fwd_return(hists[t], spy, d, h, "excess") if sig else None
                    if r is None:
                        continue
                    for k, v in sig.items():
                        if k != "tripped":
                            rows[k].append((d, t, v, r))
                    gate[d][0 if sig["tripped"] else 1].append(r)
            ics = {k: _floored_ic(v) for k, v in rows.items()}
            for k in ("insider", "leg_sentiment", "leg_flow", "comp_no_risk", "comp_with_insider"):
                res["xs_ic"][f"h{h} {k}"] = _stats(list(ics.get(k, {}).values()))
            per_date = defaultdict(int)
            for d, *_ in rows["insider"]:
                per_date[d] += 1
            res["xs_ic"][f"h{h} insider breadth"] = {
                "dates": len(per_date), "mean_names": round(mean(per_date.values()), 1),
                "valid": len(per_date) >= _TRUST_MIN_PERIODS
                and mean(per_date.values()) >= _TRUST_MIN_BREADTH}
            a, b = ics.get("comp_with_insider", {}), ics.get("comp_no_risk", {})
            res["paired"][f"h{h}"] = _stats([a[d] - b[d] for d in sorted(set(a) & set(b))])
            spreads = [mean(x) - mean(y) for x, y in gate.values()
                       if len(x) >= MIN_TRIPPED and len(y) >= MIN_OTHERS]
            res["gate"][f"h{h}"] = {
                "spread": _stats(spreads), "median": round(median(spreads), 4) if spreads else None,
                "rate": round(sum(len(x) for x, _ in gate.values())
                              / sum(len(x) + len(y) for x, y in gate.values()), 3)}
        obs = [Observation(d, t, s) for (t, d), s in signals.items() if t in set(names)]
        res["corr"] = {k: cross_signal_xs_corr(obs, "insider", k)
                       for k in (*FUNDAMENTAL, "momentum")}
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    load_env()
    {"fetch": fetch, "fidelity": fidelity, "run": run}[sys.argv[1]](Path(sys.argv[2]))
