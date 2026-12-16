from shortlist.providers._xbrl_facts import XbrlPanel, panel_to_metrics


def test_panel_to_metrics_net_debt_to_ebitda():
    p = XbrlPanel(
        revenue={"2024-12-31": 1000.0},
        net_income={"2024-12-31": 100.0},
        operating_income={"2024-12-31": 200.0},
        dep_amort={"2024-12-31": 50.0},
        total_debt={"2024-12-31": 500.0},
        cash={"2024-12-31": 120.0},
    )
    m = panel_to_metrics(p, ticker="X", sic=None, price=None, price_at=lambda d: None)
    assert m.revenue == 1000.0
    assert m.ebitda == 250.0
    assert m.cash_and_equivalents == 120.0
    assert m.net_debt_to_ebitda == (500.0 - 120.0) / 250.0


def test_panel_to_metrics_net_debt_to_ebitda_abstains_on_negative_ebitda():
    # EBITDA = operating_income + D&A = -490 < 0: the ratio's sign flips and a
    # leveraged money-loser would read as net cash (the inverted backtest leverage
    # axis would score it at the TOP). Abstain instead — mirrors the bridge.
    p = XbrlPanel(
        revenue={"2025-12-31": 1000.0},
        operating_income={"2025-12-31": -500.0},
        dep_amort={"2025-12-31": 10.0},
        total_debt={"2025-12-31": 500.0},
        cash={"2025-12-31": 120.0},
    )
    m = panel_to_metrics(p, ticker="Z", sic=None, price=None, price_at=lambda d: None)
    assert m.ebitda == -490.0
    assert m.net_debt_to_ebitda is None


def test_panel_to_metrics_net_cash_stays_signed_with_positive_ebitda():
    # Genuine net cash (cash > debt, EBITDA > 0) must KEEP its negative sign —
    # the guard is on the denominator only, never a clamp on the ratio.
    p = XbrlPanel(
        revenue={"2025-12-31": 1000.0},
        operating_income={"2025-12-31": 200.0},
        dep_amort={"2025-12-31": 50.0},
        total_debt={"2025-12-31": 100.0},
        cash={"2025-12-31": 400.0},
    )
    m = panel_to_metrics(p, ticker="N", sic=None, price=None, price_at=lambda d: None)
    assert m.net_debt_to_ebitda == (100.0 - 400.0) / 250.0


# --- price basis: a per-share fact is on the share basis of its filing date ---------

from datetime import date as _date


def _ratio(splits):
    def r(a, b):
        if a > b:
            return 1.0 / r(b, a)
        out = 1.0
        for ex, k in splits:
            if a < ex <= b:
                out *= k
        return out
    return r


def test_panel_to_metrics_restates_price_onto_each_facts_share_basis():
    # 10-for-1 split, ex 2024-06-10. Both EPS values come from a filing before the split.
    split = _ratio([(_date(2024, 6, 10), 10.0)])
    p = XbrlPanel(revenue={"2024-01-28": 1.0},
                  diluted_eps={"2024-01-28": 12.0, "2023-01-29": 1.2},
                  eps_filed={"2024-01-28": _date(2024, 2, 21), "2023-01-29": _date(2024, 2, 21)},
                  shares=2.5e9, shares_end=_date(2024, 2, 16), as_of=_date(2024, 9, 30))
    nominal = {_date(2024, 1, 28): 600.0, _date(2023, 1, 29): 200.0}
    m = panel_to_metrics(p, ticker="NVDA", sic=None, price=120.0,
                         price_at=lambda d: nominal.get(d), split_ratio=split)
    assert m.price == 120.0                              # the nominal close at as_of
    assert m.pe_ttm == 120.0 * 10 / 12.0                 # price restated to the filing basis
    assert m.market_cap == 120.0 * 10 * 2.5e9            # shares counted before the split
    # Historical P/Es: both years share the pre-split filing basis; no split between.
    assert m.pe_median_5y == (600.0 / 12.0 + 200.0 / 1.2) / 2


def test_panel_to_metrics_restates_a_pre_split_price_onto_a_restated_eps():
    # FY2023 EPS was restated to the post-split basis by a filing after the ex-date.
    split = _ratio([(_date(2024, 6, 10), 10.0)])
    p = XbrlPanel(revenue={"2025-01-26": 1.0},
                  diluted_eps={"2025-01-26": 2.94, "2024-01-28": 1.19},
                  eps_filed={"2025-01-26": _date(2025, 2, 26), "2024-01-28": _date(2025, 2, 26)},
                  shares=24.5e9, shares_end=_date(2025, 2, 21), as_of=_date(2025, 3, 31))
    nominal = {_date(2025, 1, 26): 142.6, _date(2024, 1, 28): 610.0}
    m = panel_to_metrics(p, ticker="NVDA", sic=None, price=108.4,
                         price_at=lambda d: nominal.get(d), split_ratio=split)
    assert m.pe_ttm == 108.4 / 2.94
    assert m.market_cap == 108.4 * 24.5e9
    assert m.pe_median_5y == (142.6 / 2.94 + 610.0 / 10 / 1.19) / 2


def test_extract_panel_records_eps_filing_dates_and_the_shares_date():
    from shortlist.providers._xbrl_facts import extract_panel

    def fact(end, filed, val, start=None):
        f = {"end": end, "filed": filed, "val": val, "form": "10-K"}
        if start:
            f["start"] = start
        return f

    cf = {"facts": {
        "us-gaap": {"EarningsPerShareDiluted": {"units": {"USD/shares": [
            fact("2023-12-31", "2024-02-20", 10.0, "2023-01-01"),
            fact("2023-12-31", "2025-02-20", 2.5, "2023-01-01"),   # restated after a split
        ]}}},
        "dei": {"EntityCommonStockSharesOutstanding": {"units": {"shares": [
            fact("2024-02-15", "2024-02-20", 1e9)]}}}}}
    early = extract_panel(cf, _date(2024, 6, 1))
    assert early.diluted_eps == {"2023-12-31": 10.0}
    assert early.eps_filed == {"2023-12-31": _date(2024, 2, 20)}
    assert early.shares_end == _date(2024, 2, 15)
    assert early.as_of == _date(2024, 6, 1)
    late = extract_panel(cf, _date(2025, 6, 1))
    assert late.eps_filed == {"2023-12-31": _date(2025, 2, 20)}
