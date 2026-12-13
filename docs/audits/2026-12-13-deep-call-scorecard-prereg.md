# 2026-12-13 — pre-registration: does the `/deep` screening call predict returns?

Status: **pre-registered, not yet measured.** Tool: `shortlist-calls` (`backtest/calls.py`).
The author wrote these rules without reading any record on the VPS, and saw no outcome.

## Why only a forward test is valid

The stance comes from a language model. The model saw prices after any historical date
in its training data. A historical replay of the stance is therefore contaminated. Only
calls made live, and scored after they mature, can measure the stance.

## Method, fixed before any result is seen

- **Population.** Every record under `research.output_root` with a `screening_call`, for
  all prompt versions. This measures the `/deep` process as it runs. The tool reports the
  calls per prompt fingerprint, and `--prompt` scores one version alone.
- **Entry.** The first close strictly after the call's `as_of` date. No same-day fill.
- **Exit.** The last close on or before entry + h months. h ∈ {1, 3, 6, 12}.
- **Return.** Adjusted closes, so dividends are included. SPY is total return on the
  same dates. Excess = stock return minus SPY return.
- **Independence.** One call per ticker per non-overlapping h-month window. The earliest
  call in a window counts. The rule uses only dates, never outcomes.
- **Delisting.** A stock series that stops while SPY continues exits at its last close.
  A ticker with no Yahoo history counts as `no_history` (lost).
- **Groups.** `bullish` = STRONG_BUY + BUY. `non-bullish` = all other stances. A stance is
  the post-guard stance. `all` is the selection baseline: every name the user chose.
- **t-statistic.** Clustered by entry month: the t-test runs over monthly means. Calls in
  one month share market and sector moves, so the per-call t is optimistic. It is shown
  as a diagnostic only.

## Evaluation point

Evaluate **once**, on the first run where h = 6 has at least 30 matured `bullish` calls
and at least 30 matured `non-bullish` calls. Earlier runs are diagnostics. They cannot
pass or fail the stance.

## Pass rules (h = 6)

1. **Validity.** `lost_share` ≤ 10%. Above that, the result is invalid, not a fail.
2. **Primary.** `bullish minus rest` > 0 with clustered t ≥ 2. This is the stance test:
   it compares calls inside the same population the user selected.
3. **Secondary.** `bullish` mean excess > 0 with clustered t ≥ 2. This mixes the user's
   selection with the stance, so it cannot pass the stance alone.
4. **Report, do not test.** Hit rate, conviction rows, `clamped-from-bullish`, stance
   rank IC and composite rank IC. The composite is stored on new briefs only.

h = 1 and h = 3 are early warnings. h = 12 is reported, not tested.

## What a result means

- Rule 2 passes: the stance adds return beyond the names the user picks.
- Rule 2 fails with clustered t ≤ 0: the stance is not a buy signal. It stays a reading aid.
- Rule 2 fails with t between 0 and 2: **inconclusive**. Continue to collect calls.
- A change to the prompt or the guards does not reset the population. Score the new
  version alone with `--prompt` as a diagnostic.

## Known limits

- The user picks which names go to `/deep`. Rule 2 controls for this; rule 3 does not.
- Yahoo serves no history for many dead symbols. Rule 1 bounds this loss.
- A bankrupt stock's last Yahoo close is often above its final value, so a delisting exit
  can overstate a loser's return.
- Records exist only for briefs the bot wrote. A deleted record is a lost observation.
