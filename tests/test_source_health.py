from datetime import datetime, timedelta, timezone

from shortlist import source_health as sh

T0 = datetime(2026, 12, 14, 9, tzinfo=timezone.utc)


def test_denied_alerts_once_per_day_then_recovery_once(tmp_path):
    p = str(tmp_path / "h.json")
    sh.record("av", sh.DENIED, "apikey=SECRET123 is invalid", path=p, now=T0)
    first = sh.pending_alerts(path=p, now=T0)
    assert len(first) == 1 and "av" in first[0] and "SECRET123" not in first[0]
    sh.record("av", sh.DENIED, "again", path=p, now=T0)
    assert sh.pending_alerts(path=p, now=T0) == []
    assert len(sh.pending_alerts(path=p, now=T0 + timedelta(days=1))) == 1
    sh.record("av", sh.OK, path=p, now=T0 + timedelta(days=1))
    (rec,) = sh.pending_alerts(path=p, now=T0 + timedelta(days=1))
    assert rec.startswith("✅")
    assert sh.pending_alerts(path=p, now=T0 + timedelta(days=1)) == []


def test_quota_never_alerts_and_errors_need_a_streak(tmp_path):
    p = str(tmp_path / "h.json")
    sh.record("av", sh.QUOTA, "limit", path=p, now=T0)
    assert sh.pending_alerts(path=p, now=T0) == []
    for _ in range(2):
        sh.record("av", sh.ERROR, "timeout", path=p, now=T0)
    assert sh.pending_alerts(path=p, now=T0) == []
    sh.record("av", sh.ERROR, "timeout", path=p, now=T0)
    assert len(sh.pending_alerts(path=p, now=T0)) == 1


def test_a_missing_or_corrupt_ledger_never_raises(tmp_path):
    p = tmp_path / "h.json"
    assert sh.pending_alerts(path=str(p)) == []
    p.write_text("{not json")
    sh.record("av", sh.SCHEMA, "shape", path=str(p), now=T0)
    assert len(sh.pending_alerts(path=str(p), now=T0)) == 1
