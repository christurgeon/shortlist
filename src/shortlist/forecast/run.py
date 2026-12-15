"""One nightly pass over the panel: at most one forecast per ready target, inside the quota.

Free work comes first (target, price, input); the Alpha Vantage consensus request comes only
for a name whose input is ready, and the model call only after consensus is frozen. A quota or
reserve refusal ends the pass: a short day delays forecasts and never breaks one."""
from __future__ import annotations

import hashlib
import os
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timedelta
from typing import Any, Callable, Optional

from .. import alphavantage as av
from ..env import redact_secrets
from . import rules, store
from .model import number
from .prices import band_for, last_close_before
from .quarter import in_window, quarter_key

_DEFAULTS = {"enabled": False, "output_root": "~/.local/share/shortlist/forecasts",
             "max_forecasts_per_run": 10, "max_av_calls_per_run": None,
             "timeout_s": 300, "deadline_s": 3000}
_DEADLINE_MARGIN_S = 60
_STOP_STATUSES = (av.QUOTA, av.NO_KEY, av.DENIED)
READY_ALARM_DAYS = 21
ERROR_ALARM_RUNS = 3
STATE_FILE = "last_run.json"


def config_block(config: Optional[dict]) -> dict:
    raw = (config or {}).get("forecast")
    cfg = {**_DEFAULTS, **(raw if isinstance(raw, dict) else {})}
    cfg["output_root"] = os.path.expanduser(str(cfg["output_root"]))
    return cfg


@dataclass
class RunReport:
    forecasts: list[str] = field(default_factory=list)
    ready: list[str] = field(default_factory=list)
    skipped: dict[str, str] = field(default_factory=dict)
    errors: dict[str, str] = field(default_factory=dict)
    av_calls: int = 0
    cost_usd: float = 0.0
    stop: str = ""

    def summary(self) -> str:
        text = (f"forecast: {len(self.forecasts)} made, {len(self.ready)} ready, "
                f"{len(self.errors)} errors, {self.av_calls} AV requests, ${self.cost_usd:.2f}")
        return text + (f"; stopped: {self.stop}" if self.stop else "")


def _consensus_row(rows: list[dict], key: str) -> Optional[dict]:
    for r in rows:
        try:
            d = date.fromisoformat(str(r.get("date"))[:10])
        except ValueError:
            continue
        if r.get("horizon") == "fiscal quarter" and quarter_key(d) == key:
            return r
    return None


def _consensus(row: dict, now: datetime) -> dict:
    f = number
    return {"average": f(row.get("eps_estimate_average")),
            "avg_7d": f(row.get("eps_estimate_average_7_days_ago")),
            "avg_30d": f(row.get("eps_estimate_average_30_days_ago")),
            "analysts": f(row.get("eps_estimate_analyst_count")),
            "revisions_up_30d": f(row.get("eps_estimate_revision_up_trailing_30_days")),
            "revisions_down_30d": f(row.get("eps_estimate_revision_down_trailing_30_days")),
            "row_date": str(row.get("date")), "fetched": now.isoformat()}


def _ordered(panel: tuple[str, ...], root: str) -> list[str]:
    return sorted(panel, key=lambda t: store.last_attempt(root, t))


def _budget_stop(client: Any, now: datetime) -> str:
    budget = getattr(client, "budget", None)
    left = budget.remaining(now) if budget is not None else None
    if left is not None and left <= int(getattr(budget, "reserve", 0) or 0):
        return "Alpha Vantage budget down to the /deep reserve"
    return ""


def run_once(config: dict, *, today: date, now: datetime, panel: tuple[str, ...], client: Any,
             index: Any, target_fn: Callable, prices: Callable, text: Callable,
             model_fn: Callable, clock: Callable[[], float], code_sha: str,
             run: Any = None) -> RunReport:
    cfg = config_block(config)
    root = cfg["output_root"]
    rep = RunReport()
    start = clock()
    cap_f = int(cfg["max_forecasts_per_run"] or 0) or None
    cap_av = int(cfg["max_av_calls_per_run"] or 0) or None
    for t in _ordered(panel, root):
        if clock() - start > float(cfg["deadline_s"]) - float(cfg["timeout_s"]) - _DEADLINE_MARGIN_S:
            rep.stop = "deadline"
            break
        target, why = target_fn(t, today, index)
        if target is None:
            rep.skipped[t] = why
            continue
        if not in_window(target.key):
            rep.skipped[t] = f"{target.key} is outside the registered window"
            continue
        if store.has(root, t, target.key):
            rep.skipped[t] = "stored"
            continue
        if int((store.attempts(root, t).get(target.key) or {}).get("count", 0)) >= rules.MAX_ATTEMPTS:
            rep.skipped[t] = f"gave up after {rules.MAX_ATTEMPTS} failed attempts"
            continue
        rep.ready.append(t)
        if cap_f is not None and len(rep.forecasts) >= cap_f:
            rep.stop = "max_forecasts_per_run"
            break
        if cap_av is not None and rep.av_calls >= cap_av:
            rep.stop = "max_av_calls_per_run"
            break
        if stop := _budget_stop(client, now):
            rep.stop = stop
            break
        _, stop = _one(target, cfg, rep, today=today, now=now, client=client, prices=prices,
                          text=text, model_fn=model_fn, code_sha=code_sha, run=run)
        if stop:
            rep.stop = stop
            break
    return rep


