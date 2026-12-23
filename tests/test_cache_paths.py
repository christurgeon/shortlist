"""Pins every default cache path, because a changed path starts an empty cache."""

import ast
import importlib.util
import inspect
import re
from pathlib import Path

import pytest

from shortlist import alphavantage, cache, source_health
from shortlist.backtest import cli as backtest_cli
from shortlist.backtest import earnings_history
from shortlist.data import accumulate, apewisdom, efts, macro, nasdaq_universe, yahoo_chart
from shortlist.data.sources.finra import FinraSource
from shortlist.data.sources.govcontracts import GovContractsSource
from shortlist.data.sources.lobbying import LobbyingSource
from shortlist.data.sources.wsb import WsbSource
from shortlist.edgar import cik_tickers, cusip_map
from shortlist.research import durability

_AV_EARNINGS = "~/.cache/shortlist/av_earnings"


def _default(func, name):
    return inspect.signature(func).parameters[name].default


@pytest.mark.parametrize("func, name, expected", [
    (apewisdom.fetch_wsb_mentions, "cache_dir", ".cache/apewisdom"),
    (nasdaq_universe.fetch_universe, "cache_dir", ".cache/nasdaq_universe"),
    (efts.fetch_eightk_day, "cache_dir", ".cache/efts"),
    (efts.fetch_eightk_window, "cache_dir", ".cache/efts"),
    (efts.fetch_phrase_day, "cache_dir", ".cache/efts_buyback"),
    (efts.fetch_phrase_window, "cache_dir", ".cache/efts_buyback"),
    (WsbSource.__init__, "cache_dir", ".cache/apewisdom"),
    (LobbyingSource.__init__, "cache_dir", ".cache/lda"),
    (GovContractsSource.__init__, "cache_dir", ".cache/usaspending"),
    (FinraSource.__init__, "cache_dir", ".cache/finra"),
    (cusip_map.fetch_ftd_files, "cache_dir", ".cache/sec_ftd"),
    (cusip_map.load_cusip_resolver, "resolver_cache_dir", ".cache/sec_tickers"),
    (cusip_map.load_cusip_resolver, "ftd_cache_dir", ".cache/sec_ftd"),
    (cik_tickers.load_raw_company_tickers, "cache_dir", ".cache/sec_tickers"),
    (cik_tickers.load_cik_to_ticker, "cache_dir", ".cache/sec_tickers"),
    (source_health.record, "path", "~/.cache/shortlist/source_health.json"),
    (source_health.pending_alerts, "path", "~/.cache/shortlist/source_health.json"),
])
def test_signature_default(func, name, expected):
    assert _default(func, name) == expected


def test_constant_defaults(monkeypatch):
    # conftest redirects the HTTP cache; read the shipped value from a fresh execution.
    spec = cache.__spec__
    fresh = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fresh)
    assert fresh._DEFAULT_PATH == ".cache/http.sqlite"
    assert yahoo_chart.CACHE_DIR == ".cache/yahoo"
    assert apewisdom._DEFAULT_CACHE_DIR == ".cache/apewisdom"
    assert efts.BUYBACK_CACHE_DIR == ".cache/efts_buyback"
    assert Path(".cache/fred") == macro._CACHE_DIR
    assert durability.DEFAULT_CACHE_DIR == ".cache/durability-live"
    assert earnings_history.DEFAULT_CACHE_DIR == _AV_EARNINGS
    assert source_health.DEFAULT_PATH == "~/.cache/shortlist/source_health.json"
    assert alphavantage._DEFAULTS["budget_path"] == "~/.cache/shortlist/alphavantage_budget.json"
    assert alphavantage._DEFAULTS["health_path"] == "~/.cache/shortlist/source_health.json"


def test_argparse_defaults():
    args = backtest_cli.build_arg_parser().parse_args([])
    assert args.xbrl_cache_dir == ".cache/sec_xbrl"
    assert args.av_cache_dir == _AV_EARNINGS
    assert args.cache_dir == ".cache/yahoo"
    parser = accumulate.build_arg_parser()
    assert parser.parse_args(["av-earnings"]).cache_dir == _AV_EARNINGS
    assert parser.parse_args(["prune-cache"]).cache_root == ".cache"


def test_only_cache_paths_spells_a_cache_directory():
    src = Path(__file__).parents[1] / "src" / "shortlist"
    spelled = re.compile(r"(?<!\w)\.cache(/|$)")
    found = []
    for path in sorted(src.rglob("*.py")):
        if path == src / "cache_paths.py":
            continue
        tree = ast.parse(path.read_text())
        owners = (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)
        docstrings = {id(n.body[0].value) for n in ast.walk(tree)
                      if isinstance(n, owners) and n.body and isinstance(n.body[0], ast.Expr)}
        found += [f"{path.relative_to(src)}:{n.lineno} {n.value!r}" for n in ast.walk(tree)
                  if isinstance(n, ast.Constant) and isinstance(n.value, str)
                  and id(n) not in docstrings and spelled.search(n.value)]
    assert found == []
