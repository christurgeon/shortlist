"""The `shortlist-forecast` commands with every network and model call replaced. HOME points
at tmp_path because the settlement reads its EARNINGS cache under `~/.cache`."""
import json
from datetime import date, datetime, timedelta, timezone

import pytest

from shortlist import alphavantage as av
from shortlist.forecast import cli, inputs, model, panel, prices, rules, run, store, target
from shortlist.forecast.model import Forecast
from shortlist.forecast.prices import Quotes
from shortlist.forecast.target import Filing
from shortlist.research import filings

NOW = datetime(2027, 2, 20, 20, 45, tzinfo=timezone.utc)
TODAY = NOW.date()
TENK = Filing("10-K", date(2027, 2, 1), date(2026, 12, 31), "acc-k", ())
RELEASE = Filing("8-K", date(2027, 1, 28), None, "acc-r", ("2.02", "9.01"))
MDA = "Revenue grew 8%. We bought shares at an average of $41.20 per share."


class Client:
    def earnings_estimates(self, t):
        return av.Result(av.OK, [{"date": "2027-03-31", "horizon": "fiscal quarter",
                                  "eps_estimate_average": "2.00"}])

    def earnings(self, t):
        return av.Result(av.OK, [{"fiscalDateEnding": "2027-03-31", "reportedDate": "2027-04-25",
                                  "reportedEPS": "2.20", "estimatedEPS": "2.05"}])


class _Clock(datetime):
    @classmethod
    def now(cls, tz=None):
        return NOW


@pytest.fixture
def world(tmp_path, monkeypatch):
    """The replaced edges; a test changes an entry to change what the command sees."""
    w = {"index": [TENK, RELEASE], "identity": 0, "model": [], "forecast": (
            Forecast(2.1, "adjusted", None, None, "r", rules.MODEL, 0.2, "s" * 64), ""),
         "quotes": Quotes([(TODAY - timedelta(days=i), 45.0) for i in range(300, -1, -1)], []),
         "text": lambda f: MDA if f.form == "10-K" else "Diluted EPS was $2.20."}

    def identity():
        w["identity"] += 1

    def forecast(tg, text, *, run, timeout_s):
        w["model"].append((tg.ticker, text))
        return w["forecast"]

    real_build = inputs.build_input
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setattr(cli, "datetime", _Clock)
    monkeypatch.setattr(cli, "utc_today", lambda: TODAY)
    monkeypatch.setattr(cli, "_client", lambda config: Client())
    monkeypatch.setattr(cli, "_code_sha", lambda: "abc")
    monkeypatch.setattr(filings, "require_identity", identity)
    monkeypatch.setattr(panel, "PANEL", ("AAA",))
    monkeypatch.setattr(target, "edgar_index", lambda t: w["index"])
    monkeypatch.setattr(prices, "fetch", lambda t, start, end: w["quotes"])
    monkeypatch.setattr(inputs, "edgar_text", lambda f: w["text"](f))
    # `build_input` binds the real `edgar_text` as a default argument, so pass the fake one.
    monkeypatch.setattr(inputs, "build_input",
                        lambda tg, band: real_build(tg, band, fetch=lambda f: w["text"](f)))
    monkeypatch.setattr(model, "forecast", forecast)
    return w


def _run(root, *, enabled=True):
    config = {"alphavantage": {"enabled": enabled}, "forecast": {"output_root": str(root)}}
    return cli._run(config, run.config_block(config))


def test_run_forecasts_then_settles_and_saves_its_state(tmp_path, world, capsys):
    root = tmp_path / "f"
    assert _run(root) == 0
    rec = json.loads(store.forecast_path(root, "AAA", "2027-03").read_text())
    assert rec["code_sha"] == "abc" and rec["accessions"] == ["acc-k", "acc-r"]
    [(ticker, text)] = world["model"]
    assert ticker == "AAA" and "Revenue grew" in text and "41.20" not in text
    out = capsys.readouterr().out
    assert "1 made" in out and "1 pending" in out       # the settle pass saw the new record
    state = store.read_state(root, run.STATE_FILE)
    assert state["last_forecast"] == NOW.isoformat()
    assert state["last_run"] == {"at": NOW.isoformat(), "forecasts": ["AAA"], "ready": ["AAA"],
                                 "errors": {}, "skipped": {}, "stop": "", "av_calls": 1,
                                 "cost_usd": 0.2}
    assert world["identity"] == 1


