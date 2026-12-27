"""Plain words for the HTML report: labels, one-sentence explanations and score bands.

Pure data and text, no HTML. `render_text` keeps the short technical labels; the long
definitions are in bot/glossary.py (/explain). Never quote a config.yaml threshold here.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

STANCE_MEANING = {
    "STRONG_BUY": "The research finds strong reasons to buy at this price.",
    "BUY": "The research finds the stock worth buying at this price.",
    "HOLD": "The research finds no clear reason to buy at this price.",
    "AVOID": "The research finds that the risks are larger than the possible gain at this price.",
    "STRONG_AVOID": "The research finds serious reasons to stay away.",
}
TRUST_NOTE = ("A computer model wrote this call. Its calls do not have a proven record yet. "
              "Screen only — not advice.")

REGIME_MEANING = {
    "risk-on": "Calm: the market signs show no stress now. This is background, not a reason to buy.",
    "neutral": "Normal: no clear sign of calm or stress.",
    "risk-off": "Nervous: at least one market sign shows stress. Stocks with a lot of debt can fall more "
                "than usual.",
}
REGIME_UNKNOWN = "The market data is not complete."

# Flags that report an event or a holder, not a problem. Every other code is a warning, so a
# new flag shows as a warning until someone classifies it here.
NEUTRAL_FLAGS = frozenset({"insider_cluster_buy", "planned_sale", "activist_13d", "passive_13g",
                           "social_hype", "news_spike", "filing_text_change"})

CODE_LABELS = {
    "negative_fcf": "The company spends more cash than it makes",
    "over_leveraged": "The company has a lot of debt",
    "below_min_mktcap": "The company is very small",
    "crowded_short": "Many investors bet that the price will fall",
    "value_trap": "It looks cheap, but maybe for a good reason",
    "falling_knife": "It looks cheap, but the price has been weak",
    "altman_distress": "The balance sheet shows signs of financial stress",
    "beneish_manipulation": "The accounts have a pattern that needs a check",
    "cash_burn": "The company spends more cash than it makes",
    "dilution": "New shares make each share a smaller part of the company",
    "social_hype": "Social media talks about it more than usual",
    "news_spike": "It is in the news more than usual",
    "filing_text_change": "The company changed the text of its filing a lot",
    "risk_off_regime": "The market is nervous, and this stock is sensitive to that",
    "insider_cluster_buy": "Several company insiders bought shares",
    "planned_sale": "An insider sold shares on a plan made in advance",
    "insider_net_disposal": "Insiders gave up far more shares than they received",
    "recent_8k": "The company reported an important event recently",
    "activist_13d": "An investor who wants changes owns a large stake",
    "passive_13g": "A large investor owns a stake and does not seek changes",
    "late_filing": "The company did not file a report on time",
    "shelf_offering": "The company prepared to sell new shares or debt",
    "sec_comment_letter": "The regulator (SEC) asked about the company's reports",
    "restatement_8k": "Old financial reports are no longer reliable",
    "auditor_change": "The company changed its auditor",
    "listing_deficiency": "The stock can lose its place on the exchange",
}


PLAN_AGAINST_BUY = ("The price is above the “buy below” value, so the plan itself does not support a "
                    "buy now.")


def code_label(code: str) -> str:
    return CODE_LABELS.get(code, code)


@dataclass(frozen=True)
class Metric:
    """One row of the numbers card. `fmt` is change, signed_money, pct, cents, price, num or
    neutral. Only `change` and `signed_money` can be green: a positive margin is not good news by
    itself. A negative pct or cents value is red. `neutral` never has a color."""
    label: str
    attr: str
    fmt: str
    help: str
    optional: bool = False      # not listed under "No data" when it is absent


@dataclass(frozen=True)
class Group:
    question: str
    subs: tuple[str, ...]
    metrics: tuple[Metric, ...]


GROUPS = (
    Group("Is it a good business?", ("quality", "moat", "growth"), (
        Metric("Sales growth per year", "revenue_cagr", "change",
               "How fast sales grew each year, on average, over the past years (revenue CAGR)."),
        Metric("Profit kept from each $1 of sales", "net_margin", "cents",
               "Net margin: what is left of each dollar of sales after all costs and tax."),
        Metric("Return on the money invested", "roic", "pct",
               "ROIC: yearly profit as a share of the money put into the business. Higher is better."),
        Metric("Return on shareholders' money", "roe", "pct",
               "ROE: yearly profit as a share of the shareholders' money. A lot of debt can make "
               "this number look too good."),
        Metric("Gross margin", "gross_margin", "pct",
               "What is left of sales after the direct cost of the product, before other costs."),
        Metric("Profit growth per year", "eps_cagr", "change",
               "How fast the total net profit grew each year, on average. A very low first year can "
               "make this number too large."),
    )),
    Group("Is it cheap?", ("value",), (
        Metric("Price for $1 of yearly profit", "pe_ttm", "price",
               "P/E: the share price divided by the profit per share of the last 12 months. Lower "
               "is cheaper."),
        Metric("Price for $1 of last year's profit", "pe_last_year", "price",
               "P/E on the last full financial year. The value score uses this number. It can be "
               "very different from the number for the last 12 months.", optional=True),
        Metric("Its usual price for $1 of profit", "pe_median_5y", "price",
               "The middle P/E of the last 5 years. Compare it with the number above."),
        Metric("Cash made, as a share of the price", "fcf_yield", "pct",
               "FCF yield: free cash flow (the cash left after investments) divided by the market "
               "value. Higher is cheaper."),
        Metric("Price compared with growth", "peg", "num",
               "PEG: the P/E divided by the profit growth. Lower is cheaper."),
        Metric("Distance to the analysts' target", "target_upside", "change",
               "How far the middle analyst target is from the price. Analysts are often too "
               "positive."),
    )),
    Group("How bumpy is it, and how much debt?", ("risk",), (
        Metric("Largest fall in the past year", "max_drawdown", "neutral",
               "Max drawdown: the largest fall from a high to a later low in about one year."),
        Metric("Size of the price swings", "realized_vol", "neutral",
               "Volatility: how much the price moves in a year. A higher number is a rougher ride."),
        Metric("Years of earnings to repay debt", "net_debt_to_ebitda", "num",
               "Net debt/EBITDA: debt minus cash, divided by yearly earnings before interest, tax "
               "and depreciation. Zero means that cash covers the debt."),
        Metric("Debt for each $1 of owners' money", "debt_to_equity", "price",
               "Debt/Equity: total debt divided by the shareholders' equity."),
    )),
    Group("What do the market and insiders do?", ("momentum", "insider"), (
        Metric("Against the market, 6 months", "rel_strength_6m", "change",
               "The 6-month price change minus the change of the whole market (SPY)."),
        Metric("Against its own average price", "price_vs_200dma", "change",
               "How far the price is from its average of the last 200 trading days."),
        Metric("Insider buys minus sales, 6 months", "insider_net_6m", "signed_money",
               "The value of the shares that managers and directors bought minus sold. Sales are "
               "common and often mean little."),
    )),
)

_WORDS = {
    "quality": ("Weak quality", "Average quality", "Strong quality"),
    "moat": ("weak protection from rivals", "average protection from rivals",
             "strong protection from rivals"),
    "growth": ("slow growth", "average growth", "strong growth"),
    "value": ("Expensive on our measures", "Neither cheap nor expensive on our measures",
              "Cheap on our measures"),
    "risk": ("The price swings a lot", "The price swings a normal amount", "The price is calm"),
    "momentum": ("Weak price trend", "Mixed price trend", "Strong price trend"),
    "insider": ("weak insider signal", "neutral insider signal", "positive insider signal"),
}
SCORE_NAMES = {"quality": "Quality", "moat": "Moat", "growth": "Growth", "value": "Value",
               "momentum": "Trend", "insider": "Insiders", "risk": "Calmness"}
SCORE_NOTE = ("Scores go from 0 to 100, and higher is better. Tap a question to see its numbers, "
              "and tap a number to see what it means.")


CALL_AND_SCORES = ("The scores and the call can differ. Fixed formulas make the scores. The call also uses "
                   "the company's reports and its risks.")
NOT_USEFUL = "not useful"
NOT_USEFUL_HELP = " The number is negative for this company, so it does not tell you anything."


def answer(subs: tuple[str, ...], scores: dict, masked: "set[str] | frozenset" = frozenset()) -> str:
    """A one-line answer in words from the sub-scores that exist; says why when none do."""
    words = [_WORDS[s][0 if v < 40 else 1 if v < 70 else 2]
             for s in subs if (v := scores.get(s)) is not None]
    if not words:
        return ("This score does not fit this type of company." if masked.issuperset(subs)
                else "There is not enough data for a score.")
    text = ", ".join(words)
    return text[0].upper() + text[1:] + "."


def pe_answer(now: float | None, last_year: float | None, usual: float | None) -> str:
    """The sentence for a value score whose last-year P/E and real P/E fall on different sides of
    the usual one. "" when they agree or a number is missing."""
    if not now or not last_year or not usual or min(last_year, usual) <= 0:
        return ""
    if now < 0:
        return "But the company made a loss in the last 12 months."
    if (now < usual) == (last_year < usual):
        return ""
    return ("But on the profit of the last 12 months, the price is "
            f"{'lower' if now < usual else 'higher'} than usual.")


def debt_answer(net_debt_to_ebitda: "float | None") -> str:
    """The debt half of the risk answer: the risk score measures only the price."""
    if net_debt_to_ebitda is None:
        return "No number for the debt."
    if net_debt_to_ebitda <= 0:
        return "Its cash covers its debt."
    return f"Its debt, minus cash, is {net_debt_to_ebitda:.1f} times its yearly earnings."


# (term as shown, pattern, meaning), for words that the model uses in the open text of a stock.
_TERMS = tuple((term, re.compile(rf"\b(?:{pattern})\b", re.IGNORECASE), meaning) for term, pattern, meaning in (
    ("FCF", r"FCF|free cash flow",
     "Free cash flow: the cash that is left after the company pays its costs and investments."),
    ("FCF yield", r"(?:FCF|free cash flow) yield",
     "Free cash flow as a share of the company's market value. Higher is cheaper."),
    ("GAAP", r"GAAP", "The official US accounting rules."),
    ("EPS", r"EPS", "Earnings per share: the profit divided by the number of shares."),
    ("P/E or multiple", r"P/E|multiples?",
     "The price compared with a yearly number, usually the profit. Lower is cheaper."),
    ("de-rated", r"de-rat(?:ed|ing)", "Investors now pay less for each dollar of profit than before."),
    ("margin", r"(?:gross |operating |net )?margins?",
     "The part of sales that is left after costs."),
    ("buyback", r"buybacks?|repurchases?",
     "The company buys its own shares, so each other share owns more of it."),
    ("capex", r"capex|capital spending", "Money spent on buildings, machines and equipment."),
    ("guidance", r"guidance|guided?|guides", "The company's own forecast."),
    ("backlog", r"backlog", "Orders that customers placed and the company did not deliver yet."),
    ("bookings", r"bookings", "The value of what customers ordered or paid for, before the company "
     "takes its part as sales."),
    ("comparable sales", r"comparable sales", "Sales growth without the effect of new or closed stores."),
    ("organic", r"organic", "Growth without the effect of buying other companies."),
    ("run-rate", r"run-rate", "The latest pace, as if it continues for a full year."),
    ("refinancing", r"refinanc\w+", "New debt that replaces old debt."),
    ("tail risk", r"tail risks?", "Something that is unlikely, but would do a lot of damage."),
    ("falling knife", r"falling[- ]knife", "A stock that looks cheap while its price is weak."),
    ("value trap", r"value trap", "A stock that looks cheap, but for a good reason."),
    ("moat", r"moat", "What protects a company from its rivals."),
    ("switching costs", r"switching costs?", "How hard it is for a customer to change to a rival."),
    ("pricing power", r"pricing power", "The ability to raise prices and keep the customers."),
    ("cyclical", r"cyclical", "The business goes up and down with the economy."),
    ("conviction", r"conviction", "How sure the model is about its call."),
    ("VAT", r"VAT", "Value added tax: a sales tax in many countries."),
))


def terms_in(text: str) -> list[tuple[str, str]]:
    """(term, meaning) for each known finance term in `text`, in order of first use."""
    found = [(m.start(), i, term, meaning) for i, (term, pattern, meaning) in enumerate(_TERMS)
             if (m := pattern.search(text))]
    return [(term, meaning) for _, _, term, meaning in sorted(found)]


_ABBREVIATION = re.compile(r"(?:\b(?:Inc|Corp|Co|Ltd|No|vs|St|Dr|Mr|Ms|approx|e\.g|i\.e)|\b[A-Z])\.$")


def first_sentences(text: str, limit: int = 240) -> str:
    """The first whole sentences of `text` within `limit` characters, and at least one."""
    parts, out, held = re.split(r"(?<=[.!?])\s+(?=[A-Z0-9])", text.strip()), "", ""
    for part in parts:
        held = f"{held} {part}".strip()
        if _ABBREVIATION.search(held):
            continue
        if out and len(out) + 1 + len(held) > limit:
            break
        out, held = f"{out} {held}".strip(), ""
    return out or held
