import pytest

import engine_config_store
from engine_capacity import CAPACITY_ENGINE_IDS


def test_default_engine_policy_requires_every_capacity_engine(tmp_path, monkeypatch):
    monkeypatch.setenv("TSL_ENGINE_CONFIG_DB_PATH", str(tmp_path / "engines.sqlite3"))
    config = engine_config_store.get_config()
    assert config["global"]["minimum_active_engines"] == len(CAPACITY_ENGINE_IDS)
    assert set(config["engines"]) == set(CAPACITY_ENGINE_IDS)
    assert set(CAPACITY_ENGINE_IDS) <= set(engine_config_store.ENGINE_IDS)
    assert all(item["enabled"] is True for item in config["engines"].values())
    assert config["execution"] == "research_only"
    assert config["live_eligible"] is False


def test_engine_policy_rejects_a_lower_gate_or_a_disabled_engine():
    config = engine_config_store._defaults()
    config["global"]["minimum_active_engines"] = len(CAPACITY_ENGINE_IDS) - 1
    with pytest.raises(ValueError, match="capacity_set"):
        engine_config_store._validate(config)

    config = engine_config_store._defaults()
    first = CAPACITY_ENGINE_IDS[0]
    config["engines"][first]["enabled"] = False
    with pytest.raises(ValueError, match="remain_enabled"):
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
