"""Finds a data source that changed its format or stopped, and records it for the bot alerts.

Most parsers return nothing for a payload that they do not know, so a changed format makes no error.
It shows as a field that is suddenly empty for most stocks of the nightly capture.
"""
from __future__ import annotations

import statistics
from functools import partial
from pathlib import Path
from typing import Any, Callable, Iterable, Optional

from .. import source_health
from ..env import redact_secrets
from . import source_probes, store

WINDOW = 30             # earlier captures that say what is usual. Also the limit of the reminders
MIN_HISTORY = 10
MIN_NAMES = 30
USUAL = 0.5             # watch a field only when this share of the stocks usually has it
CAPTURE = "Nightly stock data"
# Only FMP supplies these, and the capture does not read FMP. Older captures still have them.
NOT_WATCHED = {"fmp profile", "profile.beta", "profile.description", "profile.sector"}

# Sources that the capture does not read: (source, a stock that always has data there, field).
PROBES = (("finra", "LMT", "short_interest"), ("gov_contracts", "LMT", "gov_contracts"),
          ("lobbying", "LMT", "lobbying"), ("wsb", "SPY", "social"))
_NOT_DATA = {"raw", "provenance", "errors", "ticker", "as_of"}


def _filled(value: Any) -> bool:
    if isinstance(value, (list, tuple)):
        return any(v is not None for v in value)
    return value not in (None, "", {})


def fields_of(snapshot: dict) -> set[str]:
    """The names of the fields that hold data, as `section.field` and `source raw section`."""
    out = {f"{section}.{name}" for section, body in snapshot.items()
           if section not in _NOT_DATA and isinstance(body, dict)
           for name, value in body.items() if _filled(value)}
    for source, body in (snapshot.get("raw") or {}).items():
        if isinstance(body, dict):
            # Yahoo saves only the number of prices, so there a zero means no data.
            out |= {f"{source} {name}" for name, value in body.items() if _filled(value) and value != 0}
    return out


def shares(root: str | Path, day: str) -> Optional[dict[str, float]]:
    """{field: share of the captured stocks that have it}, or None when few stocks were captured."""
    counts: dict[str, int] = {}
    names = 0
    for folder in Path(root).iterdir():
        if not folder.is_dir():
            continue
        try:
            snapshot = store.load(folder.name, root, day)
        except (OSError, ValueError, EOFError):     # not captured on this day, or not readable
            continue
        names += 1
        for f in fields_of(snapshot):
            counts[f] = counts.get(f, 0) + 1
    return {f: n / names for f, n in counts.items()} if names >= MIN_NAMES else None


def lost(today: dict[str, float], earlier: Iterable[dict[str, float]]) -> list[str]:
    """The fields that usually have data and that now have it for less than half as many stocks."""
    past = list(earlier)
    if len(past) < MIN_HISTORY:
        return []
    usual = {f: statistics.median(p.get(f, 0.0) for p in past) for f in {f for p in past for f in p}}
    return sorted(f for f, share in usual.items()
                  if f not in NOT_WATCHED and share >= USUAL and today.get(f, 0.0) < share / 2)


def check_capture(root: str | Path, day: str) -> tuple[str, str]:
    """(source_health status, detail) for the capture of `day`."""
    now = shares(root, day)
    if now is None:
        return source_health.ERROR, f"fewer than {MIN_NAMES} stocks were saved on {day}"
    days = [d for d in store.capture_days(root) if d < day][-WINDOW:]
    gone = lost(now, (s for d in days if (s := shares(root, d)) is not None))
    if gone:
        more = f" and {len(gone) - 8} more" if len(gone) > 8 else ""
        return source_health.SCHEMA, f"empty for most stocks: {', '.join(gone[:8])}{more}"
    return source_health.OK, f"{len(now)} fields"


def check_probe(source: str, ticker: str, field: str, collect: Callable[..., list]) -> tuple[str, str]:
    snapshots = collect([ticker], [source])
    if snapshots and getattr(snapshots[0], field) is not None:
        return source_health.OK, ""
    errors = snapshots[0].errors if snapshots else [f"{source} did not start"]
    if errors:
        return source_health.ERROR, "; ".join(map(str, errors))
    return source_health.SCHEMA, f"no {field} for {ticker}, which always has it"


def _reader_probe(check: Callable[[dict], None], config: dict) -> tuple[str, str]:
    try:
        check(config)
    except source_probes.SelfRecorded:
        raise
    except Exception as e:  # noqa: BLE001 — each failure of a source is a status
        return source_probes.status_of(e), str(e) or type(e).__name__
    return source_health.OK, ""


def run(root: str | Path, day: str, *, health_path: str, collect: Callable[..., list],
        config: Optional[dict] = None) -> int:
    """Check the capture and each probe that `source_tests` in the config has on, and record the results.
    Returns the number of problems."""
    config = config or {}
    checks: list[tuple[str, Callable[[], tuple[str, str]]]] = [
        (CAPTURE, lambda: check_capture(root, day))]
    checks += [(source, partial(check_probe, source, ticker, field, collect))
               for source, ticker, field in PROBES if source_probes.enabled(config, source)]
    checks += [(p.label, partial(_reader_probe, p.check, config))
               for p in source_probes.PROBES if source_probes.enabled(config, p.key, p.default)]
    names = {name for name, _ in checks}
    for name in [p[0] for p in PROBES] + [p.label for p in source_probes.PROBES]:
        if name not in names:
            source_health.forget(name, path=health_path)
    bad = 0
    for name, check in checks:
        try:
            status, detail = check()
        except source_probes.SelfRecorded:
            continue
        except Exception as e:  # noqa: BLE001 — one broken check must not stop the others
            status, detail = source_health.ERROR, f"{type(e).__name__}: {e}"
        bad += status != source_health.OK
        source_health.record(name, status, detail, path=health_path)
        print(f"  {name}: {status} {redact_secrets(detail)}".rstrip())
    return bad
