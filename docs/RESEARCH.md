# Qualitative research (`--research N`)

An opt-in layer that enriches the top N non-gated names with a Claude-written brief grounded
in the company's own filings. It **stands alongside** the numeric score and never re-ranks.

```bash
uv run shortlist --tickers GEV,LMT,GOOGL --research 3
```

In the Telegram bot, `/deep TSLA` runs the same layer — see [`TELEGRAM.md`](TELEGRAM.md).

> **Screening triage, not investment advice.** Briefs are LLM-generated aids for a human deep
> dive, labeled as such everywhere they surface.

## How it runs

It shells out to the local **`claude` CLI in headless mode** (`research/claude_cli.py`) — not
the API SDK — so it uses your existing CLI auth and needs **no API key**. Requires `claude` on
`PATH` and the `[edgar]` extra (`uv sync --extra edgar`). The whole module is lazily imported,
so the core screener works without either.

The CLI is locked down to behave as a stateless model call rather than an agent:

| Flag | Why |
|---|---|
| `--tools ""` | No tool access |
| `--strict-mcp-config` | No ambient MCP servers |
| `--max-turns 1` | Single turn, no agent loop |
| neutral `cwd` (tempdir) | No ambient `CLAUDE.md` or hooks leak into the prompt |
| prompt on **stdin** | Avoids argv limits and quoting bugs |

**Never add `--bare`** — it forces `ANTHROPIC_API_KEY` and breaks the keyless path.

The model and its fallback are set in `config.yaml: research` (`model`, `fallback_model`).

## What's in a brief

The bundle sent to the model is the latest **10-K** (business, MD&A, risk factors), the latest
**10-Q's MD&A**, a **YoY Item-1A risk-factor diff** (`riskdiff.py`), the substance of up to
three recent **8-Ks** (`research/eightk.py`), and two families of **statement notes**
(`research/notes.py`): debt & liquidity, and exposure.

The 10-Q is left out when its period of report is on or before the 10-K's: in the weeks
after a 10-K is filed, the newest 10-Q covers a quarter the annual report supersedes. The
brief then has no 10-Q at all (no MD&A, Part II Item 1A or debt notes), as for a filer with
no 10-Q, and stderr says so. Without the 10-Q's period, it is left out only when it was
filed by the 10-K's period end. Without the 10-K's period it is kept: a late 10-K can
follow the next quarter's 10-Q.

The debt notes feed one prompt instruction: `SYSTEM_PROMPT` asks the model to compute
**refinancing coverage** — debt maturing within twelve months against cash plus operating
cash flow — and the maturity ladder is usually disclosed in a statement note. Notes come from
`TenK.notes` / `TenQ.notes`, an **XBRL-derived structured index**, so there is no heading
detection. They are selected by title (debt, borrowings, loans payable, lines of credit, contractual
obligations and similar, minus investment, debt-securities and securities-borrowed notes) and capped
at 16K chars each. Notes titled debt or long-term borrowings come first, so a long short-term
borrowings note cannot use up the budget. Like the 8-Ks, this is **quotable filing
text that enters the haystack** as its own labelled segment (`10-K note: LONG-TERM OBLIGATIONS`).

- **Tables.** edgartools drops a table that is not inside a block element, without an error.
  `notes.py` puts each table in its own block before the render, for both note families. It also
  keeps the tables of a note that has no child table statement (MO).
- A selected note does **not guarantee a maturity ladder**. Some filers print only the due date of
  each loan, or put the ladder in the commitments note (CSGP) or Item 7A (MIDD). The
  prompt then tells the model to fall back to balance-sheet short-term debt and name its date.
- **No 10-Q debt note is normal**, not a failure: the quarterly note is often a subset of the
  annual one, and the 10-K is the backbone.
- An over-long note is cut at the last whitespace, never mid-number. The truncation is noted
  in the section header, not inside the note, because anything in the note itself is
  grounding text the model could quote and have "verified".

- **Known gaps.** Debt inside a `Financial Instruments` note is not selected (PFE), because at most
  filers that note holds investments. A note that is absent from the filing's index cannot be
  selected (MIDD).

Design and evidence: `docs/audits/2026-08-20-debt-liquidity-notes-design.md` and
`docs/audits/2027-01-02-debt-tables.md`.

The **exposure notes** feed the `exposures` field (below). They are the 10-K's segment,
geographic, concentration and revenue notes, where revenue by region, customer
concentration and government sales are disclosed as figures; Items 1, 1A and 7 usually
describe them only in words. Same mechanism as the debt notes: selected by title from
`TenK.notes`, each a labelled haystack segment (`10-K note: SEGMENT INFORMATION`),
truncation noted in the header only.

- **10-K only.** The annual segment note is the backbone; a 10-Q segment note is a
  quarterly subset.
- **Segment notes first**, then concentration notes, then revenue notes, each in document
  order. Deferred or unearned revenue, contract balances, income tax and the debt family's
  notes are excluded.
