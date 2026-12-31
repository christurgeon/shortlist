"""Where ideas come from: company results (Finnhub) and public interest (Wikipedia), with prices
from Alpaca. Tickers here use a dot for the share class (BRK.B)."""
from __future__ import annotations

import os
import re
import statistics
import time
from collections import defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import httpx

from .._util import is_finite_number, retry_wait
from ..cache_paths import repo_cache
from ..data.diskcache import read_json_cache, write_json_cache
from ..env import redact_secrets

_FINNHUB = "https://finnhub.io/api/v1/calendar/earnings"
_WIKIDATA = "https://query.wikidata.org/sparql"
_WIKIPEDIA = "https://en.wikipedia.org/w/api.php"
_HEADERS = {"User-Agent": "stock-idea-feed/1.0"}
# Wikimedia allows 10 requests a minute, and 200 with a contact in the User-Agent.
_WIKI_GAP_S, _WIKI_CONTACT_GAP_S = 6.5, 0.5
_TITLES = 50                    # per request, the API limit
_MAP_DAYS = 30                  # the ticker map changes slowly
_CALENDAR_DAYS = 2              # per request: a long busy window can lose rows without an error
_SYMBOLS = 500                  # per request
_HISTORY_DAYS = 45
_WEEK = 7
_MIN_COMPANIES = 100            # below this, the usual change of all companies is not reliable
_MIN_REVENUE = 25_000_000   # a surprise on very small sales says little
_CACHE = repo_cache("ideas")

# Companies on NYSE (Q13677) or Nasdaq (Q82059), with the listing still active.
_MAP_QUERY = """SELECT ?ticker ?title WHERE {
  VALUES ?exchange { wd:Q13677 wd:Q82059 }
  ?item p:P414 ?s . ?s ps:P414 ?exchange ; pq:P249 ?ticker .
  FILTER NOT EXISTS { ?s pq:P582 ?end }
  ?article schema:about ?item ; schema:isPartOf <https://en.wikipedia.org/> ; schema:name ?title .
}"""
_COMMON_WORDS = frozenset({
    "the", "of", "and", "inc", "incorporated", "corp", "corporation", "co", "company", "companies",
    "ltd", "limited", "plc", "llc", "lp", "sa", "nv", "ag", "holding", "holdings", "group", "trust",
    "international", "global", "american", "america", "united", "national", "first", "new", "de",
    "financial", "energy", "bancorp", "bank", "technologies", "technology", "systems", "industries",
    "services", "partners", "resources", "pharmaceuticals", "therapeutics"})


class LeadError(RuntimeError):
    """A source did not give usable data. The text is safe to print."""


class FormatChanged(LeadError):
    """The source answered, but without the data that it always has."""


@dataclass(frozen=True)
class Beat:
    """Results above the analysts' forecast. The surprises are fractions."""
    day: str
    eps: float
    sales: float
    after_close: bool = True


@dataclass(frozen=True)
class Interest:
    """Page views in the last week: the middle day's `views`, and their `ratio` to the expected number,
    which is the page's usual number times the change that all companies had."""
    ratio: float
    views: int


@dataclass
class Quote:
    price: float
    dollar_volume: float                                    # the middle day
    closes: list[tuple[str, float]] = field(default_factory=list)

    def change_since(self, beat: Beat) -> float | None:
        """The price change from the last close before the results. None without a later close."""
        before = [c for d, c in self.closes if d < beat.day or (beat.after_close and d == beat.day)]
        return (self.price / before[-1] - 1 if before and before[-1] and len(before) < len(self.closes)
                else None)


def get_json(url: str, params: dict, headers: dict | None = None, *, timeout: float = 60) -> Any:
    problem = ""
    for attempt in range(3):
        wait: float | None = 2.0 ** attempt if attempt < 2 else None
        try:
            r = httpx.get(url, params=params, headers={**_HEADERS, **(headers or {})}, timeout=timeout)
            if r.status_code == 200:
                return r.json()
            problem = f"HTTP {r.status_code}"
            wait = retry_wait(r.status_code, r.headers.get("retry-after"), attempt, 2)
        except (httpx.HTTPError, ValueError) as e:
            problem = redact_secrets(e) or type(e).__name__
        if wait is None:
            break
        time.sleep(wait)
    raise LeadError(f"{httpx.URL(url).host}: {problem}")


