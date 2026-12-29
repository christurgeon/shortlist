"""The latest earnings call, summarized for the research brief.

Display-only: fetched and summarized AFTER the brief's model call, by a second, separate
`claude` call, so the brief prompt and the screening call never see it. A vendor transcript
is not filing text: it never enters the brief's grounding haystack. Each summary point must
carry a quote found verbatim in one transcript turn, or it is dropped. Behaviour:
docs/RESEARCH.md → the earnings-call section. Never raises.
"""
from __future__ import annotations

import sys
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from typing import Any, Callable, Optional

from .. import alphavantage as av
from .._util import period_month
from . import claude_cli
from .abstain import log_abstain
from .consensus import _date
from .grounding import _locate, _norm
from .payload import _parse_payload

HEADING = "Earnings call — vendor transcript (Alpha Vantage), not seen by the model"
NOTE = ("{label}. A second model call summarized the vendor transcript after the brief was "
        "written; the screening call did not see it. Each point's quote was found in the "
        "transcript. Not filing text.")
SHOWN, NONE, UNAVAILABLE = "shown", "none", "unavailable"
TOPICS = ("guidance", "demand", "margins", "capital", "risk", "other")

_DEFAULTS = {"enabled": False, "max_points": 6, "max_chars": 120_000, "timeout_s": 300,
             "max_attempts": 2}
# A quarter that ended this recently may not have had its call yet; then the one before it
# is tried. Beyond this age an empty answer means the vendor has no transcript.
_FRESH_DAYS = 100
NO_TIME_TEXT = "Not shown: too little time was left."
# Time kept back from the research deadline for the brief write, and for the vendor request
# before the summary.
_WRITE_MARGIN_S = 30
_FETCH_ALLOWANCE_S = 60
_NO_TIME = object()
_now = time.monotonic
_QUOTE_MIN_WORDS = 6

SYSTEM_PROMPT = (
    "You summarize one earnings call transcript for an investor's screening notes. Return "
    "ONLY a JSON object, no prose and no code fences:\n"
    '{"points": [{"topic": "<guidance|demand|margins|capital|risk|other>", '
    '"point": "<one plain sentence>", "speaker": "<name as in the transcript>", '
    '"quote": "<8 to 40 words copied exactly from that speaker\'s turn>"}]}\n'
    "Give at most {max_points} points. Lead with what management said about guidance and "
    "outlook, then the matters analysts pressed on and how management answered. State only "
    "what the transcript says; add no outside facts and no opinion on the stock. Copy each "
    "quote character for character from one turn, with no ellipses and no joined sentences "
    "from different turns.")


@dataclass
class TranscriptPoint:
    topic: str
    point: str
    speaker: str
    quote: str


@dataclass
class TranscriptSection:
    status: str = UNAVAILABLE
    text: str = ""              # the reason when nothing is shown
    as_of: str = ""
    label: str = ""             # "FY2027 Q1 call (quarter ended 2026-09-30)"
    quarter: str = ""           # the vendor's fiscal "YYYYQn"
    points: list[TranscriptPoint] = field(default_factory=list)
    dropped: int = 0            # points whose quote was not found in the transcript
    turns: int = 0
    model: str = ""
    cost_usd: float = 0.0


def config_block(config: Optional[dict]) -> dict:
    raw = ((config or {}).get("research") or {}).get("transcript")
    return {**_DEFAULTS, **(raw if isinstance(raw, dict) else {})}


def fy_end_month(estimate_rows: list) -> Optional[int]:
    """The fiscal year-end month, from the newest fiscal-year estimate row: older rows can
    predate a change of year end."""
    ends = [d for r in estimate_rows
            if r.get("horizon") == "fiscal year" and (d := _date(r.get("date")))]
    return period_month(max(ends))[1] if ends else None


def fiscal_quarter(period_end: date, fy_month: int) -> str:
    """The vendor's "YYYYQn" for a quarter ending `period_end`. The fiscal year is named by
    the calendar year it ends in (MSFT's year to June 2027 is FY2027). An issuer that names
    the year by its start gets no transcript, which the section reports."""
    y, m = period_month(period_end)
    months_in = (m - fy_month - 1) % 12 + 1
    year = y if m <= fy_month else y + 1
    return f"{year}Q{(months_in + 2) // 3}"


def _held_quarters(estimate_rows: list, today: date) -> list[date]:
    """Quarter ends before today, newest first: the newest, and the one before it when the
    newest is recent enough that its call may not have happened."""
    ends = sorted({d for r in estimate_rows if r.get("horizon") == "fiscal quarter"
                   and (d := _date(r.get("date"))) and d < today}, reverse=True)
    if not ends:
        return []
    return ends[:2] if (today - ends[0]).days <= _FRESH_DAYS else ends[:1]


