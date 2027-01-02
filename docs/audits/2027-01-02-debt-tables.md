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

**Prompt size.** Over the 50 named and fair stocks the mean is +1,381 characters per stock (debt +1,079, exposure
+302), and the median is 0. The largest is BSX, +23,385. The budgets did not change.

## Rejected

- **A `financial instruments` title pattern** for PFE. At GOOG, META and ISRG that note holds investments.
- **Reading Item 7A or the commitments note** for one stock each.

## Limits

- The title patterns and the order were written from the named and fair samples, so those after-counts are in-sample.
  The fresh group is the independent check. The missing-child-table correction was written from the fresh group.
- A script found the ladder tables, and one reader checked its list. It can miss a ladder in an unusual sentence.
- The measurement replays saved notes offline. Four live fetches gave the same text (BSX, ASTS, IONQ, C).
- No live `/deep` run was made. That the model now states the coverage is not measured.
- The correction also keeps more tables in exposure notes. Their budget is fixed, so at ABT, GNTX, IART and KEYS a longer
  segment or revenue table means that more of the revenue text is cut.
