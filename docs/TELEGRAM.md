# Telegram bot (`shortlist-bot`)

Drive the screener by chatting instead of maintaining a fixed watchlist. The bot long-polls
Telegram — **no webhook, no inbound ports** — and answers **only** your allowlisted
`TELEGRAM_CHAT_ID`; every other sender is silently ignored.

```bash
uv run shortlist-bot           # starts the long-poll loop (Ctrl-C to stop)
```

> **Run exactly one instance.** Two concurrent `getUpdates` pollers will 409 against each
> other.

## Setup

Install the extras first: `uv sync --extra bot --extra edgar` (`bot` renders the PNG
dashboard; `edgar` is needed for `/deep`).

Both variables live in the repo-root `.env` (copy from `.env.example`), never in
`config.yaml`. The bot picks them up on restart.

```bash
TELEGRAM_BOT_TOKEN=123456789:AAE...   # from @BotFather: /newbot → HTTP API token
TELEGRAM_CHAT_ID=987654321            # your chat id (see below)
```

1. **Create the bot.** In Telegram, message [@BotFather](https://t.me/BotFather), send
   `/newbot`, follow the prompts, and copy the **HTTP API token** into `TELEGRAM_BOT_TOKEN`.
   Telegram's walkthrough:
   [botfather features](https://core.telegram.org/bots/features#botfather) ·
   [bot tutorial](https://core.telegram.org/bots/tutorial).
2. **Find your chat id.** Send any message to your new bot, then open
   `https://api.telegram.org/bot<TOKEN>/getUpdates` in a browser and read
   `result[].message.chat.id`. Alternatively, DM [@userinfobot](https://t.me/userinfobot),
   which replies with your id.

## Commands

| Command | Reply |
|---------|-------|
| `/screen nvda, lmt, msft` | Ranked dashboard (PNG chart + HTML deep-dive), in seconds. Comma- or space-separated, case-insensitive. |
| `/deep tsla` | Same, plus the Claude 10-K research brief (slower — opt-in). |
| `/portfolio` | Re-screens your tracked holdings: exposure weights, sector concentration, per-holding alerts. No arguments. |
| `/explain 13d` | Plain-English definition of a term, gate or flag appearing in these reports. |
| `/add NVDA 12` | Track a holding (shares optional; paste several: `/add NVDA, MSFT, LMT`). |
| `/thesis NVDA <why you own it>` | Record why you own a holding — the only command taking free-text prose. |
| `/hold NVDA <note>` | Log that you saw an alert and chose to keep the position. |
| `/remove NVDA <reason>` | Stop tracking a holding (non-destructive; alias `/sold`). |
| `/help` | Command list (alias `/start`). |

Malformed tickers are dropped **before any API spend**, with a note naming what was ignored.

`/deep` fetches the chain `shortlist --research` uses: `harness_sources` plus each research-only
source (gov contracts, lobbying) whose research context line is enabled. `/screen`, `/portfolio` and `/add` fetch `bot.deep_screen_sources`
(`/add` without FMP).

### How the HTML report is laid out

The reader can be new to finance, so the report gives the answer first and the depth behind taps.
Plain words are in `bot/report/plain.py`; the chat text keeps the short technical labels. A report on
two or more stocks opens with **The calls** and a score table. Then each stock stays together
(`_Stock` in `bot/report/sections.py`), in this order:

1. **The answer.** The call and its confidence, a sentence that says what the call means, the change
   since the last report, the model's reason, what the company does, both sides, the next dates, and the
   finance terms that this text uses. When a gate lowered the model's stance, the card gives that
   reason and the model's takeaway. Otherwise the takeaway is in the research card.
2. **Warnings.** Gates, then warning flags, then the red flags from the filings. Flags in
   `NEUTRAL_FLAGS` show below as "Also good to know". A new flag counts as a warning by default.
3. **What could the stock be worth?** Only for a final Buy or Strong Buy: the trade plan as a price
   line. The card says that the low value is not a floor, and when the price is above "buy below".
   The exact lines of `research/trade_plan.py` stay in a fold (`docs/RESEARCH.md` → The trade plan).
4. **The numbers.** Four questions, each with an answer in words from its sub-scores. The numbers and
   their explanations are behind taps, and missing numbers are on one "No data" line. Only a gain can
   be green: a positive margin or market value is not good news by itself. "Cash growth that the
   price needs" shows when `research.reverse_dcf` is on, the latest FCF is positive and the sector
   does not mask FCF.
5. **The full research.** One closed card with the rest of the brief. Nothing is dropped.

The change since the last report compares the call with the newest earlier brief in the same folder
(`research/phase.py`). When the call changed, it says if the prompt changed too. It never shows a return.

When a brief has a **decision** (`docs/RESEARCH.md` → The decision section), it leads: on the calls strip, in
the PNG pill, in the chat summary and in the first card of the stock. The reason, the dates, the price line and
the comparison with the last report then all come from the decision (`viewmodel.py:LeadVM`), so the page never
mixes the two calls. One line gives the "filings-only call" and says if the two differ. Its full text and its
trade plan are behind a tap.

### What `/deep` evidence looks like here

The HTML attachment carries the brief's grounding layer; the PNG deliberately does not, and
the chunked text fallback carries it only at `Detail.FULL`. Each finding shows its claim, with
the filing quote and the document that verified it behind a disclosure. Four states, and they
are not interchangeable — `research/report.py` is the reference wording, and the two surfaces
must keep saying the same thing:

| State | Shown as | Means |
|---|---|---|
| verified | nothing | the quote was located in one document shown to the model |
| `unverified` | a mark on the item | a quote was offered and could **not** be located, or no quote was given outside *sources of advantage* and *management findings* — the fabrication signal |
| `no filing quote` | a mark on the item | the model declared its own inference. Legal in *sources of advantage* and *management findings* only |
| unknown | nothing | the brief predates verification, so nothing was ever checked — not a failure |

Only the middle two are marked, so a mark stays rare enough to mean something. The two footer counts come straight from the record and are never merged — an unverified claim
means the model quoted something absent from the filing, or gave no necessary quote, and pooling it with declared
inferences destroys exactly that signal.

With `research.durability.enabled`, the HTML attachment also carries the **ROIC persistence**
section, folded under its heading and word for word as `research/durability.py` wrote it. It
is computed from SEC data and the model did not write it. The chat text carries one line.
For a section that is shown it only points to the report, and never gives a shortened reading:
the caveats are part of what the measurement licenses. For one that is not shown it gives the
reason (`docs/RESEARCH.md` → the ROIC-persistence section).

The HTML attachment also folds the computed **Capital allocation** section, and the chat text
carries one line that points to it or gives the reason it is not shown (`docs/RESEARCH.md` →
the capital-allocation section).

With `research.news.enabled`, the HTML attachment carries the **Recent news** section in the research card: linked
third-party headlines the model never saw, labelled as not verified. The chat text lists them
under the same heading at `Detail.FULL` only, and says so when the feed was unavailable
(`docs/RESEARCH.md` → the recent-news section).

With `research.industry.enabled`, the research card carries the **Industry and expectations**
section: an industry read and a guidance table, with the quotes in a fold. The chat text carries
the read and the guidance rows at `Detail.FULL` only (`docs/RESEARCH.md` → the industry and
expectations section).

With an Alpha Vantage key, the HTML attachment also folds the **Consensus estimates** and
**Earnings call** sections, and the chat text lists them at `Detail.FULL` only. When a vendor
source is refused, changes shape or keeps failing, the bot sends one alert message a day until
it recovers (`docs/RESEARCH.md` → Alpha Vantage requests, budget and health).

### Request caps

Soft per-request caps bound reply latency and API cost. Over the cap, the bot runs the first
N and tells you which tickers were not run — never a silent drop.

| Setting | Default | Bounds |
|---|---|---|
| `bot.max_screen` | 10 | Tickers accepted by one `/screen` |
| `bot.max_deep` | 3 | Tickers accepted by one `/deep` (each is two or more Claude calls) |
| `bot.research_phase_budget_s` | 2800 | Wall-clock ceiling for the whole research phase |
| `bot.poll_timeout_s` | 25 | `getUpdates` long-poll seconds |

The bot reuses the exact scorer and report pipeline as the CLI, and the HTTP cache makes warm
re-screens effectively free.

## Holdings and `/portfolio`

Positions live in a **bot-owned `positions.json` store** (gitignored, atomic writes —
`config.yaml: portfolio.store`), not a hand-edited CSV.

- Track with `/add NVDA 12` — shares optional, bulk `/add NVDA, MSFT, LMT`.
- Optionally record `/thesis NVDA <why you own it>`.
- Drop one with `/remove NVDA <reason>` — non-destructive, alias `/sold`.
- `/hold NVDA <note>` logs that you saw an alert and chose to keep the position.

`/hold` and `/remove` append to a **`decisions.jsonl` ledger** (`config.yaml:
portfolio.decisions`). `/remove` embeds the full position record first, so a removal is
recoverable.

`/portfolio` then screens your tracked names and replies with the usual report plus a
**Portfolio** section: position weights, sector concentration, and alerts on any holding that
trips a gate, fires a flag, isn't scored, or comes back as an unknown ticker. There is **no
brokerage sync and no cost basis**.

A portfolio larger than `portfolio.max_holdings` (default **50**) is screened up to the cap
with an explicit "alerts incomplete" warning naming the un-screened tickers.

> **Held-name alerting does not exist.** Nothing watches your holdings between `/portfolio`
> runs: an alert needs a scheduler, and none is built.

## Research kill-switch

To skip the Claude research phase behind `/deep` without redeploying:

```bash
touch research/STOP_RESEARCH     # file-based; persists across restarts
SHORTLIST_NO_RESEARCH=1 ...      # env var; one process
```

See [`RESEARCH.md`](RESEARCH.md) for the research layer itself.

## Deployment

An always-on systemd unit ships at
[`../deploy/shortlist-bot.service`](../deploy/shortlist-bot.service). Setup, the opt-in
`shortlist-accumulate.timer`, and the install script are documented in
[`../deploy/README.md`](../deploy/README.md).
