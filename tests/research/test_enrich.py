import threading

import pytest

from shortlist.research import ResearchResult, enrich
from shortlist.research.models import (FilingBundle, FilingText, Moat,
                                       QualitativeAssessment, Thesis)


class _Card:
    def __init__(self, ticker, composite, gates=None, scored=True):
        self.ticker = ticker
        self.composite = composite
        self.gates = gates or []
        self.scored = scored

    @property
    def passed(self):
        return not self.gates and self.scored


def _bundle(ticker, key=None):
    tenk = FilingText(ticker, f"acc-{ticker}", "2025-10-31", business="b")
    return FilingBundle(tenk=tenk, primary_accession=f"acc-{ticker}",
                        cache_key=key or f"acc-{ticker}", filing_date="2025-10-31")


def _assessment(ticker, key=None):
    return QualitativeAssessment(
        ticker=ticker, as_of="t", filing_accession=f"acc-{ticker}", filing_date="2025-10-31",
        model="claude-sonnet-5", cost_usd=0.05, moat=Moat(),
        thesis=Thesis(takeaway=f"{ticker} read."), cache_key=key or f"acc-{ticker}")


CONFIG = {"research": {"output_root": "research"}}


def test_enrich_selects_top_n_non_gated(tmp_path):
    cards = [_Card("A", 90), _Card("B", 80, gates=["over_leveraged"]), _Card("C", 70)]
    seen = []
    def fake_fetch(ticker, **kw):
        return _bundle(ticker)
    def fake_assess(card, bundle, config, **kw):
        seen.append(card.ticker)
        return _assessment(card.ticker)
    cfg = {"research": {"output_root": str(tmp_path)}}
    results = enrich(cards, cfg, top_n=2, fetch=fake_fetch, assess_fn=fake_assess)
    # B gated → skipped; top 2 non-gated. enrich() now runs assess_fn concurrently,
    # so completion ORDER is not guaranteed — only membership is.
    assert set(seen) == {"A", "C"}
    assert all(isinstance(r, ResearchResult) for r in results)
    assert results[0].brief_path and results[0].cost_usd == 0.05


def test_enrich_skips_when_no_10k(tmp_path):
    cfg = {"research": {"output_root": str(tmp_path)}}
    results = enrich([_Card("A", 90)], cfg, top_n=1,
                     fetch=lambda t, **k: None, assess_fn=lambda *a, **k: None)
    assert results[0].skipped == "no 10-K"
    assert results[0].brief_path is None


def test_enrich_ignores_a_brief_cached_under_the_narrow_key(tmp_path):
    """THE INVARIANT. A brief written under the old accession-only key must NOT
    short-circuit the LLM call. This is the test that fails if the wide key is
    computed after assess() instead of before the is_cached check."""
    from shortlist.research import report
    # max_age_days: 0 removes the day bucket so the test cannot flake across a
    # UTC midnight boundary (enrich() has no `today` injection point).
    cfg = {"research": {"output_root": str(tmp_path), "cache": {"max_age_days": 0}}}
    report.write(_assessment("A", key="acc-A"), tmp_path)      # legacy narrow key
    calls = {"n": 0}
    def fake_assess(card, bundle, config, **kw):
        calls["n"] += 1
        return _assessment(card.ticker)
    enrich([_Card("A", 90)], cfg, top_n=1, fetch=lambda t, **k: _bundle(t),
           assess_fn=fake_assess)
    assert calls["n"] == 1


