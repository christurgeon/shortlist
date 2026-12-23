"""The /deep industry section beside a brief: when it runs, its sidecar, and what it leaves alone."""
import json
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from shortlist import research
from shortlist.models import ScoreCard, StockMetrics
from shortlist.research import cachekey, consensus, expectations, industry
from shortlist.research import industry_fetch as fetch
from shortlist.research.industry import GuidanceRow, IndustrySection
from shortlist.research.models import (FilingBundle, FilingText, Moat, QualitativeAssessment,
                                       ScreeningCall, Thesis)
from shortlist.research.prompt import _build_user_prompt

CARD = SimpleNamespace(ticker="INTU", composite=90.0, confidence=1.0, scored=True, gates=[],
                       passed=True, sic_bucket="unknown",
                       metrics=StockMetrics(ticker="INTU", name="Intuit", sic="7372"))


def _bundle(*a, **k):
    tenk = FilingText("INTU", "acc-1", "2026-09-01", business="b")
    return FilingBundle(tenk=tenk, primary_accession="acc-1", cache_key="acc-1",
                        filing_date="2026-09-01")


def _config(tmp_path, enabled=True, **industry_cfg):
    return {"research": {"output_root": str(tmp_path / "briefs"),
                         "industry": {"enabled": enabled, **industry_cfg}}}


def _shown(current="8% to 9%", **kw):
    return IndustrySection(industry.SHOWN, as_of="now", cost_usd=0.25, guidance=[GuidanceRow(
        "Total revenue", "revenue", "FY2027", "2027-07-31", "year", current, "9% to 10%", "cut",
        "not stated", "a quote of five whole words")], **kw)


@pytest.fixture
def stage(monkeypatch):
    """Stands in for the network and the model. `stage.section` is what the stage answers."""
    s = SimpleNamespace(section=_shown, runs=[], contexts=[])

    def fetch_section(card, bundle, config, *, deadline=None):
        s.runs.append(deadline)
        return s.section()

    monkeypatch.setattr(fetch, "fetch_section", fetch_section)
    monkeypatch.setattr(expectations, "add_context",
                        lambda section, card, rows, config: s.contexts.append(rows))
    return s


def _assessment(*a, **k):
    return QualitativeAssessment(
        ticker="INTU", as_of="2026-12-14", filing_accession="acc-1", filing_date="2026-09-01",
        model="m", cost_usd=0.5, moat=Moat(), thesis=Thesis(takeaway="t"), cache_key="acc-1",
        screening_call=ScreeningCall(stance="BUY", conviction="MEDIUM"))


def _run(config, **kw):
    (r,) = research.enrich([CARD], config, top_n=1, fetch=_bundle,
                           assess_fn=kw.pop("assess_fn", _assessment), **kw)
    return r


def _sidecar(r):
    return json.loads(fetch.sidecar_path(r.brief_path).read_text())


def test_off_is_a_no_op(tmp_path, stage):
    absent = _run({"research": {"output_root": str(tmp_path / "a")}})
    off = _run(_config(tmp_path, enabled=False))
    assert Path(off.brief_path).read_bytes() == Path(absent.brief_path).read_bytes()
    assert stage.runs == [] and not fetch.sidecar_path(off.brief_path).exists()
    assert off.cost_usd == 0.5


def test_on_writes_the_sidecar_and_the_block(tmp_path, stage):
    r = _run(_config(tmp_path))
    assert _sidecar(r)["guidance"][0]["change"] == "cut"
    md = Path(r.brief_path).read_text()
    assert industry.HEADING in md and "8% to 9%" in md
    assert r.cost_usd == 0.75
    # The brief's own record does not change.
    assert "industry" not in json.loads(Path(r.brief_path).with_suffix(".json").read_text())


