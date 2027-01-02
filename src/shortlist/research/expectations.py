"""Lines that CODE adds to the "Industry and expectations" section: the matching consensus,
vendor multiples, base rates and industry data. The model sees only the base rate, in the
price-implied growth line of the prompt (research/prompt.py).

`add_context` never raises; a failed source only costs its own line.
"""
from __future__ import annotations

import bisect
import json
import os
import statistics
import threading
from datetime import timedelta
from pathlib import Path
from typing import Any, Callable, NamedTuple, Optional

from .._util import finite_number, run_with_deadline, utc_today
from .abstain import log_abstain
from .consensus import _date, _money, num
from .industry import GuidanceRow, IndustrySection

_TABLE_PATH = Path(__file__).resolve().parents[1] / "growth_base_rates.json"
MASKED_BUCKETS = ("reit", "insurer", "financials")
REVENUE_EDGES = [1e8, 1e9, 5e9, 1e10, 5e10]
GROWTH_EDGES = [0.0, 0.05, 0.10, 0.20, 0.40]
_MIN_FIRM_YEARS = 100
_MATCH_DAYS = 10
_MIN_PEERS = 3
_HISTORY_QUARTERS = 20
_MIN_HISTORY = 8
_HORIZONS = {"quarter": "fiscal quarter", "year": "fiscal year"}


# ---------------------------------------------------------------- consensus

def match_consensus(rows: list[GuidanceRow], estimates: list[dict]) -> None:
    """Set `consensus` on each row that has an estimate for the same fiscal period. The vendor
    estimates adjusted EPS, so GAAP EPS gets none. No gap is computed: the two can be on
    different bases."""
    for g in rows:
        fields = {"revenue": "revenue_estimate_average", "eps_adjusted": "eps_estimate_average"}
        end = _date(g.period_end)
        if g.kind not in fields or g.period_type not in _HORIZONS or end is None:
            continue
        for e in estimates:
            ends = _date(e.get("date"))
            value = num(e.get(fields[g.kind]))
            if (e.get("horizon") == _HORIZONS[g.period_type] and ends is not None
                    and abs((ends - end).days) <= _MATCH_DAYS and value is not None):
                g.consensus = _money(value) if g.kind == "revenue" else f"${value:.2f}"
                break


# ---------------------------------------------------------------- vendor multiples

def usable_body(body: Any, ticker: str) -> Optional[dict]:
    """A `stock/metric` body, or None when it is for another listing (a foreign company
    answers under its home symbol)."""
    if not isinstance(body, dict) or not isinstance(body.get("metric"), dict):
        return None
    sym = body.get("symbol")
    return None if isinstance(sym, str) and sym.upper() != ticker.upper() else body


def _metric(body: Optional[dict], name: str) -> Optional[float]:
    return finite_number((body or {}).get("metric", {}).get(name))


def _history(body: Optional[dict], name: str) -> list[float]:
    """The latest quarters of a vendor series, newest first."""
    quarterly = ((body or {}).get("series") or {}).get("quarterly") or {}
    rows = [(str(r.get("period")), v) for r in (quarterly.get(name) or [])
            if isinstance(r, dict) and (v := finite_number(r.get("v"))) is not None]
    return [v for _, v in sorted(rows, reverse=True)[:_HISTORY_QUARTERS]]


def multiples_lines(ticker: str, companies: list[str],
                    get: Callable[[str], Optional[dict]]) -> list[str]:
    """Vendor forward P/E against the same companies, and the company's own history."""
    own = get(ticker)
    out = []
    forward = _metric(own, "forwardPE")
    others = [v for t in companies if (v := _metric(get(t), "forwardPE")) is not None and v > 0]
    if forward is not None and forward > 0 and len(others) >= _MIN_PEERS:
        out.append(f"Forward P/E (Finnhub): {forward:.1f}x; median of {len(others)} "
                   f"of the companies above {statistics.median(others):.1f}x.")
    pe, past = _metric(own, "peTTM"), [v for v in _history(own, "peTTM") if v > 0]
    if pe is not None and pe > 0 and len(past) >= _MIN_HISTORY:
        out.append(f"P/E on trailing earnings (Finnhub): {pe:.1f}x now; {min(past):.1f}x to "
                   f"{max(past):.1f}x at the last {len(past)} quarter ends with a profit.")
    roic = _history(own, "roicTTM")
    if len(roic) >= _MIN_HISTORY:
        out.append(f"ROIC, trailing 12 months (Finnhub's definition): {roic[0]:.1%} now; "
                   f"{min(roic):.1%} to {max(roic):.1%} over the last {len(roic)} quarters.")
    return out


