# 2027-01-02 — diluted shares: never a per-share row, and always in shares

## Cause

**A per-share row.** Without the tag `WeightedAverageNumberOfDilutedSharesOutstanding`, `_row_diluted_shares` takes a row whose label has "diluted" and
"shares". For CBU and JBS that row is earnings per share ("Diluted earnings per share (in dollars per shares)"). CBU got 3.97, 3.44, 2.45 shares, so its
share count seemed to grow 27% a year, and the `dilution` flag can appear. The real count (52.8 million) went down. The wrong value also blocks the
SEC `companyconcept` fallback of `data/sources/edgar.py`, which has the right one.

**The wrong unit.** Some filers tag shares in thousands or millions without the scale: MCD 716.4, NVMI 32,800, RGEN 56,561. `/deep` prints them as "shrs 0".
Found with net income / diluted EPS: MCD CYTK NN NVMI ONDS QUBT RGEN SWBI TEM. The fallback has the same fault, because the filer's tag is wrong.

Count: 2 and 9 of 1,127 saved filings.

## Design

1. `_row_diluted_shares` accepts only a row whose concept contains `WeightedAverage`. A frame without concepts keeps the label rule. If no other row exists, the value is missing, and the fallback can fill it.
2. Shares in the wrong unit are multiplied by 1,000 or 1,000,000 only if net income / diluted EPS is between half and
   twice the result in every year for which it is positive, there is at least one such year, and the newest count is below one million. In all other cases the value does not change. The same step
   runs after the fallback.

Must stay as they are: small companies with few real shares, counts where net income / EPS does not agree (two share classes: CWEN, GRDN, BILI), and all
raw-tag values in shares.

Used by: `share_count_cagr` (the `dilution` flag; the quality leg is off), `_split_since_annual`, and `/deep`. Here growth does not
depend on the unit, because no saved statement mixes units. `_split_since_annual` compares the count with market cap / price, so it can start to work for the nine.

Check that does not use the chosen row: net income / diluted EPS for part 1. For part 2, the basic share count or the cover page of the filing.

## Design review

A separate agent simulated both rules on 1,127 companies.

- A limit of 10% misses TEM, whose net income excludes amounts for common holders, and breaks for a small EPS. **Taken:** a factor of two. It corrects the same
  nine and no other.
- The list of refused concepts was not complete (BGC has a money row "for fully diluted shares"). **Taken:** accept only `WeightedAverage`. All 28 good series from
  the label search pass.
- `piotroski_f` does not use the share count. **Corrected.**
- BTDR is also in thousands, but it has no net income here. **Taken:** see Limits.
- The backtest extractor mixes units between years. **Not here:** see Limits and `TODO.md`.

## Pass limit

Set before the sample: all changed companies (11 expected: 9 with a new unit, 2 missing), seed 20270108. At least 90% of the new values correct, and none worse
than before. The newest year must be within 1% of the value of both readers. For the two that become missing, both readers must say that the old value is
not a share count. The author and the reviewer had already seen these rows; the readers had not.

