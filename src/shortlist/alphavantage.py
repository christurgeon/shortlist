"""Alpha Vantage client for the `/deep` consensus and transcript sections.

The free key allows 25 requests a day for the whole account, and the bot and the CLI are
separate processes, so the daily budget lives in a file (`budget_path`) under a lock. A request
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
from .env import redact_secrets

URL = "https://www.alphavantage.co/query"
SOURCE = "alphavantage"
MAX_DEADLINE_S = 45.0
# Besides the daily quota, the free key allows about one request per second. A faster
# request gets a notice that also quotes the daily limit, so it must not end the day.
MIN_INTERVAL_S = 1.2

OK, EMPTY, NO_KEY, THROTTLED = "ok", "empty", "no_key", "throttled"
QUOTA, DENIED, SCHEMA, ERROR = (source_health.QUOTA, source_health.DENIED,
                                source_health.SCHEMA, source_health.ERROR)

_DEFAULTS = {"enabled": False, "daily_budget": 25, "timeout": 20,
             "budget_path": "~/.cache/shortlist/alphavantage_budget.json",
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
    daily limit and the quota notice also says "premium", so the tests run in this order."""
    for k in _MESSAGE_KEYS:
        if k in body:
            text = str(body[k])
            low = text.lower()
            if "per second" in low or "spreading out" in low:
                return THROTTLED, text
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
    """A per-UTC-day request count in a JSON file, shared across processes. `take` also
    spaces requests MIN_INTERVAL_S apart, holding the lock while it waits."""

    def __init__(self, path: str, limit: int, *, clock: Callable[[], float] = time.time,
                 sleep: Callable[[float], None] = time.sleep):
        self.path, self.limit = Path(path), int(limit)
        self.clock, self.sleep = clock, sleep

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
                # A request that started before midnight must not reset a newer day.
                if str(s.get("day") or "") < day:
                    s = {"day": day, "used": 0, "exhausted": False, "empty": {},
                         "last": s.get("last", 0)}
                yield s
                fh.seek(0)
                fh.truncate()
                fh.write(json.dumps(s))
                # Flush before the unlock, or another process reads the truncated file.
                fh.flush()
                os.fsync(fh.fileno())
            finally:
                fcntl.flock(fh, fcntl.LOCK_UN)

    def take(self, now: datetime) -> bool:
        with self._state(now) as s:
            if s.get("exhausted") or int(s.get("used") or 0) >= self.limit:
                return False
            wait = float(s.get("last") or 0) + MIN_INTERVAL_S - self.clock()
            if wait > 0:
                self.sleep(min(wait, MIN_INTERVAL_S))
            s["used"] = int(s.get("used") or 0) + 1
            s["last"] = self.clock()
            return True

    def exhaust(self, now: datetime) -> None:
        with self._state(now) as s:
            if s["day"] == now.date().isoformat():
                s["exhausted"] = True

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

    box: dict = {}

    def work() -> None:
        try:
            with httpx.Client(timeout=deadline_s, transport=transport) as client:
                r = client.get(URL, params=params)
            try:
                body = r.json()
            except ValueError:
                body = None
            box["out"] = (r.status_code, body)
        except Exception as e:  # noqa: BLE001 — carried to the caller below
            box["error"] = e

    worker = threading.Thread(target=work, name="alphavantage-fetch", daemon=True)
    worker.start()
    worker.join(deadline_s)
    if worker.is_alive():
        raise TimeoutError("the request is over the deadline")
    if "error" in box:
        raise box["error"]
    return box["out"]


class Client:
    """One per section fetch. `cache` defaults to the process cache; `now` is for tests."""

    def __init__(self, cfg: dict, *, key: Optional[str] = None, transport: Any = None,
                 cache: Any = None, now: Optional[Callable[[], datetime]] = None):
        self.cfg = cfg
        self.key = key if key is not None else os.environ.get("ALPHAVANTAGE_API_KEY", "")
        self.transport = transport
        if cache is None:
            from .cache import get_default_cache
            cache = get_default_cache()
        self.cache = cache
        self._now = now or (lambda: datetime.now(timezone.utc))
        self.budget = DailyBudget(cfg["budget_path"], cfg["daily_budget"])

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
        """A real request, retried once after a burst notice; returns a body worth caching
        or raises _Refused."""
        try:
            return self._fetch_once(function, params, list_key, required)
        except _Refused as r:
            if r.status != THROTTLED:
                raise
        try:
            return self._fetch_once(function, params, list_key, required)
        except _Refused as r:
            if r.status != THROTTLED:
                raise
            self._health(ERROR, f"{function}: {r.detail}")
            raise _Refused(ERROR, r.detail) from None

    def _fetch_once(self, function: str, params: dict, list_key: str, required: tuple) -> Any:
        now = self._now()
        if not self.budget.take(now):
            raise _Refused(QUOTA, f"local daily budget of {self.cfg['daily_budget']} used")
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
        if notice:
            status, text = notice
            text = redact_secrets(text.replace(self.key, "***"))
            if status == THROTTLED:
                raise _Refused(THROTTLED, text)
            if status == QUOTA:
                self.budget.exhaust(now)
            self._health(status, f"{function}: {text}")
            raise _Refused(status, text)
        try:
            _rows(body, list_key, required)
        except _Refused as r:
            # An empty answer is a healthy request; a bad shape is not.
            self._health(OK if r.status == EMPTY else r.status, f"{function}: {r.detail}")
            raise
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
