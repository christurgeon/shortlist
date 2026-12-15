"""The price-blind input: what the redaction removes and keeps, and the price facts the
code (never the model) reads."""
from datetime import date, datetime, timedelta, timezone

import pytest

from shortlist.forecast import inputs
from shortlist.forecast.prices import band_for, close_on, last_close_before, parse
from shortlist.forecast.target import Filing, Target

BAND = (20.0, 100.0)        # a stock that traded between $40 and $50


def _kept(text):
    return inputs.redact(text, BAND)[0]


def test_a_buyback_price_inside_the_band_is_removed():
    text = "Revenue grew 8%. We bought shares at an average of $41.20 per share. Margin rose."
    clean, removed = inputs.redact(text, BAND)
    assert "41.20" not in clean and "Revenue grew 8%." in clean and "Margin rose." in clean
    assert removed == ["We bought shares at an average of $41.20 per share."]


def test_a_repurchase_count_with_a_dollar_total_is_removed_at_any_price():
    assert "3.1 million" not in _kept("We repurchased 3.1 million shares for $1.2 billion.")


def test_scaled_figures_and_eps_are_kept():
    text = ("Capital spending was $45 million. Diluted EPS was $2.31 per share. "
            "We expect $2.10 to $2.20 per diluted share.")
    assert _kept(text) == text


def test_an_eps_figure_inside_the_band_is_kept():
    text = "Diluted earnings per share were $45.10 for the quarter."
    assert _kept(text) == text


def test_a_guidance_sentence_that_names_repurchases_is_kept():
    text = "We expect EPS of $2.10 to $2.20, assuming $1 billion of repurchases."
    assert _kept(text) == text


def test_table_rows_are_judged_one_line_at_a_time():
    text = "| Period | Shares | Average price |\n| Oct | 1,200 | $44.10 |\n| Total | 1,200 | |"
    clean, removed = inputs.redact(text, BAND)
    assert "44.10" not in clean and "| Total | 1,200 | |" in clean and len(removed) == 2


def test_market_value_words_remove_a_sentence_without_a_figure_in_the_band():
    assert _kept("The aggregate market value held by non-affiliates was $2.9 trillion.") == ""


def _chart(rows, splits=()):
    ts = [int(datetime(d.year, d.month, d.day, 14, 30, tzinfo=timezone.utc).timestamp())
          for d, _ in rows]
    ev = {str(int(datetime(d.year, d.month, d.day, 14, 30, tzinfo=timezone.utc).timestamp())):
          {"numerator": 10, "denominator": 1} for d in splits}
    return {"chart": {"result": [{"timestamp": ts, "events": {"splits": ev} if ev else {},
                                  "indicators": {"quote": [{"close": [c for _, c in rows]}]}}]}}


def _days(n, end=date(2027, 2, 10), price=45.0):
    return [(end - timedelta(days=i), price + (i % 5)) for i in range(n, 0, -1)] + [(end, 99.0)]


def test_the_price_is_the_last_close_before_the_forecast_day():
    q = parse(_chart(_days(260)))
    d, p = last_close_before(q, date(2027, 2, 10))
    assert d == date(2027, 2, 9) and p != 99.0
    assert close_on(q, date(2027, 2, 9)) == p


def test_the_band_spans_half_the_low_to_twice_the_high():
    q = parse(_chart(_days(260)))
    band, why = band_for(q, date(2027, 2, 10))
    assert why == "" and band == pytest.approx((22.5, 98.0))


def test_no_band_without_enough_closes_or_after_a_split():
    assert band_for(parse(_chart(_days(50))), date(2027, 2, 10)) == (None, "no price")
    q = parse(_chart(_days(260), splits=[date(2026, 9, 1)]))
    assert band_for(q, date(2027, 2, 10)) == (None, "recent split")
    assert band_for(parse({"chart": {"result": None}}), date(2027, 2, 10)) == (None, "no price")


def _target():
    p = Filing("10-Q", date(2026, 10, 30), date(2026, 9, 30), "a-1", ())
    r = Filing("8-K", date(2026, 10, 21), None, "r-1", ("2.02",))
    return Target("XYZ", "2026-12", "2026-09", p, r)


