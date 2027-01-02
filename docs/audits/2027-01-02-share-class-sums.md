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
4. An EPS of 1,000 or more that means fewer than 10,000 shares stays missing: PICS (5,457,000, from the 200 shares before its listing), SGBAF (-260,000, a wrong unit).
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
