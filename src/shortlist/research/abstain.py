"""The stderr line for a fetcher or parser that returns its empty value and does not raise."""
from __future__ import annotations

import sys

from ..env import redact_secrets


def log_abstain(action: str, ticker: str, e: Exception) -> None:
    """Print one redacted stderr line, so that a systematic failure does not look the same as
    "no data for this ticker"."""
    print(f"research: {action} for {ticker}: "
          f"{type(e).__name__}: {redact_secrets(str(e))[:200]}", file=sys.stderr)
