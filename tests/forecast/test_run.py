"""The nightly run: order, limits, quota stops and what gets stored."""
import json
from datetime import date, datetime, timedelta, timezone

import pytest

from shortlist import alphavantage as av
from shortlist.forecast import rules, run, store
from shortlist.forecast.model import Forecast
from shortlist.forecast.prices import Quotes
from shortlist.forecast.target import Filing, Target

TODAY = date(2027, 2, 20)
NOW = datetime(2027, 2, 20, 20, 45, tzinfo=timezone.utc)


def _target(t, key="2027-03"):
    p = Filing("10-K", date(2027, 2, 1), date(2026, 12, 31), f"{t}-k", ())
    r = Filing("8-K", date(2027, 1, 28), None, f"{t}-r", ("2.02",))
    return Target(t, key, "2026-12", p, r)


class Budget:
    def __init__(self, remaining=None, reserve=0):
        self.left, self.reserve = remaining, reserve

    def remaining(self, now):
        return self.left


class Client:
    def __init__(self, status=av.OK, budget=None, date_="2027-03-31"):
        self.asked, self.status, self.date = [], status, date_
        self.budget = budget or Budget()

    def earnings_estimates(self, t):
        self.asked.append(t)
        rows = [{"date": self.date, "horizon": "fiscal quarter", "eps_estimate_average": "2.00",
                 "eps_estimate_average_7_days_ago": "1.99", "eps_estimate_average_30_days_ago": "1.95",
                 "eps_estimate_analyst_count": "20", "eps_estimate_revision_up_trailing_30_days": "3",
                 "eps_estimate_revision_down_trailing_30_days": "1"}]
        return av.Result(self.status, rows if self.status == av.OK else [], detail="x")


def _quotes(*a, **k):
    days = [TODAY - timedelta(days=i) for i in range(300, -1, -1)]
    return Quotes([(d, 45.0) for d in days], [])


class Model:
    def __init__(self, fail=False):
        self.calls, self.fail = [], fail

    def __call__(self, target, text, *, run, timeout_s):
        self.calls.append(target.ticker)
        if self.fail:
            return None, "model call failed: timeout"
        return Forecast(2.1, "adjusted", None, None, "r", rules.MODEL, 0.2, "s" * 64), ""


def _go(tmp_path, *, panel=("AAA", "BBB", "CCC"), targets=None, client=None, model=None,
        cfg=None, clock=None):
    targets = targets or {t: _target(t) for t in panel}
    client = client or Client()
    model = model or Model()
    config = {"forecast": {"output_root": str(tmp_path), "max_forecasts_per_run": 10,
                           "max_av_calls_per_run": None, "timeout_s": 300, "deadline_s": 3000,
                           **(cfg or {})}}
    rep = run.run_once(config, today=TODAY, now=NOW, panel=panel, client=client,
                       index=None, target_fn=lambda t, today, index: (targets.get(t), "" if targets.get(t) else "waiting"),
                       prices=_quotes, text=lambda target, band: ("MD&A text", [], ["a", "b"]),
                       model_fn=model, clock=clock or (lambda: 0.0), code_sha="abc")
    return rep, client, model


def test_a_forecast_is_stored_with_frozen_consensus_and_price(tmp_path):
    rep, client, _ = _go(tmp_path, panel=("AAA",))
    rec = json.loads((tmp_path / "AAA" / "2027-03.forecast.json").read_text())
    assert rec["schema"] == rules.SCHEMA and rec["forecast"]["eps"] == 2.1
    assert rec["consensus"]["average"] == 2.0 and rec["consensus"]["avg_7d"] == 1.99
    assert rec["price"] == {"close": 45.0, "date": "2027-02-19"}
    assert rec["accessions"] == ["a", "b"] and rec["code_sha"] == "abc"
    assert rec["target"]["key"] == "2027-03" and rep.forecasts == ["AAA"]


def test_a_stored_target_costs_nothing_on_a_rerun(tmp_path):
    _go(tmp_path, panel=("AAA",))
    rep, client, model = _go(tmp_path, panel=("AAA",))
    assert client.asked == [] and model.calls == [] and rep.skipped["AAA"] == "stored"


def test_targets_outside_the_window_are_skipped(tmp_path):
    rep, client, _ = _go(tmp_path, panel=("AAA",), targets={"AAA": _target("AAA", "2026-12")})
    assert client.asked == [] and "window" in rep.skipped["AAA"]


def test_the_reserve_stops_the_run_before_any_work(tmp_path):
    rep, client, model = _go(tmp_path, client=Client(budget=Budget(remaining=10, reserve=10)))
    assert client.asked == [] and model.calls == [] and "reserve" in rep.stop


def test_a_quota_answer_stops_the_run_and_no_forecast_is_stored(tmp_path):
    rep, client, model = _go(tmp_path, client=Client(status=av.QUOTA))
    assert client.asked == ["AAA"] and model.calls == [] and "quota" in rep.stop
    assert not list(tmp_path.glob("*/*.forecast.json"))


