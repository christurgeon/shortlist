"""Targeted statement notes for the research brief — selection + extraction.

Two note FAMILIES, each feeding one shipped prompt instruction. `prompt.py` otherwise
sends only Item 1, Item 7, Item 1A and the 10-Q MD&A.

- **debt** (10-K and 10-Q): the maturity ladder behind `SYSTEM_PROMPT`'s
  refinancing-coverage instruction. Design: `docs/audits/2026-08-20-debt-liquidity-notes-design.md`
  (probe: `docs/audits/scripts/probe_debt_notes.py`).
- **exposure** (10-K only): the segment, geographic, revenue-disaggregation and
  concentration notes behind the `exposures` field (`docs/RESEARCH.md`).

A note IS filing text, so it enters the grounding haystack as its own labelled segment,
so "verified" never silently widens from "the 10-K" to "a note we sliced out of it".

This reads `TenK.notes` / `TenQ.notes` (`edgar.xbrl.notes.Notes`), an XBRL-derived
STRUCTURED INDEX of addressable notes. So there is no heading detection and no span
slicing, and none of the `_tenq_mda` item-boundary fault class.

A family is a title regex list, an exclude regex and a budget. Rules that shape them:

- Every family needs its own exclude regex: a title regex alone selects notes of the
  wrong kind (an ASSET note matches `debt`; a deferred-revenue note matches `revenue`).
- Debt: the `long[- ]term obligation` alternative exists for filers whose debt note has
  no `debt`/`borrow` token. It stays narrow: bare `obligation` also matches
  `ASSET RETIREMENT OBLIGATIONS`. The per-note cap is 16,000 because a 10,000 cap
  silently drops the 12-month ladder for heavy borrowers while appearing to work.
- Debt: a note titled debt comes first, so a long short-term borrowings note filed
  before it cannot use up the budget. `debt securit` and `securities borrowed` are
  ASSET and repurchase notes at a bank.
- Exposure: the title regexes are in PRIORITY order (segment, then concentration, then
  revenue), so the segment note, which carries most of the geography and customer data,
  is never crowded out of the budget by a long revenue note filed before it. Titles the
  debt family takes are excluded, so no note reaches the prompt twice.

Build a further family only when a shipped prompt instruction waits on it.

Never raises: any index or render failure degrades that note (or the form) to nothing
via `log_abstain`. No throttle of its own: it goes through edgartools like the rest of
the research layer.
"""
from __future__ import annotations

import copy
import re
from dataclasses import dataclass
from typing import Any, Optional

from ..config import default_on_block
from .abstain import log_abstain
from .models import StatementNote

_DEFAULTS = {
    "enabled": True,
    "max_notes_per_form": 2,     # NKE and O each legitimately file two (probe §3.1)
    "max_chars_per_note": 16000,
    "max_chars_10k": 16000,      # per-form, NOT a shared pool: a shared pool lets a
    "max_chars_10q": 8000,       # heavy borrower's annual notes crowd out the fresher
                                 # quarterly note, and freshness is why the 10-Q is here
}

_TITLE_RE = re.compile(
    r"debt|borrow|credit facilit|credit agreement|financing arrangement"
    r"|(?:notes?|loans?) payable|lines? of credit|long[- ]term obligation", re.I)

_CORE_DEBT_RE = re.compile(r"debt|long[- ]term (?:borrowing|obligation)", re.I)

# BSX keeps its debt in `Contractual Obligations and Commitments`. Bare `obligation` is wrong:
# it also matches `ASSET RETIREMENT OBLIGATIONS`.
_CONTRACTUAL_RE = re.compile(r"contractual obligation", re.I)

_EXCLUDE_RE = re.compile(
    r"investment|marketable securit|available[- ]for[- ]sale|securities borrowed"
    # A bank's holdings, but not the company's own debt (MET: `Subordinated Debt Securities`).
    r"|(?<!subordinated )(?<!convertible )(?<!junior )(?<!senior )debt securit(?!ies (?:issued|in issue))", re.I)

# 10-K only, so there is no `max_chars_10q`: the annual segment note is the backbone,
# and a 10-Q segment note is a quarterly subset of it.
_EXPOSURE_DEFAULTS = {
    "enabled": True,
    "max_notes_per_form": 3,
    "max_chars_per_note": 12000,
    "max_chars_10k": 16000,
}

_EXPOSURE_TITLE_RES = (
    re.compile(r"segment|geographic", re.I),
    re.compile(r"concentration|major customer|significant customer", re.I),
    re.compile(r"revenue|net sales", re.I),
)

_EXPOSURE_EXCLUDE_RE = re.compile(
    r"deferred|unearned|contract (asset|liabilit)|income tax|"
    + _TITLE_RE.pattern, re.I)


@dataclass(frozen=True)
class _Family:
    noun: str                      # "debt" | "exposure", for log lines only
    title_res: tuple
    exclude_re: re.Pattern
    defaults: dict
    config_key: str                # the `research.<key>` block


DEBT = _Family("debt", (_CORE_DEBT_RE, _TITLE_RE, _CONTRACTUAL_RE), _EXCLUDE_RE,
               _DEFAULTS, "notes")
