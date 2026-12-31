"""The child process that runs one saved job: `python -m shortlist.bot.job <id>`.

A process of its own returns its memory to the server at the end, and a crash cannot stop the
bot. The exit code is not 0 only when the job did not finish."""
from __future__ import annotations

import argparse
import sys

from .. import read_gaps
from .jobs import Job, JobStore
from .telegram import DAMAGED, Command, TelegramBot, load_bot_config


def run_job(bot: TelegramBot, store: JobStore, job: Job) -> None:
    bot.resume(job)
    with bot._in_chat(job.chat):
        bot._handle_safely(Command(job.name, job.tickers, ""))
    store.done(job.id)
    bot._send_health_alerts()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="shortlist-bot-job")
    ap.add_argument("id", type=int)
    ap.add_argument("--config", required=True)
    args = ap.parse_args(argv)
    config = load_bot_config(args.config)
    if config is None:
        return 2
    from .notify import TelegramNotifier
    bot = TelegramBot(TelegramNotifier(), config, config_path=args.config)
    if bot.store.was_damaged:           # the bot itself does not see it: this process moved the file
        bot.notifier.send_message(DAMAGED)
    job = bot.store.get(args.id)
    if job is None or job.state != "running":
        print(f"shortlist-bot: job {args.id} is not running, nothing to do", file=sys.stderr)
        return 0
    read_gaps.enable(job.name)
    run_job(bot, bot.store, job)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
