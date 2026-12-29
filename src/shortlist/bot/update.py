"""Installs a new version of `main` on the server: `shortlist-update`, started by a systemd timer.

It runs as the user of the bot, without root. It installs a commit only when CI passed, when no
research runs and when nothing in `deploy/` changed. The bot must then poll Telegram on the new
commit, or the old commit comes back."""
from __future__ import annotations

import argparse
import contextlib
import json
import os
import signal
import sqlite3
import subprocess
import sys
import time
from pathlib import Path
from typing import Callable

import httpx

from .._util import atomic_write_text
from ..env import load_env, redact_secrets
from .jobs import DEFAULT_PATH, JobStore

_BOT = "shortlist-bot.service"
_NIGHTLY = ("shortlist-forecast.service", "shortlist-accumulate.service",
            "shortlist-world.service")
_STOP_FILE, _STATE_FILE = "state/STOP_UPDATE", "state/update.json"
_FREEZE_S = 1800            # above the whole install; a dead updater cannot stop the jobs for longer
_FETCH_ALARM = 100          # failed runs in a row: most of a day
_HEALTHY_S = 180            # the old bot can need 40 s to stop
_INSTALL = "cd /opt/shortlist && sudo git pull && sudo bash deploy/install_opt_shortlist.sh"


class StepFailed(Exception):
    """A step of the install did not work. The text is for the user."""


class Host:
    """The commands that change or read the server. Tests replace it."""

    def __init__(self, root: Path) -> None:
        self.root = root

    def run(self, *args: str, timeout: float = 600) -> str:
        """The output of a command in the checkout. Raises StepFailed."""
        try:
            p = subprocess.run(args, cwd=self.root, capture_output=True, text=True, timeout=timeout)
        except (OSError, subprocess.TimeoutExpired) as e:
            raise StepFailed(f"{args[0]} {args[1]}: {type(e).__name__}") from None
        if p.returncode:
            print(redact_secrets(p.stdout[-2000:] + p.stderr[-2000:]), file=sys.stderr)
            raise StepFailed(f"{Path(args[0]).name} {args[1]} failed")
        return p.stdout.strip()

    def unit(self, name: str, prop: str) -> str:
        return self.run("systemctl", "show", name, "-p", prop, "--value")

    def bot_pid(self) -> int:
        """0 when the bot does not run."""
        return int(self.unit(_BOT, "MainPID") or 0)

    def stop_bot(self, pid: int) -> None:
        """systemd starts it again, on the code that is now on the disk (Restart=always)."""
        with contextlib.suppress(ProcessLookupError):       # it ended by itself
            os.kill(pid, signal.SIGTERM)

    def ci_passed(self, sha: str) -> bool | None:
        """None while CI runs or when GitHub does not answer."""
        repo = self.run("git", "remote", "get-url", "origin").removesuffix(".git").split("github.com")[-1][1:]
        try:
            r = httpx.get(f"https://api.github.com/repos/{repo}/commits/{sha}/check-runs", timeout=20)
            runs = r.json()["check_runs"] if r.status_code == 200 else []
        except (httpx.HTTPError, ValueError, KeyError):
            return None
        if not runs or any(c["status"] != "completed" for c in runs):
            return None
        return all(c["conclusion"] in ("success", "neutral", "skipped") for c in runs)


