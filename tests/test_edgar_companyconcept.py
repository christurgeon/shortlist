"""The pure companyconcept aggregator (`diluted_shares_from_concept`), then the mockable
network seam and fallback wiring on EdgarSource, isolated from the rest of Statements
construction (docs/design/PLAN_EDGAR_ROOT_CAUSE_B.md)."""
from __future__ import annotations

import pandas as pd
import pytest

from shortlist.data.sources import EdgarSource
from shortlist.providers._edgar_facts import diluted_shares_from_concept

SPINE = ["2025-12-31", "2024-12-31", "2023-12-31"]
_THROTTLED: list = []


@pytest.fixture(autouse=True)
def _record_sec_throttle(monkeypatch):
    _THROTTLED.clear()
    monkeypatch.setattr("shortlist.data.sources.edgar.sec_throttle",
                        lambda: lambda c=None: _THROTTLED.append(c))


def _row(end, val, *, start=None, form="10-K", filed="2026-02-17"):
    """A single companyconcept 'shares' unit row. Default start is one 10-K
    annual duration (365d) before `end`."""
    if start is None:
        y, m, d = (int(x) for x in end.split("-"))
        start = f"{y - 1}-{m:02d}-{d:02d}"
    return {"start": start, "end": end, "val": val, "form": form,
            "fy": y_from(end), "fp": "FY", "filed": filed, "accn": "0001-25-000001"}


def y_from(end: str) -> int:
    return int(end[:4])


def _payload(rows: list[dict]) -> dict:
    return {"units": {"shares": rows}}


# --- happy path -------------------------------------------------------------

def test_happy_path_three_annual_10k_entries_match_spine_order():
    payload = _payload([
        _row("2025-12-31", 643_000_000.0),
        _row("2024-12-31", 655_000_000.0),
        _row("2023-12-31", 668_000_000.0),
    ])
    assert diluted_shares_from_concept(payload, SPINE) == [
        643_000_000.0, 655_000_000.0, 668_000_000.0]


# --- restatement dedup -------------------------------------------------------

def test_restatement_dedup_prefers_later_filed():
    payload = _payload([
        _row("2025-12-31", 643_000_000.0),
        _row("2024-12-31", 655_000_000.0, filed="2025-02-15"),      # original filing
        _row("2024-12-31", 654_500_000.0, filed="2026-02-17"),      # restated, later filed
        _row("2023-12-31", 668_000_000.0),
    ])
    out = diluted_shares_from_concept(payload, SPINE)
    assert out == [643_000_000.0, 654_500_000.0, 668_000_000.0]


def test_restatement_dedup_ties_keep_the_last_seen_via_gte():
    # Same `filed` twice for the same `end`: the >= comparison means the later
    # row in iteration order wins (not the first).
    payload = _payload([
        _row("2025-12-31", 111.0, filed="2026-01-01"),
        _row("2025-12-31", 222.0, filed="2026-01-01"),
        _row("2024-12-31", 655_000_000.0),
        _row("2023-12-31", 668_000_000.0),
    ])
    out = diluted_shares_from_concept(payload, SPINE)
    assert out[0] == 222.0


# --- duration guard -----------------------------------------------------------

def test_quarterly_entry_is_ignored_even_if_filed_later():
    payload = _payload([
        _row("2025-12-31", 643_000_000.0),
        # A quarterly fact sharing the same `end` as a spine year, filed AFTER
        # the annual row, with a deliberately wrong value — must not win.
        _row("2024-12-31", 999_999_999.0, start="2024-10-01", filed="2027-01-01"),
        _row("2024-12-31", 655_000_000.0),
        _row("2023-12-31", 668_000_000.0),
    ])
    out = diluted_shares_from_concept(payload, SPINE)
    assert out == [643_000_000.0, 655_000_000.0, 668_000_000.0]


def test_quarterly_only_year_leaves_that_year_uncovered_so_result_abstains():
    payload = _payload([
        _row("2025-12-31", 643_000_000.0),
        _row("2024-12-31", 999_999_999.0, start="2024-10-01"),  # quarterly only
        _row("2023-12-31", 668_000_000.0),
    ])
    assert diluted_shares_from_concept(payload, SPINE) == []


# --- partial coverage abstains -------------------------------------------------

