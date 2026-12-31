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

## Old and new values

`scripts/value_diff.py diff`, 1,127 companies, `2c64a92` against this change. Only `diluted_eps` changes: 13 lower in size, 1 gone.

| Ticker | Old | New | Ticker | Old | New |
|---|---|---|---|---|---|
| V | 117.84 | 12.32 | ADT | 1.34 | 0.67 |
| ERIE | 1,811.69 | 10.69 | WMG | 2.79 | 1.39 |
| SYRE | -160.02 | -1.98 | GRDN | 2.34 | 0.78 |
| ORKA | -309.91 | -1.85 | DGICA | 4.19 | 2.18 |
| COKE | 13.57 | 6.81 | DMII | 0.30 | 0.15 |
| CWEN | 2.86 | 1.43 | FRNM | 0.16 | 0.08 |
| VERX | 0.08 | 0.04 | TIC | 5.56 | none |

Each is lower because the old value was the sum of the classes. TIC is gone because its common stock (-0.60) has no value for the older year.

## Independent check

Two readers worked out the EPS of one common share for all 14 from the income-statement rows with the class rows, without our values. The
second one started from net income and the share count. **Both agree with all 13 new values (limit: 90%). No value is worse than
before.** For TIC both say -0.60, where we show none. The readers were AI agents. VERX and DGICA show no share counts, so only their printed
class rows support them.

## Code review

- No test protected the check of the sum. **Corrected** with the rows of Alphabet.
- A total is real when the other classes earn nothing (CRGY). **Corrected** with a test; no value changed.
- The docstring said that the class is the one that the ticker trades. **Corrected.**
- The same fault stays in IFRS filers, see Limits. **Not corrected here:** other tags, and they need their own sample.

## Limits

- IFRS filers can still show the sum: ITUB 8.02 (4.01 + 4.01), CIG 3.46, ONON 0.67 (0.61 + 0.06), and older years of AZUL and ELPC.
- A Class B ticker gets the Class A value (Erie B, Donegal B). Berkshire Hathaway B can have this fault; it is not in the saved filings.
- Diluted shares are counted twice for GRDN, COKE, V and BILI.
- `shortlist-gaps` lists the TIC row with 5.56. That row is the sum. Do not restore it.
- DMRA shows +3.98 beside a net loss, because the filing has the wrong sign.
- Briefs and snapshots that were stored before this change keep the old values.
