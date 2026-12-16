# Two ideas probed and declined: per-name macro sensitivity, and 10b5-1 plan disclosures (2026-12-16)

**What this note is.** Evidence as of its date for two display-line ideas for `/deep`. Neither
was built. The probes ran on 2026-12-15 and 2026-12-16 against the two backtest universes
(`universe_largecap.txt`, `universe_smallmid.txt`). Pass rules were written before the data was
fetched. Scripts: `scripts/probe_macro_sensitivity.py`, `scripts/probe_10b51_disclosures.py`.

## 1. Per-name macro sensitivity

**Idea.** Show in `/deep` how much a stock moves with the 10-year yield, the credit spread, oil
and the dollar, as a "know the business" line. Not a score input.

**Method.** Weekly Friday-to-Friday regression of each stock's log return on SPY, the change in
`DGS10`, the change in the credit spread, the WTI log return (`DCOILWTICO`) and the broad dollar
log return (`DTWEXBGS`). Yahoo adjusted closes, FRED official API.

The registered credit factor was the ICE BofA HY OAS (`BAMLH0A0HYM2`). FRED now serves that
series only from 2023-12, so the run used Moody's Baa−10y spread (`BAA10Y`). The swap was made
before any beta was seen. The live macro overlay reads only the latest HY OAS value, so it is
not affected.

**Pass rules.**
- Test A (stability): Spearman rank correlation of each beta between 2013–2019 and 2020–2026,
  ≥ 0.5 in both universes.
- Test B (out of sample): the rate beta estimated on 2017–2021 against the 2022 market-adjusted
  return. The 10-year yield rose 2.36 points in 2022. Pass: positive and |t| > 2 in both
  universes.

**Results.**

| Beta | Test A large cap | Test A small/mid | Test B large cap | Test B small/mid |
|---|---|---|---|---|
| Rate | +0.67 (t 8.0, n 79) pass | +0.63 (t 9.1, n 125) pass | +0.10 (t 0.9) | +0.22 (t 2.6) |
| Credit (Baa−10y) | +0.14 fail | −0.04 fail | −0.30 (t −2.7) | −0.07 |
| Oil | −0.01 fail | +0.20 fail | +0.24 (t 2.1) | +0.25 (t 3.0) |
| Dollar | +0.42 fail | +0.31 fail | −0.18 | +0.02 |

The rate beta passes Test A and fails Test B in large caps. Credit, oil and dollar betas fail
Test A. The oil result in Test B was not a registered test.

**Why it is declined.**
- The extreme rate betas are sector: utilities (NEE, DUK), homebuilders (MHO, GRBK),
  housing retail (HD, LOW) at one end; banks and brokers (JPM, WFC, SCHW, BAC) at the other. A
  reader already knows these names are rate-sensitive.
- The names where the line would add information are the unstable ones. SPGI went from
  +0.021 to −0.068 between windows; LOW from −0.023 to −0.090. The stability correlation comes
  mainly from the obvious names at the two ends.
- It did not forecast the 2022 rate shock in large caps.

**Reopen if** a sector-neutral version (beta minus its SIC-2 median) passes Test A in both
universes. Do not reopen credit, oil or dollar betas on this data.

## 2. 10b5-1 plan adoptions and terminations (Reg S-K Item 408)

**Idea.** Since 2023, 10-Qs and 10-Ks disclose officer and director trading-plan adoptions and
terminations, tagged in inline XBRL (`ecd:` taxonomy). `/deep` does not read it: it reads only
Part II Item 1A of the 10-Q, and the disclosure is in Item 5.

**Method.** For each name, the submissions JSON from `data.sec.gov`, then each 10-Q and 10-K
filed after 2025-12-15, fetched by its full archive path (the short filing-index URL returns
403: `2026-10-10-sec-filing-index-403.md`). The flags `Rule10b51ArrAdoptedFlag`,
`Rule10b51ArrTrmntdFlag` and the `NonRule10b51` pair are read from the `ixt:fixed-true/false`
format attribute. The date tags are not used: many filers put the date only in the text block.
1,127 requests through `SecThrottle`, no 429 or 503. Seven tickers had no CIK.

**Drop rule.** Drop if fewer than about 10% of names show any adoption or termination in 12
months, or if terminations almost never occur.

**Results.**

| | Large cap (80) | Small/mid (146) |
|---|---|---|
| Filings with `ecd:` tags | 309 of 317 | 562 of 584 |
| Names with ≥ 1 adoption | 45 (56%) | 60 (41%) |
| Names with ≥ 1 termination | 13 (16%) | 11 (8%) |

A termination with no adoption in the same filing (a stop, not a replacement) occurred at 10 of
226 names: AGYS, BL, CRM, FORM, GOOGL, INTU, NEE, RPD, UBER, VRNS. Some filers tag the flags
with no person name (GOOGL).

**Why it is declined.** The data passes the drop rule and is clean. It is declined on value:
- An adoption is planned selling. Form 4 already shows the sales, and the insider score already
  forgives 10b5-1 sales.
- A stop is the only event the rest of `/deep` cannot show, and it occurs at about 4% of names a
  year. A return test would need many years.
- The plan abuse that the literature measured is mostly before the 2023 amendments, which added
  a cooling-off period.

**Reopen if** `/deep` needs more insider context, as one deterministic line in the insider part
("10b5-1 plans, last 4 quarters: N adopted, M terminated, who"). The probe shows the parse is
reliable. Not as a score input.
