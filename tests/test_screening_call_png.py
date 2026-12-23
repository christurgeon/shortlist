import importlib.util
import pytest
from datetime import date

if importlib.util.find_spec("PIL") is None:
    pytest.skip("Pillow not installed", allow_module_level=True)

from factories import leader_vm, report_vm
from shortlist.bot.report.png import render_glance
from shortlist.bot.report.viewmodel import AssessmentVM


def _vm(call_stance):
    a = AssessmentVM(call_stance=call_stance, call_label="Buy" if call_stance else "")
    ld = leader_vm(subscores={"quality": 80}, assessment=a)
    return report_vm([ld], session=date(2026, 6, 7))


def test_png_renders_with_and_without_call():
    assert render_glance(_vm("BUY")).startswith(b"\x89PNG")
    assert render_glance(_vm("")).startswith(b"\x89PNG")
