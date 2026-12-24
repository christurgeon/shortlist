# 2026-12-24 — do the `insider` leg and its gate earn their place?

Status: **measured once, closed.** The gate is now a flag. The weight stays at 0.135, unproven. The
result is at the end. The author wrote these rules before any forward
return was joined to an insider value. The sections "What was seen
before the rules" and "Rules" are fixed when this note merges. The fidelity check has an amendment
below.

The `insider` leg has a composite weight of 0.135. The `heavy_insider_selling` gate removes a name
from `passed`. Neither has a committed verdict (`2026-12-23-backtest-broken-series.md` → What is
still open).

## What was seen before the rules

All of these are data checks. None uses a return.

1. **Finnhub serves its own history.** `stock/insider-sentiment` returns monthly rows on the free
   key. For all 8 test names the first row is in 2010 or earlier. So the test uses the live vendor
   input, and not an approximation from SEC data.
2. **MSPR is not a measure of selling.** MSPR is Finnhub's monthly share purchase ratio, from −100
   to 100. Over 50 name-months it matched the net of **all** Form 4 share movements in 33 and the
   net of purchases and sales (codes P and S) in 20 of 48. It counts grants, option exercises,
   gifts and shares withheld for tax. In the four quarters checked, P and S were 23% to 45% of the
   transaction rows for the two universes.
3. **MSPR is dated by the trade, not by the filing.** The trade month matched more often than the
   filing month (33 against 29 of 50). At least 97% of rows were filed within 14 days of the trade.
4. **The live gate.** In the latest snapshot of each of the 42 stored names, 4 trip it: COST, GS,
   NVDA and WMT. For COST, GS and WMT, six months of net sales are less than 0.006% of market cap.
5. **SEC moved its files.** From 2026q2 the quarterly ZIP is under
   `/files/datastandardsinnovation/data/`. `edgar/dera.py` has only the old address and gets a 404.

## Inputs, fixed

At grid date T, let C be the last trading day on or before T. The forward return starts at the
close of C.

- **Sentiment leg.** The mean of the Finnhub monthly `mspr` values, divided by 100 and clamped to
  [−1, 1], over the six complete calendar months before the month of T. A month without a row is
  left out, as live. No row gives no leg.
- **Flow leg.** Net open-market dollars (P minus S) from the SEC quarterly data sets, divided by
  market cap. It uses original Form 4 filings dated from C − 183 days to the day before C, joined
  by issuer CIK. The live rules in `providers/_form4.py` apply: no amendments, the same duplicate
  rule and the newest 200 filings. No P or S trade gives no leg.
- **Market cap.** The value that `XbrlSignalSource` builds for that date.
- **Score.** The real `scoring.insider_score` with the shipped bands. `insider.conviction` is off.
- **Gate.** The sentiment value is less than −0.60, the shipped threshold.

**Difference from the live leg.** Live, the sentiment window is 183 days and holds the current,
partial month. The test uses complete months only. The grid is on the 15th, so each month has had
at least 14 days for its filings to arrive.

## Method, fixed

- **Universes.** `largecap` (md5 `e55435e5…`) and `smallmid` (md5 `6d99e354…`). A name without data
  drops out. It is not replaced.
- **Grid.** From 2010-07-15, on the 15th, with step = horizon. h ∈ {1, 3, 6, 12} months. h = 12 is
  reported, not used.
- **Returns.** Forward return in excess of SPY, through `PriceHistory.forward_return`.
- **Breadth.** The engine floor of 30 names on a date for rank IC. For the gate, a date counts when
  at least 3 names trip it and at least 30 do not.
- **Composite pair.** `no_risk` is the composite in `probe_composite_weights.py`, which has no
  `insider`. `with_insider` adds `insider` at 0.135. Both use the same names on each date.
- **Gate spread.** On each date, the mean return of the names that trip minus the mean of the
  others. The t-value is over dates.

## Fidelity check, before any return

Rebuild the live values at the newest snapshot day on or before 2026-09-30, with the live 183-day
window, and compare them with the stored snapshots.

- **Sentiment:** within 0.05 for at least 90% of names. This also shows if Finnhub changes old rows.
- **Flow:** the same sign, and within 10% of the stored net dollars, for at least 90% of names.

If a check fails, stop. Do not compute a return. Find the cause and amend this note first.

## Rules

Run **once**, after the fidelity check passes.

**Validity.** At h = 1, 3 and 6 the `insider` report is not EXPLORATORY in either universe. For the
gate, at least 24 dates count at h = 3 and h = 6 in each universe. Otherwise that part is invalid,
not a fail.

**Weight.** The rule is the `moat-weight` and `value-weight` rule. Set `weights.insider` to 0.0
only if all three hold:

1. the `insider` rank IC is negative in **both** universes at h = 1, 3 and 6;
2. in at least one universe, some h ≤ 6 has t ≤ −2;
3. `with_insider` minus `no_risk` is negative in both universes at h = 1, 3 and 6.

Otherwise the weight stays at 0.135. The register records it as **supported** only if the rank IC
is positive in both universes at h = 1, 3 and 6 with t ≥ 2 for some h ≤ 6 in each. If not, it
records **unproven**.

**Gate.** A gate removes a name, so it must show that the names it removes do worse. Keep
`heavy_insider_selling` as a gate only if both hold:

