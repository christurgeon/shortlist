def test_config_has_gov_contracts_blocks(shipped_config):
    from shortlist.screen import research_chain
    assert "gov_contracts" not in shipped_config["harness_sources"]
    assert "gov_contracts" in research_chain(shipped_config["harness_sources"], shipped_config)
    g = shipped_config["gov_contracts"]
    assert 0 < g["match_min_confidence"] <= 1
    assert g["trailing_months"] == 24
    assert g["max_pages"] >= 1
    assert shipped_config["research"]["gov_contracts"]["enabled"] is True


def test_gov_contracts_fetch_deadline_is_configured(shipped_config):
    assert shipped_config["gov_contracts"]["deadline_s"] > 0
