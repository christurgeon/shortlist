"""Consensus EPS estimates and their recent revisions, for the research brief.

Display-only: fetched AFTER the model call, so the prompt and the screening call are
byte-identical with the section on or off. Vendor data, never a grounding segment, never a
score, gate or flag. `eps_revision` stays unscored: a scored revision leg needs a measured,
pre-registered test first (docs/SCORING.md). Behaviour: docs/RESEARCH.md → the consensus
section. Never raises.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from typing import Any, Optional

from .. import alphavantage as av
from .abstain import log_abstain

HEADING = "Consensus estimates — vendor data (Alpha Vantage), not seen by the model"
NOTE = ("Alpha Vantage EARNINGS_ESTIMATES as of {as_of}. Revisions count the analysts who "
        "raised or cut their EPS estimate in the last 30 days. Not a score: no revision "
        "signal is tested here.")
SHOWN, NONE, UNAVAILABLE = "shown", "none", "unavailable"

_REASONS = {
    av.NO_KEY: "Not shown: no Alpha Vantage key is set.",
    av.QUOTA: "Not shown: the Alpha Vantage request limit is reached.",
    av.EMPTY: "No analyst estimates for this company.",
}
UNAVAILABLE_TEXT = ("The estimates feed was unavailable for this brief ({why}). An empty "
                    "section is not \"no estimates\".")
# A change against a base this close to zero is not a meaningful percentage.
_MIN_BASE = 0.05
_MIN_REVISIONS = 3
_MIN_MOVE = 0.001       # a fraction of the average 30 days ago


@dataclass
class ConsensusRow:
    label: str          # "Quarter ending 2026-12-31" / "Fiscal year ending 2027-06-30"
    text: str           # the rendered figures for that period


@dataclass
class ConsensusSection:
    status: str = UNAVAILABLE
    text: str = ""                  # the reason when nothing is shown
    as_of: str = ""
    rows: list[ConsensusRow] = field(default_factory=list)
    raw: list[dict] = field(default_factory=list)   # the vendor rows shown, for audit


def num(v: Any) -> Optional[float]:
    """A vendor number; the feed sends strings, JSON null and the text "None"."""
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if f == f else None


def _date(v: Any) -> Optional[date]:
    try:
        return date.fromisoformat(str(v)[:10])
    except ValueError:
        return None


def _pct(now: Optional[float], then: Optional[float]) -> str:
    if now is None or then is None:
        return "n/a"
    if abs(then) < _MIN_BASE:
        return f"{now - then:+.2f}"
    return f"{(now - then) / abs(then) * 100:+.1f}%"


def _count(v: Any) -> str:
    n = num(v)
    return "n/a" if n is None else str(int(n))


def _money(v: Optional[float]) -> str:
    if v is None:
        return ""
    for div, unit in ((1e12, "T"), (1e9, "B"), (1e6, "M")):
        if abs(v) >= div:
            return f"${v / div:.1f}{unit}"
    return f"${v:,.0f}"


def _revisions(r: dict, eps: Optional[float]) -> str:
    """The 30-day revision counts, or a note when the vendor's own 30-day average contradicts
    them: mostly one direction, but the average did not move that way. The vendor can keep the
    counts of an older month."""
    up = num(r.get("eps_estimate_revision_up_trailing_30_days"))
    down = num(r.get("eps_estimate_revision_down_trailing_30_days"))
    then = num(r.get("eps_estimate_average_30_days_ago"))
    if eps is not None and then is not None:
        total, net = (up or 0) + (down or 0), (up or 0) - (down or 0)
        moved = (eps - then) * (1 if net > 0 else -1)
        if total >= _MIN_REVISIONS and abs(net) >= total / 2 and moved < _MIN_MOVE * abs(then):
            return ("30-day revision counts not shown: they do not agree with the vendor's own "
                    "30-day average")
    return f"30-day revisions {_count(up)} up, {_count(down)} down"


def _row_text(r: dict) -> str:
    eps = num(r.get("eps_estimate_average"))
    n = _count(r.get("eps_estimate_analyst_count"))
    parts = [f"EPS {eps:.2f} (mean of {n})" if eps is not None else "EPS n/a"]
    lo, hi = num(r.get("eps_estimate_low")), num(r.get("eps_estimate_high"))
    if lo is not None and hi is not None:
        parts.append(f"range {lo:.2f} to {hi:.2f}")
    parts.append(f"vs 30 days ago {_pct(eps, num(r.get('eps_estimate_average_30_days_ago')))}")
    parts.append(f"vs 90 days ago {_pct(eps, num(r.get('eps_estimate_average_90_days_ago')))}")
    parts.append(_revisions(r, eps))
    rev = _money(num(r.get("revenue_estimate_average")))
    if rev:
        parts.append(f"revenue {rev}")
    return "; ".join(parts)


def _first_ahead(rows: list, horizon: str, today: date, skip: int = 0) -> Optional[dict]:
    ahead = sorted((r for r in rows if r.get("horizon") == horizon
                    and (d := _date(r.get("date"))) is not None and d >= today),
                   key=lambda r: r["date"])
    return ahead[skip] if len(ahead) > skip else None


def section_from_rows(rows: list, today: date, as_of: str) -> ConsensusSection:
    """The next fiscal quarter, the current fiscal year and the next one."""
    picks = [("Quarter ending", _first_ahead(rows, "fiscal quarter", today)),
             ("Fiscal year ending", _first_ahead(rows, "fiscal year", today)),
             ("Fiscal year ending", _first_ahead(rows, "fiscal year", today, skip=1))]
    shown = [(label, r) for label, r in picks if r is not None]
    if not shown:
        return ConsensusSection(NONE, "No estimates for a future period.", as_of)
    return ConsensusSection(
        SHOWN, "", as_of,
        rows=[ConsensusRow(f"{label} {day.isoformat()}", _row_text(r))
              for label, r in shown if (day := _date(r["date"])) is not None],
        raw=[r for _, r in shown])


def section_from_result(res: av.Result, today: date, as_of: str) -> ConsensusSection:
    if res.status == av.OK:
        return section_from_rows(res.rows or [], today, as_of)
    if res.status in _REASONS:
        return ConsensusSection(NONE if res.status == av.EMPTY else UNAVAILABLE,
                                _REASONS[res.status], as_of)
    return ConsensusSection(UNAVAILABLE, UNAVAILABLE_TEXT.format(why=res.status), as_of)


def fetch(card: Any, client: "av.Client", *, now: Optional[datetime] = None
          ) -> tuple[ConsensusSection, list]:
    """(section, the raw estimate rows or []). The rows also feed the transcript section's
    fiscal calendar. Never raises."""
    now = now or datetime.now(timezone.utc)
    as_of = now.strftime("%Y-%m-%d %H:%M UTC")
    try:
        res = client.earnings_estimates(str(getattr(card, "ticker", "") or ""))
        return section_from_result(res, now.date(), as_of), (res.rows or [])
    except Exception as e:  # noqa: BLE001 — never-raises contract
        log_abstain("consensus section failed", str(getattr(card, "ticker", "?")), e)
        return ConsensusSection(UNAVAILABLE, UNAVAILABLE_TEXT.format(why="error"), as_of), []


def from_record(rec: Any) -> Optional[ConsensusSection]:
    """The section from a brief's JSON record; None for a brief without one. Never raises."""
    if not isinstance(rec, dict) or not rec.get("status"):
        return None
    rows = [ConsensusRow(str(r.get("label") or ""), str(r.get("text") or ""))
            for r in (rec.get("rows") or []) if isinstance(r, dict)]
    return ConsensusSection(str(rec["status"]), str(rec.get("text") or ""),
                            str(rec.get("as_of") or ""), rows)


def markdown_lines(s: Optional[ConsensusSection]) -> list[str]:
    if s is None:
        return []
    lines = ["", f"## {HEADING}", f"_{NOTE.format(as_of=s.as_of or '?')}_"]
    if s.status != SHOWN:
        return lines + [f"_{s.text}_"]
    return lines + [f"- **{r.label}:** {r.text}" for r in s.rows]


def text_lines(s: Optional[ConsensusSection]) -> list[str]:
    if s is None:
        return []
    if s.status != SHOWN:
        return [f"   📊 Consensus: {s.text}"]
    return ["   📊 Consensus (Alpha Vantage):"] + [f"      {r.label}: {r.text}" for r in s.rows]
