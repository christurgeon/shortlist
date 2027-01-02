import os
from datetime import date

from shortlist.data.accumulate import main
from shortlist.data.cache_prune import Pruned, filing_cache, prune, prune_filings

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
    args = ["prune-cache", "--cache-root", str(tmp_path), "--filing-cache", str(tmp_path / "none")]
    assert main([*args, "--dry-run"]) == 0
    assert "would delete 1 file(s)" in capsys.readouterr().out
    assert _left(tmp_path) == ["yahoo/SPY-2020-01-01.json"]
    assert main(args) == 0
    assert "deleted 1 file(s)" in capsys.readouterr().out
    assert _left(tmp_path) == []


NOW = 1_800_000_000.0


def _download(root, name, *ages_in_days):
    """A data file, its .meta and its .lock, each with its own age."""
    for suffix, age in zip(("", ".meta", ".lock"), ages_in_days, strict=True):
        _put(root, name + suffix)
        os.utime(root / (name + suffix), (NOW - age * 86400,) * 2)


def test_deletes_only_downloads_that_are_old_in_every_file(tmp_path):
    _download(tmp_path, "www.sec.gov/old.txt-0a1b2c3d", 4, 4, 4)
    _download(tmp_path, "data.sec.gov/old.json-0a1b2c3d", 9, 9, 9)
    _download(tmp_path, "www.sec.gov/new.txt-0a1b2c3d", 2, 2, 2)
    _download(tmp_path, "www.sec.gov/checked-again.txt-0a1b2c3d", 9, 1, 9)
    _download(tmp_path, "www.sec.gov/in-use.txt-0a1b2c3d", 9, 9, 0)
    _download(tmp_path, "www.sec.gov/notes.txt", 9, 9, 9)
    _download(tmp_path, "other.example/old.txt-0a1b2c3d", 9, 9, 9)
    _download(tmp_path, "www.sec.gov/sub/old.txt-0a1b2c3d", 9, 9, 9)
    before = _left(tmp_path)

    assert prune_filings(tmp_path, NOW, dry_run=True) == Pruned(6, 24)
    assert _left(tmp_path) == before

    assert prune_filings(tmp_path, NOW) == Pruned(6, 24)
    assert set(before) - set(_left(tmp_path)) == {f"{n}{s}" for n in ("www.sec.gov/old.txt-0a1b2c3d", "data.sec.gov/old.json-0a1b2c3d")
                                                  for s in ("", ".meta", ".lock")}


def test_filing_links_and_a_missing_cache_are_left_alone(tmp_path):
    target = tmp_path / "target.txt"
    target.write_text("x")
    (tmp_path / "www.sec.gov").mkdir()
    link = tmp_path / "www.sec.gov" / "a.txt-0a1b2c3d"
    link.symlink_to(target)
    (tmp_path / "data.sec.gov").symlink_to(tmp_path / "www.sec.gov")
    assert prune_filings(tmp_path, NOW * 2) == Pruned(0, 0)
    assert link.is_symlink() and target.exists()
    assert prune_filings(tmp_path / "none", NOW) == Pruned(0, 0)


def test_the_cache_folder_is_the_one_that_edgartools_uses(monkeypatch, tmp_path):
    monkeypatch.setenv("EDGAR_LOCAL_DATA_DIR", str(tmp_path))
    assert filing_cache() == tmp_path / "_tcache"
    monkeypatch.delenv("EDGAR_LOCAL_DATA_DIR")
    monkeypatch.setenv("HOME", str(tmp_path))
    assert filing_cache() == tmp_path / ".edgar" / "_tcache"
