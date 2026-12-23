from datetime import date, timedelta

import pytest

from shortlist.backtest.prices import PriceHistory, parse_chart


def _chart(ts_closes):
    ts = [t for t, _ in ts_closes]
    adj = [c for _, c in ts_closes]
    return {"chart": {"result": [{"timestamp": ts,
            "indicators": {"adjclose": [{"adjclose": adj}]}}]}}


def test_parse_chart_pairs_and_drops_only_null_close():
    raw = _chart([(86400, 100.0), (172800, None), (259200, 102.0)])
    dates, closes, _ = parse_chart(raw)
    assert closes == [100.0, 102.0]
    assert dates == [date(1970, 1, 2), date(1970, 1, 4)]   # dates stay ALIGNED
    assert len(dates) == len(closes)


def test_parse_chart_drops_nan_and_inf_keeps_alignment():
    raw = _chart([(86400, 100.0), (172800, float("nan")),
                  (259200, float("inf")), (345600, 105.0)])
    dates, closes, _ = parse_chart(raw)
    assert closes == [100.0, 105.0]                        # NaN/Inf excluded
    assert dates == [date(1970, 1, 2), date(1970, 1, 5)]   # still aligned


def _hist():
    start = date(2020, 1, 1)
    dates, closes = [], []
    for i in range(240):
        dates.append(start + timedelta(days=i))
        closes.append(100.0 + i)
    return PriceHistory("AAA", dates, closes)


def test_close_asof_uses_latest_on_or_before():
    h = _hist()
    assert h.close_asof(date(2020, 1, 10)) == 100.0 + 9
    assert h.close_asof(date(2019, 12, 1)) is None


def test_closes_through_truncates_at_date():
    h = _hist()
    cs = h.closes_through(date(2020, 1, 10))
    assert cs == [100.0 + i for i in range(10)]


def test_price_on_nearest_within_tolerance():
    h = PriceHistory("AAA", [date(2020, 1, 1), date(2020, 1, 8)], [100.0, 107.0])
    assert h.price_on(date(2020, 1, 9), tol_days=5) == 107.0
    assert h.price_on(date(2020, 1, 20), tol_days=5) is None


def test_forward_return_calendar_month_excess_drop():
    h = _hist()
    r = h.forward_return(date(2020, 1, 1), horizon_months=3)
    assert r is not None and 0.8 < r < 1.0
    assert h.forward_return(date(2020, 8, 1), horizon_months=3) is None


def _raw(ts, adj, nominal):
    return {"chart": {"result": [{
        "timestamp": ts,
        "indicators": {
            "adjclose": [{"adjclose": adj}],
            "quote": [{"close": nominal}],
        },
    }]}}


def test_parse_chart_returns_aligned_nominal_closes():
    # 2021-01-04, 2021-01-05 (UTC midnight epochs)
    ts = [1609722000, 1609808400]
    dates, closes, nominal = parse_chart(_raw(ts, adj=[90.0, 91.0], nominal=[100.0, 101.0]))
    assert len(dates) == len(closes) == len(nominal) == 2
    assert closes == [90.0, 91.0]          # adjusted, unchanged
    assert nominal == [100.0, 101.0]        # unadjusted, new


def test_parse_chart_nominal_none_when_quote_absent():
    ts = [1609722000]
    raw = {"chart": {"result": [{"timestamp": ts,
            "indicators": {"adjclose": [{"adjclose": [90.0]}]}}]}}  # no quote array
    dates, closes, nominal = parse_chart(raw)
    assert closes == [90.0]
    assert nominal == [None]                # aligned, but unknown


def test_nominal_close_asof_uses_unadjusted_series():
    h = PriceHistory("X", [date(2021, 1, 4), date(2021, 1, 5)],
                      [90.0, 91.0], nominal_closes=[100.0, 101.0])
    assert h.nominal_close_asof(date(2021, 1, 6)) == 101.0
    assert h.close_asof(date(2021, 1, 6)) == 91.0   # adjusted path unchanged
    assert h.nominal_price_on(date(2021, 1, 5)) == 101.0


