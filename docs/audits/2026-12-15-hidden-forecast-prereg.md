# 2026-12-15 — pre-registration: does a price-blind EPS forecast beat consensus?

Status: **pre-registered, not yet measured.** Tool: `shortlist-forecast` (`src/shortlist/forecast/`).
The author wrote these rules before any forecast existed. The rules below are binding; the code
constants in `forecast/rules.py` implement them.

## Question

Given only filing text, and no price and no consensus, does the model forecast next-quarter
EPS with information that consensus does not have? If it does, a later, separately approved
change may show the forecast in `/deep`. In every other result the feature is deleted.

## Panel

The 42 tickers frozen in `forecast/panel.py` when this file is committed. A name that drops out
is not replaced. A name with no 10-Q (a foreign filer) is skipped and counted.

## The forecast

- **Quarter key.** A fiscal quarter is named by the month in which it ends. A period end on day 1
  to 7 of a month belongs to the month before (52/53-week calendars). This key matches the
  store, the consensus row, the settlement row and the group.
- **Target.** The next fiscal quarter after the last reported quarter. A quarter is reported when
  a 10-Q or 10-K covers it, or when an 8-K with item 2.02 was filed after its end.
- **When.** A forecast is made only when (a) the 10-Q or 10-K for the last reported quarter is
  filed, (b) at least 10 calendar days have passed since the latest item 2.02 8-K, and (c) that
  8-K is at most 120 days old. Consensus is frozen in the same run. This lets analysts react to
  the release before the freeze. A target with 5 failed attempts is not tried again.
