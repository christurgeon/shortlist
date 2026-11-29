import importlib.util
from pathlib import Path

from shortlist.data.models import Profile, Statements, TickerSnapshot
from shortlist.data.store import save

SCRIPT = Path(__file__).resolve().parents[1] / "docs/audits/scripts/flag_firing_rates.py"
spec = importlib.util.spec_from_file_location("flag_firing_rates", SCRIPT)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

_CONFIG = mod.load_config(mod.REPO / "config.yaml")


def _snap(ticker, fcf):
    s = TickerSnapshot(ticker=ticker, as_of="2026-01-15T00:00:00+00:00")
    s.profile = Profile(name=ticker, sector="Tech", market_cap=50e9)
    s.statements = Statements(fiscal_years=[2025], free_cash_flow=[fcf])
    return s


def test_counts_flags_per_ticker_and_skips_non_ticker_files(tmp_path):
    save(_snap("AAA", -1e9), str(tmp_path))
    save(_snap("BBB", 1e9), str(tmp_path))
    (tmp_path / "_runs.jsonl").write_text("{}\n")

    n, counts, names = mod.firing_rates(tmp_path, _CONFIG)

    assert n == 2
    assert counts["cash_burn"] == 1
    assert names["cash_burn"] == ["AAA"]


def test_missing_day_skips_the_ticker(tmp_path):
    save(_snap("AAA", -1e9), str(tmp_path))
    n, counts, _ = mod.firing_rates(tmp_path, _CONFIG, day="2020-01-01")
    assert n == 0 and not counts
