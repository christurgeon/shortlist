"""The Alpha Vantage client: budget, notice classification, caching and health records.
Hermetic: every request goes to an httpx.MockTransport."""
import json
import threading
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


MINUTE_TEXT = ("Thank you for using Alpha Vantage! Your API key's rate limit is 75 requests per "
               "minute. Please subscribe to a higher plan to raise the limit.")
BURST_TEXT = ("Thank you for using Alpha Vantage! Please consider spreading out your free API "
              "requests more sparingly (1 request per second). You may subscribe to any of the "
              "premium plans to lift the free key rate limit (25 requests per day).")


class _Clock:
    def __init__(self, t: float = 1_000_000.0):
        self.t, self.slept = t, []

    def __call__(self) -> float:
        return self.t

    def sleep(self, s: float) -> None:
        self.slept.append(s)
        self.t += s


def _client(tmp_path, bodies, *, cache=None, budget=25, key="KEY123", status=200, clock=None):
    seen = []

    def handler(req):
        seen.append(dict(req.url.params))
        return httpx.Response(status, json=bodies[min(len(seen), len(bodies)) - 1])

    cfg = {**av.config_block({}), "daily_budget": budget, "min_interval_s": 0.0,
           "budget_path": str(tmp_path / "budget.json"),
           "health_path": str(tmp_path / "health.json")}
    clock = clock or _Clock()
    c = av.Client(cfg, key=key, transport=httpx.MockTransport(handler),
                  cache=cache or NoOpCache(), now=lambda: NOW, clock=clock, sleep=clock.sleep)
    return c, seen


def _state(tmp_path, name="budget.json"):
    return json.loads((tmp_path / name).read_text())


def _health(tmp_path):
    return json.loads((tmp_path / "health.json").read_text())["alphavantage"]


def test_estimates_parse_and_record_ok(tmp_path):
    c, seen = _client(tmp_path, [ESTIMATES])
    r = c.earnings_estimates("msft")
    assert r.status == av.OK and len(r.rows) == 6
    assert seen[0]["function"] == "EARNINGS_ESTIMATES" and seen[0]["symbol"] == "MSFT"
    assert _health(tmp_path)["status"] == "ok"


def test_a_daily_limit_answer_backs_off_and_is_not_alerted(tmp_path):
    c, seen = _client(tmp_path, [{"Information": QUOTA_TEXT}, ESTIMATES])
    assert c.earnings_estimates("MSFT").status == av.QUOTA
    r = c.earnings_estimates("MSFT")
    assert r.status == av.QUOTA and "vendor limit" in r.detail and len(seen) == 1
    assert _health(tmp_path)["status"] == "quota"
    assert source_health.pending_alerts(path=str(tmp_path / "health.json"), now=NOW) == []


def test_a_daily_limit_answer_is_probed_again_each_hour(tmp_path):
    clock = _Clock()
    q = {"Information": QUOTA_TEXT}
    c, seen = _client(tmp_path, [q, q, ESTIMATES, ESTIMATES], clock=clock)
    assert c.earnings_estimates("A").status == av.QUOTA and len(seen) == 1
    clock.t += 59 * 60
    assert c.earnings_estimates("B").status == av.QUOTA and len(seen) == 1
    clock.t += 2 * 60                                   # one probe, the limit again
    assert c.earnings_estimates("C").status == av.QUOTA and len(seen) == 2
    clock.t += 30 * 60
    assert c.earnings_estimates("D").status == av.QUOTA and len(seen) == 2
    clock.t += 31 * 60                                  # the probe passes
    assert c.earnings_estimates("E").status == av.OK and len(seen) == 3
    assert c.earnings_estimates("F").status == av.OK and len(seen) == 4
    assert "backoff_until" not in _state(tmp_path)


def test_only_one_probe_goes_out_after_the_interval(tmp_path):
    clock = _Clock()
    b = av.DailyBudget(str(tmp_path / "b.json"), 25, min_interval_s=0.0, clock=clock,
                       sleep=clock.sleep)
    b.back_off(NOW, 3600)
    clock.t += 3601
    assert b.acquire(NOW) is None
    assert "vendor limit" in b.acquire(NOW)


def test_a_vendor_back_off_outlives_the_utc_day(tmp_path):
    clock = _Clock()
    b = av.DailyBudget(str(tmp_path / "b.json"), 25, min_interval_s=0.0, clock=clock,
                       sleep=clock.sleep)
    b.back_off(datetime(2026, 12, 14, 23, 50, tzinfo=timezone.utc), 3600)
    clock.t += 20 * 60
    assert b.acquire(datetime(2026, 12, 15, 0, 10, tzinfo=timezone.utc)) is not None


