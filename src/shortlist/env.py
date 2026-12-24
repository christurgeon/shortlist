from __future__ import annotations

import re
from pathlib import Path
from typing import Optional

# Query-string secrets that must never appear in logs or error messages.
_SECRET_PARAMS = ("apikey", "token", "api_key")
_SECRET_RE = re.compile(rf"((?:{'|'.join(_SECRET_PARAMS)})=)[^&\s]+", re.IGNORECASE)

# Bare API tokens that may appear in CLI/subprocess output (not as URL params).
_TOKEN_RE = re.compile(r"sk-ant-[A-Za-z0-9_-]+")

# Telegram bot token in a URL path: /bot<token>/... or /bot<token> at end of string
# (an httpx error's str() can end right after the token).
_TELEGRAM_BOT_RE = re.compile(r"/bot[^/\s]+/?")

# Alpaca credentials as header or environment variable, in plain, dict, JSON or tuple form.
# The lookahead keeps a list of names, with no values, unchanged.
_ALPACA_NAME = r"APCA(?:-API-(?:KEY-ID|SECRET-KEY)|_API_(?:KEY_ID|SECRET_KEY))"
_ALPACA_RE = re.compile(
    rf"((?:\(\s*b?['\"]{_ALPACA_NAME}['\"][ \t]*,|{_ALPACA_NAME}['\"]?[ \t]*[:=])"
    rf"[ \t]*(?:b?['\"])?)"
    rf"(?!b['\"]|{_ALPACA_NAME})[^\s'\",;&(){{}}\[\]<>]+",
    re.IGNORECASE,
)


def _redact_telegram_match(m: "re.Match[str]") -> str:
    return "/bot<redacted>/" if m.group(0).endswith("/") else "/bot<redacted>"


def redact_secrets(text: object) -> str:
    """Strip API keys/tokens from a string (e.g. an HTTP error containing a URL,
    or a leaked Anthropic token in subprocess output)."""
    s = _SECRET_RE.sub(r"\1<redacted>", str(text))
    s = _TOKEN_RE.sub("<redacted>", s)
    s = _ALPACA_RE.sub(r"\1<redacted>", s)
    return _TELEGRAM_BOT_RE.sub(_redact_telegram_match, s)


def load_env(path: Optional[str] = None) -> Optional[str]:
    """Load API keys from a .env file into the environment, if one exists.

    Searches upward from the current directory for `.env` (or uses `path`).
    Variables already set in the environment win over the file.

    `python-dotenv` is optional: if missing, this is a no-op.
    Returns the path of the loaded file, or None.
    """
    try:
        from dotenv import find_dotenv, load_dotenv
    except ImportError:
        return None

    dotenv_path = path or find_dotenv(usecwd=True)
    if not dotenv_path or not Path(dotenv_path).is_file():
        return None
    load_dotenv(dotenv_path, override=False)
    return dotenv_path
