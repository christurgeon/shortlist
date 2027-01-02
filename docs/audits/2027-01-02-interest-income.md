# 2027-01-02 — interest expense: net interest income is not a cost

## Cause

Some filers print one net figure for interest. The edgartools bucket `InterestExpense` holds its tags (`InterestIncomeExpenseNonoperatingNet`, `InterestRevenueExpenseNet`) also when
the company earns more interest than it pays. `interest_coverage` takes the absolute value, so 49 of 1,127 saved filers show income as a cost (GME 271.5,
CPRT 181.9, STM 168.0; $M). GME then covers its "interest" 0.9 times, although it has no net cost.

## Design

The frames carry `preferred_sign`: shown value x `preferred_sign` = the value as tagged. For a tag with `InterestIncomeExpense` or `InterestRevenueExpense`, a positive tagged value is income.

1. Such a row is refused before the selection if its newest tagged value is above zero.
2. New: if neither the bucket nor the plain label gives a row, a row with exactly `us-gaap_InterestIncomeExpenseNet` counts if its newest tagged value is below zero and its label does not
   contain "other". This reads ADNT 206.0, SLVM 39.0, MGEE 33.8 and MNRO 17.2.
3. A row without a sign stays as today.
4. Added before the sample: a row with the label "total interest expense" and a value in the newest year wins over all others. Without it, HAPN gets a part (0.1 for 335.9), and 51
   banks already have that fault (WFC 10,268 for 39,830). The label with ", net" does not count: for ADUS the net total is lower than the cost.

Expected: 49 rows refused and four filled, and 51 banks get their total. 48 of the 49 become missing. Interest coverage is then missing, not "very good":
the filing does not print the gross cost.

Do not use the rule for other tags: SBAC and AXSM print real costs under investment-income tags.

Used by: `interest_coverage` when the vendor gives none (quality sub-score; the debt-to-equity path of the `over_leveraged` gate).

Check that does not use the sign: the label, and income before tax against operating income.

## Design review

The reviewer of `2027-01-02-interest-expense.md` proposed this rule and simulated it on all filers: all 49 agree with their labels, labels such as "interest income (expense), net" with a
real cost stay (G, DKNG, UAA, GSAT), and no gate changes. The quality sub-score moves both ways (GME 28 to 38, IOSP 38 to 11). The author repeated the
simulation on the rows with the same 49, and added the condition on "other" (SHOO) and on a missing sign (TCGLF).

## Pass limit

Set before the sample: 50 of the changed companies (about 104), seed 20270110. At least 90% of the new values must be correct (both readers within 1%, without the sign), and none
worse than before. For at least 90% of the values that become missing, both readers must say that the statement shows no net interest cost for the newest year, or a cost that the
old value did not show. The author and the reviewer had already seen these rows; the readers had not.

