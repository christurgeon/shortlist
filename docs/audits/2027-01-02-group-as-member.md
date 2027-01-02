# A company that reports the group as a member: Deutsche Bank

## Cause

Deutsche Bank tags its group statements with a member (`dei:LegalEntityAxis` = `db:ConsolidatedBankEntityMember`), and the statements of the parent bank with another (`db:DeutscheBankAGMember`).
Most concepts have no fact without a dimension. `XBRL._compute_synthetic_total` in edgartools then adds the members, or takes another axis.

| 2025, EUR m | Group | Parent | We show |
|---|---|---|---|
| Net income to the owners | 6,606 | 7,438 | 14,044 |
| Operating cash flow | 47,064 | 43,482 | 90,546 |
| Interest expense | 28,766 | 28,415 | 57,181 |
| Total liabilities | 1,357,588 | 1,275,900 | 5,561 (another axis) |

**The member rows of the statement tables cannot repair this.** Both members have the label "Deutsche Bank AG", and edgartools uses the label as the key. The table has one row, with the tag of the group and the
values of the parent (7,438). Only the facts of the filing keep them apart.

A scan of about 1,000 downloaded annual reports for a member with "Consolidated" or "Group" in its name found no other filer that reports its main statements like this. The scan looked at names, not at totals.
The backtest extractor `_xbrl_facts.py` reads the SEC company facts, which hold no facts with a dimension, so it has no value here instead of a sum.

## Design

After the statements are read, and before `extract_financials`, look for the group in the facts:

1. The filing has no balance sheet total (`EquityAndLiabilities`, `LiabilitiesAndStockholdersEquity`) without a dimension. If it has one, nothing changes.
2. The group is the one member of `LegalEntityAxis`, `ConsolidatedEntitiesAxis` or `ConsolidatedAndSeparateFinancialStatementsAxis` whose balance sheet total is within 0.1% of the total assets without a dimension,
   **and** whose equity is within 0.1% of the equity without a dimension. If no member or two members fit, nothing changes.
3. In each row without a dimension, and each year: if the concept has no fact without a dimension for that period, and the group has one value, that value replaces the cell, with the sign that the statement asks for.

The name is not used. Equal total assets alone is not enough: 13 saved companies have a subsidiary within 2% of the group (UAL, CEG, SPG, DLR, PLD). All of them report a total without a dimension, so part 1 stops the rule.
**Must stay as it is:** every filer with its own total, and the rows that have a real fact without a dimension (DB: income before tax, equity, total assets).

## Pass limit

Written before the code. I saw the DB values above during the search for the cause.

- One company, so **every value must be correct**: net income, operating cash flow, free cash flow, interest expense and total debt, in each year that we show. Two readers get the printed consolidated statements of the
  annual report as text, and not our values or the tags. A value is correct if it is within 1% of both readers.
- Total debt is checked against the debt rows that our definition uses, because a bank prints no such total.
- No other company may change: the saved tables (`value_diff.py`), and a live comparison of the companies with a subsidiary that has almost the same total.
