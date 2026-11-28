"""AST guards: a helper that `shortlist._util` owns must not be re-implemented locally."""
from __future__ import annotations

import ast
from pathlib import Path

_SRC = Path(__file__).resolve().parents[1] / "src" / "shortlist"


def _modules():
    for path in sorted(_SRC.rglob("*.py")):
        yield path.relative_to(_SRC).as_posix(), ast.parse(path.read_text(), filename=str(path))


def _isinstance_targets(fn: ast.AST) -> set[str]:
    """The type names that `isinstance(x, T)` / `isinstance(x, (T, U))` calls in `fn` test."""
    out: set[str] = set()
    for node in ast.walk(fn):
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                and node.func.id == "isinstance" and len(node.args) == 2):
            types = node.args[1]
            elts = types.elts if isinstance(types, ast.Tuple) else [types]
            out.update(e.id for e in elts if isinstance(e, ast.Name))
    return out


def _tests_finiteness(fn: ast.AST) -> bool:
    """True if `fn` calls `math.isfinite` or mentions `float("inf")`."""
    for node in ast.walk(fn):
        if isinstance(node, ast.Attribute) and node.attr == "isfinite":
            return True
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                and node.func.id == "float" and node.args
                and isinstance(node.args[0], ast.Constant)
                and str(node.args[0].value).lstrip("+-") in ("inf", "infinity")):
            return True
    return False


# A config-knob reader that also clamps a range and catches OverflowError: more than the check.
_ALLOWED = {"research/durability.py _number"}


def _local_finite_number_helpers(tree: ast.AST, module: str) -> list[str]:
    """Functions that test `isinstance(x, (int, float))`, exclude `bool` and test finiteness:
    the numeric-only check that `_util.is_finite_number` / `finite_number` own."""
    bad = []
    for node in ast.walk(tree):
        if (isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                and f"{module} {node.name}" not in _ALLOWED
                and {"int", "float", "bool"} <= _isinstance_targets(node)
                and _tests_finiteness(node)):
            bad.append(f"{module}:{node.lineno} {node.name}")
    return bad


def test_finite_number_check_has_one_home():
    offenders = [hit for module, tree in _modules() if module != "_util.py"
                 for hit in _local_finite_number_helpers(tree, module)]
    assert not offenders, (
        "Use shortlist._util.finite_number / is_finite_number instead of a local copy:\n  "
        + "\n  ".join(offenders))


# Writers that need more than a text write: a gzip stream, and a ZIP that is validated before
# it is moved into place.
_OS_REPLACE_ALLOWED = {"data/store.py save", "edgar/dera.py ensure_quarters"}


def _os_replace_callers(tree: ast.AST, module: str) -> list[str]:
    bad = []
    for fn in ast.walk(tree):
        if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        if f"{module} {fn.name}" in _OS_REPLACE_ALLOWED:
            continue
        for node in ast.walk(fn):
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                    and node.func.attr == "replace" and isinstance(node.func.value, ast.Name)
                    and node.func.value.id == "os"):
                bad.append(f"{module}:{node.lineno} {fn.name}")
    return bad


def test_atomic_text_write_has_one_home():
    offenders = [hit for module, tree in _modules() if module != "_util.py"
                 for hit in _os_replace_callers(tree, module)]
    assert not offenders, (
        "Use shortlist._util.atomic_write_text instead of a local temp + os.replace:\n  "
        + "\n  ".join(offenders))


def _is_form_compare(node: ast.AST) -> bool:
    """`str(getattr(f, "form", ...)) == X`."""
    if not (isinstance(node, ast.Compare) and isinstance(node.ops[0], ast.Eq)):
        return False
    call = node.left
    if not (isinstance(call, ast.Call) and isinstance(call.func, ast.Name)
            and call.func.id == "str" and call.args):
        return False
    inner = call.args[0]
    return (isinstance(inner, ast.Call) and isinstance(inner.func, ast.Name)
            and inner.func.id == "getattr" and len(inner.args) >= 2
            and isinstance(inner.args[1], ast.Constant) and inner.args[1].value == "form")


# These sort on str(filing_date), which orders a None date first; see the convergence notes.
_FORM_FILTER_ALLOWED = {"research/filings.py exact_form_newest_first",
                        "research/filings.py _prior_year_sections",
                        "research/filings.py _latest_exact_10k"}


def test_exact_form_filing_pick_has_one_home():
    offenders = []
    for module, tree in _modules():
        for fn in ast.walk(tree):
            if (not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef))
                    or f"{module} {fn.name}" in _FORM_FILTER_ALLOWED):
                continue
            for comp in ast.walk(fn):
                if isinstance(comp, ast.ListComp) and any(
                        _is_form_compare(cond) for gen in comp.generators for cond in gen.ifs):
                    offenders.append(f"{module}:{comp.lineno} {fn.name}")
    assert not offenders, (
        "Use research.filings.exact_form_newest_first for an exact-form, point-in-time pick:\n  "
        + "\n  ".join(offenders))


def _is_utc_now(node: ast.AST) -> bool:
    """`datetime.now(timezone.utc)` / `datetime.now(tz=timezone.utc)` in any spelling."""
    if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
            and node.func.attr == "now"):
        return False
    args = [*node.args, *(k.value for k in node.keywords)]
    return any(isinstance(a, ast.Attribute) and a.attr == "utc" for a in args)


def test_utc_clock_has_one_home():
    """UTC today and the seconds-precision UTC timestamp come from `_util`."""
    offenders = []
    for module, tree in _modules():
        if module == "_util.py":
            continue
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                    and _is_utc_now(node.func.value)):
                continue
            seconds = any(k.arg == "timespec" and getattr(k.value, "value", None) == "seconds"
                          for k in node.keywords)
            if node.func.attr == "date" or (node.func.attr == "isoformat" and seconds):
                offenders.append(f"{module}:{node.lineno}")
    assert not offenders, (
        "Use shortlist._util.utc_today / utcnow_iso:\n  " + "\n  ".join(offenders))


def _is_local_today(node: ast.AST) -> bool:
    """`date.today`, `datetime.date.today` or `datetime.today`, called or not."""
    if not (isinstance(node, ast.Attribute) and node.attr == "today"):
        return False
    v = node.value
    return ((isinstance(v, ast.Name) and v.id in ("date", "datetime"))
            or (isinstance(v, ast.Attribute) and v.attr == "date"
                and isinstance(v.value, ast.Name) and v.value.id == "datetime"))


def test_no_local_today():
    """The day boundary is UTC everywhere. `date.today()` uses the local zone."""
    offenders = [f"{module}:{node.lineno}" for module, tree in _modules()
                 if module != "_util.py"
                 for node in ast.walk(tree) if _is_local_today(node)]
    assert not offenders, (
        "Use shortlist._util.utc_today instead of a local-zone today:\n  "
        + "\n  ".join(offenders))
