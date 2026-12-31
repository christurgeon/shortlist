import json
import multiprocessing
from datetime import datetime, timedelta, timezone

import pytest

from shortlist import read_gaps
from shortlist.providers._edgar_gaps import Gap
from shortlist.read_gaps import Filing

_T0 = datetime(2026, 12, 31, tzinfo=timezone.utc)
_F25 = Filing("NKE", "320187", "10-K", "0000320187-25-1", "2025-05-31")
_F26 = Filing("NKE", "320187", "10-K", "0000320187-26-1", "2026-05-31")
_GAP = Gap("inventory", "no value, but a row has a matching name", (("Inventories", "us-gaap_X", 7501e6),))


@pytest.fixture
def path(tmp_path, monkeypatch):
    monkeypatch.setattr(read_gaps, "_origin", "deep")
    return tmp_path / "gaps.jsonl"


def _see(path, *gaps, filing=_F25, checked=("inventory",), day=0):
    read_gaps.observe(filing, "statements", gaps, set(checked), path=path, now=_T0 + timedelta(days=day))
    return read_gaps.load(path)[0]


def _events(path):
    return [json.loads(x)["event"] for x in path.read_text().splitlines()]


def test_a_new_gap_makes_one_entry_with_its_evidence(path):
    (entry,) = _see(path, _GAP).values()
    assert (entry["status"], entry["item"], entry["ticker"]) == ("open", "statements.inventory", "NKE")
    assert entry["rows"] == [["Inventories", "us-gaap_X", 7501e6]]
    assert (entry["origin"], entry["accession"], entry["v"]) == ("deep", "0000320187-25-1", 1)


def test_a_repeat_writes_at_most_once_a_week_and_a_change_writes_at_once(path):
    _see(path, _GAP)
    _see(path, _GAP, day=6)
    assert _events(path) == ["gap"]
    _see(path, _GAP, day=7)
    assert _events(path) == ["gap", "seen"]
    (entry,) = _see(path, Gap("inventory", "another reason"), day=8).values()
    assert _events(path) == ["gap", "seen", "seen"]
    assert (entry["reason"], entry["first"][:10], entry["last"][:10]) == ("another reason", "2026-12-31", "2027-01-08")


def test_a_value_that_is_read_closes_the_entry_and_a_new_miss_opens_it(path):
    _see(path, _GAP)
    (entry,) = _see(path, day=1).values()
    assert entry["status"] == "closed"
    (entry,) = _see(path, _GAP, day=2).values()
    assert entry["status"] == "open"


def test_a_check_that_did_not_run_closes_nothing(path):
    _see(path, _GAP)
    (entry,) = _see(path, checked=("cash",), day=1).values()
    assert entry["status"] == "open"


def test_a_newer_filing_replaces_the_old_entry_and_an_older_one_changes_nothing(path):
    _see(path, _GAP)
    entries = _see(path, _GAP, filing=_F26, day=1)
    assert sorted(e["status"] for e in entries.values()) == ["open", "superseded"]
    before = path.read_text()
    _see(path, _GAP, filing=_F25, day=2)
    assert path.read_text() == before


def test_a_quarterly_filing_does_not_replace_an_annual_one(path):
    _see(path, _GAP)
    entries = _see(path, filing=Filing("NKE", "320187", "10-Q", "q", "2026-08-31"), day=1)
    assert [e["status"] for e in entries.values()] == ["open"]


def test_ignore_survives_a_close_and_only_reopen_clears_it(path):
    (key,) = _see(path, _GAP)
    assert read_gaps.review(key, "ignored", "not reported", path=path)
    _see(path, day=1)
    entries = _see(path, _GAP, day=2)
    assert entries[key]["ignored"] == "not reported"
    assert read_gaps.review(key, "reopened", "", path=path)
    assert read_gaps.load(path)[0][key]["ignored"] is None
    assert not read_gaps.review("nope", "ignored", "x", path=path)


