"""The registered statistic (`docs/audits/2026-12-15-hidden-forecast-prereg.md` → Statistic).

Per group: s and m are each regressed (levels) on an intercept, c, 1/P and, when at least
`MIN_GUIDED` names have a guidance range, gm and g; b is the Pearson correlation of the ranks
of the two residual vectors. The linear first stage removes a bias proportional to EPS
(through c) or a fixed dollar bias (through 1/P) exactly, which a rank control cannot. The
primary is the mean of b with a one-sided t over groups. Interim output is always "interim";
only `final=True` gives a verdict."""
from __future__ import annotations

import math
import statistics
from dataclasses import dataclass, field
from datetime import date
from typing import Optional

from . import rules
from .model import number
from .quarter import group_of, in_window

_VANISH = 1e-9


class NotFinal(Exception):
    """The final evaluation may not run yet."""


@dataclass
class Obs:
    ticker: str
    key: str
    group: str
    s: float
    m: float
    c: float
    gm: float
    g: int
    ip: float
    f: float
    r: float
    cons: float
    p: float
    est: Optional[float]
    mid: Optional[float]
    exhibit: Optional[bool]


@dataclass
class Group:
    group: str
    n: int
    b: float
    model: str
    guided: int


@dataclass
class ScoreReport:
    groups: list[Group] = field(default_factory=list)
    dropped_groups: list[str] = field(default_factory=list)
    drop_reasons: dict[str, str] = field(default_factory=dict)
    excluded: dict[str, int] = field(default_factory=dict)
    excluded_by_group: dict[str, dict[str, int]] = field(default_factory=dict)
    excluded_by_name: dict[str, dict[str, int]] = field(default_factory=dict)
    mean_b: Optional[float] = None
    t: Optional[float] = None
    t_crit: Optional[float] = None
    positive: int = 0
    positive_needed: int = 0
    firm_mean_b: Optional[float] = None
    secondary: dict = field(default_factory=dict)
    verdict: str = "interim"


def ranks(xs: list[float]) -> list[float]:
    """1-based ranks; ties get their average rank."""
    order = sorted(range(len(xs)), key=lambda i: xs[i])
    out = [0.0] * len(xs)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and xs[order[j + 1]] == xs[order[i]]:
            j += 1
        for k in range(i, j + 1):
            out[order[k]] = (i + j) / 2 + 1
        i = j + 1
    return out


def _solve(a: list[list[float]], y: list[float]) -> Optional[list[float]]:
    """Gaussian elimination with partial pivoting; None when the system is singular."""
    n = len(a)
    m = [row[:] + [v] for row, v in zip(a, y, strict=True)]
    for col in range(n):
        piv = max(range(col, n), key=lambda r: abs(m[r][col]))
        if abs(m[piv][col]) < 1e-12:
            return None
        m[col], m[piv] = m[piv], m[col]
        for r in range(n):
            if r != col:
                f = m[r][col] / m[col][col]
                m[r] = [x - f * z for x, z in zip(m[r], m[col], strict=True)]
    return [m[i][n] / m[i][i] for i in range(n)]


def ols(y: list[float], cols: list[list[float]]) -> Optional[list[float]]:
    """Coefficients of OLS of y on an intercept and `cols` (intercept first); None when
    singular. A constant column duplicates the intercept and is dropped by the caller."""
    x = [[1.0, *(c[i] for c in cols)] for i in range(len(y))]
    k = len(x[0])
    xtx = [[sum(r[i] * r[j] for r in x) for j in range(k)] for i in range(k)]
    xty = [sum(r[i] * v for r, v in zip(x, y, strict=True)) for i in range(k)]
    return _solve(xtx, xty)


def residuals(y: list[float], cols: list[list[float]]) -> Optional[list[float]]:
    cols = [c for c in cols if max(c) != min(c)]
    beta = ols(y, cols)
    if beta is None:
        return None
    return [v - beta[0] - sum(b * c[i] for b, c in zip(beta[1:], cols, strict=True))
            for i, v in enumerate(y)]


def _vanished(res: list[float], obs: list[Obs], name: str) -> bool:
    """True when the controls explain the variable exactly, so its residuals are rounding
    noise whose ranks would mean nothing."""
    scale = statistics.pstdev([getattr(o, name) for o in obs])
    return statistics.pstdev(res) <= _VANISH * scale


