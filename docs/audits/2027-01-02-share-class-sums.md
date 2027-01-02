# 2027-01-02 — EPS and share counts that were added across share classes

## Cause

If a filing gives a value only for each share class, edgartools adds the classes (`_compute_synthetic_total`). `2026-12-31-eps-share-classes.md` corrected this for the EPS of US GAAP
filers. Still wrong, in 1,127 saved filers:

- **EPS of IFRS filers:** ITUB 8.02 (4.01 + 4.01), CIG 3.46 (1.73 + 1.73), ONON 0.67 (0.61 + 0.06). `_class_members` knows only the US GAAP tag and axis.
- **Diluted shares counted twice:** BILI 888M (the ordinary shares and the same shares as ADRs), GRDN 126.6M, V 2,020M and COKE 94.0M (the diluted count of one class already holds the others).
- **Diluted shares of one class only:** CWEN 35M of 119M.
- **DMRA** shows EPS +3.98 with a loss. Its common stock row has -3.98.

## Design

1. `_class_members` also accepts `ifrs-full_DilutedEarningsLossPerShare` on `ifrs-full:ClassesOfShareCapitalAxis`. The choice of the class does not change.
2. If the EPS row is exactly the opposite of the common stock row, the common stock row is used.
3. Diluted shares: if the present count times EPS is more than 3% away from net income, use the count of one class or the sum of the classes, if it is within 3% in every year. (First written as 1%. BILI is 1.9% away, because its
   diluted profit is a little higher than net income. Changed before the sample.)
   If two different counts fit, or none, nothing changes. Nothing changes also if a class has an EPS of 0: those shares stand for partnership units (CRGY), and the count of the other class
   would leave them out.
4. An EPS of 1,000 or more that means fewer than 10,000 shares stays missing: PICS (5,457,000, which would mean 200 shares) and SGBAF (-260,000). Their unit is not clear.
5. The label scan for EPS skips share counts. ABVX showed 69,527,315, because the label of its share count has "diluted" and "per share". Its EPS is -4.83.

CRGY and SGBAF were wrong in the first comparison of all companies. Both parts were added before the sample.

Must not change: filers where the difference has another reason, such as preferred dividends or partnership units (HGTY, CVNA, VST, TDS, BULL, COGT, SYRE, ORKA).

Used by: the computed P/E, `share_count_cagr`, the dilution flag, the split check in `bridge.py`, and `/deep`.

Check that does not use the rule: the readers work from the class rows. Rule 3 uses net income and EPS, so they get the question without that hint.

## Pass limit

Set before the sample: all changed companies for `diluted_eps` and for `diluted_shares`, seed 20270120. With fewer than 10 companies in a field, all must be correct (both readers within 1%, newest year).
No value may be worse. The author has seen these rows.

**Result of the first check: failed.** I drew the cases without the rows of the classes (`--breakdowns`), so the readers could not see what they had to compare. They gave no answer for V and PICS, one gave none for
DMRA, and several other answers were estimates. None of them counts. The check still helped: both readers found the real EPS of ABVX, for which the first rule gave no value.

**Second plan,** after the code review: all changed companies, with the class rows, two new readers, seed 20270121, and the same limit. A value that is gone is correct if both readers find no usable value.

## Design review

One agent did the design review and the code review.

- **ABVX lost a correct value,** and the cause in this note was wrong. Corrected: part 5 above.
- **Only the newest year was tested for a sum.** Corrected: ELPC changes in its older years.
- **A class count can agree by chance** when EPS is some cents. Corrected: the present count stays if the difference is not more than the rounding of EPS allows. No saved company had this.
- **Tests missing** for the limits and for the common stock condition. Added.

## Old and new values

`scripts/value_diff.py diff`, 1,127 companies, `01a63a8` against this change: 12 companies, newest year.

| EPS | Old | New | Diluted shares | Old | New |
|---|---|---|---|---|---|
| ITUB | 8.02 | 4.01 | BILI | 888M | 444M |
| CIG | 3.46 | 1.73 | GRDN | 126.6M | 63.3M |
| ONON | 0.67 | 0.61 | V | 2,020M | 1,907M |
| DMRA | 3.98 | -3.98 | COKE | 94.0M | 83.8M |
| ABVX | 69,527,315 | -4.83 | CWEN | 35M | 119M |
| ELPC | 0.897 | 0.904 | | | |
| PICS | 5,457,000 | missing | | | |

ELPC used the EPS of continuing operations, and the sum of three classes in its older years (2.38 to 0.89). PICS is the one value that is gone: its unit is not clear.
Share count growth a year, from the real scoring code: V -5.1% to -3.1%, COKE -5.0% to -5.5%, CWEN 0 to +0.9%. DMRA loses a positive P/E. No dilution flag and no gate changes.

## Independent check

First check: **failed**, because the cases did not show the rows of the classes. See Pass limit.

Second check, two new readers with complete cases: **7 of 7 for EPS, 5 of 5 for diluted shares.** Both found no usable EPS for PICS. Their doubts: no share count confirms CIG and ONON, and BILI is
1.9% away from net income / EPS. The readers were AI agents. The reviewer and the author saw the same rows before.

## Code review

Verdict: ship after fixes. The agent ran the rule on all 1,127 filers and found no wrong value in the changed companies, in any year. Its findings are in Design review, and all are corrected.
It broke each limit in memory: most changes passed the tests, so tests were added for the limits, the early return and the common stock condition. The corrections were not reviewed again.
The comparison of all companies shows that they changed only ABVX and ELPC.

## Limits

- AZUL shows -52.99 and -13.79 for two older years (-26.32 and -6.85). It changed its share structure, and its newest year has one class.
- Preferred dividends can make a wrong class count agree with the profit. Only an invented case shows it.
- A count that is given twice and also in thousands is not corrected. No saved company has it.
- The EPS of DMRA stands for the common stock only. Preferred holders take most of its loss.
