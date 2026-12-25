from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Any, Optional

from ..._util import from_millions as _mm
from ..._util import pct as _pct
from ..._util import utc_today
from ..models import (
    Analyst,
    Earnings,
    Fundamentals,
    Insider,
    NewsFlow,
    Price,
    Profile,
    SourceResult,
    TickerSnapshot,
)
from .base import _fetch_sections, _KeyedHttpSource

# News-flow windows (fixed priors; only the flag thresholds in config are tunable).
_NEWS_LOOKBACK_DAYS = 30   # company-news fetch window
_NEWS_RECENT_DAYS = 7      # recent vs prior bucket size
# Free-tier company-news returns only the ~250 newest articles. For a busy name the cap
# can cover only the recent window, which makes the prior bucket a false 0.
_NEWS_TRUNCATE_AT = 240    # a list this long is almost certainly capped


class FinnhubSource(_KeyedHttpSource):
    name = "finnhub"
    BASE = "https://finnhub.io/api/v1"
    _AUTH_HEADER = "X-Finnhub-Token"
    _ENV_VAR = "FINNHUB_API_KEY"
    _PROVIDER = "finnhub"

    def __init__(self, api_key: Optional[str] = None, timeout: float = 15.0, *, cache=None):
        super().__init__(api_key, timeout, cache=cache)
        self._max_retries = 2

    async def fetch(self, ticker: str) -> SourceResult:
        res = SourceResult(source=self.name)
        today = utc_today()
        calls = {
            "profile": ("stock/profile2", {"symbol": ticker}),
            "quote": ("quote", {"symbol": ticker}),
            "metric": ("stock/metric", {"symbol": ticker, "metric": "all"}),
            "recommendation": ("stock/recommendation", {"symbol": ticker}),
            "insider_sentiment": ("stock/insider-sentiment", {
                "symbol": ticker,
                "from": (today - timedelta(days=183)).isoformat(), "to": today.isoformat()}),
            "news": ("company-news", {
                "symbol": ticker,
                "from": (today - timedelta(days=_NEWS_LOOKBACK_DAYS)).isoformat(),
                "to": today.isoformat()}),
            "earnings": ("stock/earnings", {"symbol": ticker}),
            # The 120d reach-back lets a past announcement (epsActual) land in the payload,
            # which is _earnings' preferred SUE anchor. The free tier returns no past
            # entries, so the bridge falls back to the EDGAR 10-Q/10-K filed date.
            "earnings_calendar": ("calendar/earnings", {
                "symbol": ticker,
                "from": (today - timedelta(days=120)).isoformat(),
                "to": (today + timedelta(days=90)).isoformat()}),
        }
        await _fetch_sections(res, self._get, calls)
        res.partial = _normalize_finnhub(ticker, res.raw)
        return res


def _insider_sentiment(rows: list, ref: Optional[date] = None) -> Optional[float]:
    """Mean monthly MSPR of the current month and the six before it, scaled to [-1, 1].
    None without a row. Filter here: Finnhub returns whole calendar years, whatever
    `from` and `to` say."""
    today = ref or utc_today()
    this_month = today.year * 12 + today.month
    msprs = [r["mspr"] for r in rows if r.get("mspr") is not None
             and 0 <= this_month - (r["year"] * 12 + r["month"]) <= 6]
    return max(-1.0, min(1.0, sum(msprs) / len(msprs) / 100.0)) if msprs else None


def _news_flow(articles: list, ref: Optional[date] = None) -> NewsFlow:
    """Bucket Finnhub company-news articles into recent/prior/window counts by
    article `datetime` (unix seconds) vs a reference date. Pure."""
    today = ref or utc_today()
    recent_cut = today - timedelta(days=_NEWS_RECENT_DAYS)
    prior_cut = today - timedelta(days=2 * _NEWS_RECENT_DAYS)
    recent = prior = window = 0
    latest: Optional[date] = None
    oldest: Optional[date] = None
    for a in articles:
        ts = a.get("datetime")
        if not ts:
            continue
        if ts > 1e12:        # tolerate a millisecond feed (Finnhub sends seconds)
            ts = ts / 1000
        try:
            d = datetime.fromtimestamp(ts, tz=timezone.utc).date()
        except (TypeError, ValueError, OSError):
            continue
        window += 1
        if latest is None or d > latest:
            latest = d
        if oldest is None or d < oldest:
            oldest = d
        if d >= recent_cut:
            recent += 1
        elif d >= prior_cut:
            prior += 1
    # `capped`: the list hit the free-tier cap. `prior_unreliable`: the cap also ate
    # the prior window, so its 0 is false and is blanked. truncated == capped.
    capped = window >= _NEWS_TRUNCATE_AT
    prior_unreliable = capped and oldest is not None and oldest > prior_cut
    return NewsFlow(
        as_of=today.isoformat(), count_recent=recent,
        count_prior=None if prior_unreliable else prior,
        count_window=window, latest_dt=latest.isoformat() if latest else None,
        truncated=capped)


