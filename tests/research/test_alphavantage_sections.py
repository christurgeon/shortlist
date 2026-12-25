"""The /deep consensus and earnings-call sections: content, abstention, wiring, rendering."""
import json
from dataclasses import asdict
from datetime import date, datetime, timezone
from pathlib import Path
from types import SimpleNamespace

from shortlist import alphavantage as av
from shortlist import research
from shortlist.bot.report.viewmodel import _assessment_vm
from shortlist.research import consensus, transcript
from shortlist.research.claude_cli import CliResult
from shortlist.research.models import FilingBundle, FilingText, Moat, QualitativeAssessment, Thesis

FIX = Path(__file__).parents[1] / "fixtures" / "alphavantage"
ROWS = json.loads((FIX / "estimates_msft.json").read_text())["estimates"]
TURNS = json.loads((FIX / "transcript_synthetic.json").read_text())["transcript"]
NOW = datetime(2026, 12, 14, 9, tzinfo=timezone.utc)
CARD = SimpleNamespace(ticker="MSFT")
GOOD_QUOTE = "we expect cloud revenue growth of twenty five to twenty six percent next quarter"


class FakeClient:
    def __init__(self, est=None, transcripts=None):
        self.est = est or av.Result(av.OK, ROWS)
        self.transcripts = transcripts or {}
        self.asked = []

    def earnings_estimates(self, symbol):
        return self.est

    def transcript(self, symbol, quarter):
        self.asked.append(quarter)
        return self.transcripts.get(quarter, av.Result(av.EMPTY))


def _runner(points):
    def run(prompt, system, model, timeout_s, **kw):
        run.prompts.append(prompt)
        return CliResult(text=json.dumps({"points": points}), cost_usd=0.02)
    run.prompts = []
    return run


def test_consensus_shows_next_quarter_and_two_fiscal_years():
    s = consensus.section_from_rows(ROWS, NOW.date(), "as-of")
    assert s.status == consensus.SHOWN
    assert [r.label for r in s.rows] == ["Quarter ending 2026-12-31",
                                         "Fiscal year ending 2027-06-30",
                                         "Fiscal year ending 2028-06-30"]
    q = s.rows[0].text
    assert "EPS 4.85 (mean of 24)" in q and "vs 90 days ago +0.5%" in q
    # 16 up and 5 down, but the average fell.
    assert "vs 30 days ago -0.1%" in q and "counts not shown" in q


def test_consensus_reasons_never_read_as_no_estimates():
    for status, word in ((av.QUOTA, "limit"), (av.NO_KEY, "key"), (av.SCHEMA, "unavailable")):
        s = consensus.section_from_result(av.Result(status), NOW.date(), "t")
        assert s.status == consensus.UNAVAILABLE and word in s.text
    assert consensus.section_from_result(av.Result(av.EMPTY), NOW.date(), "t").status == \
        consensus.NONE
    assert consensus.num("None") is None and consensus.num(None) is None


def test_fiscal_quarter_follows_the_issuers_year():
    assert transcript.fiscal_quarter(date(2026, 9, 30), 6) == "2027Q1"    # MSFT
    assert transcript.fiscal_quarter(date(2026, 3, 31), 6) == "2026Q3"
    assert transcript.fiscal_quarter(date(2026, 9, 30), 12) == "2026Q3"   # KO
    assert transcript.fiscal_quarter(date(2026, 12, 31), 12) == "2026Q4"
    assert transcript.fy_end_month(ROWS) == 6


def test_a_recent_quarter_without_a_call_falls_back_to_the_one_before():
    client = FakeClient(transcripts={"2026Q4": av.Result(av.OK, TURNS)})
    run = _runner([{"topic": "guidance", "point": "Cloud growth guided to 25-26%.",
                    "speaker": "Someone Else", "quote": GOOD_QUOTE}])
    s = transcript.fetch_section(CARD, {}, client, ROWS,
                                 now=datetime(2026, 10, 20, tzinfo=timezone.utc), runner=run)
    assert client.asked == ["2027Q1", "2026Q4"]
    assert s.status == transcript.SHOWN and s.label.startswith("FY2026 Q4 call")
    assert s.points[0].speaker == "Amy Hood"        # the turn's speaker, not the model's


