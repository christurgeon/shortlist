from datetime import date

from factories import leader_vm, report_vm
import shortlist.bot.report as R
from shortlist.bot.report import build_report
from shortlist.bot.report.sections import (
    _implied_growth_text, render_html_body, render_text)
from shortlist.bot.report.viewmodel import _metrics_vm, build_view_model
from shortlist.models import ScoreCard, StockMetrics
from shortlist.research.prompt import _quant_context
from shortlist.research.reverse_dcf import present_value

_CFG = {"enabled": True, "discount_rate": 0.10, "base_years": 3,
        "run_rate_flag_ratio": 1.5}


def _metrics(fcf, mcap=300e9, revenue_cagr=None):
    return StockMetrics(ticker="AAPL", market_cap=mcap, revenue_cagr=revenue_cagr,
                        financial_series=[{"free_cash_flow": f} for f in fcf])


def _card(m):
    return ScoreCard(ticker="AAPL", composite=70.0, quality=70, moat=60, growth=50,
                     momentum=80, value=40, opportunity=80, insider=55, metrics=m)


def _text(m, cfg=_CFG):
    return _implied_growth_text(_metrics_vm(m, reverse_dcf_cfg=cfg))


def _leader(mvm):
    return leader_vm(ticker="AAPL", subscores={"quality": 70}, metrics=mvm)


def _vm(mvm):
    return report_vm([_leader(mvm)])


def test_cell_compares_implied_growth_with_revenue_cagr():
    # base = median(10, 9, 8)B = 9B against 300B: a 3% FCF yield
    assert _text(_metrics([10e9, 9e9, 8e9], revenue_cagr=0.06)) == \
        "+14%/yr FCF for 10 yrs, then 3%, vs +6% past rev CAGR · 10% disc"


def test_cell_omits_comparison_without_revenue_cagr():
    assert _text(_metrics([10e9, 9e9, 8e9])) == "+14%/yr FCF for 10 yrs, then 3% · 10% disc"


def test_cell_names_the_limit_when_the_rate_is_out_of_range():
    assert _text(_metrics([700e9], revenue_cagr=0.06)) == \
        "below -50%/yr FCF for 10 yrs, then 3%, vs +6% past rev CAGR · 10% disc"
    assert _text(_metrics([1e6])) == "over 100%/yr FCF for 10 yrs, then 3% · 10% disc"


def test_cell_says_on_which_side_of_the_base_the_latest_fcf_is():
    assert " · latest FCF above base: " in _text(_metrics([20e9, 9e9, 8e9]))
    assert " · latest FCF below base: " in _text(_metrics([4e9, 9e9, 8e9]))


def test_cell_says_that_the_base_is_an_average_with_a_loss_year():
    text = _text(_metrics([20e9, -5e9, 9e9]))
    assert text.endswith(" · base: 3-yr average with a loss year") and "latest FCF" not in text


def test_cell_abstains_when_disabled_or_unconfigured():
    m = _metrics([10e9, 9e9, 8e9], revenue_cagr=0.06)
    assert _text(m, cfg={**_CFG, "enabled": False}) is None
    assert _text(m, cfg=None) is None
    assert _implied_growth_text(_metrics_vm(m)) is None


def test_cell_abstains_without_positive_fcf_or_market_cap():
    assert _text(_metrics([-1e9, -2e9, None])) is None
    assert _text(_metrics([10e9, 9e9, 8e9], mcap=None)) is None
    assert _text(StockMetrics(ticker="AAPL", market_cap=1000e9)) is None


def test_cell_rate_matches_the_prompt_line():
    m = _metrics([10e9, 9e9, 8e9, -3e9], mcap=150e9, revenue_cagr=0.06)
    card = _card(m)
    assert "FCF growth of 4.7% a year" in _quant_context(card, rdcfg=_CFG)
    assert _text(m).startswith("+5%/yr")


def test_html_and_text_render_the_conditional_cell():
    mvm = _metrics_vm(_metrics([10e9, 9e9, 8e9], revenue_cagr=0.06), reverse_dcf_cfg=_CFG)
    body = render_html_body(_vm(mvm))
    assert "Implied growth" in body and "+14%/yr FCF for 10 yrs, then 3%, vs +6% past rev CAGR · 10% disc" in body
    txt = render_text(_vm(mvm))
    assert "Implied growth: +14%/yr FCF for 10 yrs, then 3%, vs +6% past rev CAGR · 10% disc" in txt

    bare = _metrics_vm(_metrics([10e9, 9e9, 8e9]))
    assert "Implied growth" not in render_html_body(_vm(bare))
    assert "Implied growth" not in render_text(_vm(bare))