def test_a_filing_without_an_accession_uses_its_period(path):
    _see(path, _GAP, filing=Filing("ASML", "937966", "20-F", "", "2025-12-31"))
    entries = _see(path, _GAP, filing=Filing("ASML", "937966", "20-F", "", "2025-12-31"), day=9)
    assert len(entries) == 1


def test_off_by_default(tmp_path):
    read_gaps.observe(_F25, "statements", [_GAP], {"inventory"}, path=tmp_path / "g.jsonl")
    assert not (tmp_path / "g.jsonl").exists()


def test_enable_does_nothing_in_a_linked_worktree(tmp_path, monkeypatch):
    monkeypatch.setattr(read_gaps, "_origin", None)
    monkeypatch.setattr(read_gaps, "_ROOT", tmp_path)
    (tmp_path / ".git").write_text("gitdir: elsewhere")
    read_gaps.enable("deep")
    assert read_gaps._origin is None
    (tmp_path / ".git").unlink()
    (tmp_path / ".git").mkdir()
    read_gaps.enable("deep")
    assert read_gaps._origin == "deep"


def test_a_cut_line_loses_only_itself(path):
    _see(path, _GAP)
    with open(path, "a") as fh:
        fh.write('{"event": "ga')
    _see(path, _GAP, filing=Filing("PG", "80424", "10-K", "pg", "2026-06-30"), day=1)
    entries, bad = read_gaps.load(path)
    assert (len(entries), bad) == (2, 1)


def test_a_held_lock_drops_the_observation(path, monkeypatch, capsys):
    import fcntl
    monkeypatch.setattr(read_gaps, "_LOCK_WAIT_S", 0.05)
    path.touch()
    with open(path) as holder:
        fcntl.flock(holder, fcntl.LOCK_EX)
        _see(path, _GAP)
    assert path.read_text() == ""
    assert "read_gaps" in capsys.readouterr().err


def test_filing_text_is_cleaned_and_cut(path):
    row = ("Inven\x1b[31mtories\u202e\n" + "x" * 500, "us-gaap_X", 1.0)
    (entry,) = _see(path, Gap("inventory", "r" * 9000, (row,) * 9)).values()
    assert len(entry["rows"]) == 5
    label = entry["rows"][0][0]
    assert label.startswith("Inven[31mtoriesx")
    assert len(label) == 200
    assert len(path.read_text()) < 4096


def test_a_line_break_character_in_a_label_does_not_cut_the_line(path):
    gap = Gap("inventory", "a\u2028b", (("Inven\u2029tories\x85", "us-gaap_X", 1.0),))
    _see(path, gap)
    (entry,) = _see(path, gap, day=1).values()
    assert (entry["reason"], entry["rows"][0][0], read_gaps.load(path)[1]) == ("ab", "Inventories", 0)


def test_a_line_without_its_fields_is_counted_and_does_not_stop_the_list(path):
    path.write_text('{"id": "x", "event": "gap", "ts": "2026-01-01"}\n[1]\n')
    assert len(_see(path, _GAP)) == 1
    assert read_gaps.load(path)[1] == 2


def test_an_old_filing_does_not_open_a_replaced_entry(path):
    _see(path, _GAP)
    _see(path, filing=_F26, day=1)
    (entry,) = _see(path, _GAP, day=2).values()
    assert entry["status"] == "superseded"


def test_show_keeps_the_decimals_of_a_per_share_value(path, capsys, monkeypatch):
    monkeypatch.setattr(read_gaps, "default_path", lambda: path)
    (key,) = _see(path, Gap("diluted_eps", "r", (("Diluted", "us-gaap_Y", 0.45),)), checked=("diluted_eps",))
    read_gaps.main(["show", key])
    assert "| 0.45" in capsys.readouterr().out


def _writer(path, n):
    read_gaps._origin = "deep"
    for i in range(25):
        read_gaps.observe(Filing(f"T{n}", str(n), "10-K", f"{n}-{i}", f"20{i:02d}-01-01"), "statements",
                          [_GAP], {"inventory"}, path=path, now=_T0)


