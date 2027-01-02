# `docs/audits/` — dated evidence, and the register of things already settled

Two jobs, and they are different:

1. **The verdict register** below: one line per question this repo has already closed, built
   or killed, so a later session does not re-derive it. Read it before you open any work item.
2. **An index of the dated notes**, which hold the measurements those verdicts rest on.

`CLAUDE.md` states the rule these files exist to serve: *measure first, kill on evidence,
commit the evidence.* A note here is **evidence as of its date** — cite it for *why* a
decision went the way it did, never as a description of how the code behaves today. For
current behaviour read `docs/SCORING.md`, `docs/RESEARCH.md`, `docs/TELEGRAM.md`,
`docs/EDGAR_CLIENTS.md`, `HARNESS.md`, `docs/BACKTEST.md` or the code.

A verdict here **outranks a story built from the data**. The 2026-07-26 postmortem retracted
four conclusions because a pre-registered floor everyone assumed was wrong turned out to be
correct. Reopen an entry only with new evidence, and say precisely what is new.

## How to use the register

- **Search before you propose an idea, not only before you build it.** Use two or three words for the same thing, because the
  first word can miss it. This finds settled questions, open ideas and what the product already does:

  ```bash
  grep -niE 'debt|refinanc|maturit' docs/audits/README.md docs/audits/register-detail.md docs/ROADMAP.md TODO.md \
      docs/RESEARCH.md docs/SCORING.md docs/TELEGRAM.md src/shortlist/research/prompt_text.py
  ```

- **Record an idea that the user raised and that was not built,** also when nothing was measured: one line under
  "Declined without a full audit", with the date, the reason and a reopen condition.
- **Scan the lines; open detail only on a match.** Each line has a slug. The long form is
  `grep -n '^### <slug>' docs/audits/register-detail.md`; the dated note it cites holds the
  numbers. Entries with no slug are complete as written.
- **Add one line per settled question**: `**slug** — verdict. Why. Reopen: condition. → note`.
  A killed idea needs a reason and a reopen condition, so a later session knows what new
  evidence would count. Put the measurements in a dated note, not here.
- **Keep a line short** (two or three wrapped lines). If it needs more, the detail goes in
  `register-detail.md` under its slug or in the dated note.

---

## Closed with a verdict — do not redo

### Scoring legs and weights

- **risk-tilt** — `risk` weighted 0.0 (2026-09-25): standalone XS rank IC negative on both
  universes at every horizon. Re-tested with dead names (2026-12-25, pre-registered): **inconclusive**, small caps
  t 2.5, large caps t 0.8. Reopen: prices before 2016 or dates after 2026-10. → `2026-12-25-pit-price-universe-verdict.md`
- **momentum-pit** — `momentum` keeps 0.08, **unproven** (2026-12-25, pre-registered): IC positive in both size groups
  with dead names, but t ≤ 1.1 at h = 1. Reopen: as `risk-tilt`. → `2026-12-25-pit-price-universe-verdict.md`
- **moat-weight** — `moat` keeps 0.18 (2026-10-15, pre-registered): IC negative but never past
  t −0.70; dropping it moves the composite ≤ 0.007. → `2026-10-15-moat-weight.md`
- **accruals** — stays disabled: re-measured on both universes 2026-07-18, bit-for-bit the same.
  Nothing left to measure. → `2026-07-12-accruals-leg-disable.md`
- **net-debt-to-ebitda** — leverage tilt not earned, also on de-polluted data: nothing clears
  |t| ≥ 2. → `2026-08-18-net-debt-to-ebitda-remeasure.md`
- **price-refinements** — 52-week-high and vol-scaled momentum duplicate scored legs; MAX effect
  flips sign; EV/EBIT, `share_count`, `asset_growth`, `shareholder_yield`, `piotroski` fail the
  XS bar. `share_count` was measured on share counts that mix bases across splits: restate
  them before any re-test.
- **value-12m-pe** — `pe_vs_history` keeps the last-year EPS when FMP gives no P/E (2026-12-25,
  pre-registered): the 12-month EPS did not rank stocks better on either universe. The report shows
  both numbers. Reopen: a survivorship-free universe with fundamentals. → `2026-12-25-value-pe-prereg.md`
- **value-weight** — `value` keeps 0.22 (2026-12-16, pre-registered): IC positive on both
  universes after the split fix; removing it lowers the composite on both. → `2026-12-16-value-weight.md`
- **insider-weight** — `insider` keeps 0.135, **unproven** (2026-12-24, pre-registered): IC negative in
  large caps (h1 t −2.29) and about 0 in small/mid; one positive cell stopped the removal. Reopen: a
  survivorship-free universe for the whole leg. → `2026-12-24-insider-prereg.md`
