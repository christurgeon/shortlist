# 2026-12-23 — SUE prerequisites: the surprise sign, source agreement and the decay anchor

Status: **measured, before the SUE evaluation.** These checks use no forward returns and no
rank IC, so they do not show any part of the pre-registered result. They change nothing in
`2026-12-14-sue-alphavantage-prereg.md`. They answer the three checks that the pre-registration
asks the enabling PR to make if the test passes.

Input data: the snapshot store on the VPS (7,098 snapshots, 42 names, 2026-07-07 to 2026-12-22) and
the Alpha Vantage earnings cache (64 histories). Script:
`docs/audits/scripts/probe_sue_source_agreement.py`.

## 1. Finnhub's surprise sign — passes, on a small sample

The stored Finnhub payloads hold 262 distinct quarters. Two have a negative estimate (MRK,
2026-03-31 and 2026-06-30). For both, `surprisePercent` equals
(actual − estimate) / |estimate| × 100 exactly, so a beat is positive for a loss-making name, as
the backtest axis computes it. Two cases cannot exclude a different rule for other names.

## 2. Finnhub against Alpha Vantage — they disagree

176 quarters on 29 names are in both sources.

| Measure | Value |
|---|---|
| Median absolute surprise difference | 1.97 percentage points |
| 90th percentile / maximum | 5.8 / 221 percentage points |
| Same sign | 145 of 172 (84%) |
| Spearman correlation of the surprises | 0.80 |

The estimates cause most of the disagreement:
- The estimated EPS differs by more than 2% on 81 of the 176 quarters.
- The reported EPS differs by more than 2% on 26 quarters.

The two vendors use different consensus sets, and Alpha Vantage sometimes reports a GAAP figure.
For example, GOOGL 2026-06-30 is 9.11 in Alpha Vantage and 2.85 in Finnhub.

On the 0–100 leg score, the full Alpha Vantage axis and the live Finnhub leg differ by:
- a mean of 9.1 points, with a 90th percentile of 26;
- 5 points or less on 56% of 5,377 snapshots.

**Consequence.** A pass measures surprises as Alpha Vantage reports them. It does not show that
the Finnhub leg works. If the test passes, make the live leg read the same Alpha Vantage data
(the cache that the timer fills), not Finnhub. The cache also has the true report date (see 3).
This is a choice for the enabling PR. It does not change the pre-registered axis.

## 3. The live decay anchor — close, but not the same

The live leg starts its decay at the quarter end, refined by the EDGAR 10-Q/10-K filed date. The
axis uses Alpha Vantage's report date. Over 5,525 snapshots where both exist:

| Measure | Value |
|---|---|
| Anchor gap (live − true), median | 0 days |
| Anchor gap, mean absolute / 90th percentile / maximum | 6.5 / 23 / 94 days |
| Leg score change with the true anchor, mean absolute | 2.3 points |
| 90th percentile / maximum | 7.6 / 50 points |
| Change of 5 points or less | 89% |

The two anchors do not give the same scores. Reading Alpha Vantage for the live leg (see 2)
removes this difference too.
