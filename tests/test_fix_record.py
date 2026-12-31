"""The CI guard for changes to the code that reads filing values, and the comparison tool behind its record."""
import importlib.util
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[1]


def _script(name):
    spec = importlib.util.spec_from_file_location(name, _ROOT / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


guard, tool = _script("check_fix_record"), _script("value_diff")
_CODE = "src/shortlist/providers/_edgar_facts.py"
_NAME = "docs/audits/2027-01-02-x.md"
_FULL = "# x\n" + "".join(f"\n## {h}\n\nThis section has real text.\n" for h in guard.HEADINGS)


@pytest.mark.parametrize("changed, records, messages, refused", [
    ([_CODE], {}, "fix: one line", True),
    ([_CODE], {_NAME: _FULL}, "", False),
    ([_CODE], {_NAME: _FULL.replace("## Independent check\n\nThis section has real text.", "## Independent check\n")}, "", True),
    ([_CODE], {_NAME: _FULL.replace("## Pass limit", "## Something else")}, "", True),
    ([_CODE], {"docs/audits/README.md": _FULL}, "", True),
    ([_CODE], {}, "refactor: x\n\nValues-unchanged: names only", False),
    ([_CODE], {}, "refactor: x\n\nValues-unchanged:", True),
    (["src/shortlist/bot/job.py", "tests/test_edgar_facts.py"], {}, "", False),
])
def test_the_guard(changed, records, messages, refused):
    assert bool(guard.problem(changed, records, messages)) is refused


def test_the_guarded_files_exist():
    files = [str(p.relative_to(_ROOT)) for p in (_ROOT / "src").rglob("*.py")]
    names = {Path(f).name for f in files if guard.GUARDED.fullmatch(f)}
    assert {"_edgar_facts.py", "_edgar_debt.py", "_edgar_capex.py", "_xbrl_facts.py", "_gaap_tags.py", "bridge.py",
            "edgar.py"} <= names


def test_the_skill_names_each_heading():
    text = (_ROOT / ".claude/skills/prove-it/SKILL.md").read_text()
    assert [h for h in guard.HEADINGS if f"`## {h}`" not in text] == []


@pytest.mark.parametrize("old, new, expected", [
    ([], [1.0], "added"), ([1.0], [], "gone"), (None, 2.0, "added"), ([2.0, 1.0], [3.0, 1.0], "higher"),
    ([2.0], [1.0], "lower"), ([1.0], [-1.0], "sign"), ([1.0, 2.0], [1.0], "older years only"), (0.0, 5.0, "higher"),
])
def test_the_kind_of_a_change(old, new, expected):
    assert tool.kind(old, new) == expected


def test_a_new_error_is_a_change():
    (change,) = tool.changes({"A": {"revenue": [1.0]}}, {"A": "KeyError: x"})
    assert change["kind"] == "error"
