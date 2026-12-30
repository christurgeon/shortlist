"""The trade plan: the model's assumptions, the computed values, and where they show."""
import copy
import dataclasses
import json
from datetime import date

import pytest

from factories import leader_vm, report_vm
from shortlist._util import add_months
from shortlist.backtest.calls import load_calls
from shortlist.bot.report.sections import render_html_body, render_text
from shortlist.bot.report.viewmodel import _assessment_vm
from shortlist.models import ScoreCard, StockMetrics
from shortlist.research import report, trade_plan as tp
from shortlist.research.assess import assess
from shortlist.research.claude_cli import CliResult
from shortlist.research.models import FilingBundle, FilingText, ScreeningCall
from shortlist.research.reverse_dcf import present_value

CFG = {"enabled": True, "discount_rate": 0.10, "second_discount_rate": 0.08, "years": 10,
       "terminal_growth": 0.03, "base_years": 3, "run_rate_flag_ratio": 1.5}
CONFIG = {"research": {"model": "m", "reverse_dcf": CFG, "screening_call": {"enabled": True}}}
PLAN = {"bear": {"fcf_growth_pct": 0, "reason": "Volumes stop growing."},
        "base": {"fcf_growth_pct": 8, "reason": "Pricing\nholds."},
        "bull": {"fcf_growth_pct": 15.5, "reason": "New plants fill."},
        "review_event": {"event": "First-quarter results", "date": "2027-02-10"}}
AS_OF = "2026-12-24T10:00:00+00:00"


def _card(fcf=(30e6, 30e6, 30e6), price=100.0, mcap=1e9, bucket="unknown", gates=()):
    m = StockMetrics(ticker="X", price=price, market_cap=mcap,
                     financial_series=[{"free_cash_flow": f} for f in fcf])
    return ScoreCard(ticker="X", composite=70.0, quality=70, moat=60, growth=50, momentum=80,
                     value=40, opportunity=80, insider=55, metrics=m, sic_bucket=bucket,
                     confidence=0.9, gates=list(gates))


def _attach(plan, card=None, as_of=AS_OF, cfg=CFG, stance="BUY"):
    call = ScreeningCall(stance=stance, conviction="MEDIUM")
    tp.attach(call, {"call": {"plan": plan}}, card or _card(), cfg, as_of)
    return call.plan


def _with(**changes):
    return {**copy.deepcopy(PLAN), **changes}


def _growths(bear, base, bull):
    return _with(**{k: {"fcf_growth_pct": v, "reason": "r"}
                    for k, v in (("bear", bear), ("base", base), ("bull", bull))})


def test_values_scale_the_price_by_present_value_over_market_cap():
    p = _attach(PLAN)
    assert p.not_shown == ""
    for case, g in ((p.bear, 0.0), (p.base, 0.08), (p.bull, 0.155)):
        assert case.growth == g
        assert case.value == pytest.approx(100 * present_value(30e6, g, 0.10, 10, 0.03) / 1e9)
    assert (p.price, p.market_cap, p.fcf_base, p.fcf_is_latest) == (100.0, 1e9, 30e6, False)


def test_the_base_is_the_latest_fcf_only_outside_the_ratio():
    assert _attach(PLAN, _card((60e6, 30e6, 30e6))).fcf_base == 60e6
    assert _attach(PLAN, _card((60e6, 30e6, 30e6))).fcf_is_latest is True
    assert _attach(PLAN, _card((45e6, 30e6, 30e6))).fcf_base == 30e6
    fallen = _attach(PLAN, _card((15e6, 30e6, 30e6)))
    assert (fallen.fcf_base, fallen.fcf_is_latest) == (15e6, True)
    assert _attach(PLAN, _card((20e6, 30e6, 30e6))).fcf_is_latest is False


def test_a_loss_year_puts_the_mean_in_the_plan():
    p = _attach(PLAN, _card((60e6, -10e6, 40e6)))
    assert (p.fcf_base, p.fcf_is_latest, p.fcf_is_mean) == (30e6, False, True)
    assert "the average of the last years, which include a year without" in tp.lines(p, "BUY")[4]
    assert tp.from_record(dataclasses.asdict(p)) == p