- **insider-clusters** — two or more insiders who buy within 30 days are not a source for `/ideas` (2027-01-02,
  pre-registered): they did not beat similar stocks, SPY or stocks with one buyer over 6 months. Reopen: prices before
  2016 or after 2026-10, or companies below the size limit, with new rules. → `2027-01-02-insider-cluster-verdict.md`
- **composite-real-leg** — "a composite must rest on a real leg" is a component count
  (`validity.min_composite_components`), not a confidence floor.
- **backtest-momentum-axis** — the backtest `momentum` axis keeps only the base legs, without the live
  `residual_momentum` leg (2026-12-25). The SUE pre-registration uses its correlation with `sue`.
  Reopen: the SUE verdict. → `docs/BACKTEST.md`
- **backtest-fit-scope** — `shortlist-backtest --fit` fits only the four fundamental axis weights
  and never writes config; manual band review is the only route for the unfitted priors.
- **double-sort-retracted** — the 13D and 13D/A double-sort spread claims are retracted; quote
  `2026-08-03-evaluator-rederivation.md`, not older audits.
- **cohort-levels** — cohort levels are unmeasurable on free data (outcome-correlated attrition).
  Never quote a raw-cohort alpha; do not build the correction.

### Gates, flags and the funnel

- **insider-gate** — `heavy_insider_selling` is now the flag `insider_net_disposal` (2026-12-24,
  pre-registered): the names it removed did not do worse in either universe. Do not restore the gate.
  Reopen: an input that counts only open-market trades. → `2026-12-24-insider-prereg.md`
- **null-market-cap-gate** — a missing `market_cap` does not trip the size gate: gates fail open,
  and the user chose the ticker. Rationale at the gate in `scoring.py`.
- **controls-scorecard-flag** — an adverse-controls `ScoreCard` flag is NO-GO: +22–56% on a
  `/screen` for a flag that fires on ~5%. Reopen: an FTS prefilter, a shared filing index or a
  much higher base rate. → `2026-09-07-controls-scorecard-flag-cost.md`
- **lazy-prices** — Lazy Prices (`filing_text_change`) is retired: the flag has no producer and the
  metric does not discriminate. Revival needs a collection-time producer, IDF weighting and a
  reference distribution. → `docs/design/PLAN_INVENTORY_DECOMPOSITION.md` §0.4
- **scout-retired** — the autonomous scout is retired: every measured originator failed. Do not
  rebuild an originator without new evidence. → `2026-08-11-scout-retirement.md`
- **idea-feed** — the bot has an idea feed (2026-12-28), because the user asked for it. It is a lead
  list with **no proven edge**, and it uses no retired originator. Do not quote a success rate. Reopen:
  6 months of its record. → `2026-12-28-idea-feed.md`
- **wsb** — a WSB mention-ratio baseline and a market-cap ceiling were measured and killed.
- **market-cap-prefilter** — a funnel market-cap pre-filter deleted every candidate; fixed by
  `gates.min_market_cap` $300M instead.

### `/deep`

- **roic-persistence** — 2 of 6 ROIC-persistence predictors passed (`investment`; `stability` as a
  track-record line). A claim about an accounting ratio, not returns: display line only, never in
  the prompt without a MISUSE measurement. → `2026-10-04-moat-durability-verdict.md`
- **deep-destination-field** — a `/deep` context line with no named destination field is ignored
  (0 of 3 → 3 of 3, twice). Every new prompt line needs one. → `2026-08-25-options-line-destination-verdict.md`
- **debt-tables** — `/deep` compares the debt due in 12 months with cash (`arithmetic-clause`). Many maturity tables did not reach the model,
  because of the edgartools render, the note budget or the title; corrected (2027-01-02), 21 → 27 of 31 in an independent sample. A
  `financial instruments` title is rejected: that note usually holds investments. Reopen: more filers like PFE, CSGP or MIDD.
  → `2027-01-02-debt-tables.md`
- **arithmetic-clause** — the arithmetic clause works (1 of 4 → 3 of 3); it fires universally,
  accepted. Any change must re-measure both populations. → `2026-08-22-deep-arithmetic-clause-verification.md`
- **options-feed** — CBOE gives a keyless options chain; it belongs in `/deep`, never a scored leg.
  Do not re-probe the feed. → `2026-08-24-options-surface-design.md`
  2026-12-23: the feed is disabled, because the production server gets HTTP 403. → `docs/ROADMAP.md`
- **material-weakness-detection** — a keyword search is worthless; the adverse conclusion plus a
  tense test works, from the whole document. → `2026-08-23-icfr-adverse-conclusion-detection.md`
- **tenq-controls** — a 10-Q adverse-controls arm buys nothing: 0 of 228 lead-time cases. Reopen:
  a measured lead-time case. → `2026-09-07-tenq-controls-base-rate.md`
