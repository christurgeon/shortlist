"""The price source and the /deep earnings-moves section share one Yahoo day cache."""
from shortlist.data.sources.yahoo import YahooSource
from shortlist.research import earnings_moves as em


def test_yahoo_source_and_earnings_moves_use_the_same_cache_file(tmp_path, monkeypatch):
    seen = []

    def fake_read(path):
        seen.append(path)
        return {"chart": {"result": None}}
    monkeypatch.setattr(em, "read_json_cache", fake_read)
    em.daily_closes("aapl", cache_dir=str(tmp_path))
    src = YahooSource(cache_dir=str(tmp_path))
    assert seen == [src._cache_path("AAPL")]