# --- fetch_history cache discipline: never cache soft failures -----------------

import asyncio

from shortlist.backtest.prices import fetch_history


class _FakeResp:
    def __init__(self, payload): self._p = payload
    def raise_for_status(self): pass
    def json(self): return self._p


class _FakeClient:
    def __init__(self, payload): self.payload = payload; self.calls = 0
    async def get(self, url, *a, **k):
        self.calls += 1
        return _FakeResp(self.payload)


def test_fetch_history_day_caches_definitive_empty_payload(tmp_path, capsys):
    """A well-formed chart envelope with no rows is Yahoo's DEFINITIVE answer for a
    dead/unknown symbol: it IS day-cached (or every re-run re-fetches dead tickers
    and baits the WAF), with a stderr warning naming the ticker."""
    client = _FakeClient({"chart": {"result": None, "error": {"code": "Not Found"}}})
    h = asyncio.run(fetch_history("GONE", client,
                                  cache_dir=str(tmp_path), today="2026-07-10"))
    assert h.dates == [] and h.closes == []
    assert len(list(tmp_path.iterdir())) == 1        # definitive miss cached for the day
    assert "GONE" in capsys.readouterr().err          # stderr warning names the ticker
    asyncio.run(fetch_history("GONE", client,
                              cache_dir=str(tmp_path), today="2026-07-10"))
    assert client.calls == 1                          # re-run served from the day-cache


def test_fetch_history_never_caches_malformed_payload(tmp_path, capsys):
    """A 200 whose body is NOT a chart envelope is a soft failure: never cached
    (caching it would silently drop the ticker for the rest of the day)."""
    client = _FakeClient({"unexpected": "shape"})
    h = asyncio.run(fetch_history("GONE", client,
                                  cache_dir=str(tmp_path), today="2026-07-10"))
    assert h.dates == [] and h.closes == []
    assert list(tmp_path.iterdir()) == []            # no cache file written
    assert "GONE" in capsys.readouterr().err
    asyncio.run(fetch_history("GONE", client,
                              cache_dir=str(tmp_path), today="2026-07-10"))
    assert client.calls == 2                          # the soft failure was not cached


class _StatusClient:
    """Client whose response raises like httpx does, carrying a real status code."""

    def __init__(self, status_code):
        self.status_code = status_code
        self.calls = 0

    async def get(self, url, *a, **k):
        self.calls += 1
        import httpx
        req = httpx.Request("GET", "https://query1.finance.yahoo.com/v8/finance/chart/X")
        resp = httpx.Response(self.status_code, request=req)
        return _RaisingResp(resp)


class _RaisingResp:
    def __init__(self, resp): self._r = resp
    @property
    def status_code(self): return self._r.status_code
    def raise_for_status(self): self._r.raise_for_status()
    def json(self): return {}


def test_fetch_history_caches_a_404_so_delisted_tickers_are_not_refetched(tmp_path, capsys):
    """Yahoo answers a delisted/unknown symbol with 404, which `raise_for_status()` raised
    BEFORE the caching block — so dead tickers were re-fetched on every run forever, exactly
    the WAF-baiting the empty-payload branch already guards against. A survivorship-corrected
    cohort is full of delisted names, so this fired constantly."""
    client = _StatusClient(404)
    h = asyncio.run(fetch_history("DEAD", client,
                                  cache_dir=str(tmp_path), today="2026-07-10"))
    assert h.dates == [] and h.closes == []
    assert len(list(tmp_path.iterdir())) == 1          # 404 is definitive -> cached
    assert "DEAD" in capsys.readouterr().err
    asyncio.run(fetch_history("DEAD", client,
                              cache_dir=str(tmp_path), today="2026-07-10"))
    assert client.calls == 1                            # re-run served from the day-cache


