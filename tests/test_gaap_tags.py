# tests/test_gaap_tags.py
"""The financing-tag families and the fiscal-year span window are single-sourced
(providers/_gaap_tags.py and stats.py); both extraction paths must consume the
shared definitions so they can never drift again."""
from __future__ import annotations

import pytest

from shortlist.providers import _gaap_tags as g
from shortlist.providers import _xbrl_facts as x
from shortlist import stats


def test_xbrl_families_come_from_the_shared_leaf():
    assert list(g.DIVIDEND_TAGS) == x.DIVIDENDS_PAID
    assert list(g.REPURCHASE_TAGS) == x.REPURCHASES
    assert list(g.DEBT_REPAYMENT_TAGS) == x.DEBT_REPAYMENTS
    assert list(g.DEBT_ISSUANCE_TAGS) == x.DEBT_ISSUANCE


def test_edgar_families_come_from_the_shared_leaf():
    pytest.importorskip("pandas")                  # _edgar_facts needs the edgar extra
    from shortlist.providers import _edgar_facts as e
    assert e._DIVIDEND_TAGS is g.DIVIDEND_TAGS
    assert e._REPURCHASE_TAGS is g.REPURCHASE_TAGS
    assert e._DEBT_REPAYMENT_TAGS is g.DEBT_REPAYMENT_TAGS
    assert e._DEBT_ISSUANCE_TAGS is g.DEBT_ISSUANCE_TAGS


def test_diluted_shares_tag_single_sourced_everywhere(monkeypatch):
    """_edgar_facts, _xbrl_facts and the companyconcept fallback's request URL in
    data/sources/edgar.py must all derive the diluted-shares tag from one constant."""
    pytest.importorskip("pandas")                  # _edgar_facts/edgar.py need the edgar extra
    from shortlist.providers import _edgar_facts as e

    assert g.DILUTED_SHARES_TAG == "WeightedAverageNumberOfDilutedSharesOutstanding"
    assert x.WTD_DIL_SHARES == [g.DILUTED_SHARES_TAG]
    assert (f"us-gaap_{g.DILUTED_SHARES_TAG}",) == e._DILUTED_SHARES_CONCEPTS

    # data/sources/edgar.py: the URL is built from the same constant, not a
    # fourth hardcoded literal -- assert against the actual request, not just
    # an import, so a re-hardcoded string would still fail this test.
    monkeypatch.setenv("SEC_IDENTITY", "test test@example.com")
    from shortlist.data.sources import EdgarSource

    class _FakeCompany:
        def __init__(self, ticker):
            self.cik = 1

    class _FakeResponse:
        status_code = 200

        def raise_for_status(self):
            pass

        def json(self):
            return {}

    captured = {}

    def _fake_get(url, **kw):
        captured["url"] = url
        return _FakeResponse()

    monkeypatch.setattr("edgar.Company", _FakeCompany)
    monkeypatch.setattr("httpx.get", _fake_get)
    monkeypatch.setattr("shortlist.data.sources.edgar.sec_throttle", lambda: lambda c=None: None)

    src = EdgarSource.__new__(EdgarSource)
    src.name = "edgar"
    src.identity = "test test@example.com"
    src._fetch_diluted_shares_concept("ZZZ")

    assert captured["url"].endswith(f"/us-gaap/{g.DILUTED_SHARES_TAG}.json")


def test_fy_span_window_single_sourced_in_stats():
    assert x._MIN_PERIOD_DAYS is stats._FY_MIN_DAYS
    assert x._MAX_PERIOD_DAYS is stats._FY_MAX_DAYS
    assert (stats._FY_MIN_DAYS, stats._FY_MAX_DAYS) == (350, 380)


def test_diluted_shares_fallback_uses_the_shared_fy_window():
    from shortlist.providers import _edgar_facts as ef
    assert ef._FY_MIN_DAYS is stats._FY_MIN_DAYS
    assert ef._FY_MAX_DAYS is stats._FY_MAX_DAYS
    for end, counted in (("2023-12-16", False), ("2023-12-17", True),
                         ("2024-01-16", True), ("2024-01-17", False)):
        payload = {"units": {"shares": [
            {"form": "10-K", "start": "2023-01-01", "end": end, "filed": "2024-02-01", "val": 5}]}}
        assert ef.diluted_shares_from_concept(payload, [end]) == ([5.0] if counted else [])


