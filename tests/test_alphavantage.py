"""The Alpha Vantage client: budget, notice classification, caching and health records.
Hermetic: every request goes to an httpx.MockTransport."""
import json
from datetime import datetime, timezone
from pathlib import Path

import httpx
import pytest

from shortlist import alphavantage as av
from shortlist import source_health
from shortlist.cache import HttpCache, NoOpCache

FIX = Path(__file__).parent / "fixtures" / "alphavantage"
ESTIMATES = json.loads((FIX / "estimates_msft.json").read_text())
TRANSCRIPT = json.loads((FIX / "transcript_synthetic.json").read_text())
NOW = datetime(2026, 12, 14, 9, tzinfo=timezone.utc)
QUOTA_TEXT = ("Thank you for using Alpha Vantage! Our standard API rate limit is 25 requests per "
              "day. Please subscribe to any of the premium plans to remove daily rate limits.")


BURST_TEXT = ("Thank you for using Alpha Vantage! Please consider spreading out your free API "
              "requests more sparingly (1 request per second). You may subscribe to any of the "
              "premium plans to lift the free key rate limit (25 requests per day).")


@pytest.fixture(autouse=True)
def _no_spacing(monkeypatch):
    monkeypatch.setattr(av, "MIN_INTERVAL_S", 0.0)


def _client(tmp_path, bodies, *, cache=None, budget=25, key="KEY123", status=200):
    seen = []

    def handler(req):
        seen.append(dict(req.url.params))
        return httpx.Response(status, json=bodies[min(len(seen), len(bodies)) - 1])

    cfg = {**av.config_block({}), "daily_budget": budget,
           "budget_path": str(tmp_path / "budget.json"),
           "health_path": str(tmp_path / "health.json")}
    c = av.Client(cfg, key=key, transport=httpx.MockTransport(handler),
                  cache=cache or NoOpCache(), now=lambda: NOW)
    return c, seen


def _health(tmp_path):
    return json.loads((tmp_path / "health.json").read_text())["alphavantage"]


def test_estimates_parse_and_record_ok(tmp_path):
    c, seen = _client(tmp_path, [ESTIMATES])
    r = c.earnings_estimates("msft")
    assert r.status == av.OK and len(r.rows) == 6
    assert seen[0]["function"] == "EARNINGS_ESTIMATES" and seen[0]["symbol"] == "MSFT"
    assert _health(tmp_path)["status"] == "ok"


def test_quota_notice_with_http_200_exhausts_the_day_and_is_not_alerted(tmp_path):
    c, seen = _client(tmp_path, [{"Information": QUOTA_TEXT}, ESTIMATES])
    assert c.earnings_estimates("MSFT").status == av.QUOTA
    assert c.earnings_estimates("MSFT").status == av.QUOTA      # no second request
    assert len(seen) == 1
    assert _health(tmp_path)["status"] == "quota"


def test_premium_and_key_notices_are_denied(tmp_path):
    for text in ("This is a premium endpoint.", "the parameter apikey is invalid or missing"):
        assert av.classify_message({"Information": text})[0] == av.DENIED
    assert av.classify_message({"Error Message": "Invalid API call."})[0] == av.ERROR
    assert av.classify_message({"Information": QUOTA_TEXT})[0] == av.QUOTA
    assert av.classify_message({"estimates": []}) is None


def test_budget_is_shared_across_clients(tmp_path):
    a, seen = _client(tmp_path, [ESTIMATES], budget=1)
    b, _ = _client(tmp_path, [ESTIMATES], budget=1)
    assert a.earnings_estimates("MSFT").status == av.OK
    r = b.earnings_estimates("KO")
    assert r.status == av.QUOTA and "local daily budget" in r.detail


def test_empty_answers_are_healthy_and_never_cached(tmp_path):
    cache = HttpCache(str(tmp_path / "http.sqlite"))
    c, seen = _client(tmp_path, [{}, {"symbol": "MSFT", "quarter": "2027Q4", "transcript": []}],
                      cache=cache)
    assert c.earnings_estimates("ZZZZ").status == av.EMPTY
    assert c.transcript("MSFT", "2027Q4").status == av.EMPTY
    assert c.transcript("MSFT", "2027Q4").status == av.EMPTY    # remembered for the day
    assert len(seen) == 2
    assert _health(tmp_path)["status"] == "ok"


def test_a_valid_body_is_cached_so_a_repeat_costs_no_request(tmp_path):
    cache = HttpCache(str(tmp_path / "http.sqlite"))
    c, seen = _client(tmp_path, [TRANSCRIPT], cache=cache)
    assert c.transcript("TEST", "2027Q1").status == av.OK
    again = c.transcript("TEST", "2027Q1")
    assert again.status == av.OK and again.from_cache and len(seen) == 1


