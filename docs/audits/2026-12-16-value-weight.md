# 2026-12-16 — does `value` earn its 0.22 composite weight?

PR #302 found that Yahoo `quote.close` is split-adjusted. The backtest had used it as the
traded price, so `market_cap` and P/E were too small before each later split. A split
follows a price rise, so the bug made future winners look cheap: a look-ahead leak into
`value`. After the fix, large-cap `value` XS IC fell to about 0; small/mid stayed positive
with t below 2. `value` has the largest live weight and no committed verdict. The claim in
`2026-09-25-risk-tilt-disable.md` that `value` is positive on both universes rested on
the contaminated series.

## Pre-registration (written and committed before the run)

- **Disclosure.** The standalone `value` XS IC on both universes was seen before this note
  was written (PR #302 body). For that reason the rule below is copied from the
  `moat-weight` precedent (`2026-10-15-moat-weight.md`) and not designed for this leg. Under
  that rule the expected result is "keep": rules 1 and 2 need a negative leg. The paired
  composite test (rule 3) has not been run.
- **Universe.** `smallmid` after the 2026-12-16 refresh: SCVL → SHOE and FDP → DMC (same
  CIK); ATKR, THR, TPH, PCRX and VTLE removed (delisted, so they gave no data before).
  `largecap` unchanged.
- **Variant.** `no_value` = the shipped weights without `value`: quality .18, moat .18,
  growth .135, momentum .08. **Baseline** is `no_risk`, the shipped composite on the
  reconstructable axes, as in `moat-weight`.
- **Run.** `docs/audits/scripts/probe_composite_weights.py` on `largecap` and `smallmid`,
  horizons 1/3/6/12, engine breadth floor, excess returns, fixed prices (PR #302). Output in
  `raw-2026-12-16-value/`.
- **Rule — set `weights.value` to 0.0 only if all three hold:**
  1. `value` standalone XS IC is negative on **both** universes at h = 1, 3 and 6;
  2. on at least one universe, some h ≤ 6 reaches t ≤ −2;
  3. paired `comp_no_value − comp_no_risk` mean is positive on both universes at h = 1, 3, 6.
- **Otherwise** the weight stays at 0.22 and the question is closed under this rule. A paired
  gain with t < 2 does not justify a change on its own.
- h = 12 is reported, not used.
- **Scope.** The test covers 2 of the 4 live value legs (`fcf_yield`, `pe_vs_history`).
  `peg` and `upside_to_target` need analyst history that free data does not keep.

## Result

Pending the run.
