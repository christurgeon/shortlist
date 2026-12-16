# CLAUDE.md

Orientation for Claude Code in this repo: **what exists, and where the authority for it
lives.** Deliberately short. Detail belongs next to the code it constrains — a module
docstring or `docs/` page can be reviewed in the same diff as the change it governs, which
is why the gotchas that used to be inlined here are pointers now.

The same split applies inside a module: a comment carries constraints and traps, git
carries what changed and why. The existing comment density is historical, not a target —
see **Comments** below.

**Before changing a feature, read its authority file.** If this file and an authority file
disagree, the authority file wins and this one is stale — fix it.

## What this is

A quantitative stock screen for names the user supplies: pull fundamentals, score quality /
moat / growth / value / momentum / insider / risk, and rank them.
`/deep` adds a buy/hold/avoid screening call per name. Config-driven
via `config.yaml` (thresholds, weights, gates) — tuning should never need a code change.

## Design premise — read before adding a signal

The user supplies candidate names. For each name, shortlist answers two questions. **Is the
business sound? Is the stock a buy at this price?** The second answer is a forecast. The goal
is that it predicts forward returns, and we measure whether it does.

- **Two verdicts, two standards.** Business quality, in `/deep` prose and display lines, is a
  judgement on the filings. It must be accurate and grounded, but it needs no measured edge.
  The buy verdict is a forecast: the composite and every sub-score that feeds it, plus the
  `/deep` screening call. It earns trust only from forward returns under pre-registered rules.
  `shortlist-backtest` measures the composite and `shortlist-calls` measures the screening call.
- **Priority.** Work that measures the buy verdict ranks first. Next is work that makes a
  supplied name easier to judge. A change to the buy verdict needs a pre-registered
  cross-universe test. **Do not tune the prompt, the guards or the weights on interim
  `shortlist-calls` output or on EXPLORATORY results.** A higher in-sample number is not an
  improvement.
- **Validation is hard at this scale.** We validate on ~80–238 free-tier,
  survivorship-biased, currently-listed names, not CRSP/Compustat. Most factor legs are
  indistinguishable from noise here. A single-universe `t≈2` is usually noise: buyback,
  leverage tilt and accruals all failed to replicate. **New scoring legs and gates need
  reproducible cross-universe rank IC.** Rank IC measures relative order, not an absolute buy.
- **Data: free first.** New data is in scope when it makes a test possible. Paid data only per
  `docs/ROADMAP.md` → Paid sources to consider later.
- **The screening call can only be tested forward.** The LLM's training data includes later
  prices, so a historical replay of a `/deep` call is contaminated. Do not use one as evidence.
- **"Screening triage" disclaimers stay.** They appear in the `/deep` prompt, the brief and the
  glossary. The prompt text is in the cache key, so an edit regenerates every brief.
- **Discovery is the user's own research** (`/prospect`, then `/screen` and `/deep`). The
  automated event-driven originators (13D/13F/insider/buyback/8-K) are retired: every one
  that was measured failed (`docs/audits/2026-08-11-scout-retirement.md`). Do not rebuild
  one without new evidence.
- **Measure first, kill on evidence, commit the evidence.** Every enabled signal that moves
  live scores needs a reproducible verdict under the tracked `docs/audits/` tree — **not**
  the gitignored `docs/superpowers/specs/` (two enablement artifacts already evaporated
  from there). Disabling a leg that can't earn its slot is a win, not a regression.
- **A committed guard outranks your reading of the numbers.** When a pre-registered floor, a
  test or a documented rule disagrees with a story built from the data, the guard wins until
  you can state precisely why it's wrong (2026-07-26 postmortem: four conclusions were
  retracted because a floor everyone assumed was wrong turned out to be correct).

## Dev workflow (uv)

```bash
uv sync                      # core + dev deps; uv.lock pins everything
uv sync --extra edgar        # add the SEC EDGAR source (also: --extra bot, --extra fred)
uv run ruff check src tests  # lint gate — exactly what CI runs
uv run pytest                # full suite
uv run pytest tests/test_scoring.py::test_norm_endpoints_midpoint_and_clamp
uv run shortlist --demo      # offline, no keys
SEC_IDENTITY=you@example.com uv run pytest -m live   # real API calls, skipped by default
```

`pip install -e .` still works as a fallback.

## Architecture in one pass

```
data/sources/*  →  merge_snapshots  →  TickerSnapshot  →  bridge  →  StockMetrics
                                                                        ↓
                                     ScoreCard  ←  scoring.score()  ←───┘
```

