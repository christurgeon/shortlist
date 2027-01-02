# 2027-01-02 — do stocks that several insiders buy beat similar stocks?

Status: **pre-registered, not measured.** The rules are fixed when this note merges. A change after that needs a dated
amendment here, made before the run. Program: `scripts/probe_insider_clusters.py`.

The user asked for insider purchases as a source for `/ideas`. `2026-08-11-scout-retirement.md` needs new evidence before
an insider source comes back. `2026-12-24-insider-prereg.md` measured all insider trades together, and it says
that a purchases-only signal needs its own test. This is that test.

## What was seen before the rules

No return was joined to an insider purchase. These are counts only.

1. **Events.** With a limit of $25,000 for each insider, about 4,200 (stock, month) pairs have two or more buyers in 30
   days: about 580 in the large group and 3,600 in the small group. Counts for limits of $10,000 and $100,000 were also seen.
2. **They bunch in time.** March to May 2020 has the most. So each calendar month counts once, not each event.
3. **The price data has been used.** `2026-12-25-pit-price-universe-verdict.md` measured `risk` and `momentum` on it. That
   test did not use insider data.
4. **Published results.** Older studies find a gain after group purchases, mainly in small companies. Newer informal
   tests find little after 2010. Only summaries were read, not full papers.

## Data, fixed

- **Prices, membership, delisting, final loss and the 5x guard:** as in `2026-12-24-pit-price-universe-prereg.md`, from the
  saved store. It holds names that later stopped trading. Price at least $5 and $2 million traded a day.
- **Insider trades:** the SEC quarterly Form 3/4/5 data sets, 2017q1 to 2026q3.
- **A purchase** is a non-derivative trade with code P on an original Form 4, by an officer or a director, not marked as a
  10b5-1 plan, not marked as a disposal, and filed 0 to 30 days after the trade. A Form 4 with several owners counts as one insider. The same
  trade (day, shares and price) that several insiders report counts for one insider.

## Signal, fixed

T is the first of each month from 2017-09 to 2026-09. C is the last trading day on or before T. Count the purchases that were
filed from C − 30 days to the day before C.

- **Group purchase:** two or more insiders, each with at least $25,000 in total.
- **One buyer:** exactly one such insider.
- **No insider:** no purchase of any size, and at least one Form 3, 4 or 5 in the 365 days before C. Only these stocks are
  controls. Most foreign companies did not file these forms, so their purchases would not show.

## Return, fixed

- Buy at the close of C. Hold 6 months. The monthly periods run from one C to the next.
- **Similar stocks:** the mean return of the "no insider" stocks with the same start month, size group (`large` or `small`),
  fifth by past 126-day return, third by volatility (252 days) in that fifth, and half by dollar volume in that third. Insiders often buy after a
  fall, and volatile small stocks did worse in the earlier test, so both must match.
- **Calendar months.** In each of the 109 months, take the mean of (stock − similar stocks) over all group purchases of the
  last 6 start dates. One month is one observation.
- **Cost:** 0.5% for a purchase and a sale together, spread over the 6 months.
- **Statistics:** the plain t and the Newey-West t with 5 lags. The smaller one counts.
- **Final loss for a distress exit:** 0%, −30% (the headline) and −100%.

## Checks before the run

The program refuses to run if one fails. They show no return of a stock that insiders bought.

1. The returns equal the saved h = 1 returns of the earlier test within 1e-9.
2. Each cell with a group purchase has at least 5 control stocks.
3. From the sixth month, each month holds at least 20 group purchases.
4. In 200 draws of random control stocks from the same cells, the mean gain is below 0.05% a month in size, and at most 6% of
   the draws have t ≥ 2.

## Review before the run

A separate reviewer read the rules, the program and the SEC rows, and computed no return of an insider stock. Changes that came from
the review: foreign companies left the controls, volatility joined the matching, disposals left the purchases, and repeated
lots of one insider now all count. The review found no look-ahead. On synthetic data, the program found a planted gain.

## Pass rules

**Pass** needs all of these:

1. The net gain against similar stocks has t ≥ 2 in the −30% version, and a mean above 0 in all three versions.
2. The net gain against SPY has a mean above 0.
3. Group purchases have a higher mean than one buyer.
4. The mean net gain is above 0 in the first half and in the second half of the months.

Rule 2 is the difficult one. Random control stocks from the same cells trailed SPY by about 0.5% a month after the cost, because most are
small companies in a period when the largest ones led. So a real but moderate gain can end as inconclusive. The rule stays:
`/ideas` has no use if SPY is the better choice.

**Not supported:** the mean net gain against similar stocks is 0 or less in the −30% version. **Inconclusive:** any other result.

| Result | Action |
|---|---|
| Pass | Group purchases may become a source of `/ideas`, with these definitions. No score, gate or flag changes |
| Not supported or inconclusive | No insider source. Nothing changes |

One run. Do not run it again with other limits, windows, horizons, groups or costs. New evidence is data that this run did not use.

## Reported, not tested

One buyer, three or more buyers, groups without the lots that share a day and a price (these can be automatic plans), each size group, the result without the start dates of March to May 2020, the gain in each month of
the holding, and the share of stocks that beat SPY. None of these can change the verdict.

## Known limits

- **No very small companies.** The effect can be larger there, but those stocks are difficult to trade.
- **One period,** mostly a rising market.
- **Value and sector are not matched.** Insiders buy cheap stocks, so a gain can come from the low price and not from the insider.
- **Some groups are not independent decisions,** such as family trusts. Plan purchases before 2023 are not marked.
- **A few prices in the SEC rows are wrong.** They can only move an insider above the $25,000 limit.
- **Code P includes purchases in a share offering,** which can carry less information.
- **Up to a month of delay.** A group purchase waits for the next start date, so a gain in the first days is missed. `/ideas` would
  also be late.
