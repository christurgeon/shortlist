"""A file-backed health ledger for vendor data sources, shared by every process in a checkout.

A failed vendor call in a `/deep` section only prints "unavailable" in that one brief, so a
revoked key or an endpoint that turns premium is otherwise silent. Each client records the
outcome of each real call here; the bot reads `pending_alerts()` each minute and sends
one Telegram message per failing source per UTC day, plus one when it recovers.

Never raises: a broken ledger must not break a brief.
"""
from __future__ import annotations

import contextlib
import fcntl
import json
import os
import sys
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from .cache_paths import home_cache
from .env import redact_secrets

DEFAULT_PATH = home_cache("source_health.json")

OK, QUOTA, DENIED, SCHEMA, ERROR = "ok", "quota", "denied", "schema", "error"
STALE = "stale"
# QUOTA is expected on a free tier and is never alerted. ERROR (network, HTTP 5xx) alerts
# only after this many in a row, so one timeout does not page anyone.
_ERROR_STREAK = 3
_ALERTING = (DENIED, SCHEMA, STALE, ERROR)

_MEANING = {
    DENIED: "the vendor refused the request (key rejected or the endpoint is now premium)",
    SCHEMA: ("the response no longer has the expected shape. The reader probably needs a code "
             "update"),
    STALE: "the source answers, but its newest value is too old",
    ERROR: f"{_ERROR_STREAK}+ requests in a row failed (network or HTTP error)",
}

_lock = threading.Lock()


@contextlib.contextmanager
def _locked(path: Path):
    """The ledger dict under an exclusive lock; written back on exit."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with _lock, open(path, "a+", encoding="utf-8") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        try:
            fh.seek(0)
            try:
                data = json.loads(fh.read() or "{}")
            except json.JSONDecodeError:
                data = {}
            if not isinstance(data, dict):
                data = {}
            yield data
            fh.seek(0)
            fh.truncate()
            fh.write(json.dumps(data, indent=1, sort_keys=True))
            fh.flush()
            os.fsync(fh.fileno())
        finally:
            fcntl.flock(fh, fcntl.LOCK_UN)


def _now(now: Optional[datetime]) -> datetime:
    return now or datetime.now(timezone.utc)


def record(source: str, status: str, detail: str = "", *, path: str = DEFAULT_PATH,
           now: Optional[datetime] = None) -> None:
    """Record the outcome of one real request to `source`."""
    try:
        ts = _now(now).strftime("%Y-%m-%d %H:%M UTC")
        with _locked(Path(path).expanduser()) as data:
            prior = data.get(source)
            e = prior if isinstance(prior, dict) else {}
            prev = e.get("status")
            e["streak"] = (int(e.get("streak") or 0) + 1) if status == prev else 1
            if status != prev:
                e["since"] = ts
            e["status"] = status
            e["last"] = ts
            e["detail"] = redact_secrets(detail)[:300]
            data[source] = e
    except Exception as ex:  # noqa: BLE001 — never-raises contract
        print(f"source_health: record failed ({redact_secrets(ex)})", file=sys.stderr)


def forget(source: str, *, path: str = DEFAULT_PATH) -> None:
    """Remove the record of a source that is no longer tested, or its last failure alerts each day. Never raises."""
    try:
        p = Path(path).expanduser()
        if p.exists():
            with _locked(p) as data:
                data.pop(source, None)
    except Exception as ex:  # noqa: BLE001 — never-raises contract
        print(f"source_health: forget failed ({redact_secrets(ex)})", file=sys.stderr)


def _alerting(e: dict) -> bool:
    s = e.get("status")
    return s in _ALERTING and (s != ERROR or int(e.get("streak") or 0) >= _ERROR_STREAK)


def pending_alerts(*, path: str = DEFAULT_PATH, now: Optional[datetime] = None) -> list[str]:
    """Messages not yet sent, and marks them sent. One per failing source per UTC day, and
    one when a source that was alerted is healthy again. Never raises."""
    out: list[str] = []
    try:
        p = Path(path).expanduser()
        if not p.exists():
            return []
        day = _now(now).date().isoformat()
        with _locked(p) as data:
            for source, e in sorted(data.items()):
                if not isinstance(e, dict):
                    continue
                if _alerting(e):
                    if e.get("alerted_day") != day:
                        out.append(f"⚠️ {source}: {_MEANING[e['status']]}, since {e.get('since')}. "
                                   f"Last detail: {e.get('detail') or 'none'}. Data from {source} "
                                   f"is missing or old until it recovers.")
                        e["alerted_day"] = day
                elif e.get("alerted_day") and e.get("status") == OK:
                    out.append(f"✅ {source}: requests succeed again (since {e.get('since')}).")
                    e.pop("alerted_day", None)
    except Exception as ex:  # noqa: BLE001 — never-raises contract
        print(f"source_health: read failed ({redact_secrets(ex)})", file=sys.stderr)
    return out
