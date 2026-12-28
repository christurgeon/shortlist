"""From leads to a few ideas: cheap checks first, then the filings, then the normal score."""
from __future__ import annotations

import os
import re
import sys
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, timedelta
from itertools import chain, zip_longest
from typing import Any

from ..env import redact_secrets
from . import leads, settings
from .leads import Beat, Interest, LeadError, Quote

_BATCH = 5                  # stocks scored at one time: limits the memory
_BATCH_GAP_S = 45.0         # about 8 Finnhub calls a stock, and 60 a minute are allowed
_STALE_DAYS = 7
_ANNUAL_DAYS = 500          # a yearly report plus a late one
_DEAL_DAYS = 270
_MAX_PER_INDUSTRY = 1
_HUGE = 200e9               # already a large part of an index fund
_MAX_HUGE = 1
_EXCHANGES = frozenset({"NYSE", "Nasdaq"})
# Filings about the sale of the company: the price then follows the offer.
_DEAL_FORMS = frozenset({"DEFM14A", "PREM14A", "DEFM14C", "PREM14C", "SC TO-T", "SC 14D9", "SC 13E3"})
_OFFER_FORMS = frozenset({"SC TO-T", "SC 13E3"})     # the buyer has them in its list too
# {n} is the first word of the company name. A purchase of shares or of one unit is not a sale of the company.
_DEAL_NEWS = "|".join((
    r"\b{n}s?\b.{{0,25}}\bto be (acquired|bought|taken private)\b",
    r"\b{n}s?\b.{{0,25}}\b(go(es|ing)?[- ]private|taken private|sell itself)\b",
    r"\b{n}s?\b.{{0,50}}\b(takeover|buyout|acquisition)\b.{{0,20}}\b(by|from)\b",
    r"\btak(e|es|ing) {n}\b.{{0,20}}\bprivate\b",
    r"\b(acquires?|acquiring|buyout of|takeover of|acquisition of|merger with|(agrees|deal|offer|bid|talks) to buy)"
    r" (the )?{n}\b{whole}",
    r"\b(buys?|buying) (the )?{n}\b{whole}.{{0,30}}(\bfor|\bin an?|\bin) (about |nearly )?\$",
))
_WHOLE = (r"(?!( (inc|corp|co|company|group)\b\.?)? (stakes?|shares?|stock|bonds?|debt|units?|business|brands?|division|"
          r"assets|plants?|stores?)\b)")
_NEWS_WAIT_S = 60           # the news use the same minute limit as the score
# Advisory flags in the score, but reason enough not to suggest a stock that nobody asked about.
_BAD_FLAGS = frozenset({"restatement_8k", "listing_deficiency", "late_filing", "altman_distress",
                        "beneish_manipulation", "auditor_change", "cash_burn"})
NO_SEC_DATA = "no SEC data in the score"
NO_MARKET_VALUE = "no market value"
_MAX_FAILURES = 3           # SEC requests that fail in a row: the service is down


@dataclass
class Lead:
    ticker: str
    beat: Beat | None = None
    since: float | None = None          # price change since the results, minus the market's
    interest: Interest | None = None
    industry: str = ""                  # SEC words, for example "Retail-Eating Places"
    sic: str = ""

    @property
    def sources(self) -> list[str]:
        return [n for n, x in (("results", self.beat), ("interest", self.interest)) if x]


@dataclass
class Idea:
    lead: Lead
    card: Any                           # models.ScoreCard
    news: Any = None                    # research.models.NewsItem


@dataclass
class Found:
    ideas: list[Idea] = field(default_factory=list)
    gaps: list[str] = field(default_factory=list)       # what could not be checked, in plain words
    rows: list[dict] = field(default_factory=list)      # for state.record


def _log(what: str, e: object) -> None:
    print(f"ideas: {what}: {redact_secrets(e)}", file=sys.stderr)


def tradable(q: Quote | None, today: date, cfg: dict) -> bool:
    return (q is not None and q.price >= cfg["min_price"] and q.dollar_volume >= cfg["min_dollar_volume"]
            and q.closes[-1][0] >= (today - timedelta(days=_STALE_DAYS)).isoformat())


