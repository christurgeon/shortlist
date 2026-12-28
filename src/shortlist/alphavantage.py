"""Alpha Vantage client for the `/deep` consensus and transcript sections.

The free key allows 25 requests a day for the whole account, and the bot and the CLI are
separate processes, so the request budget lives in a file (`budget_path`) under a lock. A request
is spent only on a cache miss (`cache.py`, provider "alphavantage"). Every failure comes back
as a status, never an exception, and is recorded in `source_health`.

Alpha Vantage answers most failures with HTTP 200: a quota or premium notice is a JSON body
with an "Information", "Note" or "Error Message" key, an unknown symbol is `{}`, and a quarter
with no call is `"transcript": []`. Nothing but a valid, non-empty body is cached.
"""
from __future__ import annotations

import contextlib
import fcntl
import json
import os
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Optional

from . import source_health
from ._util import run_with_deadline
from .cache_paths import home_cache
from .env import redact_secrets

URL = "https://www.alphavantage.co/query"
SOURCE = "alphavantage"
MAX_DEADLINE_S = 45.0

# THROTTLED is the per-second burst notice; RATE is the per-minute limit notice. Neither
# leaves the client: a caller sees OK after the retry, or QUOTA.
OK, EMPTY, NO_KEY, THROTTLED, RATE = "ok", "empty", "no_key", "throttled", "rate"
QUOTA, DENIED, SCHEMA, ERROR = (source_health.QUOTA, source_health.DENIED,
                                source_health.SCHEMA, source_health.ERROR)

_DEFAULTS = {"enabled": False, "daily_budget": 25, "min_interval_s": 1.2,
             "rate_retry_s": 60, "quota_retry_s": 3600, "timeout": 20, "reserve_for_deep": 10,
             "budget_path": home_cache("alphavantage_budget.json"),
             "health_path": source_health.DEFAULT_PATH}

_MESSAGE_KEYS = ("Information", "Note", "Error Message")
_lock = threading.Lock()


def config_block(config: Optional[dict]) -> dict:
    """The block with defaults; paths are user-expanded so every checkout can share them."""
    raw = (config or {}).get("alphavantage")
    cfg = {**_DEFAULTS, **(raw if isinstance(raw, dict) else {})}
    for k in ("budget_path", "health_path"):
        cfg[k] = os.path.expanduser(str(cfg[k]))
    return cfg


def background_reserve(cfg: dict) -> int:
    """The requests a background job leaves for `/deep` each UTC day; 0 with no daily cap."""
    return int(cfg.get("reserve_for_deep") or 0) if cfg.get("daily_budget") else 0


@dataclass
class Result:
    """`rows` is the validated list (estimate rows or transcript turns) when `status` is OK."""
    status: str
    rows: Optional[list] = None
    detail: str = ""
    from_cache: bool = False


class _Refused(Exception):
    def __init__(self, status: str, detail: str = ""):
        super().__init__(detail)
        self.status, self.detail = status, detail


def classify_message(body: dict) -> Optional[tuple[str, str]]:
    """(status, text) for a vendor notice body, else None. The burst notice also quotes the
    daily limit and the quota notice also says "premium", so the tests run in this order.
    A limit notice that names no period reads as the daily one."""
    for k in _MESSAGE_KEYS:
        if k in body:
            text = str(body[k])
            low = text.lower()
            if "per second" in low or "spreading out" in low:
                return THROTTLED, text
            if "per minute" in low:
                return RATE, text
            if "rate limit" in low or "requests per" in low or "per day" in low:
                return QUOTA, text
            if "premium" in low or "apikey" in low or "api key" in low:
                return DENIED, text
            # "Invalid API call" also answers a bad symbol, so one alone must not alert.
            return ERROR, text
    return None


def _rows(body: Any, list_key: str, required: tuple[str, ...]) -> list:
    """The validated list under `list_key`. Raises _Refused(EMPTY | SCHEMA)."""
    if body == {} or body == []:
        raise _Refused(EMPTY, "empty body")
    if not isinstance(body, dict) or not isinstance(body.get(list_key), list):
        keys = sorted(body)[:6] if isinstance(body, dict) else type(body).__name__
        raise _Refused(SCHEMA, f"no '{list_key}' list (keys: {keys})")
    rows = body[list_key]
    if not rows:
        raise _Refused(EMPTY, f"'{list_key}' is empty")
    bad = [k for k in required if not all(isinstance(r, dict) and k in r for r in rows)]
    if bad:
        raise _Refused(SCHEMA, f"'{list_key}' rows lack {bad}")
    return rows


