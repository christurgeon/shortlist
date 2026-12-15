"""The forecast store: `<root>/<TICKER>/<key>.forecast.json`, a sibling `.settlement.json`,
and `<root>/<TICKER>/attempts.json`. Forecast and settlement files are written once and never
edited; a second write of the same path raises FileExistsError."""
from __future__ import annotations

import json
import os
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any, Iterator

from .._util import atomic_write_text


def forecast_path(root: Any, ticker: str, key: str) -> Path:
    return Path(root) / ticker.upper() / f"{key}.forecast.json"


def settlement_path(root: Any, ticker: str, key: str) -> Path:
    return Path(root) / ticker.upper() / f"{key}.settlement.json"


def write_new(path: Path, record: dict) -> None:
    """Write `record` to a new file. The link step is atomic and fails if `path` exists, so
    two runs cannot both write it and a crash leaves no partial file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(record, fh, indent=1, sort_keys=True)
            fh.flush()
            os.fsync(fh.fileno())
        os.link(tmp, path)
    finally:
        os.unlink(tmp)


def has(root: Any, ticker: str, key: str) -> bool:
    return forecast_path(root, ticker, key).exists()


def _attempts_path(root: Any, ticker: str) -> Path:
    return Path(root) / ticker.upper() / "attempts.json"


def attempts(root: Any, ticker: str) -> dict:
    try:
        data = json.loads(_attempts_path(root, ticker).read_text())
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def note_attempt(root: Any, ticker: str, key: str, now: datetime, *, ok: bool) -> None:
    data = attempts(root, ticker)
    entry = data.get(key) or {"count": 0}
    entry = {"count": int(entry.get("count", 0)) + (0 if ok else 1), "last": now.isoformat(),
             "ok": ok}
    data[key] = entry
    path = _attempts_path(root, ticker)
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(path, json.dumps(data, sort_keys=True))


def last_attempt(root: Any, ticker: str) -> str:
    """ISO time of the newest attempt for `ticker`, "" when there is none."""
    return max((str(v.get("last") or "") for v in attempts(root, ticker).values()), default="")


def records(root: Any) -> Iterator[tuple[dict, dict | None]]:
    """(forecast record, settlement record or None) for every stored forecast."""
    for path in sorted(Path(root).glob("*/*.forecast.json")):
        try:
            rec = json.loads(path.read_text())
        except (OSError, ValueError):
            continue
        spath = path.with_name(path.name.replace(".forecast.json", ".settlement.json"))
        try:
            settled = json.loads(spath.read_text()) if spath.exists() else None
        except (OSError, ValueError):
            settled = None
        yield rec, settled


def unreadable(root: Any) -> int:
    """Stored forecast or settlement files that do not parse as JSON objects."""
    bad = 0
    for path in Path(root).glob("*/*.json"):
        if path.name == "attempts.json":
            continue
        try:
            ok = isinstance(json.loads(path.read_text()), dict)
        except (OSError, ValueError):
            ok = False
        bad += not ok
    return bad


def read_state(root: Any, name: str) -> dict:
    try:
        data = json.loads((Path(root) / name).read_text())
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def write_state(root: Any, name: str, data: dict) -> None:
    Path(root).mkdir(parents=True, exist_ok=True)
    atomic_write_text(Path(root) / name, json.dumps(data, indent=1, sort_keys=True))
