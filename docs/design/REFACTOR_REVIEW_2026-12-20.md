# Maintainability review, 2026-12-20

An independent review of the code at commit `4571d20`. The review did not use `TODO.md`.
It proposes work and changes no code. Line references are correct for that commit only.

**Evidence labels.** *Run*: a script or test showed it. *Read*: the code shows it.
**Effort.** S: under 40 lines. M: 40 to 200 lines. L: more than 200 lines.

## Summary

- **The structure is sound.** The main costs are copied HTTP code, a few very long functions,
  and facts that two modules must keep equal by hand.
- **The test suite is not excessive.** It has 42,970 lines, and 3,806 tests pass in 78 seconds.
  About 900 to 1,100 lines (2 to 3%) can go. Four production paths have no offline test.
- **The review found defects.** Part A lists them. Fix them before the refactors.

| First ten items | Why | Effort |
|---|---|---|
| A1, A2 | The contact email goes to a non-SEC host, and an SEC request has no contact email | S |
| A3 | A cache write is not atomic | S |
| A4 | The backtest `momentum` axis is not the production sub-score | S, then a decision |
| T1 to T3 | Important paths have no test | M |
| H1 | Four copies of the deadline thread | M |
| H2 | Four Yahoo chart fetchers | M |
| H4 | Cache files are never deleted, and the disk is small | S to M |
| C1 | `backtest/cli.py:main` has 177 lines | M |
| C2 | Flag rules are in two places | M |
| R1 | `assess.py` has five separate jobs | M |

---

## A. Defects found during the review

**A1. The contact email goes to CBOE.** *Read.* S.
`research/options.py:373` puts `SEC_IDENTITY` in the User-Agent for a CBOE host. The
USAspending and Senate clients avoid this: they send a fixed text. Use a fixed text here too,
then do one live fetch, because the feed can filter on the User-Agent.

**A2. One SEC request breaks two SEC rules.** *Read.* S.
`backtest/xbrl.py:fetch_company_tickers_raw` does not call `sec_throttle()`. The lobbying and
contracts sources call it with a User-Agent that has no contact email
(`data/sources/_common.py:24`). Add the throttle call and send `SEC_IDENTITY` on this request.
The AST guard in `tests/test_edgar_sec_throttle_labels.py` finds a missing label, but not a
missing call. Extend it to modules that contain a `sec.gov` URL.

**A3. The shared JSON cache write is not atomic.** *Read.* S.
`data/diskcache.py:write_json_cache` uses `write_text`. Two processes or threads can leave a
partial file. `_util.atomic_write_text` already exists. Use it here. Also use it in
`data/macro.py:97`, `edgar/symbology.py:110,139`, `edgar/cik_tickers.py:143`,
`backtest/xbrl.py:63,139` and `backtest/prices.py:245`.

**A4. The backtest `momentum` axis is not the production sub-score.** *Run.* S, then a decision.
`scoring.momentum_score` has three legs. Production uses `_momentum_legs`, which also adds
`residual_momentum`, because `momentum.residual` is on. For one synthetic card, production
gives 70.8 and the backtest helper gives 56.2. `docs/BACKTEST.md` calls the axis "the production
`momentum` sub-score". The other four sub-scores agree with the shipped config today.
- First, correct the document.
- Then decide if the axis must change. The SUE pre-registration uses `|corr(sue, momentum)|`,
  so do not change the axis before that test is complete.
- C3 removes the cause.

**A5. `/deep` drops valid reconciliation entries with no message.** *Run.* S, owner decision.
`research/models.py:46` hardcodes nine flag names. `scoring.KNOWN_FLAGS` has 13 more, for example
`altman_distress` and `dilution`. The parser drops an entry that names one of them. The prompt
also asks for a "leverage reconciliation entry", but `leverage` is not a valid signal.
**A fix can change the screening call**, because a kept entry can support a HIGH conviction
(`assess.py:_high_corroborated`). Add a log line for each drop now. Decide on the wider set
separately, under the rules for a change to the buy verdict.

**A6. The `/deep` payload parser accepts bad shapes.** *Run.* S.
A JSON null in `bull_case`, `takeaway` or `moat.summary` prints as "None". A string in
`what_would_change_my_mind` becomes one falsifier for each letter. A number in `risks` raises
`TypeError`, which `assess` does not catch, so the brief is lost with no retry. Use `_text()` and
raise `ValueError` for a value that is not a list. None of 134 stored briefs shows the text symptoms.