def _wiki_contact() -> str:
    """The URL or email that Wikimedia can use to reach the owner; "" when none is set."""
    contact = os.environ.get("WIKIMEDIA_CONTACT", "").strip()
    return contact if re.fullmatch(r"https?://[!-'*-~]+|[!-'*-~]+@[!-'*-~]+", contact) else ""


def _get_wiki(url: str, params: dict) -> Any:
    contact = _wiki_contact()
    return get_json(url, params, {"User-Agent": f"stock-idea-bot/1.0 ({contact})"} if contact else None)


# --- company results ---

def _surprise(actual: Any, forecast: Any) -> float | None:
    """The surprise as a fraction. None without a positive forecast: a ratio to a loss misleads."""
    if not (is_finite_number(actual) and is_finite_number(forecast)) or forecast <= 0:
        return None
    return actual / forecast - 1


def beats(rows: Iterable[dict], min_eps: float, min_sales: float) -> dict[str, Beat]:
    """The newest report of each company, when profit and sales both beat the forecast clearly."""
    newest: dict[str, dict] = {}
    for r in rows:
        if r.get("epsActual") is None or not r.get("symbol") or not r.get("date"):
            continue
        if r["date"] >= newest.get(r["symbol"], {}).get("date", ""):
            newest[r["symbol"]] = r
    out = {}
    for ticker, r in newest.items():
        eps = _surprise(r["epsActual"], r.get("epsEstimate"))
        sales = _surprise(r.get("revenueActual"), r.get("revenueEstimate"))
        if (eps is not None and sales is not None and eps >= min_eps and sales >= min_sales
                and r["revenueActual"] >= _MIN_REVENUE):
            # Without a time, the later start is the safe one: it cannot count a move before the results.
            out[ticker] = Beat(r["date"], eps, sales, after_close=r.get("hour") != "bmo")
    return out


def results(today: date, cfg: dict, *, get: Callable = get_json) -> dict[str, Beat]:
    key = os.environ.get("FINNHUB_API_KEY")
    if not key:
        raise LeadError("FINNHUB_API_KEY is not set")
    rows: list[dict] = []
    day = today - timedelta(days=int(cfg["results_days"]))
    while day <= today:
        end = min(day + timedelta(days=_CALENDAR_DAYS - 1), today)
        body = get(_FINNHUB, {"from": day.isoformat(), "to": end.isoformat()}, {"X-Finnhub-Token": key})
        rows += (body.get("earningsCalendar") if isinstance(body, dict) else None) or []
        day = end + timedelta(days=1)
    if not any(r.get("epsActual") is not None for r in rows):
        raise FormatChanged("the results calendar is empty")        # HTTP 200, also for a refused range
    return beats(rows, float(cfg["min_eps_beat"]), float(cfg["min_sales_beat"]))


# --- public interest ---

def name_words(name: str) -> list[str]:
    return [w for w in re.findall(r"[a-z0-9]+", name.lower().replace("'", "").replace("’", ""))
            if w not in _COMMON_WORDS]


def same_company(a: str, b: str) -> bool:
    """True when the first distinctive word of one name is in the other name."""
    x, y = name_words(a), name_words(b)
    return bool(x and y) and (x[0] in y or y[0] in x)


def article_map(companies: dict[str, str], today: date, *, get: Callable = _get_wiki,
                cache: "str | Path" = _CACHE) -> dict[str, str]:
    """{ticker: Wikipedia article} for the `companies` ({ticker: SEC name}). Wikidata keeps tickers
    of companies that are gone, so the article must have the name of today's owner of the ticker."""
    path = Path(cache) / "articles.json"
    saved = read_json_cache(path)
    if isinstance(saved, dict) and saved.get("day", "") > (today - timedelta(days=_MAP_DAYS)).isoformat():
        pairs = saved["pairs"]
    else:
        body = get(_WIKIDATA, {"query": _MAP_QUERY, "format": "json"})
        try:
            pairs = [[b["ticker"]["value"].strip().upper().replace("-", "."), b["title"]["value"]]
                     for b in body["results"]["bindings"]]
        except (KeyError, TypeError) as e:
            raise FormatChanged("Wikidata: unexpected answer") from e
        if len(pairs) < _MIN_COMPANIES:
            raise FormatChanged("Wikidata: too few companies")
        write_json_cache(path, {"day": today.isoformat(), "pairs": pairs})
    found: dict[str, set[str]] = defaultdict(set)
    for ticker, title in pairs:
        if ticker in companies and same_company(companies[ticker], title):
            found[ticker].add(title)
    return {t: next(iter(titles)) for t, titles in found.items() if len(titles) == 1}


