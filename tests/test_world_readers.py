import io
import zipfile
from datetime import date

import httpx
import pytest

from shortlist.world import readers as r
from shortlist.world import xlsx

NOMINAL = 'Date,"1 Mo","3 Mo","10 Yr"\n12/28/2026,4.36,4.50,5.04\n12/24/2026,4.30,,5.01\n'
H10 = """<table title="Nominal Broad Dollar Index - Daily Index"><tr>
<th id="r1" headers="a1">24-DEC-26 </th>
<td headers="a2 a1 r1">            125.3748    </td></tr><tr>
<th id="r1" headers="a1">25-DEC-26 </th><td headers="a2 a1 r1">   ND   </td></tr></table>"""


def _book(rows, *, date1904=False, sheet="Data"):
    """A small workbook: text goes to the shared strings, numbers stay in the cells."""
    ns = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
    shared, body = [], ""
    for i, row in enumerate(rows, 1):
        body += f'<row r="{i}">'
        for j, v in enumerate(row):
            if v is None:
                continue
            ref = f'r="{chr(65 + j)}{i}"'
            if isinstance(v, str):
                shared.append(v)
                body += f'<c {ref} t="s"><v>{len(shared) - 1}</v></c>'
            else:
                body += f"<c {ref}><v>{v}</v></c>"
        body += "</row>"
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        z.writestr("xl/workbook.xml", f'<workbook {ns} xmlns:r="http://schemas.openxmlformats.org/'
                   f'officeDocument/2006/relationships"><workbookPr date1904="{int(date1904)}"/>'
                   f'<sheets><sheet name="{sheet}" r:id="rId1"/></sheets></workbook>')
        z.writestr("xl/_rels/workbook.xml.rels", '<Relationships xmlns="http://schemas.openxmlformats'
                   '.org/package/2006/relationships"><Relationship Id="rId1" '
                   'Target="worksheets/sheet1.xml"/></Relationships>')
        z.writestr("xl/sharedStrings.xml",
                   f"<sst {ns}>" + "".join(f"<si><t>{s}</t></si>" for s in shared) + "</sst>")
        z.writestr("xl/worksheets/sheet1.xml",
                   f"<worksheet {ns}><sheetData>{body}</sheetData></worksheet>")
    return out.getvalue()


def test_treasury_skips_an_empty_cell():
    got = r.parse_treasury(NOMINAL, {"10 Yr": "treasury_10y", "3 Mo": "treasury_3m"})
    assert got == {"treasury_10y": [("2026-12-28", 5.04), ("2026-12-24", 5.01)],
                   "treasury_3m": [("2026-12-28", 4.5)]}


@pytest.mark.parametrize("text", [
    NOMINAL.replace("10 Yr", "10 Year"), "<!doctype html><p>Not found</p>",
    NOMINAL.replace("12/28/2026", "2026-12-28"), NOMINAL.replace("5.04", "five")])
def test_a_changed_csv_is_refused(text):
    with pytest.raises(r.FormatChanged):
        r.parse_treasury(text, {"10 Yr": "treasury_10y"})


def test_h10_skips_a_day_without_data_and_checks_the_title():
    assert r.parse_h10(H10) == {"dollar": [("2026-12-24", 125.3748)]}
    with pytest.raises(r.FormatChanged):
        r.parse_h10(H10.replace("Nominal Broad", "Real Broad"))


def _bls(rows):
    return {"status": "REQUEST_SUCCEEDED", "message": [], "Results": {
        "series": [{"seriesID": s, "data": rows} for s in r._BLS]}}


def test_bls_skips_the_missing_month_and_the_yearly_mean():
    rows = [{"year": "2026", "period": "M11", "value": "4.0"},
            {"year": "2025", "period": "M13", "value": "4.3"},
            {"year": "2025", "period": "M10", "value": "-"}]
    assert r.parse_bls(_bls(rows))["unemployment"] == [("2026-11-01", 4.0)]


@pytest.mark.parametrize("body", [
    {"status": "REQUEST_NOT_PROCESSED", "message": ["daily threshold reached"]}, [], {"status":
     "REQUEST_SUCCEEDED", "Results": {"series": []}}])
def test_a_bad_bls_answer_is_refused(body):
    with pytest.raises(r.FormatChanged):
        r.parse_bls(body)


def test_eia_accepts_a_negative_price_and_checks_the_unit():
    row = {"period": "2020-04-20", "series": "RWTC", "units": "$/BBL", "value": "-36.98"}
    assert r.parse_eia({"response": {"data": [row]}}) == {"oil": [("2020-04-20", -36.98)]}
    with pytest.raises(r.FormatChanged):
        r.parse_eia({"response": {"data": [{**row, "units": "$/GAL"}]}})


def test_the_equity_premium_uses_the_1904_dates_and_reads_a_row_typed_as_text():
    data = _book([["Start of month", "S&amp;P 500", "ERP (T12m)"], [38230, 1252, 0.0422],
                  ["1-Sep-24", "5648", "4.06%"], [None, None, None]], date1904=True, sheet="Any name")
    assert r.parse_erp(data) == {"equity_premium": [("2008-09-01", 0.0422),
                                                    ("2024-09-01", pytest.approx(0.0406))]}


def test_news_uses_the_1900_dates_and_the_data_sheet():
    data = _book([["date", "News Sentiment"], [46383, 0.146]])
    assert r.parse_news(data) == {"news_tone": [("2026-12-27", 0.146)]}
    for bad in (_book([["date", "News Sentiment"], [46383, 0.146]], sheet="Readme"),
                _book([["date", "Index"], [46383, 0.146]]), b"<html>moved</html>"):
        with pytest.raises(r.FormatChanged):
            r.parse_news(bad)


def test_a_cell_after_a_gap_keeps_its_column():
    assert xlsx.read(_book([["a", None, "c"]])).rows == [["a", None, "c"]]


@pytest.mark.parametrize("status", [200, 404])
def test_a_new_year_without_data_is_not_a_fault(status):
    def answer(request):
        real = "real" in str(request.url)
        text = NOMINAL.replace("10 Yr", "10 YR") if real else NOMINAL
        return httpx.Response(status, text="") if "/2027/" in str(request.url) else httpx.Response(200, text=text)

    with httpx.Client(transport=httpx.MockTransport(answer)) as c:
        got = r._treasury(c, date(2027, 1, 1), False)
        assert got["treasury_10y"][0] == ("2026-12-28", 5.04)
        with pytest.raises((r.FormatChanged, httpx.HTTPStatusError)):        # in February it is
            r._treasury(c, date(2027, 2, 1), False)


def test_an_old_year_that_is_gone_is_a_fault_in_january_too():
    gone = httpx.MockTransport(lambda request: httpx.Response(404))
    with httpx.Client(transport=gone) as c, pytest.raises(httpx.HTTPStatusError):
        r._treasury(c, date(2027, 1, 1), False)
