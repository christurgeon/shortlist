---
name: run
description: >
  End-to-end shortlist screener skill. Invoked when the user asks to screen,
  analyze, or rank tickers — or types /run. Gathers tickers, checks the
  environment, runs `uv run shortlist --json`, then interprets the results:
  ranking, opportunity axis, gates in plain English, null sub-score warnings,
  and coverage gaps.
---

# run

## When to invoke

Trigger phrases: "run the screener", "analyze [tickers]", "screen X,Y,Z", `/run`.

---

## Step 1 — Gather tickers

- If tickers appear in the user's message, use them (comma-separated symbols, e.g. `AAPL,LMT,GEV`).
- If the user says "demo", jump to **Demo mode** in Step 3.
- If no tickers were given, ask before proceeding.

---

## Step 2 — Environment check

Check which API keys are set, in the shell or the repo-root `.env`, without printing their
values:

```bash
for k in FMP_API_KEY FINNHUB_API_KEY SEC_IDENTITY FRED_API_KEY; do
  if [ -n "${!k}" ] || grep -qE "^(export )?$k=[^[:space:]#]" .env 2>/dev/null; then
    echo "$k: set"; else echo "$k: missing"; fi
done
```

| Variable | Source | Impact if missing |
|---|---|---|
| `FMP_API_KEY` | fmp | Analyst-target upside, PEG and some ratios lost; EDGAR and Yahoo still supply the rest |
| `FINNHUB_API_KEY` | finnhub | Insider sentiment (MSPR) and its gate, analyst ratings and news unavailable |
| `SEC_IDENTITY` | edgar | EDGAR source skipped: no 10-K financials, Form 4 trades, filing events or sector |

If **all keys are absent**, offer demo mode rather than running live.  
Sources with missing keys are skipped gracefully — no crash — but their sub-scores will be `null`.

---

## Step 3 — Build and run the command

**Live run:**
```bash
uv run shortlist --tickers <TICKERS> --json
```
Runs the async harness over the sources in `config.yaml: harness_sources`. It recovers `value`, `growth`, and the `risk`
axis from free EDGAR + Yahoo data when FMP gates a symbol. **Do not pass `--provider`**
— it overrides `harness_sources` and would drop the keyless `yahoo` (momentum/risk)
and `finra` (short interest) sources.

**Demo mode** (no keys needed — hardcoded basket `GEV,LMT,SCHW,TMO,GOOGL`, mock data):
```bash
uv run shortlist --demo --json
```
⚠ `--demo` ignores any `--tickers` arg and uses the mock source. Research briefs are not available in demo mode (no real filings).

**Optional flags:**
- `--csv <path>` — write ranked results to a CSV (`rank,ticker,composite,quality,moat,growth,momentum,value,opportunity,insider,risk,upside_to_target,gates,scored,confidence,sic_bucket,piotroski_f,share_count_cagr,net_debt_to_ebitda`; gates are pipe-joined, `piotroski_f` is `won/legs`, `net_debt_to_ebitda` is floored at 0 for net-cash names)
- `--research N` — generate Claude-written 10-K briefs for the top-N names that pass the gates and are scored; requires `claude` CLI on PATH, the
  `edgar` extra and `SEC_IDENTITY` set. Each new brief makes paid model calls, and stderr prints the cost
- `--refresh` — force regeneration of cached research briefs (the cache key is wider than the
  filing accessions — it also folds in a prompt/config fingerprint and a context digest, see
  `research/cachekey.py` — so `--refresh` forces a regen sooner than a natural cache miss would)
- `--no-cache` — disable the HTTP response cache for this run
- `--refresh-cache` — bypass cached HTTP responses and store new ones (it uses FMP quota)
- Omit `--provider` to use the defaults from `config.yaml`

Run from the **repo root** so `.env` is found.

**stdout** = JSON array; **stderr** = provider warnings + research summaries. Capture both.

**Empty-output fallback:** If the JSON result is `[]`, every provider was skipped. Tell the user and offer demo mode.

---

## Step 4 — Interpret the output

The JSON array contains one object per ticker:

```
ticker, composite, quality, moat, growth, momentum, value, opportunity,
insider, risk, upside_to_target, gates[], flags[], sic_bucket, confidence,
scored, thin, piotroski_f, piotroski_f_legs, share_count_cagr,
asset_growth, accruals, shareholder_yield, altman_z, beneish_m,
earnings_surprise_dispersion, earnings_days_since_last_report,
filing_text_similarity, ebitda,
net_debt_to_ebitda (floored to 0 for net-cash names in output),
abstentions[] (when any), analyst_revision{} (when Finnhub has ratings),
events{} (when filing events present),
coverage{} (when a provider had trouble), research_path (if --research used)
```

`pct_to_52w_high`, `max_daily_return` and `vol_scaled_momentum` are also present. They are
backtest-only and feed no score, so do not narrate them.