def _prompt(ticker: str, label: str, turns: list, max_chars: int) -> str:
    body, used = [], 0
    for i, t in enumerate(turns):
        line = f"[{i}] {t.get('speaker') or '?'} ({t.get('title') or ''}): {t.get('content') or ''}"
        if used + len(line) > max_chars:
            body.append("[transcript cut at the length limit]")
            break
        body.append(line)
        used += len(line)
    return f"Company: {ticker}. Call: {label}.\n\nTRANSCRIPT\n" + "\n\n".join(body)


def verify(payload: Any, turns: list, max_points: int) -> tuple[list[TranscriptPoint], int]:
    """(kept points, dropped count). A point is kept only when its quote is found inside one
    turn; the speaker shown is that turn's speaker, never the model's attribution."""
    raw = payload.get("points") if isinstance(payload, dict) else None
    if not isinstance(raw, list):
        raise ValueError("no 'points' list")
    segments = [(str(i), _norm(str(t.get("content") or ""))) for i, t in enumerate(turns)]
    kept, dropped = [], 0
    for p in raw[:max_points]:
        if not isinstance(p, dict):
            dropped += 1
            continue
        quote = " ".join(str(p.get("quote") or "").split()).strip('"“”')
        point = " ".join(str(p.get("point") or "").split())
        hits = ([i for i, seg in enumerate(segments) if _locate(_norm(quote), [seg])]
                if len(quote.split()) >= _QUOTE_MIN_WORDS else [])
        if not hits or not point:
            dropped += 1
            continue
        turn = turns[_best_turn(hits, turns, str(p.get("speaker") or ""))]
        topic = str(p.get("topic") or "").strip().lower()
        kept.append(TranscriptPoint(topic if topic in TOPICS else "other", point,
                                    str(turn.get("speaker") or "?"), quote))
    return kept, dropped


def _best_turn(hits: list[int], turns: list, claimed: str) -> int:
    """Of the turns that contain the quote: the claimed speaker's, else one not by an
    analyst (who may be reading management's words back), else the first."""
    for i in hits:
        if claimed and str(turns[i].get("speaker") or "").lower() == claimed.lower():
            return i
    for i in hits:
        if "analyst" not in str(turns[i].get("title") or "").lower():
            return i
    return hits[0]


def _left(deadline: Optional[float]) -> float:
    return float("inf") if deadline is None else deadline - _now()


def summarize(ticker: str, label: str, turns: list, cfg: dict, model: str,
              runner: Callable[..., claude_cli.CliResult] = claude_cli.run,
              deadline: Optional[float] = None
              ) -> tuple[Optional[list[TranscriptPoint]], int, float, Any]:
    """(points or None on failure, dropped, cost, failure detail). An attempt starts only
    when its full `timeout_s` fits before `deadline` (a `time.monotonic()` value); the
    detail is `_NO_TIME` when not even the first one fits."""
    system = SYSTEM_PROMPT.replace("{max_points}", str(int(cfg["max_points"])))
    prompt = _prompt(ticker, label, turns, int(cfg["max_chars"]))
    cost, detail = 0.0, ""
    for attempt in range(1, max(1, int(cfg["max_attempts"])) + 1):
        # Not clamped: a summary killed at the deadline loses its cost and its reason.
        if _left(deadline) < float(cfg["timeout_s"]) + _WRITE_MARGIN_S:
            return None, 0, cost, detail if attempt > 1 else _NO_TIME
        t0 = time.monotonic()
        res = runner(prompt=prompt, system=system, model=model, timeout_s=cfg["timeout_s"])
        cost += res.cost_usd or 0.0
        dur = time.monotonic() - t0
        if res.error:
            detail = res.error
            print(f"research: {ticker} transcript attempt {attempt} outcome=error "
                  f"dur={dur:.1f}s", file=sys.stderr)
            if res.transient:
                continue
            break
        try:
            points, dropped = verify(_parse_payload(res.text), turns, int(cfg["max_points"]))
            return points, dropped, cost, ""
        except (ValueError, TypeError) as e:
            detail = f"unparseable summary ({e})"
    return None, 0, cost, detail