def test_an_old_exhausted_state_file_blocks_one_interval_from_its_last_request(tmp_path):
    clock = _Clock()
    (tmp_path / "b.json").write_text(json.dumps(
        {"day": "2026-12-14", "used": 3, "exhausted": True, "empty": {}, "last": clock.t}))
    b = av.DailyBudget(str(tmp_path / "b.json"), 25, min_interval_s=0.0, clock=clock,
                       sleep=clock.sleep)
    clock.t += 30 * 60
    assert "vendor limit" in b.acquire(NOW)
    clock.t += 31 * 60
    assert b.acquire(NOW) is None
    state = _state(tmp_path, "b.json")
    assert state["used"] == 4 and "exhausted" not in state


def test_a_per_minute_answer_waits_a_minute_and_retries_once(tmp_path):
    assert av.classify_message({"Information": MINUTE_TEXT})[0] == av.RATE
    clock = _Clock()
    minute = {"Information": MINUTE_TEXT}
    c, seen = _client(tmp_path, [minute, ESTIMATES], clock=clock)
    assert c.earnings_estimates("MSFT").status == av.OK and len(seen) == 2
    assert clock.slept == [60] and "backoff_until" not in _state(tmp_path)
    c, seen = _client(tmp_path, [minute, minute, ESTIMATES], clock=clock)
    assert c.earnings_estimates("KO").status == av.QUOTA and len(seen) == 2
    assert _health(tmp_path)["status"] == "quota"
    assert _state(tmp_path)["backoff_until"] == pytest.approx(clock.t + 60)


def test_the_free_tier_daily_cap_stops_requests(tmp_path):
    c, seen = _client(tmp_path, [ESTIMATES], budget=2)
    assert [c.earnings_estimates(t).status for t in ("A", "B", "C")] == [av.OK, av.OK, av.QUOTA]
    assert len(seen) == 2


@pytest.mark.parametrize("cap", [None, 0])
def test_a_paid_plan_config_has_no_daily_cap(tmp_path, cap):
    cfg = av.config_block({"alphavantage": {"daily_budget": cap, "min_interval_s": 0.8}})
    clock = _Clock()
    b = av.DailyBudget(str(tmp_path / "b.json"), cfg["daily_budget"],
                       min_interval_s=cfg["min_interval_s"], clock=clock, sleep=clock.sleep)
    assert all(b.acquire(NOW) is None for _ in range(100))
    assert _state(tmp_path, "b.json")["used"] == 100
    assert clock.slept and max(clock.slept) == pytest.approx(0.8)


