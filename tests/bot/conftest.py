import pytest


@pytest.fixture(autouse=True)
def _jobs_db_in_tmp(tmp_path_factory, monkeypatch):
    """The default job file is relative to the working directory: keep it out of the checkout."""
    monkeypatch.setattr("shortlist.bot.jobs.DEFAULT_PATH",
                        str(tmp_path_factory.mktemp("jobs") / "jobs.sqlite"))
