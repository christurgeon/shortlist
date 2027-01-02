"""One reader for each publisher: a request, and a pure parser that refuses a changed format.

A status of 200 does not prove good data, so each parser names the columns that it needs."""
from __future__ import annotations

import csv
import io
import math
import os
import re
import time
from datetime import date, datetime
from typing import Any, Callable, NamedTuple, Optional

import httpx

from .._util import retry_wait
from . import xlsx

Points = dict[str, list[tuple[str, float]]]     # series key -> (ISO period, value) in any order

_TIMEOUT, _RETRIES, _FIRST_YEARS = 60.0, 2, 10


class FormatChanged(ValueError):
    """The publisher answered, but not with the data in the shape that we know."""


class NoKey(Exception):
    """The source needs a key that is not set."""


class Series(NamedTuple):
    key: str
    label: str
    unit: str
    low: float              # a value outside low..high is a changed unit or column, not news
    high: float
    max_age_days: int       # from the period to today; a longer age means that the source stopped


class Source(NamedTuple):
    name: str
    series: tuple[Series, ...]
    fetch: Callable[[httpx.Client, date, bool], Points]     # (client, today, first run)


def _number(raw: Any, where: str) -> Optional[float]:
    """None for a value that the publisher marks as missing."""
    text = str(raw if raw is not None else "").strip().replace(",", "")
    if text in ("", "-", ".", "ND", "N/A", "NA"):
        return None
    try:
        value = float(text)
    except ValueError:
        value = math.nan
    if not math.isfinite(value):
        raise FormatChanged(f"{where}: '{text[:40]}' is not a number")
    return value


def _day(raw: Any, form: str) -> str:
    try:
        return datetime.strptime(str(raw).strip(), form).date().isoformat()
    except ValueError:
        raise FormatChanged(f"'{str(raw)[:40]}' is not a date") from None


def _csv(text: str, day: str, form: str, columns: dict[str, str]) -> Points:
    """{series key: points} for `columns`, a map of CSV column to series key."""
    reader = csv.DictReader(io.StringIO(text.lstrip("\ufeff")))
    missing = {day, *columns} - set(reader.fieldnames or [])
    if missing:
        raise FormatChanged(f"no column {sorted(missing)}; the text starts with {text[:60]!r}")
    out: Points = {k: [] for k in columns.values()}
    for row in reader:
        period = _day(row[day], form)
        for column, key in columns.items():
            if (v := _number(row[column], column)) is not None:
                out[key].append((period, v))
    return out


def parse_treasury(text: str, columns: dict[str, str]) -> Points:
    return _csv(text, "Date", "%m/%d/%Y", columns)


def parse_ofr(text: str) -> Points:
    return _csv(text, "Date", "%Y-%m-%d", {"Credit": "credit_stress"})


_H10_ROW = re.compile(r"<th[^>]*>\s*(\d{1,2}-[A-Z]{3}-\d{2})\s*</th>\s*<td[^>]*>\s*([^<]*?)\s*</td>", re.I)


def parse_h10(text: str) -> Points:
    if "Nominal Broad Dollar Index" not in text:
        raise FormatChanged("the page does not name the Nominal Broad Dollar Index")
    points = [(_day(d, "%d-%b-%y"), v) for d, raw in _H10_ROW.findall(text)
              if (v := _number(raw, "Rate")) is not None]
    return {"dollar": points}


_BLS = {"LNS14000000": "unemployment", "CES0500000003": "hourly_pay",
        "CUUR0000SA0L1E": "core_prices", "WPUID61": "input_prices"}


def parse_bls(body: Any) -> Points:
    try:
        if body["status"] != "REQUEST_SUCCEEDED":
            raise FormatChanged(f"status {body['status']}: {str(body.get('message'))[:200]}")
        found = {s["seriesID"]: s["data"] for s in body["Results"]["series"]}
        return {key: [(f"{r['year']}-{r['period'][1:]}-01", v) for r in found[sid]
                      if re.fullmatch(r"M(0[1-9]|1[0-2])", r["period"])     # M13 is a yearly mean
                      and (v := _number(r["value"], sid)) is not None]
                for sid, key in _BLS.items()}
    except (KeyError, TypeError) as e:
        raise FormatChanged(f"missing part {e}") from None


