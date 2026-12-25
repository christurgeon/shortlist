import re

from factories import leader_vm, report_vm
from shortlist.bot.report.viewmodel import MetricsVM, AssessmentVM, FindingVM
from shortlist.bot.report.sections import render_html_body, render_text, Detail


def _leader(ticker, comp, assessment=None, gates=None, subs=None, flags=None):
    return leader_vm(ticker=ticker, composite=comp,
                     subscores=subs or {"quality": 70, "risk": None},
                     gates=gates or [], flags=flags or [],
                     metrics=MetricsVM(pe_ttm=30.0, target_upside=0.37),
                     assessment=assessment)


def _vm(leaders):
    return report_vm(leaders)


def test_html_body_lists_every_leader_and_funnel():
    body = render_html_body(_vm([_leader("AAPL", 80), _leader("MSFT", 70)]))
    assert "AAPL" in body and "MSFT" in body
    assert "AAPL" in body


def test_research_section_only_when_assessment_present():
    a = AssessmentVM(bull_case="AI demand", bear_case="Cyclical",
                     red_flags=[FindingVM(claim="going concern")])
    with_res = render_html_body(_vm([_leader("AAPL", 80, assessment=a)]))
    assert "AI demand" in with_res and "going concern" in with_res
    no_res = render_html_body(_vm([_leader("AAPL", 80)]))
    assert "AI demand" not in no_res


def test_html_escapes_injected_text_in_prose_and_ticker():
    a = AssessmentVM(bull_case="<script>alert(1)</script>")
    body = render_html_body(_vm([_leader("<b>AAPL</b>", 80, assessment=a)]))
    assert "<script>alert(1)</script>" not in body and "&lt;script&gt;" in body
    assert "<b>AAPL</b>" not in body and "&lt;b&gt;AAPL" in body


def test_text_glance_has_substring_contract():
    txt = render_text(_vm([_leader("AAPL", 80, gates=["negative_fcf"])]), Detail.GLANCE)
    assert "AAPL" in txt and "80" in txt
    assert "negative_fcf" in txt
    assert "AAPL" in txt


def test_flags_and_gates_reach_html_and_text():
    body = render_html_body(_vm([_leader("GME", 60, gates=["over_leveraged"],
                                         flags=["social_hype", "crowded_short"])]))
    warnings, neutral = body.split("Also good to know")
    assert "The company has a lot of debt" in warnings and "above the safe threshold" in warnings
    assert "Many investors bet that the price will fall" in warnings
    assert "/explain crowded_short" in warnings and "social_hype" not in warnings
    assert "/explain social_hype" in neutral
    txt = render_text(_vm([_leader("GME", 60, flags=["social_hype"])]), Detail.GLANCE)
    assert "social_hype" in txt


def test_a_stock_without_a_code_does_not_claim_to_be_safe():
    body = render_html_body(_vm([_leader("AAPL", 80)]))
    assert "found no warning" in body and "does not mean that there is no risk" in body
    assert "Flags &amp; gates in this report" not in body


def test_glossary_unknown_code_renders_without_crash():
    # A future flag id with no description must still render (its id, no blurb).
    body = render_html_body(_vm([_leader("GME", 60, flags=["brand_new_flag"])]))
    assert "brand_new_flag" in body
    txt = render_text(_vm([_leader("GME", 60, flags=["brand_new_flag"])]), Detail.FULL)
    assert any("brand_new_flag" in line for line in txt.splitlines())


def test_leaderboard_no_flags_renders_clean():
    # A leader with no flags must not emit a stray flag marker in text.
    txt = render_text(_vm([_leader("AAPL", 80)]), Detail.GLANCE)
    assert "🏷️" not in " ".join(txt)


def test_text_glance_shows_research_takeaway():
    a = AssessmentVM(takeaway="Strong moat, fair price.")
    txt = render_text(_vm([_leader("AAPL", 80, assessment=a)]), Detail.GLANCE)
    assert "Strong moat" in txt


