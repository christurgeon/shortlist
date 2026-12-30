"""The /deep HTML layout: the calls first, the decision open, supporting detail one tap away."""
import re
from datetime import date

from factories import leader_vm, report_vm
from shortlist.bot.report.sections import render_html_body
from shortlist.bot.report.viewmodel import AssessmentVM, FindingVM, MetricsVM


def _leader(ticker, comp, assessment=None, flags=None, metrics=None):
    return leader_vm(ticker=ticker, composite=comp, subscores={"quality": 70}, flags=flags or [],
                     metrics=metrics or MetricsVM(pe_ttm=30.0), assessment=assessment)


def _vm(*leaders):
    return report_vm(list(leaders), session=date(2026, 10, 18))


def _call(**over):
    base = dict(call_stance="HOLD", call_label="Hold", call_conviction="MEDIUM",
                call_rationale="heavy_insider_selling overrode the model's Buy.",
                call_model_stance="BUY")
    return AssessmentVM(**{**base, **over})


def _folds(html):
    return re.findall(r'<details class="block fold"><summary>([^<]*)</summary>', html)


def test_the_calls_come_first_and_an_override_shows_its_reason():
    body = render_html_body(_vm(_leader("NVDA", 77.4, _call(takeaway="Model view.")),
                                _leader("DECK", 78.9, _call(call_stance="BUY", call_label="Buy",
                                                            call_model_stance="", takeaway="Cheap."))))
    strip = body[:body.index("Scores side by side")]
    assert "gate override" in strip and "overrode the model&#x27;s Buy" in strip
    assert "Model view." not in strip and "Cheap." in strip
    assert "Screen only — not advice." in strip and "do not have a proven record yet" in strip


def test_no_calls_strip_for_one_stock_or_without_a_call():
    assert 'class="calls"' not in render_html_body(_vm(_leader("AAPL", 80), _leader("MSFT", 70)))
    one = render_html_body(_vm(_leader("NVDA", 77, _call())))
    assert 'class="calls"' not in one and 'class="board"' not in one and "gate override" in one


def test_each_stock_stays_together_and_opens_with_the_answer():
    a = _call(call_stance="BUY", call_label="Buy", call_model_stance="", takeaway="Take.",
              call_rationale="Cheap on FCF yield.",
              business_model="Shoes. " + "Long detail about channels. " * 20, bull_case="Bull.",
              bear_case="Bear.", red_flags=[FindingVM(claim="going concern")],
              risks=[FindingVM(claim=f"risk {i}") for i in range(6)], change_my_mind=["HOKA slows"],
              moat="Brand.", capital_allocation="Buybacks.",
              management_findings=[FindingVM(claim="no debt")])
    html = render_html_body(_vm(_leader("DECK", 79, a, flags=["late_filing"]), _leader("KO", 60)))
    deck = html[html.index('id="stock-DECK"'):html.index('id="stock-KO"')]
    order = ["worth buying at this price", "Cheap on FCF yield.", "Shoes.", "Bull.", "Bear.", "HOKA slows", "read these first",
             "did not file a report on time", "going concern", "Is it a good business?",
             "The full research", "Take.", "risk 0", "risk 2", "3 more", "risk 3"]
    assert [deck.index(x) for x in order] == sorted(deck.index(x) for x in order)
    # Everything against the stock is above the closed research card.
    assert deck.index("going concern") < deck.index('<details class="card depth">')
    assert _folds(deck) == ["What would change the call", "Words used here: FCF, FCF yield", "3 more",
                            "Protection from rivals (moat)", "Business model",
                            "How management uses the money"]
    for folded in ("Brand.", "Buybacks.", "no debt", "risk 5"):
        assert folded in deck


def test_missing_numbers_become_one_no_data_line():
    html = render_html_body(_vm(_leader("FIN", 50, metrics=MetricsVM(pe_ttm=12.0))))
    assert ">$12<" in html and "No data: Sales growth per year" in html


def test_a_group_without_a_score_says_so():
    html = render_html_body(_vm(_leader("FIN", 50)))
    assert "Strong quality." in html and html.count("There is not enough data for a score.") == 3


def test_the_stylesheet_carries_no_control_characters():
    # _CSS is a plain Python string: a CSS escape like "\201C" is read as an octal escape and
    # reaches the browser as a control character, which rendered "“” Evidence" as "C D".
    from shortlist.bot.report.html import _CSS
    assert not [c for c in _CSS if ord(c) < 32 and c not in "\n\t"]


def test_a_fold_summary_counts_the_evidence_marks_it_hides():
    from shortlist.bot.report.viewmodel import ReconciliationVM
    a = _call(reconciliation=[ReconciliationVM(signal="value", tension="t", status="unverified"),
                              ReconciliationVM(signal="quality", tension="q", status="verified")],
              management_findings=[FindingVM(claim="no debt", status="inference")],
              capital_allocation="Buybacks.")
    folds = _folds(render_html_body(_vm(_leader("DECK", 79, a))))
    assert "Where the reports and the scores disagree · 1 unverified" in folds
    assert "How management uses the money · 1 no filing quote" in folds


def test_the_closed_research_card_counts_the_marks_inside_it():
    a = _call(risks=[FindingVM(claim="r", status="unverified")],
              moat_sources=[FindingVM(claim="m", status="inference")])
    html = render_html_body(_vm(_leader("DECK", 79, a)))
    assert "Risks, news, comparisons and sources · 1 unverified · 1 no filing quote" in html


def test_the_rank_column_has_no_percentage_width():
    # A percentage width in a max-content table makes the whole table thousands of pixels wide.
    from shortlist.bot.report.html import _CSS
    assert not re.search(r"\.board \.rk\{[^}]*%", _CSS)


def test_every_kind_of_fold_gets_the_same_arrow_and_no_other_marker():
    from shortlist.bot.report.html import _CSS
    assert 'summary::after{content:""' in _CSS and "details[open]>summary::after{" in _CSS
    assert not re.search(r"[▸▾]", _CSS)


def test_the_page_loads_nothing_from_the_network():
    from shortlist.bot.report.html import document
    out = document("Shortlist", "")
    assert "http" not in out and "@import" not in out