def test_partial_coverage_two_of_three_years_abstains():
    payload = _payload([
        _row("2025-12-31", 643_000_000.0),
        _row("2024-12-31", 655_000_000.0),
        # 2023-12-31 missing entirely
    ])
    assert diluted_shares_from_concept(payload, SPINE) == []


def test_spine_year_entirely_absent_from_payload_abstains():
    # Payload only ever mentions fiscal years outside the requested spine.
    payload = _payload([
        _row("2022-12-31", 700_000_000.0),
        _row("2021-12-31", 710_000_000.0),
        _row("2020-12-31", 720_000_000.0),
    ])
    assert diluted_shares_from_concept(payload, SPINE) == []


# --- form filtering -----------------------------------------------------------

def test_non_10k_forms_are_ignored():
    payload = _payload([
        _row("2025-12-31", 643_000_000.0),
        _row("2024-12-31", 111.0, form="8-K", filed="2026-03-01"),  # would win dedup if counted
        _row("2024-12-31", 655_000_000.0),
        _row("2023-12-31", 668_000_000.0),
    ])
    out = diluted_shares_from_concept(payload, SPINE)
    assert out == [643_000_000.0, 655_000_000.0, 668_000_000.0]


def test_only_non_10k_forms_present_abstains():
    payload = _payload([
        _row("2025-12-31", 643_000_000.0, form="10-K/A"),
        _row("2024-12-31", 655_000_000.0, form="8-K"),
        _row("2023-12-31", 668_000_000.0, form="10-K"),
    ])
    assert diluted_shares_from_concept(payload, SPINE) == []


# --- malformed / empty input never raises --------------------------------------

def test_empty_payload_abstains():
    assert diluted_shares_from_concept({}, SPINE) == []


def test_none_payload_abstains():
    assert diluted_shares_from_concept(None, SPINE) == []


def test_missing_units_key_abstains():
    assert diluted_shares_from_concept({"other": 1}, SPINE) == []


def test_units_present_but_shares_missing_abstains():
    assert diluted_shares_from_concept({"units": {"usd": []}}, SPINE) == []


def test_units_shares_wrong_type_abstains():
    assert diluted_shares_from_concept({"units": {"shares": "not-a-list"}}, SPINE) == []


def test_units_shares_non_iterable_abstains():
    """Unlike a string (iterable, caught per-row by the malformed-row guard), a
    non-iterable `units.shares` (e.g. a bare int) must abstain, not raise TypeError."""
    assert diluted_shares_from_concept({"units": {"shares": 5}}, SPINE) == []


def test_tag_mismatch_abstains():
    """A payload whose own `tag` field doesn't echo the requested concept must
    abstain -- the structural guarantee the live audit leaned on (payload `cik`/
    `tag` echoing the request) is enforced here, not just checked ad hoc."""
    payload = _payload([
        _row("2025-12-31", 643_000_000.0),
        _row("2024-12-31", 655_000_000.0),
        _row("2023-12-31", 668_000_000.0),
    ])
    payload["tag"] = "SomeOtherConcept"
    assert diluted_shares_from_concept(payload, SPINE) == []


def test_tag_present_and_matching_still_works():
    payload = _payload([
        _row("2025-12-31", 643_000_000.0),
        _row("2024-12-31", 655_000_000.0),
        _row("2023-12-31", 668_000_000.0),
    ])
    payload["tag"] = "WeightedAverageNumberOfDilutedSharesOutstanding"
    assert diluted_shares_from_concept(payload, SPINE) == [
        643_000_000.0, 655_000_000.0, 668_000_000.0]


def test_malformed_row_entries_are_skipped_not_raised():
    payload = _payload([
        "not-a-dict",
        {"form": "10-K"},                      # missing start/end/val
        {"form": "10-K", "start": "bad", "end": "2025-12-31", "val": 1.0, "filed": "x"},
        _row("2025-12-31", 643_000_000.0),
        _row("2024-12-31", 655_000_000.0),
        _row("2023-12-31", 668_000_000.0),
    ])
    out = diluted_shares_from_concept(payload, SPINE)
    assert out == [643_000_000.0, 655_000_000.0, 668_000_000.0]


def test_empty_fiscal_period_end_abstains():
    payload = _payload([_row("2025-12-31", 643_000_000.0)])
    assert diluted_shares_from_concept(payload, []) == []