def test_points_without_a_found_quote_are_dropped():
    client = FakeClient(transcripts={"2027Q1": av.Result(av.OK, TURNS)})
    run = _runner([
        {"topic": "guidance", "point": "Cloud growth guided.", "quote": GOOD_QUOTE},
        {"topic": "margins", "point": "Invented.", "quote": "margins will expand by ten points next year for sure"},
        {"topic": "demand", "point": "Too short.", "quote": "AI demand"},
        {"topic": "weird", "point": "Capacity short.",
         "quote": "Demand for our AI infrastructure continues to exceed available capacity"}])
    s = transcript.fetch_section(CARD, {}, client, ROWS, now=NOW, runner=run)
    assert [p.topic for p in s.points] == ["guidance", "other"] and s.dropped == 2
    assert s.quarter == "2027Q1" and "quarter ended 2026-09-30" in s.label
    assert "Analyst, Morgan Stanley" in run.prompts[0]


def test_transcript_abstains_without_a_calendar_or_on_quota():
    s = transcript.fetch_section(CARD, {}, FakeClient(), [], now=NOW, runner=_runner([]))
    assert s.status == transcript.UNAVAILABLE and "fiscal calendar" in s.text
    client = FakeClient(transcripts={"2027Q1": av.Result(av.QUOTA)})
    s = transcript.fetch_section(CARD, {}, client, ROWS, now=NOW, runner=_runner([]))
    assert s.status == transcript.UNAVAILABLE and "limit" in s.text


def test_a_failed_summary_call_is_unavailable_not_empty():
    def fail(**kw):
        return CliResult(error="claude exited 1", transient=False)
    client = FakeClient(transcripts={"2027Q1": av.Result(av.OK, TURNS)})
    s = transcript.fetch_section(CARD, {}, client, ROWS, now=NOW, runner=fail)
    assert s.status == transcript.UNAVAILABLE and "summary call failed" in s.text


def _assessment():
    return QualitativeAssessment(ticker="MSFT", as_of="t", filing_accession="acc-1",
                                 filing_date="2026-07-30", model="m", moat=Moat(),
                                 thesis=Thesis(takeaway="read."), cache_key="acc-1")


def test_sections_run_after_assess_and_reach_the_record_and_report(tmp_path, monkeypatch):
    order = []

    def fake_assess(card, bundle, config, **kw):
        order.append("assess")
        return _assessment()

    def fake_consensus(card, client):
        order.append("consensus")
        return consensus.section_from_rows(ROWS, NOW.date(), "as-of"), ROWS

    def fake_transcript(card, config, client, rows, **kw):
        order.append("transcript")
        assert rows is ROWS
        return transcript.TranscriptSection(
            transcript.SHOWN, "", "as-of", "FY2027 Q1 call (quarter ended 2026-09-30)", "2027Q1",
            [transcript.TranscriptPoint("guidance", "Cloud growth guided <25%>.", "Amy Hood",
                                        GOOD_QUOTE)])

    monkeypatch.setattr(consensus, "fetch", fake_consensus)
    monkeypatch.setattr(transcript, "fetch_section", fake_transcript)
    card = SimpleNamespace(ticker="MSFT", composite=90.0, confidence=1.0, scored=True, gates=[],
                           passed=True, metrics=SimpleNamespace(name="Microsoft", sic="7372"))
    tenk = FilingText("MSFT", "acc-1", "2026-07-30", business="b")
    bundle = FilingBundle(tenk=tenk, primary_accession="acc-1", cache_key="acc-1",
                          filing_date="2026-07-30")
    config = {"research": {"output_root": str(tmp_path), "consensus": {"enabled": True},
                           "transcript": {"enabled": True}},
              "alphavantage": {"enabled": True, "budget_path": str(tmp_path / "b.json"),
                               "health_path": str(tmp_path / "h.json")}}
    (res,) = research.enrich([card], config, top_n=1, fetch=lambda t, **k: bundle,
                             assess_fn=fake_assess)
    assert order == ["assess", "consensus", "transcript"]
    md = Path(res.brief_path).read_text()
    assert consensus.HEADING in md and transcript.HEADING in md and "EPS 4.85 (mean of 24)" in md
    rec = json.loads(Path(res.brief_path).with_suffix(".json").read_text())
    vm = _assessment_vm(rec)
    assert vm.consensus.rows[0].label == "Quarter ending 2026-12-31"
    assert vm.transcript.points[0].quote == GOOD_QUOTE

    from shortlist.bot.report.html import HtmlBuilder
    from shortlist.bot.report.sections import _consensus_html, _transcript_html
    h = HtmlBuilder()
    assert "&lt;25%&gt;" in _transcript_html(h, vm.transcript)
    assert "Quarter ending 2026-12-31" in _consensus_html(h, vm.consensus)
    assert transcript.text_lines(vm.transcript)[1].strip().startswith("guidance:")


