import pytest
import json

from shortlist.research.assess import assess
from shortlist.research.payload import _parse_payload, _salvage_json
from shortlist.research.claude_cli import CliResult
from shortlist.research.models import FilingText


def _wrap(ft):
    from shortlist.research.models import FilingBundle
    return FilingBundle(tenk=ft, primary_accession=ft.accession,
                        cache_key=ft.accession, filing_date=ft.filing_date)


CONFIG = {"research": {"model": "claude-sonnet-5", "timeout_s": 30,
                       "max_risks": 8, "max_red_flags": 8}}

FILING = FilingText(
    ticker="AAPL", accession="0000320193-25-000123", filing_date="2025-10-31",
    business="The Company designs and sells smartphones.",
    mda="Net sales increased due to higher iPhone revenue.",
    risk_factors="Substantially all of the Company's manufacturing is performed by outsourcing partners.",
)

BUNDLE = _wrap(FILING)

GOOD = {
    "business_model_summary": "Designs and sells consumer devices.",
    "moat": {"summary": "Brand and ecosystem lock-in.", "sources": ["brand"], "trajectory": "stable"},
    "risks": [{"claim": "Manufacturing is outsourced",
               "evidence": "Substantially all of the Company's manufacturing is performed by outsourcing partners."}],
    "red_flags": [{"claim": "Invented flag", "evidence": "this exact phrase is not in the filing"}],
    "management_capital_allocation": "Returns cash via buybacks.",
    "reconciliation": [],
    "thesis": {"bull_case": "Durable.", "bear_case": "Pricey.",
               "what_would_change_my_mind": ["margins compress"],
               "takeaway": "High-quality franchise."},
}


def _runner_returning(text, stop_reason="end_turn", cost=0.02, error=None):
    def runner(prompt, system, model, timeout_s):
        return CliResult(text=text, cost_usd=cost, stop_reason=stop_reason, model=model, error=error)
    return runner


def test_salvage_strips_code_fences_and_prose():
    raw = 'Here is the JSON:\n```json\n{"a": 1}\n```\nThanks!'
    assert json.loads(_salvage_json(raw)) == {"a": 1}


def test_salvage_returns_none_when_no_object():
    assert _salvage_json("no braces here") is None


def test_salvage_returns_first_balanced_object_despite_trailing_brace_prose():
    # The old first-{ .. last-} slice would swallow the trailing "{y}" and fail to parse.
    raw = '{"a": 1, "b": "x"}\n\nNote: the placeholder {y} is illustrative.'
    assert json.loads(_salvage_json(raw)) == {"a": 1, "b": "x"}


def test_salvage_ignores_braces_inside_strings():
    raw = '{"note": "a } brace and a { brace inside a string"}'
    assert json.loads(_salvage_json(raw)) == {"note": "a } brace and a { brace inside a string"}


def test_salvage_returns_none_on_unbalanced_truncated_object():
    assert _salvage_json('{"a": 1, "b":') is None


def test_salvage_handles_escaped_quote_before_brace_in_string():
    # An escaped quote inside a string must not end string-tracking early; a `}` that
    # follows it is still inside the string, not the object's closing brace.
    obj = {"k": 'a \\" } still in string'}
    raw = json.dumps(obj)
    assert json.loads(_salvage_json(raw)) == obj


CALL = {"stance": "BUY", "conviction": "LOW", "rationale": "Cheap."}


def _misnested(close_root_early):
    """GOOD + CALL as the model sometimes emits it: thesis closed before 'takeaway',
    and, when close_root_early, the root closed after it with 'call' left outside."""
    body = {k: v for k, v in GOOD.items() if k != "thesis"}
    thesis = {k: v for k, v in GOOD["thesis"].items() if k != "takeaway"}
    head = json.dumps({**body, "thesis": thesis})[:-1]
    take = json.dumps(GOOD["thesis"]["takeaway"])
    tail = "}, " if close_root_early else ", "
    return f'{head}, "takeaway": {take}{tail}"call": {json.dumps(CALL)}}}'


def test_parse_payload_leaves_a_well_formed_payload_unchanged():
    assert _parse_payload(json.dumps({**GOOD, "call": CALL})) == {**GOOD, "call": CALL}


def test_parse_payload_moves_a_root_level_takeaway_into_thesis():
    p = _parse_payload(_misnested(close_root_early=False))
    assert p["thesis"] == GOOD["thesis"] and "takeaway" not in p
    assert p["call"] == CALL


def test_parse_payload_rejoins_a_root_closed_one_key_early():
    p = _parse_payload(_misnested(close_root_early=True))
    assert p["thesis"] == GOOD["thesis"] and p["call"] == CALL


def test_parse_payload_moves_a_call_nested_in_thesis_to_the_root():
    raw = json.dumps({**GOOD, "thesis": {**GOOD["thesis"], "call": CALL}})
    p = _parse_payload(raw)
    assert p["call"] == CALL and "call" not in p["thesis"]


def test_parse_payload_does_not_merge_a_separate_trailing_object():
    raw = json.dumps(GOOD) + "\n\n" + json.dumps({"call": CALL})
    assert _parse_payload(raw) == GOOD


def test_parse_payload_keeps_the_first_object_when_the_rejoin_does_not_parse():
    raw = json.dumps(GOOD) + ", and that is all."
    assert _parse_payload(raw) == GOOD


def test_parse_payload_returns_none_without_an_object():
    assert _parse_payload("no braces here") is None


def test_assess_keeps_call_and_takeaway_from_a_misnested_payload():
    a = assess(None, BUNDLE, CONFIG, runner=_runner_returning(_misnested(close_root_early=True)))
    assert a.thesis.takeaway == GOOD["thesis"]["takeaway"]
    assert a.screening_call is not None and a.screening_call.stance == "BUY"