def _vendor_bodies(ticker: str, companies: list[str], config: Optional[dict], *,
                   transport: Any = None) -> dict[str, Optional[dict]]:
    """{ticker: usable body or None}, through the peer section's request budget. {} without a
    key. Past the deadline, the rest are None."""
    import httpx

    from . import peers
    key = os.environ.get("FINNHUB_API_KEY")
    if not key:
        return {}
    cfg = {**peers.config_block(config), "max_calls": len(companies) + 1}
    stop = threading.Event()
    timer = threading.Timer(peers.MAX_DEADLINE_S, stop.set)
    timer.daemon = True
    timer.start()
    out: dict[str, Optional[dict]] = {}
    try:
        with httpx.Client(timeout=peers._REQUEST_TIMEOUT_S, transport=transport,
                          headers={"X-Finnhub-Token": key}) as client:
            vendor = peers._Vendor(client, cfg, stop)
            for t in (ticker, *companies):
                symbol = t.replace("-", ".")          # SEC writes BRK-B, Finnhub BRK.B
                try:
                    out[t] = usable_body(
                        vendor.get("/stock/metric", {"symbol": symbol, "metric": "all"}), symbol)
                except Exception:  # noqa: BLE001 — one company must not cost the rest
                    out[t] = None
    finally:
        timer.cancel()
    return out


# ---------------------------------------------------------------- base rates

def revenue_class(revenue: float) -> int:
    """0 is under the first edge."""
    return bisect.bisect_right(REVENUE_EDGES, revenue)


def growth_class(growth: float) -> int:
    """0 is a decline."""
    return bisect.bisect_right(GROWTH_EDGES, growth)


def _class_text(i: int, edges: list[float], show: Callable[[float], str]) -> str:
    if i == 0:
        return f"under {show(edges[0])}"
    return f"over {show(edges[-1])}" if i == len(edges) else f"{show(edges[i - 1])} to {show(edges[i])}"


def table_source() -> str:
    """The text of the committed table, or "" when it cannot be read. The brief cache key
    hashes it, so it must not raise."""
    try:
        return _TABLE_PATH.read_text()
    except (OSError, ValueError):
        return ""


def load_base_rates() -> dict:
    """The committed table, or {} when it cannot be read."""
    try:
        table = json.loads(table_source())
    except ValueError:
        return {}
    return table if isinstance(table, dict) else {}


def base_rate_line(revenue: Optional[float], growth: Optional[float], bucket: Optional[str],
                   table: dict) -> str:
    """What similar companies did next, or "" outside the table's coverage. A thin class falls
    back to the same growth over all sizes."""
    if revenue is None or growth is None or bucket in MASKED_BUCKETS:
        return ""
    size, now = revenue_class(revenue), growth_class(growth)
    if size == 0:
        return ""
    size_text = _class_text(size, REVENUE_EDGES, lambda v: _money(v).replace(".0", ""))
    who = "revenue " + (size_text if size_text.startswith("over") else f"of {size_text}")
    cell = (table.get("cells") or {}).get(f"{size}|{now}")
    if not cell or cell[0] < _MIN_FIRM_YEARS:
        who = f"revenue over {_money(REVENUE_EDGES[0]).replace('.0', '')}"
        cell = (table.get("growth") or {}).get(str(now))
    if not cell or cell[0] < _MIN_FIRM_YEARS:
        return ""
    n, low, median, high = cell
    grew = ("had a decline" if now == 0 else
            f"grew {_class_text(now, GROWTH_EDGES, lambda v: f'{v:.0%}')}")
    return (f"Base rate: companies with {who} that {grew} in a year ({n:,} firm-years) had median "
            f"growth of {median:.0%} in the next year. One in ten was below {low:.0%} and one in "
            f"ten was above {high:.0%}. This counts only companies that still reported the next "
            "year, and it includes growth from acquisitions.")


def _last_growth(card: Any) -> tuple[Optional[float], Optional[float]]:
    """(latest fiscal-year revenue, its growth) from two consecutive fiscal years."""
    if getattr(card.metrics, "foreign_currency", None):
        return None, None       # the base rates are in dollar size classes
    rows = [(d, r["revenue"]) for r in (card.metrics.financial_series or [])
            if (d := _date(r.get("period_end"))) is not None and r.get("revenue")]
    rows.sort(reverse=True)
    if len(rows) < 2 or rows[1][1] <= 0 or not 330 <= (rows[0][0] - rows[1][0]).days <= 400:
        return None, None
    return rows[0][1], rows[0][1] / rows[1][1] - 1


def card_base_rate(card: Any) -> str:
    """`base_rate_line` for one ScoreCard's latest fiscal year. Never raises: a bad table must
    not cost the brief."""
    try:
        return base_rate_line(*_last_growth(card), getattr(card, "sic_bucket", None),
                              load_base_rates())
    except Exception as e:  # noqa: BLE001
        log_abstain("base rate failed", str(getattr(card, "ticker", "?")), e)
        return ""


