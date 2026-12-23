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

# 7. Maintainability review (2026-12-20)

The evidence for each item code is in `docs/design/REFACTOR_REVIEW_2026-12-20.md`.

- **Owner decisions:** A4 (backtest `momentum` axis omits the live residual leg; do not change
  it before the SUE evaluation in §3), A5 (a wider `/deep` signal set can change the screening
  call), C6 (bridge split), R5 (unused config knobs) and S5 (old `Provider` classes).
- **Larger refactors:** H1 (second part only: use `_util.run_with_deadline` in
  `options.fetch_surface`, `earnings_moves.daily_closes` and `expectations._fred`; this changes
  behaviour), H2, H5, H6 (its second point), H8, H9 (its second and third points), C1, C3,
  C5 (its second point), C8, C9, R1, R3, R4, R7, S1 to S3, T10, T11 and T13.
- **Unused cache data (owner decision):** `.cache/sec_xbrl` is not pruned, because an audit can
  need an old month. In `/opt/shortlist/.cache`, `dera`, `famafrench`, `symbology` and
  `sec_ftd` have no new files since July 2026.

**Status:** open. The decisions need the owner. The refactors are not simple
fixes, so the owner must select them. Delete this entry when each item ships or is declined.

---

# 5. Discoverability (2026-10-19)

- **Publish to PyPI** so `uvx shortlist --demo` works without a clone. The name `shortlist`
  returned 404 on PyPI on 2026-10-19; check again before you claim it. `pyproject.toml` already
  has the metadata. Still needed: a trusted-publishing workflow and a README install line.
  `config.yaml` is read from the repo root (`screen.py --config` default), so an installed
  wheel needs a packaged default config first.
- **Add a screenshot** of the Telegram PNG dashboard to the README, and set it as the GitHub
  social preview image (Settings → Social preview; there is no API for it).
- **Submit to awesome-quant** (`wilsonfreitas/awesome-quant`, Python → fundamental analysis).
  Do this after the PyPI release so the entry can show an install command.

**Status:** not started. Each step publishes something outside the repo, so each needs the
owner to approve it.

---

# 2. `/deep`

## 2d. ROIC-persistence section — reference-table refresh

- **A reference-table refresh builder, due before fiscal-2027 10-Ks (about September 2027).**
  After that every name abstains as `reference_out_of_date`. Do not run `probe_durability.py
  fetch` to make one, and do not raise `max_table_gap_years`: `docs/RESEARCH.md` → The ROIC-persistence
  section, and `docs/audits/2026-10-08-moat-durability-phase1.md` → The reference year.

---

# 3. Measurement (backtest + snapshot replay)

Ordering note: this section measures the buy verdict, so it ranks first under the rule at
the top.

## Shipped weight still unvalidated: `insider` (2026-09-25)

- **`insider` (weight 0.135) and the `heavy_insider_selling` gate.** Neither has ever been
  measured. Insider history is not in companyfacts, but SEC publishes it as quarterly Form
  3/4/5 data sets, which `edgar/dera.py` already ingests. Both
  are driven mostly by *sales* (Finnhub MSPR), the side the literature finds uninformative
  (Lakonishok-Lee 2001; Cohen-Malloy-Pomorski 2012 — purchases predict, routine sales do not).
  On the 2026-09-24 store the gate removed **6 of 42** large caps, including NVDA, the top
  composite at 77.4, plus COST, CSCO and QCOM; `insider_sentiment` sat at the 0 clamp for 17
  of 42. The candidate change is weight down and gate → flag, but that is an argument, and the
  register's rule needs evidence first.

**Status:** open, not blocked. Snapshot replay is too short (42 names, about 3 periods against
the 24-period floor), but the DERA route needs no waiting. The flow input (6-month net insider
dollars over market cap) rebuilds directly. The gate reads Finnhub MSPR, which DERA can only
approximate, so a gate test must state that approximation in its pre-registration.
`docs/audits/2026-12-23-backtest-broken-series.md` → What is still open.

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
