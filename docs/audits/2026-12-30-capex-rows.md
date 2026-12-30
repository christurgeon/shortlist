# 2026-12-30 — capital spending: one row is not enough

**Verdict:** the EDGAR reader took one capex row by its tag. That was silently wrong when a filer splits,
repeats or renames the rows. The reader now adds the property rows of the investing section, and only when the
section adds up to its printed total. A large row with an unclear purpose gives a reason and no number.

## What was wrong

| Cause | Example (newest year, $M) |
|---|---|
| Capex in two or more rows | WSC 24, now 342; INSW 1, now 342; ALK 216, now 1,588; NOG 1, now 1,252; CHDN 205, now 275 |
| One amount printed twice | NEE: the subsidiary row and the parent row are both 8,719 |
| Tags outside the known list | CHRD, COP, SHEL, RIO, BABA had no capex |
| Wrong sign from the statement view | CEVA, IESC |
| Purpose not clear from the label | NEE "Independent power and other investments" 15,332 |

## Measurement

Newest annual statement of 1,085 companies: both test universes and the `/deep` names (285 names), then four
random samples from the 3,000 largest SEC registrants. The code of this change against the single-row pick:

| Result | Companies |
|---|---|
| Same | 960 |
| Number corrected | 42 |
| Number added | 56 |
| Number removed, with a reason | 27 |

Coverage goes from 953 to 982 companies. The investing rows add up to the printed total for about 97% of the
statements of domestic filers that have one.

**Out of sample.** Each sample led to changes in the word lists, so no sample is a pure test of the final code. In the
last one (83 of 91 had a number), all 13 differences agreed with the printed labels. The policy on acquisitions
below came after it, and removed two of those 13 numbers.

## Policy

- Counted: payments for physical property, equipment bought to lease out, capitalized interest, and the cash
  adjustment for unpaid capex when it is in the investing section.
- Not counted: businesses, financial assets, and a separate software row (as before).
- Unclear: real estate, bought wells, land or facilities, and each row that no pattern knows. An unclear outflow
  above 10% of operating cash flow blocks the year. 10% is a judgment. The series keeps the newer clear years.
- Without a usable total, the single-row pick stays, but two property rows then give no number.

## Known limits

- An unclear row below 10% of operating cash flow, and a row with the name "Other", pass without a message.
- The check proves that the rows are complete. It does not prove that a label says what the money bought.
- The comparison is against the printed labels, read by the author. It is not against a second data source.
- The backtest extractor (`_xbrl_facts.py`) still reads one tag. No backtest verdict changes.

Reproduce: `docs/audits/scripts/probe_capex_rows.py`.
