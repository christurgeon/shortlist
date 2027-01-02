# Roadmap — open ideas, and the literature behind the optional legs

A design-time list, not a description of the code. Current behaviour: [`SCORING.md`](SCORING.md),
[`RESEARCH.md`](RESEARCH.md), [`BACKTEST.md`](BACKTEST.md), [`HARNESS.md`](../HARNESS.md).
Settled verdicts: [`audits/README.md`](audits/README.md). Committed work items: `TODO.md`.

An idea here is a hypothesis. Anything that would move a score needs reproducible
cross-universe rank IC first (`CLAUDE.md` → Design premise); a `/deep` display line needs only
to help a human judge the name.

## Open ideas

### Scoring

- **Sector-relative scoring.** One absolute band cannot serve a 90%-margin software name and a
  25%-margin industrial. Rank each metric within its sector or the run universe instead. It
  needs enough peers per sector: a universe run (paid FMP tier, or SEC `frames` keylessly). The
  same peer data could give `/deep` a peer table, which the 2026-08-11 external review asked
  for first: display it before it feeds any score. Absolute momentum bands probably saturate in
  a bull market, so test relative momentum in the same work.
- **The sign of `upside_to_target`.** Brav & Lehavy (2003) find the *level* of target-implied
  upside predicts returns negatively; the *revision* predicts. Config can switch the leg off
  (`scoring.py:_upside_to_target_on`), but neither backtest source rebuilds analyst targets at
  past dates, so only snapshot replay can measure it. Nobody has.
- **The full Piotroski score.** `stats.piotroski_f` implements 6 of the 9 tests; the omitted
  ones (current ratio, new shares, asset turnover, ROA) need inputs added to both stacks.
- **A gate-impact backtest.** The stage-aware `negative_fcf` excuse and the leverage thresholds
  are unfitted priors. `XbrlSignalSource` emits sub-score axes and never calls `check_gates`, so
  measuring a gate needs a cohort comparison (excused vs gated names).
- **The dead `eps_revision` leg.** It is always `None`. Alpha Vantage `EARNINGS_ESTIMATES`
  works on the free key (probed from the VPS 2026-12-14) and now feeds the `/deep` consensus
  section only. Its past-quarter rows back to 2017 carry non-zero revision counts, so the vendor
  seems to freeze each row near its report. That could be a revision history, but whether the
  rows are point-in-time is not verified. A scored leg needs that check and a pre-registration.
- **`beta` as a third risk leg.** Low value while `weights.risk` is 0.0.

### `/deep`

- **Warn when cash does not cover the debt due in 12 months.** The prompt asks for a red flag when coverage is "genuinely thin", but gives no
  number. SPG had 0.84x before undrawn credit (2026-12-29), and only the deep part of the report said it. Define the limit at 1.0x, and show
  it under Warnings. Of 62 recent briefs, 47 state the coverage and nearly all are comfortable, so a line in each report would be noise. The
  prompt change regenerates each brief and needs the measurement in `arithmetic-clause`, so do it together with another prompt change.
- **Tell the user when a researched company changes.** One message when a name with a `/deep` record reports results, files an
  important 8-K or falls sharply, with the brief's "what would prove it wrong". The user was told of it on 2027-01-02 and said that the
  bot is fine for now. Ask again only with a reason. It is not a portfolio feature: it uses the research records, not holdings.
- **Check the earnings-call summary sentence, not only its quote.** Each point's quote is
  verified against the transcript, but the sentence above it is not, so it can add a detail
  the quote does not support.
- **DEF 14A narrative sections** (related-party transactions, CD&A). The proxy is ~350K
  characters; the shipped line reads only its structured XBRL fields.
- **Form 20-F issuers** (ASML, TSM, NVO). edgartools' `TwentyF` exposes the right sections, but
  a full-document parse OOM-kills the 1.9 GB VPS. Needs section-targeted extraction with peak
  memory measured on the VPS before it reaches the bot.
- **Industry data not written by the issuer** (Census, BLS PPI, EIA, openFDA,
  ClinicalTrials.gov, FDIC). The keyless endpoints answered from the VPS on 2026-08-23; there is
  no evidence any of it changes a judgement. If tried, land it as an auxiliary `Source` like
  `gov_contracts`, which reaches `/deep` without touching scores.
- **Options IV rank / percentile.** Needs a time series the CBOE feed cannot supply. Alpaca's
  daily option bars (from early 2024) can rebuild a year of 30-day IV on demand for liquid names,
  so no capture job is necessary. Thin names need a coverage floor. Depends on the next item.
