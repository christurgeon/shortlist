# 2027-01-02 — interest expense: the yearly cost, never a one-time loss on debt

## Cause

The edgartools bucket `InterestExpense` also holds `GainsLossesOnExtinguishmentOfDebt` and `AmortizationOfFinancingCosts`. `extract_financials` takes the first row of the
lowest level, so for about 50 of 1,127 saved filings it reads a loss from early repayment of debt, or a part (CCK 15.0 for 398.0; PRMB 18.6 for 326.5; SBAC 21.9 for
467.9; $M). Interest coverage is then far too high (CCK about 103 for 3.9). If the newest value is zero, there is no coverage (FCX, GVA, TPR). An industry
review on 2027-01-02 found it; the author then read the rows of every affected filer.

210 more filers have no row in the bucket. 57 of them print a row whose label starts with "interest expense" or similar, under another tag (NEE, TXT, ZBH, IP, PKG).

## Design

1. The bucket row as today, but without rows whose concept contains `Extinguishment` or `AmortizationOfFinancingCosts`.
2. If none is left: the first row without a dimension, and with a value in the newest year, whose label, without a note reference, is exactly "interest expense", with an optional "total" or "net" before it and an
   optional ", net" after it. The tag does not matter. A label with "(income)", "and other" or more words does not count.
3. Else missing.

Expected: 79 companies change: 33 by step 1, 41 by step 2, and 5 become missing (DMII GHM KBH PGY PLGO), because they print no such row.

Used by: `interest_coverage` when the vendor gives none (quality sub-score; it also spares a company from the `over_leveraged` gate), and `/deep`. The code takes the absolute
value, so a net row that is income counts as a cost: see Limits. Masked for `financials`, `insurer` and `reit`.

Check that does not use the chosen row: income before tax = operating income - interest expense + the other printed rows; and interest / debt between about 1% and 15%.

## Design review

A separate agent simulated the rule on 1,127 companies and read every changed value. No new value outside banks is a part of a printed total.

- For 51 companies a net row that is interest income is read as a cost (CPRT, GME, TJX, STM). The fault exists today. **Not here:** it is the next separate change.
- A heading row without values can match in step 2 (CM, TD). **Taken:** the row needs a value in the newest year.
- OMER stays wrong (1.0 credit). ADNT, SLVM, MGEE and MNRO print the cost under a mixed label. **Taken:** see Limits. They need the sign rule.
- Banks give one borrowing row while a total is printed. **Taken:** see Limits. The leg is masked.
- Effect with the real scoring code: coverage changes for 54 companies, quality goes down for 28 and up for 9. The `over_leveraged` gate does not change.
  Largest: CMPR 69 to 37, CCK 53 to 32, PRMB 36 to 11, FA 37 to 12, CWEN 47 to 22, XPO 45 to 22.

## Pass limit

Set before the sample: 50 of the companies whose value changes (79 expected), seed 20270109. At least 90% of the new values correct, and none worse than before. The newest
year must be within 1% of the value of both readers, without the sign. Values that become missing are not scored. The author and the reviewer had already
seen these rows; the readers had not.

## Old and new values

`scripts/value_diff.py diff`, 1,127 companies, `75bde23` against this change. Only `interest_expense` changes, for 81 companies.

- **39 corrected.** The old row was a loss on repaid debt or a fee, among them CCK CWEN EQT FA PRMB SBAC VRSK WMG XPO.
- **37 filled,** because the row has another tag or only the one-time row was incomplete; among them AQN IP NEE NVT PKG TXT WWW ZBH.
- **5 gone,** because the filing prints no such row: DMII GHM KBH PGY PLGO.

The design review expected 79. TD and CM came in because the code skips a heading without values.

## Independent check

Two readers worked out the yearly interest cost for 50 companies from the income statement only, without our values. **Both agree with 43 of 47 new values (91.5%; limit
90%), and none is worse than before.** The other three of the 50 are missing now. The readers were AI agents. The four differences:

- SBAC and UPST: the readers add non-cash interest and convertible note cost to the printed row (SBAC 498.6 for 467.9).
- DB: one reader agrees, and one gave no answer.
- AEG: the rule took one of several parts. **Corrected after the sample:** the plural "interest expenses" does not count, so AEG is missing. This changes no other
  company. The score above is from before this correction.

## Code review

One wrong value: AEG, as above. Three parts of the rule had no test that fails without them (singular label, dimension, bucket first). **Corrected.** The backtest extractor
`_xbrl_facts.py` does not have this fault, because its three tags are all interest. It does not read `InterestIncomeExpenseNet`, so it can miss filers.

## Limits

- **Interest income is still read as a cost for 51 companies** (CPRT, GME, TJX). The fault is older than this change, and it is the next one. OMER has a credit of 1.0.
- ADNT, SLVM, MGEE and MNRO print the cost under a mixed label and stay missing.
- PLGO loses "Financing costs" (47.7), which both readers accept. It is an insurer, and the leg is masked.
- For about 45 banks the value is one borrowing row, not the total. The leg is masked.
- KBH shows a cost nowhere on the statement, because it is part of its building cost.
