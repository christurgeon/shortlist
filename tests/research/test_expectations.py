"""Code-side context of the /deep industry section: consensus, multiples, base rates, FRED."""
import json
import time
from types import SimpleNamespace

import pytest

from shortlist.research import expectations as ex
from shortlist.research.industry import SHOWN, GuidanceRow, IndustrySection

YEAR = {"date": "2027-07-31", "horizon": "fiscal year", "eps_estimate_average": "22.9512",
        "revenue_estimate_average": "23212000000"}
QUARTER = {"date": "2027-01-31", "horizon": "fiscal quarter", "eps_estimate_average": "5.1",
           "revenue_estimate_average": "4940000000"}


def _g(**kw):
    return GuidanceRow(**{"metric": "Total revenue", "kind": "revenue", "period": "FY2027",
                          "period_end": "2027-07-31", "period_type": "year",
                          "current": "8% to 9%", "previous": "", "change": "new", "basis": "",
                          "quote": "", **kw})


def _matched(row, estimates=(YEAR, QUARTER)):
    ex.match_consensus([row], list(estimates))
    return row.consensus


def test_consensus_matches_year_end_and_horizon():
    assert _matched(_g()) == "$23.2B"
    assert _matched(_g(kind="eps_adjusted")) == "$22.95"
    assert _matched(_g(period_end="2027-01-31", period_type="quarter")) == "$4.9B"
    assert _matched(_g(period_end="2027-07-26")) == "$23.2B"
    assert _matched(_g(period_end="2027-01-31")) == ""            # a quarter row for a year
    assert _matched(_g(period_end="2027-06-30")) == ""
    assert _matched(_g(period_end="")) == "" and _matched(_g(period_type="")) == ""
    assert _matched(_g(), [{"date": "bad"}, {}, {**YEAR, "revenue_estimate_average": None}]) == ""


def test_consensus_never_shows_a_gap():
    assert "%" not in _matched(_g())


def test_gaap_eps_gets_no_consensus():
    assert _matched(_g(kind="eps_gaap")) == "" and _matched(_g(kind="other")) == ""


def _quarters(values):
    """Newest first, as the vendor returns them."""
    return [{"period": f"{2026 - i // 4}-{12 - 3 * (i % 4):02d}-28", "v": v}
            for i, v in enumerate(values)]


def _body(forward=None, now=None, pe=(), roic=(), symbol=None):
    return {"symbol": symbol, "metric": {"forwardPE": forward, "peTTM": now},
            "series": {"quarterly": {
                "peTTM": _quarters(pe),
                "roicTTM": _quarters(roic)}}}


def test_multiples_need_three_others():
    bodies = {"INTU": _body(13.93), "A": _body(10), "B": _body(12), "C": _body(20), "D": _body(-3)}
    lines = ex.multiples_lines("INTU", ["A", "B", "C", "D"], bodies.get)
    assert len(lines) == 1 and "13.9x" in lines[0] and "12.0x" in lines[0] and "3 " in lines[0]
    assert ex.multiples_lines("INTU", ["A", "B", "D"], bodies.get) == []
    assert ex.multiples_lines("INTU", ["A", "B", "X"], {**bodies, "X": None}.get) == []


def test_own_history_range():
    body = _body(now=15.18, pe=[20, 18, -4, 30, 25, 40, 22, 21, 19], roic=[0.185] * 4 + [0.10] * 5)
    pe, roic = ex.multiples_lines("INTU", [], {"INTU": body}.get)
    assert "15.2x" in pe and "18.0x to 40.0x" in pe
    assert "18.5%" in roic and "10.0% to 18.5%" in roic
    assert ex.multiples_lines("INTU", [], {"INTU": _body(now=15, pe=[20] * 7)}.get) == []
    # Only the latest 20 quarters count.
    old = _body(now=15, pe=[20] * 20 + [99])
    assert "99" not in ex.multiples_lines("INTU", [], {"INTU": old}.get)[0]


def test_a_body_for_another_symbol_is_ignored():
    """A foreign listing answers under its home symbol."""
    assert ex.usable_body({"symbol": "2330.TW", "metric": {}}, "TSM") is None
    assert ex.usable_body({"symbol": "intu", "metric": {"x": 1}}, "INTU")


TABLE = {"cells": {"4|3": [631, -0.10, 0.07, 0.19], "4|4": [99, 0, 0.1, 0.2],
                   "1|5": [40, 0, 0.1, 0.2]},
         "growth": {"4": [2000, -0.05, 0.12, 0.38], "5": [99, 0, 0.1, 0.2]}, "years": [2009, 2025]}


def test_base_rate_line_for_a_known_class():
    line = ex.base_rate_line(2.15e10, 0.13, "unknown", TABLE)
    for part in ("631", "$10B to $50B", "10% to 20%", "7%", "-10%", "19%",
                 "still reported the next year"):
        assert part in line


def test_base_rate_uses_all_sizes_for_a_thin_class():
    line = ex.base_rate_line(2.15e10, 0.30, None, TABLE)
    assert "2,000" in line and "12%" in line and "$10B" not in line


def test_base_rate_abstains():
    for bucket in ("financials", "insurer", "reit"):
        assert ex.base_rate_line(2.15e10, 0.13, bucket, TABLE) == ""
    assert ex.base_rate_line(5e7, 0.13, None, TABLE) == ""
    assert ex.base_rate_line(5e8, 0.60, None, TABLE) == ""
    assert ex.base_rate_line(2.15e10, 0.13, None, {}) == ""
    assert ex.base_rate_line(None, 0.13, None, TABLE) == ""