def test_enrich_regenerates_when_context_changes(tmp_path):
    """Same filings, materially different card -> the cached brief must not be reused."""
    from shortlist.research import cachekey, report
    cfg = {"research": {"output_root": str(tmp_path), "cache": {"max_age_days": 0}}}
    card = _Card("A", 90)
    bundle = _bundle("A")
    key = cachekey.brief_key(bundle, card, config=cfg)
    report.write(_assessment("A", key=key), tmp_path)
    calls = {"n": 0}
    def fake_assess(card, bundle, config, **kw):
        calls["n"] += 1
        return _assessment(card.ticker)
    fetch = lambda t, **k: bundle
    enrich([card], cfg, top_n=1, fetch=fetch, assess_fn=fake_assess)
    assert calls["n"] == 0                      # unchanged card -> cache hit
    enrich([_Card("A", 90, gates=["negative_fcf"])], cfg, top_n=1, fetch=fetch,
           assess_fn=fake_assess, require_passed=False)
    assert calls["n"] == 1                      # a new gate -> regenerated


def test_enrich_uses_cache_unless_refresh(tmp_path):
    from shortlist.research import cachekey, report
    cfg = {"research": {"output_root": str(tmp_path), "cache": {"max_age_days": 0}}}
    card, bundle = _Card("A", 90), _bundle("A", key="acc-A")
    key = cachekey.brief_key(bundle, card, config=cfg)
    report.write(_assessment("A", key=key), tmp_path)
    calls = {"n": 0}
    def fake_assess(card, bundle, config, **kw):
        calls["n"] += 1
        return _assessment(card.ticker)
    fetch = lambda t, **k: bundle
    r = enrich([card], cfg, top_n=1, refresh=False, fetch=fetch, assess_fn=fake_assess)
    assert calls["n"] == 0 and r[0].brief_path and r[0].from_cache is True
    enrich([card], cfg, top_n=1, refresh=True, fetch=fetch, assess_fn=fake_assess)
    assert calls["n"] == 1                     # refresh forces re-assessment


def test_enrich_new_10q_invalidates_cache(tmp_path):
    from shortlist.research import cachekey, report
    cfg = {"research": {"output_root": str(tmp_path), "cache": {"max_age_days": 0}}}
    card = _Card("A", 90)
    bundle_q1 = _bundle("A", key="acc-A+q1")
    bundle_q2 = _bundle("A", key="acc-A+q2")
    key_q1 = cachekey.brief_key(bundle_q1, card, config=cfg)
    key_q2 = cachekey.brief_key(bundle_q2, card, config=cfg)
    assert key_q1 != key_q2
    report.write(_assessment("A", key=key_q1), tmp_path)   # cached for q1
    calls = {"n": 0}
    def fake_assess(card, bundle, config, **kw):
        calls["n"] += 1
        return _assessment(card.ticker)
    # a NEW 10-Q -> different wide key -> cache miss -> re-assessed
    fetch = lambda t, **k: bundle_q2
    enrich([card], cfg, top_n=1, fetch=fetch, assess_fn=fake_assess)
    assert calls["n"] == 1


def test_enrich_redacts_filing_fetch_errors(tmp_path):
    cfg = {"research": {"output_root": str(tmp_path)}}
    def boom(ticker, **kw):
        raise RuntimeError("edgar failed for token=sk-ant-SECRET123")
    results = enrich([_Card("A", 90)], cfg, top_n=1, fetch=boom,
                     assess_fn=lambda *a, **k: None)
    assert results[0].skipped.startswith("filing error:")
    assert "sk-ant-SECRET123" not in results[0].skipped   # redacted
    assert results[0].brief_path is None


def test_enrich_marks_assessment_failure(tmp_path):
    cfg = {"research": {"output_root": str(tmp_path)}}
    fetch = lambda t, **k: _bundle(t)
    results = enrich([_Card("A", 90)], cfg, top_n=1, refresh=True,
                     fetch=fetch, assess_fn=lambda *a, **k: None)
    assert results[0].skipped == "assessment failed"