def test_run_prints_skips_and_makes_no_forecast_without_a_target(tmp_path, world, capsys):
    world["index"] = []
    assert _run(tmp_path / "f") == 0
    assert "AAA    skipped no 10-Q or 10-K" in capsys.readouterr().out
    assert world["model"] == []


def test_run_exits_1_on_an_alarm_and_redacts_the_error(tmp_path, world, capsys):
    root = tmp_path / "f"
    store.write_state(root, run.STATE_FILE, {"error_runs": run.ERROR_ALARM_RUNS - 1})
    world["forecast"] = (None, "failed: https://x.test/?apikey=SECRETKEY")
    assert _run(root) == 1
    out, err = capsys.readouterr()
    assert "AAA    error" in out and "SECRETKEY" not in out
    assert "settle:" in out and "ALARM" in err          # an alarm does not stop the settle pass
    assert store.read_state(root, run.STATE_FILE)["error_runs"] == run.ERROR_ALARM_RUNS


def test_run_warns_when_the_commit_is_unknown(tmp_path, world, monkeypatch, capsys):
    monkeypatch.setattr(cli, "_code_sha", lambda: "")
    assert _run(tmp_path / "f") == 0
    assert "code commit is unknown" in capsys.readouterr().err


def test_run_does_nothing_without_alphavantage(tmp_path, world, capsys):
    assert _run(tmp_path / "f", enabled=False) == 0
    assert "alphavantage.enabled is false" in capsys.readouterr().out
    assert not (tmp_path / "f").exists()


def _filed(day, form="8-K", items=("2.02",)):
    return Filing(form, day, None, day.isoformat(), items)


@pytest.mark.parametrize("index, reported, expected", [
    ([_filed(date(2027, 4, 27)), _filed(date(2027, 4, 25))], date(2027, 4, 25), "2027-04-25"),
    ([_filed(date(2027, 4, 30))], date(2027, 4, 25), "2027-04-30"),
    ([_filed(date(2027, 5, 1))], date(2027, 4, 25), ""),
    ([_filed(date(2027, 3, 31))], date(2027, 4, 25), ""),
    ([_filed(date(2027, 4, 25), items=("8.01",))], date(2027, 4, 25), ""),
    ([_filed(date(2027, 4, 25), form="10-Q")], date(2027, 4, 25), ""),
    ([_filed(date(2027, 4, 25))], None, ""),
], ids=["earliest", "five-days-late", "six-days-late", "in-quarter", "other-item", "not-8-K",
        "no-report-date"])
def test_release_text_picks_the_earnings_release_of_the_quarter(world, index, reported, expected):
    world["index"], world["text"] = index, lambda f: f.accession
    assert cli._release_text("AAA", "2027-03", reported) == expected


def test_settle_scores_a_due_forecast_and_checks_the_exhibit(tmp_path, world):
    root = tmp_path / "f"
    _run(root)
    world["index"] = [_filed(date(2027, 4, 25))]
    rep = cli._settle({"forecast": {"output_root": str(root)}}, NOW + timedelta(days=71))
    settled = json.loads(store.settlement_path(root, "AAA", "2027-03").read_text())
    assert rep.scored == 1 and settled["status"] == "scored" and settled["reported_eps"] == 2.2
    assert settled["exhibit_match"] is True


def test_inputs_prints_the_target_and_the_redacted_text(world, capsys):
    assert cli._inputs("aaa") == 0
    out = capsys.readouterr().out
    assert "target 2027-03 (last 2026-12); periodic 10-K acc-k; release acc-r" in out
    assert "band: 22.50 to 90.00; removed 1 units" in out
    assert "REMOVED: We bought shares at an average of $41.20" in out
    assert "Revenue grew 8%." in out
    assert world["model"] == []


@pytest.mark.parametrize("change, message", [
    ({"index": []}, "no target: no 10-Q or 10-K"),
    ({"quotes": Quotes()}, "no forecast: no price"),
    ({"text": lambda f: ""}, "(no MD&A)"),
])
def test_inputs_says_why_there_is_no_input(world, capsys, change, message):
    world.update(change)
    assert cli._inputs("AAA") == 0
    assert message in capsys.readouterr().out
