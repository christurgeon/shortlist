# Deploy units

Systemd units for shortlist's background jobs, plus the installer that wires them up.

- **`shortlist-bot.service`** — the always-on Telegram bot. The installer only
  restarts it; the unit itself is a [manual install](#manual-install).
- **`shortlist-update.{service,timer}`** — installs each new version of `main` (see [Automatic updates](#automatic-updates)).
  Generated and enabled on every deploy.
- **`shortlist-accumulate.{service,timer}`** — optional daily snapshot capture for the
  backtest. Samples only, **disabled by default**; the installer generates its own units
  when enabled (see [Snapshot accumulation](#snapshot-accumulation-disabled-by-default)).
  The installed unit first runs `shortlist-accumulate av-earnings --max-calls 10`, which fills
  the SUE backtest's Alpha Vantage earnings histories; a failure there does not stop the capture.
  It then runs `shortlist-accumulate prune-cache`, which deletes old `yahoo` and `finra` cache
  files, and filings that edgartools downloaded more than 3 days ago to `~/.edgar/_tcache`. They download again when needed. Run it with `--dry-run` in a checkout to see what it would delete.
  After the capture it runs `shortlist-accumulate check-sources`, which finds a source that changed its
  format or stopped (`data/source_check.py`). The bot sends the alert.
- **`shortlist-forecast.{service,timer}`** — the hidden EPS forecast panel, nightly at
  19:00 UTC, so its one-hour limit ends before the 21:30 capture. Generated and enabled on every
  deploy, even after a manual disable: the off switch is `forecast.enabled` in `config.yaml`. It writes to `forecast.output_root`
  (`~/.local/share/shortlist/forecasts`), which holds two years of test records. A cron job of
  chris backs it up nightly to the private `christurgeon/vps-backups` repo
  (`/home/chris/vps-backups/backup.sh`), together with the `/deep` records in `research/`.
  It exits 1, and so alerts, only when a ready target waited 21 days or errors repeat on 3
  runs. Read a few dry runs first: `shortlist-forecast inputs JPM`.
- **`shortlist-world.{service,timer}`** — daily economic and market numbers, at 22:35 UTC. Generated and
  enabled on every deploy; the off switch is `world.enabled` in `config.yaml`. It appends to
  `world.output_root` (`~/.local/share/shortlist/world`). `shortlist-world status` prints each number and its
  age. A source that changes its format, stops or refuses us causes a bot alert (`shortlist/source_health.py`).
  The unit fails only when all sources fail.

---

## Turnkey install

```bash
sudo bash deploy/install_opt_shortlist.sh
```

Syncs the repo to `/opt/shortlist`, builds the venv (`--extra bot --extra edgar`), installs
units, and restarts the bot. Idempotent. Runs as whoever invoked `sudo` (`SUDO_USER`) by
default — override with `SHORTLIST_USER`/`SHORTLIST_DEST`/`SHORTLIST_SRC`:

```bash
sudo SHORTLIST_USER=deploy SHORTLIST_DEST=/opt/shortlist bash deploy/install_opt_shortlist.sh
```

Runs as a **normal login user**, not the `oracle` service account, so the `claude` CLI
behind `/deep` keeps its auth in that user's `~/.claude`.

**If a step fails**, the installer prints `DEPLOY FAILED ... during: <stage>` on stderr and
exits nonzero. It aborts before the bot restart on purpose — a running bot keeps serving
its old code — but `/opt/shortlist` may already be modified, and `Restart=always` means a later
crash or reboot would pick up the untested tree. Fix the
cause and re-run, or roll back: `cd /opt/shortlist && sudo git checkout -- .`

## Automatic updates

Every 10 minutes, except in the hours in which the forecast and the capture start, `shortlist-update`
(`bot/update.py`) looks at `main` on GitHub. It runs as the user of the bot, without root.

1. It installs the newest commit only when CI passed on it, and no request, forecast, capture or world-data job runs.
2. A change in `deploy/` (Markdown files excepted) is not installed: it can need root. The bot sends the install command once.
3. It moves the checkout to the commit, runs `uv sync --frozen` and the smoke test, and then stops the bot
   process. systemd starts the bot again. No request starts during this time.
   The smoke test (`shortlist --demo`) must never write to `state/`, or each update changes live data.
4. If a step fails, or the new bot gets no answer from Telegram in 3 minutes, the previous commit comes back. That version is not
   tried again, but the next one is.
5. The bot sends one message with the version and the change titles, or with the failure.

Turn it off with `touch /opt/shortlist/state/STOP_UPDATE`, and on again with `rm`. What it remembers is in
`state/update.json`. Logs: `journalctl -u shortlist-update.service`. Local changes in `/opt/shortlist` stop the updates.

The installer adds the drop-in `shortlist-bot.service.d/10-shortlist.conf` with `Restart=always` and
`OOMPolicy=continue`. `systemctl stop` still stops the bot.

## Updating after a code change

The timer does this. Use the installer for a change in `deploy/`, or to install at once.

```bash
cd /path/to/shortlist && git checkout main && git pull
sudo bash deploy/install_opt_shortlist.sh
```

The deploy is an editable install (`/opt/shortlist/.venv` points back at
`/opt/shortlist/src`), so an update is just "sync the tree, re-sync deps." Re-running the
installer does both and is idempotent.

On the VPS, `/opt/shortlist` is itself a git checkout of `origin/main`, so deploy in place:

```bash
cd /opt/shortlist && sudo git pull && sudo bash deploy/install_opt_shortlist.sh
```

After every deploy, run `git -C /opt/shortlist log --oneline -1` and grep `/opt/shortlist/src`
for a symbol that you just added. `tests/test_deploy_units.py` pins the installer's behaviour.

| Change | Needs |
|--------|-------|
| Python source | rsync only — editable install is live immediately |
| `pyproject.toml` / `uv.lock` | re-run installer (`uv sync`) |
| `config.yaml` | rsync (re-run installer) |
| systemd unit edits | re-run installer (rewrites + `daemon-reload`s); `shortlist-bot.service`: manual, except its drop-in |
| API keys / `claude` CLI availability | `systemctl restart shortlist-bot.service` |

Caveats:

- **Running the installer from inside `/opt/shortlist`** makes `SRC == DEST`. It detects
  this and skips the rsync rather than copying the tree onto itself — correct only if you
  `git pull` first. Verify with `git -C /opt/shortlist log --oneline -1`.
- rsync has **no `--delete`**, so a renamed/removed source file leaves a stale copy. On the
  supported `git pull` path this cannot happen — git removes deleted files itself. Only a
  deploy from a *separate* checkout needs clearing, and only from that checkout:
  `sudo rm -rf /opt/shortlist/src && sudo bash /path/to/checkout/deploy/install_opt_shortlist.sh`.
  **Never run that from inside `/opt/shortlist`** — `SRC == DEST` skips the rsync (above), so
  the `rm -rf` deletes the only copy of `src/` and nothing restores it.
- Its excludes for `/research/` and `/state/` are **anchored** with a leading `/`; unanchored
  they'd also match `src/shortlist/research` and ship a broken wheel.

## Manual install

For a host other than the VPS defaults, edit `WorkingDirectory`/`ExecStart`/`User` in
`shortlist-bot.service` (defaults: `/opt/shortlist`, `/opt/shortlist/.venv/bin/shortlist-bot`,
`oracle`) to match, then:

```bash
sudo cp deploy/shortlist-bot.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now shortlist-bot.service
journalctl -u shortlist-bot.service -f
```

The installer generates every other unit inline, and does not install this one. For one changed
setting on a host with its own `User` or `PATH`, use `sudo systemctl edit shortlist-bot.service`.

To enable `/deep`'s research brief under a manual unit, run it as a normal login user (not
`oracle`) with that user's `HOME`/`PATH`, matching what the installer sets up:

```ini
User=<login-user>
Environment=HOME=/home/<login-user>
Environment=PATH=/opt/shortlist/.venv/bin:/home/<login-user>/.local/bin:/usr/local/bin:/usr/bin:/bin
```

Without it, `shutil.which("claude")` returns `None` under systemd's minimal default `PATH`
and `/deep` silently degrades to "research skipped" (`/screen` still works either way).

## Required environment variables

Set in the repo-root `.env` (gitignored):

| Variable | Purpose | Required |
|----------|---------|----------|
| `TELEGRAM_BOT_TOKEN` | Bot auth | Yes |
| `TELEGRAM_CHAT_ID` | Allowlisted chat/channel ID | Yes |
| `FMP_API_KEY` | Ratios, analyst targets, PEG | Recommended (free tier: ~19 tickers/day) |
| `FINNHUB_API_KEY` | Insider sentiment, analyst ratings, news | Recommended (free tier OK) |
| `SEC_IDENTITY` | SEC EDGAR fair-access header (e.g. `you@email.com`) | Recommended |
| `FRED_API_KEY` | Macro regime overlay | Optional |

A missing key degrades gracefully — the affected source is skipped and the gap shows up
in the report's coverage section.

## Research phase (`claude` CLI)

`/deep` needs the `claude` CLI on `PATH`, authenticated (`claude --version` works), and the
`[edgar]` extra (`uv sync --extra edgar`). Missing either skips the research phase; the
reply says so.

**Kill-switch**, without redeploying:

```bash
touch research/STOP_RESEARCH        # persists across restarts
SHORTLIST_NO_RESEARCH=1 shortlist-bot   # one process only
```

## Failure alerts

`shortlist-alert-failure.sh` sends a redacted Telegram alert when a unit fails. The
installer installs `shortlist-alert-failure@.service` unconditionally; wire any unit to it
with:

```ini
[Unit]
OnFailure=shortlist-alert-failure@%n.service
```

`shortlist-accumulate.service`, `shortlist-forecast.service` and `shortlist-update.service` carry this today.

---

## Interactive bot

`shortlist-bot` is an always-on Telegram bot (`Type=simple`, `Restart=always`,
long-polls `getUpdates` — no inbound port needed).

Commands and request caps: [`../docs/TELEGRAM.md`](../docs/TELEGRAM.md).

**Guardrails:**

- **Chat allowlist** — only `TELEGRAM_CHAT_ID` and the group that its owner allowed get replies; other chats are silently ignored.
- **Soft per-request caps** — `bot.max_screen`/`bot.max_deep` in `config.yaml`; over the
  cap, the bot runs the first N and names the tickers it did not run.
- **No hard FMP quota guard** — the HTTP cache makes warm re-screens free within TTL; cold
  requests degrade honestly via the coverage layer.

**Run exactly one instance** — two concurrent `getUpdates` pollers on the same token 409.

**Graceful shutdown takes up to ~40s**: the poll loop sees `SIGTERM` only when the in-flight
long-poll returns (~25s), and then joins its threads. The unit's `TimeoutStopSec=50` covers this. Do not
lower it. A running `/deep` stops at once and runs again after the start (`../docs/TELEGRAM.md` → Saved jobs).

---

## Snapshot accumulation (disabled by default)

`shortlist-accumulate.{service,timer}` here are **samples, not installed or enabled**.
Nothing captures snapshots until you run `shortlist-accumulate run` manually or opt in below.

**Why**: the backtest's snapshot-replay and weight-fitting paths stay dormant until the
store has ≥24 organically-captured daily snapshots. Check progress:

```bash
uv run shortlist-accumulate status --root <STORE_ROOT>
```

**Run once, manually:**

```bash
uv run shortlist-accumulate run --root <STORE_ROOT>          # default watchlist + sources
uv run shortlist-accumulate run --tickers AAPL,MSFT --sources finnhub,yahoo --root <STORE_ROOT>
```

Idempotent — re-running the same day skips already-captured tickers.

**Breadth**: the replay backtest needs ≥30 names/date to clear its trust floor, so the
timer install runs `--max-tickers 42` (the full bundled watchlist); the library default of
15 stays under that floor for ad-hoc runs. The timer does not read FMP: 42 stocks need about
500 requests, the free tier gives 250 a day, and `/deep` and `/screen` need them. So the store
gets no new PEG, analyst target or `gross_profit`.

**Enable the timer** (system unit, 21:30 UTC, real paths filled in):

```bash
sudo SHORTLIST_ACCUMULATE=1 bash deploy/install_opt_shortlist.sh
# store defaults to /opt/shortlist/state/snapshots (override: SHORTLIST_ACCUMULATE_ROOT=...)
sudo systemctl start shortlist-accumulate.service   # optional: seed day 1 now
```

The opt-in is needed once. While the timer is enabled, every later deploy rewrites the
unit (keeping its `--root`), so a plain deploy picks up changed flags. To stop it:
`sudo systemctl disable --now shortlist-accumulate.timer`.

**Manual (user unit) alternative**, no root:

```bash
# edit <REPO_ROOT>/<STORE_ROOT> in shortlist-accumulate.service first
mkdir -p ~/.config/systemd/user
cp shortlist-accumulate.service shortlist-accumulate.timer ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now shortlist-accumulate.timer
```

`loginctl enable-linger $USER` keeps it firing while logged out.