- **Budget** (`research.exposure_notes`): at most 3 notes, 12K chars each, 16K per 10-K.
  The per-note cap sits below the budget so a long segment note leaves room for a
  concentration note.
- **Known gaps.** A geographic table at the end of a very long segment note is cut
  (XOM). A customer concentration filed only in the accounting-policies note is not selected
  (HDSN).

The 8-Ks are what keeps a brief current between quarterly filings — an earnings release and its
guidance, a non-reliance restatement, a material cyber incident, a completed acquisition, an
officer departure. Selected by item priority (`4.02 > 1.05 > 2.02 > 2.01 > 1.01 > 5.02`),
capped at 10K normalized chars, and — unlike everything in the next list — **quotable filing
text that enters the haystack**, as its own labelled segment.
Design and evidence: `docs/audits/2026-08-13-eightk-text-in-deep-design.md`.

An **adverse internal-control conclusion** is included when the 10-K carries one
(`research/controls.py`). This is split deliberately across the grounding boundary: the
filer's own sentence is quotable filing text and enters the haystack as its own segment
(`10-K controls conclusion`), while the derived verdict — which conclusion was adverse,
and the date it anchors to — rides the prompt-only context line, because a computed
verdict a model could quote would pass quote-verification as a filing fact.

The detector reads the **whole filing text**, because the conclusion lives in Item 9A, which
`FilingText` does not extract. That costs about two extra sec.gov requests per brief. Only an
adverse conclusion anchored to the filing's own `period_of_report` counts: a bare "material
weakness" match, or a remediated weakness from a prior period, does not. When there is no
finding the prompt is byte-identical.
Evidence: `docs/audits/2026-08-23-icfr-adverse-conclusion-detection.md`.

Several **prompt-only context lines** ride along. These are deliberately kept out of the
quote-verification haystack, so a computed value can never pass itself off as a filing fact:

- **Price-implied FCF growth** (`research/reverse_dcf.py`): the constant yearly FCF growth for
  `years`, then `terminal_growth`, that makes the present value equal to the market cap, at
  `discount_rate` and at `second_discount_rate`. The FCF base is the median of the last
  `base_years` positive years. When the latest year is positive and one of the newest `base_years` years is not, the
  base is the mean of those years, and the latest FCF is never the base; a mean that is not positive gives no rate. The line
  names the years. Otherwise, when the latest FCF is positive and differs from that base by more
  than a factor of `run_rate_flag_ratio`, up or down, the line also gives the rates on the latest
  FCF. When the latest FCF is not positive, the line says so. A result outside -50% to +100% prints as
  "below -50%" or "over 100%". The line ends with the base rate of
  `research/expectations.py` (next-year revenue growth at companies of similar size and growth),
  and says that it covers one year and survivors only. The prompt tells the model to compare the
  rate with the realized growth and the base rate, and to say if the filing supports that growth
  for that long. It must not call the needed growth low only because past growth was faster. Banks, insurers and REITs get no line. The reader sees the rate as the report's
  "Cash growth that the price needs" number (**Implied growth** in the chat text), from the same FCF series and config; the number is also hidden for
  current FCF burn, and the prompt keeps the line. Reason for the method:
  `docs/audits/2026-12-24-deep-price-bar-prereg.md`.
- Recent SEC filings and recent insider Form-4 trades
- DEF 14A pay and governance fields (`research/proxy.py`)
- Government contract awards, federal lobbying, earnings execution history, macro regime
- The **options surface** — implied volatility against realized, the move priced into the
  next earnings print, and 25-delta skew (`research/options.py`, fed by
  `research/earnings_moves.py`). The line ships **disabled**: CBOE answers the production
  server with HTTP 403 (`ROADMAP.md` → Replacement options feed). `research.options.timeout`
  is the total wall-clock limit of each fetch, at most 45 s.
  Keyless CBOE end-of-day quotes, fetched per deep dive and
  deliberately **not** in `harness_sources`: `/screen` renders none of it and would spend
  a rolling per-IP request budget to fetch it. Every item carries a measured large-cap
  reference distribution, because a single firm's skew or implied/realized ratio is
  uninterpretable alone — the trap that retired the Lazy-Prices cosine. Items abstain
  independently and the whole line abstains on thin quotes, which is most small caps.
  The implied move is a **near-print** signal by construction: weekly expiries run ~6
  weeks out and then jump to monthlies, so a print further out usually has no listed
  expiry that safely brackets it. Evidence and every constant:
  `docs/audits/2026-08-24-options-surface-design.md`.
- Sell-side rating **revision** — the change in buy/hold/sell counts over the
  recommendation window (`research/analyst_revision.py`). Deltas only, never a level:
  the levels merge across sources while the deltas come from one Finnhub payload, so
  printing them together would pair one vendor's analyst panel with another's. It gives no
  net number of analysts, because one analyst who moves from buy to sell changes two counts. The
  flat case renders as "unchanged" rather than abstaining — with no line at all the
  model cannot tell a still consensus from an unfetched one.