def test_the_input_is_the_mda_and_the_release_redacted_and_cut():
    def fetch(filing):
        return ("x" * 70_000) if filing.form == "10-Q" else "Shares cost $44.00 each. EPS $1.00."
    text, removed, accessions = inputs.build_input(_target(), BAND, fetch=fetch)
    assert accessions == ["a-1", "r-1"] and removed == ["Shares cost $44.00 each."]
    assert "44.00" not in text and "EPS $1.00." in text
    assert text.count("x") == 60_000


def test_no_input_without_mda():
    text, _, _ = inputs.build_input(_target(), BAND, fetch=lambda f: "" if f.form == "10-Q" else "y")
    assert text is None


def test_a_table_stated_in_millions_keeps_its_bare_figures():
    text = ("INCOME STATEMENTS (In millions, except per share amounts) Revenue $14,631 $15,922 "
            "Other income $41 $55 Net income $9,120 $8,870 Diluted EPS $2.31 $2.20")
    assert _kept(text) == text


def test_a_dollar_total_of_shares_is_not_a_share_count():
    text = "We repurchased $4.3 billion of shares under our $15.0 billion program."
    assert _kept(text) == text


def test_average_price_paid_wording_is_removed_even_without_a_dollar_sign():
    row = "| October 1-31 | 1,250,000 | 44.10 | Average price paid per share |"
    assert "44.10" not in _kept(row)


def test_bullets_are_judged_one_at_a_time():
    text = ("Net income of $6.0 billion, or $1.87 per diluted share ◦ Repurchased 20 million "
            "shares for $4.0 billion ◦ Revenue rose 5%")
    clean, removed = inputs.redact(text, BAND)
    assert "$1.87 per diluted share" in clean and "Revenue rose 5%" in clean
    assert removed == ["Repurchased 20 million shares for $4.0 billion"]


def test_a_cut_units_header_still_counts():
    text = ("Constant Currency Reconciliation ($ in mill… Other income $41 $55 Net income $9,120 "
            "$8,870 Revenue $65,585 $56,517")
    assert _kept(text) == text


WIDE = (80.0, 500.0)


@pytest.mark.parametrize("text", [
    "Diluted EPS was $2.10, up 12%, and our shares ended the quarter at $185.40.",
    "Options to purchase 2 million shares with an exercise price of $190.00 were excluded "
    "from diluted shares.",
    "Net sales (in millions) rose 5%; our stock closed at $185.40 on October 31.",
    "We repurchased shares of common stock totaling 10.2 million for $1.8 billion.",
])
def test_review_leaks_are_removed(text):
    assert inputs.redact(text, WIDE)[0] == ""


def test_an_eps_range_after_its_label_is_kept():
    text = "We expect EPS of $120.10 to $125.20 for the quarter."
    assert inputs.redact(text, WIDE)[0] == text


def test_rows_of_a_repurchase_table_are_removed():
    text = ("| Period | Total number of shares repurchased | Amount |\n"
            "| First Quarter | 32 | $ 9,000 |\n| Second Quarter | 28 | $ 8,100 |")
    clean, removed = inputs.redact(text, WIDE)
    assert "9,000" not in clean and "8,100" not in clean


def test_a_flattened_table_in_millions_is_kept():
    text = ("Selected data ($ in millions) ─────── Revenue $ 140 $ 135 $ 130 Income $ 95 $ 90 "
            "$ 88 Assets $ 410 $ 400 $ 390")
    assert inputs.redact(text, WIDE)[0] == text


def test_a_long_statement_with_distant_repurchase_and_share_lines_is_kept():
    filler = " Revenue $14,631 $15,922 Cost $4,100 $3,900 Income $9,120 $8,870" * 6
    text = ("INCOME STATEMENTS (In millions, except per share amounts)" + filler
            + " Common stock repurchased (5,032) (4,400)" + filler
            + " Weighted average shares outstanding 7,433 7,460 Diluted EPS $2.31 $2.20")
    assert inputs.redact(text, WIDE)[0] == text
