# 2026-12-24 — what the free Alpaca plan can give shortlist

**What this note is.** Evidence as of its date, and a recommendation. No production code, score,
gate, config value or prompt changes here. All probes sent GET requests only, from the production
server, with paper keys. No order or account setting was touched.

**Result.** The most useful item is not the options feed. Alpaca serves full-market daily bars from
2016, and it keeps the names that no longer trade. Together with the archived SEC ticker files, this
gives a free price universe with much less survivorship bias. That is the reopen condition for
`risk-tilt` and `insider-weight`, and `ROADMAP.md` lists it as a paid item.

## 1. Inventory

"D" = official docs. "P" = probed on this date. The rate limit is 200 requests a minute (D, P: the
`x-ratelimit-limit` header). The trading host has its own limit of the same size.

| Dataset | Free access | History | Limits and missing data | Fields and options |
|---|---|---|---|---|
| Daily and minute bars, `feed=sip` (all exchanges) | Yes, if older than 15 minutes (D, P) | 2016-01-04 (P) | No OTC: HTTP 403 (P). The docs for paper-only accounts allow IEX only, but SIP works with these keys (P) | OHLC, volume, trade count, VWAP. Adjustment `raw`, `split`, `dividend`, `spin-off`, `all`. `asof` joins a renamed symbol (D) |
| Bars, `feed=iex` | Yes (P) | 2020-07-27 for AAPL (P) | One exchange, about 2.5% of volume (D) | As above |
| Latest quote, trade, snapshot | `iex` live, `delayed_sip` 15 minutes late (P). `sip` HTTP 403 (P) | Latest only | — | Bid, ask, sizes, last trade, daily bar |
| Corporate actions | Yes (P) | Dividends from 2016 (P). Mergers are sparse before 2020, removals before 2023 (P) | An action is filed under the symbol of its day (P). Some foreign dividends are net of 25% tax (P) | Splits, dividends, spin-offs, mergers, name changes, removals |
| News | Yes (P) | 2026-04-29 is the oldest article for 8 of 8 names (P) | One source, `fiscal.ai`; no article body (P) | Headline, summary, URL, symbols |
| Option chain snapshot, `feed=indicative` | Yes (P). `opra` is paid (D) | Latest only | "Quotes are modified" (D). No IV for symbols with a dot (P). No open interest in the snapshot (D) | Quote, trade, IV, delta, gamma, theta, vega, rho |
| Historical option bars and trades | Yes (P) | 2024-02 (D); first bar seen 2024-01-18 (P) | No historical quotes: HTTP 404 (P). No historical IV or greeks | OHLC, volume. Expired contracts work (P) |
| Option contract list | Yes, trading host (P) | Expired contracts from 2024 (P) | — | Strike, expiry, status |
| Asset list | Yes, trading host (P) | 33,586 rows, 19,119 inactive (P) | No listing or delisting date (P) | Symbol, exchange, status |
| Market calendar | Yes, trading host (P) | 1970 to at least 2028 (P) | — | Open, close, half days, settlement |
| Screener (most active, movers) | Yes (P) | Current day | Mostly penny stocks and warrants (P) | Volume, trades, change |
| Paper trading | Yes (D). Read-only calls work (P) | From account start | No dividends, costs or borrow fees (D) | Positions, orders, equity history |

**License.** The Terms and Conditions allow "personal and non-commercial purposes" only. The customer
agreement (V26.2026.07, section 30) says "not to reproduce, distribute, sell or commercially exploit the
market data" without written consent. An app that gives the content to other people needs 30 days of written
notice. Neither text gives a rule on private local storage. My reading, not legal advice: a private cache
for one user is consistent with the terms. **This repository is public, so raw Alpaca data must never be
committed.** Derived statistics such as IC values are the most that belongs here.

**Production access works.** This session ran on the production server. A request that used
`/opt/shortlist/.env` returned HTTP 200.

**Secrets.** On the probe date, `env.py:redact_secrets()` did not cover the headers `APCA-API-KEY-ID` and
`APCA-API-SECRET-KEY`, or the variables `APCA_API_KEY_ID` and `APCA_API_SECRET_KEY`. PR #335 added
them. The probe client replaces the exact key values as well.

## 2. Answers

### Q1. Can it replace the CBOE feed for the options line? Yes, for liquid names

`probe_alpaca_options.py`, 2026-12-24 16:42 UTC, market open (half day). Expiry 1 to 75 days, strike 50% to
150% of the price. "Near" is within 10% of the price. The at-the-money (ATM) spread is the median over
expiries.

