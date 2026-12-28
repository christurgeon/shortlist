from __future__ import annotations

import contextlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Optional

from ..env import redact_secrets

LIMIT = "the AI service has reached its limit"
LOGIN = "the login of the AI service has ended. The owner of the bot must log in again"
_LIMIT_TEXT = re.compile(r"You['’]ve (hit|reached) your\b[^.]*\blimit")
_LOGIN_TEXTS = ("Failed to authenticate", "Not logged in", "Login expired")
_RESETS = re.compile(r"resets (\d{1,2})(?::(\d\d))?([ap])m \(UTC\)")
_WINDOW = timedelta(hours=6)        # above the 5-hour limit; a later time is a reset that is over
# What stopped the calls of this process: LIMIT, LOGIN or None, and when to try again.
_blocked: Optional[str] = None
_retry_at: Optional[datetime] = None


@dataclass
class CliResult:
    text: str = ""
    cost_usd: Optional[float] = None
    stop_reason: Optional[str] = None
    model: Optional[str] = None
    error: Optional[str] = None
    # True when `error` is a transient failure (timeout / API or transport hiccup) a
    # fresh retry could recover; False for permanent failures (e.g. binary missing).
    transient: bool = False


def is_available() -> bool:
    """True if the `claude` binary is on PATH."""
    return shutil.which("claude") is not None


def blocked() -> Optional[str]:
    """Why no more calls can work now: LIMIT, LOGIN or None. It covers this process only."""
    return _blocked


def retry_at() -> datetime:
    """When to try again after LIMIT (UTC)."""
    return _retry_at or datetime.now(timezone.utc) + timedelta(hours=1)


def _after_reset(text: str, now: datetime) -> datetime:
    """One minute after the reset time in the limit text, or one hour from `now` without one."""
    if m := _RESETS.search(text):
        hour = int(m[1]) % 12 + 12 * (m[3] == "p")
        at = now.replace(hour=hour, minute=int(m[2] or 0), second=0, microsecond=0) + timedelta(minutes=1)
        at += timedelta(days=at <= now)
        if at - now <= _WINDOW:
            return at
    return now + timedelta(hours=1)


def _is_final(detail: object) -> bool:
    """True when a retry cannot help: the usage limit or a lost login. Records which one."""
    global _blocked, _retry_at
    text = str(detail)
    if text.startswith(_LOGIN_TEXTS):
        _blocked = LOGIN
    elif _LIMIT_TEXT.match(text):
        if _blocked != LIMIT:
            print(f"research: AI usage limit: {redact_secrets(text[:300])}", file=sys.stderr)
        _blocked, _retry_at = LIMIT, _after_reset(text, datetime.now(timezone.utc))
    else:
        return False
    return True


def run(prompt: str, system: str, model: str, timeout_s: float,
        fallback_model: Optional[str] = None) -> CliResult:
    """Invoke the headless `claude` CLI for a single structured-extraction turn.

    Locked down so it behaves as a stateless model call, not an agent: no tools,
    no ambient MCP servers, a single turn, and a neutral cwd (no CLAUDE.md/hook
    discovery). `--bare` is deliberately avoided — it would force ANTHROPIC_API_KEY
    auth; the flags here preserve the user's existing CLI auth. Prompt goes on
    stdin (filing text is far too long for argv).

    Timeout kill is process-GROUP-wide: the claude CLI spawns node helpers that
    inherit the stdout/stderr pipes, so killing only the direct child (what
    subprocess.run's timeout does) leaves the pipes open and communicate() blocks
    forever. The child runs in its own session (start_new_session=True) and on
    timeout the whole group gets SIGKILL, followed by a bounded reap.
    """
    argv = [
        "claude", "-p", "--output-format", "json",
        "--model", model,
        "--system-prompt", system,
        "--tools", "",
        "--strict-mcp-config",
        "--max-turns", "1",
    ]
    # Without a fallback, an overloaded primary fails every assess() attempt the same way.
    if fallback_model:
        argv += ["--fallback-model", fallback_model]
    try:
        proc = subprocess.Popen(
            argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, text=True, encoding="utf-8",
            cwd=tempfile.gettempdir(), start_new_session=True,
        )
    except FileNotFoundError:
        return CliResult(error="claude CLI not found on PATH")  # permanent — not transient

    def _kill_group() -> None:
        with contextlib.suppress(ProcessLookupError):  # group already gone
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)

    try:
        stdout, stderr = proc.communicate(input=prompt, timeout=timeout_s)
    except subprocess.TimeoutExpired:
        _kill_group()
        try:
            proc.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()  # give up on output; don't block the caller further
        return CliResult(error=f"claude timed out after {timeout_s}s", transient=True)
    except BaseException:
        # Ctrl-C / any other escape: the child is in its own session, so it never
        # receives the terminal SIGINT — kill the group or it runs on orphaned.
        _kill_group()
        raise

    try:
        envelope = json.loads(stdout)
    except json.JSONDecodeError:
        envelope = None
    if not isinstance(envelope, dict):
        envelope = None
    if proc.returncode != 0:
        # The CLI reports its own failures (e.g. an expired login) in the stdout envelope
        # and leaves stderr empty.
        detail = (envelope or {}).get("result") or stderr or ""
        return CliResult(error=redact_secrets(f"claude exited {proc.returncode}: {str(detail)[:500]}"),
                         transient=not _is_final(detail))
    if envelope is None:
        return CliResult(error=redact_secrets(
            f"non-JSON envelope from claude: {(stdout or '')[:300]}"), transient=True)
    if envelope.get("is_error"):
        detail = envelope.get("result") or envelope.get("subtype") or "unknown"
        return CliResult(error=redact_secrets(f"claude error: {detail}"),
                         stop_reason=envelope.get("stop_reason"),
                         transient=not _is_final(detail))
    return CliResult(
        text=envelope.get("result", ""),
        cost_usd=envelope.get("total_cost_usd"),
        stop_reason=envelope.get("stop_reason"),
        model=_answering_model(envelope, model),
    )


def _answering_model(envelope: dict, requested: str) -> str:
    """The model that produced the answer, printed in the brief header. With
    --fallback-model it can differ from the requested one. `modelUsage` keys the models
    that ran; the answering one has output tokens. Falls back to `requested`."""
    usage = envelope.get("modelUsage")
    if not isinstance(usage, dict) or not usage:
        return requested

    def _out(entry) -> int:
        return entry.get("outputTokens", 0) if isinstance(entry, dict) else 0

    return max(usage, key=lambda name: _out(usage[name]))
