import json

import pytest

from shortlist.backtest.xbrl import build_cik_index, cik_for

_RAW = {
    "0": {"cik_str": 320193, "ticker": "AAPL", "title": "Apple Inc."},
    "1": {"cik_str": 789019, "ticker": "MSFT", "title": "Microsoft Corp"},
}

def test_build_cik_index_and_lookup_is_case_insensitive():
    idx = build_cik_index(_RAW)
    assert cik_for("aapl", idx) == "0000320193"   # zero-padded to 10
    assert cik_for("MSFT", idx) == "0000789019"

def test_cik_for_unknown_ticker_returns_none():
    assert cik_for("NOPE", build_cik_index(_RAW)) is None

def test_build_cik_index_skips_malformed_rows():
    raw = {
        "0": {"cik_str": "not-a-number", "ticker": "BAD"},
        "1": {"cik_str": 789019, "ticker": "MSFT"},
    }
    idx = build_cik_index(raw)
    assert "BAD" not in idx
    assert idx["MSFT"] == "0000789019"


import asyncio
from shortlist.backtest.xbrl import fetch_companyfacts

class _FakeResp:
    def __init__(self, payload): self._p = payload
    def raise_for_status(self): pass
    def json(self): return self._p

class _FakeClient:
    def __init__(self, payload): self.payload = payload; self.calls = 0
    async def get(self, url, *a, **k):
        self.calls += 1
        return _FakeResp(self.payload)

def test_fetch_companyfacts_caches_to_disk(tmp_path):
    payload = {"cik": 320193, "facts": {"us-gaap": {}}}
    client = _FakeClient(payload)
    out1 = asyncio.run(fetch_companyfacts(
        "0000320193", client, cache_dir=str(tmp_path), month="2026-06"))
    out2 = asyncio.run(fetch_companyfacts(
        "0000320193", client, cache_dir=str(tmp_path), month="2026-06"))
    assert out1 == payload and out2 == payload
    assert client.calls == 1   # second call served from disk
    assert (tmp_path / "CIK0000320193-2026-06.json").exists()

def test_fetch_companyfacts_negative_caches_empty_payload(tmp_path):
    client = _FakeClient({"cik": 12345})  # no "facts" key
    r1 = asyncio.run(fetch_companyfacts(
        "0000012345", client, cache_dir=str(tmp_path), month="2026-06"))
    r2 = asyncio.run(fetch_companyfacts(
        "0000012345", client, cache_dir=str(tmp_path), month="2026-06"))
    assert r1 is None and r2 is None
    assert client.calls == 1   # miss cached -> second call served from disk
    assert (tmp_path / "CIK0000012345-2026-06.json").exists()


def test_fetch_companyfacts_negative_caches_ifrs_only_filer(tmp_path):
    """IFRS 20-F filers have facts but no us-gaap key; return None and cache the miss
    so subsequent runs within the month don't re-hit SEC for the same issuer."""
    client = _FakeClient({"cik": 1, "facts": {"ifrs-full": {"Revenue": {}}}})
    r1 = asyncio.run(fetch_companyfacts(
        "0000000001", client, cache_dir=str(tmp_path), month="2026-06"))
    r2 = asyncio.run(fetch_companyfacts(
        "0000000001", client, cache_dir=str(tmp_path), month="2026-06"))
    assert r1 is None and r2 is None
    assert client.calls == 1   # negative marker served from disk on the second call


from shortlist.backtest.xbrl import fetch_cik_index

def test_fetch_cik_index_shares_the_raw_tickers_cache(tmp_path):
    """fetch_cik_index is fetch_company_tickers_raw + build_cik_index — same cache
    file/keys, one upstream call, subsequent calls served from disk."""
    client = _FakeClient(_RAW)
    idx1 = asyncio.run(fetch_cik_index(client, cache_dir=str(tmp_path), month="2026-06"))
    idx2 = asyncio.run(fetch_cik_index(client, cache_dir=str(tmp_path), month="2026-06"))
    assert idx1["AAPL"] == "0000320193" and idx2 == idx1
    assert client.calls == 1
    assert (tmp_path / "company_tickers-2026-06.json").exists()


def test_fetch_companyfacts_draws_on_the_shared_sec_throttle_only_on_a_miss(tmp_path, monkeypatch):
    import shortlist.backtest.xbrl as xbrl
    labels = []
    monkeypatch.setattr(xbrl, "sec_throttle", lambda: labels.append)
    client = _FakeClient({"cik": 1, "facts": {"us-gaap": {}}})
    for _ in range(2):
        asyncio.run(fetch_companyfacts("0000000001", client, cache_dir=str(tmp_path), month="2026-06"))
    assert labels == ["backtest_companyfacts"]


class _HeaderClient(_FakeClient):
    async def get(self, url, *a, **k):
        self.headers = k.get("headers")
        return await super().get(url)


def _fetch_tickers(tmp_path, client):
    from shortlist.edgar.cik_tickers import fetch_company_tickers_raw
    return asyncio.run(fetch_company_tickers_raw(client, cache_dir=str(tmp_path), month="2026-06"))


def test_company_tickers_fetch_draws_on_the_shared_sec_throttle_only_on_a_miss(tmp_path, monkeypatch):
    import shortlist.edgar.cik_tickers as cik_tickers
    labels = []
    monkeypatch.setattr(cik_tickers, "sec_throttle", lambda: labels.append)
    for _ in range(2):
        assert _fetch_tickers(tmp_path, _FakeClient(_RAW)) == _RAW
    assert labels == ["company_tickers"]


def test_company_tickers_request_carries_the_sec_identity(tmp_path, monkeypatch):
    monkeypatch.setenv("SEC_IDENTITY", " test test@example.com \n")
    client = _HeaderClient(_RAW)
    _fetch_tickers(tmp_path, client)
    assert client.headers == {"User-Agent": "test test@example.com"}


def test_company_tickers_request_keeps_the_client_user_agent_without_an_identity(tmp_path, monkeypatch):
    monkeypatch.delenv("SEC_IDENTITY", raising=False)
    client = _HeaderClient(_RAW)
    assert _fetch_tickers(tmp_path, client) == _RAW
    assert not client.headers


def test_company_tickers_month_fetch_raises_and_never_uses_another_file(tmp_path):
    for stamp in ("2026-05", "2026-06-01"):
        (tmp_path / f"company_tickers-{stamp}.json").write_text(json.dumps(_RAW))

    class _Down:
        async def get(self, url, *a, **k):
            raise RuntimeError("down")

    with pytest.raises(RuntimeError, match="down"):
        _fetch_tickers(tmp_path, _Down())
