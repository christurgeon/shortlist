"""SEC DERA bulk Form 3/4/5 ingest: `InsiderTxn` records + a per-insider trade-month index.

Quarterly ZIPs whose publication lags a quarter, so this is the HISTORY side only —
live detection reads Form 4 XML (`insider.py`). Both build the same `InsiderTxn` from RAW fields.
"""
from __future__ import annotations

import csv
import io
import json
import os
import warnings
import zipfile
from datetime import date
from pathlib import Path

from .._util import atomic_write_text
from ..env import redact_secrets
from ._ticker_rules import _TRUE
from .insider import InsiderTxn
from .sec_throttle import sec_throttle

_BASE = "https://www.sec.gov/files/{}/data/insider-transactions-data-sets"
# SEC publishes each quarter from this one on under a new folder; the older files did not move.
_NEW_FOLDER_FROM = "2026q2"

_MONTHS = {m: i + 1 for i, m in enumerate(
    ["JAN", "FEB", "MAR", "APR", "MAY", "JUN",
     "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"])}


def dera_zip_url(quarter: str) -> str:
    """'2025q1' -> the quarterly Form 345 ZIP URL."""
    folder = "datastandardsinnovation" if quarter >= _NEW_FOLDER_FROM else "structureddata"
    return f"{_BASE.format(folder)}/{quarter}_form345.zip"


def parse_dera_date(raw: str | None) -> date | None:
    """DERA dates are DD-MON-YYYY ('27-MAR-2025'), NOT ISO. None-safe."""
    s = (raw or "").strip().upper()
    parts = s.split("-")
    if len(parts) != 3 or parts[1] not in _MONTHS:
        return None
    try:
        return date(int(parts[2]), _MONTHS[parts[1]], int(parts[0]))
    except ValueError:
        return None


def _roles(raw: str | None) -> frozenset[str]:
    """'Director,Officer,TenPercentOwner' -> {'director','officer','tenpercent'}."""
    out = set()
    for part in (raw or "").split(","):
        p = part.strip().lower()
        if p == "director":
            out.add("director")
        elif p == "officer":
            out.add("officer")
        elif p in ("tenpercentowner", "tenpercent"):
            out.add("tenpercent")
    return frozenset(out)


def _num(raw: str | None) -> float | None:
    try:
        return float(raw) if raw is not None and raw.strip() else None
    except ValueError:
        return None


def parse_dera_tsvs(sub_fh, owner_fh, trans_fh) -> list[InsiderTxn]:
    """The three DERA TSVs -> InsiderTxn records, matching parse_form4_xml exactly."""
    subs = {r["ACCESSION_NUMBER"]: r for r in csv.DictReader(sub_fh, delimiter="\t")
            if r.get("DOCUMENT_TYPE") == "4"}
    owners: dict[str, list[dict]] = {}
    for r in csv.DictReader(owner_fh, delimiter="\t"):
        owners.setdefault(r["ACCESSION_NUMBER"], []).append(r)

    out: list[InsiderTxn] = []
    for r in csv.DictReader(trans_fh, delimiter="\t"):
        s = subs.get(r["ACCESSION_NUMBER"])
        if not s:
            continue
        d = parse_dera_date(r.get("TRANS_DATE"))
        if d is None:
            continue
        os_ = owners.get(r["ACCESSION_NUMBER"], [])
        o = os_[0] if os_ else {}
        title = (o.get("RPTOWNER_TITLE") or "").strip() or None
        out.append(InsiderTxn(
            owner_cik=(o.get("RPTOWNERCIK") or "").strip(),
            ticker=(s.get("ISSUERTRADINGSYMBOL") or "").strip().upper(),
            date=d,
            code=(r.get("TRANS_CODE") or "").strip(),
            shares=_num(r.get("TRANS_SHARES")),
            price=_num(r.get("TRANS_PRICEPERSHARE")),
            plan_10b5_1=str(s.get("AFF10B5ONE") or "").strip().lower() in _TRUE,
            roles=_roles(o.get("RPTOWNER_RELATIONSHIP")),
            title=title,
            # >1 reporting owner: neither source joins a transaction to a PARTICULAR
            # owner, so any single attribution is a guess. Abstain.
            joint_filing=len(os_) > 1,
            issuer_cik=(s.get("ISSUERCIK") or "").strip(),
        ))
    return out


