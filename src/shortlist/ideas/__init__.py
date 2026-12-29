"""The idea feed: stocks that can be worth a /deep, found without the FMP quota.

It is a lead list, not a buy signal. Rules and evidence: docs/audits/2026-12-28-idea-feed.md."""
from __future__ import annotations

DEFAULTS = {
    "enabled": True, "every_days": 1, "hour_utc": 13, "max_ideas": 4, "max_scored": 16, "min_score": 40,
    "min_price": 5, "min_dollar_volume": 5_000_000, "cooldown_days": 60,
    "sources": ["yahoo", "finnhub", "edgar", "finra", "wsb"],
    "results_days": 21, "min_eps_beat": 0.05, "min_sales_beat": 0.01,
    "min_interest": 1.5, "min_views": 50,
    "sale_check_model": "claude-haiku-5-5", "sale_check_timeout_s": 90,
    "state": "state/ideas.json", "log": "state/ideas.jsonl",
}


def settings(config: dict) -> dict:
    return {**DEFAULTS, **(config.get("ideas") or {})}
