# 2026-12-31 — revenue: a bank's total, not one fee row

## Cause

Most banks print no total of revenue. Without `Revenues` or `RevenuesNetOfInterestExpense`, the extractor took a row of the edgartools bucket `Revenue`.
For 34 banks that row is one kind of fee, or noninterest income, or the interest on loans (CFR 121.6 "service charges on deposit accounts" for
2,235.2; VLY 124.7 for 2,025.8; TMP 334.6 "loans" for 446.6; $M). Each of the 34 rows was read, and none is a total.

The backtest extractor `_xbrl_facts.py` has its own list of tags and was not checked. It is open work.

## Design

If the filer has neither total tag, and the bucket gives a value, and the income statement has both `InterestIncomeExpenseNet` and `NoninterestIncome`:
revenue is their sum, year by year. If one of them has a blank year, revenue is missing. In all other cases nothing changes.

The user approved this meaning of a bank's revenue: interest income after interest costs, plus the other income. Eleven filers have a total tag and
both parts. For ten the printed total equals the sum in every year: AXP BAC C FMCC GS IBKR JPM PNC UCB WFC. STT differs by up to 2.4%, because it
shows gains on securities in a separate row.

Must stay as they are: a filer with a total tag; a company with revenue and only the interest tag, often "interest expense, net" (37 filers; 22 have no total tag, for example PKG);
and 38 banks for which we read no revenue today. The same rule would fill those, but that is new coverage and a separate decision of the user.

Used by `revenue_cagr` and `revenue_growth_persistence` (growth sub-score, live), by `piotroski_f` (its score is masked for
banks, but its count of passed checks is shown), and by `/deep`.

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

## Old and new values

`scripts/value_diff.py diff`, 1,127 companies, `5b15805` against this change. Only `revenue` changes, for 34 companies. All are higher, none is gone.

Revenue is in $M. Growth is `revenue_cagr`, per year over the years in the filing. Points are its result on the scale of `config.yaml` (0 to 100). Steady is
`revenue_growth_persistence`, the part of the years with growth.

