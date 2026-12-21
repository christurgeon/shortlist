"""Delete old day-stamped cache files.

Only directories whose dated files no run reads later belong in `KEEP_DAYS`. `sec_xbrl` stays
out: an audit can need an old month to repeat its result, and SEC serves only current facts."""
from __future__ import annotations

import re
from datetime import date, timedelta
from pathlib import Path
from typing import NamedTuple

KEEP_DAYS = {
    "yahoo": 7,     # <symbol>-<fetch day>.json
    "finra": 60,    # <settlement day>.json; the newest cycle can be a month old
}

_DAY_FILE = re.compile(r"(?:^|-)(\d{4}-\d{2}-\d{2})\.json$")


class Pruned(NamedTuple):
    files: int
    bytes: int


def prune(root: str | Path, today: date, *, dry_run: bool = False) -> dict[str, Pruned]:
    """Delete files older than `KEEP_DAYS` under `root`, by the date in the file name. Returns
    the count and size per directory. Files without a date, links and subdirectories stay."""
    out: dict[str, Pruned] = {}
    for name, days in KEEP_DAYS.items():
        directory = Path(root) / name
        if not directory.is_dir():
            continue
        cutoff = today - timedelta(days=days)
        files = size = 0
        for path in directory.iterdir():
            m = _DAY_FILE.search(path.name)
            if not m or path.is_symlink() or not path.is_file():
                continue
            try:
                if date.fromisoformat(m.group(1)) >= cutoff:
                    continue
                n = path.stat().st_size
                if not dry_run:
                    path.unlink()
            except (ValueError, OSError):   # not a real date, or another process removed it
                continue
            files += 1
            size += n
        out[name] = Pruned(files, size)
    return out
