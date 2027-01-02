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

Must stay missing: BCH (the cells of its minority part are blank), FLOC (the parent's part exists only after its public offering), HSLV, XXI.

Used by: net margin, return on equity, growth of profit, accruals, Piotroski, the computed EPS.

Check that does not use the rule: the printed part of the shareholders (BUD 6,837, UBS 7,767, MEOH 79.9), and EPS times the number of shares.

## Design review

One agent did the design review and the code review, after the code existed. It ran the rule on 470 filers that print the parent's part.

- **A minority total and its parts were both subtracted** (UL 8,927 for 9,469; SAP; BRSL). None was live. Corrected: if the total minority row is printed, only that row counts.
- **CDP still showed the total** (159.5 for a printed 152.3). Corrected: three more tags of the minority part. My first version of this also matched the tag of the total itself
  (AVGO and TEL near 0). The comparison of all companies and a test caught it before a commit.
- **Tests missing** for the sign of the total, a repeated row and PLGO. Added.
- BCH was listed as a check and is a case that stays missing. Corrected above.
- Recorded in Limits: ELPC, HSLV, and other companies with the same kind of fault.

## Pass limit

Set before the sample: all changed companies (38), seed 20270116. The plan grew from 34 to 38 when the US GAAP filers were added, before a reader saw a row. At least 90% correct (both readers within 1%, newest year), and no value worse than before. The author had seen the printed rows,
and not the computed values.

## Old and new values

`scripts/value_diff.py diff`, 1,127 companies, `f67ae2f` against this change: 39 companies.

- **Filled:** net income of 35 (NVO BUD UBS SU TD RYAAY PRGS), and the accruals of 32.
- **Lower, because the part of the minority owners is out:** HGTY 149.2 to 49.0, KRP 99.7 to 90.9, CDP 159.5 to 152.3, PNC 6,997 to 6,936.
- **Corrected from it:** ESAB accruals -0.057 to -0.008 (a breakdown row of 9.0 was used). The share count of BTDR was 1,000 times too small.
- No value is gone.

Growth sub-score, statements only: ASR 100 to 69, VTMX 87 to 58, OPRA 96 to 72, PRGS 92 to 72, ELPC 76 to 63, RYAAY 79 to 68, BUD 24 to 34, KRP 60 to 72. No gate or flag changes.

## Independent check

**38 of 38** (limit 90%): both readers agree with the new value of each company, and no value is worse than before.

CDP changed only after the review, so two new readers got it with three other companies (seed 20270117, not a random choice): **4 of 4**. The other 38 values did not change after the
first check; they were compared with the readers' answers again. The readers were AI agents.

## Code review

The same agent read the full diff. Verdict: ship after fixes. It found no wrong newest-year value in the first 38 companies.

- Two findings in the code: the minority part counted twice, and the tags of CDP. Both are corrected with tests, see Design review.
- It broke the rule in memory: four changes passed the tests (the sign of the total, the repeated row, the end of the pattern, the PLGO tag). Tests were added for them.
- It compared each value with EPS times the share count. Every difference above 3% has another reason: EPS of continuing operations (BTE, VET), dilution (HGTY, BTDR, MEOH), preferred
  dividends (PNC), rounding (ELE), and a wrong EPS tag (ABVX).
- The corrections after the review were not reviewed again. The comparison of all companies shows that only CDP changed.

## Limits

- KRP: the filing does not show how the profit is divided before the preferred distributions. Both readers named this doubt.
- ELPC: its own tag for a discontinued minority part is missed, so 2023 is 3% too high. The newest year is right.
- A total loss that a filing stores as a positive number would show as a profit. Only HSLV has such a row, and it stays missing. PICS has the same mark and a real profit, so the mark does not decide it.
- Same kind of fault, not corrected here: DB shows 14,044 for about 6,606, TRIN and REX read a row before tax, and PPTA and SLSR show a loss as a profit.
- ABVX: the filing tags a share count as diluted EPS.
- The backtest extractor knows only `NetIncomeLoss`, so these companies have no net income there. Not changed: its universes are US filers.