# =============================================================================
# EdgarSource wiring — the fallback fires only when the statement view already
# came back diluted_shares == [], is isolated from the rest of Statements
# construction, and resolves the CIK off the edgartools Company object, never the
# raw ticker_map / a hardcoded CIK.
# =============================================================================

class _FakeStatement:
    def __init__(self, df):
        self._df = df

    def to_dataframe(self):
        return self._df


class _FakeFinancials:
    def __init__(self, inc, cf=None, bal=None, shares=None):
        self._inc = inc
        self._cf = cf if cf is not None else pd.DataFrame()
        self._bal = bal if bal is not None else pd.DataFrame()
        self._shares = shares

    def income_statement(self):
        return _FakeStatement(self._inc)

    def cash_flow_statement(self):
        return _FakeStatement(self._cf)

    def balance_sheet(self):
        return _FakeStatement(self._bal)

    def get_shares_outstanding_diluted(self):
        return self._shares


_FY = ["2025-12-31 (FY)", "2024-12-31 (FY)", "2023-12-31 (FY)"]


def _income_no_share_row():
    """Root-cause-B shape: revenue/NI/diluted-EPS present, but NO diluted
    share-count row at any label or concept (CMCSA/CVX/GOOGL/HON/LMT/MO/MRK/PG)."""
    return pd.DataFrame([
        dict(zip(_FY, [100.0, 90.0, 80.0], strict=True),
             standard_concept="Revenue", label="r", concept="us-gaap_Revenues"),
        dict(zip(_FY, [10.0, 9.0, 8.0], strict=True),
             standard_concept="NetIncome", label="ni", concept="us-gaap_NetIncomeLoss"),
        dict(zip(_FY, [1.5, 1.4, 1.3], strict=True),
             standard_concept=float("nan"), label="Diluted (in dollars per share)",
             concept="us-gaap_EarningsPerShareDiluted"),
    ])


def _income_with_share_row():
    """Same as above but WITH a working diluted share-count row -- extraction
    already succeeds, so the fallback must never be consulted."""
    df = _income_no_share_row()
    extra = dict(zip(_FY, [700_000_000.0, 705_000_000.0, 710_000_000.0], strict=True),
                 standard_concept=float("nan"),
                 label="Weighted average shares outstanding, diluted",
                 concept="us-gaap_WeightedAverageNumberOfDilutedSharesOutstanding")
    return pd.concat([df, pd.DataFrame([extra])], ignore_index=True)


def _concept_payload_matching_spine():
    return _payload([
        _row("2025-12-31", 643_000_000.0),
        _row("2024-12-31", 655_000_000.0),
        _row("2023-12-31", 668_000_000.0),
    ])


def _raise_if_called(self, ticker, *args, **kwargs):
    raise AssertionError(f"_fetch_diluted_shares_concept must not be called for {ticker!r}")


def test_fallback_fires_and_populates_diluted_shares(monkeypatch):
    src = EdgarSource.__new__(EdgarSource)
    src.name = "edgar"
    monkeypatch.setattr(
        EdgarSource, "_fetch_diluted_shares_concept",
        lambda self, ticker, *a, **kw: _concept_payload_matching_spine())

    fin = _FakeFinancials(_income_no_share_row())
    snap = src._build_financials_snapshot("HON", fin)

    assert snap.statements is not None
    assert snap.statements.diluted_shares == [643_000_000.0, 655_000_000.0, 668_000_000.0]
    # untouched siblings prove this was additive, not a rebuild
    assert snap.statements.revenue == [100.0, 90.0, 80.0]
    assert snap.statements.net_income == [10.0, 9.0, 8.0]


def test_fallback_count_in_thousands_is_corrected(monkeypatch):
    src = EdgarSource.__new__(EdgarSource)
    src.name = "edgar"
    payload = _payload([_row("2025-12-31", 6_667.0), _row("2024-12-31", 6_429.0), _row("2023-12-31", 6_154.0)])
    monkeypatch.setattr(EdgarSource, "_fetch_diluted_shares_concept", lambda self, ticker, *a, **kw: payload)
    income = _income_no_share_row()
    income.loc[income["concept"] == "us-gaap_NetIncomeLoss", _FY] *= 1e6

    snap = src._build_financials_snapshot("HON", _FakeFinancials(income))

    assert snap.statements is not None
    assert snap.statements.diluted_shares == [6_667_000.0, 6_429_000.0, 6_154_000.0]


