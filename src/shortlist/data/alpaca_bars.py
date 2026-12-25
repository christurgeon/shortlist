"""Read-only Alpaca market data: SIP bars and merger records.

GET only, on the data host only. A failed request or a missing page raises `AlpacaError`, so a
partial series never reaches a cache. Raw bars must stay out of git: the repository is public
and the Alpaca terms do not allow redistribution.
"""
from __future__ import annotations

import os
import time
from collections.abc import Iterator
from typing import Any, Optional

import httpx

from ..env import load_env, redact_secrets

_HOST = "https://data.alpaca.markets"
_KEY, _SECRET = "APCA_API_KEY_ID", "APCA_API_SECRET_KEY"
_PAGE = 10_000
_ATTEMPTS = 4


class AlpacaError(RuntimeError):
    pass


class AlpacaData:
    """One request at a time, at most `per_minute`. `client` is for tests."""

    def __init__(self, per_minute: int = 100, client: Optional[httpx.Client] = None):
        load_env()
        self._key, self._secret = os.environ.get(_KEY, ""), os.environ.get(_SECRET, "")
        if not (self._key and self._secret):
            raise AlpacaError(f"set {_KEY} and {_SECRET}")
        self._gap = 60.0 / per_minute
        self._next = 0.0
        self.requests = 0
        self._client = client or httpx.Client(timeout=60)

    def _clean(self, text: object) -> str:
        # A bare key has no name beside it, so the pattern in redact_secrets cannot find it.
        return redact_secrets(text).replace(self._key, "<k>").replace(self._secret, "<s>")[:300]

    def _get(self, path: str, params: dict[str, Any]) -> dict:
        problem = ""
        for attempt in range(_ATTEMPTS):
            time.sleep(max(0.0, self._next - time.monotonic()))
            self._next = time.monotonic() + self._gap
            self.requests += 1
            try:
                r = self._client.get(_HOST + path, params=params, headers={
                    "APCA-API-KEY-ID": self._key, "APCA-API-SECRET-KEY": self._secret})
                if r.status_code == 200:
                    return r.json()
                problem = f"HTTP {r.status_code}: {self._clean(r.text)}"
                if r.status_code < 500:
                    break
            except (httpx.HTTPError, ValueError) as e:
                problem = self._clean(e)
            if attempt < _ATTEMPTS - 1:
                time.sleep(2 ** attempt)
        raise AlpacaError(problem) from None

    def _pages(self, path: str, key: str, params: dict[str, Any]) -> Iterator[dict]:
        params, seen = dict(params), set()
        while True:
            body = self._get(path, params)
            yield body.get(key) or {}
            token = body.get("next_page_token")
            if not token:
                return
            if token in seen:
                raise AlpacaError("a page token repeats")
            seen.add(token)
            params["page_token"] = token

    def bars(self, symbols: list[str], *, timeframe: str, start: str, end: str, asof: str,
             adjustment: str) -> dict[str, list[dict]]:
        """{symbol: bars, oldest first}. A symbol with no bars is absent."""
        out: dict[str, list[dict]] = {}
        for page in self._pages("/v2/stocks/bars", "bars", {
                "symbols": ",".join(symbols), "timeframe": timeframe, "start": start, "end": end,
                "asof": asof, "adjustment": adjustment, "feed": "sip", "limit": _PAGE}):
            for symbol, rows in page.items():
                out.setdefault(symbol, []).extend(rows)
        return out

    def mergers(self, start: str, end: str) -> list[tuple[str, str]]:
        """[(acquired symbol, effective date)] for cash, stock and mixed mergers."""
        out = []
        for page in self._pages("/v1/corporate-actions", "corporate_actions", {
                "start": start, "end": end, "limit": 1000,
                "types": "cash_merger,stock_merger,stock_and_cash_merger"}):
            for rows in page.values():
                out += [(r["acquiree_symbol"], r["effective_date"]) for r in rows
                        if r.get("acquiree_symbol") and r.get("effective_date")]
        return out
