import json
import time

import pytest
from shortlist import alphavantage


@pytest.mark.parametrize("state, limit", [
    ({}, False), ({"used": 24}, False), ({"used": 25}, True),
    ({"backoff_until": time.time() + 600}, True), ({"backoff_until": time.time() - 600}, False)])
def test_at_limit_reads_the_shared_budget(tmp_path, state, limit):
    from datetime import datetime, timezone
    path = tmp_path / "budget.json"
    path.write_text(json.dumps({"day": datetime.now(timezone.utc).date().isoformat(), **state}))
    cfg = alphavantage.config_block({}) | {"budget_path": str(path)}
    assert alphavantage.at_limit(cfg) is limit
