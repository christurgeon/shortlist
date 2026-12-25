# 2026-12-24 — do `momentum` and `risk` predict returns when dead names are included?

Status: **pre-registered, not built, not measured.** The author wrote these rules before any signal or
forward return was computed on this universe. The rules are fixed when this note merges. A change after
that needs a dated amendment here, made before the run.

`risk` has weight 0.0 (`2026-09-25-risk-tilt-disable.md`). Its reopen condition is a survivorship-free
universe. `momentum` has weight 0.08, and no result on both universes supports it. Both use prices only, so
the free Alpaca bars can test them (`2026-12-24-alpaca-free-plan.md`).

## What was seen before the rules

These are data checks. None uses a signal or a forward return on the new universe.

1. **The archived SEC ticker file was frozen until 2019-09.** The copies from 2017-08-28 to 2019-09-10 hold
   the same ~6,255 rows, apart from about 6. They have KHC and HPE (listed in 2015) but not SNAP (2017-03).
   The copy of 2019-09-14 is the first live one, with 13,548 rows.
2. **The frozen copies have no look-ahead.** Each was public before the date that uses it. They lack the
   listings after about 2016, so the early universe is smaller and older. This is not a survivor filter.
3. **Archive age.** Over the monthly grid below, the age of the newest copy is 104 days at most. One copy
   (2021-12-29) failed to download.
4. **The Alpaca asset list cannot replace the SEC file.** It omits SIVB, TWTR, BBBY, ATVI and most other
   known dead names.
5. **Symbol mapping.** For SIVB, TWTR, RAD and SBNY, an `asof` date in the life of the name returns its
   bars to the last trade. FB continues as META. BBBY with a late `asof` joins a later issuer after a gap
   of 27 months.
6. **Blank-check companies and funds.** In 2021, 1,879 of 12,778 rows match the title filter below. Such a
   security trades near its cash value, so it would be a false "calm" stock.

7. **The first ticker of a CIK is often not the common stock in the older copies.** `build_cik_to_ticker` gives
   MWR for Morgan Stanley, GSJ for Goldman Sachs and BLW for Citigroup in the frozen copies, and AMJ (a note)
   for JPMorgan in 2020-06.

The known results on the two committed universes were also seen: `risk` is negative at every horizon, and
`momentum` is weak. Those universes hold survivors only.

## Data, fixed

- **Bars.** Alpaca daily bars, `feed=sip`, from 2016-01-04 to **2026-11-30** (DATA_END). `adjustment=all` for
  signals and returns. `adjustment=raw` monthly bars for the price and volume limits.
- **Benchmark.** SPY from the same source, with the same adjustment.
- **Copies.** Only the archived copies that the grid uses count (93 copies).
- **`asof`.** Fetch each (CIK, ticker) pair with two `asof` dates: the first and the last used copy that has the pair. At T,
  use the first-copy series if it has a bar with volume on C, otherwise the last-copy series. Never join the two.
  One late date alone can delete history: RAD then starts in 2019-04. The monthly bars use the same `asof` as the
  daily series.
- **Segments.** Drop each bar with zero volume. Split a series at each gap of 20 or more SPY trading days. An
  observation at T uses only the segment that holds its start close. A segment is never joined to another.

## Universe at grid date T, fixed

C is the last SPY trading day on or before T. A name is in the universe when all of these are true:

1. It is in the newest archived copy dated on or before T. Remove outer spaces and use upper case. Keep only the forms
   `^[A-Z]{1,5}$` and `^[A-Z]{1,4}[-./][A-C]$`, and send the second form to Alpaca with a dot. Map BRKA and BRKB
   to BRK.A and BRK.B. All other forms are out.
