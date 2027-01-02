"""Delete old day-stamped cache files, and old downloads of the edgartools library.

Only files that no run reads after their day belong in `RULES`. `sec_xbrl` stays
out: an audit can need an old month to repeat its result, and SEC serves only current facts."""
from __future__ import annotations

import os
import re
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path
from typing import NamedTuple

# Directory -> (days to keep, the exact name of a prunable file, with its day as group 1).
# The same `yahoo` directory holds backtest price histories (`<SYMBOL>-fullhist-<day>.json`),
# which may not download again for a delisted name. The upper-case pattern keeps them.
RULES = {
    "yahoo": (7, re.compile(r"[A-Z0-9.^=]+(?:-[A-Z0-9]{1,2})?-(\d{4}-\d{2}-\d{2})\.json")),
    # The newest settlement cycle can be a month old.
    "finra": (60, re.compile(r"(\d{4}-\d{2}-\d{2})\.json")),
}


FILING_HOSTS = ("www.sec.gov", "data.sec.gov")
FILING_DAYS = 3
_FILING = re.compile(r"(.+-[0-9a-f]{8})(?:\.(?:meta|lock|tmp))?")


def filing_cache() -> Path:
    """The download cache of edgartools. Each file there is a copy of a public SEC page."""
    return Path(os.environ.get("EDGAR_LOCAL_DATA_DIR") or Path.home() / ".edgar") / "_tcache"


class Pruned(NamedTuple):
    files: int
    bytes: int


def prune(root: str | Path, today: date, *, dry_run: bool = False) -> dict[str, Pruned]:
    """Delete the files that match `RULES` and are older than its limit, by the day in the file
    name. Returns the count and size per directory. Other files, links and subdirectories stay."""
    out: dict[str, Pruned] = {}
    for name, (days, pattern) in RULES.items():
        directory = Path(root) / name
        if not directory.is_dir():
            continue
        cutoff = today - timedelta(days=days)
        files = size = 0
        for path in directory.iterdir():
            m = pattern.fullmatch(path.name)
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


def prune_filings(root: str | Path, now: float, *, dry_run: bool = False) -> Pruned:
    """Delete each download whose files are all older than `FILING_DAYS`. `now` is in epoch seconds.
    Other names, links and subdirectories stay."""
    count = size = 0
    for host in FILING_HOSTS:
        directory = Path(root) / host
        if not directory.is_dir() or directory.is_symlink():
            continue
        downloads: dict[str, list[Path]] = defaultdict(list)
        for path in directory.iterdir():
            if (m := _FILING.fullmatch(path.name)) and path.is_file() and not path.is_symlink():
                downloads[m.group(1)].append(path)
        for files in downloads.values():
            try:
                stats = [p.stat() for p in files]
                # A new lock file shows that a program writes this download now.
                if max(s.st_mtime for s in stats) >= now - FILING_DAYS * 86400:
                    continue
                if not dry_run:
                    for path in sorted(files):      # the data before its .meta: a reader looks for the data first
                        path.unlink()
            except OSError:     # another process removed it
                continue
            count += len(files)
            size += sum(s.st_size for s in stats)
    return Pruned(count, size)
