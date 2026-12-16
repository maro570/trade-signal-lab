import pytest

import engine_config_store


def test_default_engine_policy_requires_all_eight_engines(tmp_path, monkeypatch):
    monkeypatch.setenv("TSL_ENGINE_CONFIG_DB_PATH", str(tmp_path / "engines.sqlite3"))
    config = engine_config_store.get_config()
    assert config["global"]["minimum_active_engines"] == 7
    assert set(config["engines"]) == set(engine_config_store.ENGINE_IDS)
    assert all(item["enabled"] is True for item in config["engines"].values())
    assert config["execution"] == "research_only"
    assert config["live_eligible"] is False


def test_engine_policy_rejects_fewer_than_eight_or_disabled_engines():
    config = engine_config_store._defaults()
    config["global"]["minimum_active_engines"] = 6
    with pytest.raises(ValueError, match="minimum_active_engines_must_equal_7"):
        engine_config_store._validate(config)

    config = engine_config_store._defaults()
    first = engine_config_store.ENGINE_IDS[0]
    config["engines"][first]["enabled"] = False
    with pytest.raises(ValueError, match="all_seven_engines_must_remain_enabled"):
        engine_config_store._validate(config)


def test_default_strategy_policy_covers_all_supported_exness_markets_and_frames(tmp_path, monkeypatch):
    import strategy_config_store

    monkeypatch.setenv("TSL_STRATEGY_CONFIG_DB_PATH", str(tmp_path / "strategies.sqlite3"))
    config = strategy_config_store.get_config()
    assert set(config["strategies"]) == set(strategy_config_store.STRATEGY_IDS)
    for item in config["strategies"].values():
        assert item["enabled"] is True
        assert item["weight"] == 1.0
        assert set(item["markets"]) == set(strategy_config_store.MARKETS)
        assert set(item["timeframes"]) == set(strategy_config_store.TIMEFRAMES)
    assert config["global"]["minimum_agreement"] == 0.67
    assert config["global"]["minimum_weighted_score"] == 3.0
    assert config["execution"] == "research_only"
    assert config["live_eligible"] is False