The output covers moat read, material risks, red flags, exposures, management and capital
allocation, business model, a falsifiable thesis (bull / bear / what-would-change-my-mind),
and a score-vs-filing reconciliation.
Its `signal` can be a score axis, a known gate or flag, or an auxiliary context line such as
`beneish`. The parser drops an entry with any other `signal` and writes a stderr line.

**Exposures** map the material dependencies outside management's control, one entry each:
`{kind, claim, evidence}` with `kind` one of geography, customer, supplier, government,
commodity, currency or regulation. A share the model computes goes in `claim` with its
inputs; `evidence` is a verbatim quote, verified like a risk, and must contain a word: a
run of table figures without its row label could back a claim about any row, so it does not
verify. The government as customer or payer is `government`; as regulator it is
`regulation`. An unknown `kind` is dropped at parse time with a stderr line.
`research.max_exposures` (default 5) is a ceiling, and an empty list is the correct answer
for a company with no material concentration. The section renders as
"Exposures (filing-grounded)" in the markdown brief and as "Exposures" in the Telegram
report; briefs written before the field render without it.

### The ROIC-persistence section — computed, not written by the model

On by default (`research.durability.enabled`). Every brief carries one more section,
**"ROIC persistence"**, in the markdown brief and in the Telegram HTML report. The model did
not write it and never sees it (the capital-allocation and recent-news sections below are the
others, and the peer-comparison section unless `in_prompt` is on).

- **What it is.** A pre-registered study measured, among firms with a ROIC in the top fifth,
  which ones still had it three years later
  (`docs/audits/2026-10-04-moat-durability-verdict.md`). Two of six predictors passed: low
  growth of invested capital, and a steady ROIC rank. The section shows the historical
  pattern, and the company's **third** among top-fifth firms on each of the two. It never
  gives a probability for the company and never a raw spread.
- **What it is not.** Not a score, a gate, a flag or a discovery list, and not a claim about
  the business or about returns. The verdict licenses a display line only. The heading is
  "ROIC persistence", never "moat", and each bullet carries the caveat the verdict attaches
  to it: the base rate leaves out firms that stopped reporting, a little over half of the
  capital-growth effect is capital that kept growing slowly, and steadiness is a track-record
  measure whose later result rests on two cohort years.
- **When it is not shown.** Most names are not in the top fifth. A brief then carries one
  sentence, "Not shown: …", with the reason from a closed set (below the cutoff, a bank or
  REIT, no 10-K data, a year the study's rules exclude, SEC data unavailable, and so on;
  `durability_profile.NOT_SHOWN`). Silence would read as "nothing to report".
- **Where it is computed.** `research/__init__.py:_enrich_card`, **after** `assess()`
  returns. `research/assess.py` does not know the section exists, so both prompts are
  byte-identical with the flag on or off, and the section is never a grounding segment.
  Giving the line to the model is a separate decision: its risk is misuse (a "confirmed
  moat" argument), which only a measured A/B can bound
  (`docs/audits/2026-10-08-moat-durability-phase1.md`).
- **The same basis as the study.** One request to `data.sec.gov` company facts per brief,
  through the process-wide throttle, compacted with the study's own `compact_facts`, read with
  the study's own functions (`shortlist/durability.py`) at the study's point in time (the year
  end plus 120 days, or today when that is sooner). A test recomputes the profile of every
  firm in the reference cohort and compares it with what the study path gives.
- **The reference table.** `src/shortlist/durability_table.json` holds the ROIC universe and
  the top-fifth cohort of **fiscal 2025**, and the measured effects, which are copied from the
  study's raw outputs. A name one fiscal year past the table is ranked against it and the
  section says so; further out it is not shown, and neither is a name whose latest year on
  file is before the table's (a company in the weeks before its new 10-K). **A refresh on new
  SEC data is not built.** Do not run `probe_durability.py fetch` to make one: it overwrites
  two evidence files of the study. Do not raise `max_table_gap_years` to keep an old table
  alive. The table lasts until fiscal-2027 10-Ks, from about September 2027
  (`docs/audits/2026-10-08-moat-durability-phase1.md` → The reference year).
- **Failure.** `fetch_section` never raises. A bad response, malformed facts or a missing
  table give "Not shown: SEC data could not be read" and one redacted stderr line. The request
  runs in a daemon thread and the caller waits `deadline_s` for it (at most 45 s, whatever the
  config says): an httpx timeout is per phase and per read, and is not a deadline. A brief makes
  at most one request. A brief is cached for the day with the section it
  was written with, so a section that failed stays until the day bucket turns or `--refresh`.

### The capital-allocation section — computed, not written by the model

Always on. Every brief carries **"Capital allocation (computed from filed statements — not
LLM-generated)"** under the model's "Management & capital allocation" prose, in the markdown
brief and folded in the Telegram HTML report (`research/capital_allocation.py`).

