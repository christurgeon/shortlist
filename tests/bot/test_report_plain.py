"""The plain words of the HTML report, its price line and its comparison with the last call."""
import json
from datetime import date

import pytest

from factories import leader_vm, report_vm
from shortlist.bot.report import plain
from shortlist.bot.report.sections import render_html_body
from shortlist.bot.report.viewmodel import MetricsVM, _assessment_vm
from shortlist.research.phase import _record_json


def _record(stance="BUY", price=100.0, base=150.0, **over):
    case = {"growth": 0.05, "reason": "r"}
    plan = {"bear": {**case, "value": 60.0}, "base": {**case, "value": base},
            "bull": {**case, "value": 220.0}, "price": price, "market_cap": 1e9, "fcf_base": 1e8,
            "discount_rate": 0.1, "years": 10, "terminal_growth": 0.03, "review_by": "2027-06-25"}
    return {"as_of": "2026-12-25", "cache_key": "a-paaaaaaaa-cbbbbbbbb-2026-12-25",
            "screening_call": {"stance": stance, "conviction": "MEDIUM", "plan": plan}, **over}


def _html(rec, **metrics):
    return render_html_body(report_vm(
        [leader_vm(assessment=_assessment_vm(rec), metrics=MetricsVM(**metrics))],
        session=date(2026, 12, 25)))


def test_the_price_line_warns_that_the_low_value_is_not_a_floor():
    html = _html(_record(), max_drawdown=-0.34, price=100.0, earnings_days_to_next=40)
    assert "$60.00" in html and "−40% from the price" in html and "+50% from the price" in html
    assert "not the lowest possible price" in html and "the stock fell 34% from a high" in html
    assert "The price is not above the “buy below” value." in html
    assert "Next results: about 2027-02-03." in html and "again by 2027-06-25" in html
    assert "Buy below: $150.00 a share." in html        # the exact plan lines stay in the fold
    assert "at the call." not in html


def test_a_buy_above_its_own_plan_says_so():
    assert "the plan itself does not support a buy now" in _html(_record(base=90.0))


def _gap_record(stance, price=100.0, base=150.0):
    rec = _record(stance, price, base)
    rec["screening_call"]["plan"]["buy_below"] = base / 1.25
    return rec


def test_the_card_shows_buy_below_with_the_safety_gap():
    html = _html(_gap_record("BUY"))
    assert "(buy below)" not in html and "As expected" in html and "$150.00" in html
    assert "The price is not above the “buy below” value. That value is $120.00" in html
    assert "the plan itself does not support a buy now" in _html(_gap_record("BUY"), price=130.0)


def test_the_verdict_uses_the_price_now_not_the_price_at_the_call():
    html = _html(_record(), price=160.0)
    assert "The price was $100.00 at the call." in html and "Price $160.00" in html
    assert "the plan itself does not support a buy now" in html
    assert "is not above the “buy below” value" not in html


def test_a_negative_ratio_never_reads_as_cheap_or_as_low_debt():
    html = _html(_record(), pe_ttm=-12.0, peg=-1.5, debt_to_equity=-3.2)
    assert html.count(">not useful<") == 3 and "$-" not in html and "-1.5" not in html


def test_a_value_that_is_not_a_number_counts_as_missing():
    nan = float("nan")
    html = _html(_record(), price=nan, market_cap=nan, revenue_cagr=nan, max_drawdown=nan)
    assert "nan" not in html.lower().replace("finance", "") and "No data: Sales growth" in html


def test_an_unscored_stock_does_not_pass_the_warning_checks():
    html = render_html_body(report_vm([leader_vm(scored=False)]))
    assert "too little data to check for warnings" in html and "found no warning" not in html


def test_a_reported_event_is_a_warning_because_it_can_be_a_bankruptcy():
    html = render_html_body(report_vm([leader_vm(flags=["recent_8k"])]))
    assert "found no warning" not in html and "Also good to know" not in html


def test_a_filing_section_that_the_model_did_not_see_is_named_in_the_first_card():
    html = _html(_record(stub_sections=["Item 1A (Risk Factors)"]))
    assert html.index("Item 1A (Risk Factors)") < html.index(">Warnings<")


def test_the_score_table_marks_a_gate_and_a_warning():
    html = render_html_body(report_vm([
        leader_vm(ticker="AA", gates=["negative_fcf"], flags=["value_trap"]),
        leader_vm(ticker="BB", flags=["value_trap"]), leader_vm(ticker="CC", flags=["passive_13g"])]))
    assert ">AA ⛔<" in html and ">BB ⚠️<" in html and ">CC<" in html


def test_the_word_list_has_only_the_terms_in_the_text():
    assert [t for t, _ in plain.terms_in("GAAP earnings and a high FCF yield")] == [
        "GAAP", "FCF", "FCF yield"]
    assert plain.terms_in("The marginal guideline of the elevator") == []
    assert "Words used here" not in _html(_record())


def test_a_clamped_call_keeps_the_takeaway_open():
    rec = _record("HOLD", synthesis="Model view.")
    rec["screening_call"] |= {"stance_clamped": True, "model_stance": "BUY", "clamp_note": "x gate"}
    html = _html(rec)
    assert html.index("Model view.") < html.index(">Warnings<")