def _one(target: Any, cfg: dict, rep: RunReport, *, today: date, now: datetime, client: Any,
         prices: Callable, text: Callable, model_fn: Callable, code_sha: str,
         run: Any) -> tuple[bool, str]:
    """(made, stop reason). Records the attempt; never raises."""
    t, root = target.ticker, cfg["output_root"]

    def fail(why: str, *, error: bool) -> tuple[bool, str]:
        (rep.errors if error else rep.skipped)[t] = why
        store.note_attempt(root, t, target.key, now, ok=False)
        return False, ""

    try:
        quotes = prices(t, today - timedelta(days=rules.SPLIT_LOOKBACK_DAYS + 35), today)
    except Exception:  # noqa: BLE001 — a price failure is a skip reason
        quotes = None
    last = last_close_before(quotes, today) if quotes else None
    band, why = band_for(quotes, today) if quotes else (None, "no price")
    if last is None or band is None:
        rep.skipped[t] = why or "no price"
        return False, ""
    try:
        body, removed, accessions = text(target, band)
    except Exception as e:  # noqa: BLE001 — a filing failure is an attempt that failed
        return fail(redact_secrets(f"input failed: {type(e).__name__}: {e}")[:300], error=True)
    if body is None:
        return fail("no MD&A text", error=True)
    res = client.earnings_estimates(t)
    rep.av_calls += 1
    if res.status in _STOP_STATUSES:
        rep.skipped[t] = f"consensus not fetched: {res.status}"
        return False, f"{res.status}: {res.detail}"[:200]
    row = _consensus_row(res.rows, target.key) if res.status == av.OK else None
    consensus = _consensus(row, now) if row else None
    if not consensus or consensus["average"] is None:
        rep.skipped[t] = f"no consensus row for {target.key} ({res.status})"
        return False, ""
    fc, why = model_fn(target, body, run=run, timeout_s=float(cfg["timeout_s"]))
    if fc is None:
        return fail(why, error=True)
    rep.cost_usd += fc.cost_usd or 0.0
    record = {
        "schema": rules.SCHEMA,
        "target": {"ticker": t, "key": target.key, "last_key": target.last_key},
        "forecast": asdict(fc), "consensus": consensus,
        "price": {"close": last[1], "date": last[0].isoformat()},
        "made_at": now.isoformat(), "accessions": accessions, "removed": removed,
        "input_sha": _sha(body), "prompt_sha": fc.prompt_sha, "code_sha": code_sha,
    }
    try:
        store.write_new(store.forecast_path(root, t, target.key), record)
    except FileExistsError:
        rep.skipped[t] = "stored"
        return False, ""
    store.note_attempt(root, t, target.key, now, ok=True)
    rep.forecasts.append(t)
    return True, ""


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def update_health(state: dict, rep: RunReport, now: datetime) -> tuple[dict, bool]:
    """(new state, alarm). Alarm when a target stayed ready with no forecast for
    READY_ALARM_DAYS, or when ERROR_ALARM_RUNS runs in a row had errors and no forecast.
    Quiet stretches with nothing ready are normal and never alarm."""
    s = dict(state)
    if rep.forecasts:
        s["last_forecast"] = now.isoformat()
        s.pop("ready_since", None)
    elif rep.ready:
        s.setdefault("ready_since", now.isoformat())
    else:
        s.pop("ready_since", None)
    s["error_runs"] = int(s.get("error_runs", 0)) + 1 if rep.errors and not rep.forecasts else 0
    since = s.get("ready_since")
    stale = bool(since) and now - datetime.fromisoformat(since) >= timedelta(days=READY_ALARM_DAYS)
    return s, stale or s["error_runs"] >= ERROR_ALARM_RUNS
