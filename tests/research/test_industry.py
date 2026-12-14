"""The /deep industry and expectations section: the code checks on the model's answer."""
import json
from dataclasses import asdict
from pathlib import Path

import pytest

from shortlist.research import industry
from shortlist.research.models import EightKText

CFG = {"max_guidance_rows": 8}
NEW = "We now expect fiscal 2027 total revenue growth of 8% to 9% for the full year."
OLD = "We expect fiscal 2027 total revenue growth of 9% to 10% for the full year."
DEMAND = "Core revenue grew 14% and customers kept their spending steady"


def _doc(text, filed="2026-11-19", items="2.02"):
    return EightKText(f"acc-{filed}", filed, items, f"8-K {filed}", text)


def _row(**kw):
    return {"metric": "Total revenue growth", "kind": "revenue", "period": "FY2027",
            "period_end": "2027-07-31", "period_type": "year", "current": "8% to 9%",
            "previous": "9% to 10%", "change": "cut", "basis": "not stated",
            "quote": "fiscal 2027 total revenue growth of 8% to 9%", **kw}


def _point(ticker="BILL", quote=DEMAND, **kw):
    return {"ticker": ticker, "topic": "demand", "point": "Demand is steady.", "quote": quote, **kw}


def _build(rows=(), points=(), own=None, others=None, cfg=CFG):
    payload = {"industry": {"read": "Demand is steady.", "points": list(points)},
               "guidance": list(rows), "company_vs_industry": "Cannot tell."}
    own = [_doc(NEW), _doc(OLD, "2026-08-25")] if own is None else own
    others = {"BILL": [_doc(DEMAND)], "HUBS": [_doc("HubSpot customers: " + DEMAND.lower())],
              } if others is None else others
    return industry.build(payload, own, others, cfg)


def _one(row, own=None):
    s = _build([row], own=own)
    assert len(s.guidance) == 1, (s.dropped_rows, s.text)
    return s.guidance[0]


# ---- quotes and points

def test_quote_must_be_in_that_companys_text():
    s = _build(points=[_point("BILL"), _point("HUBS"), _point("HUBS", "a sentence that only NRDS has")])
    assert [p.ticker for p in s.points] == ["BILL", "HUBS"] and s.dropped_points == 1
    others = {"BILL": [_doc(DEMAND)], "HUBS": [_doc("Nothing to see in this document today.")]}
    assert _build(points=[_point("HUBS")], others=others).dropped_points == 1


def test_short_quote_is_dropped():
    s = _build(points=[_point("BILL"), _point("HUBS"), _point("BILL", "Core revenue grew 14%")])
    assert len(s.points) == 2 and s.dropped_points == 1


def test_one_other_company_gives_no_industry_read():
    s = _build([_row()], [_point("BILL"), _point("BILL")])
    assert s.read == "" and s.points == [] and s.company_vs_industry == ""
    assert s.status == industry.SHOWN and len(s.guidance) == 1


def test_nothing_left_is_not_shown():
    s = _build([], [_point("BILL")])
    assert s.status == industry.NOT_SHOWN and s.text


def test_a_point_about_the_company_itself_is_dropped():
    assert _build(points=[_point("INTU")]).dropped_points == 1


# ---- guidance figures

def test_figure_not_in_the_filing_drops_the_row():
    s = _build([_row(current="12% to 14%"), _row()])
    assert [g.current for g in s.guidance] == ["8% to 9%"] and s.dropped_rows == 1


def test_a_percentage_does_not_match_a_plain_number():
    own = [_doc("We now expect fiscal 2027 total revenue growth to be strong, with 8 to 9 new stores.")]
    s = _build([_row(quote="expect fiscal 2027 total revenue growth to be strong", previous="")],
               own=own)
    assert s.guidance == [] and s.dropped_rows == 1


def test_guidance_without_a_figure_must_be_copied_from_the_filing():
    own = [_doc("For fiscal 2027 we expect low single-digit revenue growth in all regions.")]
    q = "fiscal 2027 we expect low single-digit revenue growth"
    assert _one(_row(current="low single-digit revenue growth", previous="", quote=q), own).current
    s = _build([_row(current="modest growth", previous="", quote=q)], own=own)
    assert s.dropped_rows == 1


def test_unsupported_previous_is_blank():
    g = _one(_row(previous="11% to 12%", change="cut"))
    assert g.previous == "" and g.change == "unknown"
    assert _one(_row(previous="not stated", change="new")).previous == ""


def test_previous_needs_an_older_document_when_it_equals_current():
    g = _one(_row(previous="8% to 9%", change="reaffirmed"), own=[_doc(NEW)])
    assert g.previous == "" and g.change == "unknown"


def test_previous_can_come_from_the_same_sentence():
    own = [_doc("We lowered fiscal 2027 revenue growth guidance to 8% to 9% from 9% to 10%.")]
    g = _one(_row(quote="lowered fiscal 2027 revenue growth guidance to 8% to 9%"), own)
    assert (g.previous, g.change) == ("9% to 10%", "cut")


