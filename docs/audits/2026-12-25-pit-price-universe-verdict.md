# 2026-12-25 — verdict: `risk` and `momentum` on a universe that includes dead names

Status: **verdict: both inconclusive. No weight changes.** One run, under the rules of
`2026-12-24-pit-price-universe-prereg.md`, with no amendment. `config.yaml` commit `ada4cc1`. All statistics:
`raw-2026-12-25-pit-universe/result.json`. The raw bars are not committed, because the Alpaca terms do not allow it.

- **`risk` stays at 0.0.** It meets the pass rule in `small`, but not in `large`. The rule needs both.
- **`momentum` stays at 0.08.** Each mean IC (information coefficient) is positive, but no h = 1 value is near t = 2.

## Result

Cross-sectional rank IC, −30% loss version. The rule is t ≥ 2 at h = 1 and a mean above 0 at h = 3, in both groups.

| Signal | Group | h = 1 (109 dates) | h = 3 (36) | h = 6 (18, reported only) |
|---|---|---|---|---|
| `risk` | large | +0.019, t 0.78 | +0.028, t 0.68 | +0.046, t 0.76 |
| `risk` | small | **+0.043, t 2.48** | +0.062, t 2.16 | +0.081, t 1.93 |
| `momentum` | large | +0.008, t 0.42 | +0.010, t 0.30 | +0.037, t 0.88 |
| `momentum` | small | +0.013, t 1.05 | +0.031, t 1.42 | +0.048, t 1.66 |

**The final loss does not matter here.** Between the 0% and −100% versions, no mean IC moves by more than 0.0003. Only 54
exits in the test windows are distress exits.

## Checks before the run

| Check | Limit | Found |
|---|---|---|
| 1. Mean IC difference, Alpaca against Yahoo, `largecap` | 0.01 | `risk` 0.0030, `momentum` 0.0031 |
| 2. Names in each group on each date | 200 | `large` 500, `small` 1,782 to 2,840 |
| 3. Oldest SEC copy | 135 days | 104 days. All 93 copies downloaded |
| 4. Known dead names | one failure | 23 of 24 pass. YHOO stopped before the first grid date |
| 5. SIVB, TWTR and ATVI in 2022 | present, with an exit | present, with an exit |

## Reported, not tested

- **Survivorship bias.** At h = 1, the full universe minus the names that did not later end:

  | Signal | large | small |
  |---|---|---|
  | `risk` | +0.0035 (t 1.8) | +0.0068 (t 3.6) |
  | `momentum` | +0.0014 (t 0.8) | +0.0020 (t 1.1) |

  A universe of survivors understates `risk`. The size is about one sixth of the IC in `small`. This bias
  alone does not explain the negative `risk` IC on the two committed universes.
- **Ticker file periods, h = 1.** `risk` in `small`: +0.047 (t 1.4) to 2019-09, +0.041 (t 2.1) after. `risk` in
  `large`: +0.035 (t 0.8), then +0.014 (t 0.5). `momentum` has |t| below 1.2 in each group and period.
- **Unclamped volatility, h = 1.** High volatility has a negative IC: `small` −0.045 (t −2.7), `large` −0.017 (t −0.7).
- **Names at a `risk` leg limit:** 32% in `large` and 46% in `small`.
- **Filters.** The title filter removed 9.9% of the rows. The 5% volatility rule removed 0.08% of the names it tested.
- **The 5x guard** removed 10 windows, in BLPH, MNPR, QMMM, BCAN and VEEE. The result file has the dates.
- **Exits.** A name counts once, in the year of its last bar. A merger record exists only from 2020.

  | Year | Names | Exits | Distress | Merger record |
  |---|---|---|---|---|
  | 2017 | 2,768 | 67 | 0 | 0 |
  | 2018 | 2,968 | 153 | 5 | 0 |
  | 2019 | 3,192 | 133 | 3 | 0 |
  | 2020 | 3,458 | 107 | 7 | 66 |
  | 2021 | 4,101 | 155 | 3 | 138 |
  | 2022 | 3,773 | 159 | 8 | 130 |
  | 2023 | 3,373 | 140 | 7 | 125 |
  | 2024 | 3,412 | 110 | 9 | 95 |
  | 2025 | 3,570 | 155 | 8 | 141 |
  | 2026 | 3,578 | 132 | 4 | 115 |

## How to read this

- **`small` alone is not a pass.** The rule needs both groups, because one group near t = 2 is weak evidence. Do not
  quote the `small` result as an edge.
- **The leg is not refuted.** The earlier verdict disabled `risk` after a negative IC on two lists of survivors. On this universe
  the IC is positive in both groups, but it is not proven.
- **No composite was measured.** This test says nothing about the effect of a weight.
- **Do not run it again** with other limits, dates, groups or losses. New evidence is data that this run did not use: prices
  before 2016, or dates after 2026-10.

## Choices that the rules left open

These were fixed before the run.

- **Gap:** the count of SPY days with no bar between two bars. In the member series, 44 gaps have exactly 19
  such days, and 681 have 20 or more.
- **"Later ended":** 20 or more SPY days follow the last bar. A name that stopped in the last month of data counts as alive.
- **`BRKA` and `BRK-A`** are the same pair, and so are the dash, dot and slash forms.

## Known limits, in addition to the pre-registration

- A merger that Alpaca lists only under a later symbol does not match. A review found six series that can have this fault.
- One security can appear under two symbols and two CIKs on the same date (ABX and GOLD in 2019). A review found 47
  such name-dates before the final selection, in about 304,000.
- Many pairs have no bars: 11,277 of 17,599 in 2020. The pre-registration expects mostly over-the-counter names. This
  run did not verify that.

## Reproduce

The cache is necessary for all stages after `fetch`. A new `fetch` needs about 20,500 requests and four hours. It is
for audit only: `run` refuses a second run on the same cache.

```bash
nice -n 19 uv run python -m shortlist.backtest.pit_run fetch      # then: universe, check, run
```