- **tenk-amendments** — filing selection excludes 10-K/A amendments unconditionally (AMD built an
  empty brief). → `2026-09-06-tenk-amendment-selection.md`
- **self-consistency-detector** — not worth building: 0 of 9 under the current prompt. Reopen: a
  re-count on fresh tickers. → `2026-08-22-brief-self-consistency-base-rate.md`
- **trailing-punctuation** — quote-verification misses on trailing punctuation are not fixed
  (n=1). Reopen: a recurrence.
- **business-model-summary** — `business_model_summary` carries no figures; it has no grounding
  standard. → `2026-08-17-moat-management-evidence-design.md`
- **tenq-legal-proceedings** — 10-Q Part II Item 1 not built: it points to the notes; the
  substance is note-extractor work. → `2026-08-14-tenq-part-ii-in-deep-design.md`
- **tenq-mda-overcapture** — `_tenq_mda` over-capture (JPM, MCD, PFE) is genuine MD&A; do not
  "fix" it. → `2026-08-14-tenq-mda-recovery-kill.md`
- **pvp-xbrl** — the DEF 14A pay-vs-performance XBRL path is NO-GO: SEC's XBRL APIs do not serve
  `ecd` tags.
- **macro-sensitivity** — per-name rate/credit/oil/dollar betas are not shown (2026-12-16): the
  rate beta is stable but mostly sector and failed the 2022 test in large caps; the others are
  unstable. Reopen: a sector-neutral rate beta that passes. → `2026-12-16-macro-sensitivity-and-10b51-probes.md`
- **10b51-disclosures** — Item 408 plan adoptions/terminations are not shown (2026-12-16): clean
  data, but adoptions repeat Form 4 and stops occur at ~4% of names a year. Reopen: a need for
  more insider context in `/deep`. → `2026-12-16-macro-sensitivity-and-10b51-probes.md`

- **reconciliation-signal-set** — the parser keeps its short list of `flag:` signals (2026-12-25). A
  wider list can support a HIGH conviction, so it is a change to the buy verdict. Each dropped entry
  is logged. Reopen: a pre-registered forward test on `shortlist-calls`.
- **screening-call-value-rule** — declined (2026-12-25): no rule turns a screening-call BUY into a HOLD
  when the price is above the plan's bull value. The decision already does this at a
  lower limit, and a second rule would change the call it is measured against. Reopen: the verdict of
  the decision test. → `2026-12-25-deep-decision-prereg.md`

- **decision-estimate-first** — declined (2026-12-29): a prompt that asks for the growth plan before the stance did not make
  the final call steadier, and it moved MELI from HOLD to BUY. Reopen: a new pre-registered test on other names.
  → `2026-12-29-estimate-first-prereg.md`

### Data layer and extraction

- **edgar-over-fmp** — EDGAR outranks FMP in every section merge, insider included
  (`collector.DEFAULT_PRIORITY`). A paid FMP tier cannot override it.
- **capex-rows** — capital spending is the sum of the property rows, and only when the investing section adds up
  to its printed total (2026-12-30). One row by tag was silently wrong for 42 of 1,085 companies. A large unclear
  row gives no FCF. Reopen: a filer with a wrong number and a matching total. → `2026-12-30-capex-rows.md`
- **group-as-member** — Deutsche Bank showed EUR 14,044m of net income instead of 6,606m, because the filing library added the group and the parent bank (2027-01-02).
  → `2027-01-02-group-as-member.md`
- **share-class-sums** — EPS of ITUB and CIG was twice the right value, and the diluted shares of BILI, GRDN, V, COKE and CWEN counted a class twice or left one out (2027-01-02).
  → `2027-01-02-share-class-sums.md`
- **net-income-wrong-row** — two losses showed as profits, and two companies showed income before tax (2027-01-02). Deutsche Bank failed the check; group-as-member
  corrects it. → `2027-01-02-net-income-wrong-row.md`
- **net-income-missing** — 35 companies had no net income, and 4 showed the part of the minority owners as their own (2027-01-02). → `2027-01-02-net-income-missing.md`
- **stray-columns** — an almost empty date column hid whole statements for 49 companies (2027-01-02). Free cash flow 27 of 29 confirmed; debt and cash failed a first
  check, were corrected, and passed a second. → `2027-01-02-stray-columns.md`
- **statement-currency** — 76 companies do not report in dollars, and their amounts were divided by a dollar price (2027-01-02). Price ratios now stay missing; 48 of 50
  currencies confirmed. → `2027-01-02-statement-currency.md`
- **interest-income** — net interest income was read as a cost for 49 companies, and 53 lenders had a part of their interest (2027-01-02). Both readers agree with
  all 50. → `2027-01-02-interest-income.md`
