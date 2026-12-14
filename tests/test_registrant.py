"""One ticker, two SEC registrants: a reorganised company's newest filings win, per form."""
import datetime
import sys
from types import SimpleNamespace

import pytest

from shortlist.edgar import registrant

OLD, NEW = 34088, 2115436


class FakeFilings(list):
    def latest(self, n=1):
        return self[0] if self else None

    def head(self, n):
        return FakeFilings(self[:n])


def _f(day, **kw):
    return SimpleNamespace(filing_date=datetime.date.fromisoformat(day), **kw)


@pytest.fixture
def sec(monkeypatch):
    """Two registrants for XOM; `sec.filings[(cik, form)]` are their filings, newest first."""
    state = SimpleNamespace(filings={}, calls=[], table={
        "0": {"cik_str": NEW, "ticker": "XOM", "title": "ExxonMobil Holdings Corp"},
        "1": {"cik_str": 5, "ticker": "BRK-B", "title": "Berkshire"}})

    class Company:
        def __init__(self, key):
            self.cik = {"XOM": OLD, "BRK.B": 5, "AAPL": 7}.get(key, key)

        def get_filings(self, form):
            state.calls.append((self.cik, form))
            found = state.filings.get((self.cik, form), [])
            if isinstance(found, Exception):
                raise found
            return FakeFilings(found)

    monkeypatch.setitem(sys.modules, "edgar", SimpleNamespace(Company=Company))
    monkeypatch.setattr(registrant, "_table", lambda: state.table)
    return state


def test_the_registrant_with_the_newest_filing_of_the_form_wins(sec):
    sec.filings = {(OLD, "10-K"): [_f("2026-02-18")],
                   (OLD, "10-Q"): [_f("2026-08-03")], (NEW, "10-Q"): [_f("2026-11-02")]}
    assert registrant.company_for("XOM", "10-Q").cik == NEW
    assert registrant.company_for("XOM", "10-K").cik == OLD


def test_a_shell_without_filings_and_a_tie_keep_the_first_registrant(sec):
    assert registrant.company_for("XOM", "8-K").cik == OLD
    sec.filings = {(c, "8-K"): [_f("2026-10-30")] for c in (OLD, NEW)}
    assert registrant.company_for("XOM", "8-K").cik == OLD


@pytest.mark.parametrize("ticker,cik", [("AAPL", 7), ("BRK.B", 5)])
def test_a_ticker_with_one_registrant_costs_no_extra_request(sec, ticker, cik):
    assert registrant.company_for(ticker, "8-K").cik == cik
    assert sec.calls == []


def test_a_failure_on_the_second_registrant_keeps_the_first(sec):
    sec.filings = {(OLD, "8-K"): [_f("2026-07-01")], (NEW, "8-K"): RuntimeError("SEC down")}
    assert registrant.company_for("XOM", "8-K").cik == OLD


def test_no_identity_reads_no_table(monkeypatch):
    monkeypatch.delenv("SEC_IDENTITY", raising=False)
    from shortlist.edgar import cik_tickers
    monkeypatch.setattr(cik_tickers, "load_raw_company_tickers",
                        lambda *a, **k: pytest.fail("fetched without an identity"))
    assert registrant._read_table() == {}


def test_eightks_come_from_the_new_registrant(sec, monkeypatch):
    from shortlist.research import eightk
    sec.filings = {(OLD, "8-K"): [_f("2026-07-01")], (NEW, "8-K"): [_f("2026-10-30")]}
    seen = []
    monkeypatch.setattr(eightk, "select", lambda filings, *a: seen.extend(filings) or [])
    eightk.fetch_eightks("XOM", {})
    assert [str(f.filing_date) for f in seen] == ["2026-10-30"]


def test_event_filings_come_from_the_new_registrant(sec):
    from shortlist.data.sources.edgar import EdgarSource
    src = EdgarSource.__new__(EdgarSource)
    src._event_forms = "8-K"
    sec.filings = {(OLD, "8-K"): [_f("2026-07-01")], (NEW, "8-K"): [_f("2026-10-30")]}
    assert str(src._raw_filings("XOM")[0].filing_date) == "2026-10-30"


def test_earnings_dates_join_both_registrants(sec, monkeypatch):
    from shortlist.research import earnings_moves, filings
    monkeypatch.setattr(filings, "require_identity", lambda *a: None)
    both = _f("2026-07-31", items="2.02")
    sec.filings = {(OLD, "8-K"): [both, _f("2026-05-01", items="2.02,7.01")],
                   (NEW, "8-K"): [_f("2026-10-30", items="2.02"), both]}
    assert [str(d) for d in earnings_moves.announcement_dates("XOM", 8)] == [
        "2026-10-30", "2026-07-31", "2026-05-01"]
