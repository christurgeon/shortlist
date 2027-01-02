# 2027-01-02 — companies without a net income

## Cause

39 of 1,127 saved filers have no net income. `_row_net_income` knows the tag of the parent's share (`NetIncomeLoss`, or the bucket for `ifrs-full_ProfitLossAttributableToOwnersOfParent`).
About 33 IFRS filers print `ifrs-full_ProfitLoss` without that tag (NVO 102,434; BUD; SU; TD). CMP, PRGS and PLGO label a `us-gaap_IncomeLossFromContinuingOperations…` row "Net income".

Two more faults in the same function: a breakdown row could win over the company total (ESAB), and for a US GAAP filer without the usual tag the total included the part of the minority owners
(HGTY 149.2 for 49.0).

## Design

Only when today's rule finds no row:

1. The total is `ifrs-full_ProfitLoss` or `us-gaap_ProfitLoss`, or for a US GAAP filer a row of income from continuing operations whose label is "net income" or "net (loss) income", if no row of discontinued operations is printed.
2. Rows with a tag `…ProfitLoss…` or `us-gaap_NetIncomeLoss…` and `AttributableTo…NoncontrollingInterest(s)` are the part of the minority owners. Net income is the total less these rows, with the sign of the tags. Without such a row, it is the total.
3. A breakdown row never counts as the usual tag.
4. If a minority row has no value for a year of the series, the value stays missing.

This keeps the present meaning: the part of the shareholders of the parent, or the total if the filing shows no other owners.

Must stay missing: FLOC (the parent's part exists only after its public offering), HSLV, XXI.

Used by: net margin, return on equity, growth of profit, accruals, Piotroski, the computed EPS.

Check that does not use the rule: the printed part of the shareholders (BUD 6,837, UBS 7,767, MEOH 79.9, BCH, ELPC), and EPS times the number of shares.

## Design review

To be written.

## Pass limit

Set before the sample: all changed companies (38), seed 20270116. The plan grew from 34 to 38 when the US GAAP filers were added, before a reader saw a row. At least 90% correct (both readers within 1%, newest year), and no value worse than before. The author had seen the printed rows,
and not the computed values.