def test_sections_are_off_without_the_client_block(tmp_path, monkeypatch):
    called = []
    monkeypatch.setattr(consensus, "fetch", lambda *a, **k: called.append(1))
    a = _assessment()
    research._alphavantage_sections(a, CARD, {"research": {"consensus": {"enabled": True}}})
    assert called == [] and a.consensus is None and a.transcript is None
    assert "consensus" in asdict(a)


def test_a_record_without_the_sections_loads_as_none():
    vm = _assessment_vm({"thesis": {}})
    assert vm.consensus is None and vm.transcript is None


def test_52_53_week_and_retail_calendars():
    assert transcript.fiscal_quarter(date(2023, 10, 1), 9) == "2023Q4"    # AAPL-shaped
    assert transcript.fiscal_quarter(date(2026, 5, 3), 1) == "2027Q1"     # retail, Feb start
    rows = [{"horizon": "fiscal year", "date": "2026-01-31"},
            {"horizon": "fiscal year", "date": "2027-02-01"},
            {"horizon": "fiscal year", "date": "2018-12-31"}]
    assert transcript.fy_end_month(rows) == 1


def test_the_speaker_is_management_when_an_analyst_repeats_the_line():
    turns = [{"speaker": "Analyst X", "title": "Analyst, Bank", "content": "You said " + GOOD_QUOTE},
             {"speaker": "Amy Hood", "title": "CFO", "content": "Again, " + GOOD_QUOTE}]
    pts, _ = transcript.verify({"points": [{"topic": "guidance", "point": "p",
                                            "quote": GOOD_QUOTE}]}, turns, 6)
    assert pts[0].speaker == "Amy Hood"
    pts, _ = transcript.verify({"points": [{"topic": "guidance", "point": "p",
                                            "speaker": "Analyst X", "quote": GOOD_QUOTE}]},
                               turns, 6)
    assert pts[0].speaker == "Analyst X"


def test_without_a_calendar_the_estimates_reason_is_shown():
    s = transcript.fetch_section(CARD, {}, FakeClient(), [], now=NOW, runner=_runner([]),
                                 calendar_reason="Not shown: no Alpha Vantage key is set.")
    assert s.text == "Not shown: no Alpha Vantage key is set."


def test_display_only_knobs_do_not_move_the_brief_cache_key():
    from shortlist.research import cachekey
    assert {"consensus", "transcript"} <= set(cachekey._CONFIG_SKIP)


def test_the_summary_cost_is_added_to_the_brief(monkeypatch):
    a = _assessment()
    a.cost_usd = 0.4
    monkeypatch.setattr(consensus, "fetch", lambda card, client: (
        consensus.section_from_rows(ROWS, NOW.date(), "t"), ROWS))
    monkeypatch.setattr(transcript, "fetch_section", lambda *a_, **k: transcript.TranscriptSection(
        transcript.SHOWN, cost_usd=0.05))
    research._alphavantage_sections(a, CARD, {
        "research": {"consensus": {"enabled": True}, "transcript": {"enabled": True}},
        "alphavantage": {"enabled": True}})
    assert abs(a.cost_usd - 0.45) < 1e-9


def test_a_malformed_block_never_drops_the_brief():
    a = _assessment()
    research._alphavantage_sections(a, CARD, {"research": {"consensus": "yes"},
                                              "alphavantage": {"enabled": True}})
    assert a.consensus is None


