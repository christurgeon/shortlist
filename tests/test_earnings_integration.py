import yaml
from pathlib import Path

from shortlist.models import StockMetrics
from shortlist.cache import ttl_for
from shortlist.research import assess


def test_earnings_endpoints_cache_mapped():
    assert ttl_for("finnhub", "stock/earnings", {}) == 86400      # fundamentals 1d
    assert ttl_for("finnhub", "calendar/earnings", {}) == 21600   # quote 6h


def test_config_has_earnings_research_block():
    cfg = yaml.safe_load(Path("config.yaml").read_text())
    assert cfg["research"]["earnings"]["enabled"] is True


class _Card:
    def __init__(self, m):
        self.metrics = m
        self.composite = 50.0
        self.gates = []
        self.flags = []
        for k in ("quality", "moat", "growth", "momentum", "value", "insider",
                  "risk", "confidence", "sic_bucket"):
            setattr(self, k, None)


def test_quant_context_includes_earnings_line():
    m = StockMetrics(ticker="AAPL", earnings_quarters=4, earnings_beat_rate=1.0,
                     earnings_avg_surprise_pct=4.2)
    out = assess._quant_context(_Card(m), "", None, ecfg={"enabled": True})   # ecfg follows gcfg/lbcfg
    assert "Earnings execution" in out


def test_quant_context_omits_earnings_line_when_absent():
    out = assess._quant_context(_Card(StockMetrics(ticker="AAPL")), "", None, ecfg={"enabled": True})
    assert "Earnings execution" not in out