def test_family_values_pinned():
    # The exact live-verified tag sets (regression pin — values, not just identity).
    assert g.DIVIDEND_TAGS == (
        "PaymentsOfDividends", "PaymentsOfOrdinaryDividends",
        "PaymentsOfDividendsCommonStock",
        "PaymentsOfDividendsPreferredStockAndPreferenceStock")
    assert g.REPURCHASE_TAGS == (
        "PaymentsForRepurchaseOfCommonStock",
        "PaymentsForRepurchaseOfEquity",
        "PaymentsForRepurchaseOfPreferredStockAndPreferenceStock",
        "PaymentsForRepurchaseOfRedeemablePreferredStock")
    assert g.DEBT_REPAYMENT_TAGS == (
        "RepaymentsOfLongTermDebt", "RepaymentsOfDebt",
        "RepaymentsOfDebtMaturingInMoreThanThreeMonths",
        "RepaymentsOfLongTermDebtAndCapitalSecurities",
        "RepaymentsOfSeniorDebt", "RepaymentsOfNotesPayable",
        "RepaymentsOfDebtAndCapitalLeaseObligations",
        "RepaymentsOfMediumTermNotes", "RepaymentsOfLongTermLinesOfCredit",
        "RepaymentsOfConvertibleDebt", "RepaymentsOfSecuredDebt",
        "RepaymentsOfUnsecuredDebt", "RepaymentsOfSubordinatedDebt",
        "RepaymentsOfOtherLongTermDebt",
        "EarlyRepaymentOfSeniorDebt", "MaturitiesOfSeniorDebt",
        "EarlyRepaymentOfSubordinatedDebt", "MaturitiesOfSubordinatedDebt")
    assert g.DEBT_ISSUANCE_TAGS == (
        "ProceedsFromIssuanceOfLongTermDebt", "ProceedsFromIssuanceOfDebt",
        "ProceedsFromIssuanceOfSeniorLongTermDebt",
        "ProceedsFromLongTermLinesOfCredit", "ProceedsFromNotesPayable",
        "ProceedsFromDebtMaturingInMoreThanThreeMonths",
        "ProceedsFromIssuanceOfLongTermDebtAndCapitalSecuritiesNet",
        "ProceedsFromIssuanceOfMediumTermNotes", "ProceedsFromConvertibleDebt",
        "ProceedsFromIssuanceOfSecuredDebt", "ProceedsFromIssuanceOfUnsecuredDebt",
        "ProceedsFromIssuanceOfSubordinatedLongTermDebt",
        "ProceedsFromIssuanceOfOtherLongTermDebt")


def test_family_parents_stay_within_their_family():
    families = (g.DIVIDEND_TAGS, g.REPURCHASE_TAGS, g.DEBT_REPAYMENT_TAGS, g.DEBT_ISSUANCE_TAGS)
    for child, parents in g.FAMILY_PARENTS.items():
        fam = next(f for f in families if child in f)
        assert set(parents) <= set(fam), child


def test_family_parents_have_no_cycles():
    for tag in g.FAMILY_PARENTS:
        assert tag not in g._ancestors(tag)


def test_combine_family():
    # Common -> Ordinary -> Dividends, all one amount: counted once, transitively.
    assert g.combine_family({"PaymentsOfDividends": 10.0, "PaymentsOfOrdinaryDividends": 10.0,
                             "PaymentsOfDividendsCommonStock": 10.0}) == 10.0
    # Siblings with no reported parent add; so do unrelated debt members.
    assert g.combine_family({"PaymentsOfDividendsCommonStock": -100.0,
                             "PaymentsOfDividendsPreferredStockAndPreferenceStock": -10.0}) == -110.0
    assert g.combine_family({"RepaymentsOfLongTermDebt": 50.0,
                             "RepaymentsOfNotesPayable": 20.0}) == 70.0
    # A debt child just above its parent is the same amount, not a separate line.
    assert g.combine_family({"RepaymentsOfLongTermDebt": 100.0,
                             "RepaymentsOfSeniorDebt": 100.3}) == 100.3
    assert g.combine_family({"RepaymentsOfLongTermDebt": 0.0,
                             "RepaymentsOfLongTermLinesOfCredit": 230.0}) == 230.0
    assert g.combine_family({}) is None
