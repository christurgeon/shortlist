# Scoring (`scoring.py`)

How a `TickerSnapshot` becomes a ranked `ScoreCard`. See [`../README.md`](../README.md) for
the overview, [`BACKTEST.md`](BACKTEST.md) for how a leg is validated and
[`ROADMAP.md`](ROADMAP.md) for ideas not yet built.

> **Design premise.** The composite is part of the buy verdict, so it must earn its weights
> on forward returns (`CLAUDE.md` → Design premise). New scoring legs are gated hard on
> reproducible cross-universe rank IC — not added on hope. Disabling a leg that can't earn
> its slot is a win, not a regression.

## The seven axes

Seven sub-scores, each 0–100. Every metric is normalized over a configurable `[low, high]`
band in `config.yaml`, so tuning never requires a code change.

| Axis | Weight | Built from |
|---|---|---|
| **Quality** | 0.18 | ROE, net margin, interest coverage, leverage (inverted) |
| **Moat** | 0.18 | Gross-margin level + 5y stability + persistent ROIC (excess returns) |
| **Growth** | 0.135 | Revenue / FCF / EPS CAGR + YoY growth persistence |
| **Value** | 0.22 | FCF yield, P/E vs own 5y median, upside to analyst target, PEG |
| **Momentum** | 0.08 | Price vs 200DMA, 6m relative strength vs SPY, residual momentum |
| **Insider** | 0.135 | Net Form-4 flow (scaled by market cap) + insider sentiment |
| **Risk** | 0.0 | Realized volatility + max drawdown, both inverted (safer scores higher) — **displayed, not weighted** |

Notes that matter:

- **`roic` is a `moat` leg only** — it is not part of quality.
- **`eps_revision` is a momentum leg with no scored source.** The leg is always empty and its
  weight goes to the other legs. Alpha Vantage estimates feed only a `/deep` display section;
  a scored leg needs a pre-registered cross-universe test first.
- **PEG scores only with a positive PEG and a positive P/E.** Shrinking earnings make PEG ≤ 0,
  which the inverted band would clamp to 100; a loss-maker with shrinking losses makes a
  positive PEG out of two negatives. Either way the leg abstains.
- **Value survives FMP gating.** FCF yield and P/E-vs-history are recoverable from free EDGAR
  + Yahoo data; only analyst-target upside and PEG genuinely require FMP.
- **Risk is displayed, not weighted.** The sub-score is still computed and shown (report, CSV,
  `/deep`), but `weights.risk` is `0.0`: its standalone cross-sectional rank IC was negative on
  both committed universes at every horizon
  ([`audits/2026-09-25`](audits/2026-09-25-risk-tilt-disable.md)), and a test with dead names was
  inconclusive ([`audits/2026-12-25`](audits/2026-12-25-pit-price-universe-verdict.md)). It stays sector-neutral,
  never masked, and excluded from `confidence`.

## The composite

**Value and momentum are weighted independently** (default value 0.22 / momentum 0.08 —
value pulls ~3× momentum), so undervaluation drives the ranking rather than price trend.

`ScoreCard.opportunity = max(momentum, value)` is retained for **display only** and does not
feed the composite.

When a sub-score has no inputs it is **excluded and its weight redistributed** — never
silently zeroed, which would penalize a name for a data gap.

> The default weights are a defensible prior, **not a fitted result**. See
> [`BACKTEST.md`](BACKTEST.md) and the verdicts in [`audits/README.md`](audits/README.md).

## Gates vs flags

**Gates are hard rules.** A gated name sets `passed = false`. It still appears in the ranked
table, shown in red with the gate named in the Flags column, but `--research` skips it
(`/deep` still researches a gated name you ask for by name). The brief's screening call also treats a gate as a ceiling (see `RESEARCH.md` → The screening call).

| Gate | Trips when |
|---|---|
| `below_min_mktcap` | Market cap under `gates.min_market_cap` (default **$300M**) |
| `negative_fcf` | Negative free cash flow — **stage-aware**, excused when revenue CAGR *and* persistence both clear their bar |
| `over_leveraged` | Net-debt/EBITDA above 4.0 when EBITDA is usable, else an artifact-guarded D/E fallback above 5.0 (`gates.leverage`) |