2. Its title in that copy does not match either pattern, without regard to case:

   ```
   \b(acquisitions?|blank check|spac|etf|etfs|etn|fund|funds|ishares|spdr|proshares|index)\b

   \b(qqq|grayscale|currencyshares|sprott physical|merk gold trust|hedosophia|tontine|merger (corp|co)|(churchill|warburg pincus|perception|motive) capital corp|(gores|landcadia) (holdings|metropoulos|technology|guggenheim)|reinvent technology|growth opportunit(y|ies) corp|partnering corp|(blackrock|invesco|nuveen|eaton vance|putnam|mfs|dws|pimco|western asset|gabelli|gamco|guggenheim|calamos|angel oak|pioneer|allspring|wells fargo)\b.*\btrust)\b
   ```
3. In the last complete calendar month before T, its last raw close is at least **$5**, and its mean daily
   dollar volume (VWAP × volume ÷ SPY trading days) is at least **$2 million**.
4. Its segment has a bar on C, and at least 200 closes through C.
5. Its realized volatility over the last 252 days is at least **5%** a year (`_yh_annualized_vol`). This removes
   securities that trade near a fixed cash value and that the title does not show. It does not remove a pending cash deal, because
   the announcement jump stays in the window.
6. It is the only security of its CIK. If more than one ticker of a CIK passes rules 1 to 5, use the one with the highest
   dollar volume in rule 3, then the first in alphabetical order. Four issuers have notes that trade more than the
   stock, so their ticker is fixed: JPM (19617), BMO (927971), CS (1159510) and DB (948046 and 1159508). The
   note issuers Barclays Bank PLC (312070), Credit Suisse AG (1053092) and UBS AG (1114446) are out. A ticker under
   two CIKs counts once.

**Two groups.** At each T, rank the universe by the dollar volume in rule 3. `large` is the top 500. `small` is
the remainder. Each group is one test universe. They share dates, so they are not independent evidence.

## Signals, fixed

Both come from the real functions: `snapshot_from_closes_dated`, then `snapshot_to_metrics`, giving `m`.

- **`risk`:** `scoring.risk_score(m, thresholds)`. A calm name scores high.
- **`momentum`:** the production sub-score, `scoring._subscores(m, config, "unknown")[0]["momentum"]`, not rounded. Its legs here
  are `price_vs_200dma`, `rel_strength_6m` and `residual_momentum`. `scoring.momentum_score` is not
  used, because it has the base legs only.

The report records the `config.yaml` commit. Both use closes through C only.

## Forward return, fixed

- **Exit date E.** The SPY trading day that `_nearest_trading_idx(T + h months, 5)` gives on the SPY series.
- **A name with a bar on E** exits at that close. If it has later bars in the segment but none on E, it exits at its last bar
  before E. In both cases its return is close ÷ close_C − 1, with no loss.
- **A name that stops trading.** If the last bar L of the segment is before E, the name exits at L, also if it trades again later.
  Its return is (close_L ÷ close_C) × (1 − loss) × (SPY_E ÷ SPY_L) − 1.
- **Excess.** Subtract the SPY return from C to E. Do not call `PriceHistory.forward_return` for this: it takes the nearest bar
  within 5 days, so a name that dies just before E would escape the loss.
- **Final loss.** The last close is not always the final value. The loss is 0 unless the stop is a **distress exit**. That is
  a stop with no merger record from Alpaca (`cash_merger`, `stock_merger` or `stock_and_cash_merger`, with the symbol as the
  acquired company) within 30 calendar days of L, where the last close is 50% or less of the highest close in
  the last 252 trading days.
- **Three versions of that loss:** 0%, **−30%** (the headline) and −100%. The −30% is the Shumway (1997) average for
  performance delistings, <https://doi.org/10.1111/j.1540-6261.1997.tb03818.x>. No other loss is run.
- **The 5x guard stays** (`_MAX_DAILY_GAIN`). It removes a window because of its outcome, so the report must
  give the number of removed windows and their dates.

## Grid, fixed

First of the month from **2017-09-01**, step = horizon, with T + h months on or before 2026-10-30.

| h | Periods | Use |
|---|---|---|
| 1 | 109 | Test |
| 3 | 36 | Sign check |
| 6 | 18 | Reported only. Below the 24-period floor |

## Checks before the result is read

The tool computes these first and stops if one fails. A failure is a data or code fault, not a result.

