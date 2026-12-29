import pytest


@pytest.fixture(autouse=True)
def _jobs_db_in_tmp(tmp_path_factory, monkeypatch):
    """The default job file is relative to the working directory: keep it out of the checkout."""
    monkeypatch.setattr("shortlist.bot.jobs.DEFAULT_PATH",
                        str(tmp_path_factory.mktemp("jobs") / "jobs.sqlite"))


@pytest.fixture(autouse=True)
def _ideas_in_tmp(tmp_path_factory, monkeypatch):
    """The same for the schedule and the record of the idea feed."""
    from shortlist.ideas import DEFAULTS
    folder = tmp_path_factory.mktemp("ideas")
    # Off: a runner in a test would start a search after 13:00 UTC.
    monkeypatch.setitem(DEFAULTS, "enabled", False)
    monkeypatch.setitem(DEFAULTS, "state", str(folder / "ideas.json"))
    monkeypatch.setitem(DEFAULTS, "log", str(folder / "ideas.jsonl"))
