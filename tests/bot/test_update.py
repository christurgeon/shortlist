"""The updater against a real git repository. `uv`, systemd and GitHub are fakes."""
import json
import sqlite3
import subprocess

import pytest
from shortlist.bot.jobs import JobStore
from shortlist.bot.update import Host, StepFailed, Updater


def _git(cwd, *args):
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args], cwd=cwd,
                          check=True, capture_output=True, text=True).stdout.strip()


class FakeHost(Host):
    def __init__(self, root, store):
        super().__init__(root)
        self.store, self.pid, self.calls, self.ci = store, 100, [], True
        self.units = {"Restart": "always", "ActiveState": "active"}
        self.nightly = "inactive"
        self.broken = lambda cmd: False         # which command fails
        self.starts = lambda version: True      # does the bot poll on this version?

    def version(self): return (self.root / "version").read_text()

    def run(self, *args, timeout=600):
        if args[0] == "git":
            return super().run(*args, timeout=timeout)
        self.calls.append(" ".join(args))
        if self.broken(" ".join(args)):
            raise StepFailed(f"{args[1]} failed")
        return ""

    def unit(self, name, prop):
        return self.nightly if name != "shortlist-bot.service" else self.units[prop]

    def bot_pid(self): return self.pid

    def stop_bot(self, pid):
        self.pid += 1
        self.calls.append(f"restart on {self.version()}")
        if self.starts(self.version()):
            self.store.set_fact("polling", str(self.pid))

    def ci_passed(self, sha): return self.ci


@pytest.fixture
def world(tmp_path):
    """(host, updater, said, commit): `commit` puts a new version on the main branch of origin."""
    origin, root = tmp_path / "origin", tmp_path / "opt"
    origin.mkdir()
    _git(origin, "init", "-q", "-b", "main")

    def commit(version, path="version"):
        (origin / path).parent.mkdir(exist_ok=True)
        (origin / path).write_text(version)
        _git(origin, "add", "-A")
        _git(origin, "commit", "-qm", f"feat: {version}")
        return _git(origin, "rev-parse", "HEAD")
    commit("v1")
    _git(tmp_path, "clone", "-q", str(origin), str(root))
    store, said = JobStore(root / "state" / "jobs.sqlite"), []
    host = FakeHost(root, store)
    return host, Updater(host, store, lambda text: said.append(text) or True, sleep=lambda s: None), said, commit


def test_a_new_version_is_installed_tested_and_started(world):
    host, up, said, commit = world
    up.check()
    assert host.calls == [] and said == []              # nothing new
    commit("v2")
    up.check()
    assert [c.split()[0] for c in host.calls] == ["uv", ".venv/bin/shortlist", ".venv/bin/shortlist-update", "restart"]
    assert host.version() == "v2" and len(said) == 1 and "• feat: v2" in said[0]
    up.check()
    assert len(said) == 1
    host.store.ready(host.store.accept(1, "deep", ("NKE",)), 1)
    assert host.store.take() is not None                # requests run again


@pytest.mark.parametrize("ci", [None, False])
def test_a_version_waits_for_a_successful_ci_run(world, ci):
    host, up, said, commit = world
    commit("v2")
    host.ci = ci
    up.check()
    assert host.version() == "v1" and said == [] and host.calls == []


def test_the_stop_file_turns_updates_off(world):
    host, up, _, commit = world
    commit("v2")
    (host.root / "state" / "STOP_UPDATE").touch()
    up.check()
    assert host.version() == "v1"


def test_an_update_waits_for_a_running_request_and_a_nightly_job(world):
    host, up, _, commit = world
    commit("v2")
    host.nightly = "activating"
    up.check()
    assert host.version() == "v1"
    host.nightly = "inactive"
    host.store.ready(host.store.accept(1, "deep", ("NKE",)), 1)
    job = host.store.take()
    up.check()
    assert host.version() == "v1"
    host.store.done(job.id)
    up.check()
    assert host.version() == "v2"


def test_no_request_starts_during_the_install(world):
    host, up, _, commit = world
    commit("v2")
    host.store.ready(host.store.accept(1, "deep", ("NKE",)), 1)
    taken = []
    host.broken = lambda cmd: taken.append(host.store.take()) or False
    up.check()
    assert taken and set(taken) == {None} and host.store.take() is not None


@pytest.mark.parametrize("fail", ["uv sync", "--demo", "shortlist-update"])
def test_a_version_that_fails_its_test_never_starts(world, fail):
    host, up, said, commit = world
    commit("v2")
    host.broken = lambda cmd: fail in cmd and host.version() == "v2"
    up.check()
    assert host.version() == "v1" and "restart on v2" not in host.calls
    assert len(said) == 1 and "did not work" in said[0]
    up.check()
    assert len(said) == 1                               # it does not try this version again
    commit("v3")
    up.check()
    assert host.version() == "v3" and "• feat: v3" in said[1]


def test_a_bot_that_does_not_poll_gets_the_old_version_back(world):
    host, up, said, commit = world
    commit("v2")
    host.starts = lambda version: version == "v1"
    up.check()
    assert host.calls[-1] == "restart on v1" and host.version() == "v1"
    assert "previous version" in said[0]


def test_a_failed_return_gives_the_command(world):
    host, up, said, commit = world
    commit("v2")
    host.starts = lambda version: False
    up.check()
    assert "sudo bash deploy/install_opt_shortlist.sh" in said[0]