def test_enrich_isolates_assess_exception_without_aborting_batch(tmp_path):
    """An exception RAISED inside assess (not just fetch) must become a skipped
    result, never propagate and abort the batch — and the secret must be redacted."""
    cfg = {"research": {"output_root": str(tmp_path)}}
    fetch = lambda t, **k: _bundle(t)
    def boom_assess(card, bundle, config, **kw):
        if card.ticker == "A":
            raise RuntimeError("assess blew up token=sk-ant-SECRET999")
        return _assessment(card.ticker)
    results = enrich([_Card("A", 90), _Card("B", 80)], cfg, top_n=2,
                     refresh=True, fetch=fetch, assess_fn=boom_assess)
    assert len(results) == 2                                  # batch not aborted
    assert results[0].skipped.startswith("research error:")
    assert "sk-ant-SECRET999" not in results[0].skipped       # redacted
    assert results[1].brief_path                              # B still produced
    assert results[0].brief_path is None


def test_enrich_classifies_unregistered_ticker(tmp_path):
    # A ticker with no SEC CIK mapping (fund/ETF share class, e.g. VFLEX) makes
    # edgartools' Company() raise CompanyNotFoundError before the no-10-K path
    # can classify it. The skip reason must be human-readable, not the raw
    # library message with its Python-REPL "Tip:" line.
    class CompanyNotFoundError(Exception):  # matched by type NAME (edgar is optional)
        pass
    def fake_fetch(ticker, **kw):
        raise CompanyNotFoundError(
            f"Company not found: '{ticker}'\n  Tip: Search by name with "
            'find_company("...") or pass a CIK directly.')
    cfg = {"research": {"output_root": str(tmp_path)}}
    results = enrich([_Card("VFLEX", 90)], cfg, top_n=1,
                     fetch=fake_fetch, assess_fn=lambda *a, **k: None)
    assert results[0].skipped is not None
    assert "no SEC registrant" in results[0].skipped
    assert "Tip:" not in results[0].skipped
    assert results[0].brief_path is None


def test_enrich_other_fetch_errors_keep_filing_error_prefix(tmp_path):
    cfg = {"research": {"output_root": str(tmp_path)}}
    def fake_fetch(ticker, **kw):
        raise RuntimeError("boom")
    results = enrich([_Card("A", 90)], cfg, top_n=1,
                     fetch=fake_fetch, assess_fn=lambda *a, **k: None)
    assert results[0].skipped == "filing error: boom"


# --- gate-filtered names are REPORTED, never silently dropped ---------------
# Measured 2026-08-21: `shortlist --tickers HDSN --research 1 --refresh` exited 0
# having done no research and said nothing at all — the gate filter dropped the
# only name before it could become a ResearchResult, so screen.py's
# `if results:` header never fired either.

def test_enrich_reports_a_fully_gated_selection_instead_of_returning_nothing(tmp_path):
    cfg = {"research": {"output_root": str(tmp_path)}}
    card = _Card("HDSN", 55, gates=["negative_fcf", "below_min_mktcap"])
    results = enrich([card], cfg, top_n=1,
                     fetch=lambda t, **k: pytest.fail("a gated name must not be fetched"),
                     assess_fn=lambda *a, **k: None)
    assert [r.ticker for r in results] == ["HDSN"]
    assert results[0].brief_path is None
    assert "negative_fcf" in results[0].skipped
    assert "below_min_mktcap" in results[0].skipped


def test_enrich_reports_an_unscored_name_as_not_scored(tmp_path):
    """`passed` is `not gates and scored`; the abstention half needs its own wording."""
    cfg = {"research": {"output_root": str(tmp_path)}}
    results = enrich([_Card("A", 40, scored=False)], cfg, top_n=1,
                     fetch=lambda t, **k: pytest.fail("an unscored name must not be fetched"),
                     assess_fn=lambda *a, **k: None)
    assert "not scored" in results[0].skipped