def parse_eia(body: Any) -> Points:
    try:
        rows = body["response"]["data"]
        if any(r["series"] != "RWTC" or r["units"] != "$/BBL" for r in rows):
            raise FormatChanged("the rows are not WTI in dollars a barrel")
        return {"oil": [(_day(r["period"], "%Y-%m-%d"), v) for r in rows
                        if (v := _number(r["value"], "value")) is not None]}
    except (KeyError, TypeError) as e:
        raise FormatChanged(f"missing part {e}") from None


def _workbook(data: bytes, sheet: Optional[str], day: str, column: str) -> list[tuple[str, float]]:
    try:
        book = xlsx.read(data, sheet)
    except Exception as e:  # noqa: BLE001 — any failure here means that the file is not the one we know
        raise FormatChanged(f"cannot read the workbook: {type(e).__name__}: {e}") from None
    if not book.rows:
        raise FormatChanged("the sheet is empty")
    head = [str(h or "").strip() for h in book.rows[0]]
    if day not in head or column not in head:
        raise FormatChanged(f"no column '{day}' or '{column}' (columns: {head[:20]})")
    d, c, out = head.index(day), head.index(column), []
    for row in book.rows[1:]:
        when, raw = (row[i] if i < len(row) else None for i in (d, c))
        if when is None or raw is None:
            continue
        # A cell that was typed as text has the form '1-Sep-24' and '4.06%'.
        period = book.day(when).isoformat() if isinstance(when, float) else _day(when, "%d-%b-%y")
        percent = isinstance(raw, str) and raw.strip().endswith("%")
        if (v := _number(str(raw).strip().rstrip("%") if percent else raw, column)) is not None:
            out.append((period, v / 100 if percent else v))
    return out


def parse_erp(data: bytes) -> Points:
    return {"equity_premium": _workbook(data, None, "Start of month", "ERP (T12m)")}


def parse_news(data: bytes) -> Points:
    return {"news_tone": _workbook(data, "Data", "date", "News Sentiment")}


# ---------------------------------------------------------------- requests

def _request(client: httpx.Client, method: str, url: str, **kw: Any) -> httpx.Response:
    for attempt in range(_RETRIES + 1):
        try:
            r = client.request(method, url, **kw)
        except httpx.TransportError:
            if attempt == _RETRIES:
                raise
            time.sleep(2 ** attempt)
            continue
        wait = retry_wait(r.status_code, r.headers.get("Retry-After"), attempt, _RETRIES)
        if wait is None:
            break
        time.sleep(wait)
    r.raise_for_status()
    return r


def _json(r: httpx.Response) -> Any:
    try:
        return r.json()
    except ValueError:
        raise FormatChanged("the answer is not JSON") from None


def _merge(parts: list[Points]) -> Points:
    out: Points = {}
    for part in parts:
        for key, points in part.items():
            out.setdefault(key, []).extend(points)
    return out


_TREASURY = "https://home.treasury.gov/resource-center/data-chart-center/interest-rates/daily-treasury-rates.csv"
_TREASURY_FILES = {"daily_treasury_yield_curve": {"10 Yr": "treasury_10y", "3 Mo": "treasury_3m"},
                   "daily_treasury_real_yield_curve": {"10 YR": "real_10y"}}