def _earnings(rows: list, calendar: Optional[dict], ref: Optional[date] = None) -> Earnings:
    """Build an Earnings section from Finnhub `stock/earnings` rows (newest-first)
    and a `calendar/earnings` payload. Pure. surprisePercent is already in percent."""
    today = ref or utc_today()
    # Sort so correctness does not depend on Finnhub's ordering.
    ordered = sorted((rows or []), key=lambda r: r.get("period") or "", reverse=True)
    surprises = [r.get("surprisePercent") for r in ordered
                 if isinstance(r.get("surprisePercent"), (int, float))]
    beats = sum(1 for s in surprises if s > 0) if surprises else None
    # Next report = earliest calendar entry today or later with no actual yet. The >= keeps
    # a same-day after-close print.
    next_date = None
    cal = (calendar or {}).get("earningsCalendar") or []
    future = sorted(d["date"] for d in cal
                    if d.get("date") and d["date"] >= today.isoformat()
                    and d.get("epsActual") is None)
    if future:
        next_date = future[0]
    # last_report_date approximates the latest announcement date for the SUE leg.
    # `stock/earnings` rows carry only the quarter-end `period`, so prefer past
    # `calendar/earnings` entries (true `date` plus an `epsActual`). Fallback when the
    # calendar has none (always on the free tier): the latest quarter-end, a weaker proxy
    # that overstates staleness. `last_report_date_estimated` marks it so the bridge can
    # refine with the EDGAR filed date without degrading a true announcement date.
    last_report_date = None
    estimated = True
    past = sorted(d["date"] for d in cal
                  if d.get("date") and d["date"] <= today.isoformat()
                  and d.get("epsActual") is not None)
    if past:
        last_report_date = past[-1]
        estimated = False
    elif ordered:
        last_report_date = ordered[0].get("period") or None
    return Earnings(
        as_of=today.isoformat(), recent_surprise_pcts=surprises,
        quarters=len(surprises) or None, beats=beats,
        last_surprise_pct=surprises[0] if surprises else None, next_date=next_date,
        last_report_date=last_report_date, last_report_date_estimated=estimated)


def _rating_month(row: dict) -> Optional[tuple[int, int]]:
    """(year, month) for a recommendation row, or None when unusable for ordering."""
    p = row.get("period")
    if not isinstance(p, str) or len(p) < 7:
        return None
    try:
        return int(p[:4]), int(p[5:7])
    except ValueError:
        return None


def _rating_trend(trend: Optional[list]) -> Optional[Analyst]:
    """Levels from the newest period plus the revision across the whole window.

    Rows are ordered by `period`, not payload order: Finnhub's ordering is undocumented
    and a reversed payload would invert every delta's sign. Rows with no usable period
    cannot be ordered, so the drift abstains (levels still come from the first row).
    """
    if not isinstance(trend, list) or not trend:
        return None

    def _counts(r):
        return ((r.get("strongBuy") or 0) + (r.get("buy") or 0),
                r.get("hold"),
                (r.get("sell") or 0) + (r.get("strongSell") or 0))

    dated = sorted(((ym, r) for r in trend if (ym := _rating_month(r))),
                   key=lambda t: t[0])
    if len(dated) < 2:
        buy, hold, sell = _counts(trend[0])
        return Analyst(buy=buy, hold=hold, sell=sell)

    (oy, om), old = dated[0]
    (ny, nm), new = dated[-1]
    buy, hold, sell = _counts(new)
    old_buy, old_hold, old_sell = _counts(old)
    return Analyst(
        buy=buy, hold=hold, sell=sell,
        rating_months=(ny - oy) * 12 + (nm - om),
        buy_delta=buy - old_buy,
        hold_delta=(hold or 0) - (old_hold or 0),
        sell_delta=sell - old_sell,
    )


def _normalize_finnhub(ticker: str, raw: dict[str, Any]) -> TickerSnapshot:
    snap = TickerSnapshot(ticker=ticker)
    p = raw.get("profile") or {}
    if p:
        # `marketCapitalization` is in the issuer's native currency, but market_cap feeds the
        # insider denominator and the `below_min_mktcap` gate, which assume dollars. The gate
        # trips only below the floor, so an inflated non-USD cap silently passes. Abstain
        # rather than convert: no FX source exists here, and FMP (USD) outranks Finnhub.
        cur = (p.get("currency") or "").strip().upper()
        snap.profile = Profile(
            name=p.get("name"), industry=p.get("finnhubIndustry"),
            exchange=p.get("exchange"), currency=p.get("currency"),
            country=p.get("country"),
            market_cap=_mm(p.get("marketCapitalization")) if cur == "USD" else None,
        )
    m = (raw.get("metric") or {}).get("metric", {})
    if m:
        usd = (p.get("currency") or "").strip().upper() == "USD"
        # Finnhub publishes no ROIC, so `roic` stays None. Its `roiTTM` is Return on
        # Investment, not ROIC: it overstates and has no multi-year average. `bridge.py`
        # computes ROIC from statements instead.
        # Evidence: docs/audits/2026-08-10-roic-proxy-and-edgar-equity-design.md.
        snap.fundamentals = Fundamentals(
            roe=_pct(m.get("roeTTM")), roic=None,
            gross_margin=_pct(m.get("grossMarginTTM")),
            net_margin=_pct(m.get("netProfitMarginTTM")),
            debt_to_equity=m.get("totalDebt/totalEquityQuarterly"),
            current_ratio=m.get("currentRatioQuarterly"),
            eps_ttm=m.get("epsTTM") if usd else None,
            eps_last_year=m.get("epsAnnual") if usd else None,
        )
    sentiment = _insider_sentiment((raw.get("insider_sentiment") or {}).get("data") or [])
    if sentiment is not None:
        snap.insider = Insider(sentiment_mspr=sentiment)
    analyst = _rating_trend(raw.get("recommendation"))
    if analyst is not None:
        snap.analyst = analyst
    q = raw.get("quote") or {}
    if q.get("c"):
        snap.price = Price(price=q["c"])
    news = raw.get("news")
    if isinstance(news, list):          # present, even if empty -> a real 0-count fact
        # Buckets against utc_today(); on a cache hit this relies on the from/to dates
        # being in the cache key.
        snap.news = _news_flow(news)
    er = raw.get("earnings")
    if isinstance(er, list):            # present (even empty) -> a real Earnings fact
        snap.earnings = _earnings(er, raw.get("earnings_calendar"))
    return snap
