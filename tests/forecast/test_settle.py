"""Settlement: when a forecast is due, how the reported row is matched, and the exclusions."""
import json
import os
import time
from datetime import date, datetime, timezone

from shortlist import alphavantage as av
from shortlist.backtest import earnings_history as eh
from shortlist.forecast import settle, store
from shortlist.forecast.prices import Quotes

MADE = datetime(2027, 2, 20, 20, 45, tzinfo=timezone.utc)


def _forecast(root, t="AAA", key="2027-03", consensus=2.00, price=45.0):
    store.write_new(store.forecast_path(root, t, key), {
        "schema": 1, "target": {"ticker": t, "key": key, "last_key": "2026-12"},
        "forecast": {"eps": 2.1}, "consensus": {"average": consensus},
        "price": {"close": price, "date": "2027-02-19"}, "made_at": MADE.isoformat()})


def _row(end="2027-03-31", reported="2.20", estimated="2.05", when="2027-04-25"):
    return {"fiscalDateEnding": end, "reportedDate": when, "reportedEPS": reported,
            "estimatedEPS": estimated}


class Client:
    def __init__(self, rows=None, status=av.OK):
        self.rows, self.status, self.asked = rows, status, []

    def earnings(self, t):
        self.asked.append(t)
        return av.Result(self.status, self.rows or [], detail="x")


def _prices(close=45.0):
    return lambda t, start, end: Quotes([(date(2027, 2, 19), close)], [])


def _settle(root, cache, today, client, prices=None):
    return settle.settle_once({"forecast": {"output_root": str(root)}}, today=today,
                              now=datetime(today.year, today.month, today.day,
                                           tzinfo=timezone.utc),
                              client=client, prices=prices or _prices(), cache_dir=str(cache))


def _settled(root, t="AAA", key="2027-03"):
    p = store.settlement_path(root, t, key)
    return json.loads(p.read_text()) if p.exists() else None


def test_not_due_until_thirty_days_after_the_quarter(tmp_path):
    _forecast(tmp_path / "f")
    client = Client([_row()])
    rep = _settle(tmp_path / "f", tmp_path / "c", date(2027, 4, 29), client)
    assert client.asked == [] and rep.pending == 1 and _settled(tmp_path / "f") is None


def test_a_reported_row_is_scored(tmp_path):
    _forecast(tmp_path / "f")
    client = Client([_row()])
    rep = _settle(tmp_path / "f", tmp_path / "c", date(2027, 5, 2), client)
    s = _settled(tmp_path / "f")
    assert s["status"] == "scored" and s["reported_eps"] == 2.20 and s["close_at_settlement"] == 45.0
    assert s["scale_flag"] is False and rep.scored == 1 and client.asked == ["AAA"]
    rec = json.loads(store.forecast_path(tmp_path / "f", "AAA", "2027-03").read_text())
    assert "settlement" not in rec


def test_the_shared_cache_is_read_first_and_refreshed_only_when_stale(tmp_path):
    _forecast(tmp_path / "f")
    cache = tmp_path / "c"
    cache.mkdir()
    (cache / "AAA.json").write_text(json.dumps({"quarterlyEarnings": [_row("2026-12-31")]}))
    client = Client([_row()])
    _settle(tmp_path / "f", cache, date(2027, 5, 2), client)
    assert client.asked == [] and _settled(tmp_path / "f") is None
    old = time.time() - 8 * 86400
    os.utime(cache / "AAA.json", (old, old))
    _settle(tmp_path / "f", cache, date(2027, 5, 2), client)
    assert client.asked == ["AAA"] and _settled(tmp_path / "f")["status"] == "scored"
    assert eh.cached_rows("AAA", str(cache))[0]["fiscalDateEnding"] == "2027-03-31"


def test_a_short_lead_is_excluded(tmp_path):
    _forecast(tmp_path / "f")
    _settle(tmp_path / "f", tmp_path / "c", date(2027, 5, 2), Client([_row(when="2027-03-01")]))
    assert _settled(tmp_path / "f")["status"] == "lead"


