# 2026-12-23 — broken price series in the backtest, and what the backtest can still say

**What this note is.** Evidence as of its date. Part 1 records a data fault in the backtest
price layer and the guard that fixes it. Part 2 states what the free backtest can and cannot
show about the composite, from committed numbers. Part 3 lists the measurement work that is
still open. No weight, gate or config value changes here.

## 1. A bankruptcy relisting entered the small/mid returns

### Finding

Yahoo serves CHRD (Chord Energy) as one adjusted series across the Oasis Petroleum
bankruptcy. The old equity trades at $0.07 to $0.12 in November 2020. The new equity opens
at $31.00 on 2020-11-20. The adjusted close rises 258x in one day. A holder of the old shares
did not get that return.

`probe_broken_series.py` lists the largest one-day adjusted-close moves in each universe:

| Universe | Largest one-day gains |
|---|---|
| smallmid | CHRD 2020-11-20 258.3x; SUPN 2022-11-28 6.7x; GIII 1998-12-29 4.2x; then ≤ 2.7x |
| largecap | VRTX 2013-04-19 1.62x; DHR 2016-07-05 1.61x; then ≤ 1.58x |

SUPN falls to 0.16x on 2022-11-23 and rises 6.7x on 2022-11-28: a bad print, not a trade.
GIII at 4.2x is the largest gain that is below the guard.

### Effect before the guard

`shortlist-backtest --universe smallmid --horizons 1,3,6,12`, excess returns, prices as of
2026-12-23. Raw output: `raw-2026-12-23-broken-series/`. The CHRD rows raised whole pooled
buckets. Rank IC hardly moved, because a rank caps one row's weight.

| Signal, h | Bucket affected | Mean excess before | After |
|---|---|---|---|
| residual_momentum, 6 | top | +39.7% | +2.7% |
| residual_momentum, 12 | top | +40.6% | +5.2% |
| momentum, 6 | bottom | +41.9% | +5.2% |
| max_daily_return, 6 | top | +46.0% | +9.2% |
| pct_to_52w_high, 6 | second | +51.6% | +14.9% |

Across all 28 signal × horizon cells, XS IC changed by at most 0.0005. Before the guard, the
top-minus-bottom spread of residual momentum at h = 6 was positive. After it, the spread is
−0.3%. Any reading of a small/mid quantile spread made before this date is not reliable.

### Fix

`PriceHistory.forward_return` returns `None` for a window that holds a one-day adjusted-close
gain of 5x or more (`prices.py:_MAX_DAILY_GAIN`). The guard is upward only. Real crashes stay
in, and one-day gains of up to 4.2x stay in. All engine sources (momentum, xbrl, sue,
snapshot) and `--fit` get their forward returns through this method. `shortlist-calls` has its own
outcome math and does not use it.

**Known residue.** A window that *ends* inside a bad downward print, such as SUPN from
2022-11-23 to 2022-11-25, still shows the false drop. Only a few windows can end in those
three days. This note does not fix it.

**Verdicts.** No register verdict rests on a quantile spread. The IC changes are about two
orders of magnitude below the t ≥ 2 bar. No verdict moves.

### Residual large buckets are not bad data

After the guard, a few small/mid buckets still show a large mean, for example
vol_scaled_momentum at h = 12, second bucket, +59.6%. The ten largest 12-month excess rows on
the engine grid are real recoveries from March 1999, 2002, 2003, 2009 and 2020 (USNA 13.9x,
SM 12.7x, CALM 8.6x, LZB 8.5x). The spread is one sort over all (date, name) rows. So a
crash-bottom date, where many names rebound, can fill one bucket. The backtest output already
prints this caveat.

## 2. What the free backtest can say about the composite

The committed composite numbers are in `raw-2026-12-16-value/`, after the split fix.
`comp_no_risk` is the shipped composite on the axes that can be rebuilt at past dates.

| | n periods | XS IC | t | Years of history for t = 2 | for t = 3 |
|---|---|---|---|---|---|
| largecap h1 | 201 | +0.014 | 1.18 | 48 | 108 |
| largecap h6 | 33 | +0.038 | 1.28 | 40 | 91 |
| smallmid h1 | 176 | +0.011 | 1.16 | 44 | 98 |
| smallmid h3 | 58 | +0.020 | 1.51 | 25 | 57 |
| smallmid h6 | 29 | +0.026 | 1.41 | 29 | 66 |

Years = n × (target t / observed t)² × h / 12. That is total history, if the IC holds at its
current mean.

**Reading.** Every cell is positive and none reaches t = 2. Time cannot fix this: the history
that a t = 3 bar needs is longer than the history these companies have. The levers are more
names per date (a wider, survivorship-free universe) and the forward scorecard. A higher
composite is a weak positive tilt that the data cannot confirm. It is not evidence that a
name will make money.

**Multiple testing.** A count on 2026-10-10 found at least 40 tested hypotheses in the
register and the dated notes, over about 640 signal × universe × horizon cells. More have run
since. A Bonferroni bar for 640 tests at two-sided
5% is |t| ≥ 3.95. For 40 tests it is |t| ≥ 3.23. Harvey, Liu and Zhu (2016,
https://doi.org/10.1093/rfs/hhv059) propose t > 3 for new factors. A single-universe t near 2
is weak evidence here, as `CLAUDE.md` already states.

## 3. What is still open

Ranked by how much each would tell us about the buy verdict.

1. **The `/deep` forward scorecard.** `shortlist-calls` and its pre-registration
   (`2026-12-13-deep-call-scorecard-prereg.md`) are the only test of the screening call. No
   action other than to let it mature and evaluate it once.
2. **The `insider` leg and the `heavy_insider_selling` gate.** Weight 0.135, never measured.
   SEC's quarterly Form 3/4/5 data sets are free, and `edgar/dera.py` ingests them, so the
   test does not wait on snapshot replay. The flow input (6-month net insider dollars over
   market cap) rebuilds directly. The gate reads Finnhub MSPR, which DERA can only
   approximate. A pre-registration must fix that approximation, the universes, the horizons
   and the pass rules before any number is computed. `TODO.md` §3 carries the item.
3. **A survivorship-free universe.** It is the reopen condition for `risk-tilt`, `moat-weight`
   and `value-weight`, and it lowers lost tickers in `shortlist-calls`. Paid; see
   `docs/ROADMAP.md` → Paid sources to consider later. Buy only with a pre-registered test
   ready to run.
4. **Sector-neutral IC.** A raw XS IC can reward a sector tilt. Report the composite IC within
   GICS sectors next to the raw IC before any weight decision. `docs/ROADMAP.md` →
   Sector-relative scoring.
5. **`upside_to_target`.** No backtest source rebuilds analyst targets at past dates, so only
   snapshot replay can measure it. The `ROADMAP.md` and `register-detail.md` entries said a
   config run could; that is corrected in the same change as this note.

## Reproduce

```bash
uv run python docs/audits/scripts/probe_broken_series.py smallmid
uv run python docs/audits/scripts/probe_broken_series.py largecap
uv run shortlist-backtest --universe smallmid --horizons 1,3,6,12 --json   # with and without the guard
```