The `over_leveraged` D/E fallback abstains on equity distortion and only trips plausible
leverage when interest coverage is also weak — this deliberately spares thin-equity buyback
compounders. Both leverage and FCF gates are config-gated (`gates.leverage` / `gates.fcf`,
both ON) and pinned by `tests/test_gate_backcompat.py`.

**Flags are advisory.** They annotate a name and **never** touch `passed`, `composite` or
`scored`.

| Flag | Meaning |
|---|---|
| `crowded_short` | Elevated short interest (keyless FINRA source) |
| `value_trap` | Cheap **and** weak on quality/growth; optional Piotroski-style refinement |
| `falling_knife` | Cheap **and** below the 200-day average **and** behind SPY over 6 months by at least `flags.falling_knife.max_rel_strength_6m`. Cheap means the value sub-score reaches `flags.falling_knife.min_value_score` both with and without `upside_to_target`, which rises as the price falls while targets lag. SPY is the benchmark for every sector, so a sector rotation can fire it sector-wide. Abstains on any missing input |
| `cash_burn` | Any negative FCF, fired regardless of whether the gate was excused |
| `altman_distress` | Altman (1968) Z below `flags.altman_distress.max_z` (1.81). EDGAR balance sheet, latest fiscal year, today's market cap. Abstains for banks, insurers and REITs (`altman_z` is a masked leg) and when the balance instant is not the latest fiscal-year end |
| `beneish_manipulation` | Beneish (1999) 8-variable M above `flags.beneish_manipulation.min_m` (−1.78; −2.22 is the 5-variable model's cutoff). EDGAR statements of the two newest fiscal years, which must be about a year apart and share their ends across the income, balance and cash-flow statements. One concept per input covers both years; expense signs are normalized. Approximations: TATA is the cash-flow form, (continuing net income − continuing CFO) / assets, so stock-based compensation and impairments lower M and asset-sale gains raise it; AQI counts no securities; DEPI uses D&A; SG&A falls back to selling and marketing plus G&A. Fast growers (SGI) and acquirers (SGI, AQI) fire it without manipulation. Abstains for banks, insurers and REITs (`beneish_m` is a masked leg) and on any missing or non-positive input, including a filer with no long-term-debt line (it never imputes zero debt). Harness only: the backtest extractor does not compute it. `/deep` shows M and its largest upward terms |
| `dilution` | Persistent net share issuance |
| `insider_cluster_buy` | Multiple insiders buying together. Needs `insider.conviction` |
| `planned_sale` | Sales under a pre-arranged 10b5-1 plan |
| `insider_net_disposal` | Finnhub insider sentiment (MSPR), mean of about six months, below `flags.insider_net_disposal.max_sentiment` (−0.60). MSPR counts all share movements, such as tax withholding and gifts, so it is not proof of selling. It was a gate until a test showed that the names it removed did not do worse ([`audits/2026-12-24`](audits/2026-12-24-insider-prereg.md)) |
| `risk_off_regime` | Leveraged name during a FRED-detected risk-off regime. Needs `FRED_API_KEY` |
| `social_hype` / `news_spike` | WSB / Finnhub mention-volume spikes |
| `filing_text_change` | Large YoY 10-K/10-Q rewrite (Lazy-Prices signal). **Disabled:** nothing produces its input |
| `activist_13d`, `passive_13g` | A fresh filing of that type on the company exists |
| `recent_8k` | A fresh 8-K carrying a material-event item (1.01–1.03, 1.05, 2.01, 2.03–2.06, 3.02, 3.03, 5.01). Earnings (2.02), officer (5.02), 7.01, 8.01 and 9.01 8-Ks do not count: nearly every name files them in 90 days. Form 144 is not a flag for the same reason |
| `late_filing`, `shelf_offering`, `sec_comment_letter` | A fresh NT 10-K/10-Q, S-3/424B5 shelf, or SEC staff comment letter exists |
| `restatement_8k`, `auditor_change`, `listing_deficiency` | A fresh 8-K carrying item 4.02, 4.01 or 3.01 |

Gate and flag names are declared in `scoring.py` (`KNOWN_GATES` / `KNOWN_FLAGS`). CI
compares the emitted names with these sets and fails if a name is emitted without being
declared **and** documented in `bot/glossary.py` — so every flag has an `/explain` entry.
The flag rules and their order are in `_FLAG_RULES`.

## Sector-aware abstention

For businesses whose metrics don't apply — banks and brokers, insurers, REITs — the
structurally-undefined legs (gross margin, FCF yield, ROIC, leverage) **abstain** instead of
being averaged into a misleading number, and the false-positive `over_leveraged` /
`negative_fcf` gates are suppressed.

Detection is SIC-based: `EdgarSource` → `m.sic` → `sectors.py:resolve_bucket`, over
config-ordered ranges. An **unknown** sector is a bit-identical no-op — scored exactly as
before.

Each card carries:

| Field | Meaning |
|---|---|
| `sic_bucket` | The resolved sector bucket |
| `confidence` | Data completeness over *applicable* components |
| `scored` | False when too little valid signal survives |
| `abstentions` | Which legs were masked and why |

**`passed` = `not gates and scored`** — an unscored name can neither pass nor rank, and
rankings demote not-scored names. All four fields appear in `--json`; `scored` and
`sic_bucket` are also CSV columns.

v1 *masks* inapplicable legs. Sector-specific *recalibration* of the surviving ones is future
work, so treat cross-sector composites as directional. Configure via `config.yaml: sectors`
and `validity`.

### The composite floor

`validity.min_composite_components` (**ON**, default `1`) is a bucket-independent floor on
`scored`: a composite must rest on at least one real sub-score, and `risk` does not count
toward it. Without it, a name in the `unknown` sector bucket with every sub-score empty
could still post a composite.

It is a **count, not a weight threshold**: a name scored on momentum alone has very low
confidence but is legitimately scored, so no weight floor separates the two cases. No-op
when the key is absent. Pinned by `tests/test_scoring_composite_floor.py`.

## Optional legs

Config blocks, **OFF unless noted** — byte-identical output when absent.

| Leg | Config key | Status | Note |
|---|---|---|---|
| Residual (de-betaed) momentum | `momentum.residual` | **ON** | The only optional leg that passed the cross-sectional test |
| Share-count-aware quality + true diluted-EPS growth | `quality.dilution` | OFF | Unfitted prior; a `share_count` backtest axis measures it |
| Asset growth (inverted, Cooper-Gulen-Schill) | `quality.earnings_quality.asset_growth` | OFF | No cross-sectional edge measured |
| Accruals (inverted, Sloan) | `quality.earnings_quality.accruals` | OFF | Killed on evidence — [`audits/2026-07-12`](audits/2026-07-12-accruals-leg-disable.md) |
| Shareholder yield | `value.shareholder_yield` | OFF | Boudoukh et al. (2007); [`ROADMAP.md`](ROADMAP.md) → Literature |
| Insider conviction (cluster/role/10b5-1) | `insider.conviction` | OFF | One-directional — can only raise `insider` |
| SUE / earnings-surprise drift | `momentum.sue` | OFF | Measurement pre-registered: `docs/audits/2026-12-14-sue-alphavantage-prereg.md` |

## Reading the output

The composite ranks **business quality + value**, with momentum as a lighter tilt. It is
**portfolio-blind**: a name can top the screen on merit and still be a poor *addition* if it
doubles an exposure you already hold. Use the ranking to surface candidates; use your own
allocation judgment to decide what actually goes in.

The bot's `/portfolio` closes part of that gap — it re-screens what you own and reports
exposure and sector concentration alongside the same scores. See
[`TELEGRAM.md`](TELEGRAM.md).

A `coverage` diagnostic (`coverage.py`) annotates every card with per-source fetch status and
null fields, so a low sub-score can always be distinguished from a missing one.
