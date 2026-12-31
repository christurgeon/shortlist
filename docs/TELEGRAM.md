# Telegram bot (`shortlist-bot`)

Drive the screener by chatting instead of maintaining a fixed watchlist. The bot long-polls
Telegram — **no webhook, no inbound ports** — and answers **only** you (`TELEGRAM_CHAT_ID`), and
one group if you allow it (see [In a group](#in-a-group)). It ignores every other sender without a reply.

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
| `NKE` (a ticker alone) | The company name and two buttons: "Quick score" and "Full research", and "Open report of <date>" when there is one. Nothing runs before a tap. |
| `/deep tsla` | Full research, up to 3 stocks (several minutes): one chat message, then the HTML report. |
| `/screen nvda, lmt, msft` | Quick score in seconds: a score table, then the HTML report. |
| `/ideas` | Stock ideas on a schedule: `on`, `off`, `daily`, `weekly`, a number of days, or `now`. |
| `/market` | The 12 numbers of `shortlist-world`, their dates, the change in a month and a year, and what a rise or a fall usually means. The [usage rules](https://pages.stern.nyu.edu/~adamodar/New_Home_Page/datahistory.html) of the extra return from stocks permit its use, so a group gets it too. |
| `/recent`, `/recent nke` | Opens a saved `/deep` report again, with no new work. |
| `/status` | Research ready or paused, the requests that run or wait, and a used-up analyst data limit. |
| `/explain 13d` | Plain-English definition of a term, gate or flag appearing in these reports. |
| `/help` | Command list (alias `/start`). |

Lists are comma- or space-separated, and case does not matter. The bot registers this menu with Telegram at startup.

Each command is one entry in `bot/commands.py`: its texts, where it works, who can use it and what it runs. `/help`, the menu and
the permission check read that entry. To add a command, add an entry there and a row here.

Malformed tickers are dropped **before any API spend**, with a note naming what was ignored.

`/deep` fetches the chain `shortlist --research` uses: `harness_sources` plus each research-only
source (gov contracts, lobbying) whose research context line is enabled. `/screen` fetches `bot.deep_screen_sources`.

### How the chat answer works

`bot/chat.py` builds each message once and renders it twice: as a Telegram rich message, and as the
plain text that replaces it when Telegram refuses the rich one. The plain text gives a typed command for
each lost button, except the reminder.

- One message shows the progress and then becomes the answer. Open text: the call, the confidence, the
  price, the meaning of the call and the first "wrong if". A rule that replaced the model's call, missing
  evidence and skipped research are also open text. Folds: "Why", "Warnings", "The numbers", "What to watch next".
- The score image comes only with two or more stocks.
- A tap passes the same allowlist as a message, and its data is checked again. A tap for a job that waits or
  runs starts nothing.
- `/deep` saves its HTML as `<research.output_root>/<TICKER>/<date>.report.html` for each researched stock.
  `/recent` lists the newest 10.

### Saved jobs and reminders

`/deep` and `/screen` are jobs in `bot.jobs_db` (`bot/jobs.py`). One job runs at a time, in a child process
(`python -m shortlist.bot.job`), so quick commands answer while it runs and its memory returns to the server.

- At most 5 jobs run or wait. A further one is refused and not saved. A `/screen` goes before a waiting
  `/deep`. A stock that already waits or runs in a job of the same kind starts nothing.
- A restart keeps the jobs that wait. A job that was interrupted or crashed runs again once, in the same chat
  message. Saved briefs make the second run cheap. After two failures the message offers "Try again".
- An answer is saved before it is sent. If Telegram is not reachable, the bot sends it after the current job, for one day,
  without new research. The HTML report is not sent again: use `/recent TICKER`.
- Messages that arrive while the bot is off run at the next start. The first start with a new file drops them.
- "Remind me after earnings" appears when a data service gives an expected results date. Companies can move it.
  The day after that date the bot sends one message with a "Full research" button. It never starts the research by itself.
- A damaged file is moved to `<file>.damaged`, and the bot tells you that the waiting requests are lost. If the bot cannot use the
  file (for example, a full disk), it says so and tries again after 15 minutes.

### Limits

- **AI service.** When Claude reports its usage limit, `/deep` pauses until one minute after the reset time in the
  message, or for one hour without a readable time. The pause uses no attempt, and `/screen` continues. The answer after a
  pause is a new message, because an edit makes no sound. A job that waited one day fails with "Try again". With two or more
  stocks, the finished ones are delivered and the others are named. A lost login does not pause: the answer names it.
- **Data service.** When FMP refuses a stock because of its request limit, the chat names the missing scores.
- **Run again** says "Nothing new" when the brief and the decision both come from the cache.
- A refused tap shows a pop-up. `/status` shows the pause and the queue.

### In a group

1. Add the bot to the group. Keep its privacy mode on and do not make it an administrator, so that Telegram sends it only commands.
2. Send `/allow` in the group. Only the owner can do this. A new `/allow` in another group replaces the first one.
   Send it again if Telegram changes the group into a supergroup, because the group then has a new id.

- **Who asks:** Telegram puts the user id of the sender in each message and each tap (`caller_of` in `bot/telegram.py`), and a
  sender cannot change it. The job keeps this id and the chat, so the answer goes to the chat where the request was made.
- **Limits:** `bot.user_day_limit` and `bot.group_day_limit` in `config.yaml` count stocks for each UTC day. The owner has no
  limit. A failed request does not count. Reuse of a saved brief on the same day does count.
- Each person in the group can open the saved reports and see `/status`. Alerts, update messages and stock ideas go only to the owner.
- Commands need the slash in a group. `/help` shows only what works in that chat for that person. To stop the use, remove the bot from the group.

### The idea feed

The feed sends at most `ideas.max_ideas` stocks that can be worth a `/deep`. It is on by default, once a day: `/ideas off` stops it, and
`ideas.enabled` sets the default. An idea is
a lead, not a buy signal, and no test shows yet that the ideas do better than the market. One run
makes no FMP call and one small Claude call (step 5), and never starts a `/deep`.

1. **Two lead sources** (`ideas/leads.py`):
   - *Results:* profit and sales were clearly above the forecast in the last `results_days` days (Finnhub),
     and the stock did better than SPY since then (Alpaca prices). After results that came when the market was closed for
     the day, the count starts at that close.
   - *Public interest:* the Wikipedia page of the company has at least `min_interest` times its expected views: its normal
     number times the change that all companies had. The middle day of the week counts. Wikidata gives the page of each ticker.
2. **Cheap checks** (`ideas/find.py`): price, traded value, a main US exchange, a recent 10-K and no
   filing about a sale of the company. A company that makes an offer for another one stays in.
3. **The normal score** without FMP. A stock must pass the hard filters and reach `min_score`. A score without SEC
   financial statements does not count, because the hard filters did not see the numbers.
4. **The choice:** a stock with both reasons first, then the higher score; one place for each source, one
   stock per industry, and at most one company above $200 billion.
5. **The news** (`ideas/sale_check.py`): Claude reads the headlines of the chosen stocks and says which company is
   being sold. Such a stock leaves the list, and the next one is checked in one more call. Without a clear answer, the
   message names the stocks that it could not check.

The text comes from fixed sentences and computed numbers (`bot/idea_chat.py`). WallStreetBets talk
is only a warning. A source that fails is named in the message, so an outage does not look like a quiet week.

- The feed works only in the private chat of the owner, not in a group. A sent stock, and a stock with a new `/deep`
  report, does not come again for `cooldown_days`.
- A run takes about 3 to 7 minutes, and a `/deep` that comes in the meantime waits for it.
- `state/ideas.json` holds the schedule. `state/ideas.jsonl` holds each stock that passed, sent or not, with its
  price and the SPY price, so that a later test can compare the two groups. A stock that the headlines removed is not in it.
- The feed needs `FINNHUB_API_KEY`, `SEC_IDENTITY` and the Alpaca keys (`APCA_API_KEY_ID`, `APCA_API_SECRET_KEY`).
  With the optional `WIKIMEDIA_CONTACT` (a URL or an email), Wikipedia allows more requests, so a run is some minutes shorter.

### How the HTML report is laid out

The reader can be new to finance, so the report gives the answer first and the depth behind taps.
Plain words are in `bot/report/plain.py`. Below, "chat text" is `render_text`, which the bot sends only when a
file fails; it keeps the short technical labels. A report on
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

One visual rule covers each tap: a raised row with an arrow opens, and flat content does not react
(`bot/report/html.py:_CSS`). The page uses the phone's own font and loads nothing from the network.

The change since the last report compares the call with the newest earlier brief in the same folder
(`research/phase.py`). When the call changed, it says if the prompt changed too. It never shows a return.

When a brief has a **decision** (`docs/RESEARCH.md` → The decision section), it leads: on the calls strip, in
the PNG pill, in the chat answer and in the first card of the stock. The reason, the dates, the price line and
the comparison with the last report then all come from the decision (`viewmodel.py:LeadVM`), so the page never
mixes the two calls. One line gives the "filings-only call" and says if the two differ. Its full text and its
trade plan are behind a tap.

### What `/deep` evidence looks like here

The HTML attachment carries the brief's grounding layer; the PNG deliberately does not, and
the plain text carries it too. Each finding shows its claim, with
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
under the same heading, and says so when the feed was unavailable
(`docs/RESEARCH.md` → the recent-news section).

With `research.industry.enabled`, the research card carries the **Industry and expectations**
section: an industry read and a guidance table, with the quotes in a fold. The chat text carries
the read and the guidance rows (`docs/RESEARCH.md` → the industry and
expectations section).

With an Alpha Vantage key, the HTML attachment also folds the **Consensus estimates** and
**Earnings call** sections, and the plain text lists them. When a vendor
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
| `bot.jobs_db` | `state/jobs.sqlite` | The file with saved jobs, reminders and the Telegram offset |
| `bot.poll_timeout_s` | 25 | `getUpdates` long-poll seconds |

The bot reuses the exact scorer and report pipeline as the CLI, and the HTTP cache makes warm
re-screens effectively free.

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