- **What it is.** Accounting data over the fiscal years on the card: operating cash flow,
  capital spending (operating cash flow minus free cash flow) and free cash flow summed over the
  newest run of consecutive years; the latest year's buybacks and dividends and their share of
  that year's free cash flow; the change in diluted share count; ROIC per year; and the return
  on added capital (ΔNOPAT / Δinvested capital) with added capital / NOPAT of the years after
  the start. ROIC is the bridge's computed basis (`bridge.py:ROIC_TAX_RATE`, debt plus equity),
  not a fundamentals-source figure. Invested capital includes cash held and acquired goodwill,
  so a change in it is not only investment, and the section says so.
- **Stock pay.** Stock-based compensation (SBC) against free cash flow, summed and for the latest year,
  with a reference for large US filers (`docs/audits/scripts/build_stock_pay_reference.py`), and the
  growth that the price needs before and after it. The terms, the solver and the choice of base years are
  those of `research.reverse_dcf`, on reported free cash flow; SBC is then deducted in the same years.
  Buybacks and withholding tax are not deducted as well, because they settle the same pay. SBC comes from the
  EDGAR cash-flow statement only: FMP gives a missing value as 0. No rate is given when the latest free cash
  flow after stock pay is not positive, and the line also gives the rate on the latest year when that year is
  below the base by more than `run_rate_flag_ratio`. The price-implied growth line and the trade plan stay before stock
  pay, because a change there changes calls that are under a forward test.
- **What it is not.** Not a score, gate or flag, and no claim about returns or quality.
- **Abstention.** Each line abstains on its own and says why. The added-capital lines need two
  consecutive years and abstain when invested capital fell or grew by less than 5% of its
  starting level (`MIN_IC_GROWTH`); a ratio beyond ±100% prints as a bound. The payout share
  abstains when free cash flow is missing or not positive, and reads "at least" when one of the
  two legs is not on file. A name where nothing resolves gets one "Not shown" sentence.
