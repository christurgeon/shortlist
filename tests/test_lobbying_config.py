def test_config_has_lobbying_blocks(shipped_config):
    from shortlist.screen import research_chain
    assert "lobbying" not in shipped_config["harness_sources"]
    assert "lobbying" in research_chain(shipped_config["harness_sources"], shipped_config)
    g = shipped_config["lobbying"]
    assert g["base_url"].startswith("https://")
    assert 0 < g["match_min_confidence"] <= 1
    assert g["trailing_months"] == 24
    assert g["max_pages_per_year"] >= 1
    assert shipped_config["research"]["lobbying"]["enabled"] is True


def test_lobbying_fetch_deadline_is_configured(shipped_config):
    assert shipped_config["lobbying"]["deadline_s"] > 0


def test_configured_aliases_all_survive_parsing(shipped_config):
    from shortlist.data.sources._common import _parse_aliases
    for section in ("lobbying", "gov_contracts"):
        raw = shipped_config[section]["aliases"]
        assert all(isinstance(k, str) and k == k.upper() for k in raw), section
        parsed = _parse_aliases(raw)
        assert {k: list(v) for k, v in parsed.items()} == raw, section