| Ticker | Contracts | IV, all | IV, near | ATM spread | Spread ≤ 40% | 30-day IV | IV ÷ realized (252d) | 25-delta skew |
|---|---|---|---|---|---|---|---|---|
| AAPL | 1184 | 64% | 88% | 3.3% | 9 of 9 | yes | 0.78 | 2.6 |
| NVDA | 1188 | 71% | 99% | 1.7% | 9 of 9 | yes | 0.83 | 2.9 |
| JPM | 786 | 58% | 93% | 3.8% | 7 of 7 | yes | 1.13 | 6.3 |
| KO | 486 | 69% | 95% | 6.1% | 7 of 7 | yes | 0.90 | 0.8 |
| CROX | 112 | 67% | 100% | 26.9% | 2 of 2 | yes | 0.85 | −3.6 |
| CHRD | 94 | 56% | 100% | 38.2% | 1 of 2 | yes | 0.85 | 6.2 |
| IPAR | 74 | 59% | 85% | 81.9% | 0 of 2 | yes | 1.04 | abstains |
| CALM | 50 | 62% | 100% | 18.7% | 2 of 2 | yes | 1.46 | −0.7 |
| BRK.B | 982 | **0%** | **0%** | — | — | no | — | — |
| RES | 8 | 62% | 75% | — | — | no | — | — |
| HDSN | 16 | 12% | 0% | — | — | no | — | — |
| RBKB | 0 | — | — | — | — | no | — | — |

- **30-day IV:** 8 of 12 names. The existing delta guard makes the thin names abstain, as designed.
- **Dotted symbols have no IV at all:** BRK.B, BF.B and MOG.A gave 0 of 828 contracts. A build must
  compute the IV itself for these names, or abstain.
- **Why the unfiltered request had no IV:** it returns the first 100 contracts by symbol. All of them
  expired on the same day. Always filter by expiry and strike.
- **Not verified:** the indicative quotes are modified, and there is no second options source here to
  compare them with. The straddle is the least reliable item. The spreads are intraday; the CBOE spreads
  in the 2026-08-24 design are end of day, so the two sets are not comparable.
- **New reference distributions are necessary** for the IV ratio and the skew. Twelve names are not a reference.

### Q2. Do we need a daily IV capture? No

Alpaca has no IV history, but it has daily option bars from early 2024. `probe_alpaca_iv_history.py`
rebuilds one year of 30-day IV from them, with about 17 requests a name.

| Ticker | Days with a value | Median daily change | 95th percentile change |
|---|---|---|---|
| AAPL | 256 of 256 | 2.8% | 11% |
| KO | 256 of 256 | 2.5% | 8% |
| CALM | 212 of 256 | 4.2% | 14% |
| CROX | 210 of 256 | 3.1% | 11% |
| CHRD | 71 of 256 | 5.1% | 14% |
| HDSN | 7 of 256 | 29.7% | 56% |

The rebuilt values are near the snapshot values on the same monthly expiries, one or two days apart: AAPL
22.2 and 21.1, KO 18.5 and 18.1, CROX 42.9 and 43.1, CALM 44.1 and 48.4. Compute the current value and
the history with the same method. Monthly expiries alone can include an earnings report that the 30-day
window does not. A coverage floor is necessary: HDSN printed a "rank 80" from 7 days.

So IV rank can be computed on demand for liquid names. A capture job would add a timer and stored vendor
data, and it would give nothing that the bars do not.

### Q3. Are its adjusted prices a useful cross-check or fallback? Yes, with one trap

`probe_alpaca_prices.py`, 229 names in both universes, 2024-12-02 to 2026-12-23, against the Yahoo cache.

- **Trading days:** identical for all 229 names.
- **126-day return difference:** median 0.001 percentage points, 99th percentile 0.79, maximum 1.70.
- **Splits and spin-offs:** 11 names had one (BKNG 25:1, HON two spin-offs and a reverse split, SPGI, NFLX
  and others). The largest one-day difference on any of them was 5 basis points.
- **Yahoo omits dividends.** Of 1,281 dividends, Yahoo applied none for 8 (ACN twice, AGO twice, CB twice,
  PRGO, and ETN, where the vendors differ by one day). For ETD it applied the special dividend but not the regular one.
- **Alpaca understates some foreign dividends.** It uses the rate after 25% withholding for ACN (1.2225 against
  1.63), PRGO and ETN. So its `all` adjustment understates the total return of Irish issuers.

Neither source is the correct one everywhere. The differences are too small to change a verdict. As a fallback
for a Yahoo block, Alpaca is close to exact, but it starts in 2016.

### Q4. Does it have history for delisted names? Yes. This is the main result

`probe_alpaca_delisted.py`:

- **24 of 24 known dead names have bars**, from 2016 or the start of the listing (RAD starts at 2019-04 with
  this `asof` date, and at 2016 with an earlier one). They include bank failures (SIVB, FRC, SBNY),
  bankruptcies (BBBY, TUP, BIG, JCP) and takeovers (TWTR, ATVI, MON).