def _concept_payload_partial_spine():
    """Covers only 2 of the 3 spine years (2023-12-31 is deliberately absent). A
    WELL-FORMED payload -- no exception anywhere in the seam or the aggregator --
    but the all-or-nothing contract means the result must still be []."""
    return _payload([
        _row("2025-12-31", 643_000_000.0),
        _row("2024-12-31", 655_000_000.0),
        # 2023-12-31 missing entirely
    ])


def test_fallback_partial_spine_coverage_abstains_at_the_wiring_level(monkeypatch):
    """[task-3 review] The 'valid payload, partial spine coverage -> abstain' path
    was pinned only in the aggregator's own unit tests
    (test_partial_coverage_two_of_three_years_abstains in this file) plus an ad hoc
    live check on XOM -- never at the EdgarSource wiring level. This IS the XOM
    kill-switch shape end to end: the seam succeeds and returns real, well-formed
    data, but that data doesn't cover every spine year, so diluted_shares must stay
    [] rather than surface a partial/holed series, and the rest of Statements must
    stay intact (this is not a failure-isolation path -- nothing raises)."""
    src = EdgarSource.__new__(EdgarSource)
    src.name = "edgar"
    monkeypatch.setattr(
        EdgarSource, "_fetch_diluted_shares_concept",
        lambda self, ticker, *a, **kw: _concept_payload_partial_spine())

    fin = _FakeFinancials(_income_no_share_row())
    snap = src._build_financials_snapshot("HON", fin)

    assert snap.statements is not None
    assert snap.statements.diluted_shares == []
    # rest of Statements is untouched -- this is abstention, not failure isolation
    assert snap.statements.revenue == [100.0, 90.0, 80.0]
    assert snap.statements.net_income == [10.0, 9.0, 8.0]
    assert snap.statements.diluted_eps == [1.5, 1.4, 1.3]


def test_fallback_does_not_fire_when_extraction_already_has_values(monkeypatch):
    src = EdgarSource.__new__(EdgarSource)
    src.name = "edgar"
    monkeypatch.setattr(EdgarSource, "_fetch_diluted_shares_concept", _raise_if_called)

    fin = _FakeFinancials(_income_with_share_row())
    snap = src._build_financials_snapshot("AAPL", fin)   # would raise via the double if called

    assert snap.statements.diluted_shares == [700_000_000.0, 705_000_000.0, 710_000_000.0]


def test_fallback_does_not_fire_when_fiscal_period_end_empty(monkeypatch):
    src = EdgarSource.__new__(EdgarSource)
    src.name = "edgar"
    monkeypatch.setattr(EdgarSource, "_fetch_diluted_shares_concept", _raise_if_called)

    fin = _FakeFinancials(pd.DataFrame())   # no FY columns at all -> fiscal_period_end == []
    snap = src._build_financials_snapshot("ZZZ", fin)   # would raise via the double if called

    assert snap.statements is None


def test_seam_raising_leaves_diluted_shares_empty_and_rest_of_statements_intact(monkeypatch):
    src = EdgarSource.__new__(EdgarSource)
    src.name = "edgar"

    def _boom(self, ticker, *a, **kw):
        raise RuntimeError("SEC 503")

    monkeypatch.setattr(EdgarSource, "_fetch_diluted_shares_concept", _boom)

    fin = _FakeFinancials(_income_no_share_row())
    snap = src._build_financials_snapshot("HON", fin)   # must not raise/propagate

    assert snap.statements is not None
    assert snap.statements.diluted_shares == []
    # C1: a raising fallback must never reduce the REST of statements' coverage.
    assert snap.statements.revenue == [100.0, 90.0, 80.0]


def test_seam_failure_appends_a_diagnostic_when_an_errors_list_is_supplied(monkeypatch):
    """Fix-wave item 4: unlike a bare `contextlib.suppress`, a failure in the
    recovery path must be visible somewhere (`res.errors`, mirroring the
    `edgar-sic:` pattern), not silently degrade forever with no trace -- while
    staying non-fatal (statements stay intact, nothing raises to the caller)."""
    src = EdgarSource.__new__(EdgarSource)
    src.name = "edgar"

    def _boom(self, ticker, *a, **kw):
        raise RuntimeError("SEC 503")

    monkeypatch.setattr(EdgarSource, "_fetch_diluted_shares_concept", _boom)

    fin = _FakeFinancials(_income_no_share_row())
    errors: list[str] = []
    snap = src._build_financials_snapshot("HON", fin, errors)

    assert snap.statements is not None
    assert snap.statements.diluted_shares == []
    assert snap.statements.revenue == [100.0, 90.0, 80.0]     # still isolated (C1)
    assert len(errors) == 1
    assert errors[0].startswith("edgar-diluted-shares-concept:")
    assert "SEC 503" in errors[0]


