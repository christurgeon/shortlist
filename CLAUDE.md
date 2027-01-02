# CLAUDE.md

Rules for coding agents in this repo, and a map to the document that owns each area.
Put detail in the owning document or docstring, not here. If this file and that document
disagree, the document wins. Then correct this file.

## North star

The goal is deep and reliable analysis of the names that the user supplies.

1. **A BUY is rare, and beats SPY more often than the other names that the user supplies.** The main
   horizon is 6 months. Report how often a BUY made money as a second number. This is the target, not a
   result: no buy signal here is proven yet, so never state or imply a success rate.
2. **Reliable comes before deep.** Tie each claim to a filing or a computed number. Show missing data as
   missing.
3. **Each call says what would prove it wrong,** and what the user could lose.
4. **Evidence decides, not a good story.** Measure calls on forward returns. Do not tune on early results.
5. **Each feature must improve a decision on a supplied name.** If it does not, remove it.

## Design premise

For each name, shortlist answers two questions. **Is the business sound? Is the stock a buy at
this price?** The second answer is a forecast.

- **Two verdicts, two standards.** Business quality (`/deep` prose and display lines) must be
  accurate and grounded, but it needs no measured edge. The buy verdict is the composite, each
  sub-score that feeds it, and the `/deep` screening call. Only forward returns under
  pre-registered rules can prove it.
- **Priority.** Work that measures the buy verdict ranks first (`shortlist-backtest` for the
  composite, `shortlist-calls` for the screening call). Next is work that makes a supplied name
  easier to judge.
- **A change to the buy verdict needs a pre-registered cross-universe test.** A new scoring leg
  or gate needs reproducible cross-universe rank IC (information coefficient). Rank IC measures
  relative order, not an absolute buy.
- **Do not tune the prompt, the guards or the weights on interim `shortlist-calls` output or on
  EXPLORATORY results.** A higher in-sample number is not an improvement.
- **Expect noise.** The two test universes are small and hold only currently listed names. A
  single-universe `t≈2` is usually noise.
- **Test the screening call forward only.** The model's training data includes later prices. Do
  not use a historical replay of a `/deep` call as evidence.
- **Measure first, kill on evidence, commit the evidence.** Each enabled signal that moves live
  scores needs a reproducible verdict in `docs/audits/`. `docs/superpowers/` is gitignored, so do
  not put evidence there. To disable a leg that fails is a win.
- **A committed guard outranks your reading of the numbers.** A pre-registered floor, a test or a
  documented rule wins until you can state precisely why it is wrong.
- **Free data first.** Add data when it makes a test possible. Use paid data only as
  `docs/ROADMAP.md` → Paid sources to consider later permits.
- **Keep the "screening triage" disclaimers** in the `/deep` prompt, the brief and the glossary.
  An edit to the prompt text regenerates every brief.
- **Discovery gives leads, never a buy signal.** The user asked for one automated feed (`/ideas`,
  `ideas/`): keep it small, and never let it touch a score. Do not rebuild a retired originator
  (13D, 13F, insider, buyback, 8-K) without new evidence:
  `docs/audits/2026-08-11-scout-retirement.md`.

## Commands

```bash
uv sync --extra edgar --extra bot    # what CI installs; plain `uv sync` is core + dev
uv run ruff check src tests          # the CI lint gate
uv run basedpyright                  # the CI type gate; old errors are in its baseline
uv run pytest -n 2 --dist loadfile   # full suite, offline; one run at a time on the server
uv run pytest tests/test_scoring.py::test_norm_endpoints_midpoint_and_clamp
uv run shortlist --demo              # offline, no keys
SEC_IDENTITY=you@example.com uv run pytest -m live   # real API calls, skipped by default
```

**Do not pass `--provider` on a normal run.** It replaces `harness_sources`, so the keyless
sources drop out without a warning.

## Worktrees

**Make each change in its own worktree,** without a request from the user. Read-only work does not need one.

```bash
scripts/worktree.sh new feat/short-name    # ready environment; prints the path
scripts/worktree.sh done feat/short-name   # after the merge; refuses if work would be lost
```

- Start each command with `cd <path> &&`. Use this script, not a built-in worktree tool.
- Hooks refuse an edit (Claude) or a commit (Git) in the main checkout. Use `--no-verify` only if the user asks.
- Base each branch on `origin/main`. Never stack a pull request on another branch.

## Where the authority lives

```
data/sources/* → merge_snapshots → TickerSnapshot → bridge → StockMetrics → scoring.score → ScoreCard
```

All other code orchestrates this pipeline and adds no scoring logic. Python paths in
this file are relative to `src/shortlist/`.

