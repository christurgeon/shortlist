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

## After release

- The change regenerates every brief. The pre-registration of the scorecard says that a prompt change does not reset its
  population, so its rules stay.
- Record the release date and the new prompt fingerprint here. `shortlist-calls --prompt` scores the new version alone, as a
  diagnostic.
- After release, make no other change to the prompt or the guards without a new note.

## Known limits

- One growth rate for 10 years is a simple model. It ignores margins, stock compensation and new debt.
- The base-rate table uses revenue growth, not FCF growth.
- The three assumptions are the model's judgment. Code checks the arithmetic, not the judgment.
- That fewer false buys give better returns is a hypothesis. Only the forward scorecard can test it.
