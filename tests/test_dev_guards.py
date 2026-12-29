"""Git hooks, the Claude edit hook and `scripts/worktree.sh`, on throwaway repositories with stub `uv` and `gh`."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]
ZERO = "0" * 40

_UV = """#!/usr/bin/env bash
echo "$*" >> "$UV_LOG"
if [ "$1" = sync ]; then
  mkdir -p .venv/bin
  printf '#!/usr/bin/env bash\\necho "%s/src/shortlist/__init__.py"\\n' "${UV_IMPORTS:-$PWD}" > .venv/bin/python
  chmod +x .venv/bin/python
fi
case "$*" in *"${UV_FAIL:-no-such-tool}"*) echo "stub failure"; exit 1 ;; esac
"""


class Repo:
    def __init__(self, tmp: Path):
        self.main, self.home, self.log = tmp / "main", tmp / "worktrees", tmp / "uv.log"
        bin_dir = tmp / "bin"
        bin_dir.mkdir()
        self.log.touch()
        self.merged = tmp / "merged"
        self.merged.touch()
        for name, body in (("uv", _UV), ("gh", f"#!/usr/bin/env bash\ncat {self.merged}\n")):
            (bin_dir / name).write_text(body)
            (bin_dir / name).chmod(0o755)
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")} | {
            "PATH": f"{bin_dir}:{os.environ['PATH']}", "UV_LOG": str(self.log),
            "SHORTLIST_WORKTREES": str(self.home), "GIT_CONFIG_GLOBAL": "/dev/null",
            "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com",
            "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com"}
        self.git("init", "-q", "--bare", "-b", "main", str(tmp / "origin"), cwd=tmp)
        self.git("clone", "-q", str(tmp / "origin"), str(self.main), cwd=tmp)
        self.git("checkout", "-q", "-B", "main")
        for d in (".githooks", "scripts"):
            shutil.copytree(ROOT / d, self.main / d)
        (self.main / ".gitignore").write_text(".venv/\n.cache/\n.env\n")
        (self.main / ".env").write_text("K=v\n")
        self.git("add", ".")
        self.git("commit", "-qm", "start")
        self.git("push", "-q", "origin", "main")

    def call(self, *cmd: str, cwd: Path | None = None, stdin: str = "", **env: str):
        return subprocess.run(cmd, cwd=cwd or self.main, env=self.env | env, input=stdin,
                              capture_output=True, text=True, check=False)

    def git(self, *args: str, cwd: Path | None = None) -> str:
        r = self.call("git", *args, cwd=cwd)
        assert r.returncode == 0, r.stderr
        return r.stdout.strip()

    def tool(self, *args: str, **env: str):
        return self.call("scripts/worktree.sh", *args, **env)

    def new(self, branch: str = "feat/x") -> Path:
        r = self.tool("new", branch)
        assert r.returncode == 0, r.stderr
        return Path(r.stdout.splitlines()[-1])

    def commit(self, path: Path, name: str = "a.txt") -> str:
        (path / name).write_text("a")
        self.git("add", name, cwd=path)
        self.git("commit", "-qm", "work", cwd=path)
        return self.git("rev-parse", "HEAD", cwd=path)


@pytest.fixture
def repo(tmp_path):
    return Repo(tmp_path)


def test_new_makes_a_ready_worktree_outside_the_repo(repo):
    path = repo.new()
    assert path == repo.home / "feat-x"
    assert repo.git("branch", "--show-current", cwd=path) == "feat/x"
    assert (path / ".env").resolve() == repo.main / ".env"
    assert "--extra edgar --extra bot" in repo.log.read_text()


def test_new_stops_if_the_environment_runs_other_code(repo):
    r = repo.tool("new", "feat/x", UV_IMPORTS="/elsewhere")
    assert r.returncode == 1 and "another checkout" in r.stderr


def test_a_commit_works_only_in_a_worktree(repo):
    path = repo.new()
    repo.commit(path)
    (repo.main / "b.txt").write_text("b")
    repo.git("add", "b.txt")
    r = repo.call("git", "commit", "-m", "x")
    assert r.returncode == 1 and "scripts/worktree.sh new" in r.stderr


def test_done_removes_merged_work_and_keeps_the_env_file(repo):
    path = repo.new()
    repo.merged.write_text(repo.commit(path) + "\n")       # as after a squash merge
    r = repo.tool("done", "feat/x")
    assert r.returncode == 0, r.stderr
    assert not path.exists() and "feat/x" not in repo.git("branch")
    assert (repo.main / ".env").read_text() == "K=v\n"


def test_done_keeps_work_that_would_be_lost(repo):
    path = repo.new()
    old = repo.commit(path)
    assert "not merged" in repo.tool("done", "feat/x").stderr
    repo.merged.write_text(old + "\n")
    repo.commit(path, "later.txt")                          # one more commit after the merge
    assert "not merged" in repo.tool("done", "feat/x").stderr
    (path / "new.txt").write_text("n")
    assert "not committed" in repo.tool("done", "feat/x").stderr
    assert path.exists()


def test_done_keeps_large_saved_data(repo):
    path = repo.new()
    (path / ".cache").mkdir()
    (path / ".cache/big").write_bytes(os.urandom(22 << 20))
    r = repo.tool("done", "feat/x")
    assert r.returncode == 1 and "big" in r.stderr and path.exists()
    assert repo.tool("done", "feat/x", "--discard-cache").returncode == 0
    assert not path.exists()


def _push(repo, sha: str, **env: str):
    return repo.call(".githooks/pre-push", "origin", "url", stdin=f"refs/heads/x {sha} refs/heads/x {ZERO}\n", **env)


def test_pre_push_runs_both_checks(repo):
    assert _push(repo, "a" * 40).returncode == 0
    log = repo.log.read_text()
    assert "ruff check --quiet src tests" in log and "basedpyright" in log


@pytest.mark.parametrize("tool", ["ruff", "basedpyright"])
def test_pre_push_stops_on_a_failed_check(repo, tool):
    r = _push(repo, "a" * 40, UV_FAIL=tool)
    assert r.returncode == 1 and f"Failed: {tool}" in r.stderr


def test_pre_push_ignores_a_branch_deletion(repo):
    assert _push(repo, ZERO).returncode == 0
    assert repo.log.read_text() == ""


def _edit(repo, path: Path | str, key: str = "file_path") -> int:
    hook = ROOT / ".claude/hooks/block-main-checkout-edits.sh"
    return repo.call(str(hook), stdin=json.dumps({"tool_input": {key: str(path)}}),
                     CLAUDE_PROJECT_DIR=str(repo.main)).returncode


def test_claude_edits_files_only_in_a_worktree(repo, tmp_path):
    path = repo.new()
    for name in ("scripts/worktree.sh", "new.txt", "new/dir/x.py"):
        assert _edit(repo, repo.main / name) == 2, name
        assert _edit(repo, path / name) == 0, name
    assert _edit(repo, repo.main / "x.ipynb", "notebook_path") == 2
    assert _edit(repo, repo.main / ".env") == 0             # gitignored
    assert _edit(repo, tmp_path / "memory/note.md") == 0    # not in a repository
    assert _edit(repo, ROOT / "README.md") == 0             # another repository


def test_the_claude_edit_hook_is_registered():
    hooks = json.loads((ROOT / ".claude/settings.json").read_text())["hooks"]["PreToolUse"]
    [entry] = [h for h in hooks if "block-main-checkout-edits.sh" in h["hooks"][0]["command"]]
    assert set(entry["matcher"].split("|")) == {"Edit", "Write", "NotebookEdit"}