def test_assess_accumulates_cost_across_reparse_retry():
    # First call returns unparseable JSON (cost 0.02), retry succeeds (cost 0.03);
    # the persisted cost must reflect BOTH calls, not just the second.
    seq = [CliResult(text="not json", cost_usd=0.02, stop_reason="end_turn", model="m"),
           CliResult(text=json.dumps(GOOD), cost_usd=0.03, stop_reason="end_turn", model="m")]
    calls = {"i": 0}
    def runner(prompt, system, model, timeout_s):
        r = seq[calls["i"]]
        calls["i"] += 1
        return r
    a = assess(card=None, bundle=BUNDLE, config=CONFIG, runner=runner)
    assert a is not None and calls["i"] == 2
    assert abs(a.cost_usd - 0.05) < 1e-9     # 0.02 (failed parse) + 0.03 (success)


def test_assess_happy_path_and_grounding():
    runner = _runner_returning(json.dumps(GOOD))
    a = assess(card=None, bundle=BUNDLE, config=CONFIG, runner=runner)
    assert a is not None
    assert a.synthesis == "High-quality franchise."
    assert a.cost_usd == 0.02 and a.model == "claude-sonnet-5"
    # grounded risk verifies True; fabricated red flag verifies False
    assert a.risks[0].verified is True
    assert a.red_flags[0].verified is False
    assert a.unverified_count == 1


def test_assess_salvages_fenced_json():
    runner = _runner_returning("```json\n" + json.dumps(GOOD) + "\n```")
    a = assess(card=None, bundle=BUNDLE, config=CONFIG, runner=runner)
    assert a is not None and a.business_model_summary.startswith("Designs")


def test_assess_retries_then_gives_up_returns_none():
    prompts = []
    def runner(prompt, system, model, timeout_s):
        prompts.append(prompt)
        return CliResult(text="totally not json", stop_reason="end_turn", model=model)
    a = assess(card=None, bundle=BUNDLE, config=CONFIG, runner=runner)
    assert a is None
    assert len(prompts) == 3                          # max_attempts default, then give up
    assert "could not be parsed" in prompts[1]        # retry prompt has feedback


def test_assess_trivial_evidence_is_not_verified():
    payload = {
        "business_model_summary": "x", "moat": {"summary": "x", "sources": [], "trajectory": "stable"},
        "risks": [{"claim": "Vague risk", "evidence": "the"}],   # substring of filing, but trivially short
        "red_flags": [],
        "management_capital_allocation": "x", "thesis": {"takeaway": "x"},
    }
    runner = _runner_returning(json.dumps(payload))
    a = assess(card=None, bundle=BUNDLE, config=CONFIG, runner=runner)
    assert a is not None
    assert a.risks[0].verified is False
    assert a.unverified_count == 1


def test_assess_ellipsis_evidence_is_not_verified():
    # An ellipsis-shortened quote reads as "verbatim-ish" but is not a contiguous
    # substring of the filing, so it must fail grounding — this is exactly the
    # edit the system prompt now forbids. Locks the prompt-rule ↔ verifier contract.
    payload = {
        "business_model_summary": "x", "moat": {"summary": "x", "sources": [], "trajectory": "stable"},
        "risks": [{"claim": "Manufacturing is outsourced",
                   "evidence": "Substantially all of the Company's manufacturing … by outsourcing partners."}],
        "red_flags": [],
        "management_capital_allocation": "x", "thesis": {"takeaway": "x"},
    }
    runner = _runner_returning(json.dumps(payload))
    a = assess(card=None, bundle=BUNDLE, config=CONFIG, runner=runner)
    assert a is not None
    assert a.risks[0].verified is False
    assert a.unverified_count == 1


def test_assess_skips_on_runner_error():
    runner = _runner_returning("", error="claude CLI not found on PATH")
    assert assess(card=None, bundle=BUNDLE, config=CONFIG, runner=runner) is None


def test_assess_retries_on_transient_error_then_succeeds():
    # A transient CLI failure (e.g. a timeout) must NOT sink the assessment — the
    # very next call commonly succeeds (the observed production failure mode).
    seq = [CliResult(text="", error="claude timed out after 600s", transient=True),
           CliResult(text=json.dumps(GOOD), cost_usd=0.03, stop_reason="end_turn", model="m")]
    calls = {"i": 0}
    def runner(prompt, system, model, timeout_s):
        r = seq[calls["i"]]
        calls["i"] += 1
        return r
    a = assess(card=None, bundle=BUNDLE, config=CONFIG, runner=runner)
    assert a is not None and calls["i"] == 2
    assert a.synthesis == "High-quality franchise."


def test_assess_logs_per_attempt_duration_and_outcome(capsys):
    # Each claude call emits one observability line (ticker, attempt, duration, outcome)
    # to stderr -> journald, so timeout/retry rates can be tuned against real numbers.
    seq = [CliResult(text="", error="claude timed out after 600s", transient=True),
           CliResult(text=json.dumps(GOOD), cost_usd=0.03, stop_reason="end_turn", model="m")]
    calls = {"i": 0}
    def runner(prompt, system, model, timeout_s):
        r = seq[calls["i"]]
        calls["i"] += 1
        return r
    a = assess(card=None, bundle=BUNDLE, config=CONFIG, runner=runner)
    assert a is not None
    err = capsys.readouterr().err
    assert "AAPL" in err
    assert "attempt 1/" in err and "attempt 2/" in err
    assert "outcome=transient_error" in err and "outcome=ok" in err
    assert "dur=" in err


