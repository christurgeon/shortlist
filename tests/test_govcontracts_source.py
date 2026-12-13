from shortlist._util import utc_today
import asyncio
import tempfile
from datetime import timedelta
import httpx
from shortlist.data.sources import GovContractsSource

# Action dates are relative to the clock: the source windows on utc_today().
RECENT = (utc_today() - timedelta(days=30)).isoformat()
RECENT_NEXT = (utc_today() - timedelta(days=29)).isoformat()
PRIOR = (utc_today() - timedelta(days=500)).isoformat()


def _run(coro):
    return asyncio.run(coro)


def _source_with(handler, name_map=None, **cfg):
    # Unique cache dir per source so the per-ticker disk cache can't cross-
    # contaminate other tests (same ticker + same day would otherwise collide).
    cache_dir = tempfile.mkdtemp(prefix="gctest-")
    src = GovContractsSource(config={"gov_contracts": {
        "match_min_confidence": 0.8, "trailing_months": 24, "max_pages": 2,
        "cache_dir": cache_dir, **cfg}})
    src._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    src._name_index = name_map if name_map is not None else {"LMT": "Lockheed Martin Corporation"}
    return src


def test_unknown_ticker_abstains():
    src = _source_with(lambda req: httpx.Response(200, json={}), name_map={})
    res = _run(src.fetch("LMT"))
    assert res.partial.gov_contracts is None
    _run(src.aclose())


def test_aggregates_window_scoped_transactions():
    def handler(req):
        if req.url.path.endswith("spending_by_transaction_count/"):
            return httpx.Response(200, json={"results": {"contracts": 2}})
        return httpx.Response(200, json={"results": [
            {"Recipient Name": "LOCKHEED MARTIN CORPORATION",
             "Action Date": RECENT, "Transaction Amount": 9e9},
            {"Recipient Name": "ZETA ASSOCIATES INC",  # below match -> dropped
             "Action Date": RECENT, "Transaction Amount": 5e8},
            {"Recipient Name": "LOCKHEED MARTIN CORP",
             "Action Date": PRIOR, "Transaction Amount": 8e9},  # prior window
        ], "page_metadata": {"hasNext": False}})
    src = _source_with(handler)
    res = _run(src.fetch("LMT"))
    gc = res.partial.gov_contracts
    assert gc is not None
    assert gc.ttm_obligated == 9e9        # only the matched, in-window txn
    assert gc.prior_ttm_obligated == 8e9  # matched, prior window
    assert gc.award_count_ttm == 1
    assert gc.match_confidence >= 0.9
    assert gc.recipient_count == 2        # two distinct matched LMT recipient names
    assert gc.latest_action == RECENT
    _run(src.aclose())


def test_negative_deobligation_nets_into_sum():
    def handler(req):
        if req.url.path.endswith("count/"):
            return httpx.Response(200, json={"results": {"contracts": 2}})
        return httpx.Response(200, json={"results": [
            {"Recipient Name": "LOCKHEED MARTIN CORPORATION",
             "Action Date": RECENT, "Transaction Amount": 9e9},
            {"Recipient Name": "LOCKHEED MARTIN CORPORATION",
             "Action Date": RECENT_NEXT, "Transaction Amount": -1e9},  # de-obligation
        ], "page_metadata": {"hasNext": False}})
    src = _source_with(handler)
    gc = _run(src.fetch("LMT")).partial.gov_contracts
    assert gc.ttm_obligated == 8e9        # 9e9 + (-1e9): net of de-obligation
    assert gc.award_count_ttm == 2
    _run(src.aclose())


def test_primary_recipient_is_largest_action_by_dollars():
    # Two distinct recipients that BOTH clear the match guard; the primary audit
    # name should be the recipient of the largest-dollar action, not page order.
    def handler(req):
        if req.url.path.endswith("count/"):
            return httpx.Response(200, json={"results": {"contracts": 2}})
        return httpx.Response(200, json={"results": [
            {"Recipient Name": "LOCKHEED MARTIN CORP",            # tiny, first in page
             "Action Date": RECENT, "Transaction Amount": 1e6},
            {"Recipient Name": "LOCKHEED MARTIN CORPORATION",     # huge
             "Action Date": RECENT, "Transaction Amount": 9e9},
        ], "page_metadata": {"hasNext": False}})
    src = _source_with(handler)
    gc = _run(src.fetch("LMT")).partial.gov_contracts
    assert gc.matched_recipient == "LOCKHEED MARTIN CORPORATION"  # primary = the $9B action
    assert gc.recipient_count == 2
    _run(src.aclose())


