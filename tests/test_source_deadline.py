"""The collector's wall-clock limit per source per ticker."""
import asyncio
import threading
import time

import pytest

from shortlist.data.collector import collect_async
from shortlist.data.models import SourceResult, TickerSnapshot
from shortlist.data.sources import wsb
from shortlist.data.sources.base import Source
from shortlist.data.sources.edgar import EdgarSource
from shortlist.data.sources.finra import FinraSource
from shortlist.data.sources.govcontracts import GovContractsSource
from shortlist.data.sources.lobbying import LobbyingSource
from shortlist.data.sources.mock import MockSource
from shortlist.data.sources.yahoo import YahooSource


class _Hang(Source):
    name = "hang"
    deadline_s = 0.05

    def __init__(self, only=None):
        self.only = only

    async def fetch(self, ticker):
        if self.only in (None, ticker):
            await asyncio.Event().wait()
        return SourceResult(source=self.name, partial=TickerSnapshot(ticker=ticker))


def _run(tickers, sources, **kw):
    # The outer limit makes a missing deadline a failure, not a stuck test run.
    async def go():
        return await asyncio.wait_for(collect_async(tickers, sources, **kw), 5)

    return asyncio.run(go())


def test_a_hung_source_is_an_error_and_the_other_data_survives():
    (snap,) = _run(["LMT"], [MockSource(), _Hang()])
    assert snap.errors == ["hang: deadline exceeded"]
    assert snap.fundamentals.pe_ttm == 20.0


def test_other_tickers_survive_a_hung_ticker():
    snaps = _run(["GEV", "LMT"], [MockSource(), _Hang(only="GEV")])
    by_ticker = {s.ticker: s for s in snaps}
    assert by_ticker["GEV"].errors == ["hang: deadline exceeded"]
    assert by_ticker["LMT"].errors == []
    assert by_ticker["LMT"].coverage() > 0


@pytest.mark.parametrize("text, reported", [("", "TimeoutError"), ("slow read", "slow read")])
def test_a_sources_own_timeout_is_not_the_collectors_deadline(text, reported):
    class Own(Source):
        name = "own"

        async def fetch(self, ticker):
            raise TimeoutError(text)

    (snap,) = _run(["LMT"], [Own()])
    assert snap.errors == [f"own: {reported}"]


def test_a_none_deadline_is_not_limited(monkeypatch):
    monkeypatch.setattr(Source, "deadline_s", 0.01, raising=False)

    class Slow(Source):
        name = "slow"
        deadline_s = None

        async def fetch(self, ticker):
            await asyncio.sleep(0.05)
            return SourceResult(source=self.name, partial=TickerSnapshot(ticker=ticker))

    (snap,) = _run(["LMT"], [Slow()])
    assert snap.errors == []


def test_a_double_without_the_attribute_gets_the_default(monkeypatch):
    monkeypatch.setattr(Source, "deadline_s", 0.05, raising=False)

    class Duck:
        name = "duck"

        async def fetch(self, ticker):
            await asyncio.Event().wait()

        async def aclose(self):
            pass

    (snap,) = _run(["LMT"], [Duck()])
    assert snap.errors == ["duck: deadline exceeded"]


def test_external_cancellation_propagates():
    class Hang(_Hang):
        deadline_s = 30.0

    async def go():
        task = asyncio.create_task(collect_async(["LMT"], [Hang()]))
        await asyncio.sleep(0.01)
        task.cancel()
        await task

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(go())


def test_which_sources_the_collector_limits():
    assert Source.deadline_s == 90.0
    for cls in (EdgarSource, GovContractsSource, LobbyingSource):
        assert cls.deadline_s is None, cls.__name__


def test_wsb_load_over_its_limit_is_one_prompt_error(monkeypatch, tmp_path):
    release = threading.Event()
    calls = []

    def stuck(cache_dir, timeout):
        calls.append(cache_dir)
        release.wait(5)
        return {}, None

    monkeypatch.setattr("shortlist.data.apewisdom.fetch_wsb_mentions", stuck)
    monkeypatch.setattr(wsb, "_LOAD_DEADLINE_S", 0.05, raising=False)
    src = wsb.WsbSource(cache_dir=str(tmp_path))

    start = time.monotonic()
    try:
        # asyncio.run joins executor threads, so this also times the abandoned load.
        snaps = asyncio.run(collect_async(["GME", "AMC"], [src], concurrency=1))
        elapsed = time.monotonic() - start
    finally:
        release.set()

    assert elapsed < 2
    assert len(calls) == 1
    for snap in snaps:
        assert snap.errors == ["wsb: the request is over the deadline"]


def test_a_cancelled_finra_load_is_retried_by_the_next_ticker(monkeypatch, tmp_path):
    calls = []

    async def partitions(self):
        calls.append(1)
        if len(calls) == 1:
            await asyncio.Event().wait()
        return {}

    monkeypatch.setattr(FinraSource, "_fetch_partitions", partitions)
    monkeypatch.setattr(FinraSource, "deadline_s", 0.05, raising=False)
    src = FinraSource(cache_dir=str(tmp_path))
    first, second = _run(["GME", "AMC"], [src], concurrency=1)
    assert first.errors == ["finra: deadline exceeded"]
    assert second.errors == []
    assert len(calls) == 2


def test_a_cancelled_spy_load_is_retried_by_the_next_ticker(monkeypatch, tmp_path):
    spy_calls = []

    async def chart(self, symbol):
        if symbol == "SPY":
            spy_calls.append(1)
            if len(spy_calls) == 1:
                await asyncio.Event().wait()
        return {}

    monkeypatch.setattr(YahooSource, "_get_chart", chart)
    monkeypatch.setattr(YahooSource, "deadline_s", 0.05, raising=False)
    src = YahooSource(cache_dir=str(tmp_path))
    first, second = _run(["GME", "AMC"], [src], concurrency=1)
    assert first.errors == ["yahoo: deadline exceeded"]
    assert second.errors == []
    assert len(spy_calls) == 2