@pytest.mark.parametrize("plan, reason", [
    (None, tp.NO_NUMBERS), ("text", tp.NO_NUMBERS), ([], tp.NO_NUMBERS), ({}, tp.NO_NUMBERS),
    (_with(bear=None), tp.NO_NUMBERS), (_with(bear="5%"), tp.NO_NUMBERS),
    (_growths("5%", 8, 12), tp.NO_NUMBERS), (_growths(True, 8, 12), tp.NO_NUMBERS),
    (_growths(float("nan"), 8, 12), tp.NO_NUMBERS), (_growths(0, 8, float("inf")), tp.NO_NUMBERS),
    (_growths(10, 8, 12), tp.OUT_OF_ORDER), (_growths(0, 13, 12), tp.OUT_OF_ORDER),
    (_growths(-50.1, 8, 12), tp.OUT_OF_RANGE), (_growths(0, 8, 60.1), tp.OUT_OF_RANGE),
    (_growths(0.0, 0.08, 0.15), tp.NOT_PERCENT), (_growths(0, 8, 10 ** 400), tp.FAILED),
])
def test_a_malformed_plan_gives_a_reason_and_no_values(plan, reason, capsys):
    p = _attach(plan)
    assert p.not_shown == reason
    assert [c.value for c in (p.bear, p.base, p.bull)] == [None] * 3
    assert tp.lines(p, "BUY") == [f"No trade plan: {reason}."]


def test_the_range_limits_and_equal_assumptions_are_accepted():
    assert _attach(_growths(-50, 8, 60)).not_shown == ""
    assert _attach(_growths(8, 8, 8)).not_shown == ""


@pytest.mark.parametrize("card, reason", [
    (_card(bucket="financials"), tp.SECTOR), (_card(bucket="insurer"), tp.SECTOR),
    (_card(bucket="reit"), tp.SECTOR), (_card(price=None), tp.NO_PRICE),
    (_card(mcap=None), tp.NO_PRICE), (_card(mcap=0.0), tp.NO_PRICE),
    (_card(fcf=(-1e6, None)), tp.NO_FCF), (_card(fcf=(None, None)), tp.NO_FCF_DATA),
    (_card(fcf=()), tp.NO_FCF_DATA), (_card(fcf=(-1e6, 30e6)), tp.LATEST_NOT_POSITIVE),
    (_card(fcf=(0.0, 30e6)), tp.LATEST_NOT_POSITIVE),
    (_card(fcf=(30e6, -40e6)), tp.TOTAL_NOT_POSITIVE), (None, None)])
def test_abstains_on_the_card(card, reason):
    if card is None:
        call = ScreeningCall(stance="BUY")
        tp.attach(call, {"call": {"plan": PLAN}}, None, CFG, AS_OF)
        assert call.plan.not_shown == tp.NO_PRICE
        return
    assert _attach(PLAN, card).not_shown == reason


def test_no_plan_when_the_block_is_off_or_there_is_no_call():
    assert _attach(PLAN, cfg={**CFG, "enabled": False}) is None and _attach(PLAN, cfg=None) is None
    tp.attach(None, {}, _card(), CFG, AS_OF)


@pytest.mark.parametrize("start, end", [("2026-08-31", "2027-02-28"), ("2027-08-31", "2028-02-29"),
                                        ("2026-12-24", "2027-06-24"), ("2026-06-30", "2026-12-30")])
def test_review_date_is_six_months_later_also_at_a_month_end(start, end):
    assert add_months(date.fromisoformat(start), 6).isoformat() == end
    assert _attach(_with(review_event=None), as_of=start).review_by == end


