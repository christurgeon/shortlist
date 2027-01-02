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

## Old and new values

`scripts/value_diff.py diff`, 1,127 companies, `d19e0bf` against this change: 4 companies, newest year, in millions.

| Company | Net income | Operating income | Diluted EPS |
|---|---|---|---|
| PPTA | 100.4 to -100.4 | 128.0 to -128.0 | 1.08 to -1.08 |
| SLSR | 42.2 to -42.2 | 38.5 to -38.5 | 0.26 to -0.26 |
| REX | 88.6 to 83.0 | none | 2.50, no change |
| TRIN | 146.7 to 135.6 | none | 1.96, no change |

The accruals of PPTA, REX and TRIN and the EBITDA of PPTA follow from it. No value is gone. Scores with invented prices: SLSR quality 36 to 0, REX growth 0 to 21. No gate or flag changes.

## Independent check

First check, with DB: **4 of 5, failed.** See Pass limit. Second check, two new readers, without DB: **4 of 4** for net income, and both readers also agree with the operating income and EPS.
The same four rows were in both checks. The readers were AI agents, and were told that printed amounts can have a wrong sign.

## Code review

The same agent read the full diff. Verdict: ship after fixes. All findings in the code are corrected, see Design review. It confirmed that no interest, tax or depreciation row of PPTA and SLSR
turns to a wrong sign, and found no other wrong net income for these causes. It broke the rule in memory: five changes passed the tests, and tests were added for them. The removal of the DB rule came
after the review.

## Limits

- **DB is still wrong** in net income, cash flow, interest and debt. The newest edgartools (5.62.1) gives the same values.
- Same library fault in per-share fields: ITUB EPS 8.02 for 4.01, CIG 3.46 for 1.73, BILI diluted shares 888M for 444M.
- DMRA and TIC show a positive EPS with a loss. ABVX shows its share count as EPS.
- A filer with turned signs and no profit row in its cash-flow statement keeps the wrong sign.
- `_xbrl_facts.py` reads the raw facts and was not checked for the sign of PPTA.