- **146 of 150 random inactive exchange-listed symbols have bars.**

`probe_alpaca_pit_universe.py` tests if a past universe can be built without look-ahead. It takes the SEC ticker
file as archived at a date (689 archives, 2017-08 to 2026-12; `edgar/symbology.py` already reads them), and samples
400 issuers. The liquidity cut uses the first month only: price ≥ $5 and ≥ $2M traded a day.

| Date | Issuers in the file | Sample that passes the cut | Of these, gone from SEC's file today | Passing names, scaled to the file |
|---|---|---|---|---|
| 2019-06 | 5,955 | 151 | 43 (28%) | ~2,250 |
| 2021-06 | 9,426 | 175 | 44 (25%) | ~4,100 |
| 2023-06 | 8,215 | 145 | 23 (16%) | ~3,000 |

The committed universes have 80 and 148 names and hold none of the names that are gone. "Gone" also includes a
few issuers that changed their CIK. The gone names with no Alpaca bars are mostly OTC or had stopped
trading before the file date. I found no sign that listed names are absent, but I did not check each one.

**Traps in the data, all seen here:**

1. **Zero-volume filler.** Bars can continue flat after trading stops: SBNY stays at its halt price until 2025-03.
   Cut the series at the last bar with volume.
2. **Reused symbols join two issuers.** SHLD joins Sears to a later fund, and `asof` does not separate them. CHK
   joins the equity before and after bankruptcy. Cut at the first long run of zero volume.
3. **The last close is not the final value.** SIVB stops at 106.04, the close before the failure. OTC prices after
   that are paid. A result must show a sensitivity to the assumed final loss.
4. **The merger list is incomplete before 2020**, so the reason for an exit is often unknown.

5. **The SEC ticker file was frozen until 2019-09.** The archived copies from 2017-08-28 to 2019-09-10 are almost
   identical and hold no listing after about 2016 (SNAP and ROKU are absent). They have no look-ahead, but the
   2019-06 row above describes an older set of companies, and its scaled count is too low.
6. **The first ticker of a CIK can be a note or a preferred share** in copies before 2020-09 (MWR for Morgan Stanley, GSJ
   for Goldman Sachs). `build_cik_to_ticker` takes the first one, so a universe must select by volume.
7. **The Alpaca asset list omits most dead names** (no SIVB, TWTR or BBBY), so it cannot replace the SEC file.

**What this does not give: statistical power.** The composite's IC noise in
`2026-12-23-backtest-broken-series.md` has a part that more names cannot remove. If the IC stays at its committed
value, about 2,000 names over 110 months (2017-09 on) give t ≈ 1.2, which is the t we have now. The gain is
the removal of a known bias, not significance. This estimate is approximate: a wider universe can change both
the IC and the noise.

### Q5. Does it reduce the FMP or Finnhub load? No

Alpaca has no fundamentals, estimates, ratings or insider data. Of the FMP calls for each ticker, only `quote`
and `stock-price-change` overlap. That is 84 calls a day for 42 tickers, against ~550 used and 250 allowed
(`TODO.md`, FMP quota). It does not solve the shortage. Only the `quote` call overlaps on Finnhub.

### Q6. Does its news add to the Finnhub news? No

`probe_alpaca_news.py`, 8 names, 30 days. Every article came from one source, `fiscal.ai`, with no article body.

- Alpaca had 3, 6 and 1 articles for CROX, CHRD and IPAR. Finnhub had 44, 44 and 11.
- For AAPL, KO and JPM, Alpaca covers the full 30 days, but Finnhub stops at its 250-article cap after 6 to 19 days.
  The unmatched items are mostly minor (software updates, bottler notices, holdings notices).
- History starts in 2026-04, so it cannot support a backtest.

### Q7. Could a paper account track the `/deep` calls? `shortlist-calls` is better

| | Paper account | `shortlist-calls` |
|---|---|---|
| Dividends | Not simulated (D) | Included, for the stock and SPY |
| Past calls | Cannot be entered at past prices | Scored from the record |
| Benchmark, horizons, clustering | None | Pre-registered |
| Side effects | Needs orders and an account state | Read-only |

A paper account measures a portfolio, not a call. It adds nothing to the pre-registered test.

## 3. Recommendation