def page_views(titles: list[str], today: date, *, get: Callable = _get_wiki, sleep: Callable = time.sleep,
               cache: "str | Path" = _CACHE) -> dict[str, list[int]]:
    """{article: daily views, oldest first} for about 60 days. Saved for the day, because a full read
    takes minutes."""
    path = Path(cache) / "views.json"
    saved = read_json_cache(path)
    out: dict[str, list[int]] = (saved["views"] if isinstance(saved, dict)
                                 and saved.get("day") == today.isoformat() else {})
    todo = [t for t in titles if t not in out]
    for i in range(0, len(todo), _TITLES):
        more: dict = {}
        batch = todo[i:i + _TITLES]
        out.update({t: [] for t in batch})                  # an article without data is not asked again
        while True:
            body = get(_WIKIPEDIA, {"action": "query", "prop": "pageviews", "pvipdays": 60, "redirects": 1,
                                    "format": "json", "formatversion": 2, "titles": "|".join(batch), **more})
            sleep(_WIKI_CONTACT_GAP_S if _wiki_contact() else _WIKI_GAP_S)
            query = body.get("query") if isinstance(body, dict) else None
            if not isinstance(query, dict):
                raise FormatChanged("Wikipedia: unexpected answer")
            asked = {x["to"]: x["from"] for k in ("normalized", "redirects") for x in query.get(k, [])}
            for page in query.get("pages", []):
                if page.get("pageviews"):
                    title = page["title"]
                    while title not in out and title in asked:
                        title = asked.pop(title)
                    out[title] = [v for _, v in sorted(page["pageviews"].items()) if v is not None]
            more = body.get("continue") or {}
            if not more:
                break
        write_json_cache(path, {"day": today.isoformat(), "views": out})
    return {t: out[t] for t in titles}


def rising(views: dict[str, list[int]], min_ratio: float, min_views: int) -> dict[str, Interest]:
    """The pages with unusual interest. The middle day of the week counts, so one busy day is not
    enough, and the change that all pages had (a holiday) is taken out. A page below its usual number
    never counts."""
    ratio, week = {}, {}
    for title, days in views.items():
        if len(days) < 5 * _WEEK:
            continue
        usual = statistics.median(days[:-_WEEK])
        if usual >= min_views:
            week[title] = int(statistics.median(days[-_WEEK:]))
            ratio[title] = week[title] / usual
    if len(ratio) < _MIN_COMPANIES:
        raise LeadError("Wikipedia: too few companies with page views")
    market = statistics.median(ratio.values())
    if market <= 0:
        raise LeadError("Wikipedia: page views are missing")
    return {t: Interest(r / market, week[t]) for t, r in ratio.items() if r > 1 and r / market >= min_ratio}


# --- prices ---

def quotes(tickers: Iterable[str], today: date, *, api: Any = None) -> dict[str, Quote]:
    """Daily prices to yesterday: the free plan does not give today's. Raises LeadError."""
    from ..data.alpaca_bars import AlpacaData, AlpacaError

    # One symbol that the service cannot read refuses the whole request.
    symbols = sorted({t for t in tickers if re.fullmatch(r"[A-Z]{1,5}(\.[A-Z])?", t)})
    day = (today - timedelta(days=1)).isoformat()
    end = f"{day}T23:00:00Z"        # a date alone ends at midnight in New York, which can be too recent for the plan
    out: dict[str, Quote] = {}
    try:
        api = api or AlpacaData()
        for i in range(0, len(symbols), _SYMBOLS):
            got = api.bars(symbols[i:i + _SYMBOLS], timeframe="1Day", end=end, asof=day, adjustment="all",
                           start=(today - timedelta(days=_HISTORY_DAYS)).isoformat())
            for symbol, bars in got.items():
                out[symbol] = Quote(bars[-1]["c"], statistics.median(b["c"] * b["v"] for b in bars),
                                    [(b["t"][:10], b["c"]) for b in bars])
    except AlpacaError as e:
        raise LeadError(f"Alpaca: {e}") from e
    return out