def test_the_debt_and_the_masked_scores_get_their_own_words():
    assert plain.debt_answer(None) == "No number for the debt."
    assert plain.debt_answer(0.0) == "Its cash covers its debt."
    assert "2.5 times its yearly earnings" in plain.debt_answer(2.5)
    assert "does not fit this type of company" in plain.answer(("value",), {}, {"value"})
    assert "not enough data" in plain.answer(("value",), {"value": None})


def test_no_price_line_for_a_hold_and_a_reason_for_a_bad_plan():
    assert "What could the stock be worth?" not in _html(_record("HOLD"))
    rec = _record()
    rec["screening_call"]["plan"]["not_shown"] = "the price is missing"
    html = _html(rec)
    assert "No trade plan: the price is missing." in html and 'class="bar"' not in html


def test_equal_values_do_not_divide_by_zero():
    rec = _record(base=100.0)
    for name in ("bear", "bull"):
        rec["screening_call"]["plan"][name]["value"] = 100.0
    assert "left:50.0%" in _html(rec)


@pytest.mark.parametrize("text, expected", [
    ("Uber moves people. It also moves food.", "Uber moves people. It also moves food."),
    ("Sold by Foo Inc. Most sales are in the U.S. Government channel. " + "More text. " * 40,
     "Sold by Foo Inc. Most sales are in the U.S. Government channel."),
    ("One sentence with no end", "One sentence with no end"),
    ("", ""),
])
def test_first_sentences_keeps_whole_sentences(text, expected):
    assert plain.first_sentences(text, limit=70) == expected


def _write(folder, day, stance, conviction="MEDIUM", prompt="aaaaaaaa"):
    path = folder / f"a-p{prompt}-c1-{day}.json"
    path.write_text(json.dumps({"as_of": f"{day}T10:00:00Z", "cache_key": f"a-p{prompt}-cb-{day}",
                                "screening_call": {"stance": stance, "conviction": conviction}}))
    return path.with_suffix(".md")


def test_the_report_compares_the_call_with_the_newest_earlier_brief(tmp_path):
    _write(tmp_path, "2026-08-16", "AVOID")
    _write(tmp_path, "2026-12-16", "HOLD", prompt="cccccccc")
    (tmp_path / "x.industry.json").write_text("[]")
    (tmp_path / "broken.json").write_text("{")
    brief = _write(tmp_path, "2026-12-25", "BUY")
    rec = _record_json(brief)
    assert rec["previous_call"] == {"as_of": "2026-12-16", "stance": "HOLD", "conviction": "MEDIUM",
                                    "same_method": False}
    html = _html(rec)
    assert "Changed: the report of 2026-12-16 said Hold. The method also changed" in html


def test_the_last_of_two_briefs_on_one_day_is_the_previous_call(tmp_path):
    for hour, stance in ((9, "BUY"), (15, "AVOID"), (11, "HOLD")):
        (tmp_path / f"{stance}.json").write_text(json.dumps(
            {"as_of": f"2026-12-16T{hour:02d}:00:00Z", "screening_call": {"stance": stance}}))
    rec = _record_json(_write(tmp_path, "2026-12-25", "BUY"))
    assert rec["previous_call"]["stance"] == "AVOID" and rec["previous_call"]["same_method"] is None


def test_the_first_brief_has_no_comparison(tmp_path):
    rec = _record_json(_write(tmp_path, "2026-12-25", "BUY"))
    assert rec["previous_call"] is None and 'class="change"' not in _html(rec)


def test_the_same_call_is_named_as_the_same(tmp_path):
    _write(tmp_path, "2026-12-16", "BUY", "LOW")
    html = _html(_record_json(_write(tmp_path, "2026-12-25", "BUY")))
    assert "Same call as the report of 2026-12-16, but the confidence was low then." in html


def test_the_last_year_pe_has_its_own_name_and_is_not_missing_data():
    html = _html(_record(), pe_ttm=12.5, pe_last_year=18.16)
    assert "Price for $1 of yearly profit" in html and "$18" in html
    assert "Price for $1 of last year" in html
    assert "Price for $1 of last year" not in _html(_record(), pe_ttm=12.5)


def test_the_value_answer_says_when_the_last_12_months_disagree():
    assert plain.pe_answer(36.6, 13.0, 17.3).endswith("the price is higher than usual.")   # UBER
    assert plain.pe_answer(15.0, 29.0, 20.0).endswith("the price is lower than usual.")
    assert "loss" in plain.pe_answer(-8.0, 13.0, 17.3)
    for agree in ((12.5, 18.2, 30.3), (None, 13.0, 17.3), (36.6, None, 17.3), (36.6, 13.0, None)):
        assert plain.pe_answer(*agree) == ""
    assert "higher than usual" in _html(_record(), pe_ttm=36.6, pe_last_year=13.0, pe_median_5y=17.3)


def test_the_value_card_names_the_yearly_return_of_the_plan():
    rec = _record()
    rec["screening_call"]["plan"]["discount_rate"] = 0.08
    html = _html(rec)
    assert "assume that you want a return of 8% a year" in html[:html.index("How these values are made")]


def test_a_stock_without_research_beside_a_researched_one_has_no_call_yet():
    note = "scores only, no call yet (send /deep AZN)"
    azn, ko = leader_vm(ticker="AZN"), leader_vm(ticker="KO", assessment=_assessment_vm(_record()))
    html = render_html_body(report_vm([azn, ko], session=date(2026, 12, 25)))
    assert html.count("no call yet") == 1 and note in html
    assert "no call yet" not in render_html_body(report_vm([azn], session=date(2026, 12, 25)))