def test_assess_does_not_retry_permanent_error():
    # A permanent failure (binary missing) is not worth retrying — give up after one call.
    calls = {"i": 0}
    def runner(prompt, system, model, timeout_s):
        calls["i"] += 1
        return CliResult(text="", error="claude CLI not found on PATH", transient=False)
    a = assess(card=None, bundle=BUNDLE, config=CONFIG, runner=runner)
    assert a is None and calls["i"] == 1


def test_assess_skips_on_truncation():
    runner = _runner_returning(json.dumps(GOOD), stop_reason="max_tokens")
    assert assess(card=None, bundle=BUNDLE, config=CONFIG, runner=runner) is None


def test_verify_grounding_conflicts():
    from shortlist.research.grounding import _verify_grounding
    from shortlist.research.models import (QualitativeAssessment, Thesis, Conflict)
    # has "manufacturing is performed by outsourcing partners"
    a = QualitativeAssessment(
        ticker="AAPL", as_of="t", filing_accession="x", filing_date="d", model="m",
        thesis=Thesis(takeaway="t"),
        reconciliation=[
            Conflict(signal="value", tension="t",
                     filing_says="manufacturing is performed by outsourcing partners",
                     verdict="contradicts"),                       # verified
            Conflict(signal="growth", tension="t",
                     filing_says="not in the filing at all", verdict="confirms"),  # unverified
            Conflict(signal="risk", tension="t", filing_says="",
                     verdict="silent"),                            # silent → silent_count
        ])
    _verify_grounding(a, BUNDLE)
    assert a.reconciliation[0].verified is True
    assert a.reconciliation[1].verified is False
    assert a.unverified_count == 1     # the non-silent unverified conflict
    assert a.silent_count == 1
    assert a.reconciliation[2].filing_says == ""   # silent quote cleared


def test_quant_context_lists_present_scores_and_omits_none():
    from shortlist.research.prompt import _quant_context
    from shortlist.models import ScoreCard, StockMetrics
    card = ScoreCard(
        ticker="AAPL", composite=72.0, quality=80.0, moat=None, growth=40.0,
        momentum=55.0, value=88.0, opportunity=88.0, insider=60.0,
        metrics=StockMetrics(ticker="AAPL", revenue_cagr=0.03), sic_bucket="unknown",
        confidence=0.8, gates=["below_min_mktcap"], flags=["crowded_short"])
    block = _quant_context(card)
    assert "QUANT CONTEXT" in block
    assert "value" in block and "88" in block       # present score shown
    assert "moat" not in block                       # None score omitted entirely
    assert "revenue_cagr" in block and "0.03" in block
    assert "below_min_mktcap" in block and "crowded_short" in block


def test_assess_passes_valid_signals():
    import json
    from shortlist.research import assess as A
    from shortlist.models import ScoreCard, StockMetrics
    payload = {
        "business_model_summary": "x",
        "moat": {"summary": "x", "sources": [], "trajectory": "stable"},
        "risks": [], "red_flags": [], "management_capital_allocation": "x",
        "reconciliation": [{"signal": "flag:activist_13d", "tension": "t",
                            "filing_says": "", "verdict": "silent"}],
        "thesis": {"takeaway": "x"},
    }
    card = ScoreCard(ticker="AAPL", composite=70.0, quality=None, moat=None,
                     growth=None, momentum=None, value=None, opportunity=None,
                     insider=None, metrics=StockMetrics(ticker="AAPL"))
    runner = _runner_returning(json.dumps(payload))
    a = A.assess(card, BUNDLE, CONFIG, runner=runner)
    assert a is not None
    assert a.reconciliation[0].signal == "flag:activist_13d"


def test_prompt_includes_new_sections_when_present():
    from shortlist.research.prompt import _build_user_prompt
    from shortlist.research.models import FilingBundle, FilingText
    tenk = FilingText("AAPL", "acc", "2025-10-31", business="b", mda="m", risk_factors="r")
    bundle = FilingBundle(tenk=tenk, primary_accession="acc", cache_key="acc+q",
                          filing_date="2025-10-31", tenq_mda="Quarter update.",
                          added_risks_text="Cybersecurity risk. A breach could harm us.")
    p = _build_user_prompt(bundle, {"research": {}}, card=None)
    assert "LATEST 10-Q" in p and "Quarter update." in p
    assert "NEWLY ADDED RISK FACTORS" in p and "Cybersecurity risk." in p


def test_prompt_omits_new_sections_when_empty():
    from shortlist.research.prompt import _build_user_prompt
    from shortlist.research.models import FilingBundle, FilingText
    tenk = FilingText("AAPL", "acc", "d", business="b", mda="m", risk_factors="r")
    bundle = FilingBundle(tenk=tenk, primary_accession="acc", cache_key="acc",
                          filing_date="d")
    p = _build_user_prompt(bundle, {"research": {}}, card=None)
    assert "LATEST 10-Q" not in p
    assert "NEWLY ADDED RISK FACTORS" not in p


def test_grounding_verifies_tenq_quote_not_prior_year():
    from shortlist.research.grounding import _verify_grounding
    from shortlist.research.models import (FilingBundle, FilingText, Finding,
                                           QualitativeAssessment, Moat, Thesis)
    tenk = FilingText("A", "acc", "d", business="b", mda="m", risk_factors="r")
    bundle = FilingBundle(tenk=tenk, primary_accession="acc", cache_key="acc",
                          filing_date="d", tenq_mda="Margins compressed this quarter.")
    a = QualitativeAssessment(ticker="A", as_of="t", filing_accession="acc",
                              filing_date="d", model="m", moat=Moat(), thesis=Thesis())
    a.added_risks = [Finding(claim="margin", evidence="Margins compressed this quarter.")]
    a.risks = [Finding(claim="ghost", evidence="A risk only in the prior-year filing.")]
    _verify_grounding(a, bundle)
    assert a.added_risks[0].verified is True       # in 10-Q MD&A (haystack)
    assert a.risks[0].verified is False            # prior-year text excluded from haystack