- **interest-expense** — the interest cost was a one-time loss on repaid debt or a fee for about 40 companies, and missing for 37 (2027-01-02). Both readers
  agree with 43 of 47. Interest income read as a cost: see interest-income. → `2027-01-02-interest-expense.md`
- **share-count** — the diluted share count was profit per share for 2 companies and in thousands or millions for 9 (2027-01-02). Both readers agree with
  all 11. The backtest still mixes units. → `2027-01-02-share-count.md`
- **bank-revenue-missing** — the same sum fills 37 banks that had no revenue (2027-01-02). Both readers agree with all 37. HBNC stays empty,
  because its sum is negative. → `2027-01-02-bank-revenue-missing.md`
- **bank-revenue** — revenue of 34 banks was one fee row; it is now net interest income plus noninterest income (2026-12-31). Both readers agree
  with all 34. `2027-01-02-bank-revenue-missing.md` fills 37 more. → `2026-12-31-bank-revenue.md`
- **cash-rows** — cash was securities, deposits or a part for 21 companies and missing for 30 (2026-12-31). Both readers agree with all 51 new
  values. 38 values are now missing on purpose. → `2026-12-31-cash-rows.md`
- **separate-amortization** — depreciation and amortization left out a separate row for 167 of 1,127 companies (2026-12-31). Both
  readers agree with 48 of 50 new values. The list of accepted rows is frozen. → `2026-12-31-separate-amortization.md`
- **eps-share-classes** — diluted EPS was the sum of all share classes for 14 of 1,019 filers (2026-12-31). Both readers agree with
  all 13 new values. → `2026-12-31-eps-share-classes.md`
- **total-assets** — read the total row; the bucket gave a subtotal for 32 of 1,019 filers (2026-12-31). Both readers agree
  with all 32 new values. → `2026-12-31-total-assets.md`
- **read-gaps** — a missing value counts as our mistake only when a row in the same filing has a matching name (2026-12-31).
  The first version failed its bar; the corrected one passed on new entries, 49 of 60 clear. → `2026-12-31-read-gaps.md`
- **total-debt** — total debt is the sum of every borrowing row, without the parts of a printed total (2026-12-31). One
  row per bucket was too low for 184 of 1,019 filers. Finance leases count, operating leases do not. Reopen: a filer
  whose printed rows give another total. → `2026-12-31-total-debt.md`
- **edgar-event-forms** — widening `edgar_events.forms` is free and low-yield; Form 25 is excluded
  on purpose. → `2026-08-23-icfr-adverse-conclusion-detection.md`
- **operating-income-gap** — the EDGAR `operating_income` gap is not worth fixing: the filers do
  not tag the concept. → `2026-08-21-operating-income-edgar-gap.md`
- **close-near-bound** — `bridge._close_near` bounds the pairing gap at 45 days; no live value
  moves. Pinned by `tests/test_bridge.py`.
- **median-pe-negative** — `median_pe` keeps negative annual P/Es on purpose; both call sites guard
  downstream.
- **sec-throttle** — never give an EDGAR client its own `SecThrottle`.
- **broken-price-series** — a forward window with a one-day adjusted-close gain ≥ 5x abstains
  (2026-12-23): CHRD's bankruptcy relisting had inflated small/mid quantile spreads; IC moved
  ≤ 0.0005. → `2026-12-23-backtest-broken-series.md`
- **yahoo-quote-close** — Yahoo `quote.close` is split-adjusted, not the traded price (NVDA,
  AAPL, 2026-12-16). The backtest rebuilds traded closes from `events=splits`. No verdict moved.
- **edgar-index-collectors** — `edgar/index.py`'s uncalled collectors are kept on purpose.

### Repo and operations