def fetch_section(card: Any, config: Optional[dict], client: "av.Client", estimate_rows: list,
                  *, calendar_reason: str = "", now: Optional[datetime] = None,
                  runner: Callable[..., claude_cli.CliResult] = claude_cli.run,
                  deadline: Optional[float] = None) -> TranscriptSection:
    """The section for the brief. Spends at most two vendor requests. `calendar_reason` says
    why `estimate_rows` is empty. With `deadline` (a `time.monotonic()` value), no vendor
    request or model call starts unless the summary can still finish before it. Never
    raises."""
    now = now or datetime.now(timezone.utc)
    as_of = now.strftime("%Y-%m-%d %H:%M UTC")
    ticker = str(getattr(card, "ticker", "") or "")
    try:
        cfg = config_block(config)
        fy = fy_end_month(estimate_rows)
        ends = _held_quarters(estimate_rows, now.date()) if fy else []
        if not fy or not ends:
            return TranscriptSection(UNAVAILABLE, calendar_reason or "Not shown: no fiscal "
                                     "calendar for this company.", as_of)
        need = float(cfg["timeout_s"]) + _WRITE_MARGIN_S + _FETCH_ALLOWANCE_S
        res, end = None, ends[0]
        for e in ends:
            if _left(deadline) < need:
                return TranscriptSection(UNAVAILABLE, NO_TIME_TEXT, as_of)
            res = client.transcript(ticker, fiscal_quarter(e, fy))
            if res.status != av.EMPTY:
                end = e
                break
        assert res is not None  # `ends` is not empty
        quarter = fiscal_quarter(end, fy)
        label = f"FY{quarter[:4]} Q{quarter[-1]} call (quarter ended {end.isoformat()})"
        if res.status == av.EMPTY:
            return TranscriptSection(NONE, "The vendor has no transcript for the latest call.",
                                     as_of, label, quarter)
        if res.status != av.OK:
            why = {av.QUOTA: "the Alpha Vantage request limit is reached",
                   av.NO_KEY: "no Alpha Vantage key is set",
                   av.SCHEMA: "the vendor's answer was not usable",
                   }.get(res.status, res.status)
            return TranscriptSection(UNAVAILABLE, f"Not shown: {why}.", as_of, label, quarter)
        turns = res.rows or []
        model = str(cfg.get("model") or ((config or {}).get("research") or {}).get("model")
                    or "claude-sonnet-5-5")
        points, dropped, cost, detail = summarize(ticker, label, turns, cfg, model, runner,
                                                  deadline)
        if detail is _NO_TIME:
            return TranscriptSection(UNAVAILABLE, NO_TIME_TEXT, as_of, label, quarter,
                                     turns=len(turns), cost_usd=cost)
        if points is None:
            return TranscriptSection(UNAVAILABLE, f"Not shown: the summary call failed ({detail}).",
                                     as_of, label, quarter, turns=len(turns), model=model,
                                     cost_usd=cost)
        return TranscriptSection(SHOWN if points else NONE,
                                 "" if points else "No summary point had a quote found in the "
                                 "transcript.", as_of, label, quarter, points, dropped,
                                 len(turns), model, cost)
    except Exception as e:  # noqa: BLE001 — never-raises contract
        log_abstain("transcript section failed", ticker or "?", e)
        return TranscriptSection(UNAVAILABLE, "Not shown: the section failed.", as_of)


def from_record(rec: Any) -> Optional[TranscriptSection]:
    """The section from a brief's JSON record; None for a brief without one. Never raises."""
    if not isinstance(rec, dict) or not rec.get("status"):
        return None
    points = [TranscriptPoint(str(p.get("topic") or "other"), str(p.get("point") or ""),
                              str(p.get("speaker") or ""), str(p.get("quote") or ""))
              for p in (rec.get("points") or []) if isinstance(p, dict)]
    try:
        dropped = int(rec.get("dropped") or 0)
    except (TypeError, ValueError):
        dropped = 0
    return TranscriptSection(str(rec["status"]), str(rec.get("text") or ""),
                             str(rec.get("as_of") or ""), str(rec.get("label") or ""),
                             str(rec.get("quarter") or ""), points, dropped)


def note(s: TranscriptSection) -> str:
    """The provenance note; only a shown section claims that its quotes were found."""
    label = s.label or "Latest call"
    if s.status != SHOWN:
        return f"{label}. Not filing text."
    text = NOTE.format(label=label)
    return text + (f" {s.dropped} point(s) dropped: quote not found." if s.dropped else "")


def markdown_lines(s: Optional[TranscriptSection]) -> list[str]:
    if s is None:
        return []
    from .news import _md
    lines = ["", f"## {HEADING}", f"_{_md(note(s))}_"]
    if s.status != SHOWN:
        return lines + [f"_{_md(s.text)}_"]
    for p in s.points:
        lines += [f"- **{p.topic.capitalize()}:** {_md(p.point)}",
                  f"  > {_md(p.speaker)}: \"{_md(p.quote)}\""]
    return lines


def text_lines(s: Optional[TranscriptSection]) -> list[str]:
    if s is None:
        return []
    if s.status != SHOWN:
        return [f"   🎙️ Earnings call: {s.text}"]
    return [f"   🎙️ {s.label} (vendor transcript, summarized):"] + [
        f"      {p.topic}: {p.point}" for p in s.points]
