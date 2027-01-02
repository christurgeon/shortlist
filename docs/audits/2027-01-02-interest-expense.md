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