def _bundle_with_8k(text, label="8-K 2026-07-30 (Item 2.02, EX-99.1)"):
    from shortlist.research.models import EightKText, FilingBundle, FilingText
    tenk = FilingText("A", "acc", "d", business="The Company designs devices.",
                      mda="Net sales increased.", risk_factors="Supply is concentrated.")
    e = EightKText(accession="a1", filed="2026-07-30", items="2.02,9.01",
                   label=label, text=text)
    return FilingBundle(tenk=tenk, primary_accession="acc", cache_key="acc",
                        filing_date="d", eightks=[e])


def _assessment_with(risks):
    from shortlist.research.models import Moat, QualitativeAssessment, Thesis
    a = QualitativeAssessment(ticker="A", as_of="t", filing_accession="acc",
                              filing_date="d", model="m", moat=Moat(), thesis=Thesis())
    a.risks = risks
    return a


def test_a_quote_only_in_the_8k_verifies_and_names_the_8k_as_its_source():
    """An 8-K IS filing text, so it grounds a quote — but "verified" must not
    silently widen from "the 10-K" to "a furnished press release"."""
    from shortlist.research.grounding import _verify_grounding
    from shortlist.research.models import Finding
    bundle = _bundle_with_8k("Fourth-quarter revenue rose 8% to $94.0 billion.")
    a = _assessment_with([Finding(claim="growth", evidence="revenue rose 8% to $94.0 billion")])
    _verify_grounding(a, bundle)
    assert a.risks[0].verified is True
    assert a.risks[0].source == "8-K 2026-07-30 (Item 2.02, EX-99.1)"


def test_a_10k_quote_still_reports_the_10k_as_its_source():
    from shortlist.research.grounding import _verify_grounding
    from shortlist.research.models import Finding
    bundle = _bundle_with_8k("Fourth-quarter revenue rose 8%.")
    a = _assessment_with([Finding(claim="supply", evidence="Supply is concentrated.")])
    _verify_grounding(a, bundle)
    assert a.risks[0].verified is True and a.risks[0].source == "10-K"


def test_a_fabricated_or_stitched_quote_still_fails_with_an_8k_present():
    """Adding a segment can change what a quote is ATTRIBUTED to; it must never
    change what verifies. A span stitched across the 10-K and the 8-K matches
    neither document on its own."""
    from shortlist.research.grounding import _verify_grounding
    from shortlist.research.models import Finding
    bundle = _bundle_with_8k("Fourth-quarter revenue rose 8%.")
    a = _assessment_with([
        Finding(claim="invented", evidence="Guidance was withdrawn entirely."),
        Finding(claim="stitched", evidence="Supply is concentrated. Fourth-quarter revenue rose 8%."),
    ])
    _verify_grounding(a, bundle)
    assert [f.verified for f in a.risks] == [False, False]
    assert [f.source for f in a.risks] == ["", ""]
    assert a.unverified_count == 2


def test_a_quote_spanning_the_elision_marker_cannot_verify():
    """The `[…]` splice joins two non-adjacent spans, so a quote crossing it fails
    whether or not it reproduces the marker."""
    from shortlist.research.grounding import _verify_grounding
    from shortlist.research.eightk import _ELISION
    from shortlist.research.models import Finding
    bundle = _bundle_with_8k(f"Revenue rose 8%.{_ELISION}Outlook: we expect growth.")
    a = _assessment_with([Finding(claim="spliced", evidence="Revenue rose 8%. Outlook: we expect growth."),
                          Finding(claim="marked", evidence=f"Revenue rose 8%.{_ELISION}Outlook: we expect")])
    _verify_grounding(a, bundle)
    assert [f.verified for f in a.risks] == [False, False]


def test_a_quote_stitched_across_two_10k_items_cannot_verify():
    """Items 1, 7 and 1A reach the model as separate sections, so a span joining the end of
    one to the start of the next is stitched, though both halves are in the 10-K."""
    from shortlist.research.grounding import _verify_grounding
    from shortlist.research.models import Finding
    bundle = _bundle_with_8k("Fourth-quarter revenue rose 8%.")
    a = _assessment_with([Finding(claim="stitched", evidence="designs devices. Net sales increased."),
                          Finding(claim="whole", evidence="Net sales increased.")])
    _verify_grounding(a, bundle)
    assert [f.verified for f in a.risks] == [False, True]
    assert a.risks[1].source == "10-K"


def test_the_8k_system_addendum_is_keyed_on_the_bundle_not_the_config():
    """No qualifying 8-K => no block => no instructions about a section that is not
    there, and a byte-identical system prompt."""
    from shortlist.research import assess as A
    from shortlist.research.prompt_text import EIGHTK_SYSTEM_ADDENDUM

    seen = {}

    def _runner(prompt, system, model, timeout_s, **kw):
        seen[len(seen)] = system
        return CliResult(text=json.dumps(GOOD), model=model)

    A.assess(None, BUNDLE, CONFIG, runner=_runner)
    A.assess(None, _bundle_with_8k("Revenue rose 8%."), CONFIG, runner=_runner)
    assert EIGHTK_SYSTEM_ADDENDUM not in seen[0]
    assert seen[1] == seen[0] + EIGHTK_SYSTEM_ADDENDUM