ESTIMATE_FIELDS = ("date", "horizon", "eps_estimate_average", "eps_estimate_analyst_count",
                   "eps_estimate_average_30_days_ago", "eps_estimate_average_90_days_ago",
                   "eps_estimate_revision_up_trailing_30_days",
                   "eps_estimate_revision_down_trailing_30_days")
TRANSCRIPT_FIELDS = ("speaker", "title", "content")
EARNINGS_FIELDS = ("fiscalDateEnding", "reportedDate", "reportedEPS", "estimatedEPS",
                   "surprisePercentage")


class DailyBudget:
    """The shared request state in a JSON file, under a lock across processes: a per-UTC-day
    count capped at `limit` (None or 0: no cap), spacing of `min_interval_s` between requests,
    and a vendor back-off. A back-off is not per day, because the vendor's day is not the UTC
    day. When it ends, one request goes out as a probe and holds the back-off for one more
    interval until `clear_back_off` or `back_off` settles it. A probe that gets no vendor
    answer is released by `end_probe`, so the next request probes again."""

    def __init__(self, path: str, limit: Optional[int], *, min_interval_s: float,
                 quota_retry_s: float = 3600, reserve: int = 0,
                 clock: Callable[[], float] = time.time,
                 sleep: Callable[[float], None] = time.sleep):
        self.path, self.limit = Path(path), int(limit) if limit else None
        self.reserve = int(reserve)
        self.min_interval_s, self.quota_retry_s = float(min_interval_s), float(quota_retry_s)
        self.clock, self.sleep = clock, sleep
        # The probe this thread holds, if any; `end_probe` releases only its own probe.
        self._local = threading.local()

    def _upgrade(self, s: dict) -> None:
        """An older file marks the vendor limit as `exhausted` for the rest of the UTC day.
        Read it as a back-off that started at its last request."""
        if s.pop("exhausted", False) and "backoff_until" not in s:
            s["backoff_until"] = float(s.get("last") or 0) + self.quota_retry_s
            s["backoff_s"] = self.quota_retry_s

    @contextlib.contextmanager
    def _state(self, now: datetime):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        day = now.date().isoformat()
        with _lock, open(self.path, "a+", encoding="utf-8") as fh:
            fcntl.flock(fh, fcntl.LOCK_EX)
            try:
                fh.seek(0)
                try:
                    s = json.loads(fh.read() or "{}")
                except json.JSONDecodeError:
                    s = {}
                if not isinstance(s, dict):
                    s = {}
                self._upgrade(s)
                # A request that started before midnight must not reset a newer day.
                if str(s.get("day") or "") < day:
                    s = {"day": day, "used": 0, "empty": {},
                         **{k: s[k] for k in ("last", "backoff_until", "backoff_s", "probe_until")
                            if k in s}}
                yield s
                fh.seek(0)
                fh.truncate()
                fh.write(json.dumps(s))
                # Flush before the unlock, or another process reads the truncated file.
                fh.flush()
                os.fsync(fh.fileno())
            finally:
                fcntl.flock(fh, fcntl.LOCK_UN)

    def acquire(self, now: datetime, *, reserve: Optional[int] = None) -> Optional[str]:
        """None when a request may go out (counted and spaced), else the reason it may not.
        `reserve` (default: the instance's) is the part of the daily cap this caller leaves
        for others; it is checked under the lock, so a concurrent caller cannot take it."""
        reserve = self.reserve if reserve is None else int(reserve)
        with self._state(now) as s:
            used = int(s.get("used") or 0)
            if self.limit is not None and used >= self.limit:
                return f"local daily budget of {self.limit} used"
            if self.limit is not None and reserve and used >= self.limit - reserve:
                return f"the last {reserve} of the daily budget are reserved for /deep"
            t = self.clock()
            until = float(s.get("backoff_until") or 0)
            if until > t:
                return f"vendor limit; next try in {int(until - t) + 1} s"
            self._local.probe = None
            if until:
                s["backoff_until"] = s["probe_until"] = self._local.probe = (
                    t + float(s.get("backoff_s") or self.quota_retry_s))
            wait = float(s.get("last") or 0) + self.min_interval_s - t
            if wait > 0:
                self.sleep(min(wait, self.min_interval_s))
            s["used"] = used + 1
            s["last"] = self.clock()
            return None

    def remaining(self, now: datetime) -> Optional[int]:
        """Requests left in the UTC day before any reserve; None with no daily cap."""
        if self.limit is None:
            return None
        with self._state(now) as s:
            return max(0, self.limit - int(s.get("used") or 0))

    def exhausted(self, now: datetime) -> bool:
        """True when no request can go out now: our daily count or a vendor limit answer."""
        with self._state(now) as s:
            return (float(s.get("backoff_until") or 0) > self.clock()
                    or self.limit is not None and int(s.get("used") or 0) >= self.limit)

    def back_off(self, now: datetime, seconds: float) -> None:
        with self._state(now) as s:
            s["backoff_until"] = self.clock() + float(seconds)
            s["backoff_s"] = float(seconds)
            s.pop("probe_until", None)

    def clear_back_off(self, now: datetime) -> None:
        with self._state(now) as s:
            s.pop("backoff_until", None)
            s.pop("backoff_s", None)
            s.pop("probe_until", None)

    def end_probe(self, now: datetime) -> None:
        """Release this thread's probe when no vendor answer settled it: the back-off ends now,
        so the next request probes again. No file access without a probe. A back-off that
        another caller set since the probe started stays."""
        token, self._local.probe = getattr(self._local, "probe", None), None
        if token is None:
            return
        with self._state(now) as s:
            if s.get("probe_until") == token and s.get("backoff_until") == token:
                s["backoff_until"] = self.clock()
                s.pop("probe_until", None)

    def is_empty(self, key: str, now: datetime) -> bool:
        """True when `key` got an empty answer earlier this UTC day."""
        with self._state(now) as s:
            return s["day"] == now.date().isoformat() and key in (s.get("empty") or {})

    def mark_empty(self, key: str, now: datetime) -> None:
        with self._state(now) as s:
            if s["day"] == now.date().isoformat():
                s.setdefault("empty", {})[key] = 1