def test_prompt_and_brief_key_are_identical_on_or_off(tmp_path):
    on, off = _config(tmp_path, model="other"), _config(tmp_path, enabled=False)
    assert cachekey.brief_key(_bundle(), CARD, config=on) == \
        cachekey.brief_key(_bundle(), CARD, config=off)
    card = ScoreCard("INTU", 90.0, *[None] * 7, metrics=CARD.metrics)
    prompt = _build_user_prompt(_bundle(), on, card)
    assert prompt and prompt == _build_user_prompt(_bundle(), off, card)


def test_result_is_reported_before_the_stage_runs(tmp_path, stage):
    seen = []
    stage.section = lambda: (seen.append("stage"), _shown())[1]
    _run(_config(tmp_path), on_result=lambda r: seen.append(bool(r.brief_path)))
    assert seen == [True, "stage", True]


def test_the_deadline_reaches_the_stage(tmp_path, stage):
    _run(_config(tmp_path), deadline=123.0)
    assert stage.runs == [123.0]


def _twice(tmp_path, stage, second, first=_shown, **second_cfg):
    stage.section = first
    _run(_config(tmp_path))
    stage.section = second

    def no_brief(*a, **k):
        raise AssertionError("the brief is cached")

    r = _run(_config(tmp_path, **second_cfg), assess_fn=no_brief)
    assert r.from_cache
    return r


@pytest.mark.parametrize("first", [
    lambda: IndustrySection(industry.UNAVAILABLE, fetch.UNAVAILABLE_TEXT),
    lambda: IndustrySection(industry.NOT_SHOWN, fetch.NO_TIME_TEXT, retry=True),
    lambda: IndustrySection(industry.NOT_SHOWN, fetch.NO_TEXT_TEXT, retry=True)])
def test_failed_sidecar_is_retried_on_a_cached_brief(tmp_path, stage, first):
    r = _twice(tmp_path, stage, _shown, first=first)
    md = Path(r.brief_path).read_text()
    assert len(stage.runs) == 2 and _sidecar(r)["status"] == industry.SHOWN
    assert "8% to 9%" in md and first().text not in md
    assert r.cost_usd == 0.25


@pytest.mark.parametrize("first", [
    _shown, lambda: IndustrySection(industry.NOT_SHOWN, industry.NOTHING_TEXT)])
def test_good_sidecar_is_not_run_again(tmp_path, stage, first):
    r = _twice(tmp_path, stage, _shown, first=first)
    assert len(stage.runs) == 1 and r.cost_usd == 0.0


def test_changed_fingerprint_runs_again_and_replaces_the_md_block(tmp_path, stage):
    r = _twice(tmp_path, stage, lambda: _shown("5% to 6%"), max_companies=3)
    md = Path(r.brief_path).read_text()
    assert len(stage.runs) == 2
    assert md.count(industry.HEADING) == 1 and "5% to 6%" in md and "8% to 9%" not in md


@pytest.mark.parametrize("second", [
    lambda: IndustrySection(industry.UNAVAILABLE, "x"),
    lambda: IndustrySection(industry.NOT_SHOWN, fetch.NO_TEXT_TEXT, retry=True),
    lambda: _shown("1% to 2%", retry=True)])
def test_a_failed_rerun_keeps_the_good_section(tmp_path, stage, second):
    r = _twice(tmp_path, stage, second, max_companies=3)
    assert len(stage.runs) == 2 and _sidecar(r)["status"] == industry.SHOWN
    assert "8% to 9%" in Path(r.brief_path).read_text()


def test_a_section_without_its_companies_is_tried_again(tmp_path, stage):
    r = _twice(tmp_path, stage, lambda: _shown("5% to 6%"), first=lambda: _shown(retry=True))
    assert len(stage.runs) == 2 and not _sidecar(r)["retry"]
    assert "5% to 6%" in Path(r.brief_path).read_text()


def test_refresh_runs_the_stage_again(tmp_path, stage):
    _run(_config(tmp_path))
    r = _run(_config(tmp_path), refresh=True)
    assert len(stage.runs) == 2 and industry.HEADING in Path(r.brief_path).read_text()


