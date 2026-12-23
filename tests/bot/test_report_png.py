import io
import pytest

pytest.importorskip("PIL")
from PIL import Image
from factories import leader_vm, report_vm
from shortlist.bot.report.png import render_glance

_ALL = ["quality", "moat", "growth", "value", "momentum", "insider", "risk"]


def _leader(t, c, subs=None):
    return leader_vm(ticker=t, composite=c,
                     subscores=subs or {"quality": 90, "moat": None, "growth": 60, "value": 40,
                                        "momentum": 5, "insider": 50, "risk": 70})


def _vm(leaders):
    return report_vm(leaders)


def test_render_returns_valid_png_bytes():
    out = render_glance(_vm([_leader(f"T{i}", 80 - i) for i in range(6)]))
    assert isinstance(out, bytes) and out[:8] == b"\x89PNG\r\n\x1a\n"
    assert Image.open(io.BytesIO(out)).format == "PNG"


def test_height_scales_with_row_count():
    h3 = Image.open(io.BytesIO(render_glance(_vm([_leader(f"T{i}", 70) for i in range(3)])))).height
    h12 = Image.open(io.BytesIO(render_glance(_vm([_leader(f"T{i}", 70) for i in range(12)])))).height
    assert h12 > h3


def test_empty_renders_a_valid_card_not_a_crash():
    out = render_glance(_vm([]))
    assert Image.open(io.BytesIO(out)).format == "PNG"


def test_all_none_subscores_render(tmp_path):
    nones = dict.fromkeys(_ALL)
    out = render_glance(_vm([_leader("BNK", 0.0, subs=nones)]))
    assert Image.open(io.BytesIO(out)).format == "PNG"   # masked bank -> all gray, no crash
