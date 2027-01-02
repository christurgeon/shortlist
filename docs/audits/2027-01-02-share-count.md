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

1. `_row_diluted_shares` accepts only a row whose concept contains `WeightedAverage`. A row without a concept keeps the label rule. If no other row exists, the value is missing, and the fallback can fill it.
2. Shares in the wrong unit are multiplied by 1,000 or 1,000,000 only if net income / diluted EPS is between half and
   twice the result in every year for which it is positive, and there is at least one such year. In all other cases the value does not change. The same step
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

## Old and new values

`scripts/value_diff.py diff`, 1,127 companies, `8f1bc6b` against this change. Only `diluted_shares` changes, for 11 companies.

- **9 higher, a new unit:** MCD times 1,000,000; CYTK NN NVMI ONDS QUBT RGEN SWBI TEM times 1,000.
- **2 gone, the old value was profit per share:** CBU, JBS. In production the SEC fallback can fill CBU (52.8 million on 2027-01-02). JBS uses IFRS tags, so it stays
  missing.

`share_count_cagr` changes only for CBU and JBS. The false growth of 27% a year of CBU is gone.

## Independent check

Two readers worked out the share count for all 11 from the income statement only, without our values. **Both agree with all 9 new values, and both say that CBU and JBS
print no share count (limit: 90%).** The readers were AI agents.

## Code review

No wrong value. Findings:

- No test protected the scaling after the fallback, the factor of two, and a year with opposite signs. **Corrected.**
- The limit of one million was not needed, and it would miss a large filer that tags thousands. **Removed.** The same 11 companies change without it.
- Three docstrings and a test comment were not true any more. **Corrected.**
- `shortlist-gaps` does not report a missing share count, because it runs before the fallback. **Not corrected:** see Limits.

## Limits

- BTDR is in thousands and stays so, because it has no net income here.
- A missing share count does not appear in `shortlist-gaps`.
- **The backtest extractor is not corrected.** In 26 of 265 cached company files, `_xbrl_facts.py` mixes units between years, so its `share_count_cagr` is wrong (NVDA +80% a
  year). The verdict on the `share_count` axis rests on that data. See `TODO.md`.