1. **Instrument.** On the committed `largecap` names, from the grid start, compare the h = 1 IC on Alpaca prices with the IC
   on Yahoo prices, for `risk` and `momentum`. The mean absolute difference per date is at most 0.01. These
   names are already measured, so this check shows nothing new.
2. **Breadth.** Each group has at least 200 names on every h = 1 grid date.
3. **Archive age.** Every grid date has a copy that is 135 days old or newer. If a copy does not download, use the
   one before it, and report this. The limit permits one failure at the widest gap (129 days).
4. **Known dead names.** Take the names in `KNOWN` of `probe_alpaca_delisted.py` that a used copy holds. Each has a segment
   that reaches its date in that list. Each one in the frozen copies has at least 200 closes on 2017-09-01. At
   most one name may fail. Also report, for each year, the pairs with no bars. That number has no limit, because
   most are over-the-counter names.
5. **Dead names are present.** The universe holds SIVB, TWTR and ATVI on a date in 2022, and each has an exit.

For check 1, use DATA_END as the `asof`, and print only the differences. The tool prints the check results before any IC. After a
failed check, only a code or download fault may be corrected. A change to a limit, a filter or a rule needs a
dated amendment before any IC on this universe is computed.

## Pass rules

A signal passes when all of these are true, in **both** groups and in **all three** loss versions:

1. Cross-sectional rank IC mean > 0 with t ≥ 2 at h = 1.
2. Cross-sectional rank IC mean > 0 at h = 3.

The two signals are judged separately.

## What a result means

| Result | `risk` | `momentum` |
|---|---|---|
| Pass | The leg may be reopened. A weight above 0.0 needs its own pre-registered composite test | The weight stays at 0.08, now with evidence. An increase needs its own test |
| h = 1 mean ≤ 0 in **both** groups, in the −30% version | Closed. This reopen condition is used | Recorded as not supported. The weight stays, because this test does not measure the composite. A removal needs its own test |
| Any other result | Inconclusive. The weight stays 0.0 | Inconclusive. The weight stays 0.08 |

"Closed" means that the reopen condition is used. It does not prove that the effect is absent.

No result here changes a live score. Do not run it again with other limits, dates, groups, bands or losses.

## Reported, not tested

- The IC difference per date between the full universe and the same universe without the names that later
  ended. This shows the size of the survivorship bias.
- The IC from 2017-09 to 2019-09 and from 2019-10, because the ticker file differs.
- The IC of the unclamped realized volatility, and the share of names at a `risk` leg limit. The shipped band ends at 45%
  volatility, so many small names can tie at 0.
- The number of names, exits, distress exits and exits with a merger record, for each year.
- The share of names that the title filter and the 5% rule remove.

## Known limits

- **Power is low.** No power estimate exists for these two signals. The evidence note estimates t ≈ 1.2 for the *composite*. If
  the true t is 1.2, one group passes about 1 time in 5, and shows a mean ≤ 0 about 1 time in 8. The likely
  result is inconclusive. The bias estimate has value even then.
- **The distress rule favours `risk`,** because both use the drawdown. The 0% version prevents a false pass. Report it beside
  the headline.
- **One period.** 2017 to 2026 is mostly a rising market. A rank IC on raw excess return does not measure a benefit
  per unit of risk.
- **Not fully free of survivorship bias.** Listings after about 2016 enter only from 2019-10. OTC prices after a
  delisting are absent. A name whose symbol does not map is lost, and the number of such names is not known.
- **A frozen ticker can belong to another issuer by date T.** The test then uses the security that trades under
  that symbol. It can be a fund.
- **The title filter is not exact.** It removes an operating company with one of these words in its name.
- **Alpaca understates dividends of some Irish issuers** (evidence note, Q3).

## Server limits for the run

One process at low priority. One request at a time, at 100 a minute or less. One daily series in memory at a time.
Peak memory is measured on a sample of 200 names first. The build stops and changes if it exceeds 400 MB. The cache is
gitignored, because the repository is public and the Alpaca terms do not allow redistribution.
