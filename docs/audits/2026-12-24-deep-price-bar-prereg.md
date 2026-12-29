# 2026-12-24 — correct the price-implied growth line in `/deep`, and add a trade plan

Status: **rules fixed before any brief was made with the new text.** No return of a past call was read.

## The fault

`research/reverse_dcf.py` prints 10% minus the free cash flow (FCF) yield. That is growth **forever**, and it cannot
exceed 10%. The line and the prompt then tell the model to compare it with the revenue and FCF growth of the last few
years. The two rates are not comparable, so almost each fast grower seems to clear a low bar.

Growth needed for 10 years, then 3% a year, for a 10% yearly return:

| FCF yield | Old line | 10-year growth needed |
|---|---|---|
| 2% | 8% | 19.5% |
| 3% | 7% | 14.0% |
| 5% | 5% | 7.2% |
| 7% | 3% | 2.6% |

In 112 stored calls, a rough text search found the words "low bar" or similar in 26 briefs, 13 of them BUY. The search has
false hits. The error does not make each of these calls wrong: at a high FCF yield, the two methods are close.

This is an error correction, not tuning. Its reason is arithmetic, not a result. It can still change the buy verdict, so the
rules below apply.

## Change 1: the line

- **Rate.** The constant yearly FCF growth for 10 years, then 3% a year, that makes the present value equal to the market
  cap. The main discount rate is 10%. The line also gives the rate at 8%.
- **Base FCF.** The median of the last 3 positive years, as now. If the latest FCF is more than 1.5 times that base, the line
  also gives the rate on the latest FCF.
- **Base rate.** The line adds the committed table's next-year growth for companies of similar size and growth. It states that
  the table covers one year and survivors only, so it is optimistic as a guide to 10 years.
- **Abstention.** No line for banks, insurers and real estate investment trusts, because their FCF does not measure
  what an owner can take out. The report cell already does this.
- **Prompt.** The model must compare the rate with the realized growth **and** the base rate, and say if the filing supports that
  growth for that long. Three years of faster growth is not proof of a low bar. A high rate is not proof of overvaluation.

## Change 2: the trade plan

- **The model gives** three 10-year FCF growth assumptions (bear, base, bull), one reason for each, and one review
  event. It gives them for every stance.
- **Code computes** the value per share for each one at a 10% return, with the same formula. The base is the latest FCF when the
  1.5 rule applies, otherwise the median.
- **The brief shows, for a final BUY or STRONG_BUY only:** the loss case (bear value against the price), "buy below" (the base
  value), the bull value, and "review by" (6 months after the call, or the event if it is earlier).
- **It is not a guard.** If the price is above "buy below", the brief says so. The stance does not change. A rule that uses this
  number to change the stance needs its own pre-registration.
- **Abstention.** No plan without a usable FCF base, for the sectors above, or if the assumptions are missing, out of order or
  outside −50% to +60%. The brief gives the reason.

## Check before release

This check compares text and stances. It cannot show that the new calls are better.

- **Names.** From the stored records on 2026-12-24, the 8 tickers with the newest BUY call and the 8 other tickers with the newest HOLD
  call. A stance is the final stance of the ticker's newest record. If a filing cannot be read, take the next name.
- **Arms, on identical inputs for each name:** the old prompt twice, then the new prompt once. The second old run measures the
  noise of the model.
- **Release needs all of these:**
  1. The new arm gives a parsed brief for at least 15 of 16 names.
  2. The share of verified quotes in the new arm is at most 5 points below the mean of the old arms.
  3. At least 14 of 16 new briefs have a plan or a stated reason for no plan. Each computed value is correct when
     recomputed by hand for 3 names.
  4. No new brief compares the 10-year rate with a perpetual rate, or calls the bar low only because of past growth.
- **Report, do not test:** the stance changes from old to new, beside the changes from old to old.
- **Stop and ask the owner** if more than 6 of the 8 BUY names lose a bullish stance. The new text would then nearly remove the BUY.
- One correction of the prompt text is permitted if rule 1, 3 or 4 fails. Do not correct it because of the stance changes.

## Result of the check (2026-12-24)

48 runs on `claude-sonnet-5-5`, 16 names, one set of saved inputs for each name. All runs gave a brief at the first attempt. The
Financial Modeling Prep daily quota was used up, so no input had an analyst price target. No return was read.