def build_trade_month_index(txns) -> dict[str, set[tuple[int, int]]]:
    """owner_cik -> {(year, month)} they transacted in.

    Built from ALL transaction codes, deliberately. An insider who sells every March under a
    standing arrangement is ROUTINE -- precisely the noise the CMP filter strips. Indexing
    only purchases would classify such a trader as opportunistic and the filter would do
    nothing.

    Keyed on a zero-padded CIK, the join key with `classify_tier`, which pads the same way.
    A padding mismatch would silently classify every insider "unclassified".
    """
    idx: dict[str, set[tuple[int, int]]] = {}
    for t in txns:
        if not t.owner_cik or t.date is None:
            continue
        key = t.owner_cik.strip().zfill(10)
        idx.setdefault(key, set()).add((t.date.year, t.date.month))
    return idx


def quarters_back(as_of: date, n: int) -> list[str]:
    """The `n` quarters ending with the one before `as_of`'s, newest first ('2025q1').

    DERA publishes about a quarter in arrears, so the newest quarters are often absent
    and `ensure_quarters` skips them rather than failing.
    """
    y, q = as_of.year, (as_of.month - 1) // 3 + 1
    out = []
    for _ in range(n):
        q -= 1
        if q == 0:
            y, q = y - 1, 4
        out.append(f"{y}q{q}")
    return out


def ensure_quarters(quarters, cache_dir: str, identity: str) -> list[Path]:
    """Download each quarterly ZIP to `cache_dir` if absent; return the paths that exist.

    Cached forever by filename: a published quarter is immutable. A 404 means "not
    published yet" and is skipped, never raised, so a missing recent quarter degrades the
    history instead of aborting the daily run.

    Writes are atomic (PID-unique temp file + os.replace). A truncated file would pass
    `p.exists()` forever and fail `_index_from_zip` on every run.
    """
    d = Path(cache_dir)
    d.mkdir(parents=True, exist_ok=True)
    out: list[Path] = []
    for q in quarters:
        p = d / f"{q}_form345.zip"
        if not p.exists():
            tmp = p.with_name(f"{p.name}.{os.getpid()}.tmp")
            try:
                # www.sec.gov draws on the shared budget: few but very large requests.
                sec_throttle()("dera")
                import httpx  # lazy: only for live runs
                # httpx quotes an illegal header value in its error, and stray whitespace
                # makes one. Bytes, because httpx accepts only ASCII in a str value.
                agent = " ".join(identity.split()).encode("latin-1")
                with httpx.stream("GET", dera_zip_url(q), headers={b"User-Agent": agent},
                                  timeout=120, follow_redirects=True) as r:
                    r.raise_for_status()
                    with tmp.open("wb") as fh:
                        for chunk in r.iter_bytes():
                            fh.write(chunk)
                # A 200 can carry an SEC block page or an error body that is not a ZIP.
                # Cached, it would raise BadZipFile on every later run. The atomic write
                # guards truncation, not complete garbage.
                if not zipfile.is_zipfile(tmp):
                    warnings.warn(f"dera: {q} response was not a ZIP; discarding",
                                  stacklevel=2)
                    continue
                os.replace(tmp, p)
            except (TypeError, AttributeError, NameError, ImportError) as exc:
                # A bug, not a data gap (for example a torn import after a mid-run deploy).
                # Still degrades, but the message must not say "unavailable".
                warnings.warn(f"dera: {q} FAILED WITH A CODE ERROR (not a data gap) — "
                              f"{type(exc).__name__}: {redact_secrets(str(exc))}",
                              stacklevel=2)
                continue
            except Exception as exc:  # noqa: BLE001 -- absent quarter degrades history
                # An httpx timeout can have no text, so name its type.
                warnings.warn(f"dera: {q} unavailable: "
                              f"{redact_secrets(str(exc)) or type(exc).__name__}",
                              stacklevel=2)
                continue
            finally:
                tmp.unlink(missing_ok=True)
        out.append(p)
    return out