# ---------------------------------------------------------------- industry data

class _Series(NamedTuple):
    id: str
    label: str
    form: str                    # how to print a value
    rate: bool = False           # a percentage: the change is in points


_OIL = _Series("DCOILWTICO", "WTI crude oil", "${:,.2f} a barrel")
_GAS = _Series("DHHNGSP", "Henry Hub natural gas", "${:,.2f} per million BTU")
_BUILD = _Series("TTLCONS", "US construction spending", "${:,.0f} million, annual rate")
_FREIGHT = _Series("TSIFRGHT", "US freight transportation index", "{:,.1f}")
_RETAIL = _Series("RSAFS", "US retail and food service sales", "${:,.0f} million a month")
_BANKS = (_Series("DRALACBS", "Delinquency rate on bank loans", "{:.2f}%", rate=True),
          _Series("BUSLOANS", "US commercial and industrial loans", "${:,.0f} billion"))
# By 2-digit SIC. A group is here only when the series describes the whole group; most groups
# have no such series and get no line.
_FRED_BY_SIC: dict[str, tuple[_Series, ...]] = {
    "13": (_OIL, _GAS), "29": (_OIL,),
    "15": (_Series("HSN1F", "US new houses sold", "{:,.0f} thousand, annual rate"),
           _Series("PERMIT", "US housing permits", "{:,.0f} thousand, annual rate")),
    "16": (_BUILD,), "17": (_BUILD,),
    "35": (_Series("A33SNO", "US new orders for machinery", "${:,.0f} million a month"),),
    "40": (_FREIGHT,), "42": (_FREIGHT,),
    **{str(n): (_RETAIL,) for n in range(52, 60)},
    "60": _BANKS, "61": _BANKS,
    "80": (_Series("CES6562000101", "US health care employment", "{:,.0f} thousand"),),
}


def _year_before(obs: list[tuple[str, float]]) -> Optional[float]:
    """The last value on or up to 10 days before the same date a year earlier."""
    target = _date(obs[0][0])
    if target is None:
        return None
    target -= timedelta(days=365)
    for d, v in obs[1:]:
        day = _date(d)
        if day is not None and day <= target:
            return v if (target - day).days <= 10 else None
    return None


def industry_lines(sic: Optional[str], get_series: Callable[[str], list[tuple[str, float]]]
                   ) -> list[str]:
    """One line per mapped series. `get_series` gives (date, value), newest first."""
    out = []
    for s in _FRED_BY_SIC.get(str(sic or "").zfill(4)[:2], ()):
        obs = get_series(s.id)
        if not obs:
            continue
        day, value = obs[0]
        before = _year_before(obs)
        change = ("" if not before else
                  f", {value - before:+.2f} points from a year before" if s.rate else
                  f", {value / before - 1:+.1%} from a year before")
        out.append(f"{s.label}: {s.form.format(value)} ({day}){change} (FRED {s.id}).")
    return out


def _fred(series_id: str) -> list[tuple[str, float]]:
    from ..data.macro import _TIMEOUT, fred_observations
    key = os.environ.get("FRED_API_KEY")
    if not key:
        return []

    def work(_stop: threading.Event) -> list[dict]:
        return fred_observations(series_id, key, {
            "sort_order": "desc",
            "observation_start": (utc_today() - timedelta(days=600)).isoformat()})

    rows = run_with_deadline(work, _TIMEOUT, name="fred-fetch")
    return [(o["date"], v) for o in rows
            if (v := num(o.get("value"))) is not None]


# ---------------------------------------------------------------- all of it

def add_context(section: IndustrySection, card: Any, estimates: Optional[list[dict]],
                config: Optional[dict]) -> None:
    """Add the consensus to the guidance rows and the lines to `context`. Never raises."""

    def vendor() -> list[str]:
        bodies = _vendor_bodies(ticker, section.companies, config)
        lines = multiples_lines(ticker, section.companies, bodies.get)
        # ROIC has no meaning for a lender or an insurer.
        return [x for x in lines if bucket not in MASKED_BUCKETS or not x.startswith("ROIC")]

    def base_rate() -> list[str]:
        line = card_base_rate(card)
        return [line] if line else []

    ticker = str(getattr(card, "ticker", "") or "").upper()
    bucket = getattr(card, "sic_bucket", None)
    for what, step in (("consensus match", lambda: match_consensus(section.guidance,
                                                                   estimates or [])),
                       ("vendor multiples", vendor), ("base rate", base_rate),
                       ("industry data", lambda: industry_lines(card.metrics.sic, _fred))):
        try:
            section.context += step() or []
        except Exception as e:  # noqa: BLE001 — never-raises contract
            log_abstain(f"{what} failed", ticker or "?", e)
