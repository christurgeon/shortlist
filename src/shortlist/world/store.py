"""One append-only file per series: `<root>/<key>.jsonl`. Each row has the period, the value, the
source and the day on which we first saw the value. A correction is a new row, never an edit."""
from __future__ import annotations

import json
import math
import os
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Iterable

# Some publishers recalculate their whole history each week. Older corrections are not kept.
REVISION_DAYS = 400


def rows(root: Any, key: str) -> list[dict]:
    try:
        lines = (Path(root) / f"{key}.jsonl").read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return []
    out = []
    for line in lines:
        try:
            r = json.loads(line)
            out.append({**r, "period": str(r["period"]), "value": float(r["value"])})
        except (ValueError, KeyError, TypeError):       # a crash can cut the last line
            continue
    return out


def load(root: Any, key: str) -> dict[str, float]:
    """{period: newest value that we saw}."""
    return {r["period"]: r["value"] for r in rows(root, key)}


def append_new(root: Any, key: str, points: Iterable[tuple[str, float]], *, source: str,
               today: date) -> int:
    """Save the new periods and the recent corrections. Returns the number of rows added."""
    have = load(root, key)
    recent = (today - timedelta(days=REVISION_DAYS)).isoformat()
    new = [(p, v) for p, v in sorted(dict(points).items())
           if p not in have or (p >= recent and not math.isclose(v, have[p], rel_tol=1e-6, abs_tol=1e-9))]
    if new:
        path = Path(root) / f"{key}.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        text = "".join(json.dumps({"period": p, "value": v, "first_seen": today.isoformat(),
                                   "source": source}) + "\n" for p, v in new)
        with open(path, "ab+") as fh:
            if fh.tell():
                fh.seek(-1, os.SEEK_END)
                if fh.read(1) != b"\n":                 # do not join a row to a cut line
                    text = "\n" + text
            fh.write(text.encode())
            fh.flush()
            os.fsync(fh.fileno())
    return len(new)
