# 2026-12-25 — should the value score use the profit of the last 12 months?

Status: **measured 2026-12-25: inconclusive, the score does not change.** The owner approved the rules, and they merged
(PR #346) before the one run. The result is at the end.

## The question

`pe_vs_history` compares the P/E with its own 5-year median. When FMP gives no P/E, the P/E uses the EPS of the last
fiscal year (`data/bridge.py:_fill_pe`). When FMP gives one, it uses the last 12 months. So the live score mixes two
definitions. The backtest measured only the last-year one. This test asks if the 12-month one ranks stocks better.

## What was seen before the rules

- The IC of the current `value` score on both universes (`2026-12-16-value-weight.md`). It is about 0 in large caps and positive
  with t < 2 in small and mid caps.
- The P/E errors of single names in December 2026, such as UBER (13.0 against 36.6) and NVDA (28.9 against 15.2).
- The input check below. It uses prices and filings, but no forward return.

`docs/audits/scripts/probe_value_pe.py`, every 3 months, prices to 2026-12-24 (`raw-2026-12-25-value-pe/`):

| | largecap | smallmid |
|---|---|---|
| Names | 80 | 148 |
| Observations with a 12-month EPS | 74% | 71% |
| Last filing is the annual report, so the two are equal | 24% | 24% |
| No annual EPS | 2% | 5% |
| Earlier period missing, so the last-year EPS stays | 0.3% | 0.1% |
| Median P/E change where a 12-month EPS exists | 11% | 17% |
| P/E change above 25% | 25% | 38% |
| `value` moves 10 points or more | 15% | 18% |
| Mean rank correlation of the two `value` scores | 0.92 | 0.93 |
| Quarterly dates with at least 30 names | 68 | 59 |

## Method, fixed

- **12-month EPS** (`probe_value_pe.py:ttm_eps`). Last fiscal year + this year to date − the same period of last year. Diluted,
  GAAP, from filings public on the date. Each part is restated to the share basis of the newest 10-Q. If a part is
  missing, the last-year EPS stays.
- **The one change.** `pe_ttm` uses that EPS. The 5-year median, `fcf_yield`, the thresholds and the weights stay. A negative
  12-month EPS makes the leg abstain, as a negative annual EPS does today.
- **Universes, prices, grid, breadth floor and excess return.** As in `2026-12-16-value-weight.md`. Prices to 2026-12-24.
- **Horizons.** 1, 3 and 6 months. 12 is reported, not used.
- **Statistic.** For each date, the rank IC of the new version minus the rank IC of the current one, on the names that have both
  scores. Two pairs: `value`, and the shipped composite without `risk` and `insider`.

## Checks before the result is read

1. The current `value` IC at h = 1, 3 and 6 is within 0.005 of the 2026-12-16 table on both universes.
2. The input counts above reproduce.
3. The number of names where only one version has a `value` score is reported for each universe.

If check 1 or 2 fails, find the cause before any paired number is printed.

## Pass rules

The live score changes only if **all three** hold:

1. The paired `value` difference is above 0 on **both** universes at h = 1, 3 and 6.
2. It has t ≥ 2 at h = 1 on **at least one** universe.
3. The paired composite difference is above 0 on **both** universes at h = 1.

| Result | Action |
|---|---|
| Pass | A separate PR makes `pe_ttm` use `pe_12m` when it exists. The backtest extractor changes in the same PR |
| `value` difference ≤ 0 on both universes at h = 1 | Closed. The score keeps the last-year EPS, and the report keeps both numbers |
| Any other result | Inconclusive. The score does not change |

One run. Do not run it again with another definition, horizon or date range.

## Known limits

- **An inconclusive result is likely.** From the rank correlation and the number of names, the paired difference must be about
  0.008 to 0.010 at h = 1 for an 80% chance of t ≥ 2. The whole `value` IC was 0.002 and 0.014. This estimate ignores
  shared market moves, so the real need can be larger.
- **Survivors only.** Both universes hold currently listed names.
- **A pass is about rank.** It does not show that a cheap stock makes money, or that a BUY beats SPY.
- **The live source differs.** The live 12-month EPS comes from Finnhub. It was within 5% of the SEC value for 40 of 42 names, and
  the share-basis guard rejected the other two.
- **GAAP only.** One-time items stay in both versions. UBER's tax gain is an example. This test does not correct that.

## Result — inconclusive, no change

`docs/audits/scripts/probe_value_pe_returns.py`, one run, output in `raw-2026-12-25-value-pe/`. Difference in rank IC, 12-month version
minus current version (t):

| | h1 | h3 | h6 | h12, not used |
|---|---|---|---|---|
| largecap `value` | +0.000 (0.01) | −0.002 (−0.36) | +0.002 (0.19) | −0.010 (−1.81) |
| smallmid `value` | −0.001 (−0.33) | −0.006 (−1.17) | −0.008 (−1.14) | −0.008 (−1.57) |
| largecap composite | −0.001 (−0.54) | −0.001 (−0.16) | +0.001 (0.11) | −0.001 (−0.28) |
| smallmid composite | −0.001 (−0.59) | −0.002 (−0.57) | −0.004 (−0.91) | −0.007 (−1.59) |

- **Checks.** Check 1 passed: the largest difference from the 2026-12-16 table is 0.0013. Check 2 reproduced exactly. Check 3: 18 large-cap
  and 104 small and mid-cap observations at h = 1 have only one of the two scores.
- **Rule 1 fails:** four of the six differences are negative.
- **Rule 2 fails:** the highest t at h = 1 is 0.01.
- **Rule 3 fails:** the composite difference is negative on both universes.

The large-cap `value` difference at h = 1 is above 0 by less than 0.0001, so the row "≤ 0 on both universes" does not apply. The
result is inconclusive, but nothing in it favours the 12-month version. The last-year number is still the wrong P/E to
show a reader. This test says only that a correction of it does not make the score rank stocks better.
