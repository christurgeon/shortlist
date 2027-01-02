# 2027-01-02 — an almost empty year column hid whole statements

## Cause

A frame can have a column for a date that is not a year of the statement: the opening cash balance of the oldest year (SPOT, SAP, GLOB), one event (GOOS, AEG, ESNT, NHC), or a few rows of equity
(TSN). `_series` needs a value in every column, so one such column empties each series of the statement. 52 of 1,127 saved filers have a column that is under half as full as the fullest one.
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

To be written.

## Pass limit

Set before the sample, seed 20270112. The newest total assets never changes, so the first plan to sample it was replaced before a sample was drawn:

- Free cash flow: all changed companies (29). At least 90% correct (both readers within 1%, newest year).
- Net income, total debt and cash: all changed companies (5, 8 and 5). Fewer than 10 each, so each must be correct.
- No value worse than before.

The author saw the new values in the comparison; the readers did not.