The async `httpx` **harness** (`shortlist.data.*`) is the sole production data layer.
`Source`s live in the **`data/sources/` package**; the `_REGISTRY` in its `__init__.py` is
the authoritative list and is what `--provider` / `config.yaml: harness_sources` resolve
against — **not** `providers/__init__.py:build_providers`. `merge_snapshots`
(`data/models.py`) combines them into an audited `TickerSnapshot`;
`bridge.py:snapshot_to_metrics` flattens it to `StockMetrics` (unavailable fields stay
`None`); `scoring.py:score` produces the `ScoreCard`. `coverage.py` annotates every card
with per-source fetch status, so a low sub-score is always distinguishable from a missing
one.

**`--provider` overrides `harness_sources` entirely** — omit it on the default path or
keyless sources get silently dropped.

Everything else orchestrates that pipeline; none of it adds scoring logic:

| Surface | Entry point | Authority |
|---|---|---|
| Screener CLI | `shortlist` | `README.md` |
| Raw snapshots | `shortlist-harness` | `HARNESS.md` |
| Backtest (rank IC, quantile spreads, `--fit`) | `shortlist-backtest` | `docs/BACKTEST.md` |
| `/deep` call scorecard (forward excess return by stance) | `shortlist-calls` | `docs/BACKTEST.md` → Scoring `/deep` calls |
| Hidden EPS forecast panel (nightly) | `shortlist-forecast` | `docs/audits/2026-12-15-hidden-forecast-prereg.md`, `docs/RESEARCH.md` → The hidden forecast panel |
| Point-in-time capture (scheduling ships OFF) | `shortlist-accumulate` | `docs/BACKTEST.md` → Feeding the snapshot path |
| Telegram bot — `/screen`, `/deep`, portfolio | `shortlist-bot` | `docs/TELEGRAM.md` (held-name alerting does not exist) |

Run **one** bot instance — two concurrent `getUpdates` pollers 409.

## Where the authority lives

| Before you touch… | Read |
|---|---|
| Scoring, gates, flags, sector abstention, optional legs | `docs/SCORING.md` |
| A `config.yaml` knob | the comment above it — every non-obvious default carries its rationale inline |
| Source merge semantics, year-joined backfill | `data/models.py`, then `docs/design/STATEMENTS_MERGE.md` (design) |
| The bridge / derived metrics (ROIC, value legs) | `data/bridge.py` docstrings + inline comments |
| EDGAR statement extraction | `providers/_edgar_facts.py` docstring |
| The `shortlist/edgar/` client library | `edgar/__init__.py`, `docs/EDGAR_CLIENTS.md` |
| The `/deep` research layer | `docs/RESEARCH.md`, then the `research/*.py` docstrings |
| Deploying | `deploy/README.md` |
| Open ideas, signal literature | `docs/ROADMAP.md` |
| Committed open work | `TODO.md` |
| Whether a question is already settled, or an idea was killed | `docs/audits/README.md` — the verdict register (one line each; long form in `register-detail.md`); **read before opening any work item** |
| Why a past decision went the way it did | `docs/audits/YYYY-MM-DD-*.md` |

**Three doc classes, and only one describes today.** `docs/SCORING.md`, `docs/RESEARCH.md`,
`docs/TELEGRAM.md`, `docs/EDGAR_CLIENTS.md`, `HARNESS.md`, `docs/BACKTEST.md` and `README.md` track current
behaviour. `docs/audits/` is **dated evidence**, indexed by `docs/audits/README.md`, which also
carries the register of closed verdicts — cite it for *why*, never as a description of
how the code behaves. The docs in `docs/design/`, plus `docs/ROADMAP.md`, are **design-time**: they
record intent at the time of writing and their file/line references are not maintained. Read the code for
behaviour; read these for the reasoning behind it.

**`README.md` is the public front page.** Keep it short and free of dated facts, measurements
and internal history; link the doc that owns the detail instead.

## Comments

Applies to code comments, docstrings and `config.yaml` comments alike. Default to none.
Write one only when deleting it would let a future reader make a mistake the code cannot
warn them about: a non-obvious constraint, an invariant, a trap, a unit or sign convention,
or *why* a surprising choice was made. A reader can already see what the code does.

Keep a comment short (one to three lines) and make it true of the code as it stands. It
must not rot:

- **No history or narrative.** Not "previously…", "now uses…", "added for…", "fixed in…",
  review or PR stories, or dates. That belongs in the commit message or `docs/audits/`.
- **No measurements or point-in-time facts.** No "measured 2026-08-14 over 35 large caps",
  universe sizes, test counts, hit rates or IC values. Link the audit under `docs/audits/`
  instead of restating its numbers.
- **No references that can break.** No line numbers and no `docs/superpowers/` paths
  (gitignored, never durable). Cite a doc or symbol by name only when it is the authority
  for the constraint, and prefer a `docs/` section over a restated paragraph.
- **No restating.** Don't repeat the signature, the config key, or the same caveat from a
  neighbouring comment (e.g. a per-field "UNFITTED prior"); say it once at the block or
  in the doc that owns it.
