from datetime import date

from shortlist.data.accumulate import main
from shortlist.data.cache_prune import Pruned, prune

TODAY = date(2026, 12, 21)


def _put(root, *names):
    for n in names:
        p = root / n
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("1234")


def _left(root):
    return sorted(str(p.relative_to(root)) for p in root.rglob("*") if p.is_file())


def test_deletes_only_dated_files_past_the_limit(tmp_path):
    old = ["yahoo/SPY-2026-12-13.json", "yahoo/BRK-B-2026-06-07.json", "finra/2026-05-15.json"]
    keep = ["yahoo/SPY-2026-12-14.json", "yahoo/SPY-2026-12-21.json", "yahoo/notes.json",
            "yahoo/AAPL-fullhist-2026-07-19.json", "yahoo/AAPL-fullhist-splits-2026-09-25.json",
            "yahoo/SPY-2026-07-19.json.tmp", "finra/x-2026-01-01.json",
            "yahoo/SPY-2026-13-45.json", "yahoo/sub/SPY-2020-01-01.json",
            "finra/2026-11-30.json", "sec_xbrl/CIK0000001800-2026-07.json",
            "lda/lobby-ABT-2020-01-01.json", "SPY-2020-01-01.json"]
    _put(tmp_path, *old, *keep)

    assert prune(tmp_path, TODAY, dry_run=True) == {"yahoo": Pruned(2, 8), "finra": Pruned(1, 4)}
    assert _left(tmp_path) == sorted(old + keep)

    assert prune(tmp_path, TODAY) == {"yahoo": Pruned(2, 8), "finra": Pruned(1, 4)}
    assert _left(tmp_path) == sorted(keep)


def test_a_link_is_not_deleted(tmp_path):
    target = tmp_path / "target.json"
    target.write_text("x")
    (tmp_path / "yahoo").mkdir()
    link = tmp_path / "yahoo" / "SPY-2020-01-01.json"
    link.symlink_to(target)
    assert prune(tmp_path, TODAY) == {"yahoo": Pruned(0, 0)}
    assert link.is_symlink() and target.exists()


def test_a_missing_root_is_not_an_error(tmp_path):
    assert prune(tmp_path / "none", TODAY) == {}


def test_cli_dry_run_keeps_the_file_and_a_run_deletes_it(tmp_path, capsys):
    _put(tmp_path, "yahoo/SPY-2020-01-01.json")
    assert main(["prune-cache", "--cache-root", str(tmp_path), "--dry-run"]) == 0
    assert "would delete 1 file(s)" in capsys.readouterr().out
    assert _left(tmp_path) == ["yahoo/SPY-2020-01-01.json"]
    assert main(["prune-cache", "--cache-root", str(tmp_path)]) == 0
    assert "deleted 1 file(s)" in capsys.readouterr().out
    assert _left(tmp_path) == []