def test_no_errors_list_supplied_is_still_non_fatal(monkeypatch):
    """Back-compat: callers that don't pass `errors` (the pre-existing 2-arg
    call shape) keep working -- the failure is swallowed exactly as before,
    just with nowhere to record it."""
    src = EdgarSource.__new__(EdgarSource)
    src.name = "edgar"

    def _boom(self, ticker, *a, **kw):
        raise RuntimeError("SEC 503")

    monkeypatch.setattr(EdgarSource, "_fetch_diluted_shares_concept", _boom)

    fin = _FakeFinancials(_income_no_share_row())
    snap = src._build_financials_snapshot("HON", fin)   # no errors list -> must not raise

    assert snap.statements is not None
    assert snap.statements.diluted_shares == []
    assert snap.statements.net_income == [10.0, 9.0, 8.0]
    assert snap.statements.diluted_eps == [1.5, 1.4, 1.3]


def test_seam_resolves_cik_off_the_company_object(monkeypatch):
    """C2: the seam takes the TICKER and resolves Company(ticker).cik itself --
    never a raw ticker->CIK map (the XOM->2115436 fee-shell trap)."""
    seen = {}

    class _FakeCompany:
        def __init__(self, ticker):
            seen["ticker"] = ticker
            # XOM's real operating-company CIK (NOT the 2115436 fee-shell one a
            # raw company_tickers.json first-occurrence lookup would trap into).
            self.cik = 34088

    monkeypatch.setattr("edgar.Company", _FakeCompany)

    captured = {}
    gets = []

    class _FakeResponse:
        status_code = 200

        def raise_for_status(self):
            pass

        def json(self):
            return {"cik": 34088, "tag": "WeightedAverageNumberOfDilutedSharesOutstanding"}

    def _fake_get(url, **kw):
        gets.append(url)
        captured["url"] = url
        captured["headers"] = kw.get("headers")
        captured["timeout"] = kw.get("timeout")
        return _FakeResponse()

    monkeypatch.setattr("httpx.get", _fake_get)

    src = EdgarSource.__new__(EdgarSource)
    src.name = "edgar"
    src.identity = "test test@example.com"

    out = src._fetch_diluted_shares_concept("XOM")

    assert seen["ticker"] == "XOM"
    assert "CIK0000034088" in captured["url"]
    assert "2115436" not in captured["url"]
    assert captured["timeout"] is not None            # I1: an explicit bound is required
    assert captured["headers"]["User-Agent"] == "test test@example.com"
    assert out == {"cik": 34088, "tag": "WeightedAverageNumberOfDilutedSharesOutstanding"}
    assert len(gets) == 1                              # a success never asks the reference


def test_seam_never_raises_on_company_resolution_failure(monkeypatch):
    class _BoomCompany:
        def __init__(self, ticker):
            raise RuntimeError("no such entity")

    monkeypatch.setattr("edgar.Company", _BoomCompany)

    src = EdgarSource.__new__(EdgarSource)
    src.name = "edgar"
    src.identity = "test test@example.com"

    assert src._fetch_diluted_shares_concept("NOPE") == {}


def test_seam_never_raises_on_http_failure(monkeypatch):
    class _FakeCompany:
        def __init__(self, ticker):
            self.cik = 34088

    monkeypatch.setattr("edgar.Company", _FakeCompany)

    def _fake_get(url, **kw):
        raise RuntimeError("connection reset")

    monkeypatch.setattr("httpx.get", _fake_get)

    src = EdgarSource.__new__(EdgarSource)
    src.name = "edgar"
    src.identity = "test test@example.com"

    assert src._fetch_diluted_shares_concept("XOM") == {}