- **Docstrings** state the contract (inputs, outputs, `None` semantics, side effects) in
  a sentence or two. Design rationale goes in the `docs/` page, not the docstring.
- **Edit, don't append.** When changing code, update or delete the comments it touches
  instead of layering a new paragraph on top. A stale comment is worse than none.

Drive-by comment trimming is welcome only in code you are already changing; don't open a
file solely to reformat its comments. Behaviour-preserving, comment-only PRs are fine on
their own.

## Rules that span files

These are the constraints no single module can enforce — the reason to keep them here.

- **Shared extraction leaves are edited once.** `providers/_gaap_tags.py` (GAAP tag sets)
  is imported by both statement extractors and the harness. `providers/_form4.py` (Form 4
  aggregation) is imported only by `EdgarSource`; the backtest's insider axis replays
  captured snapshots instead. But
  `providers/_edgar_facts.py` and `providers/_xbrl_facts.py` are **separate** extractors —
  the harness uses the former, the backtest the latter. Changing one does not change the
  other; decide deliberately which needs the fix. One production path reads the backtest's
  on purpose: the `/deep` ROIC-persistence section (`durability.py`,
  `durability_profile.py`), which must be computed on the basis its study measured.
- **One process-wide sec.gov throttle** (`edgar/sec_throttle.py`). Never give a client its
  own — that broke the funnel outright on 2026-08-04.
- **Redact before printing.** Any error string that may embed a request URL MUST pass
  through `env.py:redact_secrets()` before it is printed, logged or stored.
- **Gates vs flags.** Gates are hard filters and set `passed`; flags are advisory and must
  never touch `passed` / `composite` / `scored`. New gate and flag names must be declared in
  `scoring.py` (`KNOWN_GATES` / `KNOWN_FLAGS`) and documented in `bot/glossary.py` — CI
  AST-scans the emitters and fails otherwise.
- **A missing sub-score is excluded and its weight redistributed**, never zeroed. Zeroing
  penalizes a name for a data gap.
- **`/deep` grounding is per-segment.** Anything added to the prompt that is *not* filing
  text must stay out of the quote-verification haystack, or a computed value can pass itself
  off as a filing fact. `docs/RESEARCH.md` → Quote verification.
- **`config.yaml` has one top-level key per name.** Two `value:` blocks are valid YAML that
  silently keeps only the last. Enabling two `value` knobs means one key with two children.
- **The deploy smoke test stays read-only.** It runs `shortlist --demo` against offline
  fixtures; anything writing to `state/` pollutes live data on every deploy.

## Deploying to the VPS

The live bot runs from **`/opt/shortlist`**, a git checkout of `origin/main`. Editing this
repo changes nothing in production until deployed.

```bash
cd /opt/shortlist && sudo git pull && sudo bash deploy/install_opt_shortlist.sh
```

Idempotent; handles sync, `uv sync`, units, `daemon-reload` and the bot restart. The
accumulate timer is opt-in once (`SHORTLIST_ACCUMULATE=1`); after that, every deploy
refreshes its unit. Always verify afterwards — `git -C /opt/shortlist log --oneline -1`
plus a grep for a symbol you just added.

Failure modes, in-place-run semantics, inline unit generation and rollback:
**`deploy/README.md`**. `tests/test_deploy_units.py` pins the installer's behaviour.

## Secrets

Keys load from the environment or the root `.env` (gitignored; see `.env.example`,
`env.py:load_env()`). Run from inside the repo so `.env` is found.

## Scale

Free tiers fit a watchlist, not a universe: ~13 FMP calls/ticker against 250/day.
`shortlist-accumulate` defaults to 15 tickers/day (the installed timer runs the 42-name
watchlist and lets FMP gate the overflow); the bot caps `/screen` at 10. A daily S&P 500
run needs FMP Starter or a warm cache (`cache.py`). FMP free-plan quirks — `/stable/` only,
per-symbol gating, paid insider endpoint — are documented in `data/sources/fmp.py`.

## Skills

Tracked in git, Claude Code workflows, **not** part of the Python package.

- **`/run`** — end-to-end screener: gather tickers → `uv run shortlist --json` → interpret
  scores, gates and coverage. `.claude/skills/run/SKILL.md`.
- **`/prospect`** — web-only weekly discovery; returns a 5–8 name brief plus a copy-paste
  `/deep` block. `.claude/skills/prospect/SKILL.md`. **This is the only discovery surface**
  — the package has no universe scan (`--tickers` or `--demo` only).

## Writing style

Write all responses in ASD-STE100 Simplified Technical English (STE). This applies to chat responses, code comments, commit messages, and documentation.

- Keep instructions to 20 words or fewer. Keep descriptive sentences to 25 words or fewer.
- Use the active voice, simple verb tenses, and one meaning for each word.
- Use the same term for the same concept.
- Do not change code, commands, file paths, error messages, or quoted text to follow these rules.
