# 2027-01-02 — revenue: fill the banks that have none

## Cause

`2026-12-31-bank-revenue.md` corrected 34 banks and left 38 more without a value, until the user decided. They print no total of revenue, and the
edgartools bucket `Revenue` has no row for them either. All 38 have `InterestIncomeExpenseNet` and `NoninterestIncome` in every year. On 2027-01-02 the
user approved the same meaning for them.

## Design

If the filer has neither total tag, and the income statement has both parts, revenue is their sum, year by year. The condition that the bucket gives a
value goes away. Revenue is missing if a part has a blank year, or if the sum of any year is zero or negative: HBNC has -27.0 ($M), because a loss of
299.5 on securities is inside its noninterest income. That is not a base for growth or a margin.

Expected: 37 filled, HBNC stays missing, no other company and no other field changes.

Must stay as they are: filers with a total tag, filers with only one of the two parts, and the 34 banks.

Used by: `revenue_cagr` and `revenue_growth_persistence` (growth sub-score, live), the displayed count of `piotroski_f`, and `/deep`. The EDGAR value now wins
over a vendor value for these banks, if there is one.

Check that does not use the chosen rows: revenue less noninterest expense and provision equals income before tax.

## Design review

A separate agent simulated the rule on 1,127 companies: 37 filled, HBNC empty, none of the 34 changed. The identity above holds for all 38 banks in
every year. It found no better simple rule than the guard. Verdict: build after changes to the record.

- From EDGAR data alone, growth goes from absent to present for 36 banks, because one of three legs is not enough. **Taken:** the table is below. For a low
  growth score, the `value_trap` flag can now appear.
- Mergers and one-time gains make growth misleading. **Taken:** see Limits. The rule does not change.
- FMP can still supply gross profit, so a margin can mix two meanings. **Taken:** see Limits.
- FMP can fill HBNC, and the list of read gaps does not show it. **Taken:** see Limits.
- MUFG reports in yen. **Taken:** see Limits.

## Pass limit

Set before the sample: all companies whose revenue changes (37 expected), seed 20270107. At least 90% correct, and none worse than before. The newest
year must be within 1% of the value of both readers. The author and the reviewer had already seen these rows; the readers had not.

