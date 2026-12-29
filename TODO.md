# TODO — open follow-ups

**A working set of open work, not a session journal** — when an entry's work ships, delete it
rather than marking it done. The durable record is the code and its docstrings (behaviour +
landmines), `CLAUDE.md` (policy + where the authority lives), `docs/audits/` (evidence) and git
history; a resolved entry left here is pure cost. This file reached 2,133 lines by 2026-08-08
because nobody owned removing anything. **The goal is to empty it and delete it.**

Nothing settled lives here any more. Closed verdicts, and the positions this repo has
considered and declined, are in **`docs/audits/README.md`** — read that before opening a work
item, so a closed question is not reopened from scratch.

Section numbers are stable anchors: `src/`, `tests/` and `config.yaml` cite them (`TODO.md
§2a`), so a retired section leaves a GAP rather than renumbering the rest.

Ideas that are not yet work items live in `docs/ROADMAP.md`.

> **HOW TO PRIORITISE ANYTHING BELOW.** Follow `CLAUDE.md` → Design premise. Work that
> measures the buy verdict ranks first. Next is work that makes a *supplied* name easier to
> judge. A display line or flag still needs no edge. Never tune on interim results.
>
> **Discovery is the user's own research**, feeding `/screen` and `/deep`.

---

# 11. One month of Sharadar data (2026-12-26)

Buy one month of the Sharadar Bundle with full history, and run a fixed set of tests. It is the
cheapest source found that has fundamentals and prices for dead names. Prices, read on 2026-12-26 at
<https://sharadar.com/subscribe>: $69 for one month, or $499 for a year. Check them again on the day.

**Why.** No free-backtest composite cell in `docs/audits/2026-12-23-backtest-broken-series.md` reaches
t = 2, on two lists of survivors. Sharadar lists about 18,000 companies from 1998, 12,000 of them
delisted, with figures as first reported and dated by filing.

- **Power.** With the h = 1 IC and noise in that note, 300 months and 1,000 or more names give t ≈ 1.9. This is an
  estimate. An inconclusive result is likely, and a result near zero is also useful.
- **Clean period.** The fundamental tests rebuild from XBRL, so they have not used the years before about 2009.
  The Alpaca test has not used prices before 2016, which is the reopen condition of `risk-tilt` and `momentum-pit`.

**Tests, in order.** Keep the list short, because each added test adds a lucky pass.

1. The composite: rank IC, and how often the top names beat SPY over 6 months.
2. Each sub-score, and the weights that are not proven (`risk`, `moat`, `momentum`).
3. Sector-relative scoring against the absolute bands.
4. Insider purchases only (Sharadar has insider trades from 2008). SEC data can test this free for survivors.
5. The gates: do the names that they remove do worse?
6. Free cash flow yield after stock-based compensation against the plain yield (paired rank IC). Do not test it on
   lists of survivors: they leave out failed companies that paid heavily in stock.

**Before you pay:**

- Pre-register the tests, the pass rules and the clean period.
- Build a loader against the free sample: 30 Dow companies, 5 years, key `test-api-key`. The sample has no
  prices for dead names, so test the exit rules with the Alpaca universe (`backtest/pit_universe.py`).
- Select a machine. This server has 1.9 GB of RAM. Do not load the 13F and fund tables.