def test_date_bucketing_boundary():
    # Action exactly at the 365-day cutoff goes to TTM (adate >= cutoff); one day
    # before goes to prior. Use a far-future "today" via the live cutoff: instead,
    # assert the >= boundary with dates straddling a known cutoff by mocking around
    # the source's own cutoff computation through a wide window.
    cutoff = (utc_today() - timedelta(days=365)).isoformat()
    before = (utc_today() - timedelta(days=366)).isoformat()

    def handler(req):
        if req.url.path.endswith("count/"):
            return httpx.Response(200, json={"results": {"contracts": 2}})
        return httpx.Response(200, json={"results": [
            {"Recipient Name": "LOCKHEED MARTIN CORPORATION",
             "Action Date": cutoff, "Transaction Amount": 4e9},   # exactly cutoff -> TTM
            {"Recipient Name": "LOCKHEED MARTIN CORPORATION",
             "Action Date": before, "Transaction Amount": 3e9},   # day before -> prior
        ], "page_metadata": {"hasNext": False}})
    src = _source_with(handler)
    gc = _run(src.fetch("LMT")).partial.gov_contracts
    assert gc.ttm_obligated == 4e9
    assert gc.prior_ttm_obligated == 3e9
    _run(src.aclose())


def test_never_raises_on_http_error():
    def handler(req):
        return httpx.Response(500, text="boom")
    src = _source_with(handler)
    res = _run(src.fetch("LMT"))
    assert res.partial.gov_contracts is None
    assert any("gov_contracts" in e for e in res.errors)
    _run(src.aclose())


def test_truncation_flag_set_when_capped():
    def handler(req):
        if req.url.path.endswith("count/"):
            return httpx.Response(200, json={"results": {"contracts": 300}})
        # always hasNext -> paging stops at max_pages=2
        return httpx.Response(200, json={"results": [
            {"Recipient Name": "LOCKHEED MARTIN CORPORATION",
             "Action Date": RECENT, "Transaction Amount": 1e6}],
            "page_metadata": {"hasNext": True}})
    src = _source_with(handler)
    res = _run(src.fetch("LMT"))
    assert res.partial.gov_contracts.truncated is True
    assert res.partial.gov_contracts.total_txns == 300
    _run(src.aclose())


def _lmt_handler(calls):
    def handler(req):
        calls["n"] += 1
        if req.url.path.endswith("count/"):
            return httpx.Response(200, json={"results": {"contracts": 1}})
        return httpx.Response(200, json={"results": [
            {"Recipient Name": "LOCKHEED MARTIN CORPORATION",
             "Action Date": RECENT, "Transaction Amount": 7e9}],
            "page_metadata": {"hasNext": False}})
    return handler


def test_legacy_unversioned_cache_is_treated_as_miss():
    # Pre-versioning cache files carry no "v" key -> must be ignored (refetch),
    # never rebuilt into a GovContracts blindly.
    from shortlist.data.diskcache import write_json_cache
    calls = {"n": 0}
    src = _source_with(_lmt_handler(calls))
    write_json_cache(src._cache_path("LMT", utc_today().isoformat()),
                     {"matched": True, "gc": {"ttm_obligated": 1.0}})  # legacy shape
    gc = _run(src.fetch("LMT")).partial.gov_contracts
    assert calls["n"] > 0                 # live path ran: legacy cache was a miss
    assert gc.ttm_obligated == 7e9        # fresh data, not the stale cached 1.0
    _run(src.aclose())


def test_corrupt_versioned_cache_never_raises_and_refetches():
    # A versioned payload whose gc dict no longer matches the dataclass fields
    # must degrade to a miss (live refetch), not raise out of fetch().
    from shortlist.data.diskcache import write_json_cache
    calls = {"n": 0}
    src = _source_with(_lmt_handler(calls))
    write_json_cache(src._cache_path("LMT", utc_today().isoformat()),
                     {"v": src._CACHE_V, "matched": True, "gc": {"no_such_field": 1}})
    res = _run(src.fetch("LMT"))          # must not raise
    assert res.partial.gov_contracts.ttm_obligated == 7e9
    assert calls["n"] > 0
    _run(src.aclose())


