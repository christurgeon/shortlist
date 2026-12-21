"""Every sec.gov request must be ATTRIBUTABLE in `RunManifest.sec_requests`.

`sec_throttle()` counts an unlabelled call as `unattributed` so no request can vanish from
the budget — but `unattributed` is a fallback, not a destination. The first production
measurement (2026-08-06) showed 10 of 756 requests landing there, i.e. 1.3% of the budget
invisible in the artifact the whole discovery workstream is being sized from.

This is an AST scan rather than a runtime assertion because the failure is a *missing
argument at a call site*, which no amount of exercising the happy path will surface: an
unlabelled call still works, still paces correctly, and still counts. Only reading the
source catches it. Same reasoning as the `KNOWN_GATES`/glossary binding scan.
"""
from __future__ import annotations

import ast
import re
from pathlib import Path

_SRC = Path(__file__).resolve().parents[1] / "src" / "shortlist"

# Deliberately NOT scanned: `symbology.py`'s module-local `_throttle()`. That paces
# **archive.org** (Wayback CDX snapshots), a different host with its own budget — it is not
# a sec.gov consumer and must never be given a `sec_requests` label. The scan therefore
# matches the SEC convention (`throttle(...)`, a `SecThrottle` held in a parameter, plus
# the direct `sec_throttle()(...)` form) and not the bare `_throttle` name.
_SEC_CALL_NAMES = {"throttle", "sec_throttle_call"}


# A URL with a path, on a host the shared budget covers. A bare origin (a Referer header) and
# a Wayback URL that embeds a sec.gov address do not match. The scan cannot see a request that
# goes through edgartools, because the module then holds no URL.
_SEC_REQUEST_URL = re.compile(r"https?://(?:data|efts|www)\.sec\.gov/\w")


def _is_throttle_call(node: ast.AST) -> bool:
    """`throttle(...)`, `sec_throttle()(...)` or `(throttle or sec_throttle())(...)`. A bare
    `sec_throttle()` only returns the throttle, so it does not count."""
    if not isinstance(node, ast.Call):
        return False
    fn = node.func
    if isinstance(fn, ast.Name):
        return fn.id == "throttle"
    return isinstance(fn, (ast.Call, ast.BoolOp)) and any(
        isinstance(n, ast.Name) and n.id in ("throttle", "sec_throttle") for n in ast.walk(fn))


def _has_sec_url(tree: ast.AST, *, skip: str = "\0") -> bool:
    return any(isinstance(n, ast.Constant) and isinstance(n.value, str) and skip not in n.value
               and _SEC_REQUEST_URL.match(n.value) for n in ast.walk(tree))


def _unthrottled_sec_requests(tree: ast.Module, module: str) -> list[str]:
    """A module with a sec.gov request URL and no throttle call, plus each function that
    passes a module-level sec.gov URL to `.get(...)` with no throttle call of its own. The
    EFTS client throttles in a shared retry helper, so only the module check applies to it."""
    bad: list[str] = []
    if _has_sec_url(tree) and not any(map(_is_throttle_call, ast.walk(tree))):
        bad.append(module)
    urls = {t.id for n in tree.body if isinstance(n, ast.Assign)
            and _has_sec_url(n.value, skip="efts.sec.gov")
            for t in n.targets if isinstance(t, ast.Name)}
    for fn in ast.walk(tree):
        if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        gets = [n for n in ast.walk(fn) if isinstance(n, ast.Call)
                and isinstance(n.func, ast.Attribute) and n.func.attr == "get"
                and any(isinstance(a, ast.Name) and a.id in urls
                        for arg in n.args for a in ast.walk(arg))]
        if gets and not any(map(_is_throttle_call, ast.walk(fn))):
            bad.append(f"{module}:{gets[0].lineno} {fn.name}")
    return bad


def _throttle_calls_missing_a_label(tree: ast.AST, module: str) -> list[str]:
    """Find `throttle(...)` / `sec_throttle()(...)` calls made with no consumer label."""
    bad: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        fn = node.func
        name = None
        if isinstance(fn, ast.Name):
            name = fn.id
        elif isinstance(fn, ast.Call):
            # `sec_throttle()("dera")` — the OUTER call is the throttle invocation.
            inner = fn.func
            if isinstance(inner, ast.Name) and inner.id == "sec_throttle":
                name = "sec_throttle_call"
        if name not in _SEC_CALL_NAMES:
            continue
        if not node.args:
            bad.append(f"{module}:{node.lineno}")
    return bad


def test_every_sec_throttle_call_site_passes_a_consumer_label():
    offenders: list[str] = []
    for path in sorted(_SRC.rglob("*.py")):
        if path.name == "sec_throttle.py":      # the implementation defines the contract
            continue
        tree = ast.parse(path.read_text(), filename=str(path))
        rel = path.relative_to(_SRC).as_posix()
        offenders.extend(_throttle_calls_missing_a_label(tree, rel))
    assert not offenders, (
        "Unlabelled sec.gov throttle call sites — these land in `unattributed` and become "
        "invisible in RunManifest.sec_requests:\n  " + "\n  ".join(offenders))


def test_every_sec_request_draws_on_the_shared_throttle():
    offenders: list[str] = []
    for path in sorted(_SRC.rglob("*.py")):
        tree = ast.parse(path.read_text(), filename=str(path))
        offenders.extend(_unthrottled_sec_requests(tree, path.relative_to(_SRC).as_posix()))
    assert not offenders, "sec.gov requests with no sec_throttle() call:\n  " + "\n  ".join(offenders)


def test_the_missing_call_guard_matches_requests_only():
    def scan(src: str) -> list[str]:
        return _unthrottled_sec_requests(ast.parse(src), "m.py")

    assert scan('U = "https://data.sec.gov/x.json"') == ["m.py"]
    assert scan('def f(c, i):\n    c.get(f"https://www.sec.gov/a/{i}")') == ["m.py"]
    assert scan('U = "https://www.sec.gov/x"\n'
                'def f(c, throttle):\n    throttle("f")\n    c.get(U)\n'
                'def g(c):\n    c.get(U)') == ["m.py:6 g"]
    assert scan('U = "https://www.sec.gov/x"\nt = sec_throttle()') == ["m.py"]
    assert scan('H = {"Referer": "https://www.sec.gov/"}') == []
    assert scan('U = "http://web.archive.org/web/1id_/https://www.sec.gov/files/x.json"') == []