def test_a_changed_shape_is_schema_and_alerts(tmp_path):
    c, _ = _client(tmp_path, [{"symbol": "MSFT", "data": []}])
    assert c.earnings_estimates("MSFT").status == av.SCHEMA
    assert len(source_health.pending_alerts(path=str(tmp_path / "health.json"), now=NOW)) == 1


def test_http_errors_and_no_key(tmp_path):
    c, _ = _client(tmp_path, [{}], status=403)
    assert c.earnings_estimates("MSFT").status == av.DENIED
    c, seen = _client(tmp_path, [ESTIMATES], key="")
    assert c.earnings_estimates("MSFT").status == av.NO_KEY and seen == []


def test_a_network_error_never_carries_the_key(tmp_path):
    def boom(req):
        raise httpx.ConnectError(f"failed {req.url}")

    cfg = {**av.config_block({}), "budget_path": str(tmp_path / "b.json"),
           "health_path": str(tmp_path / "health.json")}
    c = av.Client(cfg, key="KEY123", transport=httpx.MockTransport(boom), cache=NoOpCache(),
                  now=lambda: NOW)
    r = c.earnings_estimates("MSFT")
    assert r.status == av.ERROR and "KEY123" not in r.detail
    assert "KEY123" not in (tmp_path / "health.json").read_text()


def test_a_burst_notice_is_retried_once_and_never_ends_the_day(tmp_path):
    assert av.classify_message({"Information": BURST_TEXT})[0] == av.THROTTLED
    c, seen = _client(tmp_path, [{"Information": BURST_TEXT}, ESTIMATES])
    assert c.earnings_estimates("MSFT").status == av.OK and len(seen) == 2
    assert json.loads((tmp_path / "budget.json").read_text())["exhausted"] is False
    c, seen = _client(tmp_path, [{"Information": BURST_TEXT}] * 2 + [ESTIMATES])
    assert c.earnings_estimates("KO").status == av.ERROR and len(seen) == 2
    assert c.earnings_estimates("KO").status == av.OK


def test_requests_are_spaced_through_the_shared_file(tmp_path, monkeypatch):
    monkeypatch.setattr(av, "MIN_INTERVAL_S", 1.2)
    t, slept = [100.0], []
    b = av.DailyBudget(str(tmp_path / "b.json"), 25, clock=lambda: t[0], sleep=slept.append)
    other = av.DailyBudget(str(tmp_path / "b.json"), 25, clock=lambda: t[0],
                           sleep=slept.append)
    assert b.take(NOW) and slept == []
    t[0] += 0.2
    assert other.take(NOW) and slept == [pytest.approx(1.0)]


def _no_sleep(_s):
    return None


def _take_many(path, n, out):
    b = av.DailyBudget(path, 25, sleep=_no_sleep)
    out.put(sum(b.take(NOW) for _ in range(n)))


def test_the_budget_holds_across_processes(tmp_path, monkeypatch):
    import multiprocessing as mp
    monkeypatch.setattr(av, "MIN_INTERVAL_S", 0.0)
    ctx = mp.get_context("spawn")
    out = ctx.Queue()
    procs = [ctx.Process(target=_take_many, args=(str(tmp_path / "b.json"), 20, out))
             for _ in range(4)]
    for p in procs:
        p.start()
    for p in procs:
        p.join(30)
    assert sum(out.get(timeout=5) for _ in procs) == 25


def test_a_notice_never_carries_the_key(tmp_path):
    notice = {"Information": "We have detected your API key as KEY123 and this is a premium "
                             "endpoint."}
    c, _ = _client(tmp_path, [notice])
    r = c.earnings_estimates("MSFT")
    assert r.status == av.DENIED and "KEY123" not in r.detail
    assert "KEY123" not in (tmp_path / "health.json").read_text()


def test_a_late_request_does_not_reset_a_newer_day(tmp_path):
    b = av.DailyBudget(str(tmp_path / "b.json"), 25, sleep=lambda s: None)
    tomorrow = datetime(2026, 12, 15, 0, 1, tzinfo=timezone.utc)
    assert b.take(tomorrow)
    b.exhaust(NOW)
    state = json.loads((tmp_path / "b.json").read_text())
    assert state["day"] == "2026-12-15" and state["used"] == 1 and not state["exhausted"]


def test_default_paths_are_outside_the_checkout():
    assert av._DEFAULTS["budget_path"].startswith("~/")
    assert av._DEFAULTS["health_path"].startswith("~/")
