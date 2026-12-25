"""Build the point-in-time price universe and run its pre-registered test once.

    nice -n 19 uv run python -m shortlist.backtest.pit_run fetch|universe|check|run

Rules: `docs/audits/2026-12-24-pit-price-universe-prereg.md`. `check` computes no IC on this
universe. `run` refuses to start until each check passes, and refuses a second run.
One daily series is in memory at a time, because the server has 1.9 GB of RAM.
"""
from __future__ import annotations

import argparse
import json
import resource
import sqlite3
import subprocess
import sys
import zlib
from array import array
from bisect import bisect_right
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path
from statistics import mean
from typing import Any, Iterator, Optional

import httpx

from .. import scoring
from .._util import atomic_write_text, utc_today
from ..cache_paths import repo_cache
from ..config import load_config
from ..data.alpaca_bars import AlpacaData, AlpacaError
from ..data.bridge import snapshot_to_metrics
from ..data.sources import snapshot_from_closes_dated
from ..edgar.symbology import _raw_snapshot, cdx_snapshots
from . import pit_universe as pit
from .engine import observation_grid
from .metrics import aggregate_ic, spearman_ic
from .prices import PriceHistory, _add_months, parse_chart
from .universe import load_universe

MAX_RSS_MB = 400
MAX_COPY_AGE = 135
MIN_GROUP = 200
MAX_IC_DIFF = 0.01
_MONTHLY_BATCH = 75
SIGNALS = ("risk", "momentum")

# ticker: a date on which it still traded (`docs/audits/scripts/probe_alpaca_delisted.py`)
KNOWN = {
    "TWTR": "2022-10-20", "ATVI": "2023-10-02", "SIVB": "2023-03-06", "FRC": "2023-04-20",
    "SBNY": "2023-03-06", "BBBY": "2023-04-20", "RAD": "2023-10-02", "TUP": "2024-09-10",
    "SAVE": "2024-11-08", "BIG": "2024-09-05", "HTZ": "2020-05-20", "CHK": "2020-06-20",
    "JCP": "2020-05-10", "SHLD": "2018-10-10", "CELG": "2019-11-15", "RTN": "2020-04-01",
    "XLNX": "2022-02-10", "PXD": "2024-05-01", "SPLK": "2024-03-14", "HES": "2025-07-15",
    "WBA": "2025-08-25", "MON": "2018-06-05", "TWX": "2018-06-12", "YHOO": "2017-06-14",
}
FROZEN_END = date(2019, 9, 10)


def _iso(day: int) -> str:
    return date.fromordinal(day).isoformat()


def _rss_mb() -> float:
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024


def _guard_memory() -> None:
    if _rss_mb() > MAX_RSS_MB:
        raise SystemExit(f"stop: peak memory {_rss_mb():.0f} MB is above {MAX_RSS_MB} MB")


def grid(horizon: int) -> list[date]:
    return [t for t in observation_grid(pit.GRID_START, pit.LAST_EXIT_TARGET, horizon)
            if _add_months(t, horizon) <= pit.LAST_EXIT_TARGET]


# --- Store ------------------------------------------------------------------

_SCHEMA = """
create table if not exists bars(kind text, symbol text, asof text, body blob,
                                primary key(kind, symbol, asof)) without rowid;
create table if not exists mergers(symbol text, day int, primary key(symbol, day)) without rowid;
create table if not exists done(name text primary key, note text);
create table if not exists member(t int, cik int, symbol text, asof text, dv real, grp text,
                                  ended int, seg_last int, primary key(t, symbol)) without rowid;
create table if not exists tally(t int, name text, n int, primary key(t, name)) without rowid;
create table if not exists obs(t int, symbol text, grp text, ended int, risk real, momentum real,
                               vol real, leg_limit int, primary key(t, symbol)) without rowid;
create table if not exists window(h int, t int, symbol text, r0 real, r30 real, r100 real,
                                  stopped int, distress int, merger int, broken int,
                                  primary key(h, t, symbol)) without rowid;
"""


def open_store(cache: Path) -> sqlite3.Connection:
    cache.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(cache / "pit.sqlite", timeout=60)
    db.execute("pragma journal_mode=wal")        # a reader must not stop a long download
    db.executescript(_SCHEMA)
    return db


def pack(rows: list[tuple[int, float, float]]) -> bytes:
    n = len(rows)
    raw = array("i", [n, *(r[0] for r in rows)]).tobytes()
    return zlib.compress(raw + array("d", [x for r in rows for x in r[1:]]).tobytes(), 6)