| Rank | Item | Value | Effort | Main risk |
|---|---|---|---|---|
| **Build now** | | | | |
| 1 | **Point-in-time price universe for the backtest, price axes only** (`momentum`, `risk` and their parts) | High. Measures two sub-scores with much less survivorship bias, for free. Removes one reason to pay for data | Medium. One client, one universe builder, one exit rule | A low-power result: t may stay below 2. Fix the pass rules first |
| **Build later** | | | | |
| 2 | Alpaca fallback for dead tickers in `shortlist-calls` | Medium. Lowers `lost_share`, validity rule 1 of the pre-registration | Small after item 1 | It changes a pre-registered data source. Amend the note before any h = 6 result exists |
| 3 | The `/deep` options line on Alpaca | Medium. Restores a finished feature for liquid names | Medium. New parser, computed 30-day IV, new references over ~80 names, and a prompt change that regenerates briefs | Modified quotes; not verifiable here |
| 4 | IV rank in that line | Low to medium | Small after item 3 | Thin names give false ranks without a coverage floor |
| 5 | Fundamental axes on the item 1 universe (reopens `insider-weight` and others) | High | Large. The SEC facts cache is ~3.9 MB an issuer: 4,000 issuers need ~16 GB, and 14 GB is free | Disk. Not tested: SEC facts for dead issuers (SEC refused my generic client name with HTTP 403) |
| 6 | Price fallback when Yahoo is blocked | Low today, because Yahoo works | Small after item 1 | Dividend differences for Irish issuers |
| **Do not build** | | | | |
| — | Daily IV capture | None. The history can be rebuilt | — | — |
| — | Alpaca news, screener lists, FMP or Finnhub relief, paper tracking | None shown | — | — |
| — | Any scored options signal | Ruled out by `options-feed` | — | — |

Item 1 is first because `CLAUDE.md` ranks work that measures the buy verdict first. `ROADMAP.md` says to start the
options feed only when the owner misses the line. If you miss it, item 3 can go first; the feed is ready.

## 4. Short design for item 1

**Order of work.** (a) Write the pre-registration: axes, horizons, the cut, the exit rule, pass rules, one run.
(b) Build. (c) Run once.

**Files**

- `data/alpaca_bars.py` (new): GET-only client for daily SIP bars, paced, all pages or an error.
- `backtest/pit_universe.py` (new): for each year, the archived SEC file, then the price and volume cut from
  trailing bars only. The key is CIK plus ticker, so a reused symbol is two names. It cuts zero-volume tails.
- `backtest/prices.py`: an optional exit rule in `forward_return`. A series that stops exits at its last traded
  close, then earns the SPY return to the end of the window. The default stays off. Today a dead name returns
  `None` and is dropped, which is the bias itself.
- `backtest/signals.py`: a wrapper that returns `None` when a name is not in the universe on that date.
- `backtest/cli.py`: `--universe pit`, allowed with `--source momentum` only.
- `docs/BACKTEST.md`, `docs/ROADMAP.md`, `docs/audits/README.md`.

**Config key.** `backtest.pit_universe`: `min_price: 5`, `min_dollar_volume: 2000000`, `requests_per_minute: 100`.
The pre-registration fixes these values.

**Failure behavior.** No keys: a usage error that names the variables. HTTP 403 or 429, or a missing page: stop,
and do not cache a partial series. An archived SEC file that is not available: stop. The report prints the share of names
that ended, and the result under three final losses: 0%, −30% and −100% for exits that are not known mergers.

**Cost.** Estimate: ~1,000 to 1,500 requests, once, so 10 to 15 minutes at 100 a minute. The cache goes in the gitignored
`.cache/alpaca/`, a few hundred MB. The code must load one ticker at a time, because the server has 1.9 GB of RAM.

**Tests.** Pagination, and refusal of a partial result. The zero-volume cut (SBNY shape). A
reused symbol gives two names (SHLD shape). The exit rule on a stopped series, and an unchanged result with the rule off
(`test_backtest_golden.py`). No look-ahead: later bars must not change an earlier universe.

## Reproduce

```bash
uv run python docs/audits/scripts/probe_alpaca_options.py
uv run python docs/audits/scripts/probe_alpaca_iv_history.py --depth AAPL CROX HDSN
uv run python docs/audits/scripts/probe_alpaca_iv_history.py KO CHRD CALM
uv run python docs/audits/scripts/probe_alpaca_prices.py 2026-12-24      # needs that day's Yahoo cache
uv run python docs/audits/scripts/probe_alpaca_delisted.py
uv run python docs/audits/scripts/probe_alpaca_pit_universe.py /tmp/wayback 2019-06-30 2021-06-30 2023-06-30
uv run python docs/audits/scripts/probe_alpaca_news.py
```

The rows in the inventory that name no script came from single GET requests on the same day.
Docs read: <https://docs.alpaca.markets/us/docs/about-market-data-api>,
<https://docs.alpaca.markets/us/docs/historical-option-data>, <https://docs.alpaca.markets/us/docs/market-data-faq>,
<https://docs.alpaca.markets/us/docs/paper-trading>, the endpoint reference pages,
<https://files.alpaca.markets/disclosures/library/TermsAndConditions.pdf> and
<https://files.alpaca.markets/disclosures/library/AcctAppMarginAndCustAgmt.pdf>.
