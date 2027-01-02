# 2027-01-02 — debt maturity tables that did not reach the `/deep` model

**Verdict:** 5 of 22 maturity ladders in a fair sample of 36 latest 10-Ks did not reach the model. Most were lost by
edgartools' render or by the note budget, not by a missing disclosure. After the correction 1 of 22 is missed. No
ladder that reached the model before is lost.

A **ladder** is a table or sentence with the principal due in each of the next years. "Reached" means that its figures
are in the text that `notes.collect` sends.

## Samples

- **Named:** 14 stocks whose brief said that the table was absent, or said nothing about debt dates.
- **Fair:** 36 stocks from a fixed random seed: 12 saved briefs, 11 large caps, 13 small and mid caps. Not chosen for
  failure.
- **Fresh:** 16 other stocks from the backtest universes, plus DE. Drawn after the title patterns were written.

## Causes in the latest 10-K

| Cause | Stocks | Corrected |
|---|---|---|
| edgartools drops a table that is not inside a block element, without an error | ASTS, EWSB, HLIO; IONQ (10-Q) | yes |
| The note has no child table statement, so edgartools strips its tables | MO, SHOO | yes |
| An asset or repurchase note used the budget first | C, BAC; EWSB (10-Q) | yes |
| The debt note has an unusual title | BSX; no ladder, but due dates: MELI, TGTX | yes |
| The ladder is in the commitments note | CSGP | no |
| The debt note is absent from the filing's index; the ladder is also in Item 7A | MIDD | no |
| Debt is inside `Financial Instruments`, with due dates and no ladder | PFE | no |

For seven named stocks the input was not the fault. The ladder already reached the model for PNR, ICE, SOLV, IPAR, ABT
and GOOG, and the note with each due date for NVDA. GNTX prints no ladder. IONQ has no debt note in its 10-K.

## Result

| Ladders that reach the model | Before | After |
|---|---|---|
| Named, 10-K | 6 of 8 | 7 of 8 |
| Named, 10-Q | 2 of 3 | 3 of 3 |
| Fair, 10-K | 17 of 22 | 21 of 22 |
| Fair, 10-Q | 5 of 7 | 6 of 7 |
| Fresh, 10-K | 6 of 9 | 9 of 9 |

The other 14 fair stocks print no ladder (10) or have no debt note (4).

A loop over note positions also missed the last note of each filing, because `Notes[int]` looks up a 1-based number.
No debt note was last. BANF lost its segment note.

**Selection.** The new title patterns add six notes in the fair and named 10-Ks (BSX, IPAR, MELI, POWI, TGTX, USNA). All
are about the company's own borrowing. Four asset or repurchase notes were removed (EWSB and C, 10-K and 10-Q).

**Prompt size.** Over the 50 named and fair 10-Ks the mean is +781 characters in the final version. The largest stock is BSX, about +23,000. The budgets
did not change.

## Independent review

A second reviewer used 32 other companies (the saved set of 36 also holds ABT, GNTX, IART and KEYS) and found two faults in the first version:

- **Repeated tables.** It put each table in its own block, also a table that was in a block already. edgartools then printed it twice, and the
  repeats used the budget (F lost its credit-line dates). Now only a bare table gets a block.
- **MET lost `Subordinated Debt Securities`,** its own debt, to the new `debt securit` exclusion. That exclusion now leaves the company's own debt.

All saved filings, measured again after both corrections. "Repeated" is the characters of number rows that occur again:

| 10-K filings | With a ladder | Live before | First version | Final | Repeated: before, first, final |
|---|---|---|---|---|---|
| Named and fair, 50 | 31 | 24 | 29 | 29 | 37,064, 46,056, 34,396 |
| Fresh, 17 | 9 | 6 | 9 | 9 | 11,813, 15,628, 12,108 |
| Review, 36 | 31 | 21 | 26 | 27 | 34,646, 62,929, 36,984 |

The script finds ladders more freely here than the checked list above, so the counts differ. No ladder is lost in a 10-K or a 10-Q. The reviewer compared 33
new tables with the filings: 238 year and value matches, and no wrong year. ALL, SO and AMT print ladders that are still missed.

## Rejected

- **A `financial instruments` title pattern** for PFE. At GOOG, META and ISRG that note holds investments.
- **Reading Item 7A or the commitments note** for one stock each.

## Limits

- The title patterns and the order were written from the named and fair samples, so those after-counts are in-sample.
  The fresh group is the independent check. The missing-child-table correction was written from the fresh group.
- A script found the ladder tables, and one reader checked its list. It can miss a ladder in an unusual sentence.
- The measurement replays saved notes offline. Four live fetches gave the same text (BSX, ASTS, IONQ, C).
- No live `/deep` run was made. That the model now states the coverage is not measured.
- The correction also keeps more tables in exposure notes, and their budget is fixed, so some later text can be cut.
- edgartools leaves a few repaired tables incomplete: SPG has two rows with blank values, and BYND lacks two columns.