1. the gate spread is negative in both universes at h = 3 and h = 6;
2. in at least one universe, h = 3 or h = 6 has t ≤ −2.

Otherwise a separate PR changes it to an advisory flag, with a name and a glossary text that say
what MSPR measures.

**Report, do not test.** The rank IC of each leg alone, the correlation of `insider` with the other
axes, the gate rate, and the spread at h = 1 and h = 12.

Do not run again with other bands, windows, horizons, thresholds or transaction codes. A score
from purchases only is a different signal and needs its own pre-registration.

## Amendment before any return (2026-12-24)

The fidelity check failed: sentiment agreed for 13 of 39 names and flow for 29 of 39. No return had
been computed. The causes:

- **Flow: the reference was old.** The snapshots of 2026-09-30 predate the Form 4 fixes of 2026-10-19
  and 2026-10-20. For the 10 names that differ, today's `aggregate_form4` over the same window gives
  the rebuilt value (within 0.1%, or no trades in both). So all 39 names agree.
- **Sentiment: the live window is not 183 days.** Finnhub ignores the month and day of `from` and
  `to`, and returns whole calendar years. The live code averages every row. So the live value covers
  about 7 to 18 months, and it is year-to-date in the second half of a year. This rule gives the
  stored value within 0.05 for 39 of 39 names on 2026-12-23.

What changes in this note:

- **The sentiment check** is now: the calendar-year rule gives the stored value within 0.05 for at least
  90% of names on 2026-12-23 (39 of 39) and on 2026-10-15 (37 of 39, with or without the partial
  month). The second date shows that Finnhub rarely changes old rows. Both results were known when this
  text was written.
- **The leg under test does not change.** It is the six-month window that the code and the docs
  describe, and not the calendar-year average. The live window is a defect. If the leg or the gate
  survives, the same PR that records the verdict must correct the live window.
- **Effect on the gate rate.** With a real window, 8 of 42 stored names trip the gate, and not 4.

No rule, universe, horizon, threshold or grid date changes.

## Known limits

- **Survivorship.** Both universes hold names that are listed today.
- **Vendor history.** The fidelity check can find changed rows only near the present. Old rows can
  include filings that arrived late.
- **Late filings.** Up to 3% of rows were filed more than 14 days after the trade. Those can leak
  into the sentiment leg. The flow leg uses the filing date and has no such leak.
- **Power.** About 65 non-overlapping dates at h = 3 and 32 at h = 6. A small true effect can read
  as unproven.

## Result

One run on 2026-12-24, after commit `a763259` fixed the amendment and the script. Raw output:
`raw-2026-12-24-insider/result.json`. Large cap n = 80, small/mid n = 148. Mean (t):

| | h1 | h3 | h6 | h12 (not used) |
|---|---|---|---|---|
| largecap `insider` rank IC | −0.026 (−2.29) | −0.020 (−0.91) | −0.029 (−0.92) | −0.066 (−1.39) |
| smallmid `insider` rank IC | −0.004 (−0.46) | −0.004 (−0.30) | +0.013 (0.66) | +0.041 (1.28) |
| largecap `with_insider − no_risk` | −0.012 (−2.87) | −0.014 (−1.91) | −0.019 (−1.78) | −0.034 (−1.91) |
| smallmid `with_insider − no_risk` | −0.002 (−0.48) | −0.005 (−0.70) | −0.014 (−1.38) | −0.002 (−0.15) |
| largecap gate spread | +0.2% (0.78) | +0.6% (0.90) | +1.3% (1.17) | +5.5% (2.47) |
| smallmid gate spread | +0.1% (0.29) | +0.5% (0.69) | +3.1% (1.90) | +5.7% (1.18) |

**Validity: met.** `insider` has 197, 65 and 32 dates at h = 1, 3 and 6, with at least 76 names a date.
The gate has at least 30 dates at h = 3 and h = 6 in both universes. It removes 10% to 13% of
names at these horizons.

**Gate: it becomes a flag.** Both conditions fail. The names that the gate removes did not do worse in
either universe at any horizon. Their mean return was higher, but below t = 2 at each tested horizon,
so this is not evidence of a positive signal.

**Weight: it stays at 0.135, recorded as unproven.**

1. **Fails:** the small/mid rank IC at h = 6 is positive (+0.013).
2. **Holds:** large cap at h = 1 has t = −2.29.
3. **Holds:** adding `insider` lowers the composite in both universes at h = 1, 3 and 6.

The rule needs all three, and one cell decides it. The evidence leans against the leg. The rule was
fixed before the data, so the weight does not change on this run.

**Legs, reported only.** The flow leg has a negative rank IC in both universes at every horizon, with
t = −2.42 at large-cap h = 1. Large-cap insiders sell after a price rise, so the leg can act as a bet
against momentum and growth (rank correlation with `growth` −0.32, with `momentum` −0.18).

## What changed with this verdict

- The `heavy_insider_selling` gate is now the advisory flag `insider_net_disposal`, with the same input
  and threshold.
- The live sentiment uses the current month and the six before it. The test used six complete months.
- `edgar/dera.py` knows the new SEC address.
- Stored snapshots keep the old calendar-year value, so a replay of them does not show this fix.
