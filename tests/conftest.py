import tempfile
from pathlib import Path

import pytest

from shortlist import cache as cache_mod
from shortlist.config import load_config


@pytest.fixture(autouse=True, scope="session")
def _contain_mkdtemp(tmp_path_factory):
    """Point bare `tempfile.mkdtemp()` calls into pytest's basetemp, which pytest prunes,
    so tests that never clean up do not accumulate directories in /tmp."""
    old = tempfile.tempdir
    tempfile.tempdir = str(tmp_path_factory.mktemp("mkdtemp"))
    yield
    tempfile.tempdir = old


@pytest.fixture
def shipped_config():
    """The repository's config.yaml, loaded again for each test because tests mutate it."""
    return load_config(Path(__file__).resolve().parents[1] / "config.yaml")


@pytest.fixture(autouse=True)
def _isolate_http_cache(tmp_path, monkeypatch):
    """Keep the on-by-default global cache out of the real repo-root .cache/ and stop
    cached rows leaking between tests (which would break call-count assertions). The
    global is disabled before each test, and the DEFAULT path points into tmp so an
    entrypoint that re-enables the cache with the default path never writes the repo.
    Tests that want a real cache build their own HttpCache(tmp_path) or call
    configure_default_cache(..., path=tmp) explicitly."""
    monkeypatch.setattr(cache_mod, "_DEFAULT_PATH", str(tmp_path / "http.sqlite"))
    cache_mod.reset_default_cache()
    cache_mod.configure_default_cache(enabled=False)
    yield
    cache_mod.reset_default_cache()


@pytest.fixture(autouse=True)
def _isolate_read_gaps(tmp_path, monkeypatch):
    """A test that runs an entry point must not write to the real list."""
    from shortlist import read_gaps
    monkeypatch.setattr(read_gaps, "_origin", None)
    monkeypatch.setattr(read_gaps, "default_path", lambda: tmp_path / "read_gaps.jsonl")


@pytest.fixture(autouse=True)
def _no_alphavantage_key(monkeypatch):
    """The shipped config enables Alpha Vantage. Without this, any test that runs the
    research phase with a real key in the environment would spend the shared daily quota."""
    # Empty, not deleted: load_env() never overrides a set variable, so an entrypoint that
    # loads .env cannot bring the real key back.
    monkeypatch.setenv("ALPHAVANTAGE_API_KEY", "")


@pytest.fixture(autouse=True)
def _isolate_alphavantage_state(tmp_path, monkeypatch):
    """Keep the budget file and health ledger out of the shared ~/.cache/shortlist/, whatever
    paths a test's config names."""
    from shortlist import alphavantage
    real = alphavantage.config_block

    def isolated(config):
        return {**real(config), "budget_path": str(tmp_path / "av_budget.json"),
                "health_path": str(tmp_path / "source_health.json")}

    monkeypatch.setattr(alphavantage, "config_block", isolated)


@pytest.fixture(autouse=True)
def _no_live_ticker_table(monkeypatch):
    """A SEC_IDENTITY in the environment would make each ticker lookup read SEC's table."""
    from shortlist.edgar import registrant
    monkeypatch.setattr(registrant, "_table", dict)


@pytest.fixture(autouse=True)
def _no_claude_block(monkeypatch):
    """The usage limit or lost login that one test simulates must not reach the next test."""
    from shortlist.research import claude_cli
    monkeypatch.setattr(claude_cli, "_blocked", None)
    monkeypatch.setattr(claude_cli, "_retry_at", None)