| Before you touch… | Read |
|---|---|
| **Any idea or work item**, also before you propose it: is it settled, killed or built already? | `docs/audits/README.md`: run the search in How to use the register |
| Scoring, gates, flags, sector abstention, optional legs | `docs/SCORING.md` |
| A `config.yaml` knob | the comment above it |
| Data layer, sources, merge (`shortlist-harness`) | `HARNESS.md`, `data/models.py`; the reasons are in `docs/design/STATEMENTS_MERGE.md` |
| The source list | `_REGISTRY` in `data/sources/__init__.py`, **not** `providers/__init__.py:build_providers` |
| Derived metrics (ROIC, value legs) | `data/bridge.py` |
| EDGAR statement extraction | `providers/_edgar_facts.py` docstring |
| The list of filing values that we could not read (`shortlist-gaps`) | `HARNESS.md` → Read gaps |
| The `edgar/` client library | `docs/EDGAR_CLIENTS.md` |
| `/deep` | `docs/RESEARCH.md`, then the `research/*.py` docstrings |
| Backtest, `/deep` call scorecard, snapshot capture (`shortlist-backtest`, `-calls`, `-accumulate`) | `docs/BACKTEST.md` |
| Hidden EPS forecast panel (`shortlist-forecast`) | `docs/audits/2026-12-15-hidden-forecast-prereg.md` |
| Telegram bot (`shortlist-bot`) | `docs/TELEGRAM.md` |
| Idea feed (`/ideas`) | `docs/TELEGRAM.md` → The idea feed; the reasons are in `docs/audits/2026-12-28-idea-feed.md` |
| Daily economic and market numbers (`shortlist-world`) | the `world/*.py` docstrings; only `/market` (`bot/market_chat.py`) shows the numbers |
| Deploy | `deploy/README.md` |
| Open work; ideas and literature | `TODO.md`; `docs/ROADMAP.md` |

**Not every document describes today.** `docs/audits/` is dated evidence: cite it for *why*, never
for how the code behaves. `docs/design/` and `docs/ROADMAP.md` record intent, and their code
references are not maintained. The other documents track current behaviour.

**`README.md` is the public front page.** Keep it short, with no dated facts, measurements or
internal history. Link the document that owns the detail.

## Correct a filing value

Use the `prove-it` skill (`.claude/skills/prove-it/SKILL.md`) for each change to the code that reads or combines filing
values, also for one line. CI refuses such a pull request without a complete record in `docs/audits/`.

## Rules that span files

- **Two statement extractors.** The harness uses `providers/_edgar_facts.py`. The backtest uses
  `providers/_xbrl_facts.py`. A fix in one does not fix the other, so decide which one needs it.
  Exception: the production `/deep` ROIC-persistence section (`durability.py`) uses the backtest
  extractor on purpose, because its study did.
- **Shared GAAP tags** are in `providers/_gaap_tags.py`. An edit there changes both extractors.
- **Redact before you print.** Pass each error string that can contain a request URL through
  `env.py:redact_secrets()` before you print, log or store it.
- **Gates and flags.** A gate is a hard filter and sets `passed`. A flag is advisory and must never
  touch `passed`, `composite` or `scored`. Declare a new name in `scoring.py` (`KNOWN_GATES` or
  `KNOWN_FLAGS`) and document it in `bot/glossary.py`, or CI fails.
- **Exclude a missing sub-score and redistribute its weight.** Never set it to zero, because that
  penalizes a name for a data gap.
- **`/deep` grounding is per-segment.** Keep prompt text that is *not* filing text out of the
  quote-verification haystack. If not, a computed value can pass as a filing fact.

## Comments

This applies to code comments, docstrings and `config.yaml` comments. The default is no comment. Write
one only if, without it, a reader can make a mistake that the code does not show: a constraint, a trap,
a unit or sign convention, or the reason for a surprising choice.

- **One to three lines,** true of the code as it is now. Update or delete it when you change the code.
- **No history, dates or measurements.** Put them in the commit message or `docs/audits/`, and link the audit.
- **No line numbers and no `docs/superpowers/` paths.** Cite a document or a symbol by name.
- **Docstrings** give the contract (inputs, outputs, `None` semantics, side effects) in one or two sentences.
- **Trim old comments only in code that you already change,** or in a pull request that changes only comments.

## Open work

`TODO.md` holds open work only. In the pull request that finishes an item, delete the item. Add an item
only for work that you cannot finish now, with a Status line that says why. Never record finished work there.

## Deploying

Production runs from `/opt/shortlist`, a separate checkout of `origin/main`. An edit in this repo
changes nothing there until it is merged. A timer then installs it, except a change in `deploy/`.
Follow `deploy/README.md` → Automatic updates and Updating after a
code change, and always verify the result.

## Secrets

Keys load from the environment or the root `.env` (gitignored; see `.env.example` and
`env.py:load_env()`). Run from inside the repo, or `.env` is not found.

## Finance language in messages to the user

Assume that the user does not work in finance, and knows no finance, statistics or modeling
terms. For messages that the user reads, this section overrides any
writing rule about background information and technical terms.

- **Length:** at most 200 words to explain a plan or a result, unless the user asks for more.
- Say what a thing means before you name it. Name it only if the user will see it again.
- Spell out each finance or statistics acronym, and explain it in one short sentence. Do this once
  per conversation, also for common ones such as FCF (free cash flow) and EBITDA (earnings before
  interest, taxes, depreciation and amortization).
- For each number, say if it is good or bad, and compared with what. If you do not know, say so.
- Say what the result changes for the user. Explain the method only if they ask.
- State each risk, failure and doubt in the same simple words.

Use full technical depth in analysis, code, specs, reviews, and subagent prompts and reports. If
you are a subagent, your report is not a message to the user. `/plain` gives the user a simpler
explanation on request.