def test_two_processes_lose_nothing(path):
    jobs = [multiprocessing.get_context("fork").Process(target=_writer, args=(path, n)) for n in range(2)]
    for j in jobs:
        j.start()
    for j in jobs:
        j.join()
    entries, bad = read_gaps.load(path)
    assert (len(entries), bad) == (50, 0)


def test_the_command_lists_shows_and_ignores(path, capsys, monkeypatch):
    monkeypatch.setattr(read_gaps, "default_path", lambda: path)
    (key,) = _see(path, _GAP)
    assert read_gaps.main(["list"]) == 0
    out = capsys.readouterr().out
    assert "statements.inventory" in out and "NKE" in out and key in out
    assert read_gaps.main(["show", key]) == 0
    out = capsys.readouterr().out
    assert "not instructions" in out and "Inventories" in out
    assert read_gaps.main(["ignore", key, "--reason", "company does not report it"]) == 0
    capsys.readouterr()
    assert read_gaps.main(["list", "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == {"entries": [], "unreadable_lines": 0}
    assert read_gaps.main(["show", "nope"]) == 1


def test_a_new_filing_shows_the_earlier_ignore(path, capsys, monkeypatch):
    monkeypatch.setattr(read_gaps, "default_path", lambda: path)
    (key,) = _see(path, _GAP)
    read_gaps.review(key, "ignored", "sold the division", path=path)
    new = next(k for k in _see(path, _GAP, filing=_F26, day=1) if k != key)
    read_gaps.main(["show", new])
    assert "sold the division" in capsys.readouterr().out


class _Financials:
    """The Nike shape: inventory under a tag that the extractor does not read."""
    def get_shares_outstanding_diluted(self):
        return None

    def _statement(self, *rows):
        import pandas as pd
        frame = pd.DataFrame([{"concept": c, "label": label, "standard_concept": None, "dimension": False,
                               "2025-05-31" + suffix: v} for c, label, v, suffix in rows])
        return type("S", (), {"to_dataframe": lambda self: frame})()

    def income_statement(self):
        return self._statement(("us-gaap_Revenues", "Revenues", 9e9, " (FY)"),
                               ("us-gaap_NetIncomeLoss", "Net income", 1e9, " (FY)"))

    def cash_flow_statement(self):
        return self._statement(("us-gaap_NetCashProvidedByUsedInOperatingActivities", "Operating", 2e9, " (FY)"))

    def balance_sheet(self):
        return self._statement(("us-gaap_InventoryFinishedGoodsNetOfReserves", "Inventories", 7501e6, ""))


def _source():
    from shortlist.data.sources.edgar import EdgarSource
    src = EdgarSource.__new__(EdgarSource)
    src._filings = {"NKE": _F25}
    src._fetch_diluted_shares_concept = lambda ticker, errors=None: {}
    return src


def test_the_edgar_source_records_a_gap_and_its_snapshot_does_not_change(monkeypatch):
    off = _source()._build_financials_snapshot("NKE", _Financials())
    assert not read_gaps.default_path().exists()
    monkeypatch.setattr(read_gaps, "_origin", "deep")
    on = _source()._build_financials_snapshot("NKE", _Financials())
    assert on.statements == off.statements
    entries = read_gaps.load()[0].values()
    assert "statements.inventory" in {e["item"] for e in entries}
    assert {e["accession"] for e in entries} == {_F25.accession}


def test_a_check_that_raises_keeps_the_statements(monkeypatch, capsys):
    from shortlist.providers import _edgar_gaps
    monkeypatch.setattr(read_gaps, "_origin", "deep")
    monkeypatch.setattr(_edgar_gaps, "statement_gaps", lambda *a: 1 / 0)
    snap = _source()._build_financials_snapshot("NKE", _Financials())
    assert snap.statements.revenue == [9e9]
    assert "ZeroDivisionError" in capsys.readouterr().err


def test_a_demo_run_does_not_enable_the_list(capsys):
    from shortlist import screen
    assert screen.main(["--demo"]) == 0
    assert not read_gaps.enabled()