| Name | Stored | Old 1 | Old 2 | New | Price | Bear / base / bull value |
|---|---|---|---|---|---|---|
| NFLX | BUY | BUY | BUY | BUY | 65.59 | 31.37 / 45.48 / 61.21 |
| INTU | BUY | BUY | BUY | BUY | 284.41 | 282.53 / 509.23 / 795.30 |
| UBER | BUY | BUY | BUY | BUY | 61.67 | 41.13 / 74.14 / 124.69 |
| IT | BUY | HOLD | HOLD | HOLD | 175.25 | none: no free cash flow in the data |
| G | BUY | HOLD | BUY | HOLD | 43.35 | 30.53 / 50.78 / 79.23 |
| TW | BUY | BUY | BUY | HOLD | 126.23 | 63.47 / 99.08 / 143.57 |
| LMAT | BUY | HOLD | HOLD | HOLD | 76.41 | 52.26 / 75.70 / 109.76 |
| DECK | BUY | BUY | BUY | BUY | 76.37 | 48.97 / 115.43 / 167.20 |
| GOOG | HOLD | HOLD | HOLD | HOLD | 288.80 | 56.25 / 125.80 / 264.03 |
| META | HOLD | HOLD | HOLD | HOLD | 740.27 | 250.03 / 419.54 / 705.38 |
| NVDA | HOLD | BUY | BUY | BUY | 141.83 | 57.89 / 140.85 / 293.20 |
| ELV | HOLD | HOLD | HOLD | HOLD | | none: insurer |
| ABT | HOLD | HOLD | HOLD | HOLD | 108.03 | 51.11 / 68.64 / 92.38 |
| PFE | HOLD | HOLD | HOLD | HOLD | 26.71 | 13.38 / 22.13 / 32.01 |
| LULU | HOLD | AVOID | HOLD | AVOID | 96.18 | 75.67 / 173.62 / 337.08 |
| TXT | HOLD | HOLD | HOLD | HOLD | 82.41 | 49.40 / 82.16 / 110.49 |

- **Rule 1: pass.** 16 of 16 parsed.
- **Rule 2: pass.** Verified quotes: 435 of 435, 413 of 413, and 411 of 411 in the new arm.
- **Rule 3: pass.** 14 plans and 2 stated reasons. A separate formula gave the same values for all 14 plans.
- **Rule 4: not passed on a strict reading.** No brief used a perpetual rate. But UBER says "The bar is still low" from past
  revenue and FCF growth, with no use of the base rate. INTU makes a similar comparison without the word "low". Only NFLX
  names the base rate, although the prompt asks for it.
- **Stop rule: not reached.** 4 of the 8 BUY names are not BUY in the new arm. Two of them (IT, LMAT) are also HOLD in both old
  runs, and G is HOLD in one.
- **Stance changes:** old 1 to old 2: 2 (G, LULU). Old 1 to new: 1 (TW). Old 2 to new: 3 (G, TW, LULU). Only TW differs from both
  old runs.

Seen in the check, outside the rules:

- NFLX is a BUY at a price above its own bull value. The plan makes this visible and does not change the stance.
- When the latest FCF is well below the median (LULU: $922M against $1,583M), the plan uses the median and is too generous.
- For IT the reason text says that there is no positive FCF. The FCF is missing from the data, not negative.

## Amendment before the second run (2026-12-25)

The owner approved these changes after the first result. They were written before any brief was made with them.

- **Prompt (the one permitted correction, for rule 4).** The model must state the base rate beside the needed rate, or say that
  there is none. It can call the bar low only with that rate and a reason other than past growth why the growth can last.
- **Prompt, second part.** A review found that the text did not say which FCF the plan starts from, so the model could assume
  growth from another base than the code. The text now names the base, and asks for a recovery or fall to be in the rate.
- **Base FCF (a code change).** The 1.5 rule now works in both directions. If the median is more than 1.5 times a positive latest
  FCF, the line also gives the rates on the latest FCF, and the plan uses the latest FCF. If the latest FCF is zero or
  negative, the line says so and there is no plan. Without this rule, a falling FCF gives values that are too high.
- **Reason text (a code change).** If the data has no FCF, the brief says that the data is missing.
- **Second run.** The new arm only, once, on the 16 saved inputs. The old arms stay as they are. Rules 1 to 4 and the stop rule
  apply again, on the strict reading of rule 4. No more prompt corrections: if a rule fails, the change is not released
  without a new decision from the owner.
