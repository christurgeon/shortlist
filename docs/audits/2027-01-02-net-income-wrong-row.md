# 2027-01-02 — net income from a wrong row or with a wrong sign

## Cause

Net income of the newest year was compared with the total profit, the cash-flow statement and the sign of EPS, for 1,127 saved filers. Five are wrong:

- **DB** shows 14,044 for 6,606. The frame of edgartools has the sum of two facts: 7,438 (the column "Deutsche Bank AG" of the equity rows) and 6,606.
- **REX, TRIN** use `us-gaap_IncomeLossAttributableToParent` for income before tax. The bucket "NetIncome" holds that tag.
- **PPTA, SLSR** store losses as positive numbers in the income statement (`preferred_sign` -1). Net loss, operating loss and EPS show as profits. The cash-flow statement has the right sign.

The other differences are the part of minority owners or preferred dividends, and the value is right.

## Design

1. `us-gaap_IncomeLossAttributableToParent` never counts as net income.
2. If the net income row has `preferred_sign` -1, and the cash-flow statement starts with a profit of the opposite sign, all rows of the income statement with that mark change their sign.
   Both statements must have the same newest date. One mark is not enough: PICS has it with a real profit, and TGTX has the wrong sign in its cash-flow statement and not here.
3. If EPS times the shares is net income with the opposite sign (within 3%), EPS takes the sign of net income.

Must not change: PICS, TGTX, AKR and ETR (other owners explain the difference), LYV and JXN (preferred dividends turn the sign of EPS).

Used by: margins, return on equity, growth, accruals, operating income rules, the computed P/E.

Check that does not use the rule: EPS times the shares (PPTA, SLSR, REX, TRIN).

## Pass limit

Set before the sample: all changed companies (5 expected), seed 20270118. With fewer than 10 companies, all must be correct for net income (both readers within 1%, newest year), and no value may be worse.
Operating income changes only its sign for two companies; the readers get it too. The author has seen these rows.

**Result of the first check: failed, 4 of 5.** PPTA, REX, SLSR and TRIN: both readers agree. DB: one reader answered 6,606, the other gave no answer, because other rows of that filing do not fit either.

**Second plan.** The first design repaired the DB row with a third rule. The review showed that the same library fault is in the cash flow, interest and debt of DB, so that rule is removed and
DB keeps its old values until its cause is corrected in a separate change. This check is for the four other companies with two new readers, seed 20270119. All four must be correct.

## Design review

One agent did the design review and the code review.

- **DB has more wrong fields:** operating cash flow 90,546 for 47,064, interest 57,181 for 28,766, and debt. `_compute_synthetic_total` of edgartools adds the members of one axis if the filing has no
  total. Repairing only net income made the accruals of DB worse. DB is out of this change.
- **The two statements could cover different years.** The dates must now be the same.
- **Missing tests** for five parts of the rule. Added, also CLDT, where 6% between EPS and profit has a real reason.
- **DMRA** still shows EPS +3.98 with a loss, and **ABVX** shows a share count as EPS. In Limits.
