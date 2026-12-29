"""Pure-function tests for the price-implied growth leaf."""
import math

import pytest

from shortlist.research import reverse_dcf as rd
from shortlist.research.reverse_dcf import format_line, implied_growth

CFG = {"enabled": True, "discount_rate": 0.10, "second_discount_rate": 0.08, "years": 10,
       "terminal_growth": 0.03, "base_years": 3, "run_rate_flag_ratio": 1.5}
FLAT = [100.0, 100.0, 100.0]


@pytest.mark.parametrize("fcf_yield, growth", [(0.02, 19.5), (0.03, 14.0), (0.05, 7.2), (0.07, 2.6)])
def test_the_rates_of_the_pre_registration_table(fcf_yield, growth):
    ig = implied_growth(FLAT, 100.0 / fcf_yield, CFG)
    assert round(ig.rate * 100, 1) == growth


def test_present_value_matches_the_cash_flows_one_by_one():
    flows = [100 * 1.07 ** t / 1.1 ** t for t in range(1, 11)]
    terminal = 100 * 1.07 ** 10 * 1.03 / 0.07 / 1.1 ** 10
    assert math.isclose(rd.present_value(100, 0.07, 0.10, 10, 0.03), sum(flows) + terminal)


def test_growth_at_the_terminal_rate_is_the_one_stage_value():
    assert math.isclose(rd.present_value(100, 0.03, 0.10, 10, 0.03), 103 / 0.07)


def test_present_value_refuses_a_discount_rate_at_the_terminal_growth():
    with pytest.raises(ValueError):
        rd.present_value(100, 0.05, 0.03, 10, 0.03)


def test_the_solved_rate_gives_back_the_market_cap():
    ig = implied_growth(FLAT, 3000.0, CFG)
    assert math.isclose(rd.present_value(100, ig.rate, 0.10, 10, 0.03), 3000.0, rel_tol=1e-9)
    assert math.isclose(rd.present_value(100, ig.second_rate, 0.08, 10, 0.03), 3000.0, rel_tol=1e-9)


def test_a_higher_price_or_return_needs_more_growth():
    rates = [implied_growth(FLAT, cap, CFG).rate for cap in (500, 1500, 3000, 9000)]
    assert rates == sorted(rates) and len(set(rates)) == 4
    ig = implied_growth(FLAT, 3000.0, CFG)
    assert ig.second_rate < ig.rate


def test_the_upper_range_limit_prints_no_rate():
    ig = implied_growth(FLAT, 1e9, CFG)
    assert ig.rate == math.inf
    line = format_line(ig)
    assert "FCF growth of over 100% a year" in line and "inf" not in line


def test_the_lower_range_limit_prints_no_rate():
    ig = implied_growth(FLAT, 10.0, CFG)
    assert ig.rate == -math.inf
    line = format_line(ig)
    assert "FCF growth of below -50% a year" in line and "inf" not in line


def test_the_range_limits_themselves_are_solved():
    for g in (rd.MIN_GROWTH, rd.MAX_GROWTH):
        cap = rd.present_value(100, g, 0.10, 10, 0.03)
        assert math.isclose(rd.solve_growth(100, cap, 0.10, 10, 0.03), g, abs_tol=1e-6)


def test_the_base_is_the_median_of_the_last_positive_years():
    ig = implied_growth([100.0, 100.0, 10.0, 9000.0], 2000.0, CFG)
    assert ig.base.amount == 100.0 and ig.base.n_years == 3
    ig = implied_growth([-50.0, 0.0, 80.0], 2000.0, CFG)
    assert ig.base.n_years == 1 and ig.base.amount == 80.0 and ig.base.latest == -50.0
    assert "median of 1 positive year, " in format_line(ig)


def test_a_latest_fcf_above_the_ratio_adds_its_own_rates():
    ig = implied_growth([300.0, 100.0, 100.0, 100.0], 5000.0, CFG)
    assert ig.base.above_base and ig.base.run_rate == 300.0
    assert ig.latest_rate == implied_growth([300.0], 5000.0, CFG).rate < ig.rate
    assert "On the latest FCF, the price needs" in format_line(ig)


def test_the_ratio_is_a_strict_limit():
    ig = implied_growth([150.0, 100.0, 100.0], 2000.0, CFG)
    assert not ig.base.above_base and ig.latest_rate is None and ig.base.run_rate == 100.0
    assert "latest FCF" not in format_line(ig)
    assert implied_growth([150.1, 100.0, 100.0], 2000.0, CFG).base.above_base


def test_a_latest_fcf_far_below_the_median_adds_its_own_rates():
    ig = implied_growth([50.0, 100.0, 100.0], 2000.0, CFG)
    assert ig.base.below_base and not ig.base.above_base and ig.base.run_rate == 50.0
    assert ig.latest_rate == implied_growth([50.0], 2000.0, CFG).rate > ig.rate
    assert "is well below that base. On the latest FCF, the price needs" in format_line(ig)
    at_limit = implied_growth([100.0, 150.0, 150.0], 2000.0, CFG)
    assert not at_limit.base.below_base and at_limit.latest_rate is None
    assert at_limit.base.run_rate == 150.0


def test_an_amount_under_a_million_does_not_print_as_zero():
    assert (rd.money_m(-1e4), rd.money_m(4e5), rd.money_m(922e6)) == ("$-0.01M", "$0.40M", "$922M")