# ---- direction

def test_direction_is_computed_not_trusted():
    assert _one(_row(change="raised")).change == "cut"
    assert _one(_row(change="unknown")).change == "cut"


def _pair(now, before, **kw):
    """The computed change when both filings hold the figures in the same words."""
    own = [_doc(f"For fiscal 2027 the company now expects {now} as its outlook."),
           _doc(f"For fiscal 2027 the company now expects {before} as its outlook.", "2026-08-25")]
    return _one(_row(current=now, previous=before, change="unknown",
                     quote="For fiscal 2027 the company now expects", **kw), own).change


def test_direction_reads_parentheses_as_negative():
    assert _pair("(1)% to 0%", "1% to 2%") == "cut"
    assert _pair("(1)% to 0%", "(3)% to (2)%") == "raised"
    assert _pair("$(0.05) to $0.01", "$0.02 to $0.04") == "cut"
    assert _pair("-1% to 0%", "(1)% to 0%") == "reaffirmed"


@pytest.mark.parametrize("now,before,want", [
    ("$22.88-$23.12", "$22.50-$22.70", "raised"),             # a dash between figures is a range
    ("$23.1 billion", "$22,900 million", "raised"),
    ("$23,081M to $23,365M (8% to 9% growth)", "$23,279M to $23,512M (9% to 10% growth)", "cut"),
    ("a decline of 3% to 5%", "a decline of 1% to 2%", "cut"),
    ("down 1%", "flat", "cut"),
    ("a net loss of $5 million", "a net loss of $8 million", "raised"),
    ("at least $29.00", "at least $29.00", "reaffirmed"),
    ("$5 million", "8%", "unknown"),                          # no common unit
    ("$23,081", "$23.3 billion", "unknown"),                  # one scale is not stated
    ("$100 to $110, growth of 5%", "$90 to $95, growth of 6%", "unknown"),    # units disagree
])
def test_direction_cases(now, before, want):
    assert _pair(now, before) == want


def test_raised_without_previous_needs_the_word():
    own = [_doc("FY 2026 adjusted EPS guidance raised to at least $29.00 on momentum. "
                "Cash flow of at least $6.5 billion is now expected in FY 2026.")]
    good = _row(metric="Adjusted EPS", kind="eps_adjusted", current="at least $29.00", previous="",
                change="raised", quote="adjusted EPS guidance raised to at least $29.00")
    assert _one(good, own).change == "raised"
    bad = _row(metric="Cash flow", kind="other", current="at least $6.5 billion", previous="",
               change="raised", quote="Cash flow of at least $6.5 billion is now")
    assert _one(bad, own).change == "unknown"
    assert _one({**good, "change": "cut"}, own).change == "unknown"
    assert _one({**bad, "change": "new"}, own).change == "new"


# ---- which filing

def test_current_must_come_from_the_newest_document_that_has_the_period():
    old_row = _row(current="9% to 10%", previous="", change="new",
                   quote="fiscal 2027 total revenue growth of 9% to 10%")
    s = _build([old_row])
    assert s.guidance == [] and s.dropped_rows == 1
    # The two rows become one, whatever order the model used.
    for rows in ([old_row, _row(previous="")], [_row(previous=""), old_row]):
        s = _build(rows)
        assert [(g.current, g.previous, g.change) for g in s.guidance] == [
            ("8% to 9%", "9% to 10%", "cut")]


def test_a_later_filing_without_guidance_does_not_drop_the_row_but_the_date_is_shown():
    own = [_doc("Item 5.02 The chief revenue officer will leave in fiscal 2027.", "2026-12-10", "5.02"),
           _doc(NEW)]
    assert _one(_row(previous=""), own).filed == "2026-11-19"


def test_a_quote_from_the_older_filing_does_not_hide_a_repeat_in_the_newer_one():
    own = [_doc("Diluted EPS for FY27 of $22.88 to $23.12 was reiterated today."),
           _doc("Non-GAAP EPS guidance of $22.88 to $23.12 includes a $5.81 impact.", "2026-08-25")]
    g = _one(_row(metric="Non-GAAP EPS", kind="eps_adjusted", current="$22.88 to $23.12",
                  previous="$22.88 to $23.12", change="reaffirmed",
                  quote="EPS guidance of $22.88 to $23.12 includes a $5.81 impact"), own)
    assert (g.filed, g.previous, g.change) == ("2026-11-19", "$22.88 to $23.12", "reaffirmed")


# ---- selection and labels

