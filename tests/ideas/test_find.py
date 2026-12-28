from datetime import date
from types import SimpleNamespace as NS

import pytest
from shortlist.ideas import settings
from shortlist.ideas.find import (
    Idea,
    Lead,
    choose,
    filing_problem,
    find,
    one_ticker,
    rank_leads,
    sale_news,
    score_problem,
    tradable,
)
from shortlist.ideas.leads import Beat, Interest, LeadError, Quote
from shortlist.models import ScoreCard, StockMetrics

TODAY = date(2026, 12, 28)
SPY = Quote(100.0, 1e9, [("2026-12-10", 100.0), ("2026-12-24", 100.0)])
CONFIG = {"gates": {"min_market_cap": 300e6}}


def _quote(now=120.0, volume=1e8, last="2026-12-24"):
    return Quote(now, volume, [("2026-12-10", 100.0), (last, now)])


def _card(ticker="AAA", score=60.0, cap=2e9, gates=(), flags=(), sic="3570", fcf=True, **kw):
    return ScoreCard(ticker=ticker, composite=score, quality=70, moat=50, growth=50, momentum=50, value=50,
                     opportunity=50, insider=50, gates=list(gates), flags=list(flags),
                     metrics=StockMetrics(ticker=ticker, name=ticker, sic=sic, market_cap=cap, price=120.0,
                                          fcf_positive=fcf), **kw)


def _sub(forms=(("10-K", "2026-03-01"),), exchanges=("NYSE",), sic="3570", number=""):
    return {"exchanges": list(exchanges), "sic": sic, "sicDescription": "Computers",
            "filings": {"recent": {"form": [f for f, _ in forms], "filingDate": [d for _, d in forms],
                                   "fileNumber": [number for _ in forms]}}}


def test_filings_rule_out_companies_that_deep_cannot_use():
    assert filing_problem(_sub(), TODAY) is None
    assert filing_problem(_sub([("20-F", "2026-03-01")]), TODAY)
    assert filing_problem(_sub([("10-K", "2024-03-01")]), TODAY)
    assert filing_problem(_sub(exchanges=["OTC"]), TODAY) and filing_problem({}, TODAY)
    assert filing_problem(_sub([("10-K", "2026-03-01"), ("DEFM14A", "2026-11-01")]), TODAY)
    assert filing_problem(_sub([("10-K", "2026-03-01"), ("SC TO-T/A", "2026-11-01")], number="005-1"), TODAY)
    assert filing_problem(_sub([("10-K", "2026-03-01"), ("SC TO-T/A", "2026-11-01")]), TODAY) is None   # the buyer
    assert filing_problem(_sub([("10-K", "2026-03-01"), ("DEFM14A", "2025-11-01")]), TODAY) is None


def test_the_score_must_be_complete_enough_to_trust():
    def ok(card): return score_problem(card, settings({}), 300e6) is None
    assert ok(_card())
    assert not ok(_card(sic=None))              # EDGAR failed: the hard filters did not see its numbers
    assert not ok(_card(fcf=None))              # only the financial statements failed
    bank = _card(fcf=None, abstentions=[{"field": "fcf_yield", "reason": "inapplicable", "scope": "leg"}])
    assert not ok(bank)
    bank.metrics.revenue_growth_persistence = 1.0
    assert ok(bank)
    assert not ok(_card(gates=["negative_fcf"])) and not ok(_card(scored=False))
    assert not ok(_card(cap=None)) and not ok(_card(cap=1e8)) and not ok(_card(score=39.9))
    assert not ok(_card(flags=["restatement_8k"])) and ok(_card(flags=["value_trap", "social_hype"]))


def test_the_flags_that_remove_a_stock_exist():
    from shortlist.ideas.find import _BAD_FLAGS
    from shortlist.scoring import KNOWN_FLAGS
    assert set(KNOWN_FLAGS) >= _BAD_FLAGS


def test_tradable():
    cfg = settings({})
    assert tradable(_quote(), TODAY, cfg)
    assert not any(tradable(q, TODAY, cfg) for q in (None, _quote(now=4), _quote(volume=1e6),
                                                    _quote(last="2026-12-11")))


def test_results_count_only_when_the_stock_beat_the_market_since():
    beats = {"UP": Beat("2026-12-15", .1, .02), "DOWN": Beat("2026-12-15", .5, .2), "NEW": Beat("2026-12-01", .5, .2)}
    got = rank_leads(beats, {}, {"UP": _quote(), "DOWN": _quote(90.0), "NEW": _quote()}, SPY)
    assert [x.ticker for x in got] == ["UP"] and got[0].since == pytest.approx(0.2)


def test_two_reasons_come_first_and_then_the_sources_in_turn():
    beats = {t: Beat("2026-12-15", .1, s) for t, s in (("R1", .09), ("R2", .02), ("TWO", .01))}
    interest = {"I1": Interest(3, 90), "I2": Interest(2, 90), "TWO": Interest(1.5, 90)}
    got = rank_leads(beats, interest, {t: _quote() for t in beats}, SPY)
    assert [x.ticker for x in got] == ["TWO", "R1", "I1", "R2", "I2"]