def test_assess_sets_cache_key():
    from shortlist.research import assess as A
    from shortlist.research.claude_cli import CliResult
    from shortlist.research.models import FilingBundle, FilingText
    tenk = FilingText("A", "acc", "d", business="We make things.", mda="", risk_factors="")
    bundle = FilingBundle(tenk=tenk, primary_accession="acc", cache_key="acc+q",
                          filing_date="d")
    payload = ('{"business_model_summary":"x","moat":{"summary":"m"},"risks":[],'
               '"red_flags":[],"management_capital_allocation":"y","added_risks":[],'
               '"thesis":{"bull_case":"","bear_case":"","what_would_change_my_mind":[],'
               '"takeaway":"t"}}')
    fake = CliResult(text=payload, model="m", cost_usd=0.01, stop_reason="end_turn",
                     error=None)
    a = A.assess(card=None, bundle=bundle, config={"research": {}},
                 runner=lambda **kw: fake)
    assert a is not None and a.cache_key == "acc+q"


def test_a_change_in_any_rendered_series_column_moves_the_context_digest():
    """A column that the prompt prints and the digest does not hash gives a stale brief."""
    from shortlist.research import cachekey
    from shortlist.research.prompt import _render_series

    read = set()

    class _Row(dict):
        def get(self, key, default=None):
            read.add(key)
            return super().get(key, default)

    _render_series([_Row(revenue=1e9)])
    assert {"revenue", "total_debt", "diluted_eps", "period_end"} <= read

    def digest(row):
        m = type("M", (), {"financial_series": [row]})()
        return cachekey.context_digest(type("C", (), {"metrics": m})())

    base = dict.fromkeys(read, 2e9)
    for key in read:
        changed = {**base, key: 3e9}
        assert _render_series([changed]) != _render_series([base]), key
        assert digest(changed) != digest(base), key


def test_render_series_shows_cash_beside_debt():
    """Cash is the input `SYSTEM_PROMPT`'s do-the-arithmetic clause needs for cash
    runway and refinancing coverage; without it the instruction is unanswerable."""
    from shortlist.research.prompt import _render_series
    out = _render_series([{"fiscal_year": 2025, "cash_and_equivalents": 30e9,
                           "total_debt": 100e9}])
    assert "cash 30,000" in out and "debt 100,000" in out


def test_render_series_formats_usd_millions_and_eps():
    from shortlist.research.prompt import _render_series
    series = [
        {"fiscal_year": 2025, "period_end": "2025-09-28", "revenue": 391_035e6,
         "gross_profit": 180_683e6, "net_income": 93_736e6,
         "operating_cash_flow": 118_254e6, "free_cash_flow": 108_807e6,
         "diluted_eps": 6.08, "total_debt": 106_629e6, "diluted_shares": 15_344e6},
    ]
    out = _render_series(series)
    assert "Annual financials" in out
    assert "FY2025 (2025-09-28)" in out
    assert "rev 391,035" in out and "GP 180,683" in out
    assert "dEPS 6.08" in out and "shrs 15,344" in out and "debt 106,629" in out


def test_render_series_omits_none_cells_and_skips_empty_rows():
    from shortlist.research.prompt import _render_series
    series = [
        {"fiscal_year": 2025, "period_end": None, "revenue": 100e6,
         "gross_profit": None, "net_income": None, "operating_cash_flow": None,
         "free_cash_flow": None, "diluted_eps": None, "total_debt": None,
         "diluted_shares": None},
        {"fiscal_year": 2024, "period_end": None, "revenue": None,
         "gross_profit": None, "net_income": None, "operating_cash_flow": None,
         "free_cash_flow": None, "diluted_eps": None, "total_debt": None,
         "diluted_shares": None},
    ]
    out = _render_series(series)
    assert "FY2025" in out and "rev 100" in out
    assert "GP" not in out                       # None column omitted
    assert "FY2024" not in out                   # all-None row skipped


def test_render_series_empty_returns_blank():
    from shortlist.research.prompt import _render_series
    assert _render_series(None) == "" and _render_series([]) == ""


def test_quant_context_includes_series_when_present():
    from shortlist.research.prompt import _quant_context
    from shortlist.models import ScoreCard, StockMetrics
    m = StockMetrics(ticker="AAPL", revenue_cagr=0.03, financial_series=[
        {"fiscal_year": 2025, "period_end": "2025-09-28", "revenue": 391_035e6,
         "gross_profit": None, "net_income": 93_736e6, "operating_cash_flow": None,
         "free_cash_flow": None, "diluted_eps": 6.08, "total_debt": None,
         "diluted_shares": None}])
    card = ScoreCard(ticker="AAPL", composite=72.0, quality=80.0, moat=None,
                     growth=None, momentum=None, value=88.0, opportunity=88.0,
                     insider=None, metrics=m, sic_bucket="unknown")
    block = _quant_context(card)
    assert "Annual financials" in block and "rev 391,035" in block


def test_system_prompt_mentions_trajectory():
    from shortlist.research.prompt_text import SYSTEM_PROMPT
    assert "trajectory" in SYSTEM_PROMPT.lower()


def test_system_prompt_carries_the_three_2026_08_04_audit_clauses():
    """D3/D6/D7 of `docs/audits/2026-08-04-deep-brief-assessment.md` are prompt-only
    fixes, so nothing but the prompt text can pin them. Each was measured saturating
    or drifting on a 35-brief corpus; losing a clause silently reopens the defect."""
    from shortlist.research.prompt_text import SYSTEM_PROMPT
    low = SYSTEM_PROMPT.lower()
    # D3 — the count caps are ceilings, not a quota (risks 33/35 at cap).
    assert "hard ceilings, never targets" in low
    assert "what_would_change_my_mind" in SYSTEM_PROMPT   # bar covers the saturating lists
    # D7 — the red_flags enumeration is closed (only 24% of 214 flags matched it).
    assert "limited to" in low and "closed" in low
    # D6 — no cross-section quote reuse (62 instances across 31/35 briefs).
    assert "only one item across" in low
    # worth-building #4 — derived figures are computed, and stay out of quotes.
    assert "do the arithmetic" in low