def test_no_cap_on_a_paid_plan(tmp_path):
    rep, client, _ = _go(tmp_path, client=Client(budget=Budget(remaining=None, reserve=0)))
    assert rep.forecasts == ["AAA", "BBB", "CCC"]


@pytest.mark.parametrize("cfg, n", [({"max_forecasts_per_run": 2}, 2), ({"max_av_calls_per_run": 1}, 1)])
def test_the_per_run_caps(tmp_path, cfg, n):
    rep, _, _ = _go(tmp_path, cfg=cfg)
    assert len(rep.forecasts) == n and rep.stop


def test_the_deadline_stops_before_a_name_that_could_overrun(tmp_path):
    t = iter([0.0, 0.0, 2700.0, 2700.0])
    rep, _, _ = _go(tmp_path, clock=lambda: next(t, 2700.0))
    assert rep.forecasts == ["AAA"] and "deadline" in rep.stop


def test_no_consensus_row_means_no_model_call(tmp_path):
    rep, _, model = _go(tmp_path, panel=("AAA",), client=Client(date_="2027-06-30"))
    assert model.calls == [] and "consensus" in rep.skipped["AAA"]


def test_failed_attempts_rotate_the_panel_and_give_up_after_five(tmp_path):
    model = Model(fail=True)
    rep, _, _ = _go(tmp_path, panel=("AAA", "BBB"), model=model, cfg={"max_forecasts_per_run": 10})
    assert rep.errors == {"AAA": "model call failed: timeout", "BBB": "model call failed: timeout"}
    assert store.attempts(tmp_path, "AAA")["2027-03"]["count"] == 1
    for _ in range(4):
        _go(tmp_path, panel=("AAA", "BBB"), model=model)
    rep, client, _ = _go(tmp_path, panel=("AAA",), model=model)
    assert "gave up" in rep.skipped["AAA"]


def test_the_panel_starts_with_the_oldest_attempt(tmp_path):
    store.note_attempt(tmp_path, "AAA", "2027-03", NOW - timedelta(days=1), ok=False)
    rep, client, _ = _go(tmp_path, panel=("AAA", "BBB"), cfg={"max_forecasts_per_run": 1})
    assert rep.forecasts == ["BBB"]


def test_a_price_failure_is_a_skip_and_costs_no_request(tmp_path):
    def boom(*a, **k):
        raise RuntimeError("HTTP 429")
    config = {"forecast": {"output_root": str(tmp_path)}}
    client = Client()
    rep = run.run_once(config, today=TODAY, now=NOW, panel=("AAA",), client=client, index=None,
                       target_fn=lambda t, today, index: (_target(t), ""), prices=boom,
                       text=lambda target, band: ("x", [], []), model_fn=Model(),
                       clock=lambda: 0.0, code_sha="abc")
    assert client.asked == [] and rep.skipped["AAA"] == "no price"


def test_store_refuses_to_overwrite(tmp_path):
    store.write_new(store.forecast_path(tmp_path, "AAA", "2027-03"), {"a": 1})
    with pytest.raises(FileExistsError):
        store.write_new(store.forecast_path(tmp_path, "AAA", "2027-03"), {"a": 2})
    assert json.loads(store.forecast_path(tmp_path, "AAA", "2027-03").read_text()) == {"a": 1}


def test_health_alarms_only_on_a_long_ready_gap_or_repeated_errors():
    state = {}
    rep = run.RunReport(ready=["AAA"])
    for d in range(20):
        state, alarm = run.update_health(state, rep, NOW + timedelta(days=d))
        assert not alarm
    state, alarm = run.update_health(state, rep, NOW + timedelta(days=22))
    assert alarm
    state, _ = run.update_health(state, run.RunReport(forecasts=["AAA"]), NOW)
    idle = run.RunReport()
    assert not run.update_health(state, idle, NOW + timedelta(days=60))[1]
    bad = run.RunReport(errors={"AAA": "x"})
    s = {}
    for i in range(3):
        s, alarm = run.update_health(s, bad, NOW + timedelta(days=i))
    assert alarm


def test_the_cli_does_nothing_while_disabled(tmp_path, capsys):
    import yaml

    from shortlist.forecast.cli import main
    cfg = tmp_path / "c.yaml"
    cfg.write_text(yaml.safe_dump({"forecast": {"enabled": False, "output_root": str(tmp_path)}}))
    assert main(["--config", str(cfg), "run"]) == 0
    assert "enabled is false" in capsys.readouterr().out
    assert not list(tmp_path.glob("*/*"))


def test_the_shipped_config_runs_the_panel_under_its_caps():
    from pathlib import Path

    from shortlist.config import load_config
    cfg = run.config_block(load_config(Path(__file__).parents[2] / "config.yaml"))
    assert cfg["enabled"] is True and cfg["max_forecasts_per_run"] == 10
    assert cfg["max_av_calls_per_run"] == 8
