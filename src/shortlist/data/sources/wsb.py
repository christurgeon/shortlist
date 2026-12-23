from __future__ import annotations

import asyncio
from typing import Optional

from ..._util import run_with_deadline
from ...cache_paths import repo_cache
from ..models import SocialSentiment, SourceResult, TickerSnapshot
from .base import Source, _LoadOnce

_LOAD_DEADLINE_S = 30.0


class WsbSource(_LoadOnce, Source):
    """Keyless WSB social mentions via ApeWisdom. Bulk-loads the top WSB tickers once
    per run and indexes them by normalized symbol. Disk-cached by fetch date; cache_dir
    is shared across consumers."""

    name = "wsb"
    feeds_axes = False
    no_data_is_normal = True

    def __init__(self, timeout: float = 20.0, cache_dir: str = repo_cache("apewisdom")):
        self._timeout = timeout
        self._cache_dir = cache_dir
        self._index: Optional[dict] = None
        self._load_error: Optional[str] = None
        self._load_lock = asyncio.Lock()

    def _is_loaded(self) -> bool:
        return self._index is not None or self._load_error is not None

    async def _load_locked(self) -> None:
        from .. import apewisdom
        # asyncio.run waits for executor threads, so the fetch runs in a daemon thread.
        try:
            idx, err = await asyncio.to_thread(
                run_with_deadline,
                lambda _stop: apewisdom.fetch_wsb_mentions(self._cache_dir, self._timeout),
                _LOAD_DEADLINE_S, name="wsb-fetch")
        except TimeoutError as e:
            idx, err = {}, str(e)
        if err:
            self._load_error = err
            self._index = {}
        else:
            self._index = idx

    async def fetch(self, ticker: str) -> SourceResult:
        from .. import apewisdom
        res = SourceResult(source=self.name)
        await self._load()
        snap = TickerSnapshot(ticker=ticker)
        if self._load_error:
            res.errors.append(f"wsb: {self._load_error}")
            res.partial = snap
            return res
        wm = (self._index or {}).get(apewisdom.norm_symbol(ticker))
        if wm is not None:
            snap.social = SocialSentiment(
                as_of=wm.as_of, mentions=wm.mentions, mentions_24h_ago=wm.mentions_24h_ago,
                upvotes=wm.upvotes, rank=wm.rank, rank_24h_ago=wm.rank_24h_ago)
        res.raw = {"matched": wm is not None}
        res.partial = snap
        return res