**A7. The transcript summary ignores the phase deadline.** *Read.* S.
`research/__init__.py:115` runs the transcript step before `report.write`. The step does not
receive `deadline`. If `assess` uses most of its retries, the transcript step can make a finished
brief late. Pass `deadline`, and skip the step when too little time is left.

**A8. `research.eightk: false` does not turn the feature off.** *Run.* S.
The code reads `false` as an absent block, and the absent block is on (`eightk.py:56`,
`controls.py:70`). `research.eightk: true` raises `TypeError`. S2 fixes both.

**A9. A personal email is a default value in the code.** *Read.* S.
`edgar/dera.py:27` hardcodes it in a public repository. Make `identity` a required argument.

---

## H. HTTP client layer

The harness base class (`_KeyedHttpSource`), the SQLite cache and the shared SEC throttle are
good. The problem is the code that does not use them.

**H1. Use one wall-clock deadline helper.** *Read.* M, low risk.
Four modules contain the same daemon thread, result box, `join` and re-raise:
`alphavantage.py:223`, `research/news.py:334`, `research/durability.py:309` and
`research/peers.py:501`. Put one helper in `_util.py`:

```python
def run_with_deadline(work: Callable[[threading.Event], T], deadline_s: float, *, name: str) -> T:
    """Run `work` in a daemon thread. Raise its exception, or TimeoutError past
    `deadline_s` after it sets the stop event."""
```

Keep status codes, redaction, retries and the SEC throttle in each caller, because they differ.
Then use the helper for three fetches that have only a per-read timeout: `options.fetch_surface`,
`earnings_moves.daily_closes` and `expectations._fred`.

**H2. Use one Yahoo chart module.** *Read.* M, medium risk.
Four places fetch the same endpoint: `data/sources/yahoo.py`, `backtest/prices.py`,
`forecast/prices.py` and `research/earnings_moves.py`. Each has its own parser. Three places define
the URL. Two copies of the 404 rule exist, and two fetchers have no 404 rule.
`earnings_moves.py` shares a cache file with `yahoo.py`, and only a comment keeps their parameters equal.
- Create `data/yahoo_chart.py` with the URL, User-Agent, named parameter sets, the 404 rule, the
  cache path and the timestamp parser.
- **Keep the close series separate.** Some callers need `adjclose`, and others need `quote.close`.
  Make each caller name the series.
- Keep the cache file names, or the first run fetches all data again.

**H3. Use one loader for `company_tickers.json`.** *Read.* M.
`edgar/cik_tickers.py` and `backtest/xbrl.py` both download and cache this file. The first has
retry, throttle and a stale fallback. The second has none of them. The lobbying, contracts and
backtest caches each keep their own copy. Keep the first loader and give it the name index too.
This also removes an import from `data/` to `backtest/` (S1).

**H4. Delete old cache files.** *Run.* S to M.
Only `http.sqlite` removes old rows. `/opt/shortlist/.cache` holds 2.6 GB. It has 3,914 Yahoo
files older than two days (692 MB), and `sec_xbrl` is 944 MB. The development checkout holds
another 2.6 GB. Normal runs never read a dated Yahoo file after its day.
- Add one prune function with a maximum age for each directory. Run it from the accumulate timer.
- Before you prune `sec_xbrl`, confirm that no audit needs the old months to repeat a result.

**H5. Put cache paths in one place.** *Run.* S.
About 25 string literals name a `.cache/` directory. Most are relative to the current directory,
so a run from another folder starts an empty cache. Add `cache_dir(name)` with one root. H4 needs
this list of directories.

**H6. Make retry rules the same.** *Read.* S to M.
- `_KeyedHttpSource._get` retries 429 and 5xx for FMP, but not a connection error or a timeout.
  Finnhub has no retry. Add one retry for `httpx.TransportError`.
- The choice "retry this status, wait this long" is written again in `base.py`, `bot/notify.py`,
  `lobbying.py`, `efts.py`, `symbology.py` and `cik_tickers.py`. Share only a pure function that
  returns the wait time or `None`. Do not share the loops: the lobbying 429 rule differs on purpose.

**H7. Send API keys in headers.** *Read.* S.
Finnhub accepts `X-Finnhub-Token`, and `research/expectations.py` already uses it. The harness puts
the key in the URL, so each error text needs redaction. Cache keys do not change, because
`cache_key` removes secrets. Check if FMP also accepts a header. Keep `redact_secrets`.

