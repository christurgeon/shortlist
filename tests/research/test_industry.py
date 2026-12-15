"""The /deep industry and expectations section: the code checks on the model's answer."""
import json
from dataclasses import asdict
from datetime import date
from pathlib import Path

import pytest

from shortlist.research import expectations as ex
from shortlist.research import guidance_text as gt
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


def _pair(now, before, metric="Total revenue growth", **kw):
    """The computed change when both filings hold the figures in the same words."""
    own = [_doc(f"For fiscal 2027 the company now expects {metric} of {now} as its outlook."),
           _doc(f"For fiscal 2027 the company now expects {metric} of {before} as its outlook.",
                "2026-08-25")]
    return _one(_row(metric=metric, current=now, previous=before, change="unknown",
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


@pytest.mark.parametrize("metric", ["Provision for credit losses", "Catastrophe losses",
                                    "Weight-loss drug revenue"])
def test_a_loss_word_in_another_metric_is_not_a_sign(metric):
    assert _pair("$1.0 billion to $1.2 billion", "$0.8 billion to $0.9 billion", metric) == "raised"


def test_loss_ratio_and_real_losses():
    assert _pair("65% to 67%", "63% to 65%", "Loss and LAE ratio") == "raised"
    assert _pair("$5 million", "$8 million", "Adjusted EBITDA loss") == "raised"
    assert _pair("$0.50", "$0.40", "Net loss per share") == "cut"


@pytest.mark.parametrize("now,before,want", [
    ("3% to 5% lower", "1% to 2% lower", "cut"),
    ("lower by 3% to 5%", "lower by 1% to 2%", "cut"),
    ("a reduction of 3% to 5%", "a reduction of 1% to 2%", "cut"),
    ("to fall 3% to 5%", "to fall 1% to 2%", "cut"),
    ("3% to 5% below prior year", "1% to 2% below prior year", "cut"),
    ("an organic decline of 3% to 5%", "an organic decline of 1% to 2%", "cut"),
    ("a decline to $5.0 billion", "a decline to $5.2 billion", "cut"),
    ("-1% to +1%", "-1% to +3%", "cut"),
    ("+8% to +10%", "+8% to +12%", "cut"),
    ("flat to down 2%", "flat to up 2%", "cut"),
    ("down 1% to up 1%", "down 1% to up 3%", "cut"),
    ("$5.00 per share to $5.20 per share", "$5.00 per share to $5.60 per share", "cut"),
    ("8.5% to 9.5%", "8% to 10%", "midpoint unchanged"),
    ("8% organic", "7%", "unknown"),                           # different bases
    ("8% before the planned disposal", "7% before the planned disposal", "unknown"),
    ("$5.0 billion and $2.0 billion", "$4.0 billion and $2.5 billion", "unknown"),
])
def test_direction_of_plain_wordings(now, before, want):
    assert _pair(now, before) == want


def test_raised_without_previous_needs_the_word():
    own = [_doc("FY 2026 adjusted EPS guidance raised to at least $29.00 on momentum. "
                "Cash flow of at least $6.5 billion is now expected in FY 2026.")]
    good = _row(metric="Adjusted EPS", period="FY 2026", kind="eps_adjusted", current="at least $29.00", previous="",
                change="raised", quote="adjusted EPS guidance raised to at least $29.00")
    assert _one(good, own).change == "raised"
    bad = _row(metric="Cash flow", period="FY 2026", kind="other", current="at least $6.5 billion", previous="",
               change="raised", quote="Cash flow of at least $6.5 billion is now")
    assert _one(bad, own).change == "unknown"
    assert _one({**good, "change": "cut"}, own).change == "unknown"
    assert _one({**bad, "change": "new"}, own).change == "new"


@pytest.mark.parametrize("quote,change", [
    ("we raised prices in June and expect fiscal 2027 revenue of $5.0 billion", "raised"),
    ("raised its EPS guidance and reaffirmed its revenue guidance for fiscal 2027", "raised"),
    ("we lowered costs and our outlook is for fiscal 2027 revenue of $5.0 billion", "cut"),
    ("the company raised its EPS guidance for fiscal 2027 today", "raised"),
])
def test_a_verb_about_something_else_is_not_a_guidance_change(quote, change):
    own = [_doc(quote + ". Fiscal 2027 revenue is expected to be $5.0 billion.")]
    g = _one(_row(metric="Revenue", current="$5.0 billion", previous="", change=change,
                  quote=quote), own)
    assert g.change == "unknown"


# ---- figures that are in the filing but mean something else

def test_previous_must_be_earlier_guidance_for_the_same_period():
    now = "We now expect fiscal 2027 revenue of $19.0 billion to $19.5 billion."
    row = _row(metric="Revenue", current="$19.0 billion to $19.5 billion", change="raised",
               quote="expect fiscal 2027 revenue of $19.0 billion to $19.5 billion")
    for own, previous in (
            ([_doc(now + " Fiscal 2026 revenue was $18.0 billion.")], "$18.0 billion"),
            ([_doc(now[:-1] + ", up from $18.0 billion last year.")], "$18.0 billion"),
            ([_doc(now[:-1] + ", up from $18.0 billion in fiscal 2026.")], "$18.0 billion"),
            ([_doc(now), _doc("We expect first quarter fiscal 2027 revenue of $4.5 billion.",
                              "2026-08-25")], "$4.5 billion"),
            ([_doc(now), _doc("We expect fiscal 2027 capital spending of $1.0 billion.",
                              "2026-08-25")], "$1.0 billion")):
        g = _one({**row, "previous": previous}, own)
        assert (g.previous, g.change) == ("", "unknown"), own


def _drops(doc, current, quote="", **kw):
    kw = {"metric": "Revenue", "previous": "", "change": "new", **kw}
    s = _build([_row(current=current, quote=quote or doc.rstrip("."), **kw)], own=[_doc(doc)])
    return s.guidance == [] and s.dropped_rows == 1


def test_current_needs_the_filings_scale_sign_period_and_range():
    billions = "We expect fiscal 2027 revenue of $23.0 billion to $23.3 billion."
    assert not _drops(billions, "$23.0 billion to $23.3 billion")
    assert _drops(billions, "$23.0 million to $23.3 million")
    assert _drops(billions, "$23.0 to $23.3")
    assert _drops("We expect fiscal 2027 revenue to decrease 3% to 5%.", "3% to 5%")
    assert not _drops("We expect fiscal 2027 revenue to decrease 3% to 5%.", "a decrease of 3% to 5%")
    both = ("We expect second quarter revenue of $4.9 billion to $5.0 billion and full year "
            "fiscal 2027 revenue of $19.0 billion to $19.5 billion.")
    assert _drops(both, "$4.9 billion to $5.0 billion")
    assert _drops(both, "$4.9 billion to $19.5 billion")
    assert not _drops(both, "$19.0 billion to $19.5 billion")
    assert not _drops(both, "$4.9 billion to $5.0 billion", period="Q2 FY2027",
                      period_type="quarter")
    after = "Revenue should be $4.9 billion for the second quarter and $19.5 billion for fiscal 2027."
    assert not _drops(after, "$19.5 billion") and _drops(after, "$4.9 billion")


@pytest.mark.parametrize("metric,wording", [
    ("Capex", "capital expenditures"), ("FCF", "free cash flow"), ("Revenue", "net sales"),
    ("Capital expenditures", "capex"), ("EPS", "earnings per diluted share")])
def test_common_names_of_one_metric_match(metric, wording):
    assert not _drops(f"We expect fiscal 2027 {wording} of $5.20 to $5.40.", "$5.20 to $5.40",
                      metric=metric)


def test_current_must_be_the_figure_in_the_quote():
    doc = ("Revenue was $4.5 billion. We expect fiscal 2027 revenue of $19.0 billion to "
           "$19.5 billion.")
    assert _drops(doc, "$4.5 billion", "expect fiscal 2027 revenue of $19.0 billion to $19.5 billion")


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


OLDER = "We expect fiscal 2027 total revenue of $23.5 billion to $23.9 billion."


def _old_row(**kw):
    return _row(**{"metric": "Total revenue", "current": "$23.5 billion to $23.9 billion",
                   "previous": "", "change": "new", "quote": OLDER.rstrip("."), **kw})


@pytest.mark.parametrize("newer", [
    "The company now anticipates fiscal 2027 total revenue of $22.0 billion to $22.4 billion.",
    "The company now anticipates FY27 total revenue of $22.0 billion to $22.4 billion, compared "
    "with its previous guidance of $23.5 billion to $23.9 billion.",
    "The company is withdrawing its fiscal 2027 guidance because of market conditions.",
    "Full Year Fiscal 2027 Guidance " + "Segment detail follows here " * 12
    + "Total Revenue $22,000 to $22,400",
])
@pytest.mark.parametrize("period", ["FY2027", "FY27", "Full year"])
def test_old_guidance_is_dropped_when_a_newer_filing_changes_it(newer, period):
    s = _build([_old_row(period=period)], own=[_doc(newer), _doc(OLDER, "2026-08-25")])
    assert s.guidance == [] and s.dropped_rows == 1


def test_eps_wordings_are_one_metric():
    own = [_doc("We now expect fiscal 2027 diluted earnings per share of $4.10 to $4.20."),
           _doc("We expect fiscal 2027 diluted EPS of $5.00 to $5.20 for the year.", "2026-08-25")]
    s = _build([_row(metric="Non-GAAP EPS", kind="eps_adjusted", current="$5.00 to $5.20",
                     previous="", quote="fiscal 2027 diluted EPS of $5.00 to $5.20")], own=own)
    assert s.guidance == [] and s.dropped_rows == 1


def test_a_comparison_with_old_guidance_does_not_refresh_its_date():
    newer = ("We expect fiscal 2027 total revenue of $22.0 billion to $22.4 billion, compared with "
             "our previous guidance of $23.5 billion to $23.9 billion.")
    new_row = _old_row(current="$22.0 billion to $22.4 billion",
                       quote="fiscal 2027 total revenue of $22.0 billion to $22.4 billion")
    s = _build([_old_row(), new_row], own=[_doc(newer), _doc(OLDER, "2026-08-25")])
    assert [(g.current, g.previous, g.change) for g in s.guidance] == [
        ("$22.0 billion to $22.4 billion", "$23.5 billion to $23.9 billion", "cut")]


def test_two_spellings_of_one_period_are_one_row():
    own = [_doc("We expect fiscal 2027 total revenue of $22.0 billion this year."),
           _doc("We expect fiscal 2027 total revenue of $23.0 billion this year.", "2026-08-25")]
    rows = [_old_row(current=f"${v} billion", period=p, change="new",
                     quote=f"expect fiscal 2027 total revenue of ${v} billion")
            for v, p in (("23.0", "FY27"), ("22.0", "fiscal 2027"))]
    s = _build(rows, own=own)
    assert [(g.current, g.previous, g.change) for g in s.guidance] == [
        ("$22.0 billion", "$23.0 billion", "cut")]


def test_guidance_not_repeated_in_the_newest_results_shows_its_date():
    own = [_doc("Third quarter results: customers were satisfied with the new product."),
           _doc(OLDER, "2026-08-25")]
    s = _build([_old_row()], own=own)
    assert s.guidance[0].stale_since == "2026-08-25"
    for lines in (industry.markdown_lines(s), industry.text_lines(s)):
        assert "$23.5 billion to $23.9 billion (as of 2026-08-25)" in "\n".join(lines)
    own[0] = _doc("Item 5.02 An officer will leave the company.", "2026-12-10", "5.02")
    assert _build([_old_row()], own=own).guidance[0].stale_since == ""


def test_three_filings_keep_the_middle_value_as_previous():
    texts = [("2026-11-19", "$22.0 billion"), ("2026-08-25", "$23.0 billion"),
             ("2026-05-20", "$24.0 billion")]
    own = [_doc(f"We expect fiscal 2027 total revenue of {v} this year.", d) for d, v in texts]
    rows = [_old_row(current=v, quote=f"expect fiscal 2027 total revenue of {v}") for _, v in texts]
    s = _build(rows, own=own)
    assert [(g.current, g.previous) for g in s.guidance] == [("$22.0 billion", "$23.0 billion")]


def test_a_quote_from_the_older_filing_does_not_hide_a_repeat_in_the_newer_one():
    own = [_doc("Diluted EPS for FY27 of $22.88 to $23.12 was reiterated today."),
           _doc("FY27 non-GAAP EPS guidance of $22.88 to $23.12 includes a $5.81 impact.", "2026-08-25")]
    g = _one(_row(metric="Non-GAAP EPS", kind="eps_adjusted", current="$22.88 to $23.12",
                  previous="$22.88 to $23.12", change="reaffirmed",
                  quote="EPS guidance of $22.88 to $23.12 includes a $5.81 impact"), own)
    assert (g.filed, g.previous, g.change) == ("2026-11-19", "$22.88 to $23.12", "reaffirmed")


# ---- selection and labels

def test_row_limit_keeps_revenue_eps_and_changes_first():
    figures = [f"{n}% to {n + 1}%" for n in range(20, 32)]
    names = {9: "Adjusted EPS", 11: "Total revenue"}
    own = [_doc(" ".join(f"We expect {names.get(i, f'metric{i}')} growth of {f} in 2027."
                         for i, f in enumerate(figures))),
           _doc("We expect metric10 growth of 40% to 41% in 2027.", "2026-08-25")]
    rows = [_row(metric=f"metric{i}", kind="other", current=f, previous="", change="new",
                 quote=f"expect {names.get(i, f'metric{i}')} growth of {f} in 2027") for i, f in enumerate(figures)]
    rows[10]["previous"] = "40% to 41%"
    rows[11].update(metric="Total revenue", kind="revenue")
    rows[9].update(metric="Adjusted EPS", kind="eps_adjusted")
    s = _build(rows, own=own)
    assert [g.metric for g in s.guidance] == ["Total revenue", "Adjusted EPS", "metric10",
                                              "metric0", "metric1", "metric2", "metric3", "metric4"]
    assert s.hidden_rows == 4 and s.dropped_rows == 0


def test_segment_revenue_is_not_total_revenue():
    assert industry._kind("Credit Karma revenue", "revenue") == "other"
    assert industry._kind("Revenue (Credit Karma)", "other") == "other"
    assert industry._kind("Total revenue", "other") == "revenue"
    assert industry._kind("Revenue growth (year over year)", "revenue") == "revenue"
    assert industry._kind("GAAP diluted EPS", "eps_adjusted") == "eps_gaap"
    assert industry._kind("Total revenue (GAAP, $ millions)", "other") == "revenue"
    assert industry._kind("Revenue (in millions)", "other") == "revenue"
    assert industry._kind("Revenue (Credit Karma, $ millions)", "other") == "other"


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

    # August's Consumer guidance, offered alone, is replaced by November's table.
    old = {"metric": "Consumer revenue", "kind": "other", "period": "FY2027", "period_type": "year",
           "current": "4% to 6%", "change": "new", "quote": "Consumer $8,955 to 4% to 6% $9,088"}
    s = industry.build({**fx["payload"], "guidance": [old]},
                       [EightKText(**d) for d in fx["own"]], {}, CFG)
    assert s.guidance == [] and s.dropped_rows == 1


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


def test_missing_own_filings_are_not_reported_as_filings_without_guidance():
    points = [_point(), _point("HUBS", quote="HubSpot customers: " + DEMAND.lower())]
    assert industry.NO_OWN_TEXT in _build(points=points, own=[]).context
    assert industry.NO_GUIDANCE_TEXT in _build(points=points).context


# ---- period end from the fiscal year end

NFLX = ("For Q4 2026 we expect revenue of $12.1 billion. For full year 2026 we expect "
        "revenue of $45.2 billion.")


def _nflx_row(**kw):
    return {"metric": "Revenue", "kind": "revenue", "period": "Q4 2026", "period_end": "",
            "period_type": "quarter", "current": "$12.1 billion", "previous": "",
            "change": "new", "basis": "not stated",
            "quote": "For Q4 2026 we expect revenue of $12.1 billion", **kw}


def _nflx(row, fy_end=date(2026, 12, 31)):
    s = industry.build({"industry": {"points": []}, "guidance": [row]}, [_doc(NFLX)], {}, CFG,
                       fy_end=fy_end)
    assert len(s.guidance) == 1, s.dropped_rows
    return s.guidance[0]


@pytest.mark.parametrize("label, kind, fy_end, want", [
    ("q4 2026", "quarter", date(2026, 12, 31), date(2026, 12, 31)),
    ("fy 2026", "year", date(2025, 12, 31), date(2026, 12, 31)),
    ("full year 2026", "", date(2025, 12, 31), date(2026, 12, 31)),
    ("q2 fy2027", "quarter", date(2026, 7, 31), date(2027, 1, 31)),
    ("fy2027", "year", date(2026, 7, 31), date(2027, 7, 31)),
    ("q1 fiscal 2027", "quarter", date(2026, 9, 27), date(2026, 12, 31)),
    ("fy 2026", "year", date(2026, 1, 3), date(2026, 12, 31)),     # a 52/53-week year
])
def test_a_period_end_is_computed_from_the_fiscal_year_end(label, kind, fy_end, want):
    assert gt.fiscal_period_end(label, kind, fy_end) == want


@pytest.mark.parametrize("label, kind, fy_end", [
    ("q4", "quarter", date(2026, 12, 31)),                     # no year
    ("next quarter", "quarter", date(2026, 12, 31)),
    ("q4 2026", "quarter", None),                              # fiscal year end unknown
    ("fy2026 and fy2027", "year", date(2026, 12, 31)),         # two periods
    ("q3 and q4 2026", "quarter", date(2026, 12, 31)),
    ("q4 2026", "year", date(2026, 12, 31)),                   # label and type disagree
    ("calendar 2026", "year", date(2026, 6, 30)),              # not the fiscal year
    ("fiscal 2026", "year", date(2026, 1, 31)),                # January: naming differs
])
def test_an_unclear_period_gets_no_end(label, kind, fy_end):
    assert gt.fiscal_period_end(label, kind, fy_end) is None


def test_build_fills_an_empty_period_end_from_the_fiscal_year_end():
    assert _nflx(_nflx_row()).period_end == "2026-12-31"
    year = _nflx(_nflx_row(period="full year 2026", period_type="", current="$45.2 billion",
                           quote="For full year 2026 we expect revenue of $45.2 billion"))
    assert (year.period_end, year.period_type) == ("2026-12-31", "year")


def test_build_keeps_the_models_period_end_and_needs_a_fiscal_year_end():
    assert _nflx(_nflx_row(period_end="2026-12-28")).period_end == "2026-12-28"
    assert _nflx(_nflx_row(), fy_end=None).period_end == ""


def test_a_computed_period_end_lets_the_consensus_match():
    row = _nflx(_nflx_row())
    ex.match_consensus([row], [{"date": "2026-12-31", "horizon": "fiscal quarter",
                                "revenue_estimate_average": "12050000000"}])
    assert row.consensus == "$12.1B"