def test_user_prompt_frames_the_caps_as_ceilings():
    from shortlist.research.prompt import _build_user_prompt
    from shortlist.research.models import FilingBundle, FilingText
    tenk = FilingText(ticker="X", accession="a", filing_date="d", business="B.")
    bundle = FilingBundle(tenk=tenk, primary_accession="a", cache_key="a",
                          filing_date="d")
    prompt = _build_user_prompt(bundle, {})
    assert "Return at most" in prompt          # the section/instruction boundary
    assert "HARD CEILINGS, not targets" in prompt


def _dcf_card():
    from shortlist.models import ScoreCard, StockMetrics
    m = StockMetrics(ticker="AAPL", market_cap=2000e6, financial_series=[
        {"free_cash_flow": 100e6}, {"free_cash_flow": 100e6},
        {"free_cash_flow": 100e6}])
    return ScoreCard(ticker="AAPL", composite=72.0, quality=80.0, moat=None,
                     growth=None, momentum=None, value=88.0, opportunity=88.0,
                     insider=None, metrics=m, sic_bucket="unknown")


_RDCFG = {"enabled": True, "discount_rate": 0.10, "base_years": 3,
          "run_rate_flag_ratio": 1.5}


def test_quant_context_includes_reverse_dcf_line():
    from shortlist.research.prompt import _quant_context
    out = _quant_context(_dcf_card(), "", _RDCFG)
    assert "Price-implied FCF growth:" in out


def test_the_line_names_the_loss_years_or_says_why_there_is_no_rate():
    from shortlist.research.prompt import _quant_context
    card = _dcf_card()
    for fcf, text in (((90e6, -30e6, 30e6), "mean of the last 3 years (FY2025, FY2024, FY2023), $30M"),
                      ((90e6, -300e6, 30e6), "Price-implied FCF growth: not given.")):
        card.metrics.financial_series = [{"fiscal_year": 2025 - i, "free_cash_flow": f}
                                         for i, f in enumerate(fcf)]
        assert text in _quant_context(card, "", _RDCFG)
        assert "not given" not in _quant_context(card, "", {**_RDCFG, "enabled": False})


def test_quant_context_omits_reverse_dcf_when_disabled():
    from shortlist.research.prompt import _quant_context
    out = _quant_context(_dcf_card(), "", {"enabled": False})
    assert "Price-implied FCF growth:" not in out


def test_quant_context_two_arg_call_emits_no_dcf_line():
    # back-compat: existing 2-arg / 1-arg callers must still work, no DCF line.
    from shortlist.research.prompt import _quant_context
    assert "Price-implied FCF growth:" not in _quant_context(_dcf_card(), "")
    assert "Price-implied FCF growth:" not in _quant_context(_dcf_card())


def test_reverse_dcf_line_excluded_from_haystack():
    # the computed number must never be verifiable as a filing quote.
    from shortlist.research.prompt import _quant_context
    from shortlist.research.models import FilingBundle, FilingText
    line = _quant_context(_dcf_card(), "", _RDCFG)
    assert "Price-implied FCF growth" in line
    tenk = FilingText("AAPL", "acc", "2025-10-31", business="b", mda="m",
                      risk_factors="r")
    bundle = FilingBundle(tenk=tenk, primary_accession="acc", cache_key="acc",
                          filing_date="2025-10-31")
    assert "Price-implied FCF growth" not in bundle.haystack()
    assert "ase rate" not in bundle.haystack()


@pytest.mark.parametrize("bucket", ["financials", "insurer", "reit"])
def test_reverse_dcf_line_abstains_for_a_sector_where_fcf_has_no_meaning(bucket):
    from shortlist.research.prompt import _quant_context
    card = _dcf_card()
    card.sic_bucket = bucket
    assert "Price-implied FCF growth:" not in _quant_context(card, "", _RDCFG)


def test_reverse_dcf_line_carries_the_base_rate_of_the_table():
    from shortlist.research import expectations
    from shortlist.research.prompt import _quant_context
    card = _dcf_card()
    for row, end, revenue in zip(card.metrics.financial_series, ("2026-06-30", "2025-06-30"),
                                 (1.5e9, 1.2e9), strict=False):
        row.update(period_end=end, revenue=revenue)
    base_rate = expectations.card_base_rate(card)
    assert "firm-years" in base_rate and base_rate in _quant_context(card, "", _RDCFG)


def test_a_failed_base_rate_does_not_cost_the_line(monkeypatch, capsys):
    from shortlist.research import expectations
    from shortlist.research.prompt import _quant_context

    def boom(*args):
        raise KeyError("cells")
    monkeypatch.setattr(expectations, "base_rate_line", boom)
    assert "No base rate is available" in _quant_context(_dcf_card(), "", _RDCFG)
    assert "base rate failed" in capsys.readouterr().err


def test_system_prompt_price_bar_clause_is_neutral():
    from shortlist.research.prompt_text import SYSTEM_PROMPT
    assert "is not proof of a low bar" in SYSTEM_PROMPT
    assert "A high rate is not proof of overvaluation" in SYSTEM_PROMPT
    assert "perpetual" not in SYSTEM_PROMPT and "high bar as a red flag" not in SYSTEM_PROMPT


# --- 2026-08-04 deep-brief assessment fixes (docs/audits/2026-08-04-deep-brief-assessment.md) ---