**H8. Give each harness source a deadline.** *Read.* S.
Only the two name-index sources have a total time limit. Other sources have per-read timeouts. Add
`asyncio.timeout` in `collector.safe_fetch`. `EdgarSource` uses threads, and a timeout does not stop
a thread, so exclude it or document the limit.

**H9. Small items.**
- `requests` is a dependency, but no source file, test or audit script imports it. The `fred` extra installs
  `fredapi`, which nothing imports. Remove both. *Run.*
- `edgar/dera.py` is the only `urllib` user. Use `httpx` streaming to a file, because the current
  code reads a large ZIP into memory. *Read.*
- `data/macro.py` and `research/expectations.py:253` both call the FRED observations API. Share one
  function. *Read.*

---

## C. Core and scoring

**C1. Split `backtest/cli.py:main`.** *Read.* M. 177 lines. Do T3 first.
Use four steps: `_validate(args)`, `_load_inputs(args)`, `_build_source(args, ...)` and `_emit(report)`.
The function reports errors in two ways (`ap.error` and `print` with `return 2`). Use one `UsageError`
that `main` catches. Keep the order of the checks, because the messages depend on it.

**C2. Put all flag rules in one place.** *Read.* M, low risk.
`check_flags` emits most flags. `score()` emits `value_trap`, `falling_knife`, `altman_distress`,
`beneish_manipulation` and `risk_off_regime` itself. Use one small function for each flag and one ordered
table. `score()` then only combines sub-scores, gates and flags. The freshness and "rising" checks for
short interest, social and news can share one helper.
Keep the flag order. Add each new emitter to `_EMITTERS` in `tests/test_scoring_names.py`, or the scan
can miss it.

**C3. Define each sub-score one time.** *Read.* M.
`quality_score`, `moat_score`, `growth_score`, `momentum_score` and `_value_components` repeat the legs
of `_quality_legs` and its siblings. A4 is the result. Build the backtest helpers from the same leg
lists. Pass the config explicitly, so that an optional leg is a visible choice. Until A4 is decided,
keep the three-leg momentum axis under an exact name.

**C4. Replace the one-line axis functions with a table.** *Read.* S.
`scoring.py` has 12 wrappers around `_band_axis`. `backtest/signals.py:45` calls them by a name that it
builds with `getattr`, so a search shows no caller. Use a dictionary from axis name to function, in
`backtest/`. Keep the band-direction notes.

**C5. Group the fields of `StockMetrics`.** *Run.* L, medium risk.
The class has 120 flat fields. The contracts, lobbying, news, earnings and social groups are copies of
objects that already exist on `TickerSnapshot`.
- Nine fields have no reader outside the model and the bridge: `social_rank`,
  `gov_contract_award_count`, `gov_contract_data_age_days`, `lobbying_prior_ttm_usd`,
  `lobbying_filing_count`, `lobbying_data_age_days`, `news_count_prior_7d`, `news_count_30d` and
  `earnings_beat_rate`. Remove them first (S).
- Then move contracts and lobbying to nested objects. Each has only one reader module, so these two
  are the cheapest. Stop there unless the result is clearly better.
- `WsbMention.rising` and `mention_delta_pct` repeat a bridge calculation, and no production code reads
  them. Remove them.

**C6. Split `bridge.snapshot_to_metrics` by section.** *Run.* M, owner decision.
It has 278 lines. PR #145 rejected this split because the order of the steps matters. The register
permits a new look with a reason and a measurement plan.
- **Reason:** the steps are already separate blocks. One function for each block, in the same order on
  the same object, keeps every dependency.
- **Plan:** replay all 7,228 stored snapshots before and after, and compare every field. A sample of 60
  took 0.4 seconds. No test patches a private name in the bridge.
- **Extra value:** the statements block holds P/E, leverage and ROIC fallbacks, which need names.

**C7. Split `_normalize_fmp`.** *Read.* S, after T1.
It has 122 lines for five unrelated sections. Use one function for each section.

**C8. Remove duplicate statistics code.** *Run.* S.
`backtest/_ols.py:ols` and `forecast/score.py:ols` agreed within 4e-16 on 300 random cases.
`metrics.rank` and `score.ranks` gave identical results. Move one copy of each to a shared module. Keep
the two failure rules (raise or `None`) with a thin wrapper.
**Caution:** the hidden forecast test is pre-registered. Change its scoring code only with an
exact-output test, or wait until the test ends.

