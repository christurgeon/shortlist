"""FMPSource._get: Retry-After-aware 429/5xx backoff (config: fmp.max_retries)."""
import asyncio

import httpx
import pytest

from shortlist.cache import NoOpCache
from shortlist.data.sources import FMPSource

OK = httpx.Response(200, json=[{"ok": True}])


def _src(handler, *, config=None):
    src = FMPSource(api_key="k", cache=NoOpCache(), config=config)
    # Swap the real AsyncClient for one wired to a deterministic mock transport.
    src._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return src


@pytest.fixture(autouse=True)
def _no_sleep(monkeypatch):
    async def _fast(_):
        return None
    monkeypatch.setattr(asyncio, "sleep", _fast)


@pytest.mark.parametrize("status, headers", [
    (429, {"Retry-After": "1"}),
    (503, {}),
    (503, {"Retry-After": "Wed, 21 Oct 2099 07:28:00 GMT"}),    # RFC 7231 allows a date
])
def test_a_transient_failure_is_retried(status, headers):
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(status, headers=headers) if len(calls) == 1 else OK

    src = _src(handler, config={"fmp": {"max_retries": 2}})
    assert asyncio.run(src._get("quote", symbol="AAPL")) == [{"ok": True}]
    assert len(calls) == 2


@pytest.mark.parametrize("status, config, attempts", [
    (503, {"fmp": {"max_retries": 1}}, 2),
    (429, {"fmp": {"max_retries": 1}}, 2),
    (429, None, 3),                             # two retries by default
    (402, {"fmp": {"max_retries": 2}}, 1),      # gating does not clear, so no retry
])
def test_a_persistent_failure_raises_after_its_retries(status, config, attempts):
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(status)

    with pytest.raises(httpx.HTTPStatusError, match=str(status)):
        asyncio.run(_src(handler, config=config)._get("quote", symbol="AAPL"))
    assert len(calls) == attempts


def test_fetch_redacts_apikey_from_section_errors():
    # httpx puts the full request URL, key included, in the error text, and
    # `SourceResult.errors` lands in --json and the logs.
    def handler(request):
        assert "apikey=SUPERSECRETKEY" in str(request.url)
        return httpx.Response(500, text="server error")

    src = _src(handler, config={"fmp": {"max_retries": 0}})
    src.key = "SUPERSECRETKEY"
    res = asyncio.run(src.fetch("AAPL"))
    assert res.errors
    joined = " ".join(res.errors)
    assert "SUPERSECRETKEY" not in joined
    assert "<redacted>" in joined