@pytest.mark.parametrize("day, review_by", [
    ("2027-02-10", "2027-02-10"), ("2027-06-24", "2027-06-24"), ("2027-09-01", "2027-06-24"),
    ("2026-12-24", "2027-06-24"), ("2026-10-01", "2027-06-24"), ("", "2027-06-24"),
    ("spring", "2027-06-24"), (None, "2027-06-24"), (5, "2027-06-24")])
def test_the_event_sets_the_review_date_only_when_it_is_earlier(day, review_by):
    p = _attach(_with(review_event={"event": "Results", "date": day}))
    assert p.review_by == review_by and p.not_shown == ""


def test_lines_name_the_loss_the_buy_price_and_the_review_date():
    text = tp.lines(_attach(PLAN), "BUY")
    p = _attach(PLAN)
    assert text[0].startswith(f"Loss case: ${p.bear.value:.2f} a share, ")
    assert "below the price of $100.00" in text[0]
    assert text[1].startswith(f"Buy below: ${p.base.value:.2f} a share. ")
    assert 'The price of $100.00 is above "buy below".' in text[1]
    assert "Pricing holds." in text[1]
    assert "15.5% a year" in text[2]
    assert text[3] == "Review by: 2027-02-10. Event: First-quarter results"
    assert "yearly return of 10%" in text[4] and "not the assumptions" in text[4]


def test_a_cheap_price_reads_as_not_above_and_a_bear_value_above_the_price():
    text = tp.lines(_attach(PLAN, _card(mcap=1e8)), "STRONG_BUY")
    assert "% above the price of" in text[0] and 'is not above "buy below"' in text[1]


@pytest.mark.parametrize("stance", ["HOLD", "AVOID", "STRONG_AVOID"])
def test_the_plan_is_stored_but_not_shown_for_other_stances(stance):
    p = _attach(PLAN, stance=stance)
    assert p.base.value is not None and tp.lines(p, stance) == []


# ---------------------------------------------------------------- through assess and the reports

def _run(plan="absent", stance="BUY", card=None, config=CONFIG):
    call = {"stance": stance, "conviction": "HIGH", "rationale": "r"}
    if plan != "absent":
        call["plan"] = plan
    payload = {"business_model_summary": "b", "moat": {"summary": "s", "sources": []}, "risks": [],
               "red_flags": [], "management_capital_allocation": "", "reconciliation": [],
               "thesis": {"bull_case": "", "bear_case": "", "takeaway": "t",
                          "what_would_change_my_mind": []}, "call": call}
    seen = {}

    def runner(prompt, system, model, timeout_s):
        seen.update(prompt=prompt, system=system)
        return CliResult(text=json.dumps(payload), model=model, cost_usd=0.0,
                         stop_reason="end_turn", error=None)
    tenk = FilingText("X", "acc", "2026-10-31", business="b", mda="m", risk_factors="r")
    bundle = FilingBundle(tenk=tenk, primary_accession="acc", cache_key="acc",
                          filing_date="2026-10-31")
    return assess(card or _card(), bundle, config, runner=runner), seen


@pytest.mark.parametrize("stance", ["STRONG_BUY", "BUY", "HOLD", "AVOID"])
@pytest.mark.parametrize("gates", [(), ("negative_fcf",)])
def test_the_plan_never_changes_the_stance_or_the_conviction(stance, gates):
    def guarded(plan):
        call = dataclasses.asdict(_run(plan, stance, _card(gates=gates))[0].screening_call)
        call.pop("plan")
        return call
    expected = guarded("absent")
    for plan in (PLAN, "text", _growths(10, 8, 1), _growths(-50, -50, -50), _growths(60, 60, 60)):
        assert guarded(plan) == expected


def test_the_prompt_asks_for_a_plan_only_when_code_can_compute_it():
    _, seen = _run(PLAN)
    assert "fcf_growth_pct" in seen["system"] and "for EVERY stance" in seen["system"]
    off = {"research": {**CONFIG["research"], "reverse_dcf": {**CFG, "enabled": False}}}
    a, seen = _run(PLAN, config=off)
    assert "fcf_growth_pct" not in seen["system"] and a.screening_call.plan is None


