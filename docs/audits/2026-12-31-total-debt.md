# 2026-12-31 — total debt: one row per bucket is not enough

**Verdict:** the EDGAR reader took one balance-sheet row from each of three `standard_concept` buckets. Debt was
too low for 184 of 1,019 us-gaap filers (18%), and absent for 38 more. The reader now adds every borrowing row and
leaves out the parts of a printed total.

## What was wrong

| Cause | Example (newest year, $M) |
|---|---|
| Several rows in one bucket, and only the first counted | EQIX 2,355, now 21,267; DLR 1,339, now 18,402; PTEN 13, now 1,234 |
| A nested row lost to a higher one | ES 2,918, now 30,115; PPL 1,396, now 19,386 |
| The convertible-debt bucket was not read | TDOC 0, now 995 |
| Company tags outside the known pattern | BAX 3, now 9,476; VLY 91, now 3,058 |
| Secured, subordinated and bank-advance rows are in the `Liabilities` bucket | COLD, UMH, INDB |

## Measurement

Newest annual balance sheet of 1,127 cached companies, new code against old:

| Result | us-gaap | IFRS |
|---|---|---|
| Same (within 0.5%) | 793 | 50 |
| Higher | 184 | 37 |
| Added | 38 | 21 |
| Lower | 4 | 0 |

For 76 of the 184, more than half of the debt was missing. No new value is above the printed total liabilities. The
four lower values leave out bank overdrafts (DOLE, USFD), policyholder obligations (KMPR), and a part that was
counted beside its total (GATX).

**Effect on the leverage gate.** Of 409 us-gaap filers with a positive EBITDA and a cash value, net debt above 4 times
EBITDA goes from 69 to 94. The threshold did not change.

**Independent reading.** A second reader worked out total debt for 50 random us-gaap companies (30 higher, 8 added, 12
same) from the printed rows, without the code. 45 agreed, 0 were too high, 3 were too low, and 2 could not be
decided. The largest error in the three was 8%. One of them (CNO) was a fault in the word list and is corrected; the
other two stay (BFST trust-preferred securities, GS "other secured financings"). This is one sample and one reader,
and the reader saw our value. There was no second data source.

## Policy

- Counted: loans, notes, bonds, credit lines, commercial paper, convertible debt, bank advances, financing obligations
  and finance leases. Finance leases count because many filers print them in one row with their loans.
- Not counted: operating leases, repurchase agreements, securities lending, deposits, policyholder obligations, royalty
  liabilities and the consolidated trusts of FMCC.
- A row with a borrowing row above it in the calculation tree is a part. So is a run of neighbours that adds up to a
  row beside it. One equal neighbour is not enough: two loans can have the same amount (BLSH).

## Limits

- A row that mixes borrowings and repurchase agreements is left out when its tag names them (OBK, SBSI).
- The Beneish leverage leg still reads one long-term row.
- The backtest extractor (`_xbrl_facts.py`) still reads two tag families. `TODO.md` holds that item.
- Leverage results before this date used the old values.