- **rejected-refactors** — four "obvious" refactors were measured and rejected (PR #145). Revisit
  only with a reason and a measurement plan. The fifth, the `snapshot_to_metrics` split, shipped on
  2026-12-25: a replay of all 7,438 stored snapshots gave identical fields.
- **alpaca-sdk** — the official `alpaca-py` is not used (2026-12-26). `data/alpaca_bars.py` covers what we need on
  `httpx`, and stops on a missing page. The SDK adds `requests`, `websockets`, `msgpack` and `sseclient-py`, and makes
  pandas a core dependency. Reopen: a need for streaming or for orders.
- **python-pin** — Python is pinned to 3.12 to match the deployed venv, not to dodge a test.
- **accumulate-alert-chain** — the accumulate failure alert is verified end to end (2026-08-19).
- **nested-stockmetrics** — declined. To move contracts and lobbying to nested objects needs new
  classes and many test edits, and both readers are in the `/deep` cache key. The gain is cosmetic.
  Reopen: a new field group that needs the same structure.
- **shared-ols** — declined. The two `ols` functions agree only within rounding, and the
  forecast scoring is pre-registered. Reopen: the forecast panel is evaluated or deleted.
- **shared-13d-parser** — declined. The four 13D parsers handle errors and missing CIKs in
  different ways. Reopen: a production feature needs a second 13D parser.
- **single-config-reader** — declined. The config readers differ on purpose, and an edit changes
  cache fingerprints. `config.default_on_block` fixed the real defect. Reopen: a new defect of
  that type.
- **test-file-merges** — declined. It saves few lines, docs cite test files by name, and merged
  helpers can shadow tests, which then do not run. Reopen: a test file that is hard to change.
- **partial-refactors** — these shipped in part (2026-12-23): the import direction from production to
  backtest code, the shared retry rule, the shared FRED fetch, one render table for the `/deep`
  sections, one startup function, the test factories and the shipped-config fixture. The remaining
  code differs on purpose, is pre-registered, or has too few copies. Reopen: a defect that the
  duplication causes.
- **mock-provider** — `providers/base.py`, `MockProvider` and `build_providers` stay (2026-12-25). The
  owner keeps the registry, and scoring tests use the mock. Reopen: an owner request.
- **cache-retention** — `cache_prune.py` does not delete `sec_xbrl`, `famafrench` or `symbology`
  (2026-12-25). An audit can need an old month, and the price history of a delisted name may not
  download again. Reopen: low disk space on the server.

## Declined without a full audit

- **Congressional-trade following** — the cited alpha is pre-STOCK-Act (Ziobrowski 2004, 2011);
  post-2012 evidence is null to negative (Eggers & Hainmueller 2013; Belmont-Sacerdote et al.
  2022). 30–45-day lag and range-only amounts. Never a scored leg.
- **EV/EBIT, Magic Formula, Acquirer's Multiple as scored legs** — EV/EBIT correlated +0.72 with
  `fcf_yield`; the others recombine scored legs.
- **Reordering the rank by data coverage** — double-counts absence and penalizes FMP-gated large
  caps. `confidence` breaks exact ties only.
- **Reverse-DCF as a scored leg** — free parameters, no clean backtest; it ships as a `/deep` line.
- **Estimate dispersion** (Diether, Malloy & Scherbina 2002) — no free per-analyst forecast data.
- **A PyPI release** — the owner does not want one (2026-12-25). Install from a clone. Reopen: an owner
  request.
- **Credit ratings** (2027-01-02) — agencies often move after the price, current ratings are licensed, and many small companies have none.
  The leverage gate, interest coverage and `altman_distress` measure the same danger from filings. Reopen: a free, current source.
  This is a judgement from general knowledge: no source was checked.
- **Fast alerts on economic news** (2027-01-02) — inflation or jobs numbers each 5 to 10 minutes. The price moves before a free feed can
  show the number, and the direction is a guess. `/market` shows the slow numbers. Reopen: a use that is not a fast trade, such as one
  message a day in an extreme market.
- **Keith Gill's ("Roaring Kitty", "DeepF***ingValue") method** (2027-01-02) — public sources show a value investor in unpopular stocks, and one very large
  win, which proves no method. A web search found no written checklist and no reliable source that he uses insider purchases. The
  insider part was tested: `insider-clusters`. The "cheap and unpopular" part is an open idea in `docs/ROADMAP.md`.
- **A going-concern language flag** — could not be validated: 0 of 228 names carried the language.

## Argued by an external review, recorded but not endorsed

The 2026-08-11 review of `/deep`. Long form under each slug in `register-detail.md`.

- **review-split-risk** — "Split risk out of the composite": declined as argument; the evidence
  later agreed (`risk-tilt`).
- **review-upside-to-target** — "Disable `upside_to_target`": open in `docs/ROADMAP.md`; the
  leg-off run is a config change nobody has made.
- **review-label-heuristic** — "Label the composite heuristic": `CLAUDE.md`'s design premise
  covers it. Do not open a work item.
- **review-triaged-feeds** — transcripts, estimate revisions, 13F, news sentiment: triaged in
  `docs/ROADMAP.md`; the recommendation change shipped as a display line.

---

## Index of the dated notes

Newest first. A note marked *design* records intent and a probe at the time of writing; a note
marked *verdict* closes a question.

| Date | Note | Kind |
|---|---|---|
| 2027-01-02 | `2027-01-02-debt-tables.md` — why debt maturity tables did not reach `/deep`, and the repair, with an independent review | verdict |
| 2027-01-02 | `2027-01-02-insider-cluster-verdict.md` — group insider purchases against similar stocks: −0.19% a month after cost, not supported. No insider source for `/ideas` | verdict |
| 2027-01-02 | `2027-01-02-insider-cluster-prereg.md` — do stocks that two or more insiders buy beat similar stocks and SPY over 6 months? SEC Form 4 purchases on the price universe that keeps dead names, one run | pre-registration |
| 2027-01-02 | `2027-01-02-group-as-member.md` — a filer that reports its group as a member of an entity axis (Deutsche Bank) | verdict |
| 2027-01-02 | `2027-01-02-share-class-sums.md` — EPS and diluted shares that were added across share classes | verdict |
| 2027-01-02 | `2027-01-02-net-income-wrong-row.md` — net income before tax or with a turned sign (PPTA, SLSR, REX, TRIN) | verdict |
| 2027-01-02 | `2027-01-02-net-income-missing.md` — net income from a total profit, less the minority part (NVO, BUD, HGTY) | verdict |
| 2027-01-02 | `2027-01-02-stray-columns.md` — an almost empty date column hid whole statements (SAP, SPOT, TSN) | verdict |
| 2027-01-02 | `2027-01-02-statement-currency.md` — statements in another currency were used as dollars (NVO P/E 1.7) | verdict |
| 2027-01-02 | `2027-01-02-interest-income.md` — net interest income read as a cost (GME), and parts for totals (WFC) | verdict |
| 2027-01-02 | `2027-01-02-interest-expense.md` — interest read from a one-time loss on debt (CCK 15 for 398) | verdict |
| 2027-01-02 | `2027-01-02-share-count.md` — share count read from a per-share row (CBU), or in the wrong unit (MCD) | verdict |
| 2027-01-02 | `2027-01-02-bank-revenue-missing.md` — revenue for 37 banks that had none | verdict |
| 2026-12-31 | `2026-12-31-bank-revenue.md` — bank revenue read from one fee row (VLY 124.7 for 2,025.8) | verdict |
| 2026-12-31 | `2026-12-31-cash-rows.md` — cash read from securities or a part (CVX 4 for 6,293) | verdict |
| 2026-12-31 | `2026-12-31-separate-amortization.md` — D&A left out intangible amortization in its own row (ABBV 762 for 8,139) | verdict |
| 2026-12-31 | `2026-12-31-eps-share-classes.md` — diluted EPS added the share classes (V 117.84 for 12.32) | verdict |
| 2026-12-31 | `2026-12-31-total-assets.md` — total assets was a subtotal for 32 banks and funds | verdict |
| 2026-12-31 | `2026-12-31-read-gaps.md` — which missing filing values are parser gaps; 965 companies, two label tests | verdict |
| 2026-12-31 | `2026-12-31-total-debt.md` — total debt read from one row per bucket; checked on 1,127 companies | verdict |
| 2026-12-30 | `2026-12-30-capex-rows.md` — capital spending split over rows, repeated or renamed; checked on 1,085 companies | verdict |
| 2026-12-29 | `2026-12-29-market-page-sources.md` — the research behind the explanations on `/market`. Display text only | evidence |
| 2026-12-29 | `2026-12-29-estimate-first-prereg.md` — does the final `/deep` call change less on identical evidence when the prompt asks for the estimate before the stance? Six names, 4 repeats, stability only. No: rule (a) failed, the old prompt stays | pre-registration + verdict |
| 2026-12-28 | `2026-12-28-idea-feed.md` — sources and rules of the `/ideas` feed | design + evidence |
| 2026-12-25 | `2026-12-25-pit-price-universe-verdict.md` — `risk` and `momentum` on ~6,600 names that include 2,144 later-dead ones, 2017-09 to 2026-10. Both inconclusive; survivors alone understate `risk` | verdict |
| 2026-12-25 | `2026-12-25-value-pe-prereg.md` — should `pe_vs_history` use the EPS of the last 12 months and not of the last fiscal year? Paired rank IC on both universes, one run. No rule passed; the score does not change | pre-registration + verdict |
| 2026-12-25 | `2026-12-25-deep-decision-prereg.md` — does a second `/deep` call that also sees the consensus, the earnings call, the guidance, the industry and the news do better than the screening call? Forward only, paired on the same brief | pre-registration |
| 2026-12-24 | `2026-12-24-deep-price-bar-prereg.md` — the `/deep` growth line compared a perpetual rate with recent growth, so prices looked easy to justify. Replaces it with the growth needed for 10 years, adds a trade plan to a BUY, and fixes the check before release | pre-registration |
| 2026-12-24 | `2026-12-24-pit-price-universe-prereg.md` — do the `risk` and `momentum` sub-scores predict returns on a price universe that keeps dead names? Alpaca bars and archived SEC ticker files, two size groups, three final-loss versions, one run | pre-registration |
| 2026-12-24 | `2026-12-24-alpaca-free-plan.md` — what the free Alpaca plan gives, probed from the production server: full-market daily bars from 2016 that keep delisted names (a free, less biased price universe), option chains with IV for liquid names, option bars that can rebuild a year of 30-day IV. No help for news, FMP quota or call tracking. Ranked build list, no code | evidence + recommendation |
| 2026-12-24 | `2026-12-24-insider-prereg.md` — does the `insider` leg (0.135) earn its weight, and the `heavy_insider_selling` gate its power to remove a name? Finnhub history plus SEC Form 4 data, both universes, one run. The weight stays, unproven; the gate becomes a flag. Also: the live MSPR window was whole calendar years | pre-registration + verdict |
| 2026-12-23 | `2026-12-23-backtest-broken-series.md` — CHRD's bankruptcy relisting (258x in one day) inflated small/mid quantile spreads; forward windows across a ≥ 5x one-day gain now abstain. Also: the composite's free-backtest power limit, and the open measurement list (insider via DERA, survivorship-free universe, sector-neutral IC) | evidence |
| 2026-12-23 | `2026-12-23-sue-source-agreement.md` — the three SUE checks for the enabling PR, made before the evaluation and without returns: the Finnhub sign is right (n=2), Finnhub and Alpha Vantage surprises disagree (same sign 84%), the live anchor is close but not the same | measurement |
| 2026-12-16 | `2026-12-16-value-weight.md` — does `value` earn its 0.22 weight after the Yahoo split fix? Pre-registered `no_value` variant on both universes; kept | pre-registration + verdict |
| 2026-12-16 | `2026-12-16-macro-sensitivity-and-10b51-probes.md` — two `/deep` display-line ideas probed and declined: per-name macro betas (rate beta stable but sector; failed the 2022 test in large caps) and Item 408 10b5-1 plan disclosures (clean data, low value) | verdict |
| 2026-12-15 | `2026-12-15-hidden-forecast-prereg.md` — does a price-blind next-quarter EPS forecast from filing text carry information that consensus lacks? A frozen 42-name panel, consensus frozen 10 days after the release, a per-group rank statistic after a linear first stage, one evaluation in 2029 | pre-registration |
| 2026-12-14 | `2026-12-14-sue-alphavantage-prereg.md` — pass rules for the live SUE leg, rebuilt at past dates from free Alpha Vantage earnings history, fixed before any SUE observation | pre-registration |
| 2026-12-13 | `2026-12-13-deep-call-scorecard-prereg.md` — pass rules for the `/deep` screening call against forward excess returns, fixed before any result. Forward only: a replay of a model stance is contaminated by training data | design |
| 2026-10-21 | `2026-10-21-edgar-ocf-and-stray-fy-column.md` — EDGAR OCF and revenue read a reconciling or component row that shared the edgartools bucket (KO, MO, DIS, VZ, IPAR showed negative FCF); now the raw total tag first (continuing operations for OCF), abstaining when it is incomplete. Also raw net-income fallbacks and a trailing empty FY column trimmed. 84 names: OCF 10 -> 0 mismatches, FCF sign flips 5 -> 0; revenue check is near-circular (RBKB undetected) | evidence |
| 2026-10-20 | `2026-10-20-edgar-concept-404.md` — a filer without the diluted-shares tag (BRK-B and several 20-F/40-F filers) showed as an EDGAR fetch error; SEC's 404 cannot tell absence from a broken URL, so a reference filer decides. Also: coverage matched 402/429 inside CIKs | evidence |
| 2026-10-20 | `2026-10-20-form4-amendments-and-duplicates.md` — EDGAR insider flow counted a trade more than once: Form 4/A amendments summed with their originals (PG, NKE in the current window; NVDA, AMD, CRM, GOOGL, ADBE earlier) and identical rows in separate filings (WMT Walton joint reporters, a re-filed NFLX form). 4/A now skipped, identical rows across filings counted once; skip kept over supersede on DERA-wide evidence | evidence |
| 2026-10-19 | `2026-10-19-form4-other-issuer.md` — EDGAR insider flow counted Form 4s the company filed as owner of another issuer (BRK-B, XOM, BAC, GS, GOOGL); filtered by issuer CIK. The 40-filing window truncation and the same contamination in the filing-events section were both closed the same day: filing-event flags by submissions-index file number, Form 4 read over the full window (cap 200) | evidence |
| 2026-10-16 | `2026-10-16-deep-news-leads-design.md` — recent news in `/deep`: why Finnhub, why display only, and what was tried and rejected (LLM dedupe, embeddings, passing-mention flags, feeding news to the model) | decisions |
| 2026-10-15 | `2026-10-15-moat-weight.md` — does `moat` earn its 0.18 composite weight? A pre-registered `no_moat` variant on both universes; kept | pre-registration + verdict |
| 2026-10-10 | `2026-10-10-sec-filing-index-403.md` — sec.gov denies the short filing-index URL, so every research brief was skipped as "no 10-K"; edgartools 5.33.0 -> 5.61.1 | evidence |
| 2026-10-08 | `2026-10-08-moat-durability-phase1.md` — the ROIC-persistence section of the `/deep` brief: what was built, the evidence that the shared code moved no study number, why fiscal 2025 is the reference year, and what a prompt integration must measure first | design + evidence |
| 2026-10-07 | `2026-10-07-durability-decomposition-prereg.md` — the two durability passes: did profit hold, and are they one finding? Result in the verdict's Addendum 2 | pre-registration |
| 2026-10-04 | `2026-10-04-moat-durability-verdict.md` — is the persistence of a top-quintile ROIC predictable? Two of eleven tests passed (run 2026-10-07) | verdict |
| 2026-10-04 | `2026-10-04-moat-durability-prereg.md` — does a top-quintile ROIC persist, and can that be predicted? (amended four times, 2026-10-05 and 2026-10-07: the sector control; a fifth pass rule; the reproduction gate; the share-stability predictor) | pre-registration |
| 2026-09-25 | `2026-09-25-risk-tilt-disable.md` — risk weight 0.10 -> 0.0 | verdict |
| 2026-08-25 | `2026-08-25-options-line-destination-verdict.md` — 0 of 3 -> 3 of 3 | verdict |
| 2026-08-25 | `2026-08-25-options-line-destination-prereg.md` | pre-registration |
| 2026-08-24 | `2026-08-24-options-surface-design.md` — options surface as a `/deep` line | design + verdict |
| 2026-08-23 | `2026-08-23-icfr-adverse-conclusion-detection.md` — ICFR adverse conclusions + filing forms | verdict |
| 2026-08-22 | `2026-08-22-deep-arithmetic-clause-verification.md` — arithmetic clause 1/4 → 3/3 | verdict |
| 2026-08-22 | `2026-08-22-brief-self-consistency-base-rate.md` — brief self-consistency base rate | verdict |
| 2026-08-21 | `2026-08-21-operating-income-edgar-gap.md` — EDGAR `operating_income` gap | verdict |
| 2026-08-21 | `2026-08-21-inventory-context-line.md` | design |
| 2026-08-20 | `2026-08-20-debt-liquidity-notes-design.md` | design |
| 2026-08-19 | `2026-08-19-deep-prompt-live-verification.md` | measurement |
| 2026-08-18 | `2026-08-18-net-debt-to-ebitda-remeasure.md` | verdict |
| 2026-08-18 | `2026-08-18-deep-prompt-materiality-and-arithmetic.md` | design |
| 2026-08-17 | `2026-08-17-moat-management-evidence-design.md` | design |
| 2026-08-14 | `2026-08-14-tenq-part-ii-in-deep-design.md` | design |
| 2026-08-14 | `2026-08-14-tenq-mda-recovery-kill.md` | verdict |
| 2026-08-13 | `2026-08-13-eightk-text-in-deep-design.md` | design |
| 2026-08-11 | `2026-08-11-scout-retirement.md` — the big one | verdict |
| 2026-08-10 | `2026-08-10-roic-proxy-and-edgar-equity-design.md` | design |
| 2026-08-09 | `2026-08-09-13f-material-adds-design.md` | design |
| 2026-08-07 | `2026-08-07-investability-floor.md` | evidence |
| 2026-08-07 | `2026-08-07-funnel-gate-mismatch.md` | evidence |
| 2026-08-05 | `2026-08-05-discovery-funnel-audit.md`, `2026-08-05-cohort-price-coverage.md` | evidence |
| 2026-08-04 | `2026-08-04-deep-brief-assessment.md` | evidence |
| 2026-08-03 | `2026-08-03-evaluator-rederivation.md` — supersedes older spread claims | verdict |
| 2026-08-02 | `2026-08-02-edgar-companyconcept-fallback.md` | design |
| 2026-07-31 | `2026-07-31-edgar-concept-match.md` | evidence |
| 2026-07-26 | `2026-07-26-funnel-composition-audit.md` — the retraction postmortem | verdict |
| 2026-07-19 | `2026-07-19-13d-a-stake-increase-backfill-verdict.md` | verdict |
| 2026-07-12 | `2026-07-12-accruals-leg-disable.md` | verdict |
| 2026-07-11 | `2026-07-11-buyback-backfill-kill.md` | verdict |
| 2026-07-08 | `2026-07-08-eightk-composition-audit.md` | evidence |
| 2026-06-14 | `2026-06-14-momentum-prize-bound.md` — Stage 0 momentum prize bound: marginal PROCEED on a 28-name subset, not final, plus the rule for the full-basket re-run; `mom_6m` redundant with `rel_strength_6m` | evidence |

`scripts/` holds the reproduction probes; `raw-*/` holds captured payloads.