def _group_slope(obs: list[Obs]) -> tuple[Optional[float], str, int]:
    guided = sum(o.g for o in obs)
    controls = [[o.c for o in obs], [o.ip for o in obs]]
    model = "reduced"
    if guided >= rules.MIN_GUIDED:
        controls += [[o.gm for o in obs], [float(o.g) for o in obs]]
        model = "full"
    rs = residuals([o.s for o in obs], controls)
    rm = residuals([o.m for o in obs], controls)
    if rs is None or rm is None or _vanished(rs, obs, "s") or _vanished(rm, obs, "m"):
        return None, model, guided
    try:
        return statistics.correlation(ranks(rs), ranks(rm)), model, guided
    except statistics.StatisticsError:
        return None, model, guided


def _obs(rec: dict, st: dict) -> Optional[Obs]:
    t, key = rec["target"]["ticker"], rec["target"]["key"]
    f = number((rec.get("forecast") or {}).get("eps"))
    cons = number((rec.get("consensus") or {}).get("average"))
    p = number((rec.get("price") or {}).get("close"))
    r = number(st.get("reported_eps"))
    if None in (f, cons, p, r) or p <= 0:
        return None
    low = number((rec.get("forecast") or {}).get("guidance_low"))
    high = number((rec.get("forecast") or {}).get("guidance_high"))
    mid = (low + high) / 2 if low is not None and high is not None else None
    return Obs(t, key, group_of(key), (r - cons) / p, (f - cons) / p, cons / p,
               (mid - cons) / p if mid is not None else 0.0, int(mid is not None), 1 / p, f, r,
               cons, p,
               number(st.get("estimated_eps_at_report")), mid, st.get("exhibit_match"))


def _count(rep: ScoreReport, t: str, group: str, reason: str) -> None:
    rep.excluded[reason] = rep.excluded.get(reason, 0) + 1
    rep.excluded_by_group.setdefault(group, {}).setdefault(reason, 0)
    rep.excluded_by_group[group][reason] += 1
    rep.excluded_by_name.setdefault(t, {}).setdefault(reason, 0)
    rep.excluded_by_name[t][reason] += 1


def _collect(pairs: list, rep: ScoreReport, *, final: bool, today: date) -> list[Obs]:
    pending = [rec for rec, st in pairs if st is None and in_window(rec["target"]["key"])]
    if final:
        if today <= rules.FINAL_AFTER:
            raise NotFinal(f"the final evaluation runs after {rules.FINAL_AFTER}")
        if pending and today < rules.FINAL_BY:
            raise NotFinal(f"{len(pending)} records are pending; wait, or run on "
                           f"{rules.FINAL_BY} when pending records count as missing")
    first: dict[tuple[str, str], str] = {}
    for rec, _ in pairs:
        key = rec["target"]["key"]
        if in_window(key):
            k = (rec["target"]["ticker"], group_of(key))
            first[k] = min(first.get(k, key), key)
    obs: list[Obs] = []
    for rec, st in pairs:
        key = rec["target"]["key"]
        if not in_window(key):
            continue
        t, group = rec["target"]["ticker"], group_of(key)
        if first[(t, group)] != key:
            _count(rep, t, group, "duplicate")
            continue
        if st is None:
            if final:
                _count(rep, t, group, "missing")
            continue
        if st.get("status") != "scored":
            _count(rep, t, group, str(st.get("status")))
            continue
        o = _obs(rec, st)
        if o is None:
            _count(rep, t, group, "missing")
            continue
        obs.append(o)
    return obs


def _by_group(obs: list[Obs]) -> dict[str, list[Obs]]:
    out: dict[str, list[Obs]] = {}
    for o in obs:
        out.setdefault(o.group, []).append(o)
    return dict(sorted(out.items()))


def _mean_slope(groups: dict[str, list[Obs]]) -> Optional[float]:
    bs = [b for g in groups.values() if (b := _group_slope(g)[0]) is not None]
    return statistics.mean(bs) if bs else None


def _demeaned(groups: dict[str, list[Obs]]) -> dict[str, list[Obs]]:
    by_name: dict[str, list[Obs]] = {}
    for g in groups.values():
        for o in g:
            by_name.setdefault(o.ticker, []).append(o)
    means = {t: tuple(statistics.mean(getattr(o, a) for o in os_)
                      for a in ("s", "m", "c", "gm", "ip"))
             for t, os_ in by_name.items() if len(os_) >= rules.MIN_FIRM_GROUPS}
    out: dict[str, list[Obs]] = {}
    for name, g in groups.items():
        rows = []
        for o in g:
            if o.ticker in means:
                ms, mm, mc, mg, mi = means[o.ticker]
                rows.append(Obs(o.ticker, o.key, o.group, o.s - ms, o.m - mm, o.c - mc,
                                o.gm - mg, o.g, o.ip - mi, o.f, o.r, o.cons, o.p, o.est, o.mid,
                                o.exhibit))
        if len(rows) >= rules.MIN_GROUP:
            out[name] = rows
    return out