def test_fetch_history_never_caches_a_429_waf_block(tmp_path):
    """LOAD-BEARING. A 429 is a WAF block, NOT an answer about the symbol. Caching it as an
    empty history would silently zero out price history for every ticker fetched during a
    block — turning a transient outage into a day of fabricated 'no data'. It must still
    raise, and write nothing."""
    import httpx
    client = _StatusClient(429)
    try:
        asyncio.run(fetch_history("AAPL", client,
                                  cache_dir=str(tmp_path), today="2026-07-10"))
        raise AssertionError("a 429 must propagate, not be swallowed")
    except httpx.HTTPStatusError:
        pass
    assert list(tmp_path.iterdir()) == []               # nothing cached


def test_fetch_history_never_caches_a_5xx(tmp_path):
    """A server error is transient — same reasoning as the 429."""
    import httpx
    client = _StatusClient(503)
    try:
        asyncio.run(fetch_history("AAPL", client,
                                  cache_dir=str(tmp_path), today="2026-07-10"))
        raise AssertionError("a 5xx must propagate")
    except httpx.HTTPStatusError:
        pass
    assert list(tmp_path.iterdir()) == []


def test_fetch_history_caches_good_payload(tmp_path):
    raw = _chart([(86400, 100.0), (172800, 101.0)])
    client = _FakeClient(raw)
    h1 = asyncio.run(fetch_history("AAA", client,
                                   cache_dir=str(tmp_path), today="2026-07-10"))
    h2 = asyncio.run(fetch_history("AAA", client,
                                   cache_dir=str(tmp_path), today="2026-07-10"))
    assert h1.closes == [100.0, 101.0] == h2.closes
    assert client.calls == 1                          # second run served from disk
    assert (tmp_path / "AAA-fullhist-splits-2026-07-10.json").exists()


# --- quote.close is split-adjusted: the nominal series is rebuilt from events.splits ---

# NVDA around its 10-for-1 split (ex-date 2024-06-10), as Yahoo serves it: quote.close
# already divided by 10 before the ex-date.
_NVDA_TS = [1717767000, 1718026200]          # 2024-06-07, 2024-06-10 (13:30 UTC)


def _split(ts, num, den):
    return {str(ts): {"date": ts, "numerator": num, "denominator": den,
                      "splitRatio": f"{num:g}:{den:g}"}}


def test_parse_chart_rebuilds_nominal_before_a_split():
    raw = _raw(_NVDA_TS, adj=[120.35, 121.25], nominal=[120.888, 121.79])
    raw["chart"]["result"][0]["events"] = {"splits": _split(1718026200, 10.0, 1.0)}
    dates, closes, nominal = parse_chart(raw)
    assert dates == [date(2024, 6, 7), date(2024, 6, 10)]
    assert closes == [120.35, 121.25]                    # adjusted series untouched
    assert nominal[0] == 120.888 * 10                    # the ~$1,209 a live observer saw
    assert nominal[1] == 121.79                          # ex-date bar is post-split already


def test_parse_chart_compounds_every_later_split_and_handles_reverse_splits():
    ts = [86400 * d for d in (10, 20, 30, 40)]
    raw = _raw(ts, adj=[1.0] * 4, nominal=[5.0, 5.0, 5.0, 5.0])
    raw["chart"]["result"][0]["events"] = {"splits": {
        **_split(86400 * 20, 2.0, 1.0), **_split(86400 * 40, 1.0, 4.0)}}
    _, _, nominal = parse_chart(raw)
    assert nominal == [5.0 * 2 / 4, 5.0 / 4, 5.0 / 4, 5.0]


def test_parse_splits_skips_malformed_events():
    from shortlist.backtest.prices import parse_splits
    raw = _raw([86400], adj=[1.0], nominal=[1.0])
    raw["chart"]["result"][0]["events"] = {"splits": {
        "a": {"date": 86400 * 5, "numerator": 3.0, "denominator": 2.0},
        "b": {"date": 86400 * 6, "numerator": 0.0, "denominator": 1.0},
        "c": {"date": None, "numerator": 2.0, "denominator": 1.0},
        "d": "junk"}}
    assert parse_splits(raw) == [(date(1970, 1, 6), 1.5)]


