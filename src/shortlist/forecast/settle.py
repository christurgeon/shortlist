"""Settlement: the reported EPS for each due forecast, written once to a sibling file.

The EARNINGS rows come from the shared SUE cache (`backtest/earnings_history.py`), refreshed
only when it lacks the quarter and is older than `REFRESH_AFTER_DAYS`, so one request serves
both. Exclusions use vendor and price data only, never the forecast."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any, Callable, Optional

from ..backtest import earnings_history as eh
from ..research.guidance_text import figures
from . import rules, store
from .model import number
from .prices import close_on
from .quarter import month_end, quarter_key
from .run import config_block

DEFAULT_CACHE_DIR = eh.DEFAULT_CACHE_DIR


@dataclass
class SettleReport:
    scored: int = 0
    excluded: dict[str, int] = field(default_factory=dict)
    pending: int = 0
    av_calls: int = 0
    stop: str = ""

    def summary(self) -> str:
        ex = ", ".join(f"{k} {v}" for k, v in sorted(self.excluded.items())) or "none"
        text = (f"settle: {self.scored} scored, excluded: {ex}, {self.pending} pending, "
                f"{self.av_calls} AV requests")
        return text + (f"; stopped: {self.stop}" if self.stop else "")


def _day(v: Any) -> Optional[date]:
    try:
        return date.fromisoformat(str(v)[:10])
    except ValueError:
        return None


def _row(rows: Optional[list], key: str) -> Optional[dict]:
    for r in rows or []:
        end = _day(r.get("fiscalDateEnding"))
        if end and quarter_key(end) == key and number(r.get("reportedEPS")) is not None:
            return r
    return None


def settle_once(config: dict, *, today: date, now: datetime, client: Any, prices: Callable,
                cache_dir: str = DEFAULT_CACHE_DIR,
                exhibit: Optional[Callable[[str, str, date], str]] = None) -> SettleReport:
    """`exhibit(ticker, key, reported_date)` returns the earnings release text for the
    secondary exhibit check, or ""; it never blocks settlement."""
    root = config_block(config)["output_root"]
    rep = SettleReport()
    for rec, settled in list(store.records(root)):
        if settled is not None:
            continue
        t, key = rec["target"]["ticker"], rec["target"]["key"]
        end = month_end(key)
        if today < end + timedelta(days=rules.SETTLE_DUE_DAYS):
            rep.pending += 1
            continue
        row = _row(eh.cached_rows(t, cache_dir), key)
        age = eh.age_days(t, cache_dir)
        if row is None and not rep.stop and (age is None or age > rules.REFRESH_AFTER_DAYS):
            res = eh.refresh(t, cache_dir, client)
            rep.av_calls += 1
            if res.status in eh.STOP_STATUSES:
                rep.stop = f"{res.status}: {res.detail}"[:200]
            row = _row(eh.cached_rows(t, cache_dir), key)
        give_up = today > end + timedelta(days=rules.SETTLE_GIVE_UP_DAYS)
        if row is None:
            if give_up:
                _write(root, t, key, rep, {"status": "missing", "reason": "no reported row"}, now)
            else:
                rep.pending += 1
            continue
        result = _judge(rec, row, t, prices)
        if result is None:
            if give_up:
                _write(root, t, key, rep, {"status": "missing", "reason": "no price"}, now)
            else:
                rep.pending += 1
            continue
        if exhibit is not None:
            result["exhibit_match"] = _exhibit_match(exhibit, t, key, row)
        _write(root, t, key, rep, result, now)
    return rep


def _judge(rec: dict, row: dict, t: str, prices: Callable) -> Optional[dict]:
    """The settlement fields, or None when the price check cannot run yet."""
    reported = number(row.get("reportedEPS"))
    estimated = number(row.get("estimatedEPS"))
    reported_on = _day(row.get("reportedDate"))
    consensus = number((rec.get("consensus") or {}).get("average"))
    p_day = _day((rec.get("price") or {}).get("date"))
    p = number((rec.get("price") or {}).get("close"))
    made = datetime.fromisoformat(rec["made_at"]).date()
    try:
        later = close_on(prices(t, p_day, p_day + timedelta(days=5)), p_day) if p_day else None
    except Exception:  # noqa: BLE001 — a price failure means "try again later"
        return None
    if later is None:
        return None
    out = {"reported_eps": reported, "reported_date": str(row.get("reportedDate")),
           "estimated_eps_at_report": estimated, "close_at_settlement": later,
           "scale_flag": bool(estimated is not None and consensus
                              and abs(estimated / consensus - 1) > rules.SCALE_REPORT),
           "exhibit_match": None}
    if reported_on is None or consensus is None or p is None:
        out["status"] = "missing"
    elif (reported_on - made).days < rules.MIN_LEAD_DAYS:
        out["status"] = "lead"
    elif abs(p / later - 1) > rules.SPLIT_TOLERANCE:
        out["status"] = "split"
    else:
        out["status"] = "scored"
    return out


def _exhibit_match(exhibit: Callable, t: str, key: str, row: dict) -> Optional[bool]:
    try:
        text = exhibit(t, key, _day(row.get("reportedDate")))
    except Exception:  # noqa: BLE001 — a secondary check never blocks settlement
        return None
    reported = number(row.get("reportedEPS"))
    if not text or reported is None:
        return None
    found = {round(abs(x.value), 2) for x in figures(text) if x.scale == 1.0 and x.kind in ("$", "")}
    return any(abs(v - abs(reported)) <= 0.0101 for v in found)


def _write(root: str, t: str, key: str, rep: SettleReport, result: dict, now: datetime) -> None:
    result = {**result, "settled_at": now.isoformat()}
    try:
        store.write_new(store.settlement_path(root, t, key), result)
    except FileExistsError:
        return
    if result["status"] == "scored":
        rep.scored += 1
    else:
        rep.excluded[result["status"]] = rep.excluded.get(result["status"], 0) + 1
