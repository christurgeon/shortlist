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

Used by: `revenue_cagr` and `revenue_growth_persistence` (growth sub-score, live), the displayed count of `piotroski_f`, `/deep`, and
`/ideas` (the sentence "sales grew about X% a year", from 8%). The EDGAR value now wins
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

## Old and new values

`scripts/value_diff.py diff`, 1,127 companies, `1457f7d` against this change. Only `revenue` changes: 37 filled, none gone, lower or changed.

Revenue is in $M (MUFG in millions of yen), growth is per year, and the growth score (0 to 100) uses EDGAR values only. No bank had a growth score before.

| Bank | Revenue now | Revenue growth | EPS growth | Score before | Score now |
|---|---|---|---|---|---|
| ABCB | 1208.0 | 5.9% | 24.2% | - | 76 |
| AUB | 1374.3 | 39.9% | -10.4% | - | 94 |
| BOKF | 2175.5 | 2.7% | 6.9% | - | 12 |
| CTBI | 282.6 | 10.7% | 11.6% | - | 71 |
| EWSB | 6.4 | - | - | - | - |
| FBNC | 390.3 | -1.7% | 2.9% | - | 5 |
| FBP | 1000.8 | 3.7% | 12.1% | - | 51 |
| FFBC | 899.5 | 3.5% | -0.6% | - | 6 |
| FFIN | 631.6 | 13.3% | 12.8% | - | 77 |
| FHN | 3419.0 | -0.7% | 10.2% | - | 8 |
| FIBK | 1058.8 | 1.6% | 8.9% | - | 16 |
| FITB | 9017.0 | 1.8% | 4.7% | - | 9 |
| FLG | 2062.0 | -40.2% | - | - | 0 |
| FNB | 1765.0 | 6.0% | 9.1% | - | 56 |
| FSBC | 158.4 | 15.7% | 2.1% | - | 82 |
| GBCI | 1030.4 | 12.8% | -0.5% | - | 61 |
| GSBC | 229.3 | 1.3% | 5.0% | - | 6 |
| HBAN | 8166.0 | 5.3% | 5.9% | - | 53 |
| INDB | 857.5 | 8.3% | -9.5% | - | 14 |
| KEY | 7478.0 | 8.2% | 31.4% | - | 47 |
| LKFN | 269.0 | 4.4% | 4.8% | - | 49 |
| MTB | 9690.0 | 0.2% | 3.8% | - | 4 |
| MUFG | 6937653.0 | 12.3% | 17.0% | - | 78 |
| NBTB | 697.0 | 15.7% | 12.1% | - | 92 |
| NWBI | 654.7 | 9.2% | -6.8% | - | 15 |
| ORRF | 252.1 | 39.0% | 10.6% | - | 100 |
| PFS | 870.4 | 34.8% | 14.2% | - | 100 |
| PGC | 283.0 | 11.0% | -12.0% | - | 18 |
| RF | 7526.0 | -0.3% | 4.4% | - | 3 |
| RNST | 985.8 | 24.9% | -10.1% | - | 87 |
| SBSI | 237.0 | -2.8% | -9.9% | - | 0 |
| SMBK | 200.5 | 14.7% | 32.8% | - | 91 |
| SPFI | 211.9 | -1.6% | -2.5% | - | 0 |
| TFSL | 351.8 | 7.7% | 11.8% | - | 67 |
| TRMK | 799.8 | 6.8% | 17.1% | - | 39 |
| UMBF | 2652.3 | 34.7% | 13.7% | - | 100 |
| USB | 28540.0 | 0.9% | 18.9% | - | 32 |

## Independent check

Two readers worked out revenue for all 37 from the income statement only, without our values: one from total interest income and expense, one from income
before tax. **Both agree with all 37 (limit: 90%).** No bank had a value before, so none is worse. The readers were AI agents, and they
were given the definition.

## Code review

No wrong value. All findings are corrected:

- Two parts of the rule had no test that fails without them: a negative total beside a fee row, and a printed total with a blank year.
- `HARNESS.md`, `TODO.md` and the verdict register described the old behavior.
- The record did not name `/ideas`, and not the cost of the guard.

## Limits

- **Growth is not always the growth of the same business.** ORRF, PFS, UMBF, AUB and RNST grow 25% to 40% a year, probably through mergers (not
  checked), and EPS falls 10% a year at AUB and RNST. They score 87 to 100. FLG scores 0, because 2023 has a one-time gain of 2,131. The middle year
  of KEY has a loss of 1,856 on securities. `/ideas` and `/deep` print these numbers without a note.
- HBNC stays empty while 2025 is one of its three years, because one bad year removes all years. FMP can fill it, and the list of read gaps does not
  show it.
- FMP can still supply gross profit, with its own meaning of revenue. Then the margin in `/deep` and one displayed `piotroski_f` check mix the two. This is
  also true for the 34 banks of `2026-12-31-bank-revenue.md`.
- MUFG reports in yen, and `/deep` prints it under "$M". Its net income already has this fault.
- Whether growth predicts returns for banks is not tested here.