def rank_leads(beats: dict[str, Beat], interest: dict[str, Interest], prices: dict[str, Quote],
               spy: Quote) -> list[Lead]:
    """Stocks with both reasons first, then the two sources in turn. Results count only when the
    stock did better than the market since then. The size of a surprise counts up to 10%, because
    a very large one is often a one-time effect."""
    found: dict[str, Lead] = {}
    for t, beat in beats.items():
        own, market = prices[t].change_since(beat), spy.change_since(beat)
        if own is not None and market is not None and own > market:
            found[t] = Lead(t, beat=beat, since=own - market)
    for t, i in interest.items():
        found.setdefault(t, Lead(t)).interest = i
    both = [x for x in found.values() if len(x.sources) == 2]
    a = sorted((x for x in found.values() if x.beat and not x.interest),
               key=lambda x: (-min(x.beat.sales, 0.10), -min(x.beat.eps, 0.50), x.ticker))   # type: ignore[union-attr]
    b = sorted((x for x in found.values() if x.interest and not x.beat),
               key=lambda x: (-x.interest.ratio, x.ticker))                                  # type: ignore[union-attr]
    return both + [x for x in chain.from_iterable(zip_longest(a, b)) if x]


def one_ticker(articles: dict[str, str], companies: dict[str, tuple[str, int]],
               prices: dict[str, Quote]) -> dict[str, str]:
    """{article: ticker}, with the most traded share class. An article that two companies claim is
    left out."""
    owners: dict[str, set[int]] = {}
    out: dict[str, str] = {}
    for t in sorted(articles, key=lambda t: prices[t].dollar_volume):
        owners.setdefault(articles[t], set()).add(companies[t][1])
        out[articles[t]] = t
    return {a: t for a, t in out.items() if len(owners[a]) == 1}


def filing_problem(sub: dict, today: date) -> str | None:
    """Why the SEC filing list rules a company out, or None. /deep needs a 10-K."""
    recent = (sub.get("filings") or {}).get("recent") or {}
    forms, days = recent.get("form") or [], recent.get("filingDate") or []
    numbers = recent.get("fileNumber") or [""] * len(forms)
    filed = list(zip(forms, days, strict=False))
    if not _EXCHANGES & set(sub.get("exchanges") or []):
        return "not on a main US exchange"
    if not any(f == "10-K" and d >= (today - timedelta(days=_ANNUAL_DAYS)).isoformat() for f, d in filed):
        return "no recent 10-K"
    first = (today - timedelta(days=_DEAL_DAYS)).isoformat()
    for form, day, number in zip(forms, days, numbers, strict=False):
        form = form.removesuffix("/A")
        # Without a file number, the company made the offer: it is the buyer.
        if form in _DEAL_FORMS and day >= first and (number or form not in _OFFER_FORMS):
            return "a sale of the company"
    return None


def sale_news(headline: str, name: str) -> bool:
    """True when the headline says that somebody buys this company."""
    words = leads.name_words(name)
    if not words:
        return False
    text = headline.replace("'", "").replace("’", "")       # as in name_words
    return re.search(_DEAL_NEWS.format(n=re.escape(words[0]), whole=_WHOLE), text, re.I) is not None


def _has_statements(card: Any) -> bool:
    """False when the hard filters had no financial statements to look at. The SIC code is a separate
    request, so it proves nothing about them. The cash filter does not apply to a bank."""
    m = card.metrics
    if m is None or not m.sic:
        return False
    no_cash_filter = any(a["field"] == "fcf_yield" and a["reason"] == "inapplicable" for a in card.abstentions)
    return m.fcf_positive is not None or (no_cash_filter and m.revenue_growth_persistence is not None)


def score_problem(card: Any, cfg: dict, min_cap: float) -> str | None:
    if not _has_statements(card):
        return NO_SEC_DATA
    if not card.passed:
        return "a hard filter"
    if card.metrics.market_cap is None:
        return NO_MARKET_VALUE
    if card.metrics.market_cap < min_cap:
        return "too small"
    if bad := _BAD_FLAGS & set(card.flags):
        return f"warning: {', '.join(sorted(bad))}"
    return None if card.composite >= cfg["min_score"] else "a low score"