class Updater:
    def __init__(self, host: Host, store: JobStore, say: Callable[[str], object],
                 sleep: Callable[[float], None] = time.sleep) -> None:
        self.host, self.store, self.say, self.sleep = host, store, say, sleep
        self.state_path = host.root / _STATE_FILE

    # --- what the updater remembers:
    # {"pending": [old, new], "bad": sha, "told": text, "no_fetch": failed runs} ---
    def _state(self) -> dict:
        try:
            state = json.loads(self.state_path.read_text("utf-8"))
        except (OSError, ValueError):
            return {}
        return state if isinstance(state, dict) else {}

    def _remember(self, **changes: object) -> None:
        atomic_write_text(self.state_path, json.dumps({**self._state(), **changes}))

    def _say_once(self, text: str) -> None:
        """Save first: when the disk is full, no message is better than one every 10 minutes."""
        if self._state().get("told") != text:
            self._remember(told=text)
            if not self.say(text):
                self._remember(told=None)

    def check(self) -> None:
        """One run of the timer."""
        if (self.host.root / _STOP_FILE).exists():
            return
        git, state = self.host.run, self._state()
        old, pending = git("git", "rev-parse", "HEAD"), state.get("pending")
        if pending and old in pending:      # the server stopped in the middle of an install
            self._when_quiet(*pending)
            return
        if pending:                         # an install by hand came after it
            self._remember(pending=None)
        try:
            git("git", "fetch", "--quiet", "origin", "main", timeout=120)
        except StepFailed as e:             # no network: the next run tries again
            print(f"shortlist-update: {e}", file=sys.stderr)
            self._remember(no_fetch=state.get("no_fetch", 0) + 1)
            if state.get("no_fetch", 0) >= _FETCH_ALARM:
                self._say_once(f"⚠️ The bot cannot get new versions from GitHub. To repair this, run:\n{_INSTALL}")
            return
        if state.get("no_fetch"):
            self._remember(no_fetch=0)
        new = git("git", "rev-parse", "origin/main")
        if old == new or new == state.get("bad"):
            return
        if git("git", "merge-base", old, new) != old or git("git", "status", "--porcelain", "-uno"):
            self._say_once(f"⚠️ The bot cannot update itself: {self.host.root} has local changes.")
        elif self.host.ci_passed(new) is not True:
            return
        elif git("git", "diff", "--name-only", old, new, "--", "deploy", ":!*.md"):
            self._say_once(f"Version {new[:7]} changes the server setup. To install it, run:\n{_INSTALL}")
        elif self.host.unit(_BOT, "Restart") != "always":
            self._say_once(f"⚠️ The bot cannot update itself before you run:\n{_INSTALL}")
        else:
            self._when_quiet(old, new)

    def _when_quiet(self, old: str, new: str) -> None:
        if any(self.host.unit(u, "ActiveState") not in ("inactive", "failed") for u in _NIGHTLY):
            return
        if not self.store.freeze(_FREEZE_S):
            return                          # a request runs
        try:
            self._remember(pending=[old, new])
            self._install(old, new)
            self._remember(pending=None, told=None)
        finally:
            self.store.thaw()

    def _install(self, old: str, new: str) -> None:
        try:
            if new == self._state().get("bad"):
                raise StepFailed("the return to the previous version was interrupted")
            self._switch(new)
        except StepFailed as e:
            print(f"shortlist-update: {new[:7]}: {e}", file=sys.stderr)
            with contextlib.suppress(OSError):          # a full disk must not stop the return
                self._remember(bad=new)
            try:
                self._switch(old)
                self.say(f"⚠️ The update to {new[:7]} did not work ({e}). The bot runs the previous version "
                         f"({old[:7]}). It tries the next version, not this one.")
            except StepFailed as e2:
                self.say(f"⚠️ The update to {new[:7]} did not work ({e}), and the return to {old[:7]} did not "
                         f"work ({e2}). Run:\n{_INSTALL}")
            return
        titles = self.host.run("git", "log", "--format=• %s", "-10", f"{old}..{new}")
        self.say(f"The bot now runs version {new[:7]}. Changes:\n{titles}")

    def _switch(self, commit: str) -> None:
        """Put `commit` on the disk, test it and start the bot on it."""
        run = self.host.run
        run("git", "reset", "--hard", "--quiet", commit)
        run("uv", "sync", "--frozen", "--extra", "bot", "--extra", "edgar")
        run(".venv/bin/shortlist", "--demo", timeout=300)
        run(".venv/bin/shortlist-update", "--help", timeout=60)     # the next update needs it
        pid = self.host.bot_pid()
        if self.host.unit(_BOT, "ActiveState") == "inactive":
            return                          # the user stopped the bot: it starts on this commit later
        if pid:
            self.host.stop_bot(pid)
        for _ in range(_HEALTHY_S):
            self.sleep(1)
            now = self.host.bot_pid()
            if now and now != pid and self.store.fact("polling") == str(now):
                return
        raise StepFailed("the bot did not start")


def main(argv: list[str] | None = None) -> int:
    argparse.ArgumentParser(prog="shortlist-update", description=__doc__).parse_args(argv)
    root = Path(__file__).resolve().parents[3]
    os.chdir(root)                          # `.env` and the job file are relative to the checkout
    load_env()
    from ..config import load_config
    from .notify import TelegramNotifier
    from .telegram import DAMAGED
    say = TelegramNotifier().send_message
    store = JobStore((load_config(root / "config.yaml").get("bot") or {}).get("jobs_db", DEFAULT_PATH))
    if store.was_damaged:
        say(DAMAGED)
    updater = Updater(Host(root), store, say)
    try:
        updater.check()
    except (StepFailed, sqlite3.Error, OSError) as e:   # not a failed unit: that sends an alert each time
        print(f"shortlist-update: {e}", file=sys.stderr)
        with contextlib.suppress(OSError):
            updater._say_once(f"⚠️ The bot could not check for a new version: {e}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