def test_a_brief_that_lost_its_block_gets_it_back_without_a_run(tmp_path, stage):
    first = _run(_config(tmp_path))
    md = Path(first.brief_path)
    md.write_text("# bare brief\n")
    _run(_config(tmp_path))
    assert len(stage.runs) == 1 and industry.HEADING in md.read_text()


def test_stage_error_keeps_the_brief(tmp_path, stage, capsys):
    def boom():
        raise RuntimeError("token=SECRET")
    stage.section = boom
    r = _run(_config(tmp_path))
    assert r.skipped is None and Path(r.brief_path).exists()
    assert "SECRET" not in capsys.readouterr().err


def test_unreadable_sidecar_is_run_again(tmp_path, stage):
    r = _run(_config(tmp_path))
    fetch.sidecar_path(r.brief_path).write_text("{broken")
    _run(_config(tmp_path))
    assert len(stage.runs) == 2 and _sidecar(r)["status"] == industry.SHOWN


def test_calls_scorecard_ignores_sidecars(tmp_path, stage):
    from shortlist.backtest.calls import load_calls
    r = _run(_config(tmp_path))
    assert fetch.sidecar_path(r.brief_path).exists()
    assert len(load_calls(tmp_path / "briefs")) == 1


def test_phase_merges_the_sidecar_into_the_record(tmp_path, stage):
    from shortlist.research.phase import research_phase

    def enrich(cards, config, **kw):
        kw.pop("require_passed")
        return research.enrich(cards, config, fetch=_bundle, assess_fn=_assessment, **kw)

    for enabled in (True, False):
        out = research_phase([CARD], _config(tmp_path / str(enabled), enabled=enabled),
                             {"research_phase_budget_s": 30}, _is_available=lambda: True,
                             _enrich=enrich)
        rec = out[1]["INTU"]
        assert ("industry" in rec) is enabled
    assert out[2] == ["INTU"]


def test_phase_timeout_during_the_stage_keeps_the_brief(tmp_path, stage):
    from shortlist.research.phase import research_phase

    def slow():
        time.sleep(3)
        return _shown()
    stage.section = slow

    def enrich(cards, config, **kw):
        return research.enrich(cards, config, fetch=_bundle, assess_fn=_assessment, **kw)

    _, assessments, researched, note, skipped = research_phase(
        [CARD], _config(tmp_path), {"research_phase_budget_s": 0.7},
        _is_available=lambda: True, _enrich=enrich)
    assert researched == ["INTU"] and "INTU" in assessments and skipped == {} and note


def _with_consensus(tmp_path, monkeypatch):
    calls = []
    rows = [{"date": "2027-07-31", "horizon": "fiscal year", "eps_estimate_average": "1"}]

    def one(card, client):
        calls.append(1)
        return consensus.ConsensusSection(consensus.SHOWN, "", "now"), rows
    monkeypatch.setattr(consensus, "fetch", one)
    cfg = _config(tmp_path)
    cfg["research"]["consensus"] = {"enabled": True}
    cfg["alphavantage"] = {"enabled": True, "budget_path": str(tmp_path / "b.json"),
                           "health_path": str(tmp_path / "h.json")}
    return cfg, calls, rows


def test_new_brief_makes_one_estimates_request(tmp_path, stage, monkeypatch):
    cfg, calls, rows = _with_consensus(tmp_path, monkeypatch)
    _run(cfg)
    assert calls == [1] and stage.contexts == [rows]


def test_cached_brief_asks_for_estimates_only_when_the_stage_runs(tmp_path, stage, monkeypatch):
    cfg, calls, rows = _with_consensus(tmp_path, monkeypatch)
    r = _run(cfg)
    _run(cfg)
    assert calls == [1]
    fetch.sidecar_path(r.brief_path).unlink()
    _run(cfg)
    assert calls == [1, 1] and stage.contexts == [rows, rows]