def choose(ideas: list[Idea], n: int, check: Callable[[Idea], bool]) -> list[Idea]:
    """At most `n`: two reasons before one, then the higher score. Each source gets a place when it has
    a stock, and no industry comes twice. `check` is the last, costly test."""
    order = sorted(ideas, key=lambda x: (-len(x.lead.sources), -x.card.composite))
    industries: Counter = Counter()
    huge, out, seen = 0, [], set()

    def add(idea: Idea) -> bool:
        nonlocal huge
        if id(idea) in seen:
            return False
        big, group = idea.card.metrics.market_cap > _HUGE, idea.lead.sic[:2] or idea.lead.ticker
        if industries[group] >= _MAX_PER_INDUSTRY or (big and huge >= _MAX_HUGE):
            return False
        seen.add(id(idea))
        if not check(idea):
            return False
        industries[group] += 1
        huge += big
        out.append(idea)
        return True

    for source in dict.fromkeys(s for x in order for s in x.lead.sources):      # the best stock's first
        if len(out) < n and not any(source in x.lead.sources for x in out):
            any(add(x) for x in order if source in x.lead.sources)
    for idea in order:
        if len(out) >= n:
            break
        add(idea)
    return out


def _companies() -> dict[str, tuple[str, int]]:
    """{ticker: (SEC name, SEC number)}."""
    from ..edgar.cik_tickers import load_raw_company_tickers
    identity = os.environ.get("SEC_IDENTITY", "")
    raw = load_raw_company_tickers(identity) if identity else {}
    return {str(r["ticker"]).upper().replace("-", "."): (str(r["title"]), int(r["cik_str"])) for r in raw.values()}


def _submissions(cik: int) -> dict:
    from ..edgar.thirteenf import fetch_submissions
    return fetch_submissions(cik, os.environ.get("SEC_IDENTITY", ""))


def _screen(tickers: list[str], config: dict, cfg: dict) -> list:
    from ..screen import run_harness
    cards = []
    for i in range(0, len(tickers), _BATCH):
        start = time.monotonic()
        cards += run_harness(tickers[i:i + _BATCH], cfg["sources"], config)
        if i + _BATCH < len(tickers):
            time.sleep(max(0.0, _BATCH_GAP_S - (time.monotonic() - start)))
    return cards


def _news(card: Any, config: dict) -> Any:
    from ..research.news import UNAVAILABLE, fetch_section
    section = fetch_section(card, config)
    if section.status == UNAVAILABLE:
        time.sleep(_NEWS_WAIT_S)
        section = fetch_section(card, config)
    return section


def _with_filings(found: list[Lead], companies: dict[str, tuple[str, int]], today: date, most: int,
                  submissions_fn: Callable[[int], dict], gaps: list[str]) -> list[Lead]:
    """The first `most` leads that the SEC filing list does not rule out. Adds what it could not read to `gaps`."""
    ranked: list[Lead] = []
    unread = in_a_row = 0
    for lead in found:
        if len(ranked) >= most or in_a_row == _MAX_FAILURES:
            break
        try:
            sub = submissions_fn(companies[lead.ticker][1])
        except Exception as e:  # noqa: BLE001 — one company must not stop the others
            _log(f"filings of {lead.ticker}", e)
            unread += 1
            in_a_row += 1
            continue
        in_a_row = 0
        if problem := filing_problem(sub, today):
            _log(lead.ticker, problem)
            continue
        lead.industry, lead.sic = str(sub.get("sicDescription") or ""), str(sub.get("sic") or "")
        ranked.append(lead)
    if in_a_row == _MAX_FAILURES:
        gaps.append("most SEC filings, because the SEC service did not answer")
    elif unread:
        gaps.append(f"the SEC filings of {unread} {'company' if unread == 1 else 'companies'}")
    return ranked