**C9. Share the 13D header parser.** *Read.* M, low priority.
`edgar/index.py` and `backtest/edgar_history.py` contain four copies of the same header parse. One
`parse_13d_header(filing)` can serve all four. These clients have no production caller and stay on
purpose, so do this only with other work there.

---

## R. Research (`/deep`) and bot

**Cache note.** The brief cache key hashes the source text of 22 modules. An edit to one of them
regenerates that day's briefs, even when the prompt bytes are the same. Put these items in few deploys.

**R1. Split `research/assess.py` (993 lines).** *Read.* M, medium risk.

| New module | Content |
|---|---|
| `payload.py` | `_salvage_json`, `_parse_payload` |
| `grounding.py` | `_norm`, `_segments`, `_locate`, `_verify_grounding` |
| `prompt_text.py` | `SYSTEM_PROMPT` and its additions |
| `prompt.py` | `_build_user_prompt`, `_quant_context`, formatters |
| `guards.py` | `apply_guards` and its helpers |

Move `payload` and `grounding` first, because the industry, transcript and forecast code imports those
private names. Obey three rules:
- Add each new module to `cachekey._PROMPT_MODULES`.
- `cachekey.py` imports two private functions from `assess` inside `except Exception: return ""`. A
  missed rename silently removes text from the key.
- Save the prompt for one fixture before the move, and compare the bytes after it.

**R2. Use one list for the six context lines.** *Read.* S.
`assess._quant_context` and `cachekey._aux_lines` contain the same six pairs in the same order. A line
added to only one gives a wrong cache key. Use one tuple. `_quant_context` then needs three parameters,
not nine.

**R3. Add a table for the render side of sections.** *Read.* M.
A new section changes about nine places. Consensus, transcript, peers and industry already share
`from_record`, `markdown_lines` and `text_lines`. A table of these four removes about 40 lines from
`report.py`, `viewmodel.py` and `sections.py`. **Do not build a fetch interface:** the fetch steps differ
too much.

**R4. Share wording between markdown and Telegram.** *Read.* S.
The override reason, "but watch" rule, evidence counts and finding status exist two times, and two have
already changed apart. For example, a risk with no quote is "unquoted" in markdown and "unverified" in
Telegram. Share the rules and strings. Keep the layouts separate.

**R5. Connect or delete two config knobs.** *Read.* S.
`research.screening_call.labels` and `disclaimer` change only the markdown brief. The Telegram report
ignores them. Delete them unless you use them.

**R6. Move `log_abstain` to a leaf module.** *Read.* S.
This small print helper in `filings.py` causes function-level imports in about eight modules.

**R7. Keep news as one object.** *Read.* M.
`NewsSection` is unpacked into five fields on the assessment and again on the view model. Keep one
object, and let `from_record` read the old flat keys.

---

## S. Shared structure

**S1. Correct the import direction.** *Read.* M.
Production code imports from measurement code: `data/sources/_common.py` from `backtest.xbrl`, and
`forecast/` from `backtest.prices` and `backtest.earnings_history`. `forecast/` also imports private
names from `research/assess.py` and `research/filings.py`. H2, H3 and R1 move most of this code. Then add
an AST test that permits only the correct directions.

**S2. Use one config block reader.** *Run.* S to M.
Nine `config_block` functions merge defaults, with different rules for `true`, `false` and an absent
block. Add `merged_block(config, path, defaults)` to `config.py`. Define the three cases one time.

**S3. Use one startup function.** *Read.* S.
`screen.py` and `bot/telegram.py` repeat the steps for env, config and cache. `screen.py:186` and
`backtest/prize_bound.py:214` repeat the default source list.

**S4. Join the two fiscal-year windows.** *Read.* S.
`stats.py` says that its 350 to 380 day window is the single source. `_edgar_facts.py` defines it again
as `_ANNUAL_MIN_DAYS` and `_ANNUAL_MAX_DAYS`.

**S5. Remove the old `Provider` abstraction.** *Read.* S, owner decision.
`providers/__init__.py:build_providers` and `providers/base.py` serve only one mock. Some tests use
`MockProvider`. Keep the sample data as a plain function and remove the registry, the base class and
`StockMetrics.sources`. This is an old abstraction, not an unused client.

---

## T. Tests

### Add these first