def test_a_split_is_excluded_and_a_dividend_is_not(tmp_path):
    _forecast(tmp_path / "f", t="AAA")
    _forecast(tmp_path / "f", t="BBB")
    _settle(tmp_path / "f", tmp_path / "c", date(2027, 5, 2), Client([_row()]),
            prices=lambda t, s, e: Quotes([(date(2027, 2, 19), 4.5 if t == "AAA" else 44.6)], []))
    assert _settled(tmp_path / "f", "AAA")["status"] == "split"
    assert _settled(tmp_path / "f", "BBB")["status"] == "scored"


def test_a_large_consensus_move_is_flagged_not_excluded(tmp_path):
    _forecast(tmp_path / "f")
    _settle(tmp_path / "f", tmp_path / "c", date(2027, 5, 2), Client([_row(estimated="3.00")]))
    s = _settled(tmp_path / "f")
    assert s["status"] == "scored" and s["scale_flag"] is True


def test_no_row_after_the_give_up_day_is_missing(tmp_path):
    _forecast(tmp_path / "f")
    _settle(tmp_path / "f", tmp_path / "c", date(2027, 7, 1), Client([_row("2026-12-31")]))
    assert _settled(tmp_path / "f") is None
    _settle(tmp_path / "f", tmp_path / "c", date(2027, 7, 30), Client([_row("2026-12-31")]))
    assert _settled(tmp_path / "f")["status"] == "missing"


def test_a_quota_answer_stops_settlement(tmp_path):
    _forecast(tmp_path / "f", t="AAA")
    _forecast(tmp_path / "f", t="BBB")
    client = Client(status=av.QUOTA)
    rep = _settle(tmp_path / "f", tmp_path / "c", date(2027, 5, 2), client)
    assert client.asked == ["AAA"] and rep.stop and _settled(tmp_path / "f", "BBB") is None


def test_a_price_failure_waits(tmp_path):
    _forecast(tmp_path / "f")

    def boom(*a):
        raise RuntimeError("HTTP 429")
    _settle(tmp_path / "f", tmp_path / "c", date(2027, 5, 2), Client([_row()]), prices=boom)
    assert _settled(tmp_path / "f") is None


def test_a_missing_price_record_is_missing_not_split(tmp_path):
    _forecast(tmp_path / "f", price=None)
    _settle(tmp_path / "f", tmp_path / "c", date(2027, 5, 2), Client([_row()]))
    assert _settled(tmp_path / "f")["status"] == "missing"


def test_the_exhibit_check_is_secondary(tmp_path):
    _forecast(tmp_path / "f", t="AAA")
    _forecast(tmp_path / "f", t="BBB")

    def exhibit(t, key, reported):
        if t == "BBB":
            raise RuntimeError("sec down")
        return "Adjusted diluted EPS of $2.20."
    settle.settle_once({"forecast": {"output_root": str(tmp_path / "f")}}, today=date(2027, 5, 2),
                       now=datetime(2027, 5, 2, tzinfo=timezone.utc), client=Client([_row()]),
                       prices=_prices(), cache_dir=str(tmp_path / "c"), exhibit=exhibit)
    assert _settled(tmp_path / "f", "AAA")["exhibit_match"] is True
    b = _settled(tmp_path / "f", "BBB")
    assert b["status"] == "scored" and b["exhibit_match"] is None


def test_the_exhibit_match_allows_one_cent():
    from shortlist.forecast.settle import _exhibit_match
    row = {"reportedEPS": "2.21", "reportedDate": "2027-04-25"}
    assert _exhibit_match(lambda *a: "Adjusted EPS of $2.20.", "A", "2027-03", row) is True
    assert _exhibit_match(lambda *a: "Adjusted EPS of $2.17.", "A", "2027-03", row) is False


def test_unreadable_files_are_counted(tmp_path):
    _forecast(tmp_path)
    (tmp_path / "AAA" / "2027-06.forecast.json").write_text("{not json")
    assert store.unreadable(tmp_path) == 1
