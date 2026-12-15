"""The /deep industry section: company choice, the model call, abstention."""
import json
import time
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from shortlist.research import industry, industry_fetch
from shortlist.research.claude_cli import CliResult
from shortlist.research.models import ELISION, EightKText, FilingBundle, FilingText

NOW = datetime(2026, 12, 14, 9, tzinfo=timezone.utc)
CARD = SimpleNamespace(ticker="INTU", composite=74.0, metrics=SimpleNamespace(price=277.45))
GUIDE = "We now expect fiscal 2027 total revenue growth of 8% to 9% for the full year."
DEMAND = "Core revenue grew 14% and customers kept their spending steady"
TICKERS = {str(i): {"cik_str": c, "ticker": t, "title": t} for i, (t, c) in enumerate([
    ("INTU", 1), ("GOOGL", 2), ("GOOG", 2), ("META", 3), ("MSFT", 4), ("BILL", 5), ("HUBS", 6),
    ("BRK-B", 7), ("PAYX", 8)])}
ANSWER = {
    "industry": {"read": "Demand is steady.", "points": [
        {"ticker": t, "topic": "demand", "point": "Demand is steady.", "quote": DEMAND}
        for t in ("BILL", "HUBS")]},
    "guidance": [{"metric": "Total revenue growth", "kind": "revenue", "period": "FY2027",
                  "period_end": "2027-07-31", "period_type": "year", "current": "8% to 9%",
                  "previous": "", "change": "new", "basis": "",
                  "quote": "fiscal 2027 total revenue growth of 8% to 9%"}],
    "company_vs_industry": "Cannot tell."}


@pytest.fixture(autouse=True)
def _ticker_table(monkeypatch):
    monkeypatch.setattr(industry_fetch, "_ticker_table", lambda: TICKERS)


def _doc(text, filed="2026-11-19"):
    return EightKText("acc", filed, "2.02", f"8-K {filed} (Item 2.02, EX-99.1)", text)


def _bundle(eightks=None, business="We sell tax software."):
    return FilingBundle(tenk=FilingText("INTU", "acc", "2026-09-01", business=business),
                        primary_accession="acc", cache_key="acc", filing_date="2026-09-01",
                        eightks=[_doc(GUIDE)] if eightks is None else eightks)


def _runner(*answers):
    """Plays one scripted answer per call; the last one repeats."""
    def run(prompt, system, model, timeout_s, **kw):
        run.calls.append(SimpleNamespace(prompt=prompt, system=system, model=model,
                                         timeout_s=timeout_s))
        a = answers[min(len(run.calls), len(answers)) - 1]
        return a if isinstance(a, CliResult) else CliResult(
            text=a if isinstance(a, str) else json.dumps(a), cost_usd=0.1)
    run.calls = []
    return run


def _peers(*tickers):
    return {"peers": [{"ticker": t, "role": "competitor", "why": ""} for t in tickers]}


def _fetch_8k(ticker, config=None):
    return {"BILL": [_doc(DEMAND)], "HUBS": [_doc("HubSpot: " + DEMAND)]}.get(ticker, [])


def _section(runner, *, bundle=None, fetch_8k=_fetch_8k, deadline=None, config=None):
    return industry_fetch.fetch_section(CARD, bundle or _bundle(), config or {}, runner=runner,
                                        fetch_8k=fetch_8k, deadline=deadline, now=NOW)


def test_shown_section_end_to_end():
    run = _runner(_peers("BILL", "HUBS"), ANSWER)
    s = _section(run)
    assert s.status == industry.SHOWN and s.as_of == "2026-12-14 09:00 UTC"
    assert [g.current for g in s.guidance] == ["8% to 9%"] and len(s.points) == 2
    assert [c.model for c in run.calls] == ["claude-sonnet-5-5", "claude-opus-5-5"]
    assert "8-K 2026-11-19 (Item 2.02, EX-99.1)" in run.calls[1].prompt
    assert "2026-12-14" in run.calls[1].system


def test_choose_drops_self_share_class_and_bad_symbols():
    cfg = industry_fetch.config_block({})
    run = _runner(_peers("GOOGL", "GOOG", "not a ticker", "ZZZZ", "meta", "META", "MSFT", "BRK.B"))
    assert industry_fetch.choose("GOOGL", "text", cfg, run)[0] == ["META", "MSFT", "BRK-B"]


def test_choose_without_the_sec_table_compares_the_symbols(monkeypatch):
    monkeypatch.setattr(industry_fetch, "_ticker_table", dict)
    run = _runner(_peers("GOOG", "META", "not a ticker"))
    assert industry_fetch.choose("GOOGL", "t", industry_fetch.config_block({}), run)[0] == ["META"]


def test_choose_respects_the_limit():
    cfg = {**industry_fetch.config_block({}), "max_companies": 2}
    assert industry_fetch.choose("INTU", "t", cfg, _runner(_peers("INTU", "META", "MSFT", "BILL")))[0] \
        == ["META", "MSFT"]


def test_company_without_8k_text_is_dropped_and_not_listed():
    run = _runner(_peers("BILL", "PAYX", "HUBS"), ANSWER)
    assert _section(run).companies == ["BILL", "HUBS"]
    assert "PAYX" not in run.calls[1].prompt


def test_prompt_has_no_price_or_score():
    run = _runner(_peers("BILL", "HUBS"), ANSWER)
    _section(run)
    for c in run.calls:
        assert "277" not in c.prompt + c.system and "74" not in c.prompt


