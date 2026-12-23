"""Import direction rules for src/shortlist. Dynamic imports (importlib) are not checked."""
import ast
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
OFFLINE = ("shortlist.backtest", "shortlist.forecast")
ABOVE_EDGAR = ("shortlist.data", "shortlist.research", "shortlist.bot")

# (importing module, allowed import). Remove an entry when its import goes away.
ALLOWED = {
    ("shortlist.data.accumulate", "shortlist.backtest"),
    ("shortlist.edgar.cusip_map", "shortlist.data.diskcache"),
}


def _under(name: str, package: str) -> bool:
    return name == package or name.startswith(package + ".")


def _imports(source: str, module: str, is_package: bool) -> set[str]:
    """Absolute dotted names of all imports, lazy ones included. `from a import b` gives `a.b`."""
    package = module.split(".") if is_package else module.split(".")[:-1]
    found: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            base = package[:len(package) - node.level + 1] if node.level else []
            if node.module:
                base = base + node.module.split(".")
            found.update(".".join([*base, alias.name]) for alias in node.names)
    return found


def _violations(source: str, module: str, is_package: bool = False) -> set[str]:
    forbidden: list[str] = []
    if not any(_under(module, p) for p in OFFLINE):
        forbidden += OFFLINE
    if _under(module, "shortlist.edgar"):
        forbidden += ABOVE_EDGAR
    return {name for name in _imports(source, module, is_package)
            if any(_under(name, p) for p in forbidden)}


def _tree_violations() -> set[tuple[str, str]]:
    found: set[tuple[str, str]] = set()
    for path in sorted((SRC / "shortlist").rglob("*.py")):
        parts = list(path.relative_to(SRC).with_suffix("").parts)
        is_package = parts[-1] == "__init__"
        module = ".".join(parts[:-1] if is_package else parts)
        source = path.read_text(encoding="utf-8")
        found.update((module, name) for name in _violations(source, module, is_package))
    return found


def _covers(entry: tuple[str, str], violation: tuple[str, str]) -> bool:
    return entry[0] == violation[0] and _under(violation[1], entry[1])


def test_import_direction():
    found = _tree_violations()
    new = sorted(v for v in found if not any(_covers(a, v) for a in ALLOWED))
    unused = sorted(a for a in ALLOWED if not any(_covers(a, v) for v in found))
    assert not new, f"forbidden imports: {new}"
    assert not unused, f"remove these ALLOWED entries: {unused}"


def test_checker_finds_planted_imports():
    source = """
import shortlist.forecast.panel
from .. import backtest, models
from ..research.assess import assess

def lazy():
    from ..data import merge_snapshots
    from . import cik
    from ..bot import notify
"""
    assert _violations(source, "shortlist.edgar.planted") == {
        "shortlist.forecast.panel",
        "shortlist.backtest",
        "shortlist.research.assess.assess",
        "shortlist.data.merge_snapshots",
        "shortlist.bot.notify",
    }
    assert _violations("from .backtest import x", "shortlist.data", is_package=True) == set()
    assert _violations("from .backtest import x", "shortlist", is_package=True) == {
        "shortlist.backtest.x"}
    assert _violations("from ..forecast import x", "shortlist.backtest.planted") == set()
