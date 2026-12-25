"""Bind KNOWN_GATES to the gate literals (an AST scan of all of scoring.py) and
KNOWN_FLAGS to the names in _FLAG_RULES. A new gate or flag fails CI until
declared (and, via the glossary completeness test in tests/bot/test_glossary.py,
documented in /explain)."""
import ast
import inspect

import pytest

import shortlist.scoring as scoring

_EMIT_LISTS = {"tripped", "out", "flags"}
_EMIT_METHODS = {"append", "extend", "insert"}


def _appended_literals(source: str) -> set[str]:
    """Every string constant that the module adds to a list in _EMIT_LISTS."""
    values: list[ast.AST] = []
    for node in ast.walk(ast.parse(source)):
        if (isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr in _EMIT_METHODS
                and isinstance(node.func.value, ast.Name)
                and node.func.value.id in _EMIT_LISTS):
            values.extend(node.args)
        elif (isinstance(node, ast.AugAssign) and isinstance(node.op, ast.Add)
                and isinstance(node.target, ast.Name) and node.target.id in _EMIT_LISTS):
            values.append(node.value)
    return {sub.value for value in values for sub in ast.walk(value)
            if isinstance(sub, ast.Constant) and isinstance(sub.value, str)}


def test_emitted_literals_are_the_declared_gates():
    # a flag literal outside _FLAG_RULES fails here, even when it is declared
    assert _appended_literals(inspect.getsource(scoring)) == scoring.KNOWN_GATES


def test_flag_rules_are_the_declared_flags():
    names = [name for name, _ in scoring._FLAG_RULES]
    assert set(names) == scoring.KNOWN_FLAGS
    assert len(names) == len(set(names))


@pytest.mark.parametrize("stmt", [
    'flags.append("bogus")', 'out.extend(["bogus"])', 'flags += ["bogus"]'])
def test_scan_sees_a_new_emitter(stmt):
    source = inspect.getsource(scoring) + f"\ndef _new(flags, out):\n    {stmt}\n"
    assert "bogus" in _appended_literals(source)


def test_declared_sets_are_complete_and_disjoint():
    assert len(scoring.KNOWN_GATES) == 3
    assert len(scoring.KNOWN_FLAGS) == 23
    assert not scoring.KNOWN_GATES & scoring.KNOWN_FLAGS
    assert set(scoring._FILING_STREAM_FLAGS) <= scoring.KNOWN_FLAGS


def test_theme_descriptions_bound_to_declared_sets():
    # theme.py's report-legend maps enumerate the same names; bind them
    # into the same tripwire so a new flag can't go green with a stale legend
    from shortlist.bot.report import theme
    assert set(theme.GATE_DESCRIPTIONS) == scoring.KNOWN_GATES
    assert set(theme.FLAG_DESCRIPTIONS) == scoring.KNOWN_FLAGS


def test_every_code_has_a_plain_label():
    from shortlist.bot.report import plain
    assert set(plain.CODE_LABELS) == scoring.KNOWN_GATES | scoring.KNOWN_FLAGS
    assert plain.NEUTRAL_FLAGS <= scoring.KNOWN_FLAGS