- The base FCF change was chosen after a look at LULU, so its result for LULU is not independent evidence.

## Result of the second run (2026-12-25)

The Claude usage limit stopped the run after 10 names. The other 6 ran once after the reset, on the same inputs and prompt.

| Name | Old 1 | Old 2 | New | Price | Bear / base / bull value |
|---|---|---|---|---|---|
| NFLX | BUY | BUY | HOLD | 65.59 | 33.79 / 52.77 / 76.38 |
| INTU | BUY | BUY | BUY | 284.41 | 227.68 / 509.23 / 795.30 |
| UBER | BUY | BUY | BUY | 61.67 | 59.35 / 115.79 / 180.20 |
| IT | HOLD | HOLD | BUY | 175.25 | none: no free cash flow in the data |
| G | HOLD | BUY | BUY | 43.35 | 37.89 / 63.40 / 91.93 |
| TW | BUY | BUY | HOLD | 126.23 | 68.34 / 114.96 / 179.07 |
| LMAT | HOLD | HOLD | HOLD | 76.41 | 48.55 / 75.70 / 109.76 |
| DECK | BUY | BUY | BUY | 76.37 | 64.65 / 124.27 / 180.11 |
| GOOG | HOLD | HOLD | HOLD | 288.80 | 56.25 / 125.80 / 264.03 |
| META | HOLD | HOLD | HOLD | 740.27 | 151.19 / 389.49 / 817.47 |
| NVDA | BUY | BUY | BUY | 141.83 | 62.30 / 151.69 / 390.52 |
| ELV | HOLD | HOLD | HOLD | | none: insurer |
| ABT | HOLD | HOLD | HOLD | 108.03 | 44.17 / 63.74 / 92.38 |
| PFE | HOLD | HOLD | HOLD | 26.71 | 12.48 / 22.13 / 32.01 |
| LULU | AVOID | HOLD | HOLD | 96.18 | 57.46 / 101.06 / 169.11 |
| TXT | HOLD | HOLD | HOLD | 82.41 | 49.40 / 82.16 / 119.02 |

- **Rule 1: pass.** 16 of 16 parsed.
- **Rule 2: pass.** Verified quotes: 427 of 429 (99.5%), against 100% in the old arms.
- **Rule 3: pass.** 13 plans and 3 stated reasons. A separate formula gave the same values. GOOG had good assumptions, but the
  model put the plan beside the call. The code now reads both places; the GOOG values in the table come from the saved answer.
- **Rule 4: pass, with one weak point.** All 14 briefs with a growth line state the base rate. No brief uses a perpetual rate. In
  NVDA, one thesis sentence says that the price "needs far less than recent growth". The same brief gives the base rate, the company's
  guidance and the doubt about 10 years, so the brief does not rest on past growth only.
- **Stop rule: not reached.** 3 of the 8 BUY names are not BUY (NFLX, TW, LMAT). LMAT is also HOLD in both old runs.
- **Stance changes:** old 1 to old 2: 2. Old 1 to new: 5. Old 2 to new: 3. NFLX, TW and IT differ from both old runs. IT has no
  growth line, so the new line cannot be the cause there.

The check does not show that the new calls are better. Only the forward scorecard can.

## After release

- The change regenerates every brief. The pre-registration of the scorecard says that a prompt change does not reset its
  population, so its rules stay.
- The owner approved the release on 2026-12-25. The prompt fingerprint of the released version is `6445ca40`.
  `shortlist-calls --prompt 6445ca40` scores the new version alone, as a diagnostic.
- After release, make no other change to the prompt or the guards without a new note.

## Amendment (2026-12-29): loss years in the base

The base FCF rule changes when a loss year is among the last 3 years. The rule, the reason and the limits of the evidence are in the
amendment of the same date in `2026-12-25-deep-decision-prereg.md`. The two prompts now say that growth starts from the base that
the line names. The owner approved this before any run with the new text.

## Known limits

- One growth rate for 10 years is a simple model. It ignores margins, stock compensation and new debt.
- The base-rate table uses revenue growth, not FCF growth.
- The three assumptions are the model's judgment. Code checks the arithmetic, not the judgment.
- That fewer false buys give better returns is a hypothesis. Only the forward scorecard can test it.