def test_a_change_of_the_server_setup_is_only_announced(world):
    host, up, said, commit = world
    commit("notes", "deploy/README.md")
    up.check()
    assert "now runs" in said[0]
    commit("unit", "deploy/x.service")
    up.check()
    up.check()
    assert len(said) == 2 and "sudo bash" in said[1] and not (host.root / "deploy/x.service").exists()


def test_local_changes_stop_the_update(world):
    host, up, said, commit = world
    commit("v2")
    (host.root / "version").write_text("edited")
    up.check()
    up.check()
    assert host.version() == "edited" and len(said) == 1 and "local changes" in said[0]


def test_without_the_new_unit_setting_the_bot_is_not_stopped(world):
    host, up, said, commit = world
    commit("v2")
    host.units["Restart"] = "on-failure"
    up.check()
    assert host.version() == "v1" and "sudo bash" in said[0]


def test_an_interrupted_install_is_finished(world):
    host, up, said, commit = world
    commit("v2")
    def power_cut(cmd): raise KeyboardInterrupt
    host.broken = power_cut
    with pytest.raises(KeyboardInterrupt):
        up.check()
    assert json.loads((host.root / "state" / "update.json").read_text())["pending"]
    host.broken = lambda cmd: False
    up.check()
    up.check()
    assert host.calls[-1] == "restart on v2" and len(said) == 1


def test_a_stopped_bot_stays_stopped(world):
    host, up, said, commit = world
    commit("v2")
    host.pid, host.units["ActiveState"] = 0, "inactive"
    up.check()
    assert host.version() == "v2" and not any("restart" in c for c in host.calls)


def test_a_freeze_ends_by_itself(tmp_path):
    store = JobStore(tmp_path / "jobs.sqlite")
    store.ready(store.accept(1, "screen", ("NKE",)), 1)
    assert store.freeze(600) and store.take() is None
    with sqlite3.connect(store.path) as db:
        db.execute("UPDATE facts SET value = datetime('now', '-1 second')")
    assert store.take() is not None
    assert store.freeze(600) is False                   # a request runs


@pytest.mark.parametrize("runs, passed", [
    ([], None), ([("in_progress", None)], None), ([("completed", "success")], True),
    ([("completed", "success"), ("completed", "failure")], False)])
def test_ci_needs_each_check_to_succeed(world, monkeypatch, runs, passed):
    host, *_ = world
    _git(host.root, "remote", "set-url", "origin", "https://github.com/me/repo.git")
    seen = []
    class Answer:
        status_code = 200
        def json(self): return {"check_runs": [{"status": s, "conclusion": c} for s, c in runs]}
    monkeypatch.setattr("shortlist.bot.update.httpx.get", lambda url, **k: seen.append(url) or Answer())
    assert Host.ci_passed(host, "abc") is passed
    assert seen == ["https://api.github.com/repos/me/repo/commits/abc/check-runs"]


def _interrupt(host, up):
    def power_cut(cmd): raise KeyboardInterrupt
    host.broken = power_cut
    with pytest.raises(KeyboardInterrupt):
        up.check()
    host.broken = lambda cmd: False


def test_an_install_by_hand_after_an_interruption_stays(world):
    host, up, said, commit = world
    commit("v2")
    _interrupt(host, up)
    commit("v3", "deploy/x.service")
    newest = commit("v4")
    _git(host.root, "pull", "-q")
    up.check()
    assert _git(host.root, "rev-parse", "HEAD") == newest and said == [] and len(host.calls) == 1


def test_an_interrupted_return_does_not_try_the_bad_version_again(world):
    host, up, said, commit = world
    bad = commit("v2")
    _interrupt(host, up)
    up._remember(bad=bad)
    up.check()
    assert "restart on v2" not in host.calls and host.version() == "v1" and len(said) == 1


def test_a_full_disk_does_not_stop_the_return(world, monkeypatch):
    host, up, said, commit = world
    commit("v2")
    real = up._remember
    def full(**changes):
        if "bad" in changes:
            raise OSError("No space left on device")
        real(**changes)
    monkeypatch.setattr(up, "_remember", full)
    host.broken = lambda cmd: "uv sync" in cmd and host.version() == "v2"
    up.check()
    assert host.version() == "v1" and "did not work" in said[0]


def test_a_notice_that_did_not_arrive_or_a_new_problem_is_sent_again(world):
    host, up, said, commit = world
    commit("v2")
    (host.root / "version").write_text("edited")
    send, up.say = up.say, lambda text: False
    up.check()
    up.say = send
    up.check()
    assert len(said) == 1
    _git(host.root, "checkout", "-q", "version")
    up.check()
    commit("v3")
    (host.root / "version").write_text("edited")
    up.check()
    assert host.version() == "edited" and len(said) == 3 and said[2] == said[0]


def test_github_that_never_answers_is_reported_once(world):
    host, up, said, _ = world
    _git(host.root, "remote", "set-url", "origin", str(host.root / "missing"))
    for _ in range(105):
        up.check()
    assert len(said) == 1 and "GitHub" in said[0]


def test_a_bot_that_ended_before_the_stop_is_no_error(tmp_path):
    ended = subprocess.Popen(["true"])
    ended.wait()
    Host(tmp_path).stop_bot(ended.pid)