def _idea(ticker, score, source="results", sic=None, cap=2e9):
    lead = Lead(ticker, sic=sic or str(1000 + sum(map(ord, ticker)) * 100)[-4:])
    if source == "results":
        lead.beat = Beat("2026-12-15", .1, .1)
    else:
        lead.interest = Interest(2, 90)
    return Idea(lead, _card(ticker, score, cap=cap))


def _names(ideas, n=3, check=lambda i: True):
    return [i.card.ticker for i in choose(ideas, n, check)]


def test_each_source_gets_a_place():
    assert _names([_idea("A", 90, sic="1000"), _idea("B", 80, sic="2000"), _idea("C", 70, sic="3000"),
                   _idea("D", 41, "interest", sic="4000")]) == ["A", "D", "B"]


def test_one_stock_per_industry_and_the_better_one():
    assert _names([_idea("ORCL", 62, sic="7372"), _idea("ADBE", 79, "interest", sic="7370"),
                   _idea("WOR", 50, sic="3310")]) == ["ADBE", "WOR"]


def test_one_very_large_company():
    assert _names([_idea("A", 90, sic="1000", cap=3e12), _idea("B", 80, sic="2000", cap=3e11),
                   _idea("C", 45, sic="3000")]) == ["A", "C"]


def test_the_last_check_runs_once_a_stock_and_only_while_there_is_room():
    seen = []
    def check(idea):
        seen.append(idea.card.ticker)
        return idea.card.ticker != "A"
    ideas = [_idea("A", 90, sic="1000"), _idea("B", 80, sic="2000"), _idea("C", 70, sic="3000")]
    assert _names(ideas, 1, check) == ["B"] and seen == ["A", "B"]


def _find(known=frozenset(), headlines=None, **over):
    names = ("R1", "R2", "I1")
    news = headlines or {}
    fakes = dict(
        companies_fn=lambda: {t: (t, i) for i, t in enumerate((*names, "TSM"))},
        results_fn=lambda today, cfg: {t: Beat("2026-12-15", .1, .1) for t in ("R1", "R2", "OTC")},
        map_fn=lambda companies, today: {"I1": "I1 page", "TSM": "TSM page"},
        views_fn=lambda titles, today: {t: [100] * 53 + [300 if t == "I1 page" else 100] * 7
                                        for t in [*titles, *map(str, range(200))]},
        quotes_fn=lambda tickers, today: {t: SPY if t == "SPY" else _quote() for t in tickers},
        submissions_fn=lambda cik: _sub(sic=f"{cik + 1}000"),
        screen_fn=lambda tickers, config, cfg: [_card(t) for t in tickers],
        news_fn=lambda card, config: NS(status="shown", items=[NS(headline=h, date="2026-12-20", reports=n, url="")
                                               for h, n in news.get(card.ticker, [])]))
    return find(CONFIG, TODAY, set(known), **{**fakes, **over})


def test_find_from_leads_to_ideas(monkeypatch):
    monkeypatch.setattr("shortlist.ideas.leads.rising", lambda v, r, m: {"I1 page": Interest(3, 300)})
    found = _find(headlines={"R1": [("Small news", 1), ("Big news", 9)]})
    assert {i.card.ticker for i in found.ideas} == {"R1", "R2", "I1"} and found.gaps == []
    assert next(i for i in found.ideas if i.card.ticker == "R1").news.headline == "Big news"
    assert all(r["sent"] and r["spy"] == 100.0 and r["price"] == 120.0 for r in found.rows)


def test_find_leaves_out_known_stocks_and_stocks_that_are_being_sold(monkeypatch):
    monkeypatch.setattr("shortlist.ideas.leads.rising", lambda v, r, m: {"I1 page": Interest(3, 300)})
    found = _find(known={"R1"}, headlines={"R2": [("R2 to be acquired by Big Co", 3)]})
    assert [i.card.ticker for i in found.ideas] == ["I1"]
    assert {r["ticker"]: r["sent"] for r in found.rows} == {"I1": True}


def test_the_cooldown_covers_the_other_share_class(monkeypatch):
    monkeypatch.setattr("shortlist.ideas.leads.rising", lambda v, r, m: {})
    companies = {"GOOG": ("Alphabet Inc.", 1), "GOOGL": ("Alphabet Inc.", 1), "BRK.A": ("Berkshire", 2), "R1": ("R1", 3)}
    seen = _find(known={"GOOGL", "BRK-A", "GONE"}, companies_fn=lambda: companies, map_fn=lambda c, t: {},
                 results_fn=lambda today, cfg: {t: Beat("2026-12-15", .1, .1) for t in companies})
    assert [r["ticker"] for r in seen.rows] == ["R1"]


