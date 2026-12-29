# 2026-12-25 — pre-registration: is the `/deep` decision better than the screening call?

Status: **pre-registered, not yet measured.** The author wrote these rules before any decision had a
forward return. Tool: `shortlist-calls --decisions` (`backtest/calls.py`).

## The question

The screening call sees the filings, the screen data and the peer table. It does not see the consensus, the
earnings call, the guidance, the industry read or the news, although the brief shows them. The decision section
(`research/decision.py`) makes a second call from all of it. The reason for the change is this gap in the
evidence, not a result of `shortlist-calls`.

The screening call, its prompt and its guards do not change. Its own pre-registration
(`2026-12-13-deep-call-scorecard-prereg.md`) stays in force.

## Method, fixed before any result

- **Population.** Each shown decision under `research.output_root`, for all versions. Forward only: the model's
  training data can include past prices.
- **Entry, exit, return, independence, delisting and t-statistic.** As in the 2026-12-13 note. The entry follows the
  decision's own `as_of` date.
- **Bullish** is STRONG_BUY or BUY, after the guards.
- **The value rule is part of the decision.** A buy above the plan's own base value becomes HOLD. No other threshold
  comes from this plan.

## Evaluation and pass rules (h = 6)

Evaluate each test **once**, on the first run that has enough matured calls. Earlier runs are diagnostics.

1. **Validity.** `lost_share` ≤ 10%. Above that, the result is invalid.
2. **Primary: is the decision a buy signal?** At least 30 bullish and 30 non-bullish calls. Pass: `bullish minus rest`
   > 0 with clustered t ≥ 2.
3. **Paired: is it better than the screening call?** At least 30 calls where exactly one of the two is bullish. The excess
   return counts with its sign when the decision is the bullish one, and with the opposite sign when it is not. Pass:
   mean > 0 with clustered t ≥ 2.
4. **Report, do not test:** the share of bullish decisions, how often a bullish decision made money, the conviction rows,
   and the calls that the value rule changed.

## What a result means

| Result | Action |
|---|---|
| Rule 3 passes | The decision replaces the screening call as the main call |
| Rule 3 has t ≤ 0 | The decision stops leading the report. Remove it, unless rule 2 passes |
| Rule 2 passes | Remove the words "not yet verified" |
| Rule 2 has t ≤ 0 | The decision is not a buy signal. It stays a reading aid, or it is removed |
| t between 0 and 2 | Inconclusive. Continue to collect calls |

Until rule 2 passes, the section says "not yet verified". Do not change the prompt, the value rule or the guards
because of an interim result. A change for another reason needs a dated amendment here.

## Amendments

- **2026-12-25, before any decision had a forward return.** Two inputs held wrong numbers: a P/E on the last
  fiscal year with the name `pe_ttm`, and a net number of analysts that counted one changed rating twice. The
  consensus rows also withhold revision counts that the vendor's own average contradicts. The prompt, the
  guards and the pass rules do not change. The version changes, so a brief gets a new decision.
- **2026-12-25, before the runs: a batch for the forward record.** The owner approved 10 to 15 extra `/deep` runs. The rule
  uses dates only: the 12 researched names with the oldest newest brief and no decision, oldest first. They are CVX, WDC,
  PLTR, EWSB, MELI, SNDK, TACT, ORCL, ASTS, INTC, BMY and MPC. The owner chose each name before this batch. A daily vendor
  limit can move some runs to a later day. The population rule and the pass rules do not change.
- **2026-12-25, before any decision had a forward return.** After a share split, the last-year P/E, the usual P/E, and the EPS and
  share rows were on the old share basis. They are now restated. The SNDK decision of this date saw a P/E of 1.19, and not 9.5.
  It stays in the population. The prompt instructions, the guards and the pass rules do not change.
- **2026-12-29, before any decision had a forward return: loss years in the FCF base.** The base was the median of the last 3
  *positive* years, so a loss year disappeared. For SNDK (FCF $11,494M, -$120M, -$475M), one peak year became the base. When the latest
  year is positive and one of the last 3 is not, the base is now the mean of the 3 years. If that mean is not positive, there is no
  plan, and a buy becomes HOLD. The line names the years in the base, and the prompt tells the model not to count a change
  that the base already contains (seen in the CVX bear case). This corrects arithmetic; no return was read. In a replay of the saved
  decisions, only SNDK and WDC get a new base. The fault was found by a look at SNDK and CVX, so they are not
  independent evidence. Past calls stay in the population, and the pass rules do not change.
- **2026-12-29, before any decision had a forward return: a safety gap, and no buy without a value.** This replaces
  the value rule under Method, and its sentence "No other threshold comes from this plan". A buy now becomes HOLD (1) when
  the plan's base value is less than **1.25 times** the price, before 1.00 times, and (2) when the plan has no computed value,
  with the exception of banks, insurers and REITs. Both parts can only stop a buy. The reason is stability: on identical
  evidence, repeats of the final call changed between BUY and HOLD for names with a value near the price. The author chose the
  gap after 3 repeats each on SNDK, IT and UBER, so these names are not independent evidence. No return was read. 1.25 is a
  judgment. It is fixed: do not change it because of an interim result. Past calls stay in the population, and the
  pass rules and the floor of 30 do not change. Fewer buys make rule 2 slower: on the 14 saved names, buys fall from 2 to 1.
  A prompt that asks for the estimate first was tested apart, for stability only, and not released:
  `2026-12-29-estimate-first-prereg.md`.

## Known limits

- **It can take years.** The two calls share most of their evidence, so they will often agree. Rule 3 can need much more
  time than rule 2.
- The decision reads the brief, which the same type of model wrote. The two calls are not independent.
- The user chooses the names. Rules 2 and 3 compare calls inside that choice.
- News headlines are unattributed claims, and a headline can try to influence the model. The model has no tools, the
  answer has a fixed shape, and one headline must not outweigh the other evidence. This lowers the risk but does not remove it.