def test_typographic_punctuation_in_filing_does_not_break_grounding():
    """D1: SEC filings use curly apostrophes/dashes and NBSP; models transcribe ASCII.
    A faithful verbatim quote must verify despite that skew, or the _(unverified)_
    marker is noise (measured: 73% of unverified findings recover under folding)."""
    from shortlist.research.models import FilingText
    filing = FilingText(
        ticker="AAPL", accession="acc-1", filing_date="2025-10-31",
        business="", mda="",
        # curly apostrophe (U+2019), em dashes (U+2014), non-breaking space (U+00A0)
        risk_factors="A significant majority of the Company’s manufacturing "
                     "is performed — in whole or in part — by outsourcing partners.",
    )
    payload = dict(GOOD)
    payload["risks"] = [{"claim": "Manufacturing is outsourced",
                         "evidence": "A significant majority of the Company's manufacturing "
                                     "is performed - in whole or in part - by outsourcing partners."}]
    payload["red_flags"] = []
    a = assess(card=None, bundle=_wrap(filing), config=CONFIG,
               runner=_runner_returning(json.dumps(payload)))
    assert a is not None
    assert a.risks[0].verified is True
    assert a.unverified_count == 0


def test_quant_context_includes_valuation_inputs():
    """D2: the model is asked to reconcile a `value` sub-score; without a multiple it
    can only infer meaning from the score. Measured: 1/35 briefs cited any multiple."""
    from shortlist.research.prompt import _quant_context

    class _M:
        revenue_cagr = fcf_cagr = eps_cagr = revenue_growth_persistence = None
        gross_margin = net_margin = roic = debt_to_equity = interest_coverage = None
        short_pct_outstanding = days_to_cover = short_interest_rising = None
        financial_series = None
        pe_ttm, pe_median_5y, fcf_yield, peg = 28.4, 24.1, 0.031, 2.2
        market_cap, price = 3.2e12, 214.5

    class _C:
        metrics = _M(); composite = 70.0; confidence = 0.9
        quality = moat = growth = momentum = value = insider = risk = None
        gates: list = []; flags: list = []; sic_bucket = None

    out = _quant_context(_C())
    assert "pe_ttm=28.4" in out
    assert "fcf_yield=0.031" in out
    assert "peg=2.2" in out
    assert "price=214" in out or "price=215" in out    # 3sig-fig formatting

    _M.pe_is_last_year, _M.pe_12m = True, 12.5
    out = _quant_context(_C())
    assert "pe_ttm=12.5" in out
    assert "pe_last_fiscal_year (the value sub-score uses this one)=28.4" in out
    _M.pe_12m = None
    assert "pe_ttm" not in _quant_context(_C())

    _M.financial_series = [{"fiscal_year": 2026, "diluted_eps": 9.22}]
    assert "share split" not in _quant_context(_C())
    _M.share_split = 8.0
    assert "(8 new shares for each old share)" in _quant_context(_C())


def test_apply_guards_persists_card_confidence():
    """D4: confidence is the input to two of three conviction guards but was never
    persisted, so no retrospective could attribute a conviction to a rule."""
    from shortlist.research.guards import apply_guards
    from shortlist.research.models import QualitativeAssessment, ScreeningCall

    class _C:
        metrics = None; confidence = 0.83
        gates: list = []; flags: list = []; abstentions: list = []; coverage = None

    a = QualitativeAssessment(ticker="X", as_of="", filing_accession="", filing_date="",
                              model="m")
    a.screening_call = ScreeningCall(stance="HOLD", conviction="MEDIUM", rationale="r")
    apply_guards(a, _C(), {"research": {"screening_call": {"enabled": True}}})
    assert a.screening_call.confidence == 0.83


def test_filing_events_line_includes_8k_item_codes():
    """D5: edgartools already returns 8-K item codes and the repo discards them, so a
    non-reliance restatement (4.02) renders as an undated form label."""
    from shortlist.research.prompt import _build_user_prompt
    events = [{"form": "8-K", "filed": "2026-07-23", "items": "4.02,9.01"}]
    prompt = _build_user_prompt(BUNDLE, CONFIG, None, filing_events=events)
    assert "4.02" in prompt


def test_macro_line_rendered_when_enabled():
    """D8: MacroContext is fetched in _do_deep and threaded to score() and the report,
    but never to the brief — which reasons about a discount rate and leverage."""
    from shortlist.data.macro import MacroContext
    from shortlist.research.prompt import _build_user_prompt
    macro = MacroContext(as_of="2026-08-04", dgs10=4.21, t10y2y=0.35, hy_oas=2.87,
                         vix=15.2, fedfunds=4.33, regime="neutral", risk_off=False)
    cfg = {"research": {**CONFIG["research"], "macro": {"enabled": True}}}
    prompt = _build_user_prompt(BUNDLE, cfg, None, macro=macro)
    assert "4.21" in prompt and "2.87" in prompt and "neutral" in prompt


def test_macro_absent_leaves_prompt_byte_identical():
    """Repo-wide convention: a new config block is a byte-identical no-op when absent."""
    from shortlist.research.prompt import _build_user_prompt
    base = _build_user_prompt(BUNDLE, CONFIG, None)
    with_macro_key_but_no_macro = _build_user_prompt(BUNDLE, CONFIG, None, macro=None)
    assert base == with_macro_key_but_no_macro


def test_valuation_scalars_never_render_in_scientific_notation():
    """`%g` renders a BRK.A-class share price as 7.12e+05 and a thin FCF yield as
    3.1e-05; the model then has to decode them."""
    from shortlist.research.prompt import _fmt_num
    assert _fmt_num(712000.0) == "712,000"
    assert _fmt_num(5000.0) == "5,000"
    assert _fmt_num(214.5) == "214.5"
    assert _fmt_num(0.031) == "0.031"
    assert _fmt_num(0.000031) == "0.000031"
    assert "e" not in _fmt_num(3.2e12)