def _treasury(client: httpx.Client, today: date, first: bool) -> Points:
    years = range(today.year - _FIRST_YEARS + 1 if first else
                  today.year - (today.month == 1), today.year + 1)
    parts = []
    for kind, columns in _TREASURY_FILES.items():
        for year in years:
            # The file of a new year is missing (HTTP 404) or empty until the first market day.
            new_year = year == today.year and today.month == 1
            try:
                text = _request(client, "GET", f"{_TREASURY}/{year}/all", params={
                    "type": kind, "field_tdr_date_value": year, "_format": "csv"}).text
            except httpx.HTTPStatusError as e:
                if not (new_year and e.response.status_code == 404):
                    raise
                text = ""
            if text.strip() or not new_year:
                parts.append(parse_treasury(text, columns))
            time.sleep(0.3 if first else 0)
    return _merge(parts)


def _ofr(client: httpx.Client, today: date, first: bool) -> Points:
    return parse_ofr(_request(
        client, "GET", "https://www.financialresearch.gov/financial-stress-index/data/fsi.csv").text)


def _h10(client: httpx.Client, today: date, first: bool) -> Points:
    return parse_h10(_request(
        client, "GET", "https://www.federalreserve.gov/releases/h10/summary/jrxwtfb_nb.htm").text)


def _bls(client: httpx.Client, today: date, first: bool) -> Points:
    return parse_bls(_json(_request(
        client, "POST", "https://api.bls.gov/publicAPI/v2/timeseries/data/",
        json={"seriesid": list(_BLS), "startyear": str(today.year - 9), "endyear": str(today.year)})))


def _eia(client: httpx.Client, today: date, first: bool) -> Points:
    key = os.environ.get("EIA_API_KEY")
    if not key:
        raise NoKey("EIA_API_KEY is not set")
    return parse_eia(_json(_request(
        client, "GET", "https://api.eia.gov/v2/petroleum/pri/spt/data/", params={
            "api_key": key, "frequency": "daily", "data[0]": "value", "facets[series][]": "RWTC",
            "sort[0][column]": "period", "sort[0][direction]": "desc",
            "length": 5000 if first else 90})))


def _erp(client: httpx.Client, today: date, first: bool) -> Points:
    return parse_erp(_request(
        client, "GET", "https://pages.stern.nyu.edu/~adamodar/pc/implprem/ERPbymonth.xlsx").content)


def _news(client: httpx.Client, today: date, first: bool) -> Points:
    return parse_news(_request(
        client, "GET", "https://www.frbsf.org/wp-content/uploads/news_sentiment_data.xlsx").content)


# A monthly period is the first day of its month, and the value comes out weeks after the month ends.
_MONTHLY = 100
SOURCES: tuple[Source, ...] = (
    Source("US Treasury", (
        Series("treasury_10y", "10-year Treasury yield", "%", -2, 20, 8),
        Series("treasury_3m", "3-month Treasury yield", "%", -2, 20, 8),
        Series("real_10y", "10-year Treasury yield after inflation", "%", -5, 15, 8)), _treasury),
    Source("OFR stress index", (
        Series("credit_stress", "Credit stress (0 is normal)", "points", -10, 30, 14),), _ofr),
    Source("Federal Reserve H.10", (
        Series("dollar", "Broad US dollar index (2006 = 100)", "index", 50, 250, 18),), _h10),
    Source("Bureau of Labor Statistics", (
        Series("unemployment", "Unemployment rate", "%", 0, 40, _MONTHLY),
        Series("hourly_pay", "Average hourly pay", "$", 5, 200, _MONTHLY),
        Series("core_prices", "Core consumer prices", "index", 100, 2000, _MONTHLY),
        Series("input_prices", "Prices of processed inputs", "index", 50, 2000, _MONTHLY)), _bls),
    # The oil price went below zero in April 2020.
    Source("EIA oil price", (
        Series("oil", "WTI crude oil", "$ a barrel", -60, 500, 20),), _eia),
    Source("Damodaran equity premium", (
        Series("equity_premium", "Implied equity risk premium, ERP (T12m)", "fraction",
               0, 0.25, 50),), _erp),
    Source("SF Fed news sentiment", (
        Series("news_tone", "Tone of economic news (above 0 is positive)", "points",
               -5, 5, 18),), _news),
)
