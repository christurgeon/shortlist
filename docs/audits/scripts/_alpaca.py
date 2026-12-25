"""Shared read-only Alpaca client for the `probe_alpaca_*.py` scripts.

GET only. Error text goes through `redact_secrets()` and then an exact-value replacement,
because a key without its header or variable name has no pattern to match.
"""
from __future__ import annotations

import os
import time
from typing import Any

import httpx

from shortlist.env import load_env, redact_secrets

DATA = "https://data.alpaca.markets"


class Alpaca:
    def __init__(self, per_minute: int = 45):
        load_env()
        self._key = os.environ["APCA_API_KEY_ID"]
        self._secret = os.environ["APCA_API_SECRET_KEY"]
        self.trading = os.environ["APCA_ENDPOINT_URL"].rstrip("/")   # already ends in /v2
        self._gap = 60.0 / per_minute
        self._next = 0.0
        self.requests = 0
        self.min_remaining = 10_000
        self._c = httpx.Client(timeout=45, headers={
            "APCA-API-KEY-ID": self._key, "APCA-API-SECRET-KEY": self._secret})

    def clean(self, text: object) -> str:
        return redact_secrets(text).replace(self._key, "<k>").replace(self._secret, "<s>")

    def get(self, path: str, base: str = DATA, **params: Any) -> tuple[int, Any]:
        """(status, JSON). A failed request gives (0 or the status, a redacted message)."""
        time.sleep(max(0.0, self._next - time.monotonic()))
        self._next = time.monotonic() + self._gap
        self.requests += 1
        try:
            r = self._c.get(base + path, params=params)
        except httpx.HTTPError as e:
            return 0, self.clean(e)
        self.min_remaining = min(self.min_remaining,
                                 int(r.headers.get("x-ratelimit-remaining", 10_000)))
        try:
            body = r.json()
        except ValueError:
            body = r.text[:200]
        return r.status_code, body if r.status_code == 200 else self.clean(body)

    def pages(self, path: str, key: str, base: str = DATA, max_pages: int = 50, **params: Any):
        """Yield `body[key]` for each page. Raises on a non-200, so a gap is never silent."""
        for _ in range(max_pages):
            status, body = self.get(path, base, **params)
            if status != 200:
                raise RuntimeError(f"HTTP {status}: {str(body)[:200]}")
            yield body.get(key) or {}
            token = body.get("next_page_token")
            if not token:
                return
            params["page_token"] = token
        raise RuntimeError("max_pages reached; the result is incomplete")

    def bars(self, symbols: list[str], **params: Any) -> dict[str, list[dict]]:
        out: dict[str, list[dict]] = {}
        params = {"timeframe": "1Day", "limit": 10000, "feed": "sip", **params}
        for page in self.pages("/v2/stocks/bars", "bars", symbols=",".join(symbols), **params):
            for s, rows in page.items():
                out.setdefault(s, []).extend(rows)
        return out

    def footer(self) -> None:
        print(f"\n[{self.requests} requests; lowest x-ratelimit-remaining {self.min_remaining}]")