EXPOSURE = _Family("exposure", _EXPOSURE_TITLE_RES, _EXPOSURE_EXCLUDE_RE,
                   _EXPOSURE_DEFAULTS, "exposure_notes")

# Truncation is signalled in the PROMPT HEADER (prompt.py), never inside the note text.
# `StatementNote.text` is a haystack segment, so any marker in it would be quotable
# filing text and could pass quote-verification as evidence. SYSTEM_PROMPT tells the
# model to NAME a missing input, which needs the truncation visible in the header.
# Unlike the 8-K `_ELISION`, truncation drops only a suffix and splices nothing: text
# past the cut is absent from the haystack, so a model reconstructing a severed figure
# fails.

# Below this, a leftover budget buys a sliver with no usable clause. Applied only after
# a note has been emitted, so a small configured budget still yields its first note.
_MIN_USEFUL_CHARS = 200


def _config_block(config: Optional[dict], family: _Family) -> dict:
    return default_on_block(((config or {}).get("research") or {}).get(family.config_key),
                            family.defaults)


def config_block(config: Optional[dict]) -> dict:
    """The merged `research.notes` block. An ABSENT block is NOT a no-op — the
    feature ships ON — but `enabled: false` is byte-identical."""
    return _config_block(config, DEBT)


def exposure_config_block(config: Optional[dict]) -> dict:
    """The merged `research.exposure_notes` block; same contract as `config_block`."""
    return _config_block(config, EXPOSURE)


_MAX_TITLE_CHARS = 200


def _title(note: Any) -> str:
    """The note title as filed, flattened and bounded.

    The flattening is NOT cosmetic. The title is FILER-CONTROLLED and goes into a
    `=== 10-K STATEMENT NOTE — {title} ===` prompt header and the segment `label`.
    Raw newlines and `===` could forge a section boundary in the prompt, so whitespace
    runs and `=` runs are collapsed. Grounding is unaffected, since the title is not in
    the haystack."""
    raw = str(getattr(note, "title", None) or getattr(note, "name", "") or "")
    return re.sub(r"={2,}", "=", re.sub(r"\s+", " ", raw)).strip()[:_MAX_TITLE_CHARS]


def _norm_ws(text: Any) -> str:
    """Collapse intra-line whitespace and blank-line runs, keeping the newlines that
    separate markdown table rows. Do it BEFORE any cap, or the cap spends its budget on
    padding. Costs nothing at verification — `grounding._norm` collapses whitespace on both
    sides, so a quote that matched before still matches."""
    out = re.sub(r"[ \t]+", " ", str(text or ""))
    return re.sub(r"\n{3,}", "\n\n", out).strip()


def _select(notes_index: Any, family: _Family) -> list:
    """Every note of one filing the family selects, ordered by the first title regex
    each matches, then document order. Uncapped: the cap counts EMITTED notes."""
    ranked: list = []
    # Iterate: `Notes[int]` looks up a 1-based note NUMBER, so `range(len())` loses the last.
    for i, note in enumerate(notes_index):
        try:
            title = _title(note)
        except Exception:
            continue                       # one unreadable entry must not lose the rest
        if not title or family.exclude_re.search(title):
            continue
        rank = next((r for r, rx in enumerate(family.title_res) if rx.search(title)), None)
        if rank is not None:
            ranked.append((rank, i, note))
    return [note for _, _, note in sorted(ranked, key=lambda t: (t[0], t[1]))]


def select(notes_index: Any) -> list:
    """EVERY debt/liquidity note of one filing, notes titled debt first, then document
    order. Empty when the filer files none, which for a 10-Q is the NORMAL case.

    Deliberately UNCAPPED, so it takes no config: `max_notes_per_form` counts notes
    EMITTED, and `collect` drops candidates that render empty. Capping here would let
    an empty-rendering note consume a slot."""
    return _select(notes_index, DEBT)


def select_exposures(notes_index: Any) -> list:
    """Every exposure note of one filing, segment notes first. Uncapped, as `select`."""
    return _select(notes_index, EXPOSURE)


def _wrap_bare_tables(html: str) -> str:
    import lxml.html
    root = lxml.html.fromstring(f"<section>{html}</section>")
    for table in root.xpath(".//table[not(ancestor::div or ancestor::p or ancestor::table)]"):
        block = lxml.html.Element("div")
        block.tail, table.tail = table.tail, None
        table.getparent().replace(table, block)
        block.append(table)
    return (root.text or "") + "".join(str(lxml.html.tostring(c, encoding="unicode")) for c in root)


class _BlockTables:
    """A note's child statement whose HTML holds each bare `<table>` in its own `<div>`.

    edgartools replaces a table with a text marker, and its text pass drops a marker that is
    not inside a block element. The table then disappears without an error. A table that is
    in a block already stays as it is: a second block makes edgartools print it twice."""

    def __init__(self, statement: Any):
        self._statement = statement

    def __getattr__(self, name: str) -> Any:
        return getattr(self._statement, name)

    def text(self, raw_html: bool = False) -> Any:
        out = self._statement.text(raw_html=raw_html)
        return _wrap_bare_tables(out) if raw_html and out else out


