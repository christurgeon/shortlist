"""The "Industry and expectations" section on the bot's report path."""
import dataclasses
from datetime import date

import pytest

from shortlist.bot.glossary import lookup
from shortlist.bot.report.html import HtmlBuilder
from shortlist.bot.report.sections import Detail, _Research
from shortlist.bot.report.viewmodel import LeaderVM, MetricsVM, ReportVM, _assessment_vm
from shortlist.research import industry
from shortlist.research.industry import GuidanceRow, IndustryPoint, IndustrySection

SECTION = IndustrySection(
    industry.SHOWN, as_of="2026-12-14 09:00 UTC", read="Demand is uneven.",
    points=[IndustryPoint("BILL", "demand", "Revenue grew.", 'up <b>14%</b> for R&D "core"')],
    guidance=[GuidanceRow("Credit Karma revenue", "other", "FY2027", "", "year", "3% to 7%",
                          "11% to 13%", "cut", "GAAP <x>", "a & b", "", "2026-11-19")],
    company_vs_industry="Cannot tell.", companies=["BILL", "HUBS"], context=["P/E 13.9x & <i>"],
    dropped_rows=1)


def _vm(section=None) -> ReportVM:
    rec = {"business_model_summary": "Sells software.", "thesis": {"takeaway": "t"}}
    if section is not None:
        rec["industry"] = dataclasses.asdict(section)
    ld = LeaderVM(ticker="X", name=None, composite=70, subscores={}, masked=set(), gates=[],
                  flags=[], confidence=0.8, thin=False, scored=True, coverage_note=None,
                  metrics=MetricsVM(), assessment=_assessment_vm(rec))
    return ReportVM(session=date(2026, 12, 14), leaders=[ld], notes=[])


def _html(section=None):
    return _Research().render_html(_vm(section), HtmlBuilder())


def _text(section=None, detail=Detail.FULL):
    return "\n".join(_Research().render_text(_vm(section), detail))


def test_html_escapes_quotes():
    html = _html(SECTION)
    assert "up &lt;b&gt;14%&lt;/b&gt; for R&amp;D" in html and "<b>14%</b>" not in html
    assert "GAAP &lt;x&gt;" in html and "a &amp; b" in html and "P/E 13.9x &amp; &lt;i&gt;" in html


def test_html_and_text_show_the_change():
    for out in (_html(SECTION), _text(SECTION)):
        for part in ("Credit Karma revenue", "3% to 7%", "11% to 13%", "CUT", "Demand is uneven."):
            assert part in out
    html = _html(SECTION)
    for part in ("BILL, HUBS", "Cannot tell.", "1 guidance", "not a forecast"):
        assert part in html


def test_record_without_industry_renders_unchanged():
    assert industry.HEADING not in _html() and "Industry and expectations" not in _text()
    bad = _vm()
    assert bad.leaders[0].assessment.industry is None


@pytest.mark.parametrize("status", [industry.NOT_SHOWN, industry.UNAVAILABLE])
def test_not_shown_prints_its_reason(status):
    s = IndustrySection(status, "The <reason> is here.")
    assert "The &lt;reason&gt; is here." in _html(s) and "The <reason> is here." in _text(s)


def test_no_forecast_words():
    md = "\n".join(industry.markdown_lines(SECTION))
    for out in (_html(SECTION), _text(SECTION), md):
        for word in ("expected return", "price target", "upside"):
            assert word not in out.lower()


def test_glossary_has_the_section():
    entry = lookup("industry and expectations")
    assert entry is not None and "not a forecast" in entry.text.lower()