def unpack(body: bytes) -> tuple[array, array, array]:
    raw = zlib.decompress(body)
    n = array("i", raw[:4])[0]
    days, vals = array("i", raw[4: 4 + 4 * n]), array("d", raw[4 + 4 * n:])
    return days, vals[0::2], vals[1::2]


def _read(db: sqlite3.Connection, kind: str, symbol: str, asof: str):
    row = db.execute("select body from bars where kind=? and symbol=? and asof=?",
                     (kind, symbol, asof)).fetchone()
    if row is None:
        raise SystemExit(f"stop: {kind} bars of {symbol} at {asof} were not fetched")
    return unpack(row[0])


def _day(bar: dict) -> int:
    return date.fromisoformat(bar["t"][:10]).toordinal()


def _save(db, kind: str, symbol: str, asof: str, bars: list[dict]) -> None:
    second = (lambda b: (b.get("vw") or 0.0) * b["v"]) if kind == "monthly" else (lambda b: b["v"])
    db.execute("insert or replace into bars values(?,?,?,?)",
               (kind, symbol, asof, pack([(_day(b), b["c"], second(b)) for b in bars])))


def daily(db, symbol: str, asof: str) -> pit.Series:
    return pit.drop_untraded(*_read(db, "daily", symbol, asof))


# --- Archived SEC copies ----------------------------------------------------

class Copies:
    """The used copies. `pairs` lists each (cik, symbol); `rows[i]` maps a pair to its title flag."""

    def __init__(self, cache: Path, failed: Optional[list[str]] = None):
        """`failed` fixes the copies that did not download, so a later stage uses the same set."""
        months = grid(1)
        self.failed: list[str] = list(failed or [])
        self.pairs: list[tuple[int, str]] = []
        self.ages: list[int] = []
        self.at: list[int] = []                    # grid index -> copy index
        self.days: list[str] = []
        self.rows: list[dict[int, bool]] = []
        ids: dict[tuple[int, str], int] = {}
        with httpx.Client(timeout=60, headers={"User-Agent": "research-probe"}) as web:
            # An index older than DATA_END omits copies that the last grid dates need.
            snaps = cdx_snapshots(cache_dir=str(cache), client=web,
                                  max_age_days=(utc_today() - pit.DATA_END).days)
            if not snaps:
                raise SystemExit("stop: the index of archived SEC files is not available")
            index: dict[str, int] = {}
            for t in months:
                for ts, d in reversed([s for s in snaps if s[1] <= t]):
                    if ts in index:
                        break
                    if ts in self.failed:
                        continue
                    raw = _raw_snapshot(ts, cache_dir=str(cache), client=web)
                    if not raw:
                        if failed is not None:
                            raise SystemExit(f"stop: the archived copy {ts} is gone from the cache")
                        self.failed.append(ts)
                        continue
                    index[ts] = len(self.rows)
                    self.rows.append(self._parse(raw, ids))
                    self.days.append(d.isoformat())
                    break
                else:
                    raise SystemExit(f"stop: no archived copy for {t}")
                self.at.append(index[ts])
                self.ages.append((t - d).days)
        self.first: dict[int, str] = {}
        self.last: dict[int, str] = {}
        for i, row in enumerate(self.rows):
            for p in row:
                self.first.setdefault(p, self.days[i])
                self.last[p] = self.days[i]
        self.wanted = sorted({p for row in self.rows for p, out in row.items() if not out})

    def _parse(self, raw: dict, ids: dict[tuple[int, str], int]) -> dict[int, bool]:
        out: dict[int, bool] = {}
        for r in raw.values():
            sym = pit.alpaca_symbol(r.get("ticker"))
            if sym is None:
                continue
            key = (int(r["cik_str"]), sym)
            if key not in ids:
                ids[key] = len(self.pairs)
                self.pairs.append(key)
            out.setdefault(ids[key], pit.title_excluded(r.get("title")))
        return out

    def asofs(self, p: int) -> list[str]:
        return list(dict.fromkeys((self.first[p], self.last[p])))


# --- Fetch ------------------------------------------------------------------

def _spy_days(db) -> tuple[array, array]:
    days, closes, _ = _read(db, "daily", "SPY", pit.DATA_END.isoformat())
    return days, closes