def _markdown(note: Any) -> str:
    """The note as markdown with its tables kept. Does not change `note`.

    edgartools strips tables from the narrative, because the child statements repeat them.
    A note with no child statement is thus rendered as its own child, with no narrative."""
    tables = getattr(note, "tables", None)
    statement = getattr(note, "statement", None)
    if tables:
        note = copy.copy(note)
        note.tables = [_BlockTables(t) for t in tables]
    elif statement is not None and "<table" in (getattr(note, "html", None) or "").lower():
        note = copy.copy(note)
        note.tables, note.statement = [_BlockTables(statement)], None
    return note.to_markdown()


def extract(note: Any, limit: int) -> tuple[str, bool]:
    """(text, truncated) for one note, whitespace-collapsed. `text` is never longer
    than `limit` and is pure filing text — the truncation signal rides in the prompt
    header, not in here (see TRUNCATION comment above).

    A prefix cut lands on the last WHITESPACE inside the limit, never mid-token: a cut
    through `4,100` -> `4,1` would hand a wrong figure to a prompt that does arithmetic.
    Token alignment wastes far less than row alignment (design §3.4).

    When the first `limit` chars contain NO whitespace there is no safe cut, so the
    note is dropped rather than severed."""
    text = _norm_ws(_markdown(note))
    if not text:
        return "", False
    if limit <= 0:
        return "", True
    if len(text) <= limit:
        return text, False
    head = text[:limit]
    cut = max(head.rfind(" "), head.rfind("\n"))
    if cut <= 0:
        return "", True
    return head[:cut].rstrip(), True


def _collect_family(filing_obj: Any, form: str, accession: str, ticker: str,
                    cfg: dict, family: _Family) -> list[StatementNote]:
    if not cfg.get("enabled", True):
        return []
    if filing_obj is None:
        return []                      # no filing parsed — expected, not a failure
    try:
        return _collect(filing_obj, form, accession, ticker, cfg, family)
    except Exception as e:
        # The net must be outer. `.notes` is a `cached_property` that does a LIVE XBRL
        # download and parse, so errors surface on ATTRIBUTE ACCESS. The 10-K `collect`
        # call in `fetch_bundle` has no try around it, so an escape would discard the
        # whole brief. A malformed config value lands here too.
        log_abstain(f"{form} {family.noun} notes", ticker, e)
        return []


def collect(filing_obj: Any, form: str, accession: str, ticker: str,
            cfg: dict) -> list[StatementNote]:
    """The debt & liquidity notes of one parsed filing, within the per-form char
    budget. Never raises: an unreadable notes index costs this form its notes, and
    an unrenderable note costs only itself."""
    return _collect_family(filing_obj, form, accession, ticker, cfg, DEBT)


def collect_exposures(filing_obj: Any, accession: str, ticker: str,
                      cfg: dict) -> list[StatementNote]:
    """The exposure notes of one parsed 10-K, within the 10-K char budget. Never
    raises, as `collect`."""
    return _collect_family(filing_obj, "10-K", accession, ticker, cfg, EXPOSURE)


def _collect(filing_obj: Any, form: str, accession: str, ticker: str,
             cfg: dict, family: _Family) -> list[StatementNote]:
    """`_collect_family`'s body, split out so the exception boundary covers all of it."""
    index = getattr(filing_obj, "notes", None)
    if index is None:
        # Log it: edgartools is pinned loosely, and a renamed `.notes` would otherwise
        # zero every brief's notes silently. Also fires for a pre-XBRL filing.
        log_abstain(f"{form} {family.noun} notes (no `.notes` on the parsed filing — "
                    f"pre-XBRL filing or edgartools API change)", ticker,
                    AttributeError("notes"))
        return []

    budget = int(cfg.get("max_chars_10q" if str(form).upper().startswith("10-Q")
                         else "max_chars_10k") or 0)
    per_note = int(cfg.get("max_chars_per_note") or 0)
    max_notes = int(cfg.get("max_notes_per_form") or 0)
    if budget <= 0 or per_note <= 0 or max_notes <= 0:
        # Log it: a config that zeroes the feature must not look like "no such note".
        log_abstain(f"{form} {family.noun} notes disabled by config "
                    f"(budget={budget}, per_note={per_note}, max_notes={max_notes})",
                    ticker, ValueError("non-positive cap"))
        return []
    out: list[StatementNote] = []
    for note in _select(index, family):
        # `max_notes` counts EMITTED notes.
        if len(out) >= max_notes:
            break
        if budget <= 0 or (out and budget < _MIN_USEFUL_CHARS):
            break
        try:
            # `_title` is inside the try: a second title read can raise.
            text, truncated = extract(note, min(per_note, budget))
            title = _title(note)
        except Exception as e:
            log_abstain(f"{form} {family.noun} note render", ticker, e)
            continue
        if not text:
            continue
        out.append(StatementNote(form=str(form), accession=str(accession or ""),
                                 title=title, label=f"{form} note: {title}", text=text,
                                 truncated=truncated))
        budget -= len(text)            # exact: `text` is all that reaches the prompt
    return out