def test_seam_http_failure_appends_a_diagnostic_when_errors_list_supplied(monkeypatch):
    """Fix-wave item 4: the seam itself -- not just the wiring in
    _build_financials_snapshot -- records a diagnostic on a genuine network
    failure when given somewhere to put it, following the `_fetch_sic` /
    `edgar-sic:` pattern (redact_secrets included)."""
    class _FakeCompany:
        def __init__(self, ticker):
            self.cik = 34088

    monkeypatch.setattr("edgar.Company", _FakeCompany)

    def _fake_get(url, **kw):
        raise RuntimeError("connection reset")

    monkeypatch.setattr("httpx.get", _fake_get)

    src = EdgarSource.__new__(EdgarSource)
    src.name = "edgar"
    src.identity = "test test@example.com"

    errors: list[str] = []
    assert src._fetch_diluted_shares_concept("XOM", errors) == {}
    assert len(errors) == 1
    assert errors[0].startswith("edgar-diluted-shares-concept:")
    assert "connection reset" in errors[0]


def test_seam_http_status_error_via_raise_for_status_returns_empty(monkeypatch):
    """A non-404 status error is raised by `raise_for_status()` before `.json()` is
    read, and is recorded."""
    import httpx

    class _FakeCompany:
        def __init__(self, ticker):
            self.cik = 34088

    monkeypatch.setattr("edgar.Company", _FakeCompany)

    class _NoJsonResponse(httpx.Response):
        def json(self, **kw):
            raise AssertionError(".json() must not be reached past raise_for_status()")

    monkeypatch.setattr(
        "httpx.get",
        lambda url, **kw: _NoJsonResponse(503, request=httpx.Request("GET", url)))

    src = EdgarSource.__new__(EdgarSource)
    src.name = "edgar"
    src.identity = "test test@example.com"

    errors: list[str] = []
    assert src._fetch_diluted_shares_concept("XOM", errors) == {}
    assert len(errors) == 1
    assert "503" in errors[0]


# =============================================================================
# A companyconcept 404 is "tag not reported" only while the reference filer's
# concept resolves; SEC returns the same 404 for an unknown filer, tag or path.
# =============================================================================

_REF_CIK = "CIK0000320193"
_TAG = "WeightedAverageNumberOfDilutedSharesOutstanding"
_CIKS = {"BRK-B": 1067983, "NVO": 353278, "HON": 773840}
_NO_SUCH_KEY = b"<?xml version='1.0' encoding='UTF-8'?><Error><Code>NoSuchKey</Code></Error>"


def _response(status: int, url: str, *, body=None, content: bytes = _NO_SUCH_KEY):
    import httpx
    req = httpx.Request("GET", url)
    if body is not None:
        return httpx.Response(status, request=req, json=body)
    return httpx.Response(status, request=req, content=content)


def _ok(url):
    return _response(200, url, body={"tag": _TAG, "units": {"shares": []}})


def _not_found(url):
    return _response(404, url)


def _status(code):
    return lambda url: _response(code, url, content=b"")


def _wrong_tag(url):
    return _response(200, url, body={"tag": "SomeOtherTag", "units": {}})


def _not_json(url):
    return _response(200, url, content=b"<html>maintenance</html>")


def _timeout(url):
    import httpx
    raise httpx.ReadTimeout("timed out", request=httpx.Request("GET", url))


class _SecRouter:
    """Fake `httpx.get`: routes the reference filer's URL and every other URL to
    their own handlers. A list of handlers is consumed one per request."""

    def __init__(self, target, reference):
        self.target, self.reference = target, reference
        self.urls: list[str] = []

    def __call__(self, url, **kw):
        self.urls.append(url)
        handler = self.reference if _REF_CIK in url else self.target
        if isinstance(handler, list):
            handler = handler.pop(0)
        return handler(url)

    @property
    def reference_requests(self) -> int:
        return sum(_REF_CIK in u for u in self.urls)


def _seam_source(monkeypatch, router):
    class _FakeCompany:
        def __init__(self, ticker):
            self.cik = _CIKS[ticker]

    monkeypatch.setattr("edgar.Company", _FakeCompany)
    monkeypatch.setattr("httpx.get", router)
    src = EdgarSource.__new__(EdgarSource)
    src.name = "edgar"
    src.identity = "test test@example.com"
    return src


def test_seam_404_is_absence_when_reference_concept_resolves(monkeypatch):
    router = _SecRouter(target=_not_found, reference=_ok)
    src = _seam_source(monkeypatch, router)

    errors: list[str] = []
    assert src._fetch_diluted_shares_concept("BRK-B", errors) == {}
    assert errors == []
    assert router.reference_requests == 1
    assert len(_THROTTLED) == len(router.urls) and set(_THROTTLED) == {"edgar_concept"}


