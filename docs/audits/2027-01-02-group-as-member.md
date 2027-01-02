# A company that reports the group as a member: Deutsche Bank

## Cause

Deutsche Bank tags its group statements with a member (`dei:LegalEntityAxis` = `db:ConsolidatedBankEntityMember`), and the statements of the parent bank with another (`db:DeutscheBankAGMember`).
Most concepts have no fact without a dimension. `XBRL._compute_synthetic_total` in edgartools then adds the members, or takes another axis.

| 2025, EUR m | Group | Parent | Statement table |
|---|---|---|---|
| Net income to the owners | 6,606 | 7,438 | 14,044 |
| Operating cash flow | 47,064 | 43,482 | 90,546 |
| Interest expense | 28,766 | 28,415 | 57,181 |
| Total liabilities | 1,357,588 | 1,275,900 | 5,561 (another axis) |

**The member rows of the statement tables cannot repair this.** Both members have the label "Deutsche Bank AG", and edgartools uses the label as the key. The table has one row, with the tag of the group and the
values of the parent (7,438). Only the facts of the filing keep them apart.

A scan of about 1,000 downloaded annual reports for a member with "Consolidated" or "Group" in its name found no other filer that reports its main statements like this. The scan looked at names. The reviewer compared the
balance sheet totals in the saved tables of 1,118 companies: only DB has a total that is a sum of members.
The backtest extractor `_xbrl_facts.py` reads the SEC company facts, which hold no facts with a dimension, so it has no value here instead of a sum.

## Design

After the statements are read, and before `extract_financials`, look for the group in the facts:

1. The filing has no balance sheet total (`EquityAndLiabilities`, `LiabilitiesAndStockholdersEquity`) without a dimension. If it has one, nothing changes.
2. The group is the one member of `LegalEntityAxis`, `ConsolidatedEntitiesAxis` or `ConsolidatedAndSeparateFinancialStatementsAxis` whose balance sheet total is within 0.1% of the total assets without a dimension,
   **and** whose equity is within 0.1% of the equity without a dimension. If no member or two members fit, nothing changes.
3. In each row without a dimension, and each year: if the concept has no fact without a dimension for that period, and the group has one value, that value replaces the cell, with the sign that the statement asks for.
   If only other members have a value, or the group has two, the cell becomes empty. The balance at the beginning of the year also becomes empty (added after the review).

The name is not used. Equal total assets alone is not enough: 13 saved companies have a subsidiary within 2% of the group (UAL, CEG, SPG, DLR, PLD). All of them report a total without a dimension, so part 1 stops the rule.
**Must stay as it is:** every filer with its own total, and the rows that have a real fact without a dimension (DB: income before tax, equity, total assets).

## Pass limit

Written before the code. I saw the DB values above during the search for the cause.

- One company, so **every value must be correct**: net income, operating cash flow, free cash flow, interest expense and total debt, in each year that we show. Two readers get the printed consolidated statements of the
  annual report as text, and not our values or the tags. A value is correct if it is within 1% of both readers.
- Total debt is checked against the debt rows that our definition uses, because a bank prints no such total.
- No other company may change: the saved tables (`value_diff.py`), and a live comparison of the companies with a subsidiary that has almost the same total.

## Design review

One agent did the design review and the code review. It confirmed the cause, the sign rule and the new values on the real path.

- **The wrong sum stayed if the value of the group was not clear.** Corrected: the cell becomes empty. The DB filing has no such cell.
- **"Cash at beginning of period" got the balance of the end of the year.** Corrected: empty. No field of the product reads it.
- **The table in Cause said "we show" for total liabilities,** which the product does not show. Corrected.

## Old and new values

| DB, EUR m | Old (2025, 2024, 2023) | New |
|---|---|---|
| Net income | 14,044 / 9,986 / 12,789 | 6,606 / 4,342 / 6,332 |
| Operating cash flow | 90,546 / -58,501 / 10,837 | 47,064 / -28,584 / 5,606 |
| Free cash flow | 89,805 / -59,406 / 10,088 | 46,621 / -29,112 / 5,184 |
| Interest expense | 57,181 / 65,903 / 53,684 | 28,766 / 33,835 / 27,424 |
| Total debt | 248,004 / 142,062 | 132,958 / 124,794 |

Each value is lower because the parent bank was added to the group. With EDGAR data only, the composite of DB changes from 62.0 to 55.4, and growth is its only sub-score. Its input is now correct, and no rule changed.

No other company changed: 0 of 1,127 in the saved tables (`value_diff.py`, which does not run the new rule and shows only that the shared code is the same), and 0 of 55 in a live comparison with the rule.
The 55 are the companies with a subsidiary of almost the same size (UAL, CEG, SPG, PLD and others), 21 foreign banks, and large foreign and utility groups.

## Independent check

Passed: **14 of 14 values**, and both readers agree exactly. They read the printed consolidated statements in the text of the annual report (accession 0001159508-26-000017), not the tags. The readers were AI agents.
With trust preferred securities, debt would be 133,241 (0.2% more). Our definition leaves them out.

## Code review

Verdict: ship after fixes. All three findings above are corrected, with tests.

- **Parts without a test:** the year, the US concepts, the two other axes, the 0.1% limit, blank cells and the call in `data/sources/edgar.py`. Each has a test now.
- **A private method of edgartools** finds the facts. If it gets a new name, every company loses its statements with a visible error. Accepted, because the version is pinned, and a test now looks for the method.
- **Time:** 0.004 s for a normal company, 0.17 s for DB.

The corrections were not reviewed again. I read DB live again after them, with the same result.

## Limits

- Revenue, EPS, shares, equity and cash of DB stay missing, although the filing has them.
- Two members with one label become one row in edgartools. The rules for share classes read those rows. In the saved tables I found no share class with this problem, but a hidden row cannot be seen there.
- No filer with a 52/53-week year reports its group as a member, so that case was not seen live.