def _http_get(params: dict, deadline_s: float, transport: Any) -> tuple[int, Any]:
    """(HTTP status, parsed JSON or None) within `deadline_s` of wall clock. httpx's timeout
    is per read and excludes name resolution, so the request runs in a daemon thread."""
    import httpx

    def work(_stop: threading.Event) -> tuple[int, Any]:
        with httpx.Client(timeout=deadline_s, transport=transport) as client:
            r = client.get(URL, params=params)
        try:
            body = r.json()
        except ValueError:
            body = None
        return r.status_code, body

    return run_with_deadline(work, deadline_s, name="alphavantage-fetch")


def at_limit(cfg: dict) -> bool:
    """True when the shared request budget is used up."""
    budget = DailyBudget(cfg["budget_path"], cfg["daily_budget"], min_interval_s=cfg["min_interval_s"],
                         quota_retry_s=cfg["quota_retry_s"])
    return budget.exhausted(datetime.now(timezone.utc))


class Client:
    """One per section fetch. `cache` defaults to the process cache; `now` is for tests."""

    def __init__(self, cfg: dict, *, key: Optional[str] = None, transport: Any = None,
                 cache: Any = None, now: Optional[Callable[[], datetime]] = None,
                 clock: Callable[[], float] = time.time,
                 sleep: Callable[[float], None] = time.sleep, reserve: int = 0):
        self.cfg = cfg
        self.key = key if key is not None else os.environ.get("ALPHAVANTAGE_API_KEY", "")
        self.transport = transport
        if cache is None:
            from .cache import get_default_cache
            cache = get_default_cache()
        self.cache = cache
        self._now = now or (lambda: datetime.now(timezone.utc))
        self.budget = DailyBudget(cfg["budget_path"], cfg["daily_budget"],
                                  min_interval_s=cfg["min_interval_s"],
                                  quota_retry_s=cfg["quota_retry_s"], reserve=reserve,
                                  clock=clock, sleep=sleep)

    def earnings_estimates(self, symbol: str) -> Result:
        return self._query("EARNINGS_ESTIMATES", {"symbol": symbol.upper()},
                           "estimates", ESTIMATE_FIELDS)

    def earnings(self, symbol: str) -> Result:
        """Quarterly reported and estimated EPS with report dates (`quarterlyEarnings`)."""
        return self._query("EARNINGS", {"symbol": symbol.upper()},
                           "quarterlyEarnings", EARNINGS_FIELDS)

    def transcript(self, symbol: str, quarter: str) -> Result:
        """`quarter` is the issuer's FISCAL quarter, "YYYYQn" (MSFT's July–September
        quarter is "2027Q1")."""
        return self._query("EARNINGS_CALL_TRANSCRIPT",
                           {"symbol": symbol.upper(), "quarter": quarter},
                           "transcript", TRANSCRIPT_FIELDS)

    def _health(self, status: str, detail: str = "") -> None:
        source_health.record(SOURCE, status, detail, path=self.cfg["health_path"],
                             now=self._now())

    def _fetch(self, function: str, params: dict, list_key: str, required: tuple) -> Any:
        """A real request, retried once after a burst notice, or after `rate_retry_s` after a
        per-minute notice; returns a body worth caching or raises _Refused."""
        try:
            return self._fetch_once(function, params, list_key, required)
        except _Refused as r:
            if r.status == RATE:
                self.budget.sleep(float(self.cfg["rate_retry_s"]))
            elif r.status != THROTTLED:
                raise
        try:
            return self._fetch_once(function, params, list_key, required)
        except _Refused as r:
            if r.status == RATE:
                raise _Refused(QUOTA, r.detail) from None
            if r.status != THROTTLED:
                raise
            self._health(ERROR, f"{function}: {r.detail}")
            raise _Refused(ERROR, r.detail) from None

    def _fetch_once(self, function: str, params: dict, list_key: str, required: tuple) -> Any:
        now = self._now()
        refusal = self.budget.acquire(now)
        if refusal:
            raise _Refused(QUOTA, refusal)
        try:
            return self._request(now, function, params, list_key, required)
        finally:
            # A network error, a bad HTTP status or a burst notice says nothing about the
            # vendor limit; a probe must not hold the back-off for it.
            self.budget.end_probe(now)

    def _request(self, now: datetime, function: str, params: dict, list_key: str,
                 required: tuple) -> Any:
        deadline = min(max(float(self.cfg["timeout"]), 0.1), MAX_DEADLINE_S)
        try:
            code, body = _http_get({"function": function, **params, "apikey": self.key},
                                   deadline, self.transport)
        except Exception as e:  # noqa: BLE001 — network failure is a status
            detail = redact_secrets(str(e).replace(self.key, "***"))
            self._health(ERROR, f"{function}: {detail}")
            raise _Refused(ERROR, detail) from None
        if code != 200:
            status = DENIED if code in (401, 403) else ERROR
            self._health(status, f"{function}: HTTP {code}")
            raise _Refused(status, f"HTTP {code}")
        notice = classify_message(body) if isinstance(body, dict) else None
        status, text = notice or (OK, "")
        if status == THROTTLED:
            raise _Refused(THROTTLED, redact_secrets(text.replace(self.key, "***")))
        if status in (RATE, QUOTA):
            retry = self.cfg["rate_retry_s" if status == RATE else "quota_retry_s"]
            self.budget.back_off(now, float(retry))
        else:
            self.budget.clear_back_off(now)
        if notice:
            text = redact_secrets(text.replace(self.key, "***"))
            self._health(QUOTA if status == RATE else status, f"{function}: {text}")
            raise _Refused(status, text)
        try:
            _rows(body, list_key, required)
        except _Refused as r:
            # An empty answer is a healthy request; a bad shape is not.
            self._health(OK if r.status == EMPTY else r.status, f"{function}: {r.detail}")
            raise
        asked, got = params.get("quarter"), body.get("quarter")
        if asked and isinstance(got, str) and got.strip() and got.strip().upper() != asked.upper():
            detail = f"asked for quarter {asked}, got {got.strip()}"
            self._health(SCHEMA, f"{function}: {detail}")
            raise _Refused(SCHEMA, detail)
        self._health(OK)
        return body

    def _query(self, function: str, params: dict, list_key: str, required: tuple) -> Result:
        if not self.key:
            return Result(NO_KEY, detail="ALPHAVANTAGE_API_KEY is not set")
        fetched = False
        empty_key = json.dumps([function, params], sort_keys=True)
        if self.budget.is_empty(empty_key, self._now()):
            return Result(EMPTY, detail="empty earlier today")

        def fetcher():
            nonlocal fetched
            fetched = True
            return self._fetch(function, params, list_key, required)

        try:
            body = self.cache.get_or_fetch(SOURCE, function, params, fetcher)
            return Result(OK, _rows(body, list_key, required), from_cache=not fetched)
        except _Refused as r:
            if r.status == EMPTY:
                self.budget.mark_empty(empty_key, self._now())
            return Result(r.status, detail=r.detail)
        except Exception as e:  # noqa: BLE001 — never-raises contract
            return Result(ERROR, detail=redact_secrets(str(e).replace(self.key, "***")))