def _index_from_zip(path: Path) -> list[InsiderTxn]:
    """Parse one quarterly ZIP straight from its member file handles -- never materializes
    the whole archive (or a whole-universe list of ZIPs) in memory at once."""
    with zipfile.ZipFile(path) as z, z.open("SUBMISSION.tsv") as s, \
         z.open("REPORTINGOWNER.tsv") as o, z.open("NONDERIV_TRANS.tsv") as t:
        return parse_dera_tsvs(
            io.TextIOWrapper(s, "utf-8", errors="replace"),
            io.TextIOWrapper(o, "utf-8", errors="replace"),
            io.TextIOWrapper(t, "utf-8", errors="replace"))


def load_index(cache_dir: str, quarters, identity: str) -> tuple[dict, int]:
    """Trade-month index across `quarters`, disk-cached as compact JSON.

    Returns (index, n_missing): `n_missing` counts requested quarters that did not
    contribute (not yet published, or a download/parse failure; both degrade the history
    the same way). Callers surface both numbers.

    The cache is written only when at least one quarter contributed, and the cache key is
    the sorted list of quarters that actually contributed, not the requested list. Two
    constraints follow:
    - Requiring every requested quarter would never write the cache, because the newest
      quarter is routinely unpublished.
    - A late-arriving quarter gets its own key instead of reusing a thinner index.
    Never write the cache unconditionally: one network blip would persist an empty index
    that every later run reuses, classifying every insider UNCLASSIFIED.

    Values are stored as `y*12+m` ints and rehydrated to the (year, month) tuples
    `classify_tier` expects.

    Memory: quarters are parsed one at a time and merged into `idx`, so two quarters'
    transaction lists never coexist (the deploy target is a small VPS).
    """
    paths = ensure_quarters(quarters, cache_dir, identity)
    downloaded = sorted(p.name.removesuffix("_form345.zip") for p in paths)

    # Fast path: a cache keyed on exactly the quarters we have on disk.
    probe = Path(cache_dir) / f"index-{'-'.join(downloaded)}.json"
    if downloaded and probe.exists():
        try:
            raw = json.loads(probe.read_text())
            return ({k: {(v // 12, v % 12 + 1) for v in vs} for k, vs in raw.items()},
                    len(quarters) - len(downloaded))
        except (json.JSONDecodeError, OSError):
            probe.unlink(missing_ok=True)  # never re-serve a corrupt cache

    # `contributed` lists quarters that parsed, not merely downloaded: a corrupt archive
    # must not enter the cache key.
    idx: dict[str, set] = {}
    contributed: list[str] = []
    for p in paths:
        try:
            quarter_idx = build_trade_month_index(_index_from_zip(p))
        except Exception as exc:  # noqa: BLE001 -- one corrupt archive degrades ONE quarter
            # Unlink so the next run re-downloads rather than failing identically forever.
            warnings.warn(f"dera: {p.name} unreadable, discarding: "
                          f"{redact_secrets(str(exc))}", stacklevel=2)
            p.unlink(missing_ok=True)
            continue
        contributed.append(p.name.removesuffix("_form345.zip"))
        for cik, months in quarter_idx.items():
            idx.setdefault(cik, set()).update(months)

    contributed.sort()
    n_missing = len(quarters) - len(contributed)
    cache = Path(cache_dir) / f"index-{'-'.join(contributed)}.json"

    if contributed:
        atomic_write_text(cache, json.dumps(
            {k: sorted(y * 12 + (m - 1) for (y, m) in vs) for k, vs in idx.items()}))
    return idx, n_missing
