"""`shortlist-world`: `run` saves today's numbers, `status` prints what is saved."""
from __future__ import annotations

import argparse
import os
import sys
from datetime import date
from pathlib import Path
from typing import Callable, Optional

import httpx

from .. import source_health
from .._util import utc_today
from ..env import load_env, redact_secrets
from . import readers, store

_CONFIG = str(Path(__file__).parents[3] / "config.yaml")
_DEFAULTS = {"enabled": False, "output_root": "~/.local/share/shortlist/world"}


def config_block(config: Optional[dict]) -> dict:
    raw = (config or {}).get("world")
    cfg = {**_DEFAULTS, **(raw if isinstance(raw, dict) else {})}
    cfg["output_root"] = os.path.expanduser(str(cfg["output_root"]))
    return cfg


def _check(source: readers.Source, points: readers.Points, today: date) -> None:
    """Refuse a whole source when one series is empty or has an impossible value."""
    for s in source.series:
        got = points.get(s.key)
        if not got:
            raise readers.FormatChanged(f"no values for '{s.label}'")
        for period, value in got:
            if not s.low <= value <= s.high:
                raise readers.FormatChanged(f"'{s.label}' is {value:g} on {period}, outside "
                                            f"{s.low:g} to {s.high:g}")
            if period > today.isoformat():
                raise readers.FormatChanged(f"'{s.label}' has a value for {period}, in the future")


def _old(source: readers.Source, root: str, today: date) -> str:
    """The series whose newest period is over its age limit, as text."""
    out = []
    for s in source.series:
        newest = max(store.load(root, s.key), default="")
        if not newest or (today - date.fromisoformat(newest)).days > s.max_age_days:
            out.append(f"'{s.label}' ends {newest or 'before the first value'}")
    return "; ".join(out)


def _one(source: readers.Source, client: httpx.Client, root: str, today: date) -> tuple[str, str]:
    """(source_health status, detail) after an attempt to read and save one source."""
    first = not all(store.load(root, s.key) for s in source.series)
    try:
        points = source.fetch(client, today, first)
        _check(source, points, today)
    except readers.FormatChanged as e:
        return source_health.SCHEMA, str(e)
    except httpx.HTTPStatusError as e:
        code = e.response.status_code
        # A page that moved answers 404 or 410 each time: that needs new code, not patience.
        status = {401: source_health.DENIED, 403: source_health.DENIED,
                  404: source_health.SCHEMA, 410: source_health.SCHEMA}.get(code, source_health.ERROR)
        return status, f"HTTP {code}"
    except httpx.HTTPError as e:
        return source_health.ERROR, f"{type(e).__name__}: {e}"
    added = sum(store.append_new(root, s.key, points[s.key], source=source.name, today=today)
                for s in source.series)
    if old := _old(source, root, today):
        return source_health.STALE, old
    return source_health.OK, f"{added} new rows"


def run(root: str, *, health_path: str, today: date, client: httpx.Client,
        sources: tuple[readers.Source, ...] = readers.SOURCES) -> int:
    """Read each source. One that fails does not stop the others. Returns 1 when all fail."""
    good = tried = 0
    for source in sources:
        try:
            status, detail = _one(source, client, root, today)
        except readers.NoKey as e:
            print(f"  {source.name}: skipped, {e}")
            continue
        except Exception as e:  # noqa: BLE001 — a bug in one reader must not stop the others
            status, detail = source_health.SCHEMA, f"{type(e).__name__}: {e}"
        tried += 1
        good += status in (source_health.OK, source_health.STALE)
        source_health.record(source.name, status, detail, path=health_path)
        print(f"  {source.name}: {status}, {redact_secrets(detail)}")
    print(f"world: {good} of {tried} sources read")
    return 0 if good else 1


def status(root: str, today: date) -> None:
    for source in readers.SOURCES:
        for s in source.series:
            have = store.load(root, s.key)
            if not have:
                print(f"{s.label:<48} no value ({source.name})")
                continue
            period = max(have)
            age = (today - date.fromisoformat(period)).days
            print(f"{s.label:<48} {have[period]:>10.4g} {s.unit:<11} {period}  {age} days"
                  f"{'  OLD' if age > s.max_age_days else ''}")


def main(argv: Optional[list[str]] = None, *,
         client: Callable[[], httpx.Client] = lambda: httpx.Client(
             timeout=readers._TIMEOUT, follow_redirects=True)) -> int:
    # EIA refuses an invented User-Agent, so the client keeps the default one of httpx.
    load_env()
    ap = argparse.ArgumentParser(prog="shortlist-world", description=__doc__)
    ap.add_argument("--config", default=_CONFIG)
    ap.add_argument("--root", help="folder of the saved numbers (default: world.output_root)")
    ap.add_argument("cmd", choices=("run", "status"))
    args = ap.parse_args(argv)
    from .. import alphavantage
    from ..config import load_config
    config = load_config(args.config)
    cfg = config_block(config)
    root = args.root or cfg["output_root"]
    if args.cmd == "status":
        status(root, utc_today())
        return 0
    if not cfg["enabled"]:
        print("world.enabled is false: nothing done")
        return 0
    with client() as c:
        return run(root, health_path=alphavantage.config_block(config)["health_path"],
                   today=utc_today(), client=c)


if __name__ == "__main__":
    sys.exit(main())
