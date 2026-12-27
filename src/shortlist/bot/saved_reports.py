"""The HTML reports of /deep, kept beside the research records so /recent can send them again."""
from __future__ import annotations

from datetime import date
from pathlib import Path

from .._util import atomic_write_text
from ..validation import valid_format

_SUFFIX = ".report.html"


def save(html: str, tickers: list[str], day: date, root: "str | Path") -> None:
    """Write `html` as `<root>/<TICKER>/<day>.report.html` for each ticker."""
    for ticker in tickers:
        if not valid_format(ticker):
            raise ValueError(f"not a ticker: {ticker!r}")
        atomic_write_text(Path(root) / ticker / f"{day.isoformat()}{_SUFFIX}", html)


def latest(ticker: str, root: "str | Path") -> Path | None:
    if not valid_format(ticker):
        return None
    return max((Path(root) / ticker).glob(f"*{_SUFFIX}"), default=None)


def recent(root: "str | Path", n: int = 10) -> list[tuple[str, str]]:
    """(ticker, ISO day) of the newest report of each ticker, newest first."""
    newest: dict[str, str] = {}
    for path in Path(root).glob(f"*/*{_SUFFIX}"):
        ticker, day = path.parent.name, path.name.removesuffix(_SUFFIX)
        newest[ticker] = max(day, newest.get(ticker, ""))
    return sorted(newest.items(), key=lambda kv: kv[1], reverse=True)[:n]
