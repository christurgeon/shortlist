"""Static financial glossary behind the Telegram /explain command.

Pure leaf (stdlib only -- the data/finra.py / _form4.py pattern): imports
nothing from scoring/harness/bot. Entries are SEMANTICS-ONLY by design --
they never quote config.yaml thresholds or weights, so tuning never stales
them. Each body has three beats: what the term is, what it historically
implies about a stock, and how this system treats it (scored leg / hard
gate / advisory flag / discovery-only / research-only).

Completeness is enforced, not hoped for: tests/test_scoring_names.py binds
scoring.KNOWN_GATES/KNOWN_FLAGS to the names that scoring emits, and
tests/bot/test_glossary.py asserts every one of those names resolves via
lookup() -- adding a gate/flag without documenting it here fails CI.

Alias partition (collisions assert at module load): concept entries own the
bare tokens ("8k", "13d", "144"); flag entries own the exact scoring
literal ("recent_8k", "activist_13d"). "dilution" is one merged entry.
"""
from __future__ import annotations

import difflib
import re
from dataclasses import dataclass

_STRIP = re.compile(r"[\s\-_./]+")

CATEGORIES = ("SEC filings", "Sub-scores", "Gates & flags",
              "Finance concepts", "Report mechanics")


def _normalize(term: str) -> str:
    return _STRIP.sub("", term.strip().lower())


@dataclass(frozen=True)
class Entry:
    name: str
    category: str
    aliases: tuple[str, ...]
    text: str