def test_seam_404_is_recorded_when_reference_concept_also_404s(monkeypatch):
    src = _seam_source(monkeypatch, _SecRouter(target=_not_found, reference=_not_found))

    errors: list[str] = []
    assert src._fetch_diluted_shares_concept("BRK-B", errors) == {}
    assert len(errors) == 1
    assert errors[0].startswith("edgar-diluted-shares-concept:")
    assert "CIK0001067983" in errors[0]
    assert f"reference concept {_REF_CIK} -> 404" in errors[0]


def test_reference_probe_runs_at_most_once_per_instance(monkeypatch):
    router = _SecRouter(target=_not_found, reference=_ok)
    src = _seam_source(monkeypatch, router)

    errors: list[str] = []
    assert src._fetch_diluted_shares_concept("BRK-B", errors) == {}
    assert src._fetch_diluted_shares_concept("NVO", errors) == {}
    assert errors == []
    assert router.reference_requests == 1


@pytest.mark.parametrize("reference, named", [
    (_not_found, "-> 404"),
    (_wrong_tag, "SomeOtherTag"),
    (_not_json, "unreadable body"),
])
def test_decisive_reference_failure_is_recorded_and_memoised(monkeypatch, reference, named):
    router = _SecRouter(target=_not_found, reference=reference)
    src = _seam_source(monkeypatch, router)

    errors: list[str] = []
    src._fetch_diluted_shares_concept("BRK-B", errors)
    src._fetch_diluted_shares_concept("NVO", errors)
    assert len(errors) == 2
    assert all(named in e for e in errors)
    assert router.reference_requests == 1


@pytest.mark.parametrize("reference, named", [
    (_timeout, "ReadTimeout"),
    (_status(429), "-> 429"),
    (_status(503), "-> 503"),
])
def test_transient_reference_failure_is_recorded_and_asked_again(monkeypatch, reference, named):
    router = _SecRouter(target=_not_found, reference=reference)
    src = _seam_source(monkeypatch, router)

    errors: list[str] = []
    src._fetch_diluted_shares_concept("BRK-B", errors)
    src._fetch_diluted_shares_concept("NVO", errors)
    assert len(errors) == 2
    assert all(named in e for e in errors)
    assert router.reference_requests == 2


def test_transient_reference_failure_does_not_stick_once_reference_recovers(monkeypatch):
    router = _SecRouter(target=_not_found, reference=[_status(503), _ok, _ok])
    src = _seam_source(monkeypatch, router)

    first: list[str] = []
    second: list[str] = []
    third: list[str] = []
    src._fetch_diluted_shares_concept("BRK-B", first)
    src._fetch_diluted_shares_concept("NVO", second)
    src._fetch_diluted_shares_concept("BRK-B", third)
    assert len(first) == 1 and "-> 503" in first[0]
    assert second == [] and third == []
    assert router.reference_requests == 2


@pytest.mark.parametrize("code", [403, 429, 500, 503])
def test_non_404_failures_are_recorded_without_probing_the_reference(monkeypatch, code):
    router = _SecRouter(target=_status(code), reference=_ok)
    src = _seam_source(monkeypatch, router)

    errors: list[str] = []
    assert src._fetch_diluted_shares_concept("HON", errors) == {}
    assert len(errors) == 1
    assert str(code) in errors[0]
    assert router.reference_requests == 0


def test_absent_tag_leaves_edgar_coverage_ok(monkeypatch):
    from shortlist.data.coverage_adapt import snapshot_to_coverage_inputs
    from shortlist.data.models import TickerSnapshot

    src = _seam_source(monkeypatch, _SecRouter(target=_not_found, reference=_ok))

    errors: list[str] = []
    snap = src._build_financials_snapshot("BRK-B", _FakeFinancials(_income_no_share_row()), errors)

    assert snap.statements.diluted_shares == []
    assert snap.statements.revenue == [100.0, 90.0, 80.0]
    assert snap.statements.diluted_eps == [1.5, 1.4, 1.3]
    assert errors == []
    merged = TickerSnapshot(ticker="BRK-B", errors=errors, provenance={"statements": ["edgar"]})
    assert snapshot_to_coverage_inputs(merged, ["edgar"])[0]["edgar"] == "ok"
