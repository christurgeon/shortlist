# 2027-01-02 — an almost empty year column hid whole statements

## Cause

A frame can have a column for a date that is not a year of the statement: the opening cash balance of the oldest year (SPOT, SAP, GLOB), one event (GOOS, AEG, ESNT, NHC), or a few rows of equity
(TSN). `_series` needs a value in every column, so one such column empties each series of the statement. 47 of 1,127 saved filers have such a column with at least one value.
`_matching_columns` drops only a trailing column without any value.

## Design

1. Count the values of each column on the rows without a dimension. Drop a middle or trailing column with under half of the values of the fullest column.
2. Keep the newest column always, so that the series stay empty and do not show an older year as the newest (HSLV, a short transition year).
3. Keep a middle column when the full columns around it are more than 400 days apart. It stands for a real year, and an existing test protects this: no year may be skipped.
4. Half is not fitted: in all frames, no column is between 42% and 60% full.

Foreign cash flows that this fills do not meet a dollar price: `2027-01-02-statement-currency.md`.

Used by: each series of the three statements. Expected: many fields go from missing to a value. A series with a value in the stray column (equity of TSN) becomes one year shorter.

Must stay missing: HSLV. Not in this change: full columns that are not a year apart (DRVN and CENX show quarters in the balance sheet; MNSO and TIC skip a year).

Check that does not use the count: operating cash flow plus investing and financing cash flow against the change in cash, for each filled year.

## Design review

One agent reviewed the design and the code, and simulated both on all companies. "Ship after fixes":

- A statement without any value kept its newest column (XXI), which changed its behavior. **Corrected.**
- Breakdown rows must not count, or real years of ARCC and MELI go. The rule already did this.
- SSB and CENX had no test. **Added.**
- The record missed the two rules below. **Added.**
- MNSO, DRVN and TIC have full columns that are not a year apart. **A separate change.**

## Pass limit

Set before the sample, seed 20270112. The newest total assets never changes, so the first plan to sample it was replaced before a sample was drawn:

- Free cash flow: all changed companies (29). At least 90% correct (both readers within 1%, newest year).
- Net income, total debt and cash: all changed companies (5, 8 and 5). Fewer than 10 each, so each must be correct.
- No value worse than before.

The author saw the new values in the comparison; the readers did not.

### Result of the first check, and two added rules

Free cash flow 27 of 29 (93%) and net income 5 of 5 passed. **Total debt 6 of 8 and cash 4 of 5 failed.** Older faults, not the column rule, caused this:

- ASR: debt of 8,870 for 27,487 (MXN millions). "Bank loans" has a general IFRS tag. **Added rule:** `ifrs-full_(Other)(Current|Noncurrent)FinancialLiabilities` counts as debt if its label
  starts with "bank loans", "bank borrowings" or "financial debt". This also fills VLRS (703). No other saved filer has such a label.
- SSB: the printed cash total includes restricted cash, in the row directly above. **Added rule:** such a total is refused, and the value stays missing. No other saved filer has this.
- SSB debt: the instruction to the readers did not say that repurchase agreements and federal funds purchased do not count (policy of `2026-12-31-total-debt.md`).

Second check, set before it ran: all changed companies for debt (9) and cash (4), seed 20270114, two new readers with the full definition, same limit: each must be correct.

## Old and new values

`scripts/value_diff.py diff`, 1,127 companies, `1eabc28` against this change: 49 companies.

- **Filled:** operating cash flow 36, free cash flow 29 (SAP SPOT GLOB YPF TD), total debt 8, net income 5 (ALNT ESNT NHC SNY ZBIO), revenue 4, cash 3, and the fields computed from them.
- **Corrected:** SSB asset growth 296% to 45% and its accruals; CENX equity 929.9 to 805.6 (the parent's part); ASR debt.
- **Shorter by the stray year:** total assets of 8 companies, equity of TSN, LII and CCI. No reader of these series loses a value.
- **Six new reasons** for a missing free cash flow (BTG CIG INFY TFPM TSAT VTMX), because the capex rows are now seen.

Effect with the real scoring code, statements only: `negative_fcf` starts for AAPG ABVX CMBT DHT GPRK NBTX YPF, `cash_burn` for MESO and RNW, and `over_leveraged` for CCI (8.8x, without its sector
exemption). Largest composite moves: ALNT 100 to 12, SNY 0 to 84, NHC 100 to 66. They had few inputs before.

## Independent check

First check: free cash flow 27 of 29 (93%), net income 5 of 5, **total debt 6 of 8 and cash 4 of 5: failed.** See Pass limit.
Second check, two new readers: **total debt 9 of 9, cash 4 of 4.** The values of the first two fields did not change after their check. The same rows were in both checks, because all changed
companies are in the sample. The readers were AI agents.

The two cases of free cash flow: FRFHF (investment property of 22.7) and YPF (assets held for sale of 46), where the readers did not agree with each other.

## Code review

One agent did the design review and the code review; see Design review. It found no wrong value in the 49 companies, and no dropped column that is a full year.

## Limits

- DRVN, MNSO and TIC: full columns that are not a year apart. MNSO sales growth shows 36.7% a year for 28.4%.
- New foreign cash flows depend on the currency rule. A filing whose units cannot be read counts as dollars.
- HSLV stays without values. ELE and SNY get no free cash flow.
- The backtest extractor accepts any balance date, so it can have the SSB error.