**T1. Test the FMP field mapping.** *Run.* About +50 lines.
No test contains an FMP statement payload. The profile, statements and price mappings never run offline,
and neither does `_match`, which joins cash flow and balance rows to income rows. Use a multi-year
payload with one missing cash-flow year.

**T2. Test the nightly forecast command.** *Run.* About +60 lines.
`_run`, `_release_text`, `_settle` and `_inputs` in `forecast/cli.py` have no coverage.

**T3. Test the backtest `--fit` and XBRL commands.** *Run.* About +60 lines.
`_load_companyfacts`, `_write_csv` and `_run_fit` have no coverage. C1 needs this.

**T4. Make patches fail on a renamed function.** *Run.* S.
Twenty-two patches of private names use `raising=False`. After a rename, the patch does nothing and the
test can call the network. Remove the argument.

**T5. Replace tests that read source text.** *Read.* S, before R1.
`research/test_news_wiring.py:78`, `research/test_durability_section.py:638` and
`research/test_assess.py:479` search the text of `assess.py`. After a split they can pass and check
nothing. Copy the pattern in `research/test_peers_wiring.py:88`.

### Then remove or merge

| Item | Change | Lines saved |
|---|---|---|
| T6 | Replace default-value tests with one generic test. Delete `test_govcontract_metrics_fields.py`, `test_lobbying_metrics_fields.py`, `test_models_gate_fields.py`, `test_sic_field.py` and `test_edgar_provider.py` | ~150 |
| T7 | Delete subset duplicates: `test_net_debt_axis.py`; three tests in `test_screening_call_viewmodel.py`; `test_coverage_429.py:5`; `test_govcontract_match.py:4,10,14`. Move the one test in `test_screening_call_disabled.py` | ~150 |
| T8 | Replace 11 "does not move coverage" tests with one exact list of signal fields | ~70 |
| T9 | Merge the "does not change the score" tests into the table at `test_scoring.py:488` | ~55 |
| T10 | Add `tests/factories.py` for `ScoreCard`, `FilingBundle`, `QualitativeAssessment`, `LeaderVM` and `ReportVM` (15 to 21 copies of each) | 300 to 400 |
| T11 | Add one fixture for the shipped config. 18 of 52 loads fail outside the repository root | 60 to 100 |
| T12 | Parametrize `test_edgar_calendar.py`, `test_fmp_retry.py`, `test_macro.py` and the CLI argument tests | ~120 |
| T13 | Merge small files for one module. 59 files have fewer than 40 lines. Do this after T10 | ~80 |

Savings are estimates. In T7, add the net-cash clamp case (below zero gives 100) to the surviving table,
because that value is special for leverage.

### Keep these

Keep the gate and flag scans, deploy unit tests, cache-key tests, GAAP tag tests, shipped-config pins and
`test_durability_equivalence.py`. The last one takes about 28 of the 78 seconds, but it protects a
published result. Mark it `slow` only if CI still runs it.

---

## Considered and rejected

- **One generic HTTP client for all modules.** Status rules, streaming, budgets and caches differ. H1,
  H2 and H6 share only the equal parts.
- **One money or percent formatter.** Nine money formatters give different signs and units. A merge
  changes prompt bytes. Only `inventory._money` and `gov_contracts._money_b` are identical.
- **Merge `_edgar_facts` and `_xbrl_facts`.** They read different inputs, and PR #145 rejected the splits.
- **Merge the lobbying and contracts page loops.** PR #145 rejected it, and the retry and window rules
  still differ.
- **Move all imports to the top of each file.** `httpx` takes about 80 ms to load, and the screen module
  avoids it. `edgar` is optional.
- **Split `sections.py`, `_edgar_facts.py` or `test_scoring.py` because of size.** Each one has one job and
  clear sections.
- **Remove EDGAR clients with no caller.** The owner keeps them on purpose.

## Suggested order

1. **Defects:** A1, A2, A3, A7, A8 and A9, and the log line in A5.
2. **Safety tests:** T1 to T5.
3. **HTTP:** H5, H4, H1, H3, H2, then H6 to H9.
4. **Core:** C2, C3, C4, C1, C7, then the small part of C5.
5. **Research, in one or two deploys:** A6, R2, R6, S2, R1, then R3 to R5 and R7.
6. **Test cleanup:** T6 to T13. Do this in parallel with any step.
7. **Guard:** S1, after the moves.

**Owner decisions:** A4 (backtest axis), A5 (wider signal set), C6 (bridge split), R5 (config knobs) and
S5 (old providers).