def test_row_limit_keeps_revenue_eps_and_changes_first():
    figures = [f"{n}% to {n + 1}%" for n in range(20, 32)]
    own = [_doc(" ".join(f"We expect metric{i} growth of {f} in 2027." for i, f in enumerate(figures))),
           _doc("We expect metric10 growth of 40% to 41% in 2027.", "2026-08-25")]
    rows = [_row(metric=f"metric{i}", kind="other", current=f, previous="", change="new",
                 quote=f"expect metric{i} growth of {f} in 2027") for i, f in enumerate(figures)]
    rows[10]["previous"] = "40% to 41%"
    rows[11].update(metric="Total revenue", kind="revenue")
    rows[9].update(metric="Adjusted EPS", kind="eps_adjusted")
    s = _build(rows, own=own)
    assert [g.metric for g in s.guidance] == ["Total revenue", "Adjusted EPS", "metric10",
                                              "metric0", "metric1", "metric2", "metric3", "metric4"]
    assert s.hidden_rows == 4 and s.dropped_rows == 0


def test_segment_revenue_is_not_total_revenue():
    assert _one(_row(metric="Credit Karma revenue")).kind == "other"
    assert _one(_row(metric="Total revenue")).kind == "revenue"
    assert _one(_row(metric="Revenue growth (year over year)")).kind == "revenue"
    assert _one(_row(metric="GAAP diluted EPS", kind="eps_adjusted")).kind == "eps_gaap"


def test_no_guidance_text_does_not_claim_none_exists():
    s = _build(points=[_point("BILL"), _point("HUBS")])
    assert s.status == industry.SHOWN
    assert s.context[0] == "The recent 8-K text gives no guidance that could be checked."


def test_bad_payload_shapes():
    with pytest.raises(ValueError):
        industry.build([], [], {}, CFG)
    with pytest.raises(ValueError):
        industry.build({"industry": {"points": []}}, [], {}, CFG)
    s = _build([None, {"metric": None}, _row()], [3, {"ticker": None}])
    assert len(s.guidance) == 1 and s.dropped_rows == 2 and s.dropped_points == 2


def test_from_record_round_trip_and_bad_input():
    s = _build([_row()], [_point("BILL"), _point("HUBS")])
    assert industry.from_record(json.loads(json.dumps(asdict(s)))) == s
    for bad in (None, {}, [], "x", {"status": ""}):
        assert industry.from_record(bad) is None
    odd = industry.from_record({"status": "shown", "guidance": [1, {"metric": None}], "points": "x",
                                "dropped_rows": "n"})
    assert odd.points == [] and odd.dropped_rows == 0


def test_replay_of_a_recorded_answer():
    fx = json.loads((Path(__file__).parent / "fixtures" / "industry_intu.json").read_text())
    s = industry.build(fx["payload"], [EightKText(**d) for d in fx["own"]],
                       {k: [EightKText(**d) for d in v] for k, v in fx["others"].items()}, CFG)
    rows = {(g.metric, g.period): g for g in s.guidance}
    ck, total = rows["Credit Karma revenue", "FY2027"], rows["Total revenue", "FY2027"]
    assert ck.change == "cut" and "11%" in ck.previous
    assert total.change == "cut" and total.kind == "revenue"
    assert s.dropped_rows == 0 and s.dropped_points == 0


# ---- rendering

def _shown(**kw):
    row = industry.GuidanceRow("Credit Karma revenue", "other", "FY2027", "", "year", "3% to 7%",
                               "11% to 13%", "cut", "GAAP", "Credit Karma 3% to 7% this year")
    return industry.IndustrySection(
        industry.SHOWN, as_of="2026-12-14 09:00 UTC", read="Demand is uneven.",
        points=[industry.IndustryPoint("BILL", "demand", "Revenue grew.", DEMAND)],
        guidance=[row, industry.GuidanceRow("Total | revenue", "revenue", "FY2027", "", "year",
                                            "8% to 9%", "", "new", "not stated", "q", "$23.2B",
                                            "2026-08-25")],
        company_vs_industry="Cannot tell.", companies=["BILL", "HUBS"], context=["A context line."],
        **kw)


def test_markdown_shows_cut_with_before_and_now():
    md = "\n".join(industry.markdown_lines(_shown(dropped_rows=2, hidden_rows=1)))
    assert "| Credit Karma revenue | FY2027 | 3% to 7% | 11% to 13% | CUT |" in md
    assert "not found" in md and "$23.2B" in md and "Total \\| revenue" in md
    for part in ("Demand is uneven.", DEMAND, "Cannot tell.", "A context line.", "GAAP",
                 "BILL, HUBS", "2 guidance", "1 more"):
        assert part in md


def test_not_shown_prints_its_reason():
    s = industry.IndustrySection(industry.NOT_SHOWN, "Not shown: a reason.")
    assert "Not shown: a reason." in "\n".join(industry.markdown_lines(s))
    assert "Not shown: a reason." in "\n".join(industry.text_lines(s))
    assert industry.markdown_lines(None) == [] and industry.text_lines(None) == []


def test_text_lines_show_changes_and_the_read():
    text = "\n".join(industry.text_lines(_shown()))
    assert "Credit Karma revenue" in text and "CUT" in text and "Demand is uneven." in text
