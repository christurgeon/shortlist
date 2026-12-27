import re
from datetime import date
from types import SimpleNamespace

from factories import leader_vm, report_vm
from shortlist.bot import chat
from shortlist.bot.report import plain
from shortlist.bot.report.sections import render_html_body
from shortlist.bot.report.viewmodel import AssessmentVM, FindingVM, MetricsVM
from shortlist.research.decision import DecisionSection, Point
from shortlist.research.models import ScreeningCall, stub_sections_note


def _decided(stance="AVOID", *, reason="The multiple is high.", **call):
    return AssessmentVM(call_stance=stance, call_label=stance.title(), decision=DecisionSection(
        status="shown", ticker="NKE", brief_stance=stance,
        call=ScreeningCall(stance=stance, conviction="MEDIUM", rationale=reason, **call),
        changes=[Point("Estimates fell.", ["consensus"], direction="weakens")],
        catalysts=[Point("Q3 results", date="2027-03-18")],
        exit_if=["Margins recover.", "China grows."]))


def _nke(assessment, **over):
    return leader_vm(**{"ticker": "NKE", "composite": 45.0, "assessment": assessment,
                        "metrics": MetricsVM(price=33.29, pe_ttm=27.0), **over})


def _visible(html):
    return re.sub(r"<details>.*?</details>", "", html, flags=re.S)


def _in_order(text, *parts):
    at = [text.index(p) for p in parts]
    assert at == sorted(at), at


def test_deep_answer_leads_with_the_call_and_folds_the_rest():
    m = chat.deep_message(report_vm([_nke(_decided())]), {}, None)
    _in_order(m.html, "<h2>NKE: Avoid</h2>", "Medium confidence · $33.29 · 2026-06-04",
              plain.STANCE_MEANING["AVOID"], "Wrong if:", "<summary>Why</summary>",
              "The multiple is high.", "Estimates fell.", "<summary>The numbers</summary>",
              "<summary>What to watch next</summary>", "2027-03-18: Q3 results",
              "Screening only, not advice")
    seen = _visible(m.html)
    assert "Margins recover." in seen
    assert "China grows." not in seen and "The multiple is high." not in seen
    assert m.buttons == [[("Run again", "d:NKE")]]


def test_the_plain_text_has_the_same_facts_and_no_tags():
    m = chat.deep_message(report_vm([_nke(_decided())]), {}, None)
    for fact in ("NKE: Avoid", "Margins recover.", "The multiple is high.", "45 of 100",
                 "2027-03-18: Q3 results", "Screening only, not advice"):
        assert fact in m.text
    assert "<" not in m.text


def test_the_numbers_table_is_short_and_never_prints_none():
    full = MetricsVM(price=1.0, pe_ttm=27.0, pe_median_5y=30.0, fcf_yield=0.05,
                     net_debt_to_ebitda=1.5, revenue_cagr=0.1)
    m = chat.deep_message(report_vm([_nke(_decided(), metrics=full)]), {}, None)
    assert m.html.count("<tr>") <= 5 and "45 of 100" in m.html and "5%" in m.html
    bare = chat.deep_message(report_vm([_nke(_decided(), metrics=MetricsVM())]), {}, None)
    assert bare.html.count("<tr>") <= 5 and "None" not in bare.html


def test_an_unscored_stock_never_shows_a_score():
    m = chat.deep_message(report_vm([_nke(_decided(), scored=False, composite=0.0)]), {}, None)
    assert "0 of 100" not in m.html and "not scored" in m.html


def test_a_rule_that_replaced_the_call_is_visible():
    a = _decided("HOLD", stance_clamped=True, model_stance="BUY", clamp_note="value_trap")
    seen = _visible(chat.deep_message(report_vm([_nke(a)]), {}, None).html)
    assert "A rule replaced the model's Buy: “It looks cheap, but maybe for a good reason”." in seen
    assert "The model's own call was wrong if: Margins recover." in re.sub(r"<[^>]+>", "", seen)
    assert "Wrong if:" not in seen and "Also wrong if" not in seen
    assert plain.STANCE_MEANING["HOLD"] not in seen


def test_missing_evidence_is_visible():
    a = _decided()
    a.decision.missing = ["consensus"]
    assert "No evidence from:" in _visible(chat.deep_message(report_vm([_nke(a)]), {}, None).html)


def test_skipped_research_gives_the_reason_and_no_call():
    m = chat.deep_message(report_vm([_nke(None)]), {"NKE": "assessment failed"}, None)
    assert "Research not available: assessment failed" in _visible(m.html)
    assert "Wrong if" not in m.html and "Why" not in m.html and "45 of 100" in m.html


def test_a_phase_note_explains_a_missing_call():
    m = chat.deep_message(report_vm([_nke(None)]), {}, "research skipped: kill-switch")
    assert "research skipped: kill-switch" in _visible(m.html)