- **Banks, insurers and REITs** (the card's sector mask on the ROIC or FCF-yield leg) keep only
  the buybacks, dividends and share-count lines; the rest is "not meaningful for this sector".
- **Labels.** A December year end reads "FY2025"; any other is named by its period end ("year
  ended Feb 2026"), because filers label those years inconsistently.
- **Only the latest year of buybacks and dividends.** The harness extractor
  (`providers/_edgar_facts.py`) keeps one fiscal year of the financing tags, so the section
  cannot sum them over the window. A per-year series is an extraction change.
- **Provenance.** The card does not record whether EDGAR or FMP supplied the statements, so the
  wording says "filed statements" and "not on file".
- **Where it is computed.** `_enrich_card`, after `assess()` returns, from data already on the
  card; no request. It is stored with the brief (`capital_allocation_line` in the JSON record).
  The module is not in `cachekey._PROMPT_MODULES`, so a wording change never invalidates a
  cached brief; it reaches only briefs written after it.

### The recent-news section — third-party headlines, not seen by the model

On by default (`research.news.enabled`). Every brief carries a section **"Recent news — third-party, not
verified"**: up to `max_items` event clusters from Finnhub `company-news` over
`lookback_days`, each with its first-report date (UTC), outlet, report count, linked headline
and a short summary. The free feed returns only its newest ~250 articles, which for a
high-volume name is a few days, not the whole window; the section then prints the span it
really covers. Decisions and rejected options:
`docs/audits/2026-10-16-deep-news-leads-design.md`.

- **Why.** The bundle's freshest text is the 10-Q and up to three 8-Ks of five item types.
  Most company events of the last month — litigation, regulators, recalls, trial readouts,
  deals below 8-K materiality, analyst rating changes — are in none of them.
- **What it is not.** Not filing text, not verified, not a score, gate or flag. The outlet is
  often a syndicator, so the section says provenance is weak. A named event ranks first, then
  the report count; the count ranks, it does not vouch.
- **The filter** (`research/news.py:select`, deterministic): the headline must name the
  company (a ticker of three characters or fewer only in a form like `(ON)`); opinion sources,
  listicles, roundups, previews, call notices, transcripts, Zacks-rank and price-target notes and
  dividend columns are dropped, while a broker rating change is kept; a company named only as
  someone's former employer does not count as named; an opinion-shaped headline
  survives only if it names a strong event; articles about one event become one item, shown
  under its strongest headline: first by shared words, then by one merge pass on similar wording,
  a shared results or layoff event, or a deal with the same counterparty, which never folds a
  denial into the report it answers; a quiet name shows fewer items, never filler.
- **Where it is computed.** `_enrich_card`, **after** `assess()` returns, like the
  ROIC-persistence section. The prompts are byte-identical with the flag on or off, and news
  text is never a grounding segment. Feeding it to the model is not built; it needs
  evidence that it improves the brief first.
- **Failure.** One Finnhub request per brief, key in a header, no retry, under a wall-clock
  deadline (`timeout`, at most 45 s) enforced by a daemon thread. Any failure prints
  "unavailable", never an empty section, so an outage cannot read as "no news". A cached
  brief keeps the news as of its own generation and prints that time.

### The consensus section — vendor estimates, not seen by the model

On by default (`research.consensus.enabled`, with `alphavantage.enabled` and
`ALPHAVANTAGE_API_KEY`). The section **"Consensus estimates — vendor data (Alpha Vantage)"**
shows the next fiscal quarter, the current fiscal year and the next one
(`research/consensus.py`). Each row gives the mean EPS estimate and the analyst count, the
range, the change against the means 30 and 90 days ago, the 30-day up and down revision counts,
and the mean revenue estimate. The counts are withheld when they point mostly one way but the
vendor's own 30-day average did not move that way: the vendor can keep the counts of an older month.
A change against a base under 0.05 is shown in dollars, not as a
percentage.

- **What it is not.** Not filing text, not a score, gate or flag. It is not the `eps_revision`
  leg, which stays empty: a scored revision leg needs a pre-registered cross-universe test
  (`docs/SCORING.md`).
- **Where it is computed.** `_enrich_card`, after `assess()` returns, like the news section.
  The prompt and the screening call are byte-identical with the section on or off.
- **Failure.** "No key", "request limit is reached" or "unavailable (reason)" are each
  stated. An outage never reads as "no estimates".

### The earnings-call section — a vendor transcript, summarized

On by default (`research.transcript.enabled`, with `alphavantage.enabled`). The section
**"Earnings call — vendor transcript (Alpha Vantage)"** summarizes the latest call in up to
`max_points` points (`research/transcript.py`).

- **Which call.** The vendor names calls by **fiscal** quarter, and a fiscal year by the
  calendar year it ends in (MSFT's July–September 2026 call is `2027Q1`). The fiscal year-end
  month comes from the newest fiscal-year row of the consensus feed. A period end in the first
  week of a month counts as the month before, for 52/53-week years. An issuer that names its
  year by the year it starts gets "no transcript". The newest quarter that ended
  before today is asked first. If it ended at most 100 days ago and has no transcript yet, the
  quarter before it is asked. Without the estimate rows there is no calendar, and the section
  abstains without a request and gives the estimates feed's reason. An answer whose
  `quarter` is not the quarter asked for is refused as an unexpected shape and is not cached.
- **The summary.** A second `claude` call, after the brief's own call, with no tools. Each
  point must carry a quote of at least six words that is found in one transcript turn after
  the same normalization as quote verification. A point whose quote is not found is dropped,
  and the section says how many. The speaker shown is that of a turn where the quote was found:
  the model's attribution only when that turn matches it, else a turn not by an analyst. The
  check covers the quote, not the point's sentence. The vendor's per-turn sentiment scores are not used.
- **What it is not.** Not filing text. The transcript never enters the brief's grounding
  haystack, and neither the brief's model call nor the screening call sees it.
- **Failure and cost.** One or two vendor requests and one model call per brief, whose cost is
  added to the brief's. A transient CLI failure or an unparseable answer is tried again, up to
  `max_attempts` calls in total. Each failure is stated with its reason.
- **Time limit.** The section runs before the brief is written, so it must not use up the
  `/deep` time budget. A summary attempt starts only when its full `timeout_s`, plus a margin
  for the write, is left before the deadline; the attempt timeout is never shortened. If too
  little time is left, the section makes no vendor request and no model call and says "Not
  shown: too little time was left.". The brief is cached with that text until its cache key
  changes (at most `research.cache.max_age_days`). The CLI path has no deadline.

### Alpha Vantage requests, budget and health

`shortlist/alphavantage.py`. The free key allows 25 requests a day for the whole account, and
about one request a second. The client counts requests in `alphavantage.budget_path` (under
`~/.cache/shortlist/`, outside any checkout) under a file lock, so the bot and every checkout
share one budget. It spaces requests `min_interval_s` apart and retries once after a burst
notice. It stops for the UTC day at `daily_budget` (`null` or 0: no cap). After a per-minute
limit notice it waits `rate_retry_s` and retries once. After a daily limit notice it refuses
requests for `quota_retry_s`, then sends one probe request, and repeats this while the vendor
refuses. A probe that gets no vendor answer (a network error, an HTTP error or a burst notice)
does not hold the back-off: the next request probes again. The vendor's day does not reset at UTC midnight. For a paid plan, set
`daily_budget: null` and `min_interval_s` to 60 / (requests per minute). A request is made only on a
brief cache miss and an HTTP-cache miss (`cache.py`: estimates for 1 day, transcripts for 30
days). Only a valid, non-empty answer is cached; an empty answer is remembered until the next
UTC day, so a repeat costs nothing. The section toggles are not in the brief cache key.
Background jobs (the SUE fill, the forecast panel) leave the last `reserve_for_deep` requests
of the day for `/deep`. The check runs under the same lock, so a concurrent `/deep` request
cannot lose its share. With no daily cap the reserve does nothing.

The vendor answers most failures with HTTP 200: a quota or premium notice is a JSON body with
an `Information`, `Note` or `Error Message` key, an unknown symbol is `{}`, and a quarter with
no call is an empty `transcript` list. Each real request is recorded in the health ledger
(`shortlist/source_health.py`, `alphavantage.health_path`). Each minute, between requests, the bot sends
one Telegram message for each source that is refused (key or premium), returns an unexpected
shape, or fails three times in a row (network, HTTP or "Invalid API call"), at most once per UTC day, and one more when it recovers.
A used-up quota is never alerted.

### The industry and expectations section — other companies' filings and this company's guidance

Set by `research.industry.enabled`. The section **"Industry and expectations — from
filings and vendor data, not a forecast"** answers three questions: what do other companies in
the industry report, how did this company's guidance change, and is the change shared?

- **How it runs.** `_enrich_card` writes the brief first, then calls
  `research/industry_fetch.py:ensure`. One call chooses up to `max_companies` US filers from the
  10-K business text. `eightk.fetch_eightks` reads their recent 8-Ks. A second call returns
  points, guidance rows and quotes. Neither call sees the price, the score or the brief.
- **What code checks** (`research/industry.py`, `research/guidance_text.py`). A quote must be five or
  more words from one document of that company. A guidance value must be printed at its quote,
  with the same sign and scale, for the same metric and fiscal period. An earlier value is shown
  only when an own filing gives it as guidance for that metric and period, else it reads "not
  found". Code computes "raised" or "cut" from the two values, and answers "unknown" when the
  wording is not plain. Without an earlier value, the quote must say that guidance changed. A row
  is dropped when a newer filing withdraws guidance or gives another value. When the newest
  earnings release does not repeat a value, the row shows "as of" and its filing date. Fewer than
  two other companies with a checked point means no industry read. Dropped items are counted in the
  section. The model's own sentences are not checked, and the section says so.
- **What code adds** (`research/expectations.py`; the model sees only the base rate, in the
  price-implied growth line of the brief's prompt). The Alpha Vantage consensus for the same fiscal
  period, with no gap computed, because the two can be on different bases. The match needs the
  row's period end. When the model gives none, code computes it from the label and the 10-K's
  period of report: a fiscal year is named by the year it ends in, and a quarter ends at a month
  end. A label without one clear year and period, or a fiscal year that ends in January, gets no
  period end. Finnhub forward P/E
  against the same companies, and the company's own P/E and ROIC range. A base rate: what revenue
  growth did next at companies of a similar size and growth. The base-rate table
  (`growth_base_rates.json`, built by `docs/audits/scripts/build_growth_base_rates.py`) covers
  survivors only and excludes banks, insurers and REITs. FRED series show for the few SIC groups
  that one series describes.
- **What it is not.** Not a forecast, score, gate or flag. The prompt, the screening call and the
  brief's cache key are identical with the section on or off.
- **Storage.** A `<key>.industry.json` file beside the brief, with its own fingerprint, and a
  marked block in the `.md`. The brief's JSON record does not change. A cached brief gets the
  section again when the file is missing, failed or has another fingerprint.
- **Failure.** "Unavailable", "too little time was left" and "filings could not be read" are stated,
  and the next `/deep` tries again. An incomplete run never replaces a good section.
- **Cost.** Two model calls per name per brief.

### The peer-comparison section — vendor data

On by default (`research.peers.enabled`). Every brief carries a section **"Peer comparison —
vendor data (Finnhub), not from filings"**: the company against up to `max_peers` competitors
on one vendor basis (`research/peers.py`). The heading ends "not seen by the model" or "given to
the model as context", depending on `in_prompt` (below; on in the shipped config).

- **What it is.** For each measure (market cap, P/E, EV/EBITDA, P/S, gross and operating
  margin, TTM and 3-year revenue growth, ROI, debt/equity, 52-week price return): the
  company's value, the median of the peers that report it with their count, and the company's
  rank among those peers plus itself. Multiples rank from the low end; the brief says lower is
  cheaper on that measure, never that it is better value. A negative multiple or ratio is
  "n/m" and is not ranked; zero debt/equity is a real value.
- **The peers.** Finnhub `stock/peers` (the sub-industry list), without the company, duplicates,
  another share class of the same company, names with no vendor metrics or market cap, foreign
  listings (the vendor answers them under a home symbol in local currency) and names below the
  market-cap floor (`gates.min_market_cap` unless the block sets `min_market_cap`). The wider
  `grouping=industry` list is added once, when fewer than `min_peers` are left or when the
  median market cap of the peers that would be kept is below `size_mismatch_ratio` of the
  company's. The sub-industry list stays the default: where it holds the real competitors, the
  industry list is worse. Up to `max_peers` are then kept from both lists by closeness in log
  market cap, and the section names the source ("Finnhub sub-industry", or "+ industry" with
  the reason). The list is the vendor's, and its quality varies; the section names the peers
  and how many were dropped for each reason, so a reader can discount a poor list.
- **Sector masks** (`research.peers.masks`, with a reason per bucket). Banks, insurers and
  REITs hide the measures the vendor gets wrong for them (a bank's "revenue" includes gross
  interest income) and show P/B (and ROE, except REITs); other names hide P/B and ROE. The
  section lists what it hid.
- **Relative performance.** The 52-week price return of the company, the peer median and the
  S&P 500 (SPY's 52-week price return on the same vendor field, fetched once a day per
  process). Fixed rule: the company's move splits into its gap to the peer median and the peer
  median's gap to the S&P 500 (to zero when SPY is unavailable); the larger part names the move
  ("mostly company-specific" or "mostly shared with the peers"); both under 5 points reads as
  small.
- **Growth against the peer set.** The company's TTM revenue growth against the growth of the
  peers' combined revenue, where revenue TTM = market cap ÷ P/S and the prior year is revenue ÷
  (1 + growth). Labelled "within this peer set only". A gap under 1 point reads "about in line".
- **Abstention.** Each derived line abstains on its own, with its reason. The whole section
  abstains with one "Not shown: …" sentence from a closed set: no key, no metrics for the
  company, no peers listed, too few usable peers, or vendor data unavailable.
- **What it is not.** Not filing text, not a score, gate or flag, not a valuation verdict.
- **Where it is computed.** `_enrich_card`. With `in_prompt` off, after `assess()` returns, like
  the news section, and the prompts are byte-identical with the section on or off. With
  `in_prompt` on, once before `assess()`: a shown table becomes one prompt line
  (`peers.context_line`) after the options line, and `PEERS_SYSTEM_ADDENDUM` requires one
  reconciliation entry with the signal `peers`: whether the valuation against the peers is
  justified by the company's margins, growth and risks, whether the price move is
  company-specific, and a filing quote that explains the gap. The entry is outside the
  `max_conflicts` ceiling. The clause names its own destination field because a context line
  without one is ignored (`docs/audits/README.md`, 2026-08-25), and not `thesis`, which the
  options clause already requires. A table that is not shown
  adds nothing to either prompt. Either way the table is never a grounding segment, so a vendor
  figure cannot verify as a filing quote. It is stored with the brief (`peer_table` in the JSON
  record, with the raw vendor values for audit and `in_prompt` true only when the model saw it). Like the news module it is in `cachekey._PROMPT_MODULES`, so a wording
  change is not served under an older cached brief.
- **Failure and cost.** One call for the company, one or two peer lists, at most
  `max_candidates` peer calls per list and one SPY call per day, all within `max_calls`.
  Several briefs run at once on one free-tier key (60 calls a minute, shared with the news
  call), so every call takes a token from one process-wide bucket (`bucket_capacity`,
  `refill_per_s`). The capacity covers three briefs that start together; a fourth, or a run
  of briefs back to back, waits for refill and can miss the deadline. The calls run in a daemon
  thread under one wall-clock deadline (`timeout`, at most 45 s); past it the thread takes no
  further token and makes no further call. A 429, a failed sub-industry list call or the deadline
  gives "unavailable", never an empty table. A failed call for one peer drops that peer, and a
  failure in the industry step keeps what the sub-industry list gave.

## Quote verification

Factual findings — risks, red flags and exposures — must carry a **verbatim quote that is verified to
actually appear in the filing text**. Findings whose quote cannot be located are flagged as
unverifiable rather than presented as fact. Interpretive prose is labeled as interpretation.

Verification is **per document, not per corpus**: a quote is matched against one labelled
segment and the finding records which one, so the brief can say *verified against 8-K
2026-08-10 (Item 5.02, body)* rather than letting "verified" quietly mean "somewhere in the
pile". A quote stitched across two documents therefore does not verify. The same holds inside
one document: each 10-K item (1, 1A, 7) is its own segment, and so is each side of an 8-K's
` […] ` elision, so a quote spanning an item boundary or the elision marker fails too.

## The screening call

Each brief ends with a **buy/hold/avoid stance plus a conviction level**, bounded by three
deterministic guards in `guards.py:apply_guards`. The guards run in code, after the model
returns — the model cannot talk its way past them.

1. **Gate clamp.** A tripped gate imposes a stance ceiling and can only ever move the call
   *bearish*. `negative_fcf` and `over_leveraged` clamp to **AVOID**; any other gate clamps to
   **HOLD**. A clamp also caps conviction at MEDIUM and records which gates caused it.
2. **Conviction cap on thin data.** Confidence below `0.45` (or missing) caps conviction at
   **LOW**; below `0.70` caps it at **MEDIUM**. Deciding without applicable data
   (`decided_without`) independently caps at MEDIUM.
3. **HIGH-conviction corroboration.** A HIGH call that isn't corroborated — or that carries a
   contra-flag such as `value_trap` — is demoted to MEDIUM.

The guard *input* (confidence) is snapshotted next to the guard *output*
(`conviction_capped`), so a later retrospective can attribute a conviction to a rule instead
of inferring it. Tune under `config.yaml: research.screening_call`.

### The decision section

Set by `research.decision.enabled` (`research/decision.py`). The section **"Decision — from all the
evidence, not yet verified"** is a second call. The screening call sees the filings, the screen data and
the peer table. The decision also sees the consensus, the earnings-call points, the guidance table, the
industry points and the news.

- **How it runs.** Last, after the industry section, with one model call and no vendor request. Code numbers each fact
  (`E1`, `E2`, …) and the model cites those numbers. The prompt does not give it the screening call, its
  rationale, its plan or the takeaway, so that it does not copy them.
- **What code checks.** An item without a valid number is dropped and counted. A change must cite a newer
  source. A view against the consensus must cite the consensus or a guidance row, else it reads "cannot tell".
  An answer without a valid stance or without one "wrong if" item is refused. Code does **not** check that a
  source supports the point.
- **What bounds it.** `guards.py:apply_guards`, then the trade plan on the decision's own growth
  assumptions. Then the value rule: a buy becomes HOLD when the base value is less than 1.25 times the price
  (`MIN_VALUE_RATIO`), and when there is no computed value. Banks, insurers and REITs are the exception to the second part,
  because FCF does not measure them. The rule can only stop a buy. The ratio is not in the prompt, so that the model cannot
  fit its growth to it. It is a judgment, not a measured value.
- **What it is not.** Not a score, gate or flag. The prompt, the screening call and the brief's cache key are identical
  with the section on or off.
- **Storage.** A `<key>.decision.json` file beside the brief, with all the evidence, and a marked block above the
  screening call in the `.md`. The call is under `call`, not `screening_call`, so that `shortlist-calls`
  does not mix the two. New evidence or a new version runs it again; a failed run never replaces a shown decision.
- **Abstention.** With none of the five newer sources, or with too little time, it says so. Missing sources are named.
- **Trust.** It has no track record. Pass rules: `docs/audits/2026-12-25-deep-decision-prereg.md`.
  Score it with `shortlist-calls --decisions`.

### The trade plan

The model's `call` object also carries a `plan` for every stance: a bear, a base and a bull
assumption for 10-year FCF growth, a reason for each, and one review event.
`research/trade_plan.py` computes the value per share of each: the price times present value ÷
market cap, at `research.reverse_dcf.discount_rate`, with the same formula as the price-implied
growth line. The FCF base is the latest FCF when it differs from the median by more than a factor
of `run_rate_flag_ratio`, up or down, else the median. With a loss year among the newest years it is
their mean (see the price-implied growth line).

- **Shown** for a final BUY or STRONG_BUY only, in the markdown brief and the Telegram report: the
  loss case (the bear value against the price), "buy below" (the base value; in the decision, the base value ÷ 1.25), the bull value, and
  "review by" (6 months after the call, or the event if it is earlier).
- **Not a guard for the screening call.** It runs after the guards and changes neither the stance nor the
  conviction. If the price is above "buy below", the brief says so. Only the decision section has a rule that uses the
  plan to change a stance. A new rule needs its own pre-registration.
- **Abstention.** No values for banks, insurers and REITs, without a price, a market cap or a
  positive FCF year, when the latest FCF or the mean base is not positive, or when the assumptions are missing, not numbers, not in percent, out of order
  or outside -50% to +60%. The brief gives the reason. A bad plan never costs the brief.
- **Not filing text.** The assumptions and the values never enter the haystack. Code checks the
  arithmetic, not the assumptions.
- **Record.** `screening_call.plan` in the JSON holds the assumptions, the values, the price, the
  market cap, the FCF base, the terms, the review date and the abstention reason. A record from
  before the plan has no key and renders without it.

## Caching and output

Briefs are written to `research/<TICKER>/<key>.md` (plus a `.json` sibling), where `<key>` is
the **WIDE cache key** (`research/cachekey.py:brief_key`), not the bare filing accession: it
folds in the filing accessions, a fingerprint of the prompt-shaping module sources and the
`research` config block, a bucketed quant/event context digest off the `ScoreCard`, and an
as-of day bucket (`research.cache.{max_age_days,price_band_pct}`). A
re-run against the same filings is only served from cache when the prompt, config and context
all still match — so editing the prompt/guards/`research.max_chars`, or a material price move,
invalidates the cache instead of serving a stale brief. `--refresh` always regenerates. The
`research/` output directory is gitignored.

## The hidden forecast panel — not part of the brief

`shortlist-forecast` (`src/shortlist/forecast/`) is a separate nightly job, not a `/deep` step.
For each name in a frozen panel it forecasts next-quarter EPS from filing text alone, with
the price and consensus withheld, freezes consensus beside the forecast and settles it against
reported EPS. Nothing it writes reaches a brief, and it does not read `research.*` settings.
The rules, the statistic and the one evaluation date are in
`docs/audits/2026-12-15-hidden-forecast-prereg.md`; their constants are in `forecast/rules.py`.
It shares the Alpha Vantage budget, and it never takes the `reserve_for_deep` requests.

## Kill-switch

To skip the research phase without redeploying:

```bash
touch research/STOP_RESEARCH     # file-based; persists across restarts
SHORTLIST_NO_RESEARCH=1 ...      # env var; one process
```

Both are checked by `research/phase.py`.

## Known limitation

Briefs are **10-K only**. Foreign private issuers that file a 20-F (NVO and similar) get an
ADR-aware skip rather than a brief.