def test_market_cap_is_never_reported_as_zero_for_a_small_cap():
    """A sub-$1B cap under `$%.0fB` prints '$0B' — a confidently WRONG number, worse
    than the scientific notation it replaced. RBKB/TACT are sub-$1B and get briefs
    (the /deep path researches gated names: require_passed=False)."""
    from shortlist.research.prompt import _fmt_mcap
    assert _fmt_mcap(150e6) == "$150M"
    assert _fmt_mcap(490e6) == "$490M"
    assert _fmt_mcap(5e9) == "$5.0B"
    assert _fmt_mcap(3.2e12) == "$3.20T"


def test_similarity_line_renders_and_stays_out_of_the_haystack():
    from shortlist.research.prompt import _similarity_line
    line = _similarity_line(0.62)
    assert "38%" in line                     # 1 - 0.62, rendered as percent rewritten
    assert "0.62" in line
    assert "context only" in line.lower()


def test_similarity_line_absent_when_none():
    from shortlist.research.prompt import _similarity_line
    assert _similarity_line(None) == ""


def test_prompt_is_byte_identical_when_similarity_is_none():
    """Disabled / uncomputable similarity must not perturb the prompt."""
    from shortlist.research.prompt import _build_user_prompt, _similarity_line
    from shortlist.research.models import FilingBundle, FilingText
    tenk = FilingText("A", "acc", "2026-01-01", business="b", mda="m", risk_factors="r")
    base = FilingBundle(tenk=tenk, primary_accession="acc", cache_key="acc",
                        filing_date="2026-01-01")
    withnone = FilingBundle(tenk=tenk, primary_accession="acc", cache_key="acc",
                            filing_date="2026-01-01", text_similarity=None)
    cfg = {"research": {}}
    none_prompt = _build_user_prompt(base, cfg)
    assert none_prompt == _build_user_prompt(withnone, cfg)
    # Guard against a stray similarity line slipping into the None case unnoticed.
    assert "Filing-text change" not in none_prompt

    # Positive control: a real similarity must change the prompt, and by EXACTLY
    # the contribution of _similarity_line — nothing else in the assembly shifts.
    withvalue = FilingBundle(tenk=tenk, primary_accession="acc", cache_key="acc",
                             filing_date="2026-01-01", text_similarity=0.62)
    value_prompt = _build_user_prompt(withvalue, cfg)
    assert value_prompt != none_prompt
    assert value_prompt == none_prompt + _similarity_line(0.62)

    # Same contract for the 8-K block: an empty `eightks` (disabled, or simply no
    # qualifying filing) must leave the prompt byte-identical...
    from shortlist.research.models import EightKText
    empty = FilingBundle(tenk=tenk, primary_accession="acc", cache_key="acc",
                         filing_date="2026-01-01", eightks=[])
    assert _build_user_prompt(empty, cfg) == none_prompt
    assert "RECENT 8-K" not in none_prompt

    # ...and a present one must grow the prompt by EXACTLY the rendered block, in
    # place (it sits after the 10-Q MD&A, so it is an insertion, not an append).
    e = EightKText(accession="a1", filed="2026-07-30", items="2.02,9.01",
                   label="8-K 2026-07-30 (Item 2.02, EX-99.1)",
                   text="Apple reported revenue of $94.0 billion.")
    with8k = FilingBundle(tenk=tenk, primary_accession="acc", cache_key="acc",
                          filing_date="2026-01-01", eightks=[e])
    block = f"=== RECENT 8-K — 2026-07-30, Item(s) 2.02,9.01 ===\n{e.text}\n\n"
    assert (_build_user_prompt(with8k, cfg)
            == none_prompt.replace("Return at most", block + "Return at most", 1))


def test_assess_records_stub_sections_from_the_10k():
    """Python-owned, from the filing the model saw — never from the payload."""
    ft = FilingText(ticker="XOM", accession="acc", filing_date="2026-02-18",
                    business="x" * 6_640, risk_factors="x" * 35_671,
                    mda="Reference is made to the section entitled MD&A in the Financial Section.")
    a = assess(card=None, bundle=_wrap(ft), config=CONFIG,
               runner=_runner_returning(json.dumps(GOOD)))
    assert a.stub_sections == ["Item 7 (MD&A)"]


def test_quant_context_prints_the_price_trend_that_falling_knife_reads():
    from shortlist.models import ScoreCard, StockMetrics
    from shortlist.research.prompt import _price_trend_line, _quant_context
    m = StockMetrics(ticker="NFLX", price_vs_200dma=-0.254, rel_strength_6m=-0.267)
    card = ScoreCard(ticker="NFLX", composite=60.0, quality=95.0, moat=None, growth=91.0,
                     momentum=17.0, value=86.0, opportunity=86.0, insider=None,
                     metrics=m, flags=["falling_knife"])
    line = ("Price trend: price vs 200-day average -25%, "
            "6-month return vs SPY -27 points.")
    assert _price_trend_line(m) == line
    assert line in _quant_context(card)
    assert _price_trend_line(StockMetrics(ticker="X", price_vs_200dma=0.031)) == \
        "Price trend: price vs 200-day average +3%."


def test_price_trend_line_is_empty_without_finite_inputs():
    from shortlist.models import StockMetrics
    from shortlist.research.prompt import _price_trend_line
    assert _price_trend_line(StockMetrics(ticker="X")) == ""
    assert _price_trend_line(StockMetrics(
        ticker="X", price_vs_200dma=float("nan"), rel_strength_6m=float("inf"))) == ""


def test_assess_retries_a_payload_with_a_number_where_a_list_is_required():
    prompts = []

    def runner(prompt, system, model, timeout_s, **kw):
        prompts.append(prompt)
        payload = {**GOOD, "risks": 5} if len(prompts) == 1 else GOOD
        return CliResult(text=json.dumps(payload), model=model)

    a = assess(None, BUNDLE, CONFIG, runner=runner)
    assert a is not None and len(a.risks) == 1
    assert "risks must be a list" in prompts[1]
