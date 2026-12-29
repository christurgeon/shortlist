from datetime import date, timedelta

import pytest
from shortlist.ideas import leads, settings
from shortlist.ideas.leads import Beat, Interest, LeadError, Quote

TODAY = date(2026, 12, 28)


def _row(symbol="AAA", day="2026-12-15", eps=1.1, eps_est=1.0, sales=103e6, sales_est=100e6):
    return {"symbol": symbol, "date": day, "epsActual": eps, "epsEstimate": eps_est,
            "revenueActual": sales, "revenueEstimate": sales_est}


def test_a_beat_needs_both_profit_and_sales():
    rows = [_row(), _row("EPS", sales=99e6), _row("SALES", eps=0.9), _row("CLOSE", eps=1.01)]
    assert set(leads.beats(rows, 0.05, 0.01)) == {"AAA"}


@pytest.mark.parametrize("bad", [{"eps_est": 0}, {"eps_est": -1.0}, {"eps_est": None}, {"sales_est": 0},
                                 {"sales": None}, {"sales": 3e6, "sales_est": 2e6}, {"eps": float("nan")}])
def test_a_surprise_without_a_usable_base_is_no_beat(bad):
    assert leads.beats([_row(**bad)], 0.05, 0.01) == {}


def test_only_the_newest_report_counts():
    old_beat, new_miss = _row(day="2026-12-01"), _row(day="2026-12-20", eps=0.5)
    assert leads.beats([new_miss, old_beat], 0.05, 0.01) == {}


def test_an_empty_results_calendar_is_a_failure_and_not_a_quiet_week(monkeypatch):
    monkeypatch.setenv("FINNHUB_API_KEY", "k")
    asked = []
    def get(url, params, headers):
        asked.append((params["from"], params["to"]))
        return {"earningsCalendar": []}
    with pytest.raises(LeadError):
        leads.results(TODAY, settings({}), get=get)
    assert asked[0][0] == "2026-12-07" and asked[-1][1] == "2026-12-28"
    assert all(date.fromisoformat(b) + timedelta(1) == date.fromisoformat(a)
               for (_, b), (a, _) in zip(asked, asked[1:], strict=False))


@pytest.mark.parametrize("a,b,same", [
    ("CROCS, INC.", "Crocs", True), ("Topgolf Callaway Brands Corp.", "Callaway Golf Company", True),
    ("CenterPoint Energy Inc", "Union Pacific Railroad", False), ("SENTINELONE, INC.", "Sprint Corporation", False),
    ("First Energy Corp", "First National Bank", False), ("McDonald's Corp", "McDonald’s", True)])
def test_same_company(a, b, same):
    assert leads.same_company(a, b) is same


def _pairs(rows):
    filler = [(f"X{i}", f"Name{i}") for i in range(120)]
    return {"results": {"bindings": [{"ticker": {"value": t}, "title": {"value": n}} for t, n in rows + filler]}}


def test_article_map_drops_old_owners_and_unclear_tickers(tmp_path):
    body = _pairs([("CNP", "Union Pacific Railroad"), ("CNP", "CenterPoint Energy"), ("BRK-B", "Berkshire Hathaway"),
                   ("TPH", "Tri Pointe Homes"), ("TPH", "Tri Pointe Group"), ("GONE", "Gone Inc")])
    companies = {"CNP": "CenterPoint Energy Inc", "BRK.B": "BERKSHIRE HATHAWAY INC", "TPH": "Tri Pointe Homes, Inc."}
    calls = []
    def get(*a):
        calls.append(a)
        return body
    want = {"CNP": "CenterPoint Energy", "BRK.B": "Berkshire Hathaway"}
    assert leads.article_map(companies, TODAY, get=get, cache=tmp_path) == want
    assert leads.article_map(companies, TODAY + timedelta(29), get=get, cache=tmp_path) == want and len(calls) == 1
    leads.article_map(companies, TODAY + timedelta(31), get=get, cache=tmp_path)
    assert len(calls) == 2


def test_page_views_follow_redirects_and_pages_and_are_saved_for_the_day(tmp_path):
    bodies = [
        {"query": {"normalized": [{"from": "crocs", "to": "Crocs"}], "redirects": [{"from": "Crocs", "to": "Crocs (shoe)"}],
                   "pages": [{"title": "Crocs (shoe)"}, {"title": "Nike", "pageviews": {"2026-12-02": 4, "2026-12-01": 3,
                                                                                      "2026-12-03": None}}]},
         "continue": {"pvipcontinue": "x"}},
        {"query": {"normalized": [{"from": "crocs", "to": "Crocs"}], "redirects": [{"from": "Crocs", "to": "Crocs (shoe)"}],
                   "pages": [{"title": "Crocs (shoe)", "pageviews": {"2026-12-01": 9}}, {"title": "Nike"}]}}]
    seen = []
    def get(url, params):
        seen.append(params)
        return bodies[len(seen) - 1]
    views = leads.page_views(["crocs", "Nike"], TODAY, get=get, sleep=lambda s: None, cache=tmp_path)
    assert views == {"crocs": [9], "Nike": [3, 4]} and seen[1]["pvipcontinue"] == "x"
    assert leads.page_views(["Nike"], TODAY, get=None, sleep=None, cache=tmp_path) == {"Nike": [3, 4]}