def _at(monkeypatch, t=1000.0):
    monkeypatch.setattr(transcript, "_now", lambda: t)
    return t


def test_short_time_spends_no_vendor_request_and_no_model_call(monkeypatch):
    t = _at(monkeypatch)
    client = FakeClient(transcripts={"2027Q1": av.Result(av.OK, TURNS)})
    run = _runner([])
    s = transcript.fetch_section(CARD, {}, client, ROWS, now=NOW, runner=run,
                                 deadline=t + 300 + 60)
    assert s.status == transcript.UNAVAILABLE and s.text == transcript.NO_TIME_TEXT
    assert client.asked == [] and run.prompts == []


def test_a_summary_attempt_starts_only_with_its_full_timeout_left(monkeypatch):
    clock = {"t": 1000.0}
    monkeypatch.setattr(transcript, "_now", lambda: clock["t"])
    seen = []

    def slow_fail(prompt, system, model, timeout_s, **kw):
        seen.append(timeout_s)
        clock["t"] += 200
        return CliResult(error="claude timed out", transient=True, cost_usd=0.03)
    client = FakeClient(transcripts={"2027Q1": av.Result(av.OK, TURNS)})
    s = transcript.fetch_section(CARD, {}, client, ROWS, now=NOW, runner=slow_fail,
                                 deadline=1000.0 + 300 + 30 + 60 + 1)
    assert seen == [300]                                 # never clamped, no second attempt
    assert s.status == transcript.UNAVAILABLE and "summary call failed" in s.text
    assert s.cost_usd == 0.03


def test_without_a_deadline_both_attempts_run(monkeypatch):
    _at(monkeypatch)
    calls = []

    def fail(**kw):
        calls.append(kw["timeout_s"])
        return CliResult(error="boom", transient=True)
    client = FakeClient(transcripts={"2027Q1": av.Result(av.OK, TURNS)})
    transcript.fetch_section(CARD, {}, client, ROWS, now=NOW, runner=fail)
    assert calls == [300, 300]


def test_summarize_reports_no_time_when_no_attempt_fits(monkeypatch):
    t = _at(monkeypatch)
    cfg = transcript.config_block({})
    run = _runner([])
    points, _, cost, detail = transcript.summarize("MSFT", "l", TURNS, cfg, "m", run,
                                                   deadline=t + 100)
    assert points is None and detail is transcript._NO_TIME and cost == 0 and run.prompts == []


def test_an_unusable_vendor_answer_says_so():
    client = FakeClient(transcripts={"2027Q1": av.Result(av.SCHEMA, detail="asked for ...")})
    s = transcript.fetch_section(CARD, {}, client, ROWS, now=NOW, runner=_runner([]))
    assert s.status == transcript.UNAVAILABLE and "not usable" in s.text


def test_the_research_deadline_reaches_the_transcript_section(tmp_path, monkeypatch):
    got = {}
    monkeypatch.setattr(consensus, "fetch",
                        lambda card, client: (consensus.section_from_rows(ROWS, NOW.date(), "a"),
                                              ROWS))

    def fake_transcript(card, config, client, rows, **kw):
        got.update(kw)
        return transcript.TranscriptSection(transcript.UNAVAILABLE, transcript.NO_TIME_TEXT, "a")
    monkeypatch.setattr(transcript, "fetch_section", fake_transcript)
    config = {"research": {"transcript": {"enabled": True}},
              "alphavantage": {"enabled": True, "budget_path": str(tmp_path / "b.json"),
                               "health_path": str(tmp_path / "h.json")}}
    research._alphavantage_sections(_assessment(), CARD, config, 1234.5)
    assert got["deadline"] == 1234.5


def test_the_record_and_the_brief_are_both_written_atomically(tmp_path, monkeypatch):
    from shortlist.research import report
    written = []
    real = report.atomic_write_text
    monkeypatch.setattr(report, "atomic_write_text",
                        lambda path, text: (written.append(Path(path).suffix), real(path, text)))
    report.write(_assessment(), str(tmp_path))
    assert written == [".json", ".md"]
