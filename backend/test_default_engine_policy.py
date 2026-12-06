import pytest

import engine_config_store


def test_default_engine_policy_requires_all_eight_engines(tmp_path, monkeypatch):
    monkeypatch.setenv("TSL_ENGINE_CONFIG_DB_PATH", str(tmp_path / "engines.sqlite3"))
    config = engine_config_store.get_config()
    assert config["global"]["minimum_active_engines"] == 8
    assert set(config["engines"]) == set(engine_config_store.ENGINE_IDS)
    assert all(item["enabled"] is True for item in config["engines"].values())
    assert config["execution"] == "research_only"
    assert config["live_eligible"] is False


def test_engine_policy_rejects_fewer_than_eight_or_disabled_engines():
    config = engine_config_store._defaults()
    config["global"]["minimum_active_engines"] = 7
    with pytest.raises(ValueError, match="minimum_active_engines_must_equal_8"):
        engine_config_store._validate(config)

    config = engine_config_store._defaults()
    first = engine_config_store.ENGINE_IDS[0]
    config["engines"][first]["enabled"] = False
    with pytest.raises(ValueError, match="all_eight_engines_must_remain_enabled"):
        engine_config_store._validate(config)
