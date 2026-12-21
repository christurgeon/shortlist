from shortlist.data.models import TickerSnapshot, Insider
from shortlist.data.bridge import snapshot_to_metrics


def test_bridge_maps_conviction_fields():
    snap = TickerSnapshot(ticker="X", insider=Insider(
        net_value_6m=1e6, sentiment_mspr=0.2,
        distinct_buyers=4, role_weighted_buy_value=3e6, planned_sell_value=1e5))
    m = snapshot_to_metrics(snap)
    assert m.insider_distinct_buyers == 4
    assert m.insider_role_weighted_buy_value == 3e6
    assert m.insider_planned_sell_value == 1e5
