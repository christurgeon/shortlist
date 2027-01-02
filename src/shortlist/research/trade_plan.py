"""The trade plan under the screening call: the model gives growth assumptions, code computes.

Not a guard: nothing here reads or changes the stance or the conviction. Computed and
model-made values, so none of it may enter the grounding haystack. A bad plan costs only the
plan, never the brief.
"""
from __future__ import annotations

from datetime import date
from typing import Any, Optional

from .._util import add_months, finite_number, is_finite_number
from . import reverse_dcf
from .abstain import log_abstain
from .expectations import MASKED_BUCKETS
from .models import PlanCase, ScreeningCall, TradePlan

HEADING = "Trade plan — the model's assumptions with computed values, not advice"
SHOWN_FOR = ("STRONG_BUY", "BUY")
_CASES = ("bear", "base", "bull")
_MIN_GROWTH, _MAX_GROWTH = -0.50, 0.60
_REVIEW_MONTHS = 6

SECTOR = ("FCF does not measure what an owner can take out of a bank, an insurer or a real "
          "estate investment trust")
NO_PRICE = "the price or the market cap is missing"
FOREIGN = "the company does not report in dollars, and there is no exchange rate for its cash flow"
NO_FCF_DATA = "the data has no free cash flow for this company"
CAPEX_UNCLEAR = ("the filing does not show clearly which rows are capital spending, so there is no "
                 "reliable free cash flow")
NO_FCF = "there is no positive free cash flow to use as a base"
LATEST_NOT_POSITIVE = "the latest free cash flow in the data is not positive"
TOTAL_NOT_POSITIVE = "the free cash flow of the last years is not positive in total"
NO_NUMBERS = "the model did not give three growth assumptions as numbers"
NOT_PERCENT = "the model's growth assumptions are not in percent"
OUT_OF_RANGE = "a growth assumption is outside -50% to +60% a year"
OUT_OF_ORDER = "the growth assumptions are not in the order bear, base, bull"
FAILED = "the values could not be computed"


def _line(v: Any) -> str:
    """One line of model text: a line break could start a new markdown block."""
    return " ".join(v.split()) if isinstance(v, str) else ""


def _day(v: Any) -> Optional[date]:
    try:
        return date.fromisoformat(str(v)[:10])
    except ValueError:
        return None


def _parse(raw: Any) -> TradePlan:
    """The model's part of the plan. A bad field becomes None or ""."""
    raw = raw if isinstance(raw, dict) else {}
    plan = TradePlan()
    for name in _CASES:
        item = raw.get(name)
        if isinstance(item, dict):
            growth = finite_number(item.get("fcf_growth_pct"))
            setattr(plan, name, PlanCase(growth=None if growth is None else growth / 100,
                                         reason=_line(item.get("reason"))))
    event = raw.get("review_event")
    if isinstance(event, dict):
        plan.review_event = _line(event.get("event"))
        day = _day(event.get("date"))
        plan.review_event_date = day.isoformat() if day else ""
    return plan


def _assumption_fault(plan: TradePlan) -> str:
    cases = (plan.bear, plan.base, plan.bull)
    growths = [c.growth for c in cases if c.growth is not None]
    if len(growths) < len(cases):
        return NO_NUMBERS
    if any(growths) and all(abs(g) < 0.01 for g in growths):
        return NOT_PERCENT      # 0.08 for 8%: the values would be wrong, not only odd
    if not all(_MIN_GROWTH <= g <= _MAX_GROWTH for g in growths):
        return OUT_OF_RANGE
    return "" if growths == sorted(growths) else OUT_OF_ORDER


def _compute(plan: TradePlan, card, cfg: dict, terms: reverse_dcf.Terms) -> str:
    """Fill the computed fields and return "", or return why there are none."""
    m = getattr(card, "metrics", None)
    price, market_cap = getattr(m, "price", None), getattr(m, "market_cap", None)
    if getattr(card, "sic_bucket", None) in MASKED_BUCKETS:
        return SECTOR
    if not (is_finite_number(price) and price > 0
            and is_finite_number(market_cap) and market_cap > 0):
        return NO_PRICE
    if getattr(m, "foreign_currency", None):
        return FOREIGN
    plan.price, plan.market_cap = float(price), float(market_cap)
    series = reverse_dcf.fcf_column(getattr(m, "financial_series", None))
    if not any(is_finite_number(f) for f in series):
        return CAPEX_UNCLEAR if getattr(m, "capex_gap", None) else NO_FCF_DATA
    base = reverse_dcf.fcf_base(series, cfg)
    if base is None:
        return NO_FCF
    if base.run_rate is None:
        return LATEST_NOT_POSITIVE if base.latest <= 0 else TOTAL_NOT_POSITIVE
    plan.fcf_base, plan.fcf_is_latest = base.run_rate, base.use_latest
    plan.fcf_is_mean = bool(base.losses)
    fault = _assumption_fault(plan)
    if fault:
        return fault
    for name in _CASES:
        case = getattr(plan, name)
        value = reverse_dcf.present_value(base.run_rate, case.growth, terms.disc, terms.years,
                                          terms.terminal)
        case.value = price * value / market_cap
    return ""