def test_model_text_is_never_markup():
    m = chat.deep_message(report_vm([_nke(_decided(reason='<b>5</b> & "6"'))]), {}, None)
    assert "&lt;b&gt;5&lt;/b&gt; &amp;" in m.html and "<b>5" not in m.html
    assert '<b>5</b> & "6"' in m.text


def test_two_stocks_have_two_headings_and_one_disclaimer():
    vm = report_vm([_nke(_decided()), _nke(_decided(), ticker="AXON")])
    m = chat.deep_message(vm, {}, None)
    assert m.html.count("<h2>") == 2 and m.html.count("Screening only") == 1
    assert m.buttons == [[("Run again: NKE", "d:NKE")], [("Run again: AXON", "d:AXON")]]


def test_warnings_use_plain_words():
    vm = report_vm([_nke(_decided(), gates=["negative_fcf"], flags=["value_trap", "recent_8k"])])
    for m in (chat.deep_message(vm, {}, None), chat.screen_message(vm)):
        assert plain.CODE_LABELS["negative_fcf"] in m.html
        assert plain.CODE_LABELS["value_trap"] in m.html
        assert "negative_fcf" not in m.html and "value_trap" not in m.html
    assert "<summary>Warnings (3)</summary>" in chat.deep_message(vm, {}, None).html


def test_screen_answer_is_a_score_table_with_a_research_button_for_each_stock():
    vm = report_vm([_nke(None, subscores={"quality": 48.0, "value": None}),
                    _nke(None, ticker="LULU", scored=False)])
    m = chat.screen_message(vm)
    assert "<td>NKE</td><td>45</td><td>48</td>" in m.html
    assert "<td>LULU</td><td>–</td>" in m.html
    assert m.buttons == [[("Full research: NKE", "d:NKE")], [("Full research: LULU", "d:LULU")]]


def test_a_very_long_answer_stays_within_the_telegram_limit_and_keeps_the_call():
    a = _decided()
    a.decision.changes = [Point("x" * 900, ["news"], direction="weakens") for _ in range(60)]
    m = chat.deep_message(report_vm([_nke(a)]), {}, None)
    assert len(m.html) <= 32000 and "NKE: Avoid" in m.html and "2027-03-18" in m.html


def test_choice_for_a_listed_ticker_shows_the_company():
    m = chat.choice_message("NKE", "NIKE, Inc.", True)
    assert "NIKE, Inc. (NKE)" in m.text
    assert m.buttons == [[("Quick score", "s:NKE"), ("Full research", "d:NKE")]]


def test_choice_for_an_unlisted_word_offers_only_the_free_check():
    m = chat.choice_message("HELLO", None, False)
    assert "I do not find HELLO in the SEC company list." in m.text
    assert m.buttons == [[("Try a quick score", "s:HELLO")]]


def test_choice_without_the_list_offers_both():
    m = chat.choice_message("NKE", None, None)
    assert "NKE" in m.text and len(m.buttons[0]) == 2


def test_recent_has_one_button_for_each_report():
    m = chat.recent_message([("NKE", "2026-12-26"), ("AXON", "2026-12-25")])
    assert m.buttons == [[("NKE · 2026-12-26", "r:NKE")], [("AXON · 2026-12-25", "r:AXON")]]


def _filings_only(stance="BUY", **over):
    return AssessmentVM(**{"call_stance": stance, "call_label": stance.title(),
                           "call_conviction": "MEDIUM", "call_rationale": "Cheap.", **over})


def _open_text(assessment, note=None):
    return _visible(chat.deep_message(report_vm([_nke(assessment)]), {}, note).html)


def test_a_failed_decision_step_is_visible():
    a = _filings_only(decision=DecisionSection("unavailable", "The decision was unavailable."))
    assert "The decision was unavailable. This is the filings-only call." in _open_text(a)


def test_a_time_limit_is_visible_when_a_call_exists():
    note = "research stopped: phase budget 2800s exceeded"
    m = chat.deep_message(report_vm([_nke(_decided()), _nke(_decided(), ticker="AXON")]), {}, note)
    assert _visible(m.html).count(note) == 1
    assert _open_text(None, note).count(note) == 1


def test_filing_text_that_the_model_never_saw_is_visible():
    assert "Not extracted from the 10-K: Item 7" in _open_text(_filings_only(stub_sections=["Item 7"]))


def test_red_flags_from_the_filing_are_warnings():
    a = _filings_only(red_flags=[FindingVM(claim="Auditor resigned", status="verified"),
                                 FindingVM(claim="Odd sales", status="unverified")])
    m = chat.deep_message(report_vm([_nke(a, flags=["value_trap"])]), {}, None)
    assert "<summary>Warnings (3)</summary>" in m.html
    assert "From the filing: Auditor resigned</li>" in m.html
    assert "From the filing: Odd sales (unverified)</li>" in m.html


