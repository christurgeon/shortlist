"""Refuse a change to the code that reads filing values when it has no complete record of its proof.

    python scripts/check_fix_record.py [BASE]        # BASE is origin/main by default

The steps and the record are in `.claude/skills/prove-it/SKILL.md`. This reads only that the record is complete.
It cannot tell if the proof is good.
"""
import re
import subprocess
import sys
from pathlib import Path

GUARDED = re.compile(
    r"src/shortlist/(providers/(_edgar_(?!gaps)\w+|_xbrl_facts|_gaap_tags)|data/(bridge|sources/edgar))\.py")
RECORD = re.compile(r"docs/audits/\d{4}-\d\d-\d\d-[\w.-]+\.md")
HEADINGS = ("Cause", "Design", "Design review", "Pass limit", "Old and new values", "Independent check",
            "Code review", "Limits")
UNCHANGED = re.compile(r"^Values-unchanged: *\S+", re.M)


def missing_sections(text: str) -> list[str]:
    parts = re.split(r"^## +(.+?) *$", text, flags=re.M)
    found = dict(zip(parts[1::2], parts[2::2], strict=True))
    return [h for h in HEADINGS if len(found.get(h, "").strip()) < 20]


def problem(changed: list[str], records: dict[str, str], messages: str) -> str | None:
    """Why the change is refused, or None. `records` holds the text of the changed audit files."""
    guarded = [p for p in changed if GUARDED.fullmatch(p)]
    if not guarded or UNCHANGED.search(messages):
        return None
    gaps = {name: missing_sections(text) for name, text in records.items() if RECORD.fullmatch(name)}
    if any(not g for g in gaps.values()):
        return None
    lines = ["These files read filing values: " + ", ".join(guarded)]
    lines += [f"{name} has no text in: {', '.join(g)}" for name, g in gaps.items()] or ["No record in docs/audits/."]
    return "\n".join([*lines, "Follow .claude/skills/prove-it/SKILL.md. If no value changes, that file says what to do."])


def main() -> None:
    base = sys.argv[1] if len(sys.argv) > 1 else "origin/main"

    def git(*args: str) -> str:
        return subprocess.run(["git", *args], check=True, capture_output=True, text=True).stdout

    changed = git("diff", "--name-only", f"{base}...HEAD").splitlines()
    records = {p: Path(p).read_text() for p in changed if RECORD.fullmatch(p) and Path(p).exists()}
    refused = problem(changed, records, git("log", "--format=%B", f"{base}..HEAD"))
    if refused:
        sys.exit(f"check_fix_record: refused.\n{refused}")


if __name__ == "__main__":
    main()
