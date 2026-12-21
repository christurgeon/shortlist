"""The Finnhub key goes in a header, so no request URL or error text carries it."""
import asyncio

import httpx
import pytest

from shortlist.cache import cache_key
from shortlist.data.sources.finnhub import FinnhubSource


class _RecordingCache:
    async def aget_or_fetch(self, provider, endpoint, params, fetch):
        self.key = cache_key(provider, endpoint, params)
        return await fetch()


def test_the_key_is_sent_in_a_header_and_the_cache_key_is_unchanged():
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json={"c": 1.0})

    async def go():
        cache = _RecordingCache()
        src = FinnhubSource(api_key="k-secret", cache=cache)
        headers = src._client.headers
        await src.aclose()
        src._client = httpx.AsyncClient(transport=httpx.MockTransport(handler), headers=headers)
        await src._get("quote", symbol="AAPL")
        await src.aclose()
        return cache.key

    key = asyncio.run(go())
    assert seen[0].headers["X-Finnhub-Token"] == "k-secret"
    assert str(seen[0].url) == "https://finnhub.io/api/v1/quote?symbol=AAPL"
    assert key == cache_key("finnhub", "quote", {"symbol": "AAPL", "token": "k-secret"})


@pytest.mark.parametrize("key", ["ab\ncd", "ab cd", "ab\u00e9"])
def test_an_illegal_key_is_refused_without_its_value(key):
    with pytest.raises(RuntimeError) as e:
        FinnhubSource(api_key=key)
    assert "FINNHUB_API_KEY" in str(e.value) and "ab" not in str(e.value)