def _split_hist():
    # One 4-for-1 split, ex-date 2020-01-03. Nominal closes are the true prices.
    return PriceHistory("X", [date(2020, 1, 2), date(2020, 1, 3)], [25.0, 26.0],
                        nominal_closes=[100.0, 26.0], splits=[(date(2020, 1, 3), 4.0)])


def test_split_ratio_is_directional():
    h = _split_hist()
    assert h.split_ratio(date(2020, 1, 1), date(2020, 1, 5)) == 4.0
    assert h.split_ratio(date(2020, 1, 5), date(2020, 1, 1)) == 0.25
    assert h.split_ratio(date(2020, 1, 3), date(2020, 1, 5)) == 1.0   # ex-date is (a, b]
    assert h.split_ratio(date(2020, 1, 2), date(2020, 1, 3)) == 4.0


def test_nominal_price_on_states_the_price_on_the_target_dates_share_basis():
    h = _split_hist()
    # Target 2020-01-02 is pre-split: a nearest bar after the ex-date is scaled back up.
    assert h.nominal_price_on(date(2020, 1, 2)) == 100.0
    assert PriceHistory("X", [date(2020, 1, 3)], [26.0], nominal_closes=[26.0],
                        splits=[(date(2020, 1, 3), 4.0)]
                        ).nominal_price_on(date(2020, 1, 1)) == 104.0
    assert h.nominal_close_asof(date(2020, 1, 4)) == 26.0


def test_fetch_history_requests_split_events_and_ignores_pre_split_caches(tmp_path):
    seen = {}

    class _Client:
        async def get(self, url, *a, params=None, **k):
            seen.update(params or {})
            raw = _raw(_NVDA_TS, adj=[120.35, 121.25], nominal=[120.888, 121.79])
            raw["chart"]["result"][0]["events"] = {"splits": _split(1718026200, 10.0, 1.0)}
            return _FakeResp(raw)

    # A cache file from before split events were requested carries no events key.
    (tmp_path / "NVDA-fullhist-2026-12-16.json").write_text(
        '{"chart": {"result": [{"timestamp": [1717767000], "indicators": '
        '{"adjclose": [{"adjclose": [1.0]}], "quote": [{"close": [1.0]}]}}]}}')
    h = asyncio.run(fetch_history("NVDA", _Client(), cache_dir=str(tmp_path),
                                  today="2026-12-16"))
    assert seen.get("events") == "splits"
    assert h.nominal_closes[0] == 120.888 * 10
    assert h.splits == [(date(2024, 6, 10), 10.0)]


def test_parse_splits_skips_an_out_of_range_timestamp():
    from shortlist.backtest.prices import parse_splits
    raw = _raw([86400], adj=[1.0], nominal=[1.0])
    raw["chart"]["result"][0]["events"] = {"splits": {
        "a": {"date": 1e20, "numerator": 2.0, "denominator": 1.0},
        "b": {"date": 86400 * 5, "numerator": 2.0, "denominator": 1.0}}}
    assert parse_splits(raw) == [(date(1970, 1, 6), 2.0)]


def _jump_hist(closes):
    d0 = date(2020, 1, 1)
    return PriceHistory("BAD", [d0 + timedelta(days=30 * i) for i in range(len(closes))], closes)


def test_forward_return_abstains_across_a_broken_series_day():
    h = _jump_hist([3.0, 0.1, 0.1, 31.0, 34.0, 37.0])      # a relisting joined to old equity
    assert h.forward_return(date(2020, 1, 1), 1) is not None   # before the jump
    assert h.forward_return(date(2020, 1, 1), 5) is None       # 12x that looks real
    assert h.forward_return(date(2020, 3, 1), 1) is None       # the jump day itself
    assert h.forward_return(date(2020, 3, 31), 1) == pytest.approx(34.0 / 31.0 - 1.0)


def test_forward_return_keeps_a_real_crash_and_a_large_real_gain():
    h = _jump_hist([100.0, 15.0, 60.0])                    # -85% day, then a 4x day
    assert h.forward_return(date(2020, 1, 1), 1) == pytest.approx(-0.85)
    assert h.forward_return(date(2020, 1, 31), 1) == pytest.approx(3.0)