- **Input.** The MD&A of that 10-Q or 10-K, and the exhibit text of the latest item 2.02 8-K, each
  cut at a fixed length. The prompt says "price not supplied". No consensus, no price, no brief.
  Code removes, before the model sees the text:
  - every sentence, bullet or table line with a dollar figure inside 0.5 to 2 times the stock's
    trailing-year range of daily closes. Kept: a figure followed by thousand, million, billion
    or trillion; a figure in a table (a `|` line, a line with a table rule, or a unit with six or
    more dollar figures) that states its unit "in thousands", "in millions" or "in billions"; a
    figure with an EPS label right before it (only a range's first end between them) or "per
    diluted share" right after it;
  - every unit with market-value or price wording (market value, market capitalisation,
    closing price, stock or share price, price per share, average price, price paid, exercise
    price, "our stock closed");
  - every unit that names a repurchase with a share count (before or within six words after
    "shares") and a dollar figure, both within 150 characters of the repurchase word; and every row with a dollar figure in a table that
    mentions repurchases.
  The removed text is stored with the record.
- **Model.** `claude-opus-5-5`, one call, no fallback model. An answer from another model is
  rejected. If the model is retired, the groups completed so far are evaluated under these rules.
- **Output.** The company's headline diluted EPS for the target quarter: its adjusted (non-GAAP)
  EPS if its earnings release gives one, else GAAP EPS. No forecast is excluded because of the
  basis the model states.
- **Guidance.** The EPS guidance range for the target quarter, if the model quotes one. A range
  counts only if code finds both figures in the input text. gm = (midpoint − consensus) / P; gm = 0
  when no range counts.
- **Benchmark.** The Alpha Vantage `EARNINGS_ESTIMATES` average for the target quarter, fetched in
  the forecast run with no cache, and frozen. The record also keeps the 7- and 30-day-ago
  averages and the revision counts.
- **Scale.** P is the last daily close on a trading day before the forecast day (never a partial
  bar), read and stored in the forecast run. With no P, no forecast is made. All closes are the
  Yahoo chart `quote.close` series, which is adjusted for splits but not for dividends.
- **Recent split.** A name with a stock split in the year before the forecast day gets no forecast
  that quarter (reason `recent split`), because its filing text holds pre-split prices that the
  band would not cover. Splits come from the Yahoo chart split events. It is never sent to the model and never read again later.
- **Settlement.** Alpha Vantage `EARNINGS` `reportedEPS` for the target quarter.

## Exclusions, applied by code from vendor and filing data only

- `lead`: the `reportedDate` is less than 14 days after the forecast time.
- `split`: a stock split took place between the forecast and the report. A split is found when
  the stored P differs by more than 5% from the `quote.close` value for that trading day read at
  settlement. A dividend does not move this series. This rule
  does not depend on the outcome. The count of records where |AV `estimatedEPS` at the report ÷
  frozen consensus − 1| > 25% is reported as a secondary figure, not an exclusion.
- `missing`: no frozen consensus, no P, or no settlement row 120 days after the quarter end.
- `duplicate`: a second target of one name in one group; the earlier target is kept.

Each exclusion is counted by reason, by group and by name. A duplicate is decided on the target
key before any other exclusion.

## Statistic

For each scored forecast: s = (reported − consensus) / P, m = (forecast − consensus) / P,
c = consensus / P, and gm and g (1 when a guidance range counts, else 0) as above.

1. A group is the calendar quarter in which the target quarter ends.
2. In each group with at least 20 scored forecasts, regress s and, separately, m by OLS
   (levels) on an intercept, c, 1/P and, when at least 5 scored forecasts in the group have a
   counted guidance range (g = 1), gm and g. Rank the two residual vectors (average ranks for
   ties). b is the Pearson correlation of the two rank vectors (Spearman with average ranks).
   The linear first stage
   removes a bias proportional to EPS (through c) or a fixed dollar bias (through 1/P) exactly;
   a rank control does not. A constant control is dropped, and a group whose fit is singular
   is dropped and reported. The output names the model each group used.
3. **Primary:** the mean of b over the groups, with a one-sided t-test on the group values of b
   (degrees of freedom = groups − 1), against the critical values in `forecast/rules.py`.

**Pass:** all three hold.
- The mean b > 0 with one-sided p < 0.05.
- b > 0 in at least ceil(2 × groups / 3) groups.
- The same statistic on firm-demeaned data has a mean b > 0. Demean s, m, c, gm and 1/P (each
  name's mean over its scored groups is subtracted first); do not demean g. The guided-name rule
  is applied to the demeaned data separately. Names with fewer
  than 3 scored groups are left out of this check. If it does not, the verdict is "inconclusive (firm effect)".

**Secondary, reported but not a pass condition:** the per-group median of
(|forecast − reported| − |consensus − reported|) / P with a sign test over groups; the same with
the guidance midpoint; the primary against AV `estimatedEPS` at the report date; the share of
forecasts within 1% of consensus; the primary on the subset where `reportedEPS` appears in the
company's item 2.02 exhibit within $0.01.

## Evaluation point

Target quarters that end from 2027-01-01 through 2028-12-31: eight groups. Evaluate **once**,
with `shortlist-forecast score --final`, on the first day after 2029-04-30 with no record
pending, or on 2029-07-31, whichever comes first. A record still pending then is `missing`. That run writes its verdict and the SHA-256 of every input record to a file and refuses
to run again. The author commits that file under `docs/audits/`. A later bug fix is reported next
to the first result and does not replace it.

Groups with fewer than 20 scored forecasts are dropped and reported. If fewer than six groups
remain, the verdict is "not enough data". For the product decision, "not enough data" and
"inconclusive" count as a fail.

Interim `shortlist-forecast score` output is labelled interim. Do not change the prompt, the
input, the model or these rules on it. A change to the code that implements a rule (the target
logic, the redaction, the tolerances, the settlement match) needs a dated amendment to this file
before the next score run. Each record stores the prompt SHA-256, the code commit and the input
accession numbers.

## Power, and what a fail means

The t on group slopes is about ρ√N, where ρ is the rank correlation and N is about 8 × 30 = 240
scored forecasts. The test has about 80% power for ρ of about 0.18. Published predicted-surprise
models show ρ of about 0.1 to 0.2, and a model that never sees consensus is probably weaker. A fail
therefore rules out a large effect only. The feature is deleted in either case.

## Known limits

- One 42-name, mostly large-cap panel. A pass is evidence for this panel, not for small caps.
- The model may remember old prices, old consensus figures and which firms usually beat. It
  cannot remember results for 2027 and later. The firm-demeaned check catches the "usual beat"
  effect.
- A beat proportional to |consensus| is not removed for a loss-maker. The panel has almost none.
- The redaction removes some harmless table rows (for example a flattened table whose units
  header was cut by the text extraction). This costs information, not validity.
- A basis gap between the model's figure and the vendor's `reportedEPS` moves m but not s. This
  pulls b toward zero: it can hide skill, not create it.
