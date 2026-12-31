# 2026-12-31 — earnings per share: one share class, not the sum of all classes

## Cause

When a filer reports diluted EPS only for each share class, edgartools adds the classes and shows the sum as a normal row.
The extractor read that sum. V: 117.84 = 18.46 + 12.32 + 19.10 + 18.66 + 49.30; a Class A share earned 12.32. ERIE: 1,811.69
for 10.69. It affects 14 of 1,019 us-gaap filers.

The sum of basic EPS has the same fault, but the extractor does not read basic EPS. The backtest extractor
`_xbrl_facts.py` reads facts without a dimension, so it has no value for these filers and never the sum.

## Design

If the newest value of the EPS row equals the sum of two or more members on `StatementClassOfStockAxis` (tolerance 0.011), it is not a
value of the filing. Take the first that exists:

1. the member `CommonStockMember` or `CommonClassAMember`;
2. a member whose label is common stock or Class A (COKE has its own tag);
3. the shared value, when all members are equal in every year.

Otherwise, or when that member has a blank year, the value is missing: no label scan and no net income / shares, because
both can give the sum again or mix classes. Sums on other axes are correct totals and stay (VC, WWW: restatement; HLIT:
continuing and discontinued).

Used by: the fallback `pe_ttm` and `pe_vs_history` when no vendor value exists, `eps_cagr_ps` (not scored while `dilution` is off),
the split check in `bridge.py`, and `/deep`.

## Design review

A separate agent simulated the rule on all 1,019 filers.

- "Else missing" was not enough: the label scan returned the same sum again (TIC). **Taken:** both fallbacks are skipped.
- Net income / diluted shares is not a valid check, because it fails on correct values (CWEN 4.83 for 1.43). **Taken:** the
  readers use the rows of the classes.
- ADT repeats its members on a second axis. **Taken:** only the class axis counts.
- Diluted shares are counted twice for GRDN, COKE, V and BILI. **Not here:** another field, see Limits.

## Pass limit

Set before the sample: all companies whose diluted EPS changes (14 expected), seed 20270103. At least 90% of the new values
correct, and no value worse than before. The newest year must be within 1% of the value of both readers. A value that becomes
missing is not scored, but the record must give the reason. The author and the reviewer had already seen these rows; the readers had not.

