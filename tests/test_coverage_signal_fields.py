"""The fields that `TickerSnapshot.coverage()` and `missing()` count."""
from dataclasses import fields, replace

from shortlist.data.models import (
    _AUX_DEFAULTS, _DEFAULTS, _NON_SIGNAL_FIELDS, KEY_OBJECTS, Analyst, Fundamentals, Insider,
    Price, Profile, Statements, TickerSnapshot, _signal_fields,
)

# A change here moves the coverage of every stored snapshot, and with it the GATED / THIN /
# CAPTURED class in accumulate.py. Put a derived or display-only field in _NON_SIGNAL_FIELDS.
SIGNAL_FIELDS = {
    "profile": ["name", "sector", "industry", "sic", "exchange", "currency", "country",
                "market_cap", "beta", "description"],
    "fundamentals": ["pe_ttm", "pe_median_5y", "peg", "roe", "roic", "roic_5y_avg",
                     "gross_margin", "net_margin", "operating_margin", "debt_to_equity",
                     "interest_coverage", "current_ratio", "fcf_yield"],
    "statements": ["fiscal_years", "revenue", "gross_profit", "net_income",
                   "operating_cash_flow", "free_cash_flow", "total_debt", "total_equity"],
    "analyst": ["buy", "hold", "sell", "target_median", "target_high", "target_low",
                "consensus"],
    "insider": ["net_value_6m", "buy_count", "sell_count", "sentiment_mspr"],
    "price": ["price", "ma50", "ma200", "year_high", "year_low", "ret_1m", "ret_3m", "ret_6m",
              "ret_12m", "rel_strength_6m", "realized_vol", "max_drawdown",
              "residual_momentum"],
}


def test_the_signal_fields_are_exactly_these():
    assert {n: [f.name for f in _signal_fields(_DEFAULTS[n])] for n in KEY_OBJECTS} \
        == SIGNAL_FIELDS


def test_only_signal_fields_move_coverage():
    n_signals = sum(map(len, SIGNAL_FIELDS.values()))
    # `profile` alone: the five absent sections still count in the denominator.
    assert TickerSnapshot(ticker="X", profile=Profile(name="x")).coverage() \
        == round(1 / n_signals, 3)

    base = TickerSnapshot(ticker="X", profile=Profile(name="x"),
                          fundamentals=Fundamentals(roe=0.2), statements=Statements(revenue=[1.0]),
                          analyst=Analyst(buy=1), insider=Insider(buy_count=1),
                          price=Price(price=1.0))
    assert base.coverage() == round(6 / n_signals, 3)
    filled = replace(base, **{name: cls() for name, cls in _AUX_DEFAULTS.items()})
    for name in KEY_OBJECTS:
        section = getattr(base, name)
        extra = {f.name: [1.0] for f in fields(section) if f.name in _NON_SIGNAL_FIELDS}
        setattr(filled, name, replace(section, **extra))
    filled.short_interest.short_shares = 1.0
    filled.social.mentions = 300
    filled.events.activist_13d = True
    assert filled.coverage() == base.coverage()
    assert filled.missing() == base.missing()