@pytest.mark.parametrize("latest", [0.0, -50e6])
def test_a_latest_fcf_that_is_not_positive_has_no_rate_and_no_run_rate(latest):
    ig = implied_growth([latest, 100e6, 100e6], 2000e6, CFG)
    assert ig.latest_rate is None and ig.latest_second_rate is None and ig.base.run_rate is None
    assert "is not positive, so FCF must first recover to that base." in format_line(ig)


def test_abstains_on_degenerate_inputs():
    nan, inf = float("nan"), float("inf")
    for series in ([-1.0, -2.0, 0.0], [], None, [inf, nan]):
        assert implied_growth(series, 2000.0, CFG) is None
    for cap in (None, 0.0, -5.0, inf, nan):
        assert implied_growth([100.0], cap, CFG) is None
    assert implied_growth([100.0], 2000.0, {**CFG, "enabled": False}) is None
    assert implied_growth([100.0], 2000.0, None) is None


def test_nonfinite_fcf_cells_are_filtered_not_fatal():
    assert implied_growth([float("nan"), 100.0, 100.0], 2000.0, CFG).base.amount == 100.0


@pytest.mark.parametrize("bad", [{"discount_rate": 0.03}, {"discount_rate": 0.02}, {"years": 0},
                                 {"discount_rate": "x"}, {"terminal_growth": None}])
def test_unusable_terms_abstain_and_say_so(bad, capsys):
    assert implied_growth(FLAT, 2000.0, {**CFG, **bad}) is None
    assert "terminal_growth" in capsys.readouterr().err


def test_an_unusable_second_rate_costs_only_the_second_rate(capsys):
    ig = implied_growth(FLAT, 2000.0, {**CFG, "second_discount_rate": 0.03})
    assert ig.rate is not None and ig.second_rate is None
    assert "8%" not in format_line(ig)
    assert "second_discount_rate" in capsys.readouterr().err


def test_the_shipped_config_is_usable():
    from pathlib import Path

    import yaml
    cfg = yaml.safe_load((Path(__file__).parents[2] / "config.yaml").read_text())
    assert rd.terms(cfg["research"]["reverse_dcf"]) == rd.Terms(0.10, 0.08, 10, 0.03)


def test_line_text_with_and_without_a_base_rate():
    ig = implied_growth([30e6] * 3, 1e9, CFG)
    line = format_line(ig, "Base rate: X.")
    assert line.startswith("Price-implied FCF growth:")
    assert ("needs FCF growth of 14.0% a year for 10 years, then 3% a year, for a yearly return "
            "of 10%. For a yearly return of 8%, it needs 9.1% a year." in line)
    assert "$30M" in line
    assert "Base rate: X. It is revenue growth for one year" in line
    assert "survivors only" in line and "optimistic" in line and "perpetual" not in line
    assert "No base rate is available" in format_line(ig)


def test_rate_text_never_shows_a_negative_zero():
    assert rd.rate_text(-0.0001) == "0.0%"
    assert rd.rate_text(-0.001, decimals=0, sign=True) == "0%"
    assert rd.rate_text(0.14, decimals=0, sign=True) == "+14%"


SNDK = [11494e6, -120e6, -475e6]


def test_a_loss_year_makes_the_base_the_mean_and_never_the_latest_peak():
    ig = implied_growth(SNDK, 99392e6, CFG, ["FY2026", "FY2025", "FY2024"])
    assert ig.base.amount == ig.base.run_rate == pytest.approx(3633e6)
    assert ig.base.losses == 2 and not ig.base.use_latest and ig.latest_rate is None
    assert round(ig.rate * 100, 1) == 11.4
    line = format_line(ig)
    assert ("FCF base: mean of the last 3 years (FY2026, FY2025, FY2024), $3,633M, because 2 of them "
            "had no positive FCF.") in line
    assert "The latest FCF, $11,494M, is only one of these years" in line
    assert "On the latest FCF" not in line


@pytest.mark.parametrize("series, amount, losses", [
    ([100.0, 90.0, 80.0, -500.0], 90.0, 0),          # the loss is older than the window
    ([300.0, None, -60.0, 90.0], 110.0, 1),          # a missing year does not use a place
    ([60.0, -30.0], 15.0, 1),
    ([90.0, 0.0, 30.0], 40.0, 1),
    ([-50.0, 100.0, 120.0], 110.0, 0),               # a latest loss keeps its own rule
])
def test_which_years_make_the_base(series, amount, losses):
    base = rd.fcf_base(series, CFG)
    assert (base.amount, base.losses) == (pytest.approx(amount), losses)


def test_a_mean_that_is_not_positive_has_no_rate():
    assert implied_growth([50.0, -100.0, 20.0], 2000.0, CFG) is None
    assert rd.fcf_base([50.0, -100.0, 20.0], CFG).run_rate is None


def test_the_line_names_the_median_year_only_when_one_year_is_the_median():
    years = ["FY2025", "FY2024", "FY2023"]
    assert "median of 3 positive years, $110M, which is FY2024." in format_line(
        implied_growth([100e6, 110e6, 120e6], 2000e6, CFG, years))
    assert "which is" not in format_line(implied_growth([100e6, 110e6], 2000e6, CFG, years))
    assert "which is" not in format_line(implied_growth([100e6, 110e6, 120e6], 2000e6, CFG))