def monthly_dollar_volume(db, symbol: str, asof: str, spy_per_month: dict) -> array:
    """Mean daily dollar volume in the month before each grid date; 0.0 where rule 3 fails."""
    days, closes, dollars = _read(db, "monthly", symbol, asof)
    by_month = {}
    for d, c, v in zip(days, closes, dollars, strict=True):
        t = date.fromordinal(d)
        by_month[(t.year, t.month)] = (c, v / max(1, spy_per_month[(t.year, t.month)]))
    out = array("d")
    for t in grid(1):
        prev = _add_months(t, -1)
        c, dv = by_month.get((prev.year, prev.month), (0.0, 0.0))
        out.append(dv if c >= pit.MIN_PRICE and dv >= pit.MIN_DOLLAR_VOLUME else 0.0)
    return out


def _spy_per_month(spy_days) -> Counter:
    return Counter((d.year, d.month) for d in map(date.fromordinal, spy_days))


def liquid_dates(db, copies: Copies, p: int, spy_per_month) -> dict[str, array]:
    """{asof: dollar volume per grid date}, zero where the copy or the title rules the pair out."""
    sym = copies.pairs[p][1]
    out = {}
    for asof in copies.asofs(p):
        dv = monthly_dollar_volume(db, sym, asof, spy_per_month)
        for g, c in enumerate(copies.at):
            if copies.rows[c].get(p, True):
                dv[g] = 0.0
        out[asof] = dv
    return out


