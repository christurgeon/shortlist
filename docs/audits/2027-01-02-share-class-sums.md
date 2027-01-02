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
4. An EPS of 1,000 or more that means fewer than 10,000 shares is not an EPS, and stays missing: ABVX tags its share count (69,527,315), SGBAF a value in another unit (-260,000).

CRGY and SGBAF were wrong in the first comparison of all companies. Both parts were added before the sample.

Must not change: filers where the difference has another reason, such as preferred dividends or partnership units (HGTY, CVNA, VST, TDS, BULL, COGT, SYRE, ORKA).

Used by: the computed P/E, `share_count_cagr`, the dilution flag, the split check in `bridge.py`, and `/deep`.

Check that does not use the rule: the readers work from the class rows. Rule 3 uses net income and EPS, so they get the question without that hint.

## Pass limit

Set before the sample: all changed companies for `diluted_eps` and for `diluted_shares`, seed 20270120. With fewer than 10 companies in a field, all must be correct (both readers within 1%, newest year).
No value may be worse. The author has seen these rows.
