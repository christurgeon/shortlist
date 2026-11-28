import re
from datetime import datetime, timezone

from shortlist.data.models import utcnow_iso


def test_utcnow_iso_is_seconds_precision_utc():
    s = utcnow_iso()
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\+00:00", s)
    assert abs((datetime.fromisoformat(s) - datetime.now(timezone.utc)).total_seconds()) < 5