| Bank | Revenue before | Now | Growth before | Now | Points before | Now | Steady before | Now |
|---|---|---|---|---|---|---|---|---|
| BANF | 94.2 | 690.6 | -1.0% | 6.4% | 0 | 32 | 0.5 | 1.0 |
| BFST | 10.7 | 324.7 | 5.0% | 13.6% | 25 | 68 | 1.0 | 1.0 |
| CASH | 422.2 | 822.2 | 26.5% | 1.5% | 100 | 8 | 1.0 | 0.5 |
| CBU | 54.4 | 818.0 | 7.5% | 12.0% | 37 | 60 | 1.0 | 1.0 |
| CCBG | 74.4 | 254.0 | 8.7% | 5.0% | 43 | 25 | 1.0 | 1.0 |
| CFFN | 16.3 | 235.5 | 3.2% | 18.7% | 16 | 93 | 0.5 | 1.0 |
| CFR | 121.6 | 2235.2 | 14.0% | 6.1% | 70 | 30 | 1.0 | 1.0 |
| CHCO | 74.3 | 314.2 | 3.7% | 4.1% | 19 | 21 | 1.0 | 1.0 |
| CLBK | 36.2 | 258.7 | 7.2% | 5.3% | 36 | 27 | 0.5 | 0.5 |
| COLB | 177.0 | 2301.0 | 14.9% | 7.3% | 75 | 37 | 1.0 | 0.5 |
| CVBF | 37.2 | 515.5 | 4.0% | -3.0% | 20 | 0 | 1.0 | 0.5 |
| ESQ | 1.4 | 146.6 | 22.7% | 13.6% | 100 | 68 | 1.0 | 1.0 |
| FISI | 0.0 | 244.9 | -96.0% | 7.0% | 0 | 35 | 0.0 | 0.5 |
| FULT | 276.8 | 1313.1 | 10.1% | 10.2% | 50 | 51 | 0.5 | 1.0 |
| HBT | 31.0 | 237.1 | 3.8% | 2.2% | 19 | 11 | 1.0 | 0.5 |
| HWC | 338.9 | 1515.2 | 9.5% | 4.6% | 48 | 23 | 1.0 | 1.0 |
| MCB | 11.1 | 315.1 | -37.0% | 12.1% | 0 | 61 | 0.0 | 1.0 |
| MCHB | 49.7 | 808.6 | - | - | - | - | - | - |
| NTRS | 5017.8 | 8086.4 | 7.3% | 9.3% | 36 | 46 | 1.0 | 0.5 |
| OBK | 46.8 | 390.8 | 3.2% | 4.5% | 16 | 22 | 1.0 | 0.5 |
| OSBC | 26.8 | 339.3 | 10.5% | 8.9% | 53 | 45 | 1.0 | 0.5 |
| PRK | 70.3 | 557.2 | 13.9% | 9.4% | 69 | 47 | 1.0 | 1.0 |
| RBKB | 3.0 | 53.4 | - | - | - | - | - | - |
| SBCF | 5.6 | 652.6 | 11.2% | 7.2% | 56 | 36 | 1.0 | 0.5 |
| SSB | 520.6 | 2681.1 | 14.1% | 24.1% | 70 | 100 | 1.0 | 0.5 |
| STBA | 47.2 | 402.1 | 0.6% | -0.6% | 3 | 0 | 1.0 | 0.5 |
| TBBK | 141.1 | 703.8 | 19.3% | 22.9% | 96 | 100 | 1.0 | 1.0 |
| TMP | 334.6 | 446.6 | 13.3% | 42.6% | 67 | 100 | 1.0 | 1.0 |
| UBSI | 103.6 | 1237.3 | -2.9% | 8.3% | 0 | 41 | 0.5 | 0.5 |
| UVSP | 51.6 | 328.1 | 5.9% | 5.1% | 29 | 26 | 0.5 | 1.0 |
| VLY | 124.7 | 2025.8 | 20.8% | 3.5% | 100 | 17 | 1.0 | 0.5 |
| WABC | 37.9 | 258.1 | -2.8% | -10.7% | 0 | 0 | 0.0 | 0.0 |
| WAFD | 31.9 | 814.7 | 7.7% | 6.3% | 39 | 31 | 1.0 | 1.0 |
| WSFS | 663.5 | 1066.0 | 10.5% | 2.5% | 52 | 12 | 1.0 | 1.0 |

The count of passed financial health checks changes for 10 banks: up for CFR HWC BFST FISI, down for ESQ MCB NTRS SBCF SSB STBA.

## Independent check

Two readers worked out revenue for all 34 from the income statement only, without our values. The first one started from total interest income and expense.
The second one started from income before tax and added expense and provision. **Both agree with all 34 (limit: 90%). No value is worse than
before.** The readers were AI agents, and they were given the definition.

## Code review

No wrong value and no exception on 1,127 filings. All findings are corrected:

- The record did not name STT, whose printed total differs from the sum.
- `piotroski_f` was not in the list of users.
- FCX was a wrong example, because it has a total tag. The count of 36 was wrong.
- No test had a blank year of net interest income.

## Limits

- One-time amounts are inside revenue, so growth can mislead. TMP has a gain of 188.2 from the sale of a business and a loss of 78.7 on securities. MCHB has
  a gain of 145.5 from a purchase, after a loss of 207.2 the year before. TBBK has 169.3 that offsets its provision. A bank that buys a bank also
  shows a jump. `/deep` prints these values without a note.
- 38 banks still have no revenue from the filing.
- If a part has a blank year, the merge can take the revenue of FMP, which can use another meaning. None of the 34 has this today.
- BCSF, CGBD, FRBP and OBDC are not banks and still show "net investment income before taxes" as revenue.
- Growth is a live score input. The new inputs are correct; whether they predict returns is not tested here.
