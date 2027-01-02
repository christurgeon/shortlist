# 2027-01-02 — verdict: group insider purchases do not help

Status: **verdict: not supported. No insider source for `/ideas`.** One run, under the rules of
`2027-01-02-insider-cluster-prereg.md`, with no amendment. All statistics: `raw-2027-01-02-insider-clusters/result.json`.

## Result

4,057 group purchases (581 in the large group), 109 months from 2017-09, held for 6 months. Monthly means, −30% loss version, after the cost:

| | Mean a month | t (plain) | t (Newey-West) | Rule |
|---|---|---|---|---|
| Group purchase against similar stocks | **−0.19%** | −1.40 | −1.89 | t ≥ 2: fails |
| Group purchase against SPY | −0.56% | −1.27 | −1.56 | above 0: fails |
| Group purchase minus one buyer | −0.19% | −1.74 | −2.46 | above 0: fails |
| First half, second half | −0.23%, −0.16% | −1.26, −0.75 | −1.37, −1.39 | both above 0: fails |

The three loss versions agree (−0.19% to −0.20%).

## How to read this

- **It is not evidence that group purchases are bad.** The gain is below 0, but not clearly.
- **A useful gain is unlikely here.** Before the cost, the mean is −0.11% a month. The 95% range (plain standard error) is about −0.39% to
  +0.16%. Published gains of 1% to 2% in the first month do not appear: the first month is −0.33% (t −1.2).
- **One buyer** has a net mean of 0.00%.
- **Each reported group is below 0:** large −0.34%, small −0.16%, three or more buyers −0.21%, without the lots that share a day and a
  price −0.16%, without the start dates of March to May 2020 −0.11%. None has |t| of 2.
- **Share of stocks above SPY:** 48% for group purchases and 46% for no insider. This uses the sum of six monthly excess returns.
- The months of the holding range from −0.68% to +0.55%. Do not choose one: that would be a search in the result.

## What stays open

- Companies below $5 or $2 million traded a day were not tested.
- A purchase with other facts (a very cheap company, a large part of the insider's wealth, a routine or unusual buyer) was not tested. Each
  needs new data and its own rules, because this period is used.
- `insider` keeps its weight of 0.135, unproven. This test did not measure that leg or the composite.