def fetch(db, copies: Copies, limit: Optional[int]) -> None:
    api = AlpacaData(per_minute=100)
    span = {"start": pit.DATA_START.isoformat(), "end": pit.DATA_END.isoformat()}
    end = pit.DATA_END.isoformat()

    def have(kind: str) -> set[tuple[str, str]]:
        return set(db.execute("select symbol, asof from bars where kind=?", (kind,)))

    def get_daily(symbol: str, asof: str) -> None:
        got = api.bars([symbol], timeframe="1Day", asof=asof, adjustment="all", **span)
        _save(db, "daily", symbol, asof, got.get(symbol, []))
        db.commit()

    seen = have("daily")
    base = [("SPY", end)] + [(pit.alpaca_symbol(s) or s, end) for s in load_universe("largecap")]
    for symbol, asof in base:
        if (symbol, asof) not in seen:
            get_daily(symbol, asof)
    if not db.execute("select 1 from done where name='mergers'").fetchone():
        for year in range(pit.DATA_START.year, pit.DATA_END.year + 1):
            db.executemany("insert or ignore into mergers values(?,?)", [
                (s.replace("-", ".").replace("/", "."), date.fromisoformat(d).toordinal())
                for s, d in api.mergers(f"{year}-01-01", f"{year}-12-31")])
        db.execute("insert into done values('mergers', '')")
        db.commit()

    wanted = copies.wanted if limit is None else copies.wanted[:: len(copies.wanted) // limit][:limit]
    groups: dict[str, set[str]] = defaultdict(set)
    seen = have("monthly")
    for p in wanted:
        for asof in copies.asofs(p):
            if (copies.pairs[p][1], asof) not in seen:
                groups[asof].add(copies.pairs[p][1])
    for asof in sorted(groups):
        todo = sorted(groups[asof])
        for i in range(0, len(todo), _MONTHLY_BATCH):
            part = todo[i: i + _MONTHLY_BATCH]
            got = api.bars(part, timeframe="1Month", asof=asof, adjustment="raw", **span)
            for s in part:
                _save(db, "monthly", s, asof, got.get(s, []))
            db.commit()
    print(f"monthly bars done; {api.requests} requests; peak {_rss_mb():.0f} MB", flush=True)

    per_month = _spy_per_month(_spy_days(db)[0])
    seen, need = have("daily"), []
    for p in wanted:
        sym = copies.pairs[p][1]
        liquid = any(any(dv) for dv in liquid_dates(db, copies, p, per_month).values())
        if liquid or sym in KNOWN:
            need += [(sym, a) for a in copies.asofs(p) if (sym, a) not in seen]
    need = sorted(set(need))
    print(f"daily series to fetch: {len(need)}", flush=True)
    for i, (sym, asof) in enumerate(need, 1):
        get_daily(sym, asof)
        if i % 500 == 0:
            print(f"  {i}; peak {_rss_mb():.0f} MB", flush=True)
            _guard_memory()
    if limit is None:
        db.execute("insert or replace into done values('fetch', ?)", (f"{api.requests} requests",))
        db.commit()
    print(f"fetch done; {api.requests} requests; peak {_rss_mb():.0f} MB")


# --- Universe ---------------------------------------------------------------

def build_universe(db, copies: Copies, limit: Optional[int]) -> None:
    spy_days, _ = _spy_days(db)
    per_month = _spy_per_month(spy_days)
    months = grid(1)
    starts = [spy_days[bisect_right(spy_days, t.toordinal()) - 1] for t in months]
    wanted = copies.wanted if limit is None else copies.wanted[:: len(copies.wanted) // limit][:limit]
    cands: list[list[tuple[pit.Candidate, str, int, int]]] = [[] for _ in months]
    tally: Counter = Counter()
    for p in wanted:
        cik, sym = copies.pairs[p]
        dvs = liquid_dates(db, copies, p, per_month)
        if not any(any(dv) for dv in dvs.values()):
            continue
        first, last = copies.first[p], copies.last[p]
        open_dates = [g for g in range(len(months)) if any(dv[g] for dv in dvs.values())]
        for asof in copies.asofs(p):
            s = daily(db, sym, asof)
            segs = pit.segments(s, spy_days)
            later = []
            for g in open_dates:
                if s.index_on(starts[g]) is None:
                    if asof == first != last:
                        later.append(g)              # the last-copy series serves this date
                    continue
                dv = dvs[asof][g]
                if not dv:
                    continue
                a, i, b = pit.segment_at(s, segs, starts[g])   # type: ignore[misc]
                enough, moves = pit.passes_history(s.closes[a: i + 1])
                if enough:
                    tally[g, "vol_tested"] += 1
                    tally[g, "vol_removed"] += not moves
                if moves:
                    # A quiet name can miss the last days, so "ended" needs a full gap after it.
                    ended = int(len(spy_days) - bisect_right(spy_days, s.days[b]) >= pit.GAP_DAYS)
                    cands[g].append((pit.Candidate(cik, sym, dv), asof, ended, s.days[b]))
            open_dates = later
            if not open_dates:
                break
    for g in range(len(months)):
        flags = copies.rows[copies.at[g]].values()
        tally[g, "copy_rows"], tally[g, "title_removed"] = len(flags), sum(flags)
    _guard_memory()
    if limit is not None:
        print(f"sample of {len(wanted)} pairs; peak {_rss_mb():.0f} MB")
        return
    db.execute("delete from member")
    db.execute("delete from tally")
    for g, t in enumerate(months):
        info = {(c.cik, c.symbol): (asof, ended, b) for c, asof, ended, b in cands[g]}
        for c, grp in pit.select_members(x[0] for x in cands[g]):
            asof, ended, b = info[c.cik, c.symbol]
            db.execute("insert into member values(?,?,?,?,?,?,?,?)",
                       (t.toordinal(), c.cik, c.symbol, asof, c.dollar_volume, grp, ended, b))
    db.executemany("insert into tally values(?,?,?)",
                   [(months[g].toordinal(), name, n) for (g, name), n in tally.items()])
    db.execute("delete from done where name='check'")
    db.execute("insert or replace into done values('universe', '')")
    db.commit()
    print(f"universe done; peak {_rss_mb():.0f} MB")


# --- Signals and returns ----------------------------------------------------

class Market:
    def __init__(self, days, closes):
        self.days = list(days)
        self.dates = [date.fromordinal(d) for d in days]
        self.closes = list(closes)
        self.history = PriceHistory("SPY", self.dates, self.closes)

    def start(self, t: date) -> int:
        return bisect_right(self.dates, t) - 1

    def end(self, t: date, horizon: int) -> int:
        i = self.history._nearest_trading_idx(_add_months(t, horizon), pit.EXIT_TOL_DAYS)
        if i is None:
            raise SystemExit(f"stop: no SPY exit day for {t} + {horizon} months")
        return i


def signals(config: dict, symbol: str, dates: list[date], closes: list[float],
            spy: Market, c: int) -> dict:
    snap = snapshot_from_closes_dated(symbol, dates, closes, spy.dates[: c + 1], spy.closes[: c + 1])
    m = snapshot_to_metrics(snap)
    t = config["thresholds"]
    legs = [scoring._norm(m.realized_vol, *t["realized_vol"]),
            scoring._norm(m.max_drawdown, *t["max_drawdown"])]
    return {"risk": scoring.risk_score(m, t),
            "momentum": scoring._subscores(m, config, "unknown")[0]["momentum"],
            "vol": m.realized_vol, "leg_limit": int(any(x in (0.0, 100.0) for x in legs))}


def _windows(s: pit.Series, seg: tuple[int, int, int], t: date, spy: Market,
             merger_days: list[int], horizons) -> Iterator[tuple[int, pit.Exit, list[float]]]:
    first, i0, last = seg
    c = spy.start(t)
    for h in horizons:
        e = spy.end(t, h)
        x = pit.find_exit(s, i0, last, spy.days[e], merger_days, first)
        spy_l = spy.closes[bisect_right(spy.days, x.day) - 1]
        yield h, x, [pit.excess_return(x, loss, spy.closes[c], spy_l, spy.closes[e])
                     for loss in pit.LOSSES]


def horizons_at(t: date) -> list[int]:
    return [h for h in pit.HORIZONS if t in set(grid(h))]


def build_observations(db, config: dict, limit: Optional[int]) -> None:
    spy = Market(*_spy_days(db))
    names = db.execute("select distinct symbol, asof from member order by symbol, asof").fetchall()
    if limit is not None:
        names = names[:: max(1, len(names) // limit)][:limit]
    use = {t: horizons_at(t) for t in grid(1)}
    db.execute("delete from obs")
    db.execute("delete from window")
    for sym, asof in names:
        s = daily(db, sym, asof)
        segs = pit.segments(s, spy.days)
        dates = [date.fromordinal(d) for d in s.days]
        gone = [d for (d,) in db.execute("select day from mergers where symbol=?", (sym,))]
        for tt, grp, ended in db.execute(
                "select t, grp, ended from member where symbol=? and asof=?", (sym, asof)).fetchall():
            t = date.fromordinal(tt)
            c = spy.start(t)
            seg = pit.segment_at(s, segs, spy.days[c])
            if seg is None:
                raise SystemExit(f"stop: {sym} has no bar on the start day of {t}")
            a, i, _ = seg
            v = signals(config, sym, dates[a: i + 1], list(s.closes[a: i + 1]), spy, c)
            db.execute("insert into obs values(?,?,?,?,?,?,?,?)",
                       (tt, sym, grp, ended, v["risk"], v["momentum"], v["vol"], v["leg_limit"]))
            for h, x, r in _windows(s, seg, t, spy, gone, use[t]):
                db.execute("insert into window values(?,?,?,?,?,?,?,?,?,?)",
                           (h, tt, sym, *r, int(x.stopped), int(x.distress), int(x.merger),
                            x.broken_day))
    db.commit()
    _guard_memory()


# --- Checks -----------------------------------------------------------------

def _source_ics(name_series: Iterator[tuple[str, pit.Series]], spy: Market,
                config: dict) -> dict[str, dict[date, float]]:
    rows: dict[tuple[str, date], list[tuple[float, float]]] = defaultdict(list)
    for sym, s in name_series:
        segs = pit.segments(s, spy.days)
        dates = [date.fromordinal(d) for d in s.days]
        for t in grid(1):
            c = spy.start(t)
            seg = pit.segment_at(s, segs, spy.days[c])
            if seg is None or seg[1] - seg[0] + 1 < pit.MIN_CLOSES:
                continue
            v = signals(config, sym, dates[seg[0]: seg[1] + 1],
                        list(s.closes[seg[0]: seg[1] + 1]), spy, c)
            for _, x, r in _windows(s, seg, t, spy, [], (1,)):
                for k in SIGNALS:
                    if v[k] is not None and x.broken_day is None:
                        rows[k, t].append((v[k], r[0]))
    out: dict[str, dict[date, float]] = {k: {} for k in SIGNALS}
    for (k, t), pairs in rows.items():
        ic = spearman_ic([p[0] for p in pairs], [p[1] for p in pairs])
        if ic is not None:
            out[k][t] = ic
    return out


def _yahoo_series(path: Path) -> pit.Series:
    dates, closes, _ = parse_chart(json.loads(path.read_text()))
    keep = [i for i, d in enumerate(dates) if d <= pit.DATA_END and closes[i] > 0]
    return pit.Series([dates[i].toordinal() for i in keep], [closes[i] for i in keep])


def check_instrument(db, config: dict, yahoo: Path, day: str) -> dict[str, float]:
    """Mean absolute h=1 IC difference per date, Alpaca against Yahoo, on the largecap names."""
    names = load_universe("largecap")

    def files(sym: str) -> Path:
        return yahoo / f"{sym}-fullhist-splits-{day}.json"

    absent = [s for s in ["SPY", *names] if not files(s).exists()]
    if absent:
        raise SystemExit(f"stop: no Yahoo file for {absent}")
    end = pit.DATA_END.isoformat()
    ours = _source_ics(((s, daily(db, pit.alpaca_symbol(s) or s, end)) for s in names),
                       Market(*_spy_days(db)), config)
    ys = _yahoo_series(files("SPY"))
    theirs = _source_ics(((s, _yahoo_series(files(s))) for s in names),
                         Market(ys.days, ys.closes), config)
    out = {}
    for k in SIGNALS:
        if set(ours[k]) != set(theirs[k]) or not ours[k]:
            raise SystemExit(f"stop: the {k} dates differ between the two sources")
        out[k] = mean(abs(ours[k][t] - theirs[k][t]) for t in ours[k])
    return out


def check_known(db, copies: Copies, spy_days) -> tuple[int, list[str]]:
    held: dict[str, list[int]] = defaultdict(list)
    for p in copies.wanted:                    # a later fund can reuse the symbol (SHLD)
        if copies.pairs[p][1] in KNOWN:
            held[copies.pairs[p][1]].append(p)
    failed = []
    c = spy_days[bisect_right(spy_days, pit.GRID_START.toordinal()) - 1]
    for sym, pairs in sorted(held.items()):
        day = date.fromisoformat(KNOWN[sym]).toordinal()
        good = False
        for p in pairs:
            reaches, long_enough = False, p not in copies.rows[copies.at[0]]
            for asof in copies.asofs(p):
                s = daily(db, sym, asof)
                segs = pit.segments(s, spy_days)
                reaches |= any(s.days[a] <= day <= s.days[b] for a, b in segs)
                seg = pit.segment_at(s, segs, c)
                long_enough |= seg is not None and seg[1] - seg[0] + 1 >= pit.MIN_CLOSES
            good |= reaches and long_enough
        if not good:
            failed.append(sym)
    return len(held), failed


def pairs_without_bars(db, copies: Copies) -> dict[int, tuple[int, int]]:
    """{year: (pairs with no monthly bar in that year, pairs in the copies used that year)}."""
    held: dict[int, set[int]] = defaultdict(set)
    for g, t in enumerate(grid(1)):
        held[t.year] |= {p for p, out in copies.rows[copies.at[g]].items() if not out}
    missing: Counter = Counter()
    for p in copies.wanted:
        years: set[int] = set()
        for asof in copies.asofs(p):
            days, _, dollars = _read(db, "monthly", copies.pairs[p][1], asof)
            years |= {date.fromordinal(d).year for d, v in zip(days, dollars, strict=True) if v > 0}
        missing.update(y for y in held if p in held[y] and y not in years)
    return {y: (missing[y], len(held[y])) for y in sorted(held)}


def check(db, copies: Copies, config: dict, yahoo: Path, yahoo_day: str) -> bool:
    spy_days, _ = _spy_days(db)
    ok = {}
    print(f"SPY: {len(spy_days)} days, {_iso(spy_days[0])} to {_iso(spy_days[-1])}")
    print(f"Copies: {len(copies.rows)} used; failed: {copies.failed or 'none'}; "
          f"{len(copies.pairs)} pairs, {len(copies.wanted)} pass the title filter at some date")

    diff = check_instrument(db, config, yahoo, yahoo_day)
    ok["1 instrument"] = all(d <= MAX_IC_DIFF for d in diff.values())
    print("1 instrument: mean |IC difference| " + ", ".join(f"{k} {v:.4f}" for k, v in diff.items()))

    sizes = {(t, g): n for t, g, n in db.execute("select t, grp, count(*) from member group by t, grp")}
    per = {g: [sizes.get((t.toordinal(), g), 0) for t in grid(1)] for g in ("large", "small")}
    ok["2 breadth"] = all(min(v) >= MIN_GROUP for v in per.values())
    print("2 breadth: " + "; ".join(f"{g} min {min(v)}, max {max(v)}" for g, v in per.items()))

    ok["3 archive age"] = max(copies.ages) <= MAX_COPY_AGE
    print(f"3 archive age: maximum {max(copies.ages)} days")

    n, failed = check_known(db, copies, spy_days)
    ok["4 known dead names"] = len(failed) <= 1
    print(f"4 known dead names: {n} of {len(KNOWN)} are in a used copy; failed: {failed or 'none'}")
    for y, (m, total) in pairs_without_bars(db, copies).items():
        print(f"    {y}: {m} of {total} pairs have no bars")

    lo, hi = date(2022, 1, 1).toordinal(), date(2022, 12, 31).toordinal()
    present = {s: db.execute("select count(*), min(ended), max(seg_last) from member where symbol=? "
                             "and t between ? and ?", (s, lo, hi)).fetchone()
               for s in ("SIVB", "TWTR", "ATVI")}
    ok["5 dead names present"] = all(n and ended for n, ended, _ in present.values())
    print("5 dead names present: " + "; ".join(
        f"{s} on {n} dates, last bar {_iso(b) if b else 'none'}" for s, (n, _, b) in present.items()))

    for name, passed in ok.items():
        print(f"{'PASS' if passed else 'FAIL'}  {name}")
    print("Universe size by date:")
    for i, t in enumerate(grid(1)):
        if t.month in (3, 9):
            tal = dict(db.execute("select name, n from tally where t=?", (t.toordinal(),)))
            print(f"    {t}: {per['large'][i] + per['small'][i]} names; title filter removed "
                  f"{tal['title_removed']} of {tal['copy_rows']} rows; 5% rule removed "
                  f"{tal.get('vol_removed', 0)} of {tal.get('vol_tested', 0)}")
    db.execute("delete from done where name='check'")
    if all(ok.values()):
        db.execute("insert into done values('check', '')")
    db.commit()
    return all(ok.values())


# --- The one run ------------------------------------------------------------

_VERSIONS = {"0%": "r0", "-30%": "r30", "-100%": "r100"}
_SPLIT = date(2019, 10, 1).toordinal()


def _rows(db, h: int, column: str, ret: str, where: str = "") -> dict[int, list[tuple[float, float]]]:
    out: dict[int, list[tuple[float, float]]] = defaultdict(list)
    for t, s, r in db.execute(
            f"select w.t, o.{column}, w.{ret} from window w join obs o on o.t=w.t and "
            f"o.symbol=w.symbol where w.h=? and w.broken is null and o.{column} is not null {where} "
            "order by w.t, w.symbol", (h,)):
        out[t].append((s, r))
    return out


def _ics(rows: dict[int, list[tuple[float, float]]]) -> dict[int, float]:
    out = {}
    for t, pairs in rows.items():
        ic = spearman_ic([p[0] for p in pairs], [p[1] for p in pairs])
        if ic is not None:
            out[t] = ic
    return out


def _stat(ics: list[float]) -> dict:
    a = aggregate_ic(ics)
    return {"mean": None, "t": None, "n": 0} if a is None else {
        "mean": a.mean, "t": a.t_stat, "hit": a.hit_rate, "n": a.n}


def judge(ic: dict, signal: str) -> str:
    """The pre-registered verdict from {(signal, group, version, h): stat}."""
    cells = [(g, v) for g in ("large", "small") for v in _VERSIONS]
    if all(ic[signal, g, v, 1]["mean"] > 0 and (ic[signal, g, v, 1]["t"] or 0) >= 2
           and ic[signal, g, v, 3]["mean"] > 0 for g, v in cells):
        return "pass"
    if all(ic[signal, g, "-30%", 1]["mean"] <= 0 for g in ("large", "small")):
        return "not supported"
    return "inconclusive"


def summarize(db) -> dict:
    ic: dict[tuple[str, str, str, int], dict] = {}
    out: dict[str, Any] = {"ic": [], "survivorship": [], "periods": [], "unclamped_vol": []}
    by_group = {"large": "and o.grp='large'", "small": "and o.grp='small'", "all": ""}
    for sig in SIGNALS:
        for g, where in by_group.items():
            for h in pit.HORIZONS:
                for v, col in _VERSIONS.items():
                    ics = _ics(_rows(db, h, sig, col, where))
                    st = _stat(list(ics.values()))
                    ic[sig, g, v, h] = st
                    out["ic"].append({"signal": sig, "group": g, "loss": v, "h": h, **st})
                    if h == 1 and v == "-30%":
                        live = _ics(_rows(db, h, sig, col, where + " and o.ended=0"))
                        out["survivorship"].append({
                            "signal": sig, "group": g, "survivors": _stat(list(live.values())),
                            "full_minus_survivors": _stat([ics[t] - live[t] for t in ics if t in live])})
                        for label, part in (("2017-09 to 2019-09", [x for t, x in ics.items() if t < _SPLIT]),
                                            ("from 2019-10", [x for t, x in ics.items() if t >= _SPLIT])):
                            out["periods"].append({"signal": sig, "group": g, "period": label, **_stat(part)})
    for g, where in by_group.items():
        for h in pit.HORIZONS:
            out["unclamped_vol"].append({"group": g, "h": h, **_stat(
                list(_ics(_rows(db, h, "vol", "r30", where)).values()))})
    out["verdict"] = {s: judge(ic, s) for s in SIGNALS}
    out["leg_limit_share"] = dict(db.execute("select grp, round(avg(leg_limit), 4) from obs group by grp"))
    # One stop appears in several windows, so count each (symbol, last bar) once.
    years: dict[str, dict[str, int]] = defaultdict(dict)
    names: dict[str, set[str]] = defaultdict(set)
    for t, sym in db.execute("select t, symbol from member"):
        names[_iso(t)[:4]].add(sym)
    for y, syms in names.items():
        years[y]["names"] = len(syms)
    exits: dict[tuple[str, int], tuple[int, int]] = {}
    for sym, last, d, m in db.execute(
            "select w.symbol, b.seg_last, w.distress, w.merger from window w join member b on b.t=w.t "
            "and b.symbol=w.symbol where w.stopped=1"):
        exits[sym, last] = (d, m)
    for (_, last), (d, m) in exits.items():
        row = years[_iso(last)[:4]]
        for name, hit in (("exits", 1), ("distress", d), ("merger", m)):
            row[name] = row.get(name, 0) + hit
    total: Counter = Counter()
    for t, name, n in db.execute("select t, name, n from tally"):
        years[_iso(t)[:4]][name] = years[_iso(t)[:4]].get(name, 0) + n
        total[name] += n
    out["removed_share"] = {"title_filter": total["title_removed"] / max(1, total["copy_rows"]),
                            "vol_rule": total["vol_removed"] / max(1, total["vol_tested"])}
    out["years"] = {y: years[y] for y in sorted(years)}
    out["removed_windows"] = [{"h": h, "t": _iso(t), "symbol": s, "broken": _iso(b)} for h, t, s, b in
                              db.execute("select h, t, symbol, broken from window where broken is not null "
                                         "order by h, t, symbol")]
    return out


def _refuse_after_run(db) -> None:
    if db.execute("select 1 from done where name='run'").fetchone():
        raise SystemExit("stop: the test already ran; the rules permit one run")


def _config_commit(path: str) -> str:
    def git(*args: str) -> str:
        return subprocess.run(["git", *args], capture_output=True, text=True, check=True).stdout.strip()
    if git("status", "--porcelain", "--", path):
        raise SystemExit(f"stop: {path} has uncommitted changes")
    return git("log", "-1", "--format=%h", "--", path)


def run(db, config: dict, config_path: str, out_path: Path) -> None:
    if not db.execute("select 1 from done where name='check'").fetchone():
        raise SystemExit("stop: the checks have not passed")
    row = db.execute("select note from done where name='run'").fetchone()
    if row is None:
        commit = _config_commit(config_path)
        build_observations(db, config, None)
        # Before any IC: a crash after this line may only repeat the summary of the same rows.
        db.execute("insert into done values('run', ?)", (commit,))
        db.commit()
    elif out_path.exists():
        _refuse_after_run(db)
    else:
        commit = row[0]
    result = {"config_commit": commit, **summarize(db)}
    atomic_write_text(out_path, json.dumps(result, indent=1))
    print(json.dumps(result["verdict"]), f"-> {out_path}; peak {_rss_mb():.0f} MB")


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(prog="pit_run", description=__doc__.splitlines()[0])  # type: ignore[union-attr]
    ap.add_argument("stage", choices=["fetch", "universe", "check", "sample", "run"])
    ap.add_argument("--limit", type=int, help="fetch, universe: a sample of this many pairs")
    ap.add_argument("--cache-dir", default=repo_cache("alpaca"))
    ap.add_argument("--symbology-dir", default=repo_cache("symbology"))
    ap.add_argument("--yahoo-dir", default=repo_cache("yahoo"))
    ap.add_argument("--yahoo-day", default="2026-12-24")
    ap.add_argument("--config", default="config.yaml")
    a = ap.parse_args(argv)
    cache = Path(a.cache_dir)
    db = open_store(cache)
    try:
        if a.stage in ("fetch", "universe", "check"):
            row = db.execute("select note from done where name='copies'").fetchone()
            copies = Copies(Path(a.symbology_dir), json.loads(row[0]) if row else None)
            if a.stage == "fetch" and a.limit is None and not row:
                db.execute("insert into done values('copies', ?)", (json.dumps(copies.failed),))
                db.commit()
            if a.stage == "fetch":
                fetch(db, copies, a.limit)
            elif a.stage == "universe":
                _refuse_after_run(db)
                build_universe(db, copies, a.limit)
            else:
                return 0 if check(db, copies, load_config(a.config), Path(a.yahoo_dir), a.yahoo_day) else 1
        elif a.stage == "sample":
            _refuse_after_run(db)
            build_observations(db, load_config(a.config), a.limit or 200)
            print(f"sample done, no result computed; peak {_rss_mb():.0f} MB")
            db.execute("delete from obs")
            db.execute("delete from window")
            db.commit()
        else:
            run(db, load_config(a.config), a.config, cache / "pit_result.json")
    except AlpacaError as e:
        raise SystemExit(f"stop: Alpaca: {e}") from None
    finally:
        db.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