def _surfaces(a, tmp_path):
    report.write(a, tmp_path)
    rec = json.loads((tmp_path / "X" / "acc.json").read_text())
    return _render(rec, report.to_markdown(a))


def _render(rec, md=""):
    vm = report_vm([leader_vm(assessment=_assessment_vm(rec))])
    return md, render_html_body(vm), render_text(vm)


def test_a_buy_shows_the_same_plan_in_the_brief_and_in_the_report(tmp_path):
    a, _ = _run(_with(bear={"fcf_growth_pct": 0, "reason": "<b>Risk</b>"}))
    md, html, text = _surfaces(a, tmp_path)
    for line in tp.lines(a.screening_call.plan, "BUY"):
        assert f"- {line}" in md and line in text
    assert tp.HEADING in md and tp.HEADING in text and "Buy below: $" in html
    assert "&lt;b&gt;Risk" in html and "<b>Risk" not in html


def test_a_clamped_buy_and_a_hold_show_no_plan(tmp_path):
    for a in (_run(PLAN, "HOLD")[0], _run(PLAN, "BUY", _card(gates=("negative_fcf",)))[0]):
        assert a.screening_call.plan.base.value is not None
        for text in _surfaces(a, tmp_path):
            assert "Buy below" not in text and "trade plan" not in text.lower()


def test_a_buy_without_a_usable_plan_shows_the_reason(tmp_path):
    for text in _surfaces(_run()[0], tmp_path):
        assert f"No trade plan: {tp.NO_NUMBERS}." in text


def test_a_record_from_before_the_plan_still_loads_everywhere(tmp_path):
    a, _ = _run(PLAN)
    report.write(a, tmp_path)
    path = tmp_path / "X" / "acc.json"
    rec = json.loads(path.read_text())
    assert load_calls(tmp_path)[0].stance == "BUY"
    del rec["screening_call"]["plan"]
    path.write_text(json.dumps(rec))
    assert load_calls(tmp_path)[0].stance == "BUY"
    for text in _render(rec):
        assert "trade plan" not in text.lower()
    a.screening_call.plan = None
    assert "trade plan" not in report.to_markdown(a).lower()


@pytest.mark.parametrize("raw", ["x", {}, {"bear": 3, "years": "x"}, {"price": "9", "base": {}}])
def test_a_damaged_record_plan_does_not_raise(raw):
    assert all("$" not in x for x in tp.lines(tp.from_record(raw), "BUY"))


def test_the_plan_and_the_base_rate_are_not_filing_text():
    a, seen = _run(PLAN)
    assert "Price-implied FCF growth" in seen["prompt"]
    tenk = FilingText("X", "acc", "d", business="b")
    bundle = FilingBundle(tenk=tenk, primary_accession="acc", cache_key="acc", filing_date="d")
    assert bundle.haystack() == "b"


def test_the_prompt_names_the_base_that_the_code_uses():
    from shortlist.research.prompt_text import PLAN_SYSTEM_ADDENDUM
    assert "starts from the latest FCF when" in PLAN_SYSTEM_ADDENDUM
    assert "from the FCF base that the line names otherwise" in PLAN_SYSTEM_ADDENDUM


def test_a_plan_beside_the_call_is_read_and_the_one_inside_wins():
    call = ScreeningCall(stance="BUY")
    tp.attach(call, {"call": {"stance": "BUY"}, "plan": PLAN}, _card(), CFG, AS_OF)
    assert call.plan.not_shown == "" and call.plan.base.growth == 0.08
    tp.attach(call, {"call": {"plan": PLAN}, "plan": _growths(1, 2, 3)}, _card(), CFG, AS_OF)
    assert call.plan.base.growth == 0.08


def test_unclear_capital_spending_is_named_as_the_reason():
    card = _card(fcf=())
    card.metrics.capex_gap = "2025-12-31: unclear"
    assert _attach(PLAN, card=card).not_shown == tp.CAPEX_UNCLEAR