def test_a_shared_article_goes_to_the_most_traded_class_and_never_to_two_companies():
    companies = {"BRK.A": ("Berkshire", 1), "BRK.B": ("Berkshire", 1), "ARCC": ("Ares Capital", 2), "ARES": ("Ares", 3)}
    articles = {"BRK.B": "Berkshire", "BRK.A": "Berkshire", "ARCC": "Ares", "ARES": "Ares"}
    prices = {t: _quote(volume=v) for t, v in (("BRK.A", 1), ("BRK.B", 9), ("ARCC", 1), ("ARES", 1))}
    assert one_ticker(articles, companies, prices) == {"Berkshire": "BRK.B"}


@pytest.mark.parametrize("headline,sale", [
    ("Mars to acquire Kellanova for $36 billion", True), ("Kellanova to be acquired by Mars", True),
    ("Kellanova agrees to $36 billion takeover by Mars", True), ("KKR to take Kellanova private", True),
    ("Kellanova may go private", True), ("Mars completes acquisition of Kellanova", True),
    ("Kellanova to acquire Snack Co", False), ("Kellanova sales rise 5%", False), ("Kellanova buys back shares", False)])
def test_sale_news(headline, sale):
    assert sale_news(headline, "Kellanova") is sale


@pytest.mark.parametrize("name,headline,sale", [
    ("NIKE, Inc.", "Berkshire Hathaway buys Nike stake", False),
    ("NIKE, Inc.", "Fund acquires Nike Inc. shares", False),
    ("Uber Technologies, Inc", "Analyst says buy Uber as deal nears", False),
    ("Uber Technologies, Inc", "Uber takes stake in private startup", False),
    ("CISCO SYSTEMS, INC.", "Splunk to be acquired by Cisco for $28 billion", False),
    ("CISCO SYSTEMS, INC.", "Splunk agrees to takeover by Cisco", False),
    ("Splunk Inc", "Splunk to be acquired by Cisco for $28 billion", True),
    ("Splunk Inc", "Cisco buys Splunk for $28 billion", True),
    ("Splunk Inc", "Cisco to acquire Splunk for $157 a share", True),
    ("Macy's, Inc.", "Company X to acquire Macy's for $5 billion", True),
    ("Macy's, Inc.", "Company X to acquire Macy’s", True),
    ("LOWES COMPANIES INC", "Home Depot in talks to buy Lowe's", True)])
def test_sale_news_knows_the_buyer_and_a_share_purchase(name, headline, sale):
    assert sale_news(headline, name) is sale


def test_a_news_outage_is_told(monkeypatch):
    monkeypatch.setattr("shortlist.ideas.leads.rising", lambda v, r, m: {})
    found = _find(news_fn=lambda card, config: NS(status="unavailable", items=[]))
    assert found.gaps == ["the news about R1", "the news about R2"] and len(found.ideas) == 2


def _fail(*a, **k):
    raise LeadError("down")


def test_one_failed_source_is_a_gap_and_two_are_a_failure(monkeypatch):
    monkeypatch.setattr("shortlist.ideas.leads.rising", lambda v, r, m: {"I1 page": Interest(3, 300)})
    assert "Wikipedia" in _find(map_fn=_fail).gaps[0]
    assert "Wikipedia" in _find(views_fn=_fail).gaps[0]
    found = _find(results_fn=_fail)
    assert "results" in found.gaps[0] and [i.card.ticker for i in found.ideas] == ["I1"]
    with pytest.raises(LeadError):
        _find(results_fn=_fail, map_fn=_fail)
    with pytest.raises(LeadError):
        _find(results_fn=_fail, views_fn=_fail)
    with pytest.raises(LeadError):
        _find(quotes_fn=_fail)
    with pytest.raises(LeadError):
        _find(companies_fn=dict)


def test_missing_sec_data_is_told_and_gives_no_idea(monkeypatch):
    monkeypatch.setattr("shortlist.ideas.leads.rising", lambda v, r, m: {})
    found = _find(screen_fn=lambda tickers, config, cfg: [_card(t, sic=None) for t in tickers])
    assert found.ideas == [] and "SEC numbers of 2 of 2" in found.gaps[0]
    def broken(cik): raise RuntimeError("HTTP 500")
    found = _find(submissions_fn=broken)
    assert found.ideas == [] and "2 companies" in found.gaps[0]


def test_a_missing_market_value_is_told(monkeypatch):
    monkeypatch.setattr("shortlist.ideas.leads.rising", lambda v, r, m: {})
    found = _find(screen_fn=lambda tickers, config, cfg: [_card(t, cap=None) for t in tickers])
    assert found.ideas == [] and found.gaps == ["the market value of 2 of 2 stocks"]


def test_an_sec_outage_stops_the_requests(monkeypatch):
    monkeypatch.setattr("shortlist.ideas.leads.rising", lambda v, r, m: {})
    asked = []
    def broken(cik):
        asked.append(cik)
        raise RuntimeError("timeout")
    many = [f"T{i}" for i in range(20)]
    found = _find(companies_fn=lambda: {t: (t, i) for i, t in enumerate(many)}, map_fn=lambda c, t: {},
                  results_fn=lambda today, cfg: {t: Beat("2026-12-15", .1, .1) for t in many}, submissions_fn=broken)
    assert len(asked) == 3 and "SEC service did not answer" in found.gaps[0]