def test_build_report_threads_reverse_dcf_config(monkeypatch):
    monkeypatch.setattr(R, "_render_png", lambda vm: None)
    card = _card(_metrics([10e9, 9e9, 8e9], revenue_cagr=0.06))
    art = build_report([card], date(2026, 6, 4), assessments={}, reverse_dcf_cfg=_CFG)
    assert "Implied growth: +14%/yr" in art.text
    art = build_report([card], date(2026, 6, 4), assessments={})
    assert "Implied growth" not in art.text


def test_bot_default_report_fn_uses_research_reverse_dcf_config(monkeypatch):
    from shortlist.bot.telegram import TelegramBot

    class _Notifier:
        def configured(self): return True

    monkeypatch.setattr(R, "_render_png", lambda vm: None)
    bot = TelegramBot(_Notifier(), {"research": {"reverse_dcf": _CFG}})
    card = _card(_metrics([10e9, 9e9, 8e9], revenue_cagr=0.06))
    art = bot._report_fn()([card], date(2026, 6, 4), assessments={})
    assert "Implied growth: +14%/yr" in art.text


def _scored(sic):
    from pathlib import Path

    import yaml

    from shortlist.scoring import score
    cfg = yaml.safe_load((Path(__file__).parents[2] / "config.yaml").read_text())
    m = _metrics([10e9, 9e9, 8e9], revenue_cagr=0.06)
    m.sic = sic
    return score(m, cfg), cfg["research"]["reverse_dcf"]


def test_cell_abstains_when_the_scorer_masks_fcf_for_the_sector():
    card, rdcfg = _scored("6021")   # national commercial bank
    assert card.sic_bucket != "unknown"
    assert any(a["field"] == "fcf_yield" for a in card.abstentions)
    vm = build_view_model([card], date(2026, 6, 4), assessments={}, reverse_dcf_cfg=rdcfg)
    assert _implied_growth_text(vm.leaders[0].metrics) is None


def test_cell_still_shown_for_an_unknown_bucket():
    card, rdcfg = _scored(None)
    assert card.sic_bucket == "unknown"
    vm = build_view_model([card], date(2026, 6, 4), assessments={}, reverse_dcf_cfg=rdcfg)
    assert _implied_growth_text(vm.leaders[0].metrics).startswith("+14%/yr")


def test_cell_abstains_when_the_latest_fcf_is_not_positive():
    # base = the old +2B year would read as healthy; current burn must not
    assert _text(_metrics([-5e9, -3e9, 2e9], revenue_cagr=0.06)) is None
    assert _text(_metrics([0.0, 9e9, 8e9])) is None
    assert _text(_metrics([None, 10e9, 9e9, 8e9])).startswith("+14%/yr")


def test_cell_marks_a_latest_fcf_above_the_base():
    # base = median(30, 10, 8)B = 10B; latest 30B > 1.5x base
    assert _text(_metrics([30e9, 10e9, 8e9], revenue_cagr=0.25)) == \
        "+13%/yr FCF for 10 yrs, then 3%, vs +25% past rev CAGR · 10% disc · latest FCF above base: -2%/yr on it"


def test_cell_renders_zero_without_a_sign():
    cap = present_value(10e9, 0.0, 0.10, 10, 0.03)
    for m in (_metrics([10e9], cap, 0.0), _metrics([10.01e9], cap, -0.004)):
        assert _text(m) == "0%/yr FCF for 10 yrs, then 3%, vs 0% past rev CAGR · 10% disc"


def test_html_shows_the_rate_in_plain_words_with_the_exact_text_one_tap_away():
    mvm = _metrics_vm(_metrics([30e9, 10e9, 8e9], revenue_cagr=0.25), reverse_dcf_cfg=_CFG)
    body = render_html_body(_vm(mvm))
    assert "Cash growth that the price needs" in body and ">13% a year<" in body
    assert _implied_growth_text(mvm) in body