def test_committed_table_is_usable():
    t = ex.load_base_rates()
    cells = [*t["cells"].values(), *t["growth"].values()]
    assert len(t["growth"]) == 6
    for n, p10, p50, p90 in cells:
        assert n >= 1 and p10 <= p50 <= p90
    assert 0.04 < t["cells"]["4|3"][2] < 0.10


def test_industry_lines():
    obs = [("2026-10-01", 690.0), ("2026-09-01", 1.0), ("2025-10-01", 600.0), ("2025-09-01", 2.0)]
    lines = ex.industry_lines("1531", lambda sid: obs)
    assert 1 <= len(lines) <= 3
    assert "690" in lines[0] and "2026-10-01" in lines[0] and "+15.0%" in lines[0]
    assert "year before" not in ex.industry_lines("1531", lambda sid: obs[:2])[0]
    assert ex.industry_lines("1531", lambda sid: []) == []


def test_a_rate_changes_in_points():
    line = ex.industry_lines("6021", lambda sid: [("2026-07-01", 1.52), ("2025-07-01", 1.49)])[0]
    assert "1.52%" in line and "+0.03 points" in line


def test_unmapped_sic_gives_no_industry_line():
    def get(sid):
        raise AssertionError("no request expected")
    for sic in ("7372", None, "", "abc"):
        assert ex.industry_lines(sic, get) == []


def _card():
    series = [{"period_end": "2025-07-31", "revenue": 1.88e10},
              {"period_end": "2026-07-31", "revenue": 2.15e10}]
    return SimpleNamespace(ticker="INTU", sic_bucket="unknown",
                           metrics=SimpleNamespace(sic="1531", financial_series=series))


def test_add_context_orders_the_lines_and_sets_consensus(monkeypatch):
    monkeypatch.setattr(ex, "_vendor_bodies", lambda t, c, cfg: {
        "INTU": _body(13.93), "A": _body(10), "B": _body(12), "C": _body(20)})
    monkeypatch.setattr(ex, "_fred", lambda sid: [("2026-10-01", 690.0)])
    s = IndustrySection(SHOWN, guidance=[_g()], companies=["A", "B", "C"], context=["first"])
    ex.add_context(s, _card(), [YEAR], {})
    assert s.guidance[0].consensus == "$23.2B" and s.context[0] == "first"
    text = "\n".join(s.context)
    assert "13.9x" in text and "firm-years" in text and "FRED" in text


def test_add_context_survives_every_source_failing(monkeypatch, capsys):
    def boom(*a, **k):
        raise RuntimeError("https://x/?api_key=SECRET")
    for name in ("_vendor_bodies", "_fred", "match_consensus", "load_base_rates"):
        monkeypatch.setattr(ex, name, boom)
    s = IndustrySection(SHOWN, guidance=[_g()])
    ex.add_context(s, _card(), [YEAR], {})
    ex.add_context(s, None, None, None)
    assert s.context == [] and s.status == SHOWN
    assert "SECRET" not in capsys.readouterr().err


def test_vendor_bodies_use_the_shared_request_budget(monkeypatch):
    import httpx

    from shortlist.research import peers
    taken = []
    monkeypatch.setenv("FINNHUB_API_KEY", "k")
    monkeypatch.setattr(peers._BUCKET, "take", lambda *a: taken.append(1))

    def handler(req):
        t = req.url.params["symbol"]
        return httpx.Response(429 if t == "B" else 200, json=_body(10, symbol=t))

    out = ex._vendor_bodies("INTU", ["A", "B", "BRK-B"], {}, transport=httpx.MockTransport(handler))
    assert len(taken) == 4 and out["A"] and out["B"] is None
    assert out["BRK-B"]["symbol"] == "BRK.B"
    monkeypatch.delenv("FINNHUB_API_KEY")
    assert ex._vendor_bodies("INTU", ["A"], {}) == {}


@pytest.mark.parametrize("payload", ["", "{}", "not json"])
def test_unreadable_base_rate_table_gives_no_line(monkeypatch, tmp_path, payload):
    p = tmp_path / "t.json"
    p.write_text(payload)
    monkeypatch.setattr(ex, "_TABLE_PATH", p)
    assert ex.base_rate_line(2.15e10, 0.13, None, ex.load_base_rates()) == ""
    assert json.dumps(ex.load_base_rates()) == "{}"


def test_a_slow_fred_series_raises_at_the_limit(monkeypatch, release):
    from shortlist.data import macro

    monkeypatch.setenv("FRED_API_KEY", "k")
    monkeypatch.setattr(macro, "_TIMEOUT", 0.2)
    monkeypatch.setattr("httpx.get", lambda url, **kw: release.wait(5))
    start = time.monotonic()
    with pytest.raises(TimeoutError):
        ex._fred("TTLCONS")
    assert time.monotonic() - start < 2


def test_a_fred_http_error_is_redacted_in_the_log(monkeypatch, capsys):
    import httpx

    monkeypatch.setenv("FRED_API_KEY", "SECRETKEY")

    def refuse(url, **kw):
        return httpx.Response(500, request=httpx.Request("GET", url, params=kw["params"]))

    monkeypatch.setattr("httpx.get", refuse)
    for name in ("_vendor_bodies", "match_consensus", "load_base_rates"):
        monkeypatch.setattr(ex, name, lambda *a, **k: {})
    ex.add_context(IndustrySection(SHOWN), _card(), None, {})
    err = capsys.readouterr().err
    assert "industry data failed" in err and "SECRETKEY" not in err and "api_key=<redacted>" in err