def attach(call: Optional[ScreeningCall], payload: dict, card, cfg: Optional[dict],
           as_of: str) -> None:
    """Set `call.plan` for every stance. No-op without a call or with `research.reverse_dcf`
    off. Never raises."""
    terms = reverse_dcf.terms(cfg)
    if call is None or terms is None:
        return
    plan = TradePlan()
    try:
        # The model sometimes puts "plan" beside "call", not inside it.
        plan = _parse((payload.get("call") or {}).get("plan") or payload.get("plan"))
        plan.discount_rate, plan.years, plan.terminal_growth = terms.disc, terms.years, terms.terminal
        today = date.fromisoformat(as_of[:10])
        review, event = add_months(today, _REVIEW_MONTHS), _day(plan.review_event_date)
        if event is not None and today < event < review:
            review = event
        plan.review_by = review.isoformat()
        plan.not_shown = _compute(plan, card, cfg or {}, terms)
    except Exception as e:  # noqa: BLE001 — never-raises contract
        log_abstain("trade plan failed", str(getattr(card, "ticker", "?")), e)
        plan.not_shown = FAILED
    call.plan = plan


def from_record(raw: Any) -> Optional[TradePlan]:
    """The plan of a JSON record; None for a record without one."""
    if not isinstance(raw, dict):
        return None
    plan = TradePlan(
        price=finite_number(raw.get("price")),
        market_cap=finite_number(raw.get("market_cap")),
        fcf_base=finite_number(raw.get("fcf_base")),
        discount_rate=finite_number(raw.get("discount_rate")),
        terminal_growth=finite_number(raw.get("terminal_growth")),
        review_event=str(raw.get("review_event") or ""),
        review_event_date=str(raw.get("review_event_date") or ""),
        review_by=str(raw.get("review_by") or ""),
        not_shown=str(raw.get("not_shown") or ""),
        fcf_is_latest=raw.get("fcf_is_latest") is True,
        fcf_is_mean=raw.get("fcf_is_mean") is True,
        buy_below=finite_number(raw.get("buy_below")),
        years=int(finite_number(raw.get("years")) or 0))
    for name in _CASES:
        item = raw.get(name)
        if isinstance(item, dict):
            setattr(plan, name, PlanCase(growth=finite_number(item.get("growth")),
                                         reason=str(item.get("reason") or ""),
                                         value=finite_number(item.get("value"))))
    return plan


def _usd(v: float) -> str:
    return f"${v:,.2f}"


def _case_text(growth: float, reason: str, years: int) -> str:
    text = f"Assumption: FCF growth of {reverse_dcf.pct(growth)} a year for {years} years."
    return f"{text} {reason}".rstrip()


def _review_text(plan: TradePlan) -> str:
    if plan.review_event and plan.review_event_date == plan.review_by:
        return f"Review by: {plan.review_by}. Event: {plan.review_event}"
    text = f"Review by: {plan.review_by}, {_REVIEW_MONTHS} months after the call."
    if plan.review_event:
        when = f" ({plan.review_event_date})" if plan.review_event_date else ""
        text += f" Event to watch{when}: {plan.review_event}"
    return text


def lines(plan: Optional[TradePlan], stance: str) -> list[str]:
    """The plan as plain-text lines for the brief and the Telegram report. [] unless the final
    stance is a buy, and [] for a record without a plan."""
    if plan is None or stance not in SHOWN_FOR:
        return []
    price, bear, base, bull, limit = plan.price, plan.bear, plan.base, plan.bull, plan.buy_limit
    if (plan.not_shown or not price or plan.fcf_base is None
            or plan.discount_rate is None or plan.terminal_growth is None
            or bear.growth is None or bear.value is None
            or base.growth is None or base.value is None or limit is None
            or bull.growth is None or bull.value is None):
        return [f"No trade plan: {plan.not_shown or FAILED}."]
    change = bear.value / price - 1
    side = "above" if change > 0 else "below"
    verdict = ('is above "buy below"' if price > limit else 'is not above "buy below"')
    gap = (f", which is the base value of {_usd(base.value)} less a safety gap"
           if plan.buy_below is not None else "")
    source = ("the average of the last years, which include a year without positive cash flow"
              if plan.fcf_is_mean else "the latest year with data" if plan.fcf_is_latest
              else "the median of the last positive years")
    return [
        f"Loss case: {_usd(bear.value)} a share, {abs(change):.0%} {side} the price of "
        f"{_usd(price)}. {_case_text(bear.growth, bear.reason, plan.years)}",
        f"Buy below: {_usd(limit)} a share{gap}. The price of {_usd(price)} {verdict}. "
        f"{_case_text(base.growth, base.reason, plan.years)}",
        f"Bull value: {_usd(bull.value)} a share. {_case_text(bull.growth, bull.reason, plan.years)}",
        _review_text(plan),
        f"Basis: present value of FCF for a yearly return of {reverse_dcf.pct(plan.discount_rate)}, "
        f"with {reverse_dcf.pct(plan.terminal_growth)} growth after {plan.years} years. FCF base: "
        f"{reverse_dcf.money_m(plan.fcf_base)}, {source}. Code checks the arithmetic, not the "
        "assumptions.",
    ]
