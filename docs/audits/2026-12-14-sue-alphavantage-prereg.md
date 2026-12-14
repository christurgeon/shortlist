# 2026-12-14 — pre-registration: does the live SUE leg predict returns?

Status: **pre-registered, not yet measured.** Tool: `shortlist-backtest --source sue`
(`backtest/signals.py:SueSignalSource`, `backtest/earnings_history.py`). The author wrote these
rules before any SUE observation was computed. No SUE number exists at the time of writing.

## Why this test is possible now

`momentum.sue` is OFF. Its only data path was snapshot replay, which needs a year or more of
daily captures (`TODO.md` → Waiting on calendar time). Alpha Vantage `EARNINGS` is free and
gives, for each quarter, the reported EPS, the estimated EPS, the surprise in percent, the report
date and pre/post-market timing. A probe from the VPS on 2026-12-14 returned 123 quarters back to
1996 for MSFT and KO, and 39 quarters back to 2017 for ESQ. That is enough to rebuild the leg at
past dates.

## The axis, fixed before any result is seen

The axis is the live leg, not a new design. `earnings_asof` builds the same `Earnings` section
the live Finnhub source builds, and the real bridge and `scoring.sue_score` score it.

- **Point in time.** At date T, only reports with `reportedDate` strictly before T count. A
  report on T itself may come after the close.
- **Quarters.** The newest 4 such reports, which is what the free Finnhub feed returns live.
  Rows with no usable surprise are skipped, as live.
- **Leg parameters.** The `scoring.py` defaults: at least 3 usable surprises, σ floor
  1.0 percentage point, decay over 60 days since the last report, and the shipped
  `thresholds.sue` band `[-2.0, 2.0]`. The decay counts calendar days, as the live bridge does.
- **Returns.** The engine's default: forward return in excess of SPY, on a non-overlapping
  grid with step = horizon, from the default grid start to the run date.
- **Universes.** `largecap` (md5 `e55435e5…`) and `smallmid` (md5 `1032fb2d…`) as committed
  at `6828315`. A ticker without vendor history drops out. It is not replaced.

## Evaluation point

Evaluate **once**, on the first run where the earnings histories cover at least 90% of each
universe (the CLI prints the coverage). Earlier runs print EXPLORATORY. They cannot pass or fail
the leg, and nothing in this file may change because of them.

## Pass rules

1. **Validity.** In each universe, the engine does not label the h = 1 `sue` report
   EXPLORATORY (at least 24 periods and an average of at least 30 names a period). Otherwise the
   result is invalid, not a fail.
2. **Primary.** Cross-sectional rank IC mean > 0 with t ≥ 2 at **h = 1**, in **both**
   universes.
3. **Sign.** Cross-sectional rank IC mean > 0 at h = 3 in both universes. The t-value is reported,
   not tested.
4. **Not redundant.** |corr(sue, momentum)| < 0.5 in both universes (the CLI's collinearity line).

## What a result means

- Rules 1–4 pass: a later PR may enable `momentum.sue`, citing this verdict. The live leg reads
  Finnhub. That PR must also show that the Finnhub and Alpha Vantage surprises agree on the
  names they share.
- Rule 2 fails with t ≤ 0 in either universe: the leg stays OFF. Close the SUE item in `TODO.md`
  with this verdict.
- Rule 2 fails with t between 0 and 2: **inconclusive**. The leg stays OFF. Do not re-run with
  other parameters, quarters, horizons or bands; that is the tuning this file forbids.

## Known limits

- **Survivorship.** Both universes hold currently listed names, so spreads are an upper bound.
- **Vendor estimates.** Whether `estimatedEPS` is the consensus as it stood before each report,
  and not a later revision, is not verified. A restated estimate would leak information and bias
  the IC upward.
- **EPS basis.** `reportedEPS` is the vendor's basis (usually adjusted EPS), as is Finnhub's.
- **Report dates.** A wrong `reportedDate` moves the decay anchor. Strict `< T` limits the
  look-ahead to dates that are wrong by more than a day.