def test_a_quote_past_the_text_limit_cannot_verify():
    """What is checked is what the model was shown."""
    long = {"BILL": [_doc("x" * 7100 + " " + DEMAND)], "HUBS": [_doc(DEMAND)]}
    s = _section(_runner(_peers("BILL", "HUBS"), ANSWER), fetch_8k=lambda t, c=None: long[t])
    assert s.dropped_points == 1


def test_a_quote_cannot_cross_omitted_text():
    own = [_doc("We now expect fiscal 2027 total" + ELISION + "revenue growth of 8% to 9% today")]
    answer = {**ANSWER, "guidance": [{**ANSWER["guidance"][0],
              "quote": "fiscal 2027 total" + ELISION + "revenue growth of 8% to 9%"}]}
    s = _section(_runner(_peers("BILL", "HUBS"), answer), bundle=_bundle(own))
    assert s.guidance == [] and s.dropped_rows == 1


def test_no_time_left_skips_without_a_model_call():
    run = _runner(ANSWER)
    s = _section(run, deadline=time.monotonic() + 100)
    assert (s.status, s.text) == (industry.NOT_SHOWN, industry_fetch.NO_TIME_TEXT)
    assert run.calls == []


def test_the_call_timeout_is_capped_by_the_time_left():
    run = _runner(_peers("BILL", "HUBS"), ANSWER)
    _section(run, deadline=time.monotonic() + 490)
    assert run.calls[1].timeout_s <= 300
    run = _runner(_peers("BILL", "HUBS"), CliResult(error="timed out", transient=True))
    _section(run, deadline=time.monotonic() + 490)
    assert len(run.calls) == 3              # 490 s left, so one more full attempt fits


def test_no_retry_without_a_full_timeout_left(monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(industry_fetch, "_now", lambda: clock[0])
    scripted = _runner(_peers("BILL", "HUBS"), CliResult(error="timed out", transient=True))

    def run(**kw):
        clock[0] += 200
        return scripted(**kw)

    s = _section(run, deadline=600)         # 600 s: choice ends at 200, first answer at 400
    assert s.status == industry.UNAVAILABLE and len(scripted.calls) == 2


def test_model_failure_is_unavailable_and_redacted(capsys):
    bad = CliResult(error="denied for sk-ant-secret123 key", cost_usd=0.01)
    s = _section(_runner(_peers("BILL", "HUBS"), bad))
    assert s.status == industry.UNAVAILABLE and s.text
    out = capsys.readouterr().err + json.dumps(s.__dict__, default=str)
    assert "sk-ant-secret123" not in out and "denied for" in out


def test_failed_company_choice_is_unavailable():
    run = _runner(CliResult(error="down", transient=True))
    assert _section(run).status == industry.UNAVAILABLE and len(run.calls) == 2


def test_unparseable_answer_is_retried_once_then_unavailable():
    run = _runner(_peers("BILL", "HUBS"), "not json")
    assert _section(run).status == industry.UNAVAILABLE and len(run.calls) == 3
    run = _runner(_peers("BILL", "HUBS"), {"guidance": []}, ANSWER)
    assert _section(run).status == industry.SHOWN and len(run.calls) == 3


def test_never_raises_when_fetch_explodes():
    def boom(*a, **k):
        raise RuntimeError("SEC down")
    s = _section(_runner(_peers("BILL", "HUBS"), ANSWER), fetch_8k=boom)
    assert s.status == industry.UNAVAILABLE
    assert industry_fetch.fetch_section(None, None, None).status == industry.UNAVAILABLE


def test_an_outage_of_every_company_is_not_final():
    """fetch_eightks returns [] for an SEC failure, so an empty answer proves nothing."""
    s = _section(_runner(_peers("BILL", "HUBS"), ANSWER), fetch_8k=lambda t, c=None: [])
    assert s.status == industry.SHOWN and s.retry and len(s.guidance) == 1
    assert "could not be read" in "\n".join(industry.markdown_lines(s))
    assert not _section(_runner(_peers("BILL", "HUBS"), ANSWER)).retry


def test_no_filing_text_at_all_is_not_shown_without_the_second_call():
    run = _runner(_peers("PAYX"), ANSWER)
    s = _section(run, bundle=_bundle([]))
    assert s.status == industry.NOT_SHOWN and len(run.calls) == 1 and s.text and s.retry


def test_guidance_survives_without_a_business_section():
    run = _runner(ANSWER)
    s = _section(run, bundle=_bundle(business=""))
    assert len(run.calls) == 1 and len(s.guidance) == 1 and s.points == []


def test_cost_is_the_sum_of_both_calls():
    s = _section(_runner(_peers("BILL", "HUBS"), "not json", ANSWER))
    assert s.cost_usd == pytest.approx(0.3)


@pytest.mark.parametrize("tenk_period, want", [("2026-07-31", "2027-07-31"), ("", "")])
def test_an_empty_period_end_comes_from_the_10k_period(tenk_period, want):
    answer = {**ANSWER, "guidance": [{**ANSWER["guidance"][0], "period_end": ""}]}
    bundle = _bundle()
    bundle.tenk_period = tenk_period
    s = _section(_runner(_peers("BILL", "HUBS"), answer), bundle=bundle)
    assert [g.period_end for g in s.guidance] == [want]