def test_same_day_rerun_uses_cache():
    calls = {"n": 0}

    def handler(req):
        calls["n"] += 1
        if req.url.path.endswith("count/"):
            return httpx.Response(200, json={"results": {"contracts": 1}})
        return httpx.Response(200, json={"results": [
            {"Recipient Name": "LOCKHEED MARTIN CORPORATION",
             "Action Date": RECENT, "Transaction Amount": 7e9}],
            "page_metadata": {"hasNext": False}})
    src = _source_with(handler)
    first = _run(src.fetch("LMT")).partial.gov_contracts
    after_first = calls["n"]
    second = _run(src.fetch("LMT")).partial.gov_contracts
    assert calls["n"] == after_first       # zero new upstream calls on warm re-run
    assert second.ttm_obligated == first.ttm_obligated == 7e9
    _run(src.aclose())


def test_queries_and_matches_on_the_title_without_sec_qualifiers():
    import json as _json
    seen = []

    def handler(req):
        body = _json.loads(req.content)
        seen.append(body["filters"]["recipient_search_text"])
        if req.url.path.endswith("count/"):
            return httpx.Response(200, json={"results": {"contracts": 1}})
        return httpx.Response(200, json={"results": [
            {"Recipient Name": "NORTHROP GRUMMAN CORP",
             "Action Date": RECENT, "Transaction Amount": 1e9},
        ], "page_metadata": {"hasNext": False}})
    src = _source_with(handler, name_map={"NOC": "NORTHROP GRUMMAN CORP /DE/"})
    res = _run(src.fetch("NOC"))
    assert seen and all(s == ["NORTHROP GRUMMAN CORP"] for s in seen)
    assert res.partial.gov_contracts.match_confidence == 1.0
    assert res.raw["resolved_name"] == "NORTHROP GRUMMAN CORP /DE/"
    _run(src.aclose())


def test_deadline_exceeded_is_an_error_not_a_raise_and_writes_no_cache():
    calls = {"n": 0}
    fast = _lmt_handler(calls)

    async def slow(req):
        await asyncio.sleep(5)
        return fast(req)
    src = _source_with(slow, deadline_s=0.05)
    res = _run(src.fetch("LMT"))
    assert res.errors == ["gov_contracts: deadline exceeded"]
    assert res.partial is not None and res.partial.gov_contracts is None
    assert src._read_cache("LMT", utc_today().isoformat()) is None
    _run(src.aclose())


def test_default_deadline_bounds_the_fetch():
    src = GovContractsSource(config={"gov_contracts": {"cache_dir": tempfile.mkdtemp(prefix="gctest-")}})
    assert src._deadline_s > 0
    _run(src.aclose())


def test_aliases_join_the_title_in_one_ored_search():
    import json as _json
    bodies = []

    def handler(req):
        bodies.append((req.url.path, _json.loads(req.content)["filters"]["recipient_search_text"]))
        if req.url.path.endswith("count/"):
            return httpx.Response(200, json={"results": {"contracts": 12}})
        return httpx.Response(200, json={"results": [
            {"Recipient Name": "GOOGLE LLC", "Action Date": RECENT,
             "Transaction Amount": 2e6},
            {"Recipient Name": "GOOGLE PUBLIC SECTOR PARTNERS LLC",   # not the alias
             "Action Date": RECENT, "Transaction Amount": 9e6},
        ], "page_metadata": {"hasNext": False}})
    src = _source_with(handler, name_map={"GOOGL": "Alphabet Inc."},
                       aliases={"GOOGL": ["Google LLC"]})
    res = _run(src.fetch("GOOGL"))
    gc = res.partial.gov_contracts
    assert [s for _, s in bodies] == [["Alphabet Inc.", "Google LLC"]] * 2
    assert sum(p.endswith("count/") for p, _ in bodies) == 1
    assert gc.ttm_obligated == 2e6 and gc.matched_recipient == "GOOGLE LLC"
    assert res.raw["total_txns"] == 12
    _run(src.aclose())


def test_a_seeded_subsidiary_matches_its_parent():
    def handler(req):
        if req.url.path.endswith("count/"):
            return httpx.Response(200, json={"results": {"contracts": 2}})
        return httpx.Response(200, json={"results": [
            {"Recipient Name": "OPTUMSERVE HEALTH SERVICES, INC.",
             "Action Date": RECENT, "Transaction Amount": 4e9},
            {"Recipient Name": "PLUS ONE HOLDINGS, INC.",
             "Action Date": RECENT, "Transaction Amount": 1e6},
        ], "page_metadata": {"hasNext": False}})
    src = _source_with(handler, name_map={"UNH": "UNITEDHEALTH GROUP INC"})
    gc = _run(src.fetch("UNH")).partial.gov_contracts
    assert gc.ttm_obligated == 4e9 and gc.recipient_count == 1
    _run(src.aclose())