`risk` is the 7th sub-score (realized volatility + max drawdown, inverted so
safer scores higher). It is displayed but carries weight `0.0`, and is
**excluded from `confidence`/`scored`**. `scored` (above the validity floor),
`confidence` (present-applicable weight ÷ applicable weight), and `sic_bucket`
report sector-aware abstention — `passed` is `not gates and scored`, so a
not-scored name can't rank to the top or be selected for research.

Read the current weights and gate thresholds from `config.yaml` before narrating — do not hardcode values.

**Narrate the following:**

### Ranking
State the top ticker(s) by composite score and identify the leading sub-score(s).

### Opportunity axis
`value` and `momentum` are weighted independently in the composite (value-tilted,
~3:1); `opportunity = max(momentum, value)` is reported but is **display-only**.  
Example: "Momentum (78) is higher than value (65), but value moves the composite more, because its weight is larger."

### Growth
`growth` is a separate sub-score (revenue/FCF/EPS CAGR + revenue-growth persistence) — it measures fundamental compounding, distinct from price momentum and from PEG. Mention it when it materially helps or drags the composite.

### Null sub-scores
If a sub-score field is `null`, it had no data inputs and its weight was redistributed to the remaining components. Call this out explicitly.  
Example: "The insider score was unavailable for XYZ: no Finnhub sentiment and no Form 4 trades. Its weight was redistributed."

### Gates
Translate each triggered gate to plain English, referencing actual thresholds from `config.yaml`:

| Gate key | Plain-English meaning |
|---|---|
| `negative_fcf` | Negative free cash flow, unless revenue growth and its persistence are both high enough to excuse it (`gates.fcf`) |
| `below_min_mktcap` | Market cap below the configured minimum (`gates.min_market_cap` in config.yaml) |
| `over_leveraged` | Net debt/EBITDA above `gates.leverage.max_net_debt_to_ebitda`, or a guarded debt/equity fallback |
| `heavy_insider_selling` | Finnhub insider sentiment (MSPR) below the configured floor (`gates.min_insider_sentiment`). MSPR counts all insider share movements, including grants and shares withheld for tax, so do not say that insiders sold heavily without checking the Form 4 trades |

A gated ticker still ranks by composite, but `passed` is false and `--research` skips it.

Flags are advisory and never change a score. Look up each one in `docs/SCORING.md` → Gates vs flags.

### Standouts
1–2 sentences on the top name with specific score reasoning.

### Coverage gaps
Read the `coverage` block, which is present when a provider had trouble. It has `providers` (a status
for each source), `unavailable` (the empty outputs) and usually a `note`. Do not infer the cause from a null score.
The same facts print to stderr under `Coverage notes`.

| Status | Meaning | Action |
|---|---|---|
| `gated_402` | The free FMP plan does not serve this symbol. Not a bug | None. Only a paid plan changes it |
| `rate_limited_429` | The request limit is used up. The symbol itself is fine | See below |
| `empty` | The source answered with no usable data | None |
| `error` | Another failure, such as a timeout | Read the stderr warning, then run the ticker again |

**`gated_402`:** EDGAR and Yahoo still supply `fcf_yield`, `pe_vs_history`, `growth` and `risk`, so the
name usually has a `value` score. Only `upside_to_target` and PEG stay empty, because only FMP has them.
Narrate this as recovered coverage, not as a gap. If `growth` is also `null`, the name probably has no
XBRL 10-K financials, for example a recent IPO or a Form 20-F filer.

**`rate_limited_429` on `fmp`:** the free plan has a limit per minute and a limit of 250 calls a day.
To find which one applies, run one affected ticker again after about 60 seconds.

- If it succeeds, the cause was the limit per minute. Run the rest in smaller batches.
- If it fails again with 429, the daily quota is used up. Wait for the reset, or use a paid plan.

### Research briefs (only with `--research`)
Read the file at `research_path`. Report the screening call and its conviction, the bull and bear case,
the main risks and what would change the call.

- If a gate lowered the call, say so. The brief names the gate and the stance that the model gave.
- Say which claims are marked "unverified": their quote was not found in the filing, or they have none.
- The call is screening triage, not advice. Its accuracy is not proven, so do not present it as a forecast
  that works. `docs/BACKTEST.md` → Scoring `/deep` calls.
- A gated name gets no brief here. The Telegram command `/deep TICKER` researches it anyway.

---

## Score reference

What each sub-score is built from: `docs/SCORING.md` → The seven axes. Weights and thresholds:
`config.yaml`. Read both before narrating; do not quote numbers from memory. `risk` ships at
weight `0.0` because it measured anti-predictive, so never present a high risk score as a
reason to buy.

---

## Edge cases

- `SEC_IDENTITY` unset → `edgar` skipped; growth, sector handling and the Form 4 part of `insider` lose their data. Mention this.
- `--research` requested but `claude` CLI not on PATH → screener warns on stderr and continues without briefs.
- `--research` skips gated and not-scored tickers regardless of their rank.
- Banks and insurers (e.g. SCHW) have a blank `moat` and fewer `quality` inputs by design. Read `abstentions[]` and say so.
- Margins and returns are stored as fractions (0.42 = 42%) — don't re-convert when narrating.
