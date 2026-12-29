"""Tiny dependency-free helpers shared across both stacks (screener + harness)."""

import calendar
import math
import os
import threading
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Callable, Optional, TypeGuard, TypeVar

T = TypeVar("T")


def retry_after_seconds(header_value: Optional[str], fallback: float,
                        *, cap: float = 30.0) -> float:
    """Backoff delay (seconds) from an HTTP ``Retry-After`` header.

    Parses delay-seconds or HTTP-date (RFC 7231). Returns ``fallback`` when the header
    is absent or unparseable. The result is capped at ``cap``. Never raises.
    """
    if header_value:
        try:
            v = float(header_value)
            if math.isfinite(v):     # `nan` would pass min() and make sleep() never return
                return min(v, cap)
        except (ValueError, TypeError):
            pass
        try:
            from datetime import datetime, timezone
            from email.utils import parsedate_to_datetime
            dt = parsedate_to_datetime(header_value)
            if dt is not None:
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                delta = (dt - datetime.now(timezone.utc)).total_seconds()
                return min(max(delta, 0.0), cap)
        except (TypeError, ValueError):
            pass
    return min(fallback, cap)


def retry_wait(status: int, retry_after: Optional[str], attempt: int,
               max_retries: int) -> Optional[float]:
    """Seconds to wait before a retry of a 429 or 5xx response, or ``None`` for no retry.

    ``attempt`` counts from 0. ``retry_after`` is the ``Retry-After`` header; without a
    usable one the wait is ``2**attempt``.
    """
    if attempt >= max_retries or not (status == 429 or 500 <= status < 600):
        return None
    return retry_after_seconds(retry_after, 2 ** attempt)


def period_month(d: date) -> tuple[int, int]:
    """(year, month) of the month a period end belongs to. A 52/53-week year can end a few
    days into the next month (2023-10-01 closes September)."""
    if d.day <= 7:
        return (d.year - 1, 12) if d.month == 1 else (d.year, d.month - 1)
    return d.year, d.month


def fiscal_year(end: Any) -> Optional[int]:
    """The fiscal-year label of an ISO period end, or None if it is not a date. The
    statements merge joins sources on this label, so every source must use this function."""
    try:
        return period_month(date.fromisoformat(str(end)[:10]))[0]
    except ValueError:
        return None


def add_months(d: date, months: int) -> date:
    """The same day `months` later, or the last day of a shorter month."""
    y, m = divmod(d.year * 12 + d.month - 1 + months, 12)
    return date(y, m + 1, min(d.day, calendar.monthrange(y, m + 1)[1]))


def utc_today() -> date:
    """Today's date in UTC. Not the same as ``date.today()``, which uses the local zone."""
    return datetime.now(timezone.utc).date()


def utcnow_iso() -> str:
    """Now in UTC as ISO 8601 with seconds precision, e.g. ``2026-11-28T09:30:00+00:00``."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def atomic_write_text(path: Path, text: str) -> None:
    """Write ``text`` (UTF-8) to ``path`` so a reader never sees a partial file.

    Creates the parent directory. The temp file is a sibling named
    ``<name>.<pid>.<thread id>.tmp``, unique per writer thread, and is removed if the write
    fails. Errors propagate.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def run_with_deadline(work: Callable[[threading.Event], T], deadline_s: float, *, name: str) -> T:
    """``work(stop)`` run in a daemon thread called ``name``, waited on for ``deadline_s`` of
    wall clock. An exception from ``work`` is re-raised here.

    Past the deadline, sets ``stop`` and raises TimeoutError. The thread is abandoned, not
    killed: it ends early only if ``work`` checks ``stop``, and its result is dropped. A
    deadline of zero or below does not wait.
    """
    stop = threading.Event()
    box: dict[str, Any] = {}

    def target() -> None:
        try:
            box["result"] = work(stop)
        except Exception as e:  # noqa: BLE001 — carried to the caller below
            box["error"] = e

    worker = threading.Thread(target=target, name=name, daemon=True)
    worker.start()
    worker.join(deadline_s)
    if worker.is_alive():
        stop.set()
        raise TimeoutError("the request is over the deadline")
    if "error" in box:
        raise box["error"]
    return box["result"]


def is_finite_number(x: Any) -> TypeGuard[float]:
    """True for a real, finite int or float.

    ``bool`` is excluded (it subclasses ``int``), and so are NaN and inf: JSON allows them,
    and a NaN survives an ``is not None`` check.
    """
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def finite_number(x: Any) -> Optional[float]:
    """``float(x)`` when ``is_finite_number(x)``, else ``None``. Strings are not parsed."""
    return float(x) if is_finite_number(x) else None


def first(payload: Any) -> Optional[dict]:
    """First record of an FMP-style response, or None.

    FMP ``/stable/`` endpoints return a single-element list or a bare object.
    Empty lists and any other shape return ``None``.
    """
    if isinstance(payload, list):
        return payload[0] if payload else None
    if isinstance(payload, dict):
        return payload
    return None


def pick(row: dict, *keys: str) -> Any:
    """First non-``None`` value among ``keys`` in ``row`` (or ``None``).

    For provider field aliases. Unlike ``row.get(a, row.get(b))``, it falls through
    when the primary key is present but null.
    """
    for k in keys:
        v = row.get(k)
        if v is not None:
            return v
    return None


def pct(x: Any) -> Optional[float]:
    """Percentage -> fraction (Finnhub reports margins/returns as percentages).

    Non-numeric input returns ``None``.
    """
    return x / 100.0 if isinstance(x, (int, float)) else None


def from_millions(x: Any) -> Optional[float]:
    """Millions of USD -> absolute dollars (e.g. Finnhub reports market cap in $M).

    Market cap is stored in absolute dollars, as in FMP ``quote.marketCap``, because
    the ``below_min_mktcap`` gate and the insider net-flow ratio assume dollars.
    Non-numeric input returns ``None``.
    """
    return x * 1.0e6 if isinstance(x, (int, float)) else None