- **Replacement options feed.** The CBOE feed gives HTTP 403 to the production server, so the
  options line is disabled. Alpaca's free `indicative` feed works from that server and gives a
  30-day implied volatility for 8 of 12 probed names
  (`audits/2026-12-24-alpaca-free-plan.md`). Its quotes are modified, so the straddle price is
  the least reliable item, and symbols with a dot (BRK.B) have no implied volatility. The change
  needs a new parser, a computed 30-day implied volatility and new reference distributions (the
  CBOE references do not transfer). Start it only when the owner misses the line in briefs.

### Data and measurement

- **Cheap and unpopular stocks.** Does a low price against sales or cash flow after a large fall beat similar stocks? It needs fundamentals on a
  universe that keeps dead names, which the free price universe does not have. First read `value-weight` in the register: part
  of this is the `value` leg.
- **The FMP free quota is 250 requests a day,** about 20 names. It is kept for `/deep` and `/screen`, so
  the nightly capture and `/ideas` do not read FMP.
- **The Alpha Vantage free quota is 25 calls a day for the whole account**, already shared
  with `/deep` (`RESEARCH.md` → Alpha Vantage requests). A backtest pull must fit in the same
  file-backed budget or run on days the bot is idle.
- **More uses of the point-in-time price universe.** It exists (`BACKTEST.md`) and gave its price-axis
  verdict. Not built: the fundamental axes on it, and Alpaca as the source for dead tickers in
  `shortlist-calls`. Costs and traps: `audits/2026-12-24-alpaca-free-plan.md`.
- **Alpha Vantage `LISTING_STATUS` (delisted).** One request returns every delisted US symbol
  with its date. A cheap second check on the `shortlist-calls` price-gap delisting rule.
- **Test each new free source from the production server.** Some hosts refuse it (CBOE), and some refuse
  only one endpoint or client: Yahoo's v8 chart works but its v7 quote and options give HTTP 401, and
  FRED's keyless `fredgraph.csv` rejects a browser `User-Agent`.
- **Feeds never wired, all unvetted:** Tiingo
  (a fundamentals cross-check), GDELT news tone, Wikimedia pageviews, Google Trends.
- **A portfolio simulation with turnover and costs**, the real "does the composite make money"
  test. Blocked on snapshot history, like the composite weight fit (`BACKTEST.md`).

### Paid sources to consider later

Buy one only when a specific, pre-registered test or `/deep` section needs it. The tool runs a
few times a month, so a monthly fee buys little unless it unblocks a measurement. Check the
price on the day you decide; these change.

- **Survivorship-free fundamentals and prices** (Sharadar Bundle). The first choice: one month can test
  the composite and each sub-score with dead names. Plan and license traps: `TODO.md` §11.
- **Survivorship-free daily prices** (EODHD, Norgate). Adds delisted names, so the backtest
  universes stop being an upper bound and `shortlist-calls` loses fewer tickers. The free
  Alpaca universe covers 2016 on. Paid data still adds history before 2016 and prices after a delisting.
- **FMP Starter.** Clears the quota limit, so the nightly capture can read FMP again and store `gross_profit`. A daily
  S&P 500 run needs it, or a warm HTTP cache.
- **Transcript APIs** (FMP's top tier, ROIC.ai, Quartr). Only if the free Alpha Vantage route
  stops working.
- **Consensus estimate history** (Zacks, FactSet, LSEG I/B/E/S). Needed to backtest a revision
  leg. Institutional pricing; out of reach for this project.

## Declined

Declined and killed ideas are indexed in one place: the verdict register in
[`audits/README.md`](audits/README.md).

## Literature behind the optional legs

Status and config: `SCORING.md` → Optional legs.

| Leg | Config key | Evidence |
|---|---|---|
| Residual momentum | `momentum.residual` | Blitz, Huij & Martens (2011): about twice the risk-adjusted return of total-return momentum; Gutierrez & Pirinsky (2007). Some recent replications underperform. |
| Earnings-surprise drift (SUE) | `momentum.sue` | Bernard & Thomas (1989, 1990); Chan, Jegadeesh & Lakonishok (1996): drift survives price-momentum controls; Novy-Marx (2015). |
| Asset growth (inverted) | `quality.earnings_quality.asset_growth` | Cooper, Gulen & Schill (2008). |
| Accruals (inverted) | `quality.earnings_quality.accruals` | Sloan (1996). Disabled on our evidence. |
| Shareholder yield | `value.shareholder_yield` | Boudoukh, Michaely, Richardson & Roberts (2007): total payout beats dividend yield. |
| Insider conviction | `insider.conviction` | Purchases predict, routine sales do not: Lakonishok & Lee (2001); Cohen, Malloy & Pomorski (2012). |
| Piotroski (value-trap refinement) | `flags.value_trap.piotroski` | Piotroski (2000). |
| Rating change (display only) | — | Jegadeesh, Kim, Krische & Lee (2004): the change in consensus predicts, the level does not. |