**License traps** (<https://sharadar.com/terms>):

- After a monthly plan ends, delete all the data within 30 days, backups included. Results and scores can
  stay. The annual plan, or 12 paid months, lets you keep the data.
- Never commit the data. This repository is public.
- A hosted AI service can receive limited excerpts only. An agent can write the code and read
  summary results, but must not print a full table or the full history of a security.

**Not covered.** The Bundle lists no analyst estimates or price targets, so `peg` and `upside_to_target`
stay unmeasured. It cannot test `/deep` calls, which need a forward test.

**Status:** not started, no date. The owner decides when to pay.

---

# 10. Capital spending rows that are still not read (2026-12-25)

- **Split capital spending.** `_edgar_facts.py:_row_capex` reads one row. Churchill Downs (CHDN) and
  Choice Hotels (CHH) report two, so their FCF is too high. NextEra (NEE) and Ramaco (METC) use
  their own tags, so they have no FCF. A rule that adds rows can count a subtotal twice.
- **Backtest extractor.** `_xbrl_facts.py:CAPEX` does not list `PaymentsForCapitalImprovements`. If you
  add it, use the same guard: for real estate companies the tag is only a part of the spending.

**Status:** open. The first item needs a rule tested on real filings. The second changes the
backtest panel, so it needs a new measurement of the affected legs.

---

# 9. Server and dependency decisions (2026-12-28)

- **Snapshot backup.** `/opt/shortlist/state/snapshots` exists only on the production server. It is 827 MB
  and grows about 110 MB a month, too large for the `vps-backups` repo. Suggested: object storage, an
  alert when a backup fails, and a restore test. **Deferred by the owner on 2026-12-29:** do not propose it
  again unless the owner asks or the data is at risk.
- **edgartools 6.** `pyproject.toml` holds it at `<6`. Before you raise the limit, run the live test in
  `HARNESS.md` → EDGAR source, and compare real filings with SEC companyfacts:
  `docs/audits/scripts/probe_edgar_statements_vs_companyfacts.py`. The offline fixtures passed in two
  earlier updates that broke production values.

**Status:** the backup is deferred. edgartools 6 is open.

---

# 12. Daily economic and market numbers (2026-12-29)

**Where this stands.** The goal is a fuller `/deep` analysis that includes the wider economy. `shortlist-world` collects 12
numbers each day (#375), and alerts report a source that changes its format (#376). `/market` shows them. If the owner does
not use it, remove the page and the job. An independent review said to keep them apart from the single-stock call, because
they explain a business better than they predict a price. The review also found faults in the value estimate, now corrected:
loss years (#377), and a safety gap for a buy (#378, `docs/audits/2026-12-25-deep-decision-prereg.md` → Amendments).

**Check first in the next session,** then delete this list:

- The snapshot run of 2026-12-29 at 21:30 UTC worked. It was the first run after two restarts of the server that day.
- The first automatic `shortlist-world` run, 2026-12-29 at 22:35 UTC, worked: the logs, `shortlist-world status` and the source
  alerts. The numbers saved before it came from a run by hand.
- `/opt/shortlist` has the newest `main`, and `/market` answers in the private chat.
- About the end of January 2027: ask the owner if they use `/market`.

In this order:

1. **Alerts for a changed source: two gaps.** Some `/deep` text sources and the idea feed have no check yet. "Broken" means
   that the other side changed and the code needs an update: the address is gone, the format changed, or data that always
   exists is empty. A quiet news day or a short outage does not count.
   - **Design:** one test of each source a day, after the snapshot, as more rows of `PROBES` in `data/source_check.py`. It asks for
     something that must exist, and reports through `source_health`. Each test must use the same reader as the real command.
   - **To add:** Finnhub news, peers and results calendar; SEC filing text (the main sections of a 10-K); FRED; Wikipedia and
     Wikidata; Alpaca prices.
   - **Not in live runs:** there an empty answer can be normal, and the alert comes only after a report has a gap. Add a live
     check for one source only if a real failure gets past its daily test. Alpha Vantage keeps its live check (request limit).

   Status: design discussed with the owner on 2026-12-29, who chose not to build it yet. Ask before you start.
2. **Oil arithmetic in the value estimate.** Only for a stock whose filing gives an oil sensitivity in numbers (CVX: 1 of 37
   briefs). At least, the report can say that the value depends on the oil price. Status: not approved; needs a dated
   amendment to the decision pre-registration.
3. **The FRED day cache** (`data/macro.py`). One section of the FRED terms forbids storing the data, another permits a personal
   copy. Move to the original publishers, as `world/` does, or ask the St. Louis Fed. Status: waits for the owner.

**Not now:** a weekly summary by the model, more numbers, more industries, and our own study of industry effects. Look at them
again only if the market page is used.
**Rejected by the owner:** scheduled `/deep` runs (usage limits), and a line for a stock that the user already owns or wants to sell.

# 5. Discoverability (2026-10-19)

- **Add a screenshot** of the Telegram PNG dashboard to the README, and set it as the GitHub
  social preview image (Settings → Social preview; there is no API for it).
- **Submit to awesome-quant** (`wilsonfreitas/awesome-quant`, Python → fundamental analysis).

**Status:** not started. Each step publishes something outside the repo, so each needs the
owner to approve it.

---

# 2. `/deep`

## 2d. ROIC-persistence section — reference-table refresh

- **A reference-table refresh builder, due before fiscal-2027 10-Ks (about September 2027).**
  After that every name abstains as `reference_out_of_date`. Do not run `probe_durability.py
  fetch` to make one, and do not raise `max_table_gap_years`: `docs/RESEARCH.md` → The ROIC-persistence
  section, and `docs/audits/2026-10-08-moat-durability-phase1.md` → The reference year.

## 2e. Commitments that are not on the balance sheet — measure first

- **How often does a brief miss a large lease or purchase commitment?** Check about 10 names. Build a note family in
  `research/notes.py` only if at least 3 briefs miss a commitment above one year of operating cash flow, and the note
  text has it. The briefs of GOOGL, META, MSFT and CMG already gave theirs. XBRL has no usable tag for leases that
  have not started, so the source is note text.

## 2f. The growth guess behind each value — measure first

- **Are the decision's base growth guesses too high?** Each value depends mostly on this one number. In the test of
  2026-12-29, another prompt raised it for MELI and turned a HOLD into a BUY
  (`docs/audits/2026-12-29-estimate-first-prereg.md`). First compare the saved guesses with how fast similar companies grew.
  Then the report can show how rare the assumed growth is, as a display line that does not change the call. The present table
  (`growth_base_rates.json`) holds one-year revenue growth of survivors, not 10-year FCF growth.
  The same section can put the growth that the price needs beside the company's own past growth.

**Status:** parked by the owner on 2026-12-29.

---

# 3. Measurement (backtest + snapshot replay)

Ordering note: this section measures the buy verdict, so it ranks first under the rule at
the top.

## Waiting on calendar time

- **SUE** no longer waits on snapshots: `shortlist-backtest --source sue` rebuilds it from
  Alpha Vantage earnings history. The accumulate timer fetches 10 histories a day (233
  tickers, both universes, about 24 days). Evaluate **once**, when the JSON shows
  `sue_coverage.evaluable` for both universes, with the pinned commands and pass rules in
  `docs/audits/2026-12-14-sue-alphavantage-prereg.md`.
  - **Pass:** a separate PR may enable `momentum.sue`. Its three checks were made on
    2026-12-23 (`docs/audits/2026-12-23-sue-source-agreement.md`). The Finnhub sign is right,
    but Finnhub and Alpha Vantage disagree, and the live anchor does not give the same scores.
    So that PR must make the live leg read the Alpha Vantage cache, with its report dates, and
    not Finnhub.
  - **Fail or inconclusive:** the leg stays OFF; record the verdict in `docs/audits/README.md`
    and delete this item. Do not re-run with other parameters.

  **Status:** waiting on the earnings-history fill. Check progress with
  `ls ~/.cache/shortlist/av_earnings | wc -l`. The first fill ran 2026-12-15 at 21:30 UTC. If
  the count is still 0 after that, read `journalctl -u shortlist-accumulate.service` for the
  `av-earnings` summary line and find out why.

- **Hidden EPS forecast panel.** Pre-registered in
  `docs/audits/2026-12-15-hidden-forecast-prereg.md`. Evaluate **once** with
  `shortlist-forecast score --final`: the first day after 2029-04-30 with nothing pending, or on
  2029-07-31. Commit the `final.json` it writes under `docs/audits/` and record the verdict.
  - **Pass:** a separate, approved PR may show the forecast in `/deep`.
  - **Anything else:** delete the `forecast` package and its unit.
  - The stored 30-day revision counts can be from an older month. Do not use them as a signal.

  **Status:** running nightly since 2026-12-15. Records are backed up nightly to the private
  `vps-backups` repo. Interim `score` output is not evidence.

---

# 4. Data layer

## FMP quota is over-subscribed — a config-or-money decision, not a build

Accumulate (42 tickers) alone runs ~550 calls/day against a 250/day free limit, which is why
**23 of 60 store dates have ZERO fmp-won statements** (re-measured 2026-08-21 over 2,146
snapshots; FMP wins only 672 of them). This is the **sole** driver of the EDGAR-only
`operating_income` gap — 100% of fmp-won snapshots carry it against 62.8% of EDGAR-only ones,
and no EDGAR-side change can close more than 12% of that
(`docs/audits/2026-08-21-operating-income-edgar-gap.md`). EDGAR supplies ~100% of production
statements. Options: drop `--max-tickers` to ~18; remove `fmp` from the accumulate chain
(the store then loses `gross_profit`, which only FMP supplies); or paid **Starter**
(~$14–20/mo).

The free window is **not calendar-UTC-day aligned** (measured 2026-07-31: still "Limit Reach"
42 min after UTC midnight, drained by our own 21:30 accumulate timer). Retry probes in the
**mid-day UTC window**.

---

# 6. Flag threshold checks (recurring)

Run `uv run python docs/audits/scripts/flag_firing_rates.py` (offline; it reads the snapshot
store). A flag that fires on almost every name, or on none, needs a look. Before you retune a
threshold, check that a 0% is not a data gap (the source never populated the input). After each
check, move the date forward. Do not delete this section.

- **Every 6 months — next 2027-05.** Market-regime thresholds: `social_hype.min_mentions`,
  `news_spike.min_count_7d`, `crowded_short`, `risk_off_regime` leverage limits. Retail
  attention, news volume, short interest and rates drift. `risk_off_regime` needs the macro
  overlay, so the script always shows it at 0.
- **Once a year, after the 10-K season — next 2027-04.** Published model cutoffs:
  `altman_distress.max_z` and `beneish_manipulation.min_m`. Do not tune these to a firing
  rate; a changed cutoff is no longer the published model. If more than 30% of covered names
  fire, find the cause (extraction or sector mix) first.
- **No calendar.** Revisit `value_trap` and `falling_knife` score bars when the scoring weights
  or normalization change. Revisit `dilution`, `insider_cluster_buy` and staleness guards only
  when their data source changes.
