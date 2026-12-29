"""The on/off setting, the cadence and the record of the idea feed."""
from __future__ import annotations

import json
import sys
import threading
from dataclasses import asdict, dataclass, replace
from datetime import date, datetime, timedelta
from pathlib import Path

from .._util import atomic_write_text

_lock = threading.Lock()        # the bot's worker and runner threads both write the setting


@dataclass(frozen=True)
class Schedule:
    on: bool = False
    every_days: int = 7
    last: str | None = None     # ISO day of the newest run

    def next_day(self, today: date) -> date:
        return max(today, date.fromisoformat(self.last) + timedelta(days=self.every_days)) if self.last else today

    def due(self, now: datetime, hour_utc: int) -> bool:
        return self.on and now.hour >= hour_utc and self.next_day(now.date()) <= now.date()


def read(path: "str | Path", default: Schedule) -> Schedule:
    """The saved schedule. `default` when there is none; off when the file is damaged, because the user
    could have turned the feed off."""
    try:
        raw = json.loads(Path(path).read_text())
        if raw["last"] is not None:
            date.fromisoformat(raw["last"])
        return Schedule(bool(raw["on"]), int(raw["every_days"]), raw["last"])
    except FileNotFoundError:
        return default
    except (KeyError, TypeError, ValueError) as e:
        print(f"ideas: {path} is damaged, so the feed is off ({type(e).__name__})", file=sys.stderr)
    return replace(default, on=False)


def change(path: "str | Path", default: Schedule, **changes) -> Schedule:
    with _lock:
        new = replace(read(path, default), **changes)
        atomic_write_text(Path(path), json.dumps(asdict(new)))
        return new


def record(path: "str | Path", rows: list[dict]) -> None:
    """Append every stock that passed the checks, sent or not: the ones that were not sent are the
    comparison group for a later measurement."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("a") as f:
        f.writelines(json.dumps(row) + "\n" for row in rows)


def sent_since(path: "str | Path", first: date) -> set[str]:
    """The tickers sent on or after `first`. A broken line is skipped."""
    out: set[str] = set()
    try:
        lines = Path(path).read_text().splitlines()
    except FileNotFoundError:
        return out
    for line in lines:
        try:
            row = json.loads(line)
            if row["sent"] and row["day"] >= first.isoformat():
                out.add(row["ticker"])
        except (ValueError, KeyError, TypeError):
            continue
    return out
