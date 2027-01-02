# 2027-01-02 — interest expense: net interest income is not a cost

## Cause

Some filers print one net figure for interest. The edgartools bucket `InterestExpense` holds its tags (`InterestIncomeExpenseNonoperatingNet`, `InterestRevenueExpenseNet`) also when
the company earns more interest than it pays. `interest_coverage` takes the absolute value, so 49 of 1,127 saved filers show income as a cost (GME 271.5,
CPRT 181.9, STM 168.0; $M). GME then covers its "interest" 0.9 times, although it has no net cost.

## Design

The frames carry `preferred_sign`: shown value x `preferred_sign` = the value as tagged. For a tag with `InterestIncomeExpense` or `InterestRevenueExpense`, a positive tagged value is income.

1. Such a row is refused before the selection if its newest tagged value is above zero.
2. New: if neither the bucket nor the plain label gives a row, a row with exactly `us-gaap_InterestIncomeExpenseNet` counts if its newest tagged value is below zero and its label does not
   contain "other". This reads ADNT 206.0, SLVM 39.0, MGEE 33.8 and MNRO 17.2.
3. A row without a sign stays as today.
4. Added before the sample: a row with the label "total interest expense" and a value in the newest year wins over all others. Without it, HAPN gets a part (0.1 for 335.9), and 51
   banks already have that fault (WFC 10,268 for 39,830). The label with ", net" does not count: for ADUS the net total is lower than the cost.

Expected: 49 rows refused and four filled, and 51 banks get their total. 48 of the 49 become missing. Interest coverage is then missing, not "very good":
most of these filings do not print the gross cost.

Do not use the rule for other tags: SBAC and AXSM print real costs under investment-income tags.

Used by: `interest_coverage` when the vendor gives none (quality sub-score; the debt-to-equity path of the `over_leveraged` gate).

Check that does not use the sign: the label, and income before tax against operating income.

## Design review

The reviewer of `2027-01-02-interest-expense.md` proposed this rule and simulated it on all filers: all 49 agree with their labels, labels such as "interest income (expense), net" with a
real cost stay (G, DKNG, UAA, GSAT), and no gate changes. The quality sub-score moves both ways (GME 28 to 38, IOSP 38 to 11). The author repeated the
simulation on the rows with the same 49, and added the condition on "other" (SHOO) and on a missing sign (TCGLF).

## Pass limit

Set before the sample: 50 of the changed companies (about 104), seed 20270110. At least 90% of the new values must be correct (both readers within 1%, without the sign), and none
worse than before. For at least 90% of the values that become missing, both readers must say that the statement shows no net interest cost for the newest year, or a cost that the
old value did not show. The author and the reviewer had already seen these rows; the readers had not.

## Old and new values

`scripts/value_diff.py diff`, 1,127 companies, `7999802` against this change. Only `interest_expense` changes, for 106 companies.

- **54 corrected:** these lenders get the printed total (WFC 10,268 to 39,830; AXP 2,809 to 8,234; HAPN from its income to 335.9).
- **4 filled:** ADNT MGEE MNRO SLVM.
- **48 gone,** because the row is interest income: ARLO AZTA BEKE BGIN BMNR CALX CART CLMB CPRT CRON CSGP FIVE GLUE GME HDSN IBTA INOD IOSP IPGP KRYS KTOS LOGC MED MEDP MLYS
  NKE NLST NVTS OSPN PINS POWL PUBM RDVT RHI ROG RSI SFM SITM SMR STAA STM SVRA TDW TJX VKTX WHD WSM ZYME.

Effect with the real scoring code and EDGAR values: quality moves for 31 of the 48 (16 up, 15 down; IOSP 38 to 11, NLST 50 to 67), MGEE 39 to 34, MNRO 28 to 21. No
`over_leveraged` result changes. The leg is masked for the lenders.

## Independent check

Two readers worked out the interest cost for 50 companies from the income statement only, without our values. **Both agree with all 22 new values, and both say that the other 28 print no
net interest cost (limit: 90%).** The readers were AI agents.

## Code review

No wrong value in 104 changes; the live frames carry the same `preferred_sign`. Findings:

- TFSL and MUFG still had a part. **Corrected after the sample:** the tag `InterestExpenseOperating` is the total too. On all filers only these two change (TFSL 487.5, MUFG
  4,929,611 in yen). They were not in the sample; the reviewer read both on the rows.
- The ADUS test row had wrong prior years, and a heading without values had no test. **Corrected.**
- TDW prints "Interest and other debt costs, net" (66.1), which we do not read. **Corrected** in the text; see Limits.

## Limits

- TDW stays missing. SHOO, TTWO and CWH print a mixed or partial row and stay missing.
- OMER keeps a credit of 1.0 from a remeasurement.
- A printed total with a blank older year gives no value. No saved filer has this.
- A company without an interest cost has no coverage value, so quality rests on its other legs.