def find(config: dict, today: date, known: set[str], progress: Callable[[str], None] = lambda _t: None, *,
         companies_fn=_companies, results_fn=leads.results, map_fn=leads.article_map,
         views_fn=leads.page_views, quotes_fn=leads.quotes, submissions_fn=_submissions,
         screen_fn=_screen, news_fn=_news) -> Found:
    """The ideas for today. `known` has the tickers to leave out. One lead source can fail and becomes
    a gap; without both, or without the company list or the prices, this raises LeadError."""
    cfg, out = settings(config), Found()
    companies = companies_fn()
    if not companies:
        raise LeadError("the SEC company list is not available")
    known_ciks = {companies[t][1] for t in (x.replace("-", ".") for x in known) if t in companies}
    companies = {t: c for t, c in companies.items() if c[1] not in known_ciks}     # with the other share classes

    progress("Looking for stock ideas: reading new company results…")
    beats: dict[str, Beat] = {}
    articles: dict[str, str] = {}
    try:
        beats = {t: b for t, b in results_fn(today, cfg).items() if t in companies}
    except LeadError as e:
        _log("results", e)
        out.gaps.append("new company results")
    try:
        articles = map_fn({t: n for t, (n, _) in companies.items()}, today)
    except LeadError as e:
        _log("articles", e)
        out.gaps.append("public interest (Wikipedia)")
    if len(out.gaps) == 2:
        raise LeadError("no lead source answered")

    prices = quotes_fn({*beats, *articles, "SPY"}, today)
    if "SPY" not in prices:
        raise LeadError("no price for the market (SPY)")
    beats = {t: b for t, b in beats.items() if tradable(prices.get(t), today, cfg)}
    articles = {t: a for t, a in articles.items() if tradable(prices.get(t), today, cfg)}

    interest: dict[str, Interest] = {}
    if articles:
        progress("Looking for stock ideas: reading what people look up on Wikipedia. This takes some minutes…")
        try:
            by_page = one_ticker(articles, companies, prices)
            found = leads.rising(views_fn(list(by_page), today), cfg["min_interest"], cfg["min_views"])
            interest = {by_page[a]: i for a, i in found.items()}
        except LeadError as e:
            _log("page views", e)
            out.gaps.append("public interest (Wikipedia)")
            if len(out.gaps) == 2:
                raise LeadError("no lead source answered") from e

    ranked = _with_filings(rank_leads(beats, interest, prices, prices["SPY"]), companies, today,
                           cfg["max_scored"], submissions_fn, out.gaps)

    good: list[Idea] = []
    missing: Counter = Counter()
    if ranked:
        progress(f"Looking for stock ideas: scoring {len(ranked)} stocks…")
        by_ticker = {x.ticker: x for x in ranked}
        min_cap = float((config.get("gates") or {}).get("min_market_cap") or 0)
        for card in screen_fn(list(by_ticker), config, cfg):
            if problem := score_problem(card, cfg, min_cap):
                _log(card.ticker, problem)
                missing[problem] += 1
            else:
                good.append(Idea(by_ticker[card.ticker], card))
        for problem, what in ((NO_SEC_DATA, "the SEC numbers"), (NO_MARKET_VALUE, "the market value")):
            if missing[problem]:
                out.gaps.append(f"{what} of {missing[problem]} of {len(ranked)} stocks")

    being_sold: set[str] = set()

    def check(idea: Idea) -> bool:
        section = news_fn(idea.card, config)
        if section.status == "unavailable":
            out.gaps.append(f"the news about {idea.card.ticker}")
        if any(sale_news(x.headline, companies[idea.card.ticker][0]) for x in section.items):
            _log(idea.card.ticker, "news about a sale of the company")
            being_sold.add(idea.card.ticker)
            return False
        idea.news = max(section.items, key=lambda x: (x.reports, x.date), default=None)
        return True

    out.ideas = choose(good, cfg["max_ideas"], check)
    sent = {x.card.ticker for x in out.ideas}
    out.rows = [{"day": today.isoformat(), "ticker": x.card.ticker, "sent": x.card.ticker in sent,
                 "sources": x.lead.sources, "score": round(x.card.composite, 1),
                 "price": prices[x.card.ticker].price, "spy": prices["SPY"].price,
                 "price_day": prices["SPY"].closes[-1][0]}
                for x in good if x.card.ticker not in being_sold]
    return out