def test_enrich_reports_a_displaced_gated_name_without_shrinking_the_selection(tmp_path):
    """Reporting is additive: the research budget is still filled from the eligible
    pool, and the results stay in rank order."""
    cards = [_Card("A", 90), _Card("B", 80, gates=["over_leveraged"]), _Card("C", 70)]
    seen = []

    def fake_assess(card, bundle, config, **kw):
        seen.append(card.ticker)
        return _assessment(card.ticker)

    cfg = {"research": {"output_root": str(tmp_path)}}
    results = enrich(cards, cfg, top_n=2, fetch=lambda t, **k: _bundle(t),
                     assess_fn=fake_assess)
    assert set(seen) == {"A", "C"}   # concurrent now; completion order is not guaranteed
    assert [r.ticker for r in results] == ["A", "B", "C"]
    assert "over_leveraged" in results[1].skipped
    assert results[0].brief_path and results[2].brief_path


def test_enrich_does_not_report_gated_names_below_the_top_n(tmp_path):
    """Bounded by top_n — a screen of 200 names must not print 190 skip lines."""
    cards = [_Card("A", 90), _Card("Z", 10, gates=["negative_fcf"])]
    cfg = {"research": {"output_root": str(tmp_path)}}
    results = enrich(cards, cfg, top_n=1, fetch=lambda t, **k: _bundle(t),
                     assess_fn=lambda c, b, cfg_, **kw: _assessment(c.ticker))
    assert [r.ticker for r in results] == ["A"]


def test_enrich_does_not_report_gate_filters_when_require_passed_is_false(tmp_path):
    """`/deep` deliberately researches a gated name, so there is no filter to report."""
    cfg = {"research": {"output_root": str(tmp_path)}}
    results = enrich([_Card("A", 90, gates=["negative_fcf"])], cfg, top_n=1,
                     fetch=lambda t, **k: _bundle(t),
                     assess_fn=lambda c, b, cfg_, **kw: _assessment(c.ticker),
                     require_passed=False)
    assert [r.ticker for r in results] == ["A"]
    assert results[0].skipped is None and results[0].brief_path


def test_enrich_researches_the_selection_concurrently(tmp_path):
    """Regression guard for the 'decorative phase budget' inefficiency flagged in
    research/phase.py: N picked names must not serialize their claude-CLI
    round-trips. A 3-party Barrier only releases once all 3 threads have arrived
    AT THE SAME TIME — if enrich() ever regresses to sequential execution, only
    one thread reaches the barrier at a time, it times out, and the assessment is
    reported as failed (never a hang, never flaky)."""
    cards = [_Card(t, 90 - i) for i, t in enumerate(["A", "B", "C"])]
    barrier = threading.Barrier(3, timeout=2)

    def fake_assess(card, bundle, config, **kw):
        barrier.wait()
        return _assessment(card.ticker)

    cfg = {"research": {"output_root": str(tmp_path)}}
    results = enrich(cards, cfg, top_n=3, fetch=lambda t, **k: _bundle(t),
                     assess_fn=fake_assess)
    assert all(r.brief_path for r in results)


def test_enrich_calls_on_result_per_name(tmp_path):
    cfg = {"research": {"output_root": str(tmp_path)}}
    seen = []
    enrich([_Card("A", 90), _Card("B", 80), _Card("C", 99, gates=["negative_fcf"])], cfg, top_n=2,
           fetch=lambda t, **k: _bundle(t), assess_fn=lambda c, b, g, **k: _assessment(c.ticker),
           on_result=seen.append)
    assert {r.ticker: bool(r.brief_path) for r in seen} == {"A": True, "B": True, "C": False}
    assert next(r for r in seen if r.ticker == "C").skipped == "gated (negative_fcf)"


def test_enrich_survives_an_on_result_error(tmp_path):
    def boom(_):
        raise RuntimeError("x")

    cfg = {"research": {"output_root": str(tmp_path)}}
    out = enrich([_Card("A", 90)], cfg, top_n=1, fetch=lambda t, **k: _bundle(t),
                 assess_fn=lambda c, b, g, **k: _assessment(c.ticker), on_result=boom)
    assert out[0].brief_path
