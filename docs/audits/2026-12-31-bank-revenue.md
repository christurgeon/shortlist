# 2026-12-31 — revenue: a bank's total, not one fee row

## Cause

Most banks print no total of revenue. Without `Revenues` or `RevenuesNetOfInterestExpense`, the extractor took a row of the edgartools bucket `Revenue`.
For 34 banks that row is one kind of fee, or noninterest income, or the interest on loans (CFR 121.6 "service charges on deposit accounts" for
2,235.2; VLY 124.7 for 2,025.8; TMP 334.6 "loans" for 446.6; $M). Each of the 34 rows was read, and none is a total.

The backtest extractor `_xbrl_facts.py` has its own list of tags and was not checked. It is open work.

## Design

If the filer has neither total tag, and the bucket gives a value, and the income statement has both `InterestIncomeExpenseNet` and `NoninterestIncome`:
revenue is their sum, year by year. If one of them has a blank year, revenue is missing. In all other cases nothing changes.

The user approved this meaning of a bank's revenue: interest income after interest costs, plus the other income. It is also what the large banks print
as their total: for AXP, BAC, C, GS, IBKR, JPM, PNC and WFC the printed total equals this sum.

Must stay as they are: a filer with a total tag; a company with only "interest expense, net" under the interest tag (36 filers, for example FCX);
and 38 banks for which we read no revenue today. The same rule would fill those, but that is new coverage and a separate decision of the user.

Used by `revenue_cagr` and `revenue_growth_persistence` (growth sub-score, live) and by `/deep`.

Check that does not use the chosen rows: revenue less noninterest expense and provision equals income before tax.

## Design review

A separate agent simulated the rule on the saved filings.

- All 34 have both tags in every year. The check above holds for 70 of 72 banks (34 here, 38 without revenue today).
- Losses on securities are inside noninterest income, so one bad year can move the growth numbers. **Accepted:** the printed totals of the large banks
  hold them too. See Limits.
- It listed the change in growth for each bank. **Taken:** the table is below. A score is never a reason to change the rule.

## Pass limit

Set before the sample: all companies whose revenue changes (34 expected), seed 20270106. At least 90% correct, and none worse than before. The newest
year must be within 1% of the value of both readers. The author and the reviewer had already seen these rows; the readers had not.

