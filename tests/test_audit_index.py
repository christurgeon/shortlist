"""The index of `docs/audits/` names each dated note, so that one search finds all earlier research."""
from pathlib import Path

AUDITS = Path(__file__).parents[1] / "docs" / "audits"


def test_each_dated_note_is_in_the_index():
    index = (AUDITS / "README.md").read_text()
    notes = [p.name for p in AUDITS.glob("20*.md")]
    assert notes
    assert [n for n in sorted(notes) if f"`{n}`" not in index] == []
