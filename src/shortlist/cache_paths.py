"""The one place that spells the default cache roots. Stdlib-only leaf.

Paths stay relative or `~`-prefixed: production units run with cwd /opt/shortlist, and
callers expand `~` themselves.
"""

from __future__ import annotations

REPO_ROOT = ".cache"


def repo_cache(name: str) -> str:
    """`name` under the checkout's cache, relative to the working directory."""
    return f"{REPO_ROOT}/{name}"


def home_cache(name: str) -> str:
    """`name` under the per-user cache that every checkout shares; `~` is not expanded."""
    return f"~/.cache/shortlist/{name}"