def test_the_config_block_carries_the_pacing_and_retry_defaults():
    cfg = av.config_block({})
    assert cfg["daily_budget"] == 25 and cfg["min_interval_s"] == 1.2
    assert cfg["rate_retry_s"] == 60 and cfg["quota_retry_s"] == 3600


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

    cfg = {**av.config_block({}), "min_interval_s": 0.0, "budget_path": str(tmp_path / "b.json"),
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
    assert "backoff_until" not in _state(tmp_path)
    c, seen = _client(tmp_path, [{"Information": BURST_TEXT}] * 2 + [ESTIMATES])
    assert c.earnings_estimates("KO").status == av.ERROR and len(seen) == 2
    assert c.earnings_estimates("KO").status == av.OK


def test_requests_are_spaced_through_the_shared_file(tmp_path):
    t, slept = [100.0], []
    b = av.DailyBudget(str(tmp_path / "b.json"), 25, min_interval_s=1.2, clock=lambda: t[0],
                       sleep=slept.append)
    other = av.DailyBudget(str(tmp_path / "b.json"), 25, min_interval_s=1.2,
                           clock=lambda: t[0], sleep=slept.append)
    assert b.acquire(NOW) is None and slept == []
    t[0] += 0.2
    assert other.acquire(NOW) is None and slept == [pytest.approx(1.0)]


def _no_sleep(_s):
    return None


def _take_many(path, n, out):
    b = av.DailyBudget(path, 25, min_interval_s=0.0, sleep=_no_sleep)
    out.put(sum(b.acquire(NOW) is None for _ in range(n)))


def test_the_budget_holds_across_processes(tmp_path):
    import multiprocessing as mp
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
    b = av.DailyBudget(str(tmp_path / "b.json"), 25, min_interval_s=0.0, sleep=lambda s: None)
    tomorrow = datetime(2026, 12, 15, 0, 1, tzinfo=timezone.utc)
    assert b.acquire(tomorrow) is None
    b.mark_empty("k", NOW)
    state = _state(tmp_path, "b.json")
    assert state["day"] == "2026-12-15" and state["used"] == 1 and state["empty"] == {}


def test_default_paths_are_outside_the_checkout():
    assert av._DEFAULTS["budget_path"].startswith("~/")
    assert av._DEFAULTS["health_path"].startswith("~/")


def test_a_background_request_leaves_the_reserve_for_deep(tmp_path):
    b = av.DailyBudget(str(tmp_path / "b.json"), 25, min_interval_s=0.0, sleep=_no_sleep)
    assert all(b.acquire(NOW, reserve=10) is None for _ in range(15))
    refusal = b.acquire(NOW, reserve=10)
    assert refusal and "reserve" in refusal
    assert b.acquire(NOW) is None
    assert _state(tmp_path, "b.json")["used"] == 16


@pytest.mark.parametrize("cap", [None, 0])
def test_the_reserve_does_nothing_without_a_daily_cap(tmp_path, cap):
    b = av.DailyBudget(str(tmp_path / "b.json"), cap, min_interval_s=0.0, sleep=_no_sleep)
    assert all(b.acquire(NOW, reserve=10) is None for _ in range(40))
    assert b.remaining(NOW) is None


def test_remaining_counts_the_utc_day(tmp_path):
    b = av.DailyBudget(str(tmp_path / "b.json"), 25, min_interval_s=0.0, sleep=_no_sleep)
    for _ in range(3):
        b.acquire(NOW)
    assert b.remaining(NOW) == 22
    assert b.remaining(datetime(2026, 12, 15, 1, tzinfo=timezone.utc)) == 25


def test_a_background_client_stops_at_the_reserve_that_deep_shares(tmp_path):
    bg, seen = _client(tmp_path, [ESTIMATES], budget=12)
    bg.budget.reserve = 10
    deep, _ = _client(tmp_path, [ESTIMATES], budget=12)
    assert deep.earnings_estimates("A").status == av.OK
    assert bg.earnings_estimates("B").status == av.OK
    assert bg.earnings_estimates("C").status == av.QUOTA
    assert deep.earnings_estimates("D").status == av.OK


def test_the_background_reserve_comes_from_config():
    assert av.background_reserve(av.config_block({})) == 10
    assert av.background_reserve(av.config_block({"alphavantage": {"reserve_for_deep": 4}})) == 4
    for cap in (None, 0):
        assert av.background_reserve(av.config_block({"alphavantage": {"daily_budget": cap}})) == 0


def _probing(tmp_path, clock, bodies, status=200):
    """A client whose next request is the probe after an expired daily-limit back-off."""
    c, seen = _client(tmp_path, bodies, clock=clock, status=status)
    c.budget.back_off(NOW, 3600)
    clock.t += 3601
    return c, seen


@pytest.mark.parametrize("status", [500, 503])
def test_a_probe_with_a_bad_http_status_lets_the_next_request_probe(tmp_path, status):
    clock = _Clock()
    c, seen = _probing(tmp_path, clock, [{}], status=status)
    assert c.earnings_estimates("A").status == av.ERROR and len(seen) == 1
    assert c.earnings_estimates("B").status == av.ERROR and len(seen) == 2
    assert "probe_until" not in _state(tmp_path)


def test_a_probe_with_a_network_error_lets_the_next_request_probe(tmp_path):
    clock, calls = _Clock(), []

    def handler(req):
        calls.append(1)
        if len(calls) == 1:
            raise httpx.ReadTimeout("slow")
        return httpx.Response(200, json=ESTIMATES)

    cfg = {**av.config_block({}), "min_interval_s": 0.0, "budget_path": str(tmp_path / "b.json"),
           "health_path": str(tmp_path / "health.json")}
    c = av.Client(cfg, key="KEY123", transport=httpx.MockTransport(handler), cache=NoOpCache(),
                  now=lambda: NOW, clock=clock, sleep=clock.sleep)
    c.budget.back_off(NOW, 3600)
    clock.t += 3601
    assert c.earnings_estimates("A").status == av.ERROR
    assert c.earnings_estimates("B").status == av.OK and len(calls) == 2
    assert "backoff_until" not in _state(tmp_path, "b.json")


def test_a_throttled_probe_still_gets_its_retry(tmp_path):
    clock = _Clock()
    c, seen = _probing(tmp_path, clock, [{"Information": BURST_TEXT}, ESTIMATES])
    assert c.earnings_estimates("A").status == av.OK and len(seen) == 2
    assert "backoff_until" not in _state(tmp_path)


def test_a_probe_answered_with_the_limit_still_holds_the_back_off(tmp_path):
    clock = _Clock()
    c, seen = _probing(tmp_path, clock, [{"Information": QUOTA_TEXT}, ESTIMATES])
    assert c.earnings_estimates("A").status == av.QUOTA
    assert c.earnings_estimates("B").status == av.QUOTA and len(seen) == 1


def test_end_probe_keeps_a_back_off_set_by_another_caller(tmp_path):
    clock = _Clock()
    path = str(tmp_path / "b.json")
    a = av.DailyBudget(path, 25, min_interval_s=0.0, clock=clock, sleep=clock.sleep)
    b = av.DailyBudget(path, 25, min_interval_s=0.0, clock=clock, sleep=clock.sleep)
    a.back_off(NOW, 3600)
    clock.t += 3601
    assert a.acquire(NOW) is None                       # a probes
    b.back_off(NOW, 60)                                 # b gets a per-minute notice
    a.end_probe(NOW)
    assert "vendor limit" in a.acquire(NOW)
    assert json.loads((tmp_path / "b.json").read_text())["backoff_until"] == clock.t + 60


def test_end_probe_releases_only_the_callers_own_probe(tmp_path):
    clock = _Clock()
    path = str(tmp_path / "b.json")
    a = av.DailyBudget(path, 25, min_interval_s=0.0, clock=clock, sleep=clock.sleep)
    b = av.DailyBudget(path, 25, min_interval_s=0.0, clock=clock, sleep=clock.sleep)
    assert b.acquire(NOW) is None                       # an ordinary request, no probe
    a.back_off(NOW, 3600)
    clock.t += 3601
    assert a.acquire(NOW) is None                       # a probes
    b.end_probe(NOW)                                    # b's request fails: not b's probe
    assert "vendor limit" in b.acquire(NOW)


def test_end_probe_without_a_probe_touches_no_file(tmp_path):
    b = av.DailyBudget(str(tmp_path / "b.json"), 25, min_interval_s=0.0)
    b.end_probe(NOW)
    assert not (tmp_path / "b.json").exists()


def test_a_probe_marker_survives_the_utc_day(tmp_path):
    clock = _Clock()
    b = av.DailyBudget(str(tmp_path / "b.json"), 25, min_interval_s=0.0, clock=clock,
                       sleep=clock.sleep)
    b.back_off(NOW, 3600)
    clock.t += 3601
    assert b.acquire(NOW) is None
    b.end_probe(NOW.replace(day=15))
    assert b.acquire(NOW.replace(day=15)) is None


def test_a_transcript_for_another_quarter_is_refused_and_not_cached(tmp_path):
    cache = HttpCache(tmp_path / "cache")
    wrong = {**TRANSCRIPT, "quarter": "2026Q4"}
    c, seen = _client(tmp_path, [wrong, wrong], cache=cache)
    r = c.transcript("MSFT", "2027Q1")
    assert r.status == av.SCHEMA and "2026Q4" in r.detail
    assert c.transcript("MSFT", "2027Q1").status == av.SCHEMA and len(seen) == 2
    assert _health(tmp_path)["status"] == av.SCHEMA


def test_a_transcript_with_the_quarter_or_without_one_is_accepted(tmp_path):
    for body in ({**TRANSCRIPT, "quarter": " 2027q1 "},
                 {k: v for k, v in TRANSCRIPT.items() if k != "quarter"}):
        c, _ = _client(tmp_path, [body])
        assert c.transcript("MSFT", "2027Q1").status == av.OK


def test_a_stalled_request_is_an_error_at_the_deadline(tmp_path):
    c, _ = _client(tmp_path, [ESTIMATES])
    release = threading.Event()
    c.cfg["timeout"] = 0.1
    c.transport = httpx.MockTransport(lambda req: release.wait(5) and httpx.Response(200, json={}))
    r = c.earnings_estimates("MSFT")
    release.set()
    assert (r.status, r.detail) == (av.ERROR, "the request is over the deadline")