GLOSSARY: list[Entry] = [
    # ------------------------------------------------------------- SEC filings
    Entry("13D", "SEC filings", ("sc 13d", "schedule 13d"),
          "SEC filing when an investor crosses 5% ownership WITH intent to "
          "influence (vs 13G = passive). Historically precedes positive "
          "drift: activists push operational/strategic change and "
          "re-ratings. Here: fresh initial 13Ds surface as watch "
          "candidates, and the activist_13d flag marks one on a screened "
          "name — advisory only, never moves the score."),
    Entry("13G", "SEC filings", ("sc 13g", "schedule 13g"),
          "SEC filing when an investor crosses 5% ownership as a PASSIVE "
          "holder (no intent to influence — the quiet sibling of the 13D). "
          "Mild validation that a large holder wants exposure, but no "
          "catalyst: passive stakes don't force change. Here: the "
          "passive_13g flag notes a fresh one — context only."),
    Entry("8-K", "SEC filings", ("8k",),
          "The 'current report' — companies must file one within days of a "
          "material event (deals, financing, executive changes, defaults…). "
          "Each event has an item number. On average 8-K news skews "
          "NEGATIVE and the filing-day pop often reverses, so a fresh 8-K "
          "means 'read it', not 'buy it'. Here: the recent_8k flag notes "
          "one with a material-event item, and select items (item 4.02 restatements, going-concern "
          "language, defaults) surface as substance in the /deep brief."),
    Entry("Form 4", "SEC filings", ("insider filing",),
          "Insider trade disclosure — officers, directors, and 10% owners "
          "must report their trades within two business days. Open-market "
          "BUYS are informative (insiders buy for one reason); sells are "
          "noisy (tax, diversification). Clustered buys by several insiders "
          "are the strongest configuration. Here: Form 4s feed the insider "
          "sub-score."),
    Entry("Form 144", "SEC filings", ("144", "rule 144"),
          "Notice of INTENT to sell restricted stock (typically insider "
          "shares). Mildly negative to neutral — often routine "
          "diversification, and the sale may never execute. Here: not a "
          "flag, because most names file one in any 90-day window. Fresh "
          "ones appear in the /deep filing list."),
    Entry("10-K", "SEC filings", ("10k", "annual report"),
          "The audited annual report — the bedrock disclosure: full "
          "financial statements, risk factors, MD&A. The most reliable "
          "fundamental data a company publishes. Here: 10-K financials "
          "feed quality/moat/growth/value (via EDGAR when FMP is gated), "
          "and /deep's research brief is built on the latest 10-K."),
    Entry("10-Q", "SEC filings", ("10q", "quarterly report"),
          "The quarterly report — unaudited, thinner than the 10-K, but "
          "three months fresher. Watch quarter-over-quarter deterioration "
          "the annual numbers haven't caught yet. Here: the latest 10-Q's "
          "MD&A rides the /deep research brief alongside the 10-K when it "
          "covers a quarter after the 10-K's year end."),
    Entry("DEF 14A", "SEC filings", ("proxy", "proxy statement"),
          "The annual proxy statement — executive pay, board structure, "
          "and who owns 5%+ blocks. Extreme pay-versus-performance "
          "misalignment or heavy control concentration is a governance "
          "yellow flag (founder control cuts both ways). Here: read "
          "per-/deep as a caveated context line — never scored."),
    Entry("10b5-1 plan", "SEC filings", ("10b5-1", "trading plan"),
          "A pre-scheduled insider trading plan adopted while the insider "
          "has no inside information — trades execute automatically later. "
          "Planned sells carry far less information than discretionary "
          "ones. Here: 10b5-1 sales are forgiven in the insider SCORE when "
          "insider.conviction is on."),
    Entry("20-F", "SEC filings", ("20f",),
          "The annual report for foreign private issuers (ADRs) — the "
          "10-K's overseas cousin, on a different template. Fundamentals "
          "for these names are often thinner in US data feeds. Here: /deep "
          "briefs are 10-K-only, so foreign issuers get an ADR-aware skip "
          "rather than a wrong-document brief."),
    Entry(
        name="8k_negative",
        category="SEC filings",
        aliases=("8-k negative", "negative 8-k", "clean-negative 8-k",
                 "8k item 1.03", "8k item 2.04", "8k item 4.02"),
        text=("A clean-negative 8-K is a current report announcing an unambiguously bad, "
              "dated event: bankruptcy (item 1.03), a lender calling debt due early (2.04), "
              "or that past financial statements can no longer be relied on — a restatement "
              "(4.02). Here: the recent_8k flag notes a fresh material-item 8-K on a held "
              "position (see recent_8k); a targeted alert specifically for these clean-"
              "negative items is not currently wired up. It is screening triage, not "
              "advice, and never a recommendation to sell."),
    ),
    # -------------------------------------------------------------- Sub-scores
    Entry("quality", "Sub-scores", ("quality score",),
          "0–100: how good the business engine is — margins, returns on "
          "capital, and earnings quality (an inverted accruals leg: cash "
          "should back the earnings). High-quality compounders survive "
          "drawdowns and re-rate; junk mean-reverts. Structurally "
          "undefined legs (e.g. gross margin for a bank) are masked per "
          "sector rather than scored wrong."),
    Entry("moat", "Sub-scores", ("moat score",),
          "0–100: durability proxies — margin stability and consistency "
          "standing in for pricing power and competitive insulation. A "
          "wide moat means competitors can't easily compress returns. "
          "Masked for financials/REITs where the proxies are undefined; "
          "that's why a bank shows a null moat."),
    Entry("growth", "Sub-scores", ("growth score",),
          "0–100: revenue and EPS trajectory — multi-year CAGR plus "
          "persistence (how many years actually grew). Persistent growth "
          "is worth more than one hot year. Fast persistent growers can "
          "also be excused from the negative-FCF gate (investing ahead of "
          "cash flow is a stage, not a defect)."),
    Entry("value", "Sub-scores", ("value score",),
          "0–100: cheapness — FCF yield, PEG, and price versus the name's "
          "own history. Cheapness alone is a weak signal (see value_trap); "
          "cheap PLUS quality is the combination that pays. Weighted well "
          "above momentum in the composite. FMP free-plan gating often "
          "nulls parts of this axis — check coverage before reading a "
          "null value as 'expensive'."),
    Entry("momentum", "Sub-scores", ("momentum score", "price momentum"),
          "0–100: price trend — the 12-month-minus-1 momentum family, "
          "including a residual (market-stripped) leg. Winners keep "
          "winning over months; the latest month is skipped because it "
          "mean-reverts. Short-horizon by nature — a tilt for timing, not "
          "a thesis. The smaller sibling of value in the composite."),
    Entry("insider", "Sub-scores", ("insider score",),
          "0–100: what insiders are doing with their own money — net "
          "Form-4 buying vs selling, with buys weighted by role (a CFO "
          "buying beats a director). Insider buys predict returns far "
          "better than sells predict trouble. Cluster buys can only raise "
          "this score, never lower it; 10b5-1 planned sells are forgiven."),
    Entry("risk", "Sub-scores", ("risk score",),
          "0–100, higher = calmer: inverted realized volatility and max "
          "drawdown. Shown for context only: it carries zero composite "
          "weight, because calmer names did NOT outperform in backtests on "
          "either universe. Read it as how much a name hurts to hold, not "
          "as a reason to buy."),
    Entry("composite", "Sub-scores", ("score", "overall score"),
          "The headline 0–100 number: a weighted blend of six "
          "sub-scores (quality, moat, growth, value, momentum, insider); "
          "risk is shown but weighted zero. Weights are ratios — only their proportions matter. When "
          "a sub-score has no inputs its weight is redistributed across the "
          "rest, never silently zeroed, so a thin name isn't quietly "
          "dragged down. Rank with it, but read gates/flags/confidence "
          "alongside it."),
    Entry("opportunity", "Sub-scores", ("opportunity score",),
          "DISPLAY-ONLY: max(momentum, value) — which door is open, the "
          "trend door or the cheap door. It does NOT feed the composite "
          "(value and momentum are weighted independently there). Read it "
          "as 'what kind of setup is this', not as a ranking input."),
    # ------------------------------------------------------------ Gates & flags
    Entry("gates vs flags", "Gates & flags", ("gate", "gates", "flag", "flags"),
          "Gates are HARD disqualifiers — a tripped gate means the name "
          "cannot pass or top the ranking regardless of score (shown as "
          "'gated'). Flags are SOFT advisories — context worth knowing "
          "(crowded short, value trap, social hype…) that never affects "
          "passed/composite/scored. Read gates as 'no', flags as 'but "
          "note…'."),
    Entry("negative_fcf", "Gates & flags", (),
          "GATE: the latest fiscal year's free cash flow is negative — the "
          "business consumed cash after reinvestment. Chronic burners "
          "depend on markets for oxygen. Excused for fast, persistent "
          "growers (investing ahead of cash flow); the cash_burn flag "
          "still shows regardless. Masked for financials, where FCF is "
          "structurally undefined."),
    Entry("below_min_mktcap", "Gates & flags", ("min market cap",),
          "GATE: market capitalization below the screen's floor. Micro-cap "
          "data is unreliable, spreads are wide, and manipulation risk is "
          "real — too small to trust the numbers, whatever the score "
          "says."),
    Entry("over_leveraged", "Gates & flags", ("leverage gate",),
          "GATE: debt too heavy for the earnings power — primarily "
          "net-debt/EBITDA (years of earnings to repay debt), with a "
          "debt-to-equity fallback that is artifact-guarded so buyback "
          "compounders with thin book equity aren't punished while "
          "genuinely distressed levered names are caught. Leverage turns "
          "downturns into death spirals."),
    Entry("crowded_short", "Gates & flags", (),
          "FLAG: high short interest plus high days-to-cover, rising, on "
          "fresh data. Two-sided: squeeze fuel if good news lands, but "
          "shorts are informed on average, so heavy shorting has a "
          "NEGATIVE base rate. Advisory only — the fundamental axes decide "
          "whether the shorts look wrong here."),
    Entry("value_trap", "Gates & flags", (),
          "FLAG: the name scores cheap while quality or growth is weak — "
          "'cheap for a reason'. A Piotroski refinement can suppress the "
          "flag on cheap-but-IMPROVING names and confirm it on deteriorating "
          "ones. For a cheap name whose PRICE is falling, see falling_knife. "
          "Advisory only."),
    Entry("falling_knife", "Gates & flags", ("falling knife",),
          "FLAG: the name scores cheap while its price trend is down: below "
          "its 200-day average AND at least 10 points behind the S&P 500 "
          "(SPY) over 6 months. Value trap or mispricing? A lower price "
          "raises every value score, so check that FCF and earnings are "
          "current, then margins, guidance and leverage. It describes the "
          "price and predicts nothing. Advisory only."),
    Entry("altman_distress", "Gates & flags", ("altman z", "altman"),
          "FLAG: Altman's 1968 Z-score is in his distress zone. Z weighs "
          "working capital, retained earnings, operating income and sales "
          "against total assets, plus market cap against total "
          "liabilities. Low Z historically preceded bankruptcy. It was "
          "built on manufacturers, so it is unreliable for a company with "
          "a captive-finance arm and for utilities; the flag abstains for "
          "banks, insurers and REITs. Advisory only."),
    Entry("beneish_manipulation", "Gates & flags", ("beneish", "m-score", "beneish m"),
          "FLAG: the Beneish (1999) M-score is above -1.78. M weighs eight changes "
          "between the last two fiscal years: receivables against sales, gross "
          "margin, non-current non-PP&E assets, sales growth, depreciation rate, "
          "SG&A against sales, leverage, and accruals (net income minus operating "
          "cash flow). Are the earnings real? Check receivables, accruals and margins "
          "first; /deep shows which terms push M up. Fast growth and acquisitions "
          "also raise M, so most firms that fire it are not manipulators. Abstains "
          "for banks, insurers and REITs. Advisory only."),
    Entry("dilution", "Gates & flags",
          ("share issuance", "share count cagr", "buybacks", "buyback"),
          "FLAG + concept: persistent net share issuance — the share count "
          "compounds UP, so each share's claim on the business shrinks and "
          "per-share results lag company results. Positive share-count "
          "CAGR = dilution; negative = buybacks (the shareholder-friendly "
          "direction). Advisory only."),
    Entry("cash_burn", "Gates & flags", ("burn",),
          "FLAG: free cash flow is negative, full stop — shown even when "
          "the negative_fcf gate excuses a fast grower. Burn means the "
          "clock is running: check the cash runway and whether the burn is "
          "buying growth or just happening. Advisory only."),
    Entry("social_hype", "Gates & flags", ("wsb", "reddit"),
          "FLAG: elevated and rising WallStreetBets mention volume. Retail "
          "attention spikes mark crowded, sentiment-driven names and tend "
          "to mean-revert. Next to crowded_short it reads as squeeze "
          "chatter; next to value_trap, as pump caution. Advisory only."),
    Entry("news_spike", "Gates & flags", (),
          "FLAG: elevated and rising mainstream press volume (distinct "
          "from WSB chatter). A spike is meaningful for a normally-quiet "
          "name — something is happening — so it's suppressed on "
          "always-noisy mega-caps where counts are capped anyway. "
          "Advisory only."),
    Entry("risk_off_regime", "Gates & flags", ("risk off",),
          "FLAG: the macro regime is risk-off AND this name is exposed — "
          "leveraged or in a cyclical sector. Those are the names "
          "drawdowns hit hardest when the tide goes out. Regime-dependent "
          "context, not a verdict on the business. Advisory only."),
    Entry("recent_8k", "Gates & flags", (),
          "FLAG: a fresh 8-K with a material-event item exists: a material "
          "agreement or its end, an acquisition or sale of assets, new debt "
          "or a debt default, a restructuring, an impairment, a bankruptcy, "
          "a cyber incident, an unregistered share sale, a change to holder "
          "rights, or a change of control. Earnings, officer-change and "
          "Reg FD 8-Ks do not count; every name files those. It says "
          "'something happened, go read it', not whether it was good. The average 8-K skews negative, so treat it as homework, "
          "not endorsement. Advisory only. See 8-K."),
    Entry("activist_13d", "Gates & flags", ("activist",),
          "FLAG: a fresh activist 13D stake exists on this name — an "
          "investor crossed 5% with intent to influence. Historically a "
          "positive re-rating catalyst (the edge is the post-filing drift, "
          "not the filing-day pop). Advisory only. See 13D."),
    Entry("passive_13g", "Gates & flags", (),
          "FLAG: a fresh passive 5% stake (13G) exists. A large holder "
          "wants exposure — mild validation, no catalyst, since passive "
          "holders don't force change. Advisory only. See 13G."),
    Entry("restatement_8k", "Gates & flags", ("non-reliance", "4.02"),
          "FLAG: an 8-K Item 4.02 — management said previously issued "
          "financial statements should NO LONGER BE RELIED ON. The single "
          "most decision-relevant 8-K there is: the numbers the screen "
          "scored may be wrong. Rare (0.4% of names per year). Advisory "
          "only, because the correction's direction is unknown until the "
          "restated figures land."),
    Entry("auditor_change", "Gates & flags", ("4.01",),
          "FLAG: an 8-K Item 4.01 — the company changed its independent "
          "auditor. Usually routine (fee, rotation, a merger); occasionally "
          "it is the tremor before a disagreement over accounting becomes "
          "public. Read the 8-K for whether the auditor resigned or was "
          "dismissed. ~1.8% of names per year. Advisory only."),
    Entry("listing_deficiency", "Gates & flags", ("3.01", "delisting notice"),
          "FLAG: an 8-K Item 3.01 — the exchange notified the company it "
          "fails a listing standard (price, market value, late filings, "
          "board composition). A cure period usually follows, so this is a "
          "warning rather than a delisting. ~1.3% of names per year. "
          "Advisory only."),
    Entry("late_filing", "Gates & flags", ("NT 10-K", "NT 10-Q"),
          "FLAG: an NT 10-K or NT 10-Q — the company told the SEC it "
          "could not file its report on time. Cheap to detect and hard to "
          "explain away: late filings cluster with accounting problems and "
          "auditor disputes. Very rare among established names (0 of 228 "
          "in a year), which is exactly why it means something when it "
          "fires. Advisory only."),
    Entry("shelf_offering", "Gates & flags", ("S-3", "424B5", "ATM"),
          "FLAG: a shelf registration or takedown (S-3, S-3ASR, 424B5) — "
          "the company registered capacity to sell securities. Common and "
          "often routine housekeeping (18-20% of names per year), but for "
          "a small cap it is the clearest advance warning of dilution. "
          "Advisory only — capacity registered is not stock sold."),
    Entry("sec_comment_letter", "Gates & flags", ("UPLOAD", "CORRESP"),
          "FLAG: SEC staff correspondence on this filer's disclosures "
          "(UPLOAD is the staff's letter, CORRESP the company's reply). "
          "The staff asking about revenue recognition or a non-GAAP "
          "measure is an accounting-quality signal almost nothing else "
          "surfaces. ~7% of names per year. Advisory only — most letters "
          "resolve with no restatement."),
    Entry("insider_cluster_buy", "Gates & flags", ("cluster buy",),
          "FLAG: several distinct insiders bought recently — the strongest "
          "insider configuration, since independent wallets rarely agree "
          "by accident. Historically the most predictive insider signal. "
          "Can only help the insider score, never hurt it. Advisory only."),
    Entry("planned_sale", "Gates & flags", (),
          "FLAG: substantial 10b5-1 planned-sale value is pending — "
          "scheduled, low-information selling (the plan was adopted before "
          "any inside knowledge). Noted so a coming sale doesn't surprise "
          "you; carries far less signal than a discretionary sale. "
          "Advisory only."),
    Entry("insider_net_disposal", "Gates & flags", ("insider selling",),
          "FLAG: over about six months, insiders gave up far more shares than "
          "they received (Finnhub MSPR below the configured level). MSPR "
          "counts every share movement, including tax withholding, gifts and "
          "grants, so this is not proof of selling: check the Form 4 trades. "
          "Names with this flag did not do worse in our test. Advisory only."),
    Entry("filing_text_change", "Gates & flags", ("lazy prices",),
          "FLAG: big year-over-year rewrites of 10-K/10-Q risk factors and MD&A "
          "predict NEGATIVE returns ('Lazy Prices'). DORMANT — it never fires "
          "today: nothing on the screen path produces the similarity, and the "
          "metric barely separates a rewrite from an unrelated company's filing. "
          "Advisory only."),
    # --------------------------------------------------------- Finance concepts
    Entry("CAGR", "Finance concepts", ("compound annual growth rate",),
          "Compound annual growth rate: the smoothed yearly growth between "
          "two endpoints, (end/start)^(1/years) − 1. Report variants: "
          "revenue/FCF/EPS CAGR (higher is better) and share-count CAGR "
          "(LOWER is better — positive means dilution, negative means "
          "buybacks). Endpoint-sensitive: one distorted terminal year can "
          "flatter or hide the trend, so cross-check persistence."),
    Entry("short interest", "Finance concepts", ("short percent",),
          "Shares sold short as a fraction of shares outstanding — how "
          "much money is betting against the name. Shorts are informed on "
          "average: heavy or RISING short interest has a negative base "
          "rate, and the jump is sharper than the level. Here: feeds "
          "crowded_short — "
          "attention, with the scorer deciding direction."),
    Entry("days to cover", "Finance concepts", ("dtc", "short ratio"),
          "Short interest ÷ average daily volume: how many days of normal "
          "trading shorts would need to exit. High DTC is squeeze fuel — "
          "and, empirically, a STRONGER negative predictor than the short "
          "level itself (crowded exits are slow exits). One leg of the "
          "crowded_short flag."),
    Entry("free cash flow", "Finance concepts", ("fcf",),
          "Operating cash flow minus capital expenditure: the cash the "
          "business actually throws off after maintaining and growing "
          "itself. Much harder to dress up than EPS. Negative FCF = the "
          "business consumes cash (see negative_fcf, cash_burn). The "
          "denominator discipline behind the value axis."),
    Entry("FCF yield", "Finance concepts", ("free cash flow yield",),
          "Free cash flow ÷ market cap — the cash return you'd earn owning "
          "the whole company at today's price. The value axis's core "
          "cheapness leg: high yield is cheap IF the FCF is durable; a "
          "fading business can sport a high yield on its way down. "
          "Undefined for financials (masked)."),
    Entry("implied growth", "Finance concepts",
          ("reverse dcf", "price implied growth"),
          "The constant yearly free-cash-flow growth that today's price needs "
          "for 10 years, with 3% a year after that: a two-stage reverse DCF, "
          "solved so that the present value equals the market cap. The "
          "discount rate is an assumption shown with the number. The base is "
          "the median of the last positive years, or the 3-year average "
          "with a loss year; 'latest FCF above/below base' adds the rate "
          "on the latest year. Past growth over a "
          "few years does not show that growth will last 10 years, and a high "
          "rate alone does not show overvaluation. The range is -50% to 100%. "
          "Research-only context, never scored."),
    Entry("PEG", "Finance concepts", ("peg ratio",),
          "P/E ratio ÷ expected earnings growth: what you pay per unit of "
          "growth. Below ~1 is the classic 'growth at a reasonable price' "
          "zone. Depends on analyst growth estimates, which are routinely "
          "too optimistic — treat as a screen, not a valuation. One value "
          "leg (needs FMP; nulls when gated)."),
    Entry("ROIC", "Finance concepts", ("return on invested capital",),
          "After-tax operating profit ÷ invested capital: the return the "
          "business earns on the money put into it. Persistently high ROIC "
          "is the compounding engine — and maintaining it against "
          "competition is moat evidence. A quality leg; equity-centric, so "
          "masked for banks/insurers."),
    Entry("net debt / EBITDA", "Finance concepts",
          ("net debt to ebitda", "leverage"),
          "(Total debt − cash) ÷ EBITDA: roughly how many years of "
          "earnings it would take to repay the debt. The cleaner leverage "
          "lens (debt-to-equity breaks on buyback-shrunken equity). "
          "Negative = net cash. Primary metric behind the over_leveraged "
          "gate and the risk_off_regime exposure test."),
    Entry("PEAD", "Finance concepts",
          ("post earnings announcement drift", "earnings drift", "drift"),
          "Post-earnings-announcement drift: after a genuine earnings "
          "surprise, prices keep moving in the surprise's direction for "
          "weeks to months — the market underreacts to fundamental news. "
          "One of the oldest, most replicated anomalies. Basis of the SUE "
          "leg and the reason beat consistency shows in /deep briefs."),
    Entry("Piotroski F-score", "Finance concepts", ("piotroski", "f score"),
          "A 0–9 checklist of fundamental IMPROVEMENT — profitability, "
          "leverage, and efficiency each getting better or worse. Cheap "
          "stocks with high F-scores historically outperform cheap ones "
          "with low scores: improvement separates bargains from traps. "
          "Here: a Piotroski fraction refines the value_trap flag."),
    Entry("analyst revision", "Finance concepts",
          ("rating revision", "recommendation change", "revision"),
          "The CHANGE in sell-side rating counts over recent months, not the "
          "level of optimism. Brav & Lehavy: a high target/rating level is "
          "negatively related to realised returns — crowded names are already "
          "priced — while the revision predicts. Here: the level feeds the "
          "value sub-score through upside-to-target; the revision is "
          "research-only context, shown as +/-B/H/S over the window."),
    Entry("accruals", "Finance concepts", (),
          "(Net income − operating cash flow) ÷ assets: how much of "
          "earnings is paper rather than cash. High accruals predict "
          "NEGATIVE returns (Sloan) — accounting optimism mean-reverts. "
          "One of the few signals backtest-validated on this system's own "
          "data; rides quality as an inverted leg. Masked for financials."),
    Entry("drawdown", "Finance concepts", ("max drawdown",),
          "The peak-to-trough decline over the lookback window — the worst "
          "'bought the top' outcome holding the name. Deep-drawdown stocks "
          "are either broken or violently repricing; either way holding "
          "them is hard. Inverted into the risk sub-score (calmer scores "
          "higher)."),
    Entry("residual momentum", "Finance concepts", (),
          "The 12-1 momentum of what's left after stripping the market's "
          "contribution from a stock's returns (CAPM residuals) — trend "
          "the stock earned on its own, not by riding beta. Steadier than "
          "raw momentum and the only new signal that survived this "
          "system's live-price backtest; a live momentum leg. Short-lived "
          "— the edge decays past a few months."),
    Entry("SUE", "Finance concepts",
          ("standardized unexpected earnings", "earnings surprise"),
          "Standardized unexpected earnings: the latest earnings surprise "
          "÷ the firm's own surprise volatility — a beat measured against "
          "how surprising this company usually is. Big SUE drifts upward "
          "for a quarter (see PEAD), decaying toward the next report. A "
          "momentum leg here (ships off pending measurement); abstains "
          "when history is too short to standardize."),
    # -------------------------------------------------------- Report mechanics
    Entry("confidence", "Report mechanics", (),
          "The fraction of applicable sub-score weight actually present for "
          "this name — how much of the scorecard the data could fill in. "
          "Low confidence means the composite rests on few inputs (often "
          "FMP free-plan gating; see coverage). Very low confidence drops "
          "the name below the 'scored' validity floor entirely."),
    Entry("scored", "Report mechanics", (),
          "Whether confidence cleared the validity floor — enough of the "
          "applicable scorecard was present to trust the composite at all. "
          "A not-scored name cannot pass, rank on top, or be selected for "
          "research, whatever its number says. Sector-masked legs don't "
          "count against it (they're inapplicable, not missing)."),
    Entry("thin", "Report mechanics", (),
          "Advisory that confidence sits below the ranking comfort band: "
          "the name IS scored, but on a thinner data base than its "
          "neighbors — treat its rank as tentative and check coverage for "
          "which source dropped out."),
    Entry("abstention", "Report mechanics",
          ("masked", "sector masking", "abstain", "masking"),
          "A leg or gate that is structurally UNDEFINED for the sector — "
          "FCF or gross margin for a bank, leverage gates for an insurer — "
          "is excluded explicitly instead of silently averaged in wrong. "
          "Distinct from missing data: masked-inapplicable nulls don't "
          "count against coverage or scored. Why financials show null "
          "moat/value legs."),
    Entry("Industry and expectations", "Report mechanics", ("industry read", "guidance table"),
          "A /deep section read from recent 8-Ks: what other companies in the "
          "industry report, and how management's guidance changed. Code checks "
          "every quote and guidance figure against the filing. Consensus, "
          "multiples and base rates come from vendors and past filings. It is "
          "not a forecast and does not change the score or the call."),
    Entry("coverage", "Report mechanics", ("coverage note",),
          "Per-source fetch diagnostic: which providers answered, which "
          "were gated, rate-limited, or empty, and which output fields "
          "went null because of it. A null value usually reads 'FMP gated "
          "this symbol on the free plan', not 'the company has no value'. "
          "Check it before believing any null."),
    Entry("screening call", "Report mechanics",
          ("call", "buy hold avoid", "stance"),
          "The /deep brief's buy/hold/avoid stance with conviction, "
          "authored by Claude but bounded by deterministic guards: a "
          "tripped gate can only push it more bearish, and thin data caps "
          "conviction. Screening TRIAGE — where to spend your own research "
          "time — not investment advice, and not a backtested signal."),
    Entry("decision", "Report mechanics", ("filings-only call",),
          "A second /deep call that leads the report. It reads the brief and also the "
          "consensus, the earnings call, the guidance, the industry and the news, which "
          "the screening call ('filings-only call') does not see. The same guards apply, "
          "and a buy becomes Hold unless the plan's base value is at least 25% above the "
          "price. It has no track record yet: both calls are recorded and scored "
          "forward. Not investment advice."),
    Entry("trade plan", "Report mechanics", ("buy below", "loss case", "review by"),
          "Shown under a /deep Buy or Strong Buy. The model assumes a bear, a "
          "base and a bull rate of free-cash-flow growth for 10 years. Code "
          "computes the value per share of each one at a 10% yearly return. "
          "'Loss case' is the bear value against the price. 'Buy below' is the "
          "base value, less a safety gap in the Decision. 'Review by' is 6 "
          "months after the call or an earlier event. Code checks the "
          "arithmetic, not the assumptions. Not investment advice."),
    Entry("gated", "Report mechanics", (),
          "At least one hard gate tripped (negative FCF, over-leverage, "
          "sub-scale market cap, heavy insider selling) — the name is "
          "disqualified from passing regardless of composite. Gates are "
          "the 'no' list; see gates vs flags."),
]

_BY_ALIAS: dict[str, Entry] = {}
for _e in GLOSSARY:
    for _key in (_e.name, *_e.aliases):
        _norm = _normalize(_key)
        assert _norm not in _BY_ALIAS or _BY_ALIAS[_norm] is _e, \
            f"glossary alias collision: {_key!r}"
        _BY_ALIAS[_norm] = _e


def lookup(term: str) -> Entry | None:
    return _BY_ALIAS.get(_normalize(term))


def suggest(term: str, n: int = 3) -> list[str]:
    """Closest entry NAMES for an unknown term (deduped, match order kept)."""
    hits = difflib.get_close_matches(_normalize(term), list(_BY_ALIAS), n=n)
    names: list[str] = []
    for h in hits:
        name = _BY_ALIAS[h].name
        if name not in names:
            names.append(name)
    return names


def index_text() -> str:
    lines = ["📖 /explain <term> — glossary. Known terms:"]
    for cat in CATEGORIES:
        names = [e.name for e in GLOSSARY if e.category == cat]
        if names:
            lines.append(f"\n{cat}:\n" + ", ".join(names))
    return "\n".join(lines)


def entry_text(entry: Entry) -> str:
    return f"{entry.name}\n{entry.text}"