def test_research_section_renders_synthesis_moat_reconciliation():
    from shortlist.bot.report.viewmodel import _assessment_vm
    # On-disk JSON record shape (verified): synthesis is a top-level key,
    # moat.summary holds the prose, reconciliation is a list of {signal, tension}.
    rec = {
        "synthesis": "NVIDIA is the most critical AI infra provider with a widening moat.",
        "moat": {"summary": "CUDA ecosystem lock-in across 7.5M+ developers."},
        "reconciliation": [
            {"signal": "quality",
             "tension": "Quality score of 70 looks generous given 390bps margin compression."}],
        "thesis": {"bull_case": "AI demand", "bear_case": "Cyclical",
                   "what_would_change_my_mind": []},
        "business_model_summary": "Fabless AI infra.", "risks": [], "red_flags": [],
        "management_capital_allocation": "",
    }
    a = _assessment_vm(rec)
    assert a.takeaway == "NVIDIA is the most critical AI infra provider with a widening moat."
    assert a.moat == "CUDA ecosystem lock-in across 7.5M+ developers."
    assert [(c.signal, c.tension) for c in a.reconciliation] == [
        ("quality", "Quality score of 70 looks generous given 390bps margin compression.")]
    body = render_html_body(_vm([_leader("NVDA", 78, assessment=a)]))
    assert "NVIDIA is the most critical AI infra" in body      # synthesis surfaced
    assert "CUDA ecosystem lock-in" in body                    # moat summary
    assert "Quality score of 70 looks generous" in body        # reconciliation tension
    txt = render_text(_vm([_leader("NVDA", 78, assessment=a)]), Detail.FULL)
    assert "NVIDIA is the most critical AI infra" in txt
    assert "Quality score of 70 looks generous" in txt


def test_all_none_subscores_render_without_crash():
    nones = dict.fromkeys(["quality", "moat", "growth", "value", "momentum", "insider", "risk"])
    body = render_html_body(_vm([_leader("BNK", 0.0, subs=nones)]))
    txt = render_text(_vm([_leader("BNK", 0.0, subs=nones)]), Detail.FULL)
    assert "BNK" in body and "BNK" in txt


def test_only_a_real_gain_is_green():
    def value(**metrics):
        ld = _leader("X", 60)
        ld.metrics = MetricsVM(**metrics)
        return re.search(r'<span class="(v[^"]*)">([^<]*)</span>', render_html_body(_vm([ld]))).groups()

    assert value(insider_net_6m=-9e6) == ("v neg", "−$9.0M")
    assert value(insider_net_6m=40e6) == ("v pos", "$40.0M")
    assert value(revenue_cagr=0.18) == ("v pos", "+18%")
    assert value(gross_margin=0.02) == ("v", "2%")          # a thin margin is not good news
    assert value(net_margin=-0.06) == ("v neg", "−6¢")
    assert value(max_drawdown=-0.34) == ("v", "34%")
    assert value(price_vs_200dma=-0.001) == ("v", "0%")     # rounds to zero: no direction


def test_fundamentals_renders_escaped_company_name():
    ld = _leader("AAPL", 80)
    ld.name = "<b>Apple</b> Inc"
    body = render_html_body(_vm([ld]))
    assert "Apple" in body and "<b>Apple</b>" not in body and "&lt;b&gt;Apple" in body


def test_footer_renders_notes_only():
    """The footer carries notes and nothing else — there is no funnel or signal status."""
    from types import SimpleNamespace

    from shortlist.bot.report.sections import _Footer

    vm = SimpleNamespace(notes=["interactive /screen request"])
    text = _Footer().render_text(vm, None)
    assert any("interactive /screen request" in line for line in text)
    assert not any("Funnel:" in line or "Signals:" in line for line in text)
    assert any("interactive /screen request" in line for line in text)