def _sign_p(k: int, n: int) -> Optional[float]:
    """One-sided binomial p of at least k successes in n fair trials."""
    if n == 0:
        return None
    return sum(math.comb(n, i) for i in range(k, n + 1)) / 2 ** n


def _secondary(groups: dict[str, list[Obs]], scale_flags: int) -> dict:
    def median_gain(g: list[Obs], bench) -> Optional[float]:
        vals = [(abs(o.f - o.r) - abs(b - o.r)) / o.p for o in g if (b := bench(o)) is not None]
        return statistics.median(vals) if vals else None

    gains = {k: median_gain(g, lambda o: o.cons) for k, g in groups.items()}
    guide = {k: median_gain(g, lambda o: o.mid) for k, g in groups.items()}
    est_groups = {k: [Obs(o.ticker, o.key, o.group, (o.r - o.est) / o.p, (o.f - o.est) / o.p,
                          o.est / o.p, o.gm, o.g, o.ip, o.f, o.r, o.est, o.p, o.est, o.mid,
                          o.exhibit)
                      for o in g if o.est is not None] for k, g in groups.items()}
    exhibit = {k: [o for o in g if o.exhibit] for k, g in groups.items()}
    every = [o for g in groups.values() for o in g]
    signed = [v for v in gains.values() if v is not None and v != 0]
    better = sum(1 for v in signed if v < 0)
    return {
        "scale_flag_count": scale_flags,
        "sign_test_p_vs_consensus": _sign_p(better, len(signed)),
        "median_gain_vs_consensus": gains,
        "groups_better_than_consensus": sum(1 for v in gains.values() if v is not None and v < 0),
        "median_gain_vs_guidance": guide,
        "mean_b_vs_estimate_at_report": _mean_slope(
            {k: g for k, g in est_groups.items() if len(g) >= rules.MIN_GROUP}),
        "share_within_1pct_of_consensus": (
            sum(1 for o in every if o.cons and abs(o.f / o.cons - 1) <= 0.01) / len(every)
            if every else None),
        "mean_b_exhibit_subset": _mean_slope(
            {k: g for k, g in exhibit.items() if len(g) >= rules.MIN_GROUP}),
    }


def score(pairs: list, *, final: bool, today: date, unreadable: int = 0) -> ScoreReport:
    """`pairs`: (forecast record, settlement record or None); `unreadable`: stored files that
    did not parse. Raises NotFinal when a final evaluation is asked for too early, or while
    any stored file is unreadable."""
    if final and unreadable:
        raise NotFinal(f"{unreadable} stored files are unreadable; repair them first")
    rep = ScoreReport()
    groups = _by_group(_collect(pairs, rep, final=final, today=today))
    used = {}
    for name, g in groups.items():
        if len(g) < rules.MIN_GROUP:
            rep.dropped_groups.append(name)
            rep.drop_reasons[name] = f"fewer than {rules.MIN_GROUP}"
            continue
        b, model, guided = _group_slope(g)
        if b is None:
            rep.dropped_groups.append(name)
            rep.drop_reasons[name] = "singular fit"
            continue
        rep.groups.append(Group(name, len(g), b, model, guided))
        used[name] = g
    bs = [gr.b for gr in rep.groups]
    if bs:
        rep.mean_b = statistics.mean(bs)
        rep.positive = sum(1 for b in bs if b > 0)
        rep.positive_needed = math.ceil(2 * len(bs) / 3)
    if len(bs) >= 2:
        sd = statistics.stdev(bs)
        rep.t = rep.mean_b / (sd / math.sqrt(len(bs))) if sd > 0 else math.inf
        rep.t_crit = rules.T_CRIT_ONE_SIDED_05.get(len(bs) - 1)
    rep.firm_mean_b = _mean_slope(_demeaned(used))
    rep.secondary = _secondary(used, sum(1 for _, st in pairs if st and st.get("scale_flag")))
    if not final:
        rep.verdict = "interim"
    elif len(bs) < rules.MIN_GROUPS or rep.t_crit is None:
        rep.verdict = "not_enough_data"
    elif rep.mean_b > 0 and rep.t > rep.t_crit and rep.positive >= rep.positive_needed:
        rep.verdict = ("pass" if rep.firm_mean_b is not None and rep.firm_mean_b > 0
                       else "inconclusive")
    else:
        rep.verdict = "fail"
    return rep