def test_two_calls_that_differ_are_visible():
    a = _decided("HOLD")
    a.call_stance, a.call_label = "BUY", "Buy"
    assert "The call from the filings only is Buy. The two calls differ." in _open_text(a)
    assert "filings only" not in _open_text(_decided())


def test_a_missing_price_ratio_says_no_data():
    m = chat.deep_message(report_vm([_nke(_decided(), metrics=MetricsVM())]), {}, None)
    assert "<td>Price for $1 of yearly profit</td><td>no data</td>" in m.html


def test_a_known_results_date_adds_a_reminder_button():
    m = chat.deep_message(report_vm([_nke(_decided(), metrics=MetricsVM(earnings_days_to_next=10))]), {}, None)
    assert m.buttons == [[("Run again", "d:NKE"), ("Remind me after earnings", "e:NKE:2026-06-14")]]


def _filings_only(stance="BUY", **over):
    return AssessmentVM(call_stance=stance, call_label=stance.title(), call_conviction="MEDIUM", **over)


def test_a_buy_above_its_own_buy_below_value_says_so():
    plan = SimpleNamespace(price=100.0, base=SimpleNamespace(value=70.0))
    def seen(stance, price):
        ld = _nke(_filings_only(stance, call_plan_values=plan), metrics=MetricsVM(price=price))
        return _visible(chat.deep_message(report_vm([ld]), {}, None).html)
    warning = "The price is above the “buy below” value"
    assert warning in seen("BUY", 100.0)
    assert warning not in seen("BUY", 60.0) and warning not in seen("AVOID", 100.0)
    assert warning in seen("BUY", None)                    # the price at the call decides


def test_only_a_changed_call_is_named():
    def seen(change):
        a = _filings_only(call_change=change)
        return _visible(chat.deep_message(report_vm([_nke(a)]), {}, None).html)
    assert "Changed: the report of 2026-05-01 said Avoid." in seen("Changed: the report of 2026-05-01 said Avoid.")
    assert "Same call" not in seen("Same call as the report of 2026-05-01.")


def test_a_brief_without_a_call_is_not_called_missing():
    a = AssessmentVM(takeaway="Good.", stub_sections=["item1a"])
    html = chat.deep_message(report_vm([_nke(a)]), {}, None).html
    assert "The research gave no call. Read the report." in html and "not available" not in html
    assert stub_sections_note(["item1a"]) in html.replace("&quot;", '"')


def test_a_score_from_little_data_says_so():
    vm = report_vm([_nke(None, thin=True)])
    assert "little data" in _visible(chat.screen_message(vm).html)
    assert "little data" in chat.deep_message(vm, {}, None).html
    assert "little data" not in chat.screen_message(report_vm([_nke(None)])).html


def test_a_missing_price_and_a_masked_row_are_named():
    bare = chat.deep_message(report_vm([_nke(_decided(), metrics=MetricsVM())]), {}, None)
    assert "no price" in _visible(bare.html)
    masked = chat.deep_message(report_vm([_nke(_decided(), masked={"fcf_yield"})]), {}, None)
    assert "Cash made, as a share of the price" in masked.html and "does not fit this type of company" in masked.html


def test_a_fold_that_is_cut_says_so_and_is_never_empty():
    flags = [FindingVM(claim=f"{i} " + "x" * 900, status="verified") for i in range(60)]
    html = chat.deep_message(report_vm([_nke(_filings_only(red_flags=flags))]), {}, None).html
    assert len(html) <= 32_000 and "More in the report." in html
    one = [FindingVM(claim="y" * 33_000, status="verified")]
    html = chat.deep_message(report_vm([_nke(_filings_only(red_flags=one))]), {}, None).html
    assert len(html) <= 32_000 and "More in the report." in html


def test_the_reminder_does_not_state_an_estimate_as_a_fact():
    m = chat.reminder_message("NKE", date(2027, 3, 18))
    assert "expected about 2027-03-18" in m.text and "planned" not in m.text


def test_the_report_does_not_present_the_exits_of_a_replaced_call_as_its_own():
    clamped = {"stance_clamped": True, "model_stance": "BUY", "clamp_note": "value_trap"}
    def html(a):
        return render_html_body(report_vm([_nke(a)])).replace("&#x27;", "'")
    assert "What would prove the model's own call wrong" in html(_decided("HOLD", **clamped))
    assert "What would prove this call wrong" not in html(_decided("HOLD", **clamped))
    assert "What would prove this call wrong" in html(_decided())
    brief = {"change_my_mind": ["Margins recover."]}
    assert "What would change the model's own call" in html(_filings_only(
        "HOLD", call_model_stance="BUY", call_rationale="A rule replaced the model's Buy.", **brief))
    assert "What would change the call" in html(_filings_only("HOLD", **brief))