def _views(last, base=100, n=53):
    return [base] * n + last


def test_interest_removes_the_change_that_all_companies_had():
    quiet = {f"c{i}": _views([50] * 7) for i in range(120)}         # a holiday week
    found = leads.rising({**quiet, "Up": _views([120] * 7), "OneDay": _views([50] * 6 + [9000]),
                          "Small": _views([90] * 7, base=9), "New": [100] * 10}, 1.5, 50)
    assert found == {"Up": Interest(2.4, 120)}


def test_a_page_below_its_usual_number_never_counts():
    quiet = {f"c{i}": _views([50] * 7) for i in range(120)}
    assert leads.rising({**quiet, "Flat": _views([100] * 7)}, 1.5, 50) == {}


def test_interest_without_enough_companies_is_a_failure():
    with pytest.raises(LeadError):
        leads.rising({"Up": _views([300] * 7)}, 1.5, 50)


class _Api:
    def __init__(self): self.asked = []
    def bars(self, symbols, **kw):
        self.asked.append((symbols, kw))
        return {s: [{"t": "2026-12-23T05:00:00Z", "c": 10.0, "v": 100}, {"t": "2026-12-24T05:00:00Z", "c": 12.0, "v": 200}]
                for s in symbols if s != "NONE"}


def test_quotes_leave_out_symbols_that_would_refuse_the_request():
    api = _Api()
    got = leads.quotes({"AAA", "BRK.B", "BRK-B", "IOC)", "NONE"}, TODAY, api=api)
    assert api.asked[0][0] == ["AAA", "BRK.B", "NONE"] and api.asked[0][1]["end"] == "2026-12-27T23:00:00Z"
    assert set(got) == {"AAA", "BRK.B"} and got["AAA"].price == 12.0 and got["AAA"].dollar_volume == 1700


def test_the_change_starts_at_the_last_close_before_the_results():
    q = Quote(12.0, 1.0, [("2026-12-10", 8.0), ("2026-12-11", 10.0), ("2026-12-14", 12.0)])
    def change(day, after_close): return q.change_since(Beat(day, .1, .1, after_close))
    assert change("2026-12-14", False) == pytest.approx(0.2)
    assert change("2026-12-11", True) == pytest.approx(0.2) and change("2026-12-12", True) == pytest.approx(0.2)
    assert change("2026-12-14", True) is None           # no trade since the results
    assert change("2026-12-10", False) is None          # no close before them


@pytest.mark.parametrize("hour,after", [("bmo", False), ("amc", True), ("", True), (None, True)])
def test_results_without_a_time_count_from_the_later_close(hour, after):
    assert leads.beats([{**_row(), "hour": hour}], 0.05, 0.01)["AAA"].after_close is after


def test_an_http_error_never_shows_the_key(monkeypatch):
    class R:
        status_code, headers, text = 401, {}, "SECRET"
    monkeypatch.setattr(leads.httpx, "get", lambda *a, **k: R())
    with pytest.raises(LeadError) as e:
        leads.get_json("https://finnhub.io/api", {}, {"X-Finnhub-Token": "SECRET"})
    assert "SECRET" not in str(e.value) and "401" in str(e.value)


@pytest.mark.parametrize("contact,agent,gap", [
    ("https://example.org/bot", "stock-idea-bot/1.0 (https://example.org/bot)", 0.5),
    ("me@example.org", "stock-idea-bot/1.0 (me@example.org)", 0.5),
    ("", None, 6.5), ("not a contact", None, 6.5), ("https://x.test/\r\nX: 1", None, 6.5)])
def test_a_contact_allows_more_wikipedia_requests(monkeypatch, tmp_path, contact, agent, gap):
    seen, waits = [], []
    def get(url, params, headers=None):
        seen.append((headers or {}).get("User-Agent"))
        return {"query": {"pages": []}}
    monkeypatch.setattr(leads, "get_json", get)
    monkeypatch.setenv("WIKIMEDIA_CONTACT", contact)
    leads.page_views(["Nike"], TODAY, sleep=waits.append, cache=tmp_path)
    assert seen == [agent] and waits == [gap]
