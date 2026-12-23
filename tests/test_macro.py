from __future__ import annotations

import pytest

import shortlist.data.macro as macro_mod
from shortlist.data.macro import classify_regime, fetch_macro

RISK_OFF = {"hy_oas": 5.0, "t10y2y": 0.0, "vix": 25.0}
RISK_ON = {"hy_oas": 3.5, "vix": 18.0}
CFG = {"macro": {
    "enabled": True,
    "series": {"dgs10": "DGS10", "t10y2y": "T10Y2Y", "hy_oas": "BAMLH0A0HYM2",
               "vix": "VIXCLS", "fedfunds": "FEDFUNDS"},
    "risk_off": RISK_OFF, "risk_on": RISK_ON}}

# Series update on different cadences; the newest date is neither the first nor the last.
OBSERVATIONS = {"DGS10": ("2026-06-01", 4.45), "T10Y2Y": ("2026-06-03", -0.2),
                "BAMLH0A0HYM2": ("2026-06-12", 5.4), "VIXCLS": ("2026-06-05", 16.0),
                "FEDFUNDS": ("2026-05-30", 3.64)}


@pytest.mark.parametrize("hy_oas, t10y2y, vix, regime", [
    (5.4, 1.0, 16.0, "risk-off"),       # credit spread
    (3.0, -0.2, 16.0, "risk-off"),      # inverted curve
    (2.7, 0.5, 15.0, "risk-on"),
    (4.0, 0.3, 20.0, "neutral"),
    (None, None, None, "neutral"),      # no data cannot trip a condition
])
def test_classify_regime(hy_oas, t10y2y, vix, regime):
    vals = {"hy_oas": hy_oas, "t10y2y": t10y2y, "vix": vix}
    assert classify_regime(vals, RISK_OFF, RISK_ON) == (regime, regime == "risk-off")


@pytest.fixture
def fetched(monkeypatch, tmp_path):
    """The series ids requested, with FRED, its key and its cache replaced."""
    calls = []

    def fake_fetch(series_id, api_key):
        calls.append(series_id)
        return OBSERVATIONS[series_id]

    monkeypatch.setattr(macro_mod, "_fetch_series", fake_fetch)
    monkeypatch.setattr(macro_mod, "_CACHE_DIR", tmp_path)
    monkeypatch.setenv("FRED_API_KEY", "testkey")
    return calls


def test_fetch_macro_disabled_returns_none(fetched):
    assert fetch_macro({"macro": {"enabled": False}}) is None
    assert fetched == []


def test_fetch_macro_builds_the_context_as_of_the_newest_observation(fetched):
    c = fetch_macro(CFG)
    assert (c.dgs10, c.t10y2y, c.hy_oas, c.vix, c.fedfunds) == (4.45, -0.2, 5.4, 16.0, 3.64)
    assert (c.regime, c.risk_off, c.as_of) == ("risk-off", True, "2026-06-12")


def test_fetch_macro_day_cache_avoids_second_pull(fetched):
    first = fetch_macro(CFG)
    assert len(fetched) == 5
    assert fetch_macro(CFG) == first
    assert len(fetched) == 5


def test_fetch_macro_never_raises_and_redacts_the_key(fetched, monkeypatch, capsys):
    def boom(series_id, api_key):
        raise RuntimeError("network down ?apikey=SECRET")
    monkeypatch.setattr(macro_mod, "_fetch_series", boom)
    assert fetch_macro(CFG) is None
    err = capsys.readouterr().err
    assert "SECRET" not in err and "<redacted>" in err


def test_fetch_macro_no_key_returns_none(fetched, monkeypatch, capsys):
    monkeypatch.delenv("FRED_API_KEY", raising=False)
    assert fetch_macro(CFG) is None
    # stdout must stay clean for `shortlist --json`.
    out = capsys.readouterr()
    assert out.out == "" and "FRED_API_KEY not set" in out.err


def test_a_series_is_requested_newest_first(monkeypatch):
    """`_fetch_series` takes the first real row, so an ascending order gives an old value."""
    import httpx

    seen = []

    def get(url, params=None, timeout=None):
        seen.append(params)
        return httpx.Response(200, request=httpx.Request("GET", url), json={"observations": [
            {"date": "2026-08-11", "value": "."}, {"date": "2026-08-10", "value": "3.1"}]})

    monkeypatch.setattr("httpx.get", get)
    assert macro_mod._fetch_series("VIXCLS", "k") == ("2026-08-10", 3.1)
    assert seen[0]["sort_order"] == "desc"
